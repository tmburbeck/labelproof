"""The pipeline end to end: real PostgreSQL, a stub model server, real worker processes."""

import json
import signal
import subprocess
import sys
import time

import psycopg
import pytest
from conftest import GOOD, TEXT, new_database

from labelproof import cli, triage, worker
from labelproof.client import LlamaServer, SpendRefused
from labelproof.load import load
from labelproof.sections import pick
from labelproof.worker import RunMismatch, RunStopped, Worker, start_run


@pytest.fixture(autouse=True)
def no_keys(monkeypatch):
    for k in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "OPENAI_API_KEY"):
        monkeypatch.delenv(k, raising=False)


@pytest.fixture
def pipe(server, stub, tmp_path):
    class Pipe:
        dsn = new_database(server)

        def __init__(self):
            self.stub, self.conn = stub, psycopg.connect(self.dsn, autocommit=True)

        def docs(self, n, text=TEXT):
            cases = tmp_path / "cases.jsonl"
            cases.write_text("".join(json.dumps({
                "doc_id": f"d{i:03}", "version": "1", "source_sha256": f"{i:064x}", "xml_sha256": "x", "stratum": "s",
                "text": text, "text_source": "stub 1", "gold": {}}) + "\n" for i in range(n)))
            load(self.conn, cases, "dev")

        def client(self, **kw):
            return LlamaServer(stub.url, **kw)

        def start(self, client=None, **kw):
            return start_run(self.conn, client or self.client(), "r", "dev", **kw)

        def worker(self, run, client=None, name="w", **kw):
            return Worker(psycopg.connect(self.dsn, autocommit=True), client or self.client(), run, name, **kw)

        def one(self, sql, *a):
            return self.conn.execute(sql, a).fetchone()

    p = Pipe()
    yield p
    p.conn.close()


def test_a_label_is_accepted_and_everything_is_recorded(pipe):
    pipe.docs(1)
    run = pipe.start()
    assert pipe.worker(run).work() == 1
    assert pipe.one("SELECT payload, provenance FROM pipeline.released_extractions") == (GOOD, "verified")
    assert pipe.conn.execute("SELECT input_tokens, cache_read_tokens, output_tokens, stop_reason, http_status FROM pipeline.model_calls").fetchall() \
        == [(60, 40, 20, "end_turn", 200)] * 3
    sent = pipe.conn.execute("SELECT question, spans FROM pipeline.chunks ORDER BY ordinal").fetchall()
    assert [q for q, _ in sent] == ["products", "warnings", "doses"]
    assert [[(r.lower, r.upper) for r in s] for q, s in sent] == [pick(TEXT, q) or [(0, len(TEXT))] for q, _ in sent]
    assert "FORMS AND STRENGTHS" not in pipe.stub.requests[1]  # the question about warnings holds only the warnings


def test_a_blocked_record_is_dead_lettered_once_with_its_findings(pipe):
    wrong = json.loads(json.dumps(GOOD))
    wrong["products"][0]["ingredients"][0]["unit"] = "mg"
    pipe.stub.answer = wrong
    pipe.docs(1)
    pipe.worker(pipe.start()).work()
    assert pipe.one("SELECT reason, extraction_id IS NOT NULL FROM pipeline.dead_letters") == ("guardrail_block", True)
    assert pipe.one("SELECT count(*) FROM pipeline.findings WHERE rule = 'UNIT-02' AND severity = 'block'")[0] == 1
    assert len(pipe.stub.requests) == 3  # one for each question, never retried


@pytest.mark.parametrize(("mode", "answer", "reason", "calls"), [
    ("429", GOOD, "rate_limited", 3), ("500", GOOD, "api_error", 3), ("broken_http", GOOD, "api_error", 3),
    ("timeout", GOOD, "api_error", 2), ("400", GOOD, "api_error", 1), ("context", GOOD, "input_too_large", 1),
    ("length", GOOD, "output_truncated", 1), ("ok", '{"labeler": nul', "schema_invalid", 2),
    ("ok", {"labeler": None}, "schema_invalid", 2),
    ("ok", {**GOOD, "boxed_warning": {"quote": "a\0b"}}, "schema_invalid", 2)])
