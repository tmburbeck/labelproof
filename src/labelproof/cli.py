"""labelproof: run the pipeline and work through its dead letters.

    labelproof run dev-1 --split dev --limit 10     start a run, or continue one that stopped
    labelproof status dev-1
    labelproof export dev-1 --out runs/dev-1.jsonl  then: python evals/score.py --cases ... --run dev-1=runs/dev-1.jsonl
    labelproof released dev-1 --out dev-1.jsonl     the records to use; one whose doses are missing says so
    labelproof letters list | show ID | requeue ID | correct ID --file fixed.json | discard ID

The database is read from --dsn or LABELPROOF_DSN.
"""

from __future__ import annotations

import argparse
import json
import os
import socket
import sys
from pathlib import Path

import psycopg

from labelproof import triage
from labelproof.client import CallFailed, ClaudeCLI, LlamaServer, SpendRefused, spend_guard
from labelproof.worker import RunMismatch, RunStopped, Worker, start_run


def _run(conn: psycopg.Connection, name: str) -> tuple[int, float]:
    row = conn.execute("SELECT id, budget_usd FROM pipeline.runs WHERE name = %s", (name,)).fetchone()
    if row is None:
        raise RunMismatch(f"no run is called {name!r}")
    return row


def status(conn: psycopg.Connection, name: str) -> str:
    run, _ = _run(conn, name)
    total, ok, part, dead, flight, cost = conn.execute(
        "SELECT total, accepted, accepted_without_doses, dead_letter, in_flight, cost_usd FROM pipeline.run_reconciliation WHERE run_id = %s", (run,)).fetchone()
    lines = [f"{name}: {total} labels, {ok} accepted, {part} accepted WITHOUT DOSES, {dead} dead-lettered, {flight} unfinished, ${cost:.2f}"]
    lines += [f"  {n} {reason}" for reason, n in conn.execute(
        "SELECT l.reason, count(*) FROM pipeline.dead_letters l JOIN pipeline.jobs j ON j.id = l.job_id "
        "WHERE j.run_id = %s AND l.status <> 'requeued' GROUP BY 1 ORDER BY 2 DESC", (run,))]
    return "\n".join(lines)


def export(conn: psycopg.Connection, name: str) -> list[dict]:
    """One line per finished job, in the form evals/score.py reads."""
    run, _ = _run(conn, name)
    rows = conn.execute(
        """SELECT d.source_id, r.model, e.payload, j.state,
                  sum(c.input_tokens), sum(c.cache_write_tokens), sum(c.cache_read_tokens), sum(c.output_tokens), sum(c.latency_ms),
                  (array_agg(c.stop_reason ORDER BY c.id DESC))[1]
           FROM pipeline.jobs j JOIN pipeline.runs r ON r.id = j.run_id JOIN pipeline.documents d ON d.id = j.document_id
           LEFT JOIN pipeline.extractions e ON e.job_id = j.id AND e.attempt = j.attempt
           LEFT JOIN pipeline.model_calls c ON c.job_id = j.id AND c.attempt = j.attempt
           WHERE j.run_id = %s AND j.state IN ('accepted', 'accepted_without_doses', 'dead_letter') GROUP BY d.source_id, r.model, e.payload, j.state, j.id
           ORDER BY d.source_id""", (run,)).fetchall()
    return [{"doc_id": doc, "model": model, "extraction": x, "dead_letter": state == "dead_letter", "stop_reason": stop or "error",
             "usage": {"input_tokens": int(i or 0), "cache_creation_input_tokens": int(w or 0),
                       "cache_read_input_tokens": int(h or 0), "output_tokens": int(o or 0)},
             "latency_ms": None if ms is None else int(ms)} for doc, model, x, state, i, w, h, o, ms, stop in rows]


def released(conn: psycopg.Connection, name: str) -> list[dict]:
    """The records a consumer may use. A record without its doses says so in "missing" and "notice", and inside the record."""
    run, _ = _run(conn, name)
    rows = conn.execute("""SELECT d.source_id, d.version, v.provenance, v.missing, v.notice, v.payload FROM pipeline.released_extractions v
                           JOIN pipeline.documents d ON d.id = v.document_id WHERE v.run_id = %s ORDER BY d.source_id""", (run,)).fetchall()
    return [dict(zip(("doc_id", "version", "provenance", "missing", "notice", "record"), r, strict=True)) for r in rows]


