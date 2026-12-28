"""Runs db/schema.sql on a throwaway PostgreSQL cluster. Skipped when the server is not installed."""

import os
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest

psycopg = pytest.importorskip("psycopg")
SCHEMA = Path(__file__).parent.parent / "db/schema.sql"
BINS = sorted(Path("/usr/lib/postgresql").glob("*/bin"), key=lambda p: int(p.parent.name)) if Path("/usr/lib/postgresql").exists() else []
BIN = BINS[-1] if BINS else (Path(p).parent if (p := shutil.which("initdb")) else None)
pytestmark = pytest.mark.skipif(BIN is None, reason="PostgreSQL server binaries not found")


@pytest.fixture(scope="module")
def server():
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


@pytest.fixture
def db(server, request):
    name = f"t{abs(hash(request.node.name))}"
    with psycopg.connect(host=str(server), user="admin", dbname="postgres", autocommit=True) as c:
        c.execute(f"CREATE DATABASE {name}")

    def connect():
        # A regression that blocks on a lock should fail quickly, not hang the suite.
        return psycopg.connect(host=str(server), user="admin", dbname=name, autocommit=True,
                               options="-c lock_timeout=2s")

    with connect() as c:
        c.execute(SCHEMA.read_text())
        c.execute("""INSERT INTO pipeline.runs (name, model, effort, prompt_sha256, schema_sha256, ruleset_version,
                     parser, parser_version, git_commit, max_attempts, budget_usd)
                     VALUES ('r', 'm', 'low', 'x', 'x', '1', 'p', '1', 'abc', 2, 10)""")
        for i in range(3):
            c.execute("INSERT INTO pipeline.documents (source, source_id, version, sha256, storage_uri) "
                      "VALUES ('dailymed', %s, '1', %s, 'file')", (str(i), f"{i:064x}"))
        c.execute("INSERT INTO pipeline.jobs (run_id, document_id) SELECT 1, id FROM pipeline.documents")
        c.connect = connect
        yield c


def claim(c, worker="w1", n=1, lease="5 minutes"):
    return c.execute("SELECT id, attempt FROM pipeline.claim_jobs(%s, %s, %s::interval)", (worker, n, lease)).fetchall()


def extract(c, job, attempt, verdict="accepted", severity=None):
    e = c.execute("INSERT INTO pipeline.extractions (job_id, attempt, payload, ruleset_version, verdict, verified_at) "
                  "VALUES (%s, %s, '{}', '1', %s, now()) RETURNING id", (job, attempt, verdict)).fetchone()[0]
    if severity:
        c.execute("INSERT INTO pipeline.findings (extraction_id, rule, severity, path, message) "
                  "VALUES (%s, 'UNIT-02', %s, '$', 'm')", (e, severity))
    return e


def state(c, job):
    return c.execute("SELECT state FROM pipeline.jobs WHERE id = %s", (job,)).fetchone()[0]


def raises(code):
    return pytest.raises(psycopg.Error, check=lambda e: e.sqlstate == code)


def test_two_workers_never_claim_the_same_job(db):
    with db.connect() as other, db.transaction():
        mine = claim(db, "w1", 2)
        theirs = claim(other, "w2", 5)  # does not block on the uncommitted claim
    assert len(mine) == 2 and len(theirs) == 1 and not {m[0] for m in mine} & {t[0] for t in theirs}


def test_accept(db):
    (job, attempt), = claim(db)
    extract(db, job, attempt, "accepted_with_warnings", "warn")
    db.execute("SELECT pipeline.accept_job(%s, 'w1', %s)", (job, attempt))
    assert db.execute("SELECT provenance FROM pipeline.released_extractions").fetchall() == [("verified",)]


