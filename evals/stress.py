"""Stress test: 2,000+ real labels through the real pipeline, with a stand-in for the model that fails on purpose. No model runs.

    uv run python evals/stress.py --dsn DSN --cases data/stress/cases.jsonl --name stress-1 --out runs/stress-1.json

DSN is an empty database with db/schema.sql applied. The stand-in is a small web server that answers like llama.cpp. For most labels
it returns the answer key quoted from the label, without doses. For the rest it does what PLAN says below. Several workers run at
once, and one is killed without warning every few seconds. Exit 1 if any label is unaccounted for or ends somewhere unexpected.

This tests the plumbing: queue, retries, dead letters, crash recovery and reconciliation. It says nothing about a model's accuracy.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import signal
import subprocess
import sys
import threading
import time
import urllib.request
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import psycopg

sys.path.insert(0, str(Path(__file__).parent))
from fault_injection import oracle, tenfold

from labelproof.client import LlamaServer
from labelproof.load import load
from labelproof.worker import (
    SCRAMBLED_ABOVE,
    RunMismatch,
    RunStopped,
    Worker,
    single_letters,
    start_run,
)

DEAD = {"dead_letter"}
DONE = {"accepted", "accepted_without_doses", "dead_letter"}
# fault: (share of labels in %, final states allowed, dead-letter reasons allowed)
PLAN = {
    "rate_limit_once": (4, DONE, {"guardrail_block"}), "rate_limit_always": (1, DEAD, {"rate_limited"}),
    "error_500_once": (4, DONE, {"guardrail_block"}), "error_500_always": (1, DEAD, {"api_error"}),
    "broken_json_once": (3, DONE, {"guardrail_block"}), "broken_json_always": (2, DEAD, {"schema_invalid"}),
    "cut_off": (5, DEAD, {"output_truncated"}),
    "timeout_once": (1, DONE, {"guardrail_block"}), "timeout_always": (0.5, DEAD, {"api_error"}),
    "wrong_number": (5, DEAD, {"guardrail_block"}),
    "kills_worker": (0.5, DEAD, {"attempts_exhausted"}),
}
UNREADABLE = (0, DEAD, {"parse_failed"})
NONE = (0, DONE, {"guardrail_block"})
CLIENT_TIMEOUT = 5.0
LEASE = 30.0


def fault_for(doc_id: str) -> str | None:
    """Fixed by the label's id, so a repeat of the test gives every label the same fault."""
    x = int(hashlib.sha256(f"stress:{doc_id}".encode()).hexdigest()[:8], 16) % 10_000 / 100
    for name, (share, *_) in PLAN.items():
        if x < share:
            return name
        x -= share
    return None


class StandIn(LlamaServer):
    """The real client, with a name that shows in the run's settings that no model was used. It also says which label it asks about."""

    label = ""

    def _request(self, path, body=None, timeout=None):
        req = urllib.request.Request(self.url + path, None if body is None else json.dumps(body).encode(),
                                     {"Content-Type": "application/json", "X-Label": self.label})
        with self._open(req, timeout=timeout or self.timeout) as r:
            return json.loads(r.read())

    def call(self, system, user, schema):
        reply = super().call(system, user, schema)
        if fault_for(self.label) == "kills_worker":
            os.kill(os.getpid(), signal.SIGKILL)
        return reply


class StressWorker(Worker):
    def handle(self, job, document, attempt):
        self.client.label = self.conn.execute("SELECT source_id FROM pipeline.documents WHERE id = %s", (document,)).fetchone()[0]
        return super().handle(job, document, attempt)