def _parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="labelproof", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dsn", default=os.environ.get("LABELPROOF_DSN", ""))
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("name")
    r.add_argument("--split", choices=("dev", "test"), default="dev")
    r.add_argument("--limit", type=int)
    r.add_argument("--server", default="http://127.0.0.1:8080", help="llama.cpp server on this computer")
    r.add_argument("--max-output", type=int, default=3000, help="tokens; a longer answer is cut off and dead-lettered")
    r.add_argument("--timeout", type=float, default=1800, help="seconds allowed for one model call")
    r.add_argument("--claude", metavar="MODEL", help="use `claude -p` instead; this uses your plan's limits")
    r.add_argument("--effort", default="medium")
    r.add_argument("--budget", type=float, default=0)
    for name in ("status", "export", "released"):
        s = sub.add_parser(name)
        s.add_argument("name")
        if name != "status":
            s.add_argument("--out", type=Path, required=True)
    q = sub.add_parser("letters").add_subparsers(dest="action", required=True)
    q.add_parser("list").add_argument("--run")
    for name in ("show", "payload", "requeue", "correct", "discard"):
        s = q.add_parser(name)
        s.add_argument("id", type=int)
        if name in ("requeue", "correct", "discard"):
            s.add_argument("--by", required=True)
            s.add_argument("--note", required=True)
        if name == "correct":
            s.add_argument("--file", type=Path, required=True)
    return ap


def _cmd_run(conn: psycopg.Connection, a: argparse.Namespace) -> None:
    found = conn.execute("SELECT id, budget_usd FROM pipeline.runs WHERE name = %s", (a.name,)).fetchone()
    budget = found[1] if found else a.budget
    spend_guard(budget)  # before anything can send a request
    client = (ClaudeCLI(a.claude, effort=a.effort, timeout=a.timeout, budget_usd=budget) if a.claude
              else LlamaServer(a.server, max_output=a.max_output, timeout=a.timeout))
    run = found[0] if found else start_run(conn, client, a.name, a.split, limit=a.limit, budget_usd=budget)
    with psycopg.connect(a.dsn, autocommit=True) as c:
        worker = Worker(c, client, run, f"{socket.gethostname()}-{os.getpid()}", lease_s=a.timeout + 300)
        worker.work(on_done=lambda doc, state, why, s: print(f"{doc:>5} {state:<22} {s:6.0f} s  {why}", flush=True))


def main(argv: list[str] | None = None) -> int:
    a = _parser().parse_args(argv)
    try:
        with psycopg.connect(a.dsn, autocommit=True) as conn:
            if a.cmd == "run":
                try:
                    _cmd_run(conn, a)
                finally:
                    if conn.execute("SELECT 1 FROM pipeline.runs WHERE name = %s", (a.name,)).fetchone():
                        print(status(conn, a.name))
            elif a.cmd == "status":
                print(status(conn, a.name))
            elif a.cmd in ("export", "released"):
                rows = (export if a.cmd == "export" else released)(conn, a.name)
                a.out.parent.mkdir(parents=True, exist_ok=True)
                a.out.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
                print(f"{len(rows)} labels written to {a.out}")
                if a.cmd == "released" and (part := sum(bool(r["missing"]) for r in rows)):
                    print(f"WARNING: {part} of them have NO DOSES: they could not be verified and were left out. Each record says so.")
            elif a.action == "list":
                for row in triage.letters(conn, a.run):
                    print(*row, sep="  ")
            elif a.action == "show":
                print(triage.show(conn, a.id))
            elif a.action == "payload":
                print(json.dumps(triage.payload(conn, a.id), indent=1, ensure_ascii=False))
            else:
                done = {"requeue": "requeued", "correct": "corrected", "discard": "discarded"}[a.action]
                fixed = json.loads(a.file.read_text(encoding="utf-8")) if a.action == "correct" else None
                triage.resolve(conn, a.id, done, a.by, a.note, fixed)
                print(f"letter {a.id} {done}")
    except KeyboardInterrupt:
        print("stopped; run the same command to continue", file=sys.stderr)
        return 130
    except (RunMismatch, RunStopped, SpendRefused, CallFailed, triage.Refused, psycopg.Error, OSError, ValueError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