@pytest.mark.parametrize("verdict,severity", [("accepted", "block"), ("dead_letter", None), (None, None)])
def test_cannot_accept_blocked_or_unverified(db, verdict, severity):
    (job, attempt), = claim(db)
    if verdict:
        extract(db, job, attempt, verdict, severity)
    with raises("LP003"):
        db.execute("SELECT pipeline.accept_job(%s, 'w1', %s)", (job, attempt))
    assert state(db, job) == "running"


def test_accepted_result_is_frozen(db):
    (job, attempt), = claim(db)
    e = extract(db, job, attempt)
    db.execute("SELECT pipeline.accept_job(%s, 'w1', %s)", (job, attempt))
    with raises("LP004"):
        db.execute("INSERT INTO pipeline.findings (extraction_id, rule, severity, path, message) VALUES (%s,'X','block','$','m')", (e,))
    with raises("LP004"):
        db.execute("UPDATE pipeline.extractions SET payload = '{\"a\":1}' WHERE id = %s", (e,))


def test_retry_then_dead_letter(db):
    (job, attempt), = claim(db)
    fail = "SELECT pipeline.fail_job(%s, 'w1', %s, 'rate_limited', '{}', true)"
    assert db.execute(fail, (job, attempt)).fetchone()[0] == "queued"
    delay = db.execute("SELECT extract(epoch FROM available_at - now()) FROM pipeline.jobs WHERE id=%s", (job,)).fetchone()[0]
    assert 25 < delay <= 36
    db.execute("UPDATE pipeline.jobs SET available_at = now() - interval '1 day' WHERE id=%s", (job,))
    (job2, attempt2), = claim(db)
    assert (job2, attempt2) == (job, 2)
    assert db.execute(fail, (job, attempt2)).fetchone()[0] == "dead_letter"
    assert db.execute("SELECT reason, status FROM pipeline.dead_letters").fetchall() == [("rate_limited", "open")]


def test_blocked_output_is_not_retried_and_links_its_evidence(db):
    (job, attempt), = claim(db)
    e = extract(db, job, attempt, "dead_letter", "block")
    db.execute("SELECT pipeline.fail_job(%s, 'w1', %s, 'guardrail_block', '{}', false)", (job, attempt))
    assert db.execute("SELECT extraction_id FROM pipeline.dead_letters").fetchone()[0] == e
    assert db.execute("SELECT count(*) FROM pipeline.released_extractions").fetchone()[0] == 0


def test_worker_that_lost_its_lease_is_fenced_out(db):
    (job, attempt), = claim(db, lease="-1 second")
    (job2, attempt2), = claim(db, "w2")
    assert job2 == job and attempt2 == attempt + 1
    extract(db, job, attempt)
    with raises("LP001"):
        db.execute("SELECT pipeline.accept_job(%s, 'w1', %s)", (job, attempt))


def test_stale_attempt_is_refused_even_for_the_same_worker(db):
    (job, attempt), = claim(db, lease="-1 second")
    (_, attempt2), = claim(db)  # same name, new claim
    extract(db, job, attempt)
    extract(db, job, attempt2)
    with raises("LP001"):
        db.execute("SELECT pipeline.accept_job(%s, 'w1', %s)", (job, attempt))
    db.execute("SELECT pipeline.accept_job(%s, 'w1', %s)", (job, attempt2))


def test_repeated_crashes_end_in_the_dead_letter_queue(db):
    for _ in range(2):
        claim(db, n=3, lease="-1 second")
    assert claim(db) == []
    assert db.execute("SELECT total, accepted, dead_letter, in_flight FROM pipeline.run_reconciliation").fetchone() == (3, 0, 3, 0)


def test_batch_wait_and_resume(db):
    (job, attempt), = claim(db)
    db.execute("SELECT pipeline.wait_for_batch(%s, 'w1', %s, 'b1')", (job, attempt))
    assert state(db, job) == "waiting"
    with raises("LP001"):
        db.execute("SELECT pipeline.resume_batch_job(%s, 'w2', 'other', '1 min')", (job,))
    db.execute("SELECT pipeline.resume_batch_job(%s, 'w2', 'b1', '1 min')", (job,))
    extract(db, job, attempt)
    db.execute("SELECT pipeline.accept_job(%s, 'w2', %s)", (job, attempt))
    assert state(db, job) == "accepted"