def test_every_failure_reaches_its_reason_and_is_logged(pipe, mode, answer, reason, calls):
    pipe.stub.mode, pipe.stub.answer = mode, answer
    client = pipe.client(timeout=0.2 if mode == "timeout" else 5)
    pipe.stub.delay = 0.6 if mode == "timeout" else 0
    pipe.docs(1)
    w = pipe.worker(pipe.start(client, max_attempts=3), client)
    for _ in range(calls):
        pipe.conn.execute("UPDATE pipeline.jobs SET available_at = now()")  # skip the retry delay
        w.work(max_jobs=1)
    assert pipe.one("SELECT reason, attempt FROM pipeline.dead_letters") == (reason, calls)
    # All three answers arrive before a record that cannot be stored fails. Every other failure stops at the first question.
    logged = calls * 3 if isinstance(answer, dict) and "products" in answer and answer is not GOOD else calls
    assert pipe.one("SELECT count(*), count(latency_ms) FROM pipeline.model_calls") == (logged, logged)


def test_a_long_label_is_split_sent_in_parts_and_merged(pipe):
    text = TEXT + "".join(f"{n} EXTRA SECTION\n" + "Nothing to extract in this sentence.\n" * 60 for n in range(6, 12))
    empty = {"labeler": None, "products": [], "boxed_warning": None, "contraindications": [], "doses": []}
    pipe.stub.answer = lambda user: GOOD if "ACMEDIG" in user or "Ventricular" in user else empty
    client = pipe.client(max_output=1_000)
    client.context = client.count(worker.prompt.SYSTEMS["products"], "") + 1_000 + 1_500
    pipe.docs(1, text)
    pipe.worker(pipe.start(client), client).work()
    n = pipe.one("SELECT count(*) FROM pipeline.chunks")[0]
    assert n > 3 and len(pipe.stub.requests) == n == pipe.one("SELECT count(*) FROM pipeline.model_calls")[0]
    assert pipe.one("SELECT payload FROM pipeline.released_extractions") == (GOOD,)


PROCESS = """
import sys, psycopg
from labelproof.client import LlamaServer
from labelproof.worker import Worker
dsn, url, run, name = sys.argv[1:]
Worker(psycopg.connect(dsn, autocommit=True), LlamaServer(url), int(run), name, lease_s=3).work(poll_s=0.2)
"""


def spawn(pipe, run, name):
    return subprocess.Popen([sys.executable, "-c", PROCESS, pipe.dsn, pipe.stub.url, str(run), name])


def test_four_workers_with_one_killed_finish_every_label_exactly_once(pipe):
    pipe.docs(50)
    pipe.stub.delay = 0.15
    run = pipe.start()
    procs = [spawn(pipe, run, f"w{i}") for i in range(4)]
    try:
        deadline = time.monotonic() + 30
        while not pipe.one("SELECT count(*) FROM pipeline.jobs WHERE locked_by = 'w0' AND state = 'running'")[0]:
            assert time.monotonic() < deadline
        procs[0].send_signal(signal.SIGKILL)
        assert [p.wait(timeout=40) for p in procs] == [-signal.SIGKILL, 0, 0, 0]
    finally:
        for p in procs:
            p.kill()
    assert pipe.one("SELECT total, accepted, dead_letter, in_flight FROM pipeline.run_reconciliation") == (50, 50, 0, 0)
    assert pipe.one("SELECT count(*), count(DISTINCT document_id) FROM pipeline.released_extractions") == (50, 50)
    assert pipe.one("SELECT max(attempt) FROM pipeline.jobs")[0] == 2  # the killed worker's label was picked up again