class Server:
    """Answers like llama.cpp, or fails the way the plan says."""

    def __init__(self, answers: dict[str, tuple[str | None, dict]]):
        self.answers, self.seen, self.sent, self.lock = answers, Counter(), Counter(), threading.Lock()
        server = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def reply(self, code: int, body: bytes | dict) -> None:
                data = body if isinstance(body, bytes) else json.dumps(body).encode()
                self.send_response(code)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                self.reply(200, {"model_alias": "stand-in (no model)", "default_generation_settings": {"n_ctx": 32768}})

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if self.path == "/apply-template":
                    return self.reply(200, {"prompt": "".join(m["content"] for m in body["messages"])})
                if self.path == "/tokenize":  # about 3.5 characters a token on these labels
                    return self.reply(200, {"tokens": [0] * int(len(body["content"]) / 3.5)})
                try:
                    self.reply(*server.answer(self.headers["X-Label"], body))
                except BrokenPipeError:  # the client gave up waiting, or was killed
                    pass

        class Http(ThreadingHTTPServer):
            daemon_threads, request_queue_size = True, 64

            def handle_error(self, *a):  # a killed worker drops its connection
                pass

        self.http = Http(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.http.server_port}"
        threading.Thread(target=self.http.serve_forever, daemon=True).start()

    def answer(self, doc: str, body: dict) -> tuple[int, bytes | dict]:
        fault, record = self.answers[doc]
        with self.lock:
            self.seen[doc] += 1
            hit = fault is not None and (self.seen[doc] == 1 or not fault.endswith("_once"))
            if hit:
                self.sent[fault] += 1
        kind = fault.removesuffix("_once").removesuffix("_always") if hit else None
        if kind == "rate_limit":
            return 429, {"error": {"message": "slow down"}}
        if kind == "error_500":
            return 500, {"error": {"message": "broken"}}
        if kind == "timeout":
            time.sleep(CLIENT_TIMEOUT + 1)
        fields = body["response_format"]["json_schema"]["schema"]["required"]
        text = json.dumps({f: record[f] for f in fields})
        if kind in ("broken_json", "cut_off"):
            text = text[: len(text) // 2]
        return 200, {"id": f"stand-in-{doc}", "choices": [{"finish_reason": "length" if kind == "cut_off" else "stop", "message": {"content": text}}],
                     "usage": {"prompt_tokens": int(sum(len(m["content"]) for m in body["messages"]) / 3.5), "completion_tokens": len(text) // 4}}


def prepare(line: str) -> tuple[str, str | None, dict]:
    """(label, fault, the stand-in's answer). A wrong number is planned only where there is a number to change."""
    case = json.loads(line)
    if case["text"] is None or single_letters(case["text"]) > SCRAMBLED_ABOVE:
        return case["doc_id"], "unreadable", {}
    fault, x = fault_for(case["doc_id"]), oracle(case)
    if fault == "wrong_number":
        wrong = tenfold(json.loads(json.dumps(x)), case)
        fault, x = ("wrong_number", wrong) if wrong else (None, x)
    return case["doc_id"], fault, x


def work(dsn: str, url: str, name: str) -> int:
    with psycopg.connect(dsn, autocommit=True) as conn:
        run = conn.execute("SELECT id FROM pipeline.runs WHERE name = %s", (name,)).fetchone()[0]
        try:
            StressWorker(conn, StandIn(url, timeout=CLIENT_TIMEOUT), run, f"w-{os.getpid()}", lease_s=LEASE).work(poll_s=1)
        except (RunStopped, RunMismatch) as e:  # a new worker would stop at the same place
            print(e, flush=True)
            return 3
    return 0


def report(conn: psycopg.Connection, name: str, plan: dict[str, str | None]) -> dict:
    """What happened to every label, against what was planned for it."""
    rows = conn.execute("""SELECT d.source_id, j.state, j.attempt, (SELECT l.reason FROM pipeline.dead_letters l WHERE l.job_id = j.id ORDER BY l.id DESC LIMIT 1)
                           FROM pipeline.jobs j JOIN pipeline.documents d ON d.id = j.document_id JOIN pipeline.runs r ON r.id = j.run_id
                           WHERE r.name = %s""", (name,)).fetchall()
    table, unexpected = {}, []
    for doc, state, attempt, reason in rows:
        fault = plan[doc]
        _, states, reasons = UNREADABLE if fault == "unreadable" else PLAN.get(fault, NONE)
        t = table.setdefault(fault or "none", Counter())
        t[state if state != "dead_letter" else f"dead_letter: {reason}"] += 1
        t["labels"] += 1
        if state not in states or (state == "dead_letter" and reason not in reasons):
            unexpected.append({"doc_id": doc, "fault": fault, "state": state, "reason": reason, "attempts": attempt})
    cols = ("total", "accepted", "accepted_without_doses", "dead_letter", "in_flight", "cost_usd")
    rec = dict(zip(cols, conn.execute(f"SELECT {', '.join(cols)} FROM pipeline.run_reconciliation WHERE name = %s", (name,)).fetchone(), strict=True))
    rec["cost_usd"] = float(rec["cost_usd"])
    never_loaded = sorted(plan.keys() - {r[0] for r in rows})
    ok = (rec["total"] == rec["accepted"] + rec["accepted_without_doses"] + rec["dead_letter"] and not rec["in_flight"]
          and not never_loaded and not unexpected)
    return {"run": name, "model": "none: a stand-in answered", "ok": ok, "reconciliation": rec, "never_loaded": never_loaded,
            "by_fault": {k: dict(v) for k, v in sorted(table.items())}, "unexpected": unexpected,
            "model_calls": conn.execute("""SELECT count(*) FROM pipeline.model_calls c JOIN pipeline.jobs j ON j.id = c.job_id
                                           JOIN pipeline.runs r ON r.id = j.run_id WHERE r.name = %s""", (name,)).fetchone()[0]}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dsn", required=True)
    ap.add_argument("--name", required=True)
    ap.add_argument("--cases", type=Path)
    ap.add_argument("--out", type=Path)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--kill-every", type=float, default=8, help="seconds between killing a random worker; 0 never does")
    ap.add_argument("--worker-of", help=argparse.SUPPRESS)
    a = ap.parse_args()
    if a.worker_of:
        return work(a.dsn, a.worker_of, a.name)
    start = time.monotonic()
    with ProcessPoolExecutor() as pool, a.cases.open(encoding="utf-8") as f:
        answers = {doc: (fault, x) for doc, fault, x in pool.map(prepare, f, chunksize=8)}
    server = Server(answers)
    with psycopg.connect(a.dsn, autocommit=True) as conn:
        load(conn, a.cases, "dev")
        start_run(conn, StandIn(server.url), a.name, "dev")
        prepared, kills, stopped = time.monotonic() - start, 0, False
        cmd = [sys.executable, __file__, "--dsn", a.dsn, "--name", a.name, "--worker-of", server.url]
        team = [subprocess.Popen(cmd) for _ in range(a.workers)]
        last_kill = last_note = begun = time.monotonic()
        while team:
            time.sleep(0.2)
            now = time.monotonic()
            for p in [p for p in team if p.poll() is not None]:
                team.remove(p)
                if p.returncode == 3:
                    stopped = True
                elif p.returncode != 0 and not stopped:  # killed or crashed: a new worker takes its place, as a service manager would do
                    team.append(subprocess.Popen(cmd))
            if a.kill_every and team and now - last_kill > a.kill_every:
                random.choice(team).kill()
                kills, last_kill = kills + 1, now
            if now - last_note > 30:
                last_note = now
                print(f"{now - begun:5.0f} s", dict(conn.execute("SELECT state, count(*) FROM pipeline.jobs GROUP BY 1").fetchall()), flush=True)
        out = report(conn, a.name, {doc: fault for doc, (fault, _) in answers.items()})
    out |= {"faults_sent": dict(server.sent), "workers": a.workers, "workers_killed_at_random": kills, "stopped_early": stopped,
            "seconds_preparing": round(prepared), "seconds_running": round(time.monotonic() - begun)}
    if a.out:
        a.out.parent.mkdir(parents=True, exist_ok=True)
        a.out.write_text(json.dumps(out, indent=1), encoding="utf-8")
    print(json.dumps(out | {"unexpected": out["unexpected"][:20]}, indent=1))
    return 0 if out["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