def dead_letter(db):
    (job, attempt), = claim(db)
    db.execute("SELECT pipeline.fail_job(%s, 'w1', %s, 'refusal', '{}', false)", (job, attempt))
    return job, db.execute("SELECT id FROM pipeline.dead_letters WHERE job_id=%s", (job,)).fetchone()[0]


def test_requeue(db):
    job, dl = dead_letter(db)
    db.execute("SELECT pipeline.resolve_dead_letter(%s, 'requeued', 'ana', 'prompt fixed')", (dl,))
    assert state(db, job) == "queued"
    with raises("LP002"):
        db.execute("SELECT pipeline.resolve_dead_letter(%s, 'discarded', 'ana', 'again')", (dl,))


def test_correction_is_released_and_labelled(db):
    _, dl = dead_letter(db)
    db.execute("SELECT pipeline.resolve_dead_letter(%s, 'corrected', 'ana', 'typed from page 3', '{\"a\": 1}')", (dl,))
    assert db.execute("SELECT payload, provenance FROM pipeline.released_extractions").fetchall() == [({"a": 1}, "human_corrected")]


def test_resolution_needs_a_name_and_a_reason(db):
    _, dl = dead_letter(db)
    with raises("23514"):
        db.execute("SELECT pipeline.resolve_dead_letter(%s, 'discarded', '', 'x')", (dl,))
    with raises("23514"):
        db.execute("SELECT pipeline.resolve_dead_letter(%s, 'corrected', 'ana', 'no payload')", (dl,))


@pytest.mark.parametrize("sql", [
    "SELECT * FROM evals.answer_keys",
    "UPDATE pipeline.jobs SET state = 'accepted'",
    "UPDATE pipeline.extractions SET payload = '{}'",
    "DELETE FROM pipeline.findings",
    "SELECT pipeline.resolve_dead_letter(1, 'discarded', 'bot', 'x')",
])
def test_worker_role_is_confined(db, sql):
    db.execute("SET ROLE labelproof_worker")
    with raises("42501"):
        db.execute(sql)


def test_worker_role_can_do_its_job(db):
    db.execute("SET ROLE labelproof_worker")
    (job, attempt), = claim(db)
    extract(db, job, attempt)
    db.execute("SELECT pipeline.accept_job(%s, 'w1', %s)", (job, attempt))
    assert state(db, job) == "accepted"


@pytest.mark.parametrize("table", ["findings", "model_calls"])
def test_evidence_is_append_only(db, table):
    (job, attempt), = claim(db)
    extract(db, job, attempt, "accepted", "warn")
    db.execute("INSERT INTO pipeline.model_calls (job_id, attempt, model) VALUES (%s, %s, 'm')", (job, attempt))
    with raises("LP004"):
        db.execute(f"DELETE FROM pipeline.{table}")


def test_loader_is_repeatable_and_refuses_changed_content(db, tmp_path):
    import json

    from labelproof.load import load
    case = {"doc_id": "x", "version": "1", "source_sha256": "a" * 64, "xml_sha256": "b" * 64, "text": "t",
            "text_source": "pdftotext", "stratum": "s", "gold": {"boxed_warning": False}}
    f = tmp_path / "c.jsonl"
    f.write_text(json.dumps(case) + "\n")
    assert [load(db, f, "dev"), load(db, f, "dev")] == [1, 0]
    assert db.execute("SELECT split, gold->>'boxed_warning' FROM evals.answer_keys").fetchall() == [("dev", "false")]
    f.write_text(json.dumps({**case, "source_sha256": "c" * 64}) + "\n")
    with pytest.raises(ValueError):
        load(db, f, "dev")
