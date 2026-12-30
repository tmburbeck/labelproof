"""The stress test itself, on a handful of made-up labels: every planned failure must be recognised for what it is."""

import json
import sys
from pathlib import Path

import psycopg
import pytest
from conftest import GOOD, TEXT, new_database

sys.path.insert(0, str(Path(__file__).parents[1] / "evals"))
import stress


def test_faults_are_fixed_by_the_label_and_close_to_the_planned_shares():
    got = [stress.fault_for(f"label-{i}") for i in range(4000)]
    assert got == [stress.fault_for(f"label-{i}") for i in range(4000)]
    for name, (share, *_) in stress.PLAN.items():
        assert got.count(name) / 40 == pytest.approx(share, abs=1.2), name


def answer(server, doc, client=None):
    from labelproof.prompt import SCHEMAS
    c = client or stress.StandIn(server.url, timeout=5)
    c.label = doc
    return c.call("s", "u", SCHEMAS["products"])


def test_the_stand_in_fails_once_or_always_as_planned():
    from labelproof.client import CallFailed
    server = stress.Server({"a": ("rate_limit_once", GOOD), "b": ("error_500_always", GOOD), "c": ("cut_off", GOOD), "d": (None, GOOD)})
    with pytest.raises(CallFailed, match="rate_limited"):
        answer(server, "a")
    assert json.loads(answer(server, "a").text).keys() == {"labeler", "products"}
    for _ in range(3):
        with pytest.raises(CallFailed, match="HTTP 500"):
            answer(server, "b")
    assert answer(server, "c").stop_reason == "max_tokens"
    assert answer(server, "d").stop_reason == "end_turn"
    assert server.sent == {"rate_limit_once": 1, "error_500_always": 3, "cut_off": 1}


def test_the_report_fails_when_a_label_is_missing_in_flight_or_ends_in_the_wrong_place(server):
    with psycopg.connect(new_database(server), autocommit=True) as conn:
        for i in range(2):
            conn.execute("INSERT INTO pipeline.documents (source, source_id, version, sha256, storage_uri) VALUES ('dailymed', %s, '1', %s, 'x')",
                         (f"d{i}", f"{i:064d}"))
        conn.execute("""INSERT INTO pipeline.runs (name, model, prompt_sha256, schema_sha256, ruleset_version, parser, parser_version, git_commit,
                        max_attempts, budget_usd, settings) VALUES ('r', 'm', 'p', 's', '1', 'x', '1', 'c', 5, 0, '{}')""")
        conn.execute("INSERT INTO pipeline.jobs (run_id, document_id) SELECT r.id, d.id FROM pipeline.runs r, pipeline.documents d")
        out = stress.report(conn, "r", {"d0": None, "d1": "cut_off", "d2": None})
        assert not out["ok"] and out["never_loaded"] == ["d2"] and out["reconciliation"]["in_flight"] == 2
        assert {u["doc_id"] for u in out["unexpected"]} == {"d0", "d1"}


def test_a_wrong_number_is_planned_only_where_there_is_one_to_change(monkeypatch):
    monkeypatch.setattr(stress, "fault_for", lambda doc: "wrong_number")
    gold = {"ingredients": [], "ndcs": [], "dosage_forms": [], "routes": [], "product_names": ["x"], "labeler": None,
            "boxed_warning": False, "contraindications": ""}
    assert stress.prepare(json.dumps({"doc_id": "d", "text": TEXT, "gold": gold}))[1] is None
    gold["ingredients"] = [{"names": ["digoxin"], "value": "50", "unit": "ug", "per_value": "1", "per_unit": "mL"}]
    _, fault, x = stress.prepare(json.dumps({"doc_id": "d", "text": TEXT, "gold": gold}))
    assert fault == "wrong_number" and x["products"][0]["ingredients"][0]["value"] == "500"