def test_a_worker_that_lost_its_lease_changes_nothing(pipe):
    pipe.docs(1)
    run = pipe.start()
    slow = pipe.worker(run, name="slow", lease_s=0.05)
    job, doc, attempt = slow.conn.execute("SELECT id, document_id, attempt FROM pipeline.claim_jobs(%s, 'slow', 1, '1 ms')", (run,)).fetchone()
    time.sleep(0.05)
    pipe.worker(run, name="fast").work()
    with pytest.raises(psycopg.Error) as e:
        slow.handle(job, doc, attempt)
    assert e.value.sqlstate == "LP001"
    assert pipe.one("SELECT count(*) FROM pipeline.extractions")[0] == 1


def test_stopping_and_continuing_repeats_no_finished_label(pipe, capsys):
    pipe.docs(10)
    base = ["--dsn", pipe.dsn, "run", "r", "--server", pipe.stub.url]
    run = pipe.start()
    w = pipe.worker(run)
    assert w.work(max_jobs=5) == 5
    assert cli.main(base) == 0  # the same command a person would run again
    assert "10 labels, 10 accepted, 0 accepted WITHOUT DOSES, 0 dead-lettered, 0 unfinished" in capsys.readouterr().out
    assert len(pipe.stub.requests) == 30


def test_ctrl_c_gives_the_label_back(pipe, monkeypatch):
    pipe.docs(1)
    w = pipe.worker(pipe.start())
    monkeypatch.setattr(w.client, "call", lambda *a: (_ for _ in ()).throw(KeyboardInterrupt))
    with pytest.raises(KeyboardInterrupt):
        w.work()
    assert pipe.one("SELECT state, locked_by FROM pipeline.jobs") == ("queued", None)


def test_a_zero_budget_run_with_a_paid_key_sends_nothing(pipe, monkeypatch, capsys):
    pipe.docs(1)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-not-a-real-key")
    assert cli.main(["--dsn", pipe.dsn, "run", "r", "--server", pipe.stub.url]) == 1
    err = capsys.readouterr().err
    assert "ANTHROPIC_API_KEY" in err and "sk-not" not in err
    assert pipe.stub.requests == [] and pipe.one("SELECT count(*) FROM pipeline.runs")[0] == 0
    with pytest.raises(SpendRefused):
        pipe.start()


def test_a_run_cannot_continue_with_a_different_model_or_prompt(pipe, monkeypatch):
    pipe.docs(1)
    run = pipe.start()
    monkeypatch.setattr(worker.prompt, "PROMPT_SHA256", "changed")
    with pytest.raises(RunMismatch, match="prompt_sha256"):
        pipe.worker(run)


def test_workers_take_jobs_only_from_their_own_run(pipe):
    pipe.docs(2)
    first = pipe.start()
    second = start_run(pipe.conn, pipe.client(), "other", "dev")
    pipe.worker(second).work()
    assert pipe.one("SELECT in_flight FROM pipeline.run_reconciliation WHERE run_id = %s", first)[0] == 2


def test_a_run_that_mostly_fails_stops_itself(pipe, monkeypatch):
    monkeypatch.setattr(worker, "BREAKER_AFTER", 4)
    pipe.stub.answer = {**GOOD, "products": []}
    pipe.docs(10)
    with pytest.raises(RunStopped):
        pipe.worker(pipe.start()).work()
    assert pipe.one("SELECT dead_letter, in_flight FROM pipeline.run_reconciliation") == (4, 6)


def test_a_dead_model_server_stops_the_run_and_costs_one_attempt(pipe):
    pipe.docs(5)
    w = pipe.worker(pipe.start())
    w.work(max_jobs=2)
    pipe.stub.stop()
    with pytest.raises(RunStopped, match="stopped answering"):
        w.work()
    assert pipe.one("SELECT accepted, dead_letter, in_flight FROM pipeline.run_reconciliation") == (2, 0, 3)
    assert pipe.one("SELECT sum(attempt) FROM pipeline.jobs")[0] == 3  # two finished, one interrupted, two untouched



