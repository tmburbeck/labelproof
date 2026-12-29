import itertools
import json
import os
import shutil
import subprocess
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import psycopg
import pytest

TEXT = """ACMEDIG- digoxin solution
Acme Labs Inc.

WARNING: RISK OF TOXICITY

See full prescribing information for complete boxed warning.

3 DOSAGE FORMS AND STRENGTHS

Digoxin oral solution: 50 mcg/mL. Tablets: 62.5 mcg, 125 mcg and 2.5 mg.
Give 5 to 10 mcg/kg/day. NDC 12345-678-90

4 CONTRAINDICATIONS

Ventricular fibrillation.

Known hypersensitivity to digoxin or other forms of digitalis.

5 WARNINGS AND PRECAUTIONS

None listed.
"""


@pytest.fixture
def text():
    return TEXT


GOOD = {
    "labeler": {"value": "Acme Labs", "quote": "Acme Labs Inc."},
    "products": [{
        "name": {"value": "ACMEDIG", "quote": "ACMEDIG- digoxin solution"},
        "dosage_form": {"value": "solution", "quote": "Digoxin oral solution"},
        "routes": [{"value": "oral", "quote": "Digoxin oral solution"}],
        "ndcs": [{"value": "12345-678-90", "quote": "NDC 12345-678-90"}],
        "ingredients": [{"name": "digoxin", "value": "50", "unit": "mcg", "per_value": "1",
                         "per_unit": "mL", "quote": "Digoxin oral solution: 50 mcg/mL"}]}],
    "boxed_warning": {"quote": "WARNING: RISK OF TOXICITY"},
    "contraindications": [{"quote": "Ventricular fibrillation."},
                          {"quote": "Known hypersensitivity to digoxin or other forms of digitalis."}],
    "doses": [{"low": "5", "high": "10", "unit": "mcg", "per_unit": "kg/day", "quote": "Give 5 to 10 mcg/kg/day"}],
}


@pytest.fixture
def good():
    return json.loads(json.dumps(GOOD))


SCHEMA = Path(__file__).parent.parent / "db/schema.sql"
BINS = sorted(Path("/usr/lib/postgresql").glob("*/bin"), key=lambda p: int(p.parent.name)) if Path("/usr/lib/postgresql").exists() else []
BIN = BINS[-1] if BINS else (Path(p).parent if (p := shutil.which("initdb")) else None)


@pytest.fixture(scope="session")
def server():
    if BIN is None:
        pytest.skip("PostgreSQL server binaries not found")
    d = Path(tempfile.mkdtemp(prefix="lp-pg-"))
    user = {}
    if os.geteuid() == 0:  # PostgreSQL refuses to run as root
        shutil.chown(d, "postgres")
        user = {"user": "postgres", "group": "postgres", "extra_groups": []}

    def run(*a):
        subprocess.run([str(x) for x in a], check=True, cwd=d, stdout=subprocess.DEVNULL, **user)

    run(BIN / "initdb", "-D", d / "data", "-U", "admin", "-A", "trust")
    run(BIN / "pg_ctl", "-D", d / "data", "-w", "-l", d / "log", "-o", f"-c listen_addresses='' -k {d}", "start")
    yield d
    run(BIN / "pg_ctl", "-D", d / "data", "-m", "immediate", "stop")
    shutil.rmtree(d)


_names = itertools.count()


def new_database(server) -> str:
    """A fresh database with the schema applied. Returns its connection string."""
    name = f"t{next(_names)}"
    with psycopg.connect(host=str(server), user="admin", dbname="postgres", autocommit=True) as c:
        c.execute(f"CREATE DATABASE {name}")
    dsn = f"host={server} user=admin dbname={name}"
    with psycopg.connect(dsn, autocommit=True) as c:
        c.execute(SCHEMA.read_text(encoding="utf-8"))
    return dsn


class Stub:
    """Stands in for a llama.cpp server. `mode` picks the behaviour; `requests` records each prompt sent to the model."""

    def __init__(self):
        self.mode, self.answer, self.delay, self.context, self.requests = "ok", GOOD, 0.0, 100_000, []
        stub = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def reply(self, code, body):
                data = body if isinstance(body, bytes) else json.dumps(body).encode()
                self.send_response(code)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                self.reply(200, {"model_alias": "stub", "model_path": "stub.gguf",
                                 "default_generation_settings": {"n_ctx": stub.context}})

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if self.path == "/apply-template":
                    return self.reply(200, {"prompt": "".join(m["content"] for m in body["messages"])})
                if self.path == "/tokenize":
                    return self.reply(200, {"tokens": [0] * (len(body["content"]) // 4)})
                user = body["messages"][1]["content"]
                fields = body["response_format"]["json_schema"]["schema"].get("required", [])
                stub.requests.append(user)
                time.sleep(stub.delay)
                try:
                    self.reply(*stub.respond(user, fields))
                except BrokenPipeError:  # the client gave up waiting
                    pass

        self.http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.http.server_port}"
        threading.Thread(target=self.http.serve_forever, args=(0.02,), daemon=True).start()

    def stop(self):
        self.http.shutdown()
        self.http.server_close()

    def respond(self, user, fields):
        match self.mode:
            case "429" | "500" | "503" | "400":
                return int(self.mode), {"error": {"message": "no"}}
            case "context":
                return 400, {"error": {"type": "exceed_context_size_error", "message": "too long"}}
            case "broken_http":
                return 200, b"{not json"
        text = self.answer(user) if callable(self.answer) else self.answer
        if isinstance(text, dict):  # a whole record: answer only what was asked
            text = {f: v for f, v in text.items() if f in fields or not fields}
        text = text if isinstance(text, str) else json.dumps(text)
        finish = "length" if self.mode == "length" else "stop"
        return 200, {"id": "req-1", "choices": [{"finish_reason": finish, "message": {"content": text}}],
                     "usage": {"prompt_tokens": 100, "completion_tokens": 20, "prompt_tokens_details": {"cached_tokens": 40}}}


@pytest.fixture
def stub():
    s = Stub()
    yield s
    s.stop()