def test_a_server_that_is_shutting_down_stops_the_run_though_its_health_check_passes(pipe):
    pipe.docs(5)
    run = pipe.start()
    pipe.stub.mode = "503"
    with pytest.raises(RunStopped, match="stopped answering"):
        pipe.worker(run).work()
    assert pipe.one("SELECT sum(attempt) FROM pipeline.jobs")[0] == 1


@pytest.fixture
def dead(pipe):
    """Three dead letters, each caused by a wrong unit."""
    wrong = json.loads(json.dumps(GOOD))
    wrong["products"][0]["ingredients"][0]["unit"] = "mg"
    pipe.stub.answer = wrong
    pipe.docs(3)
    pipe.run = pipe.start()
    pipe.worker(pipe.run).work()
    pipe.ids = [r[0] for r in triage.letters(pipe.conn)]
    assert len(pipe.ids) == 3
    return pipe


def test_triage_requeue_correct_and_discard(dead, tmp_path, capsys):
    a, b, c = dead.ids
    by = ["--by", "Reviewer", "--note", "checked against the PDF"]
    letters = ["--dsn", dead.dsn, "letters"]
    fixed, bad = tmp_path / "fixed.json", tmp_path / "bad.json"
    fixed.write_text(json.dumps(GOOD))
    bad.write_text(json.dumps(triage.payload(dead.conn, b)))
    assert cli.main([*letters, "correct", str(b), "--file", str(bad), *by]) == 1
    assert "UNIT-02" in capsys.readouterr().err
    assert dead.one("SELECT status FROM pipeline.dead_letters WHERE id = %s", b) == ("open",)

    assert cli.main([*letters, "correct", str(b), "--file", str(fixed), *by]) == 0
    assert cli.main([*letters, "discard", str(c), *by]) == 0
    dead.stub.answer = GOOD
    assert cli.main([*letters, "requeue", str(a), *by]) == 0
    dead.worker(dead.run).work()
    assert dead.conn.execute("SELECT status, resolved_by, resolution FROM pipeline.dead_letters ORDER BY id").fetchall() == [
        (s, "Reviewer", "checked against the PDF") for s in ("requeued", "corrected", "discarded")]
    assert dead.conn.execute("SELECT provenance FROM pipeline.released_extractions ORDER BY 1").fetchall() == [
        ("human_corrected",), ("verified",)]
    assert dead.one("SELECT total, accepted, dead_letter, in_flight FROM pipeline.run_reconciliation") == (3, 1, 2, 0)
    assert cli.main([*letters, "discard", str(c), *by]) == 1  # already resolved


def test_triage_shows_the_claim_beside_the_source(dead):
    shown = triage.show(dead.conn, dead.ids[0])
    assert "UNIT-02" in shown and "in source: " in shown and "50 mcg/mL" in shown


def test_evidence_finds_where_a_changed_quote_starts():
    assert "only the first 3 of 4 words" in triage.evidence(TEXT, {"quote": "Digoxin oral solution: 90"})
    assert "no part" in triage.evidence(TEXT, {"quote": "zzz"})


def test_a_resolution_needs_a_name_and_a_reason(dead):
    with pytest.raises(triage.Refused):
        triage.resolve(dead.conn, dead.ids[0], "discarded", " ", "why")


def test_export_matches_the_scorer_format(dead):
    rows = cli.export(dead.conn, "r")
    assert len(rows) == 3 and rows[0]["dead_letter"] and rows[0]["doc_id"] == "d000"
    assert rows[0]["usage"] == {"input_tokens": 180, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 120, "output_tokens": 60}




@pytest.fixture
def partial(pipe):
    """One record in which only the dose is wrong."""
    wrong = json.loads(json.dumps(GOOD))
    wrong["doses"][0].update(low="7", high=None)
    pipe.stub.answer, pipe.wrong = wrong, wrong
    pipe.docs(1)
    pipe.run = pipe.start()
    pipe.worker(pipe.run).work()
    pipe.letter = triage.letters(pipe.conn)[0]
    return pipe


def test_missing_doses_are_said_everywhere_the_record_is_read(partial, tmp_path, capsys):
    payload, missing, notice = partial.one("SELECT payload, missing, notice FROM pipeline.released_extractions")
    assert payload["doses"] is None and missing == ["doses"] and notice.startswith("DOSES MISSING")
    assert payload["missing"] == {"doses": notice}  # a copy of the JSON alone still says it
    assert '"7"' not in json.dumps(payload)
    assert {k: v for k, v in payload.items() if k not in ("doses", "missing")} == {k: v for k, v in GOOD.items() if k != "doses"}
    assert partial.letter[3] == "doses_withheld"  # a person is asked for them
    out = tmp_path / "released.jsonl"
    assert cli.main(["--dsn", partial.dsn, "released", "r", "--out", str(out)]) == 0
    assert "WARNING: 1 of them have NO DOSES" in capsys.readouterr().out
    assert json.loads(out.read_text())["record"] == payload
    assert "0 accepted, 1 accepted WITHOUT DOSES, 0 dead-lettered, 0 unfinished" in cli.status(partial.conn, "r")
    assert not cli.export(partial.conn, "r")[0]["dead_letter"]


def test_a_person_can_complete_a_record_without_doses(partial):
    triage.resolve(partial.conn, partial.letter[0], "corrected", "Reviewer", "read the PDF", GOOD)
    assert partial.conn.execute("SELECT payload, provenance, missing, notice FROM pipeline.released_extractions").fetchall() == [
        (GOOD, "human_corrected", [], None)]


def test_discarding_the_letter_keeps_the_notice(partial):
    triage.resolve(partial.conn, partial.letter[0], "discarded", "Reviewer", "table cannot be read")
    assert partial.one("SELECT missing FROM pipeline.released_extractions") == (["doses"],)


def test_requeueing_takes_the_partial_record_back_until_it_is_read_again(partial):
    triage.resolve(partial.conn, partial.letter[0], "requeued", "Reviewer", "new server")
    assert partial.one("SELECT count(*) FROM pipeline.released_extractions") == (0,)
    partial.stub.answer = GOOD
    partial.worker(partial.run).work()
    assert partial.one("SELECT payload, missing FROM pipeline.released_extractions") == (GOOD, [])


def test_a_document_without_a_text_is_dead_lettered_and_not_lost(pipe):
    """A PDF that cannot be read used to be left out of the run without a word."""
    pipe.docs(3)
    pipe.conn.execute("DELETE FROM pipeline.document_texts WHERE id = (SELECT min(id) FROM pipeline.document_texts)")
    run = pipe.start()
    pipe.worker(run).work()
    assert pipe.conn.execute("SELECT total, accepted, dead_letter, in_flight FROM pipeline.run_reconciliation").fetchone() == (3, 2, 1, 0)
    assert pipe.conn.execute("SELECT reason FROM pipeline.dead_letters").fetchall() == [("parse_failed",)]


def test_a_scrambled_text_is_dead_lettered_before_the_model_sees_it(pipe):
    pipe.docs(1, text="WPh Ays RicF i A a n R s I NT o S tO alD C Ia U r M e " * 20)
    run = pipe.start()
    pipe.worker(run).work()
    reason, detail = pipe.conn.execute("SELECT reason, detail->>'error' FROM pipeline.dead_letters").fetchone()
    assert reason == "parse_failed" and "scrambled" in detail
    assert not pipe.stub.requests


def test_a_case_whose_pdf_could_not_be_read_is_loaded_without_a_text(pipe, tmp_path):
    case = {"doc_id": "x", "version": "1", "stratum": "other/older", "source_sha256": "a" * 64, "xml_sha256": "b" * 64, "gold": {}, "text": None}
    (tmp_path / "c.jsonl").write_text(json.dumps(case) + "\n")
    assert load(pipe.conn, tmp_path / "c.jsonl", "dev") == 1
    assert pipe.conn.execute("SELECT (SELECT count(*) FROM pipeline.documents), (SELECT count(*) FROM pipeline.document_texts)").fetchone() == (1, 0)
