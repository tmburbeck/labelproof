import copy
import json
import subprocess
import sys
from pathlib import Path

import pytest

from labelproof.scoring import cost_usd, score_document, score_run, wilson

ROOT = Path(__file__).parent.parent


@pytest.fixture
def case(text):
    return {"doc_id": "d1", "text": text, "gold": {
        "labeler": "Acme Labs Inc.", "product_names": ["ACMEDIG"], "dosage_forms": ["SOLUTION"],
        "routes": ["ORAL"], "ndcs": ["12345-678", "12345-678-90"], "boxed_warning": True,
        "ingredients": [{"names": ["digoxin"], "value": "50", "unit": "ug", "per_value": "1", "per_unit": "mL"}],
        "contraindications": "Ventricular fibrillation. Known hypersensitivity to digoxin or other forms of digitalis."}}


def statuses(case, x, field="ingredient_strength"):
    return [i.status for i in score_document(case, {"extraction": x})["items"] if i.field == field]


def test_perfect(case, good):
    d = score_document(case, {"extraction": good})
    assert d["outcome"] == "accepted" and not d["wrong"] and not d["omission"]
    assert {i.status for i in d["items"]} == {"correct"}


@pytest.mark.parametrize("edit,want", [
    ({"unit": "mg"}, "unit_error"), ({"value": "0.05", "unit": "g"}, "unit_error"),
    ({"value": "500"}, "value_error"), ({"value": "0.05", "unit": "mg"}, "correct"),
])
def test_strength_errors_are_classified(case, good, edit, want):
    good["products"][0]["ingredients"][0].update(edit)
    assert statuses(case, good) == [want]


def test_described_but_not_supplied_strength_is_not_a_hallucination(case, good):
    # Repackager labels list every strength the manufacturer makes; the key has only the one supplied.
    extra = copy.deepcopy(good["products"][0]["ingredients"][0])
    extra.update(value="125", per_value=None, per_unit=None)
    good["products"][0]["ingredients"].append(extra)
    assert statuses(case, good) == ["correct", "spurious_grounded"]
    extra.update(value="777")
    assert statuses(case, good) == ["correct", "spurious_ungrounded"]


def test_key_absent_from_text_is_not_the_extractors_fault(case, good):
    case["gold"]["ingredients"][0]["value"] = "999"
    good["products"][0]["ingredients"] = []
    assert statuses(case, good) == ["unanswerable"]


def test_missing_prediction_stays_in_the_denominator(case):
    r = score_run([case], {})
    assert r["outcomes"]["no_output"] == 1 and r["fields"]["ingredient_strength"]["recall"] == 0


def test_silent_and_caught_errors_are_separated(case, good):
    caught, silent = copy.deepcopy(good), copy.deepcopy(good)
    caught["products"][0]["ingredients"][0]["unit"] = "mg"  # contradicts its quote
    silent["products"][0]["ingredients"][0].update(  # a real quote for the wrong strength
        value="125", per_value=None, per_unit=None, quote="125 mcg")
    cases = [{**case, "doc_id": k} for k in ("caught", "silent")]
    v = score_run(cases, {"caught": {"extraction": caught}, "silent": {"extraction": silent}})["verification"]
    assert (v["caught_docs"], v["silent_wrong_docs"], v["false_alarm_docs"]) == (1, 1, 0)


def test_unknown_prediction_is_an_error(case):
    with pytest.raises(ValueError):
        score_run([case], {"nope": {}})


def test_wilson():
    lo, hi = wilson(0, 500)
    assert lo == 0 and hi == pytest.approx(0.00762, abs=1e-4)


def test_cost_crosses_the_long_prompt_tier():
    price = json.loads((ROOT / "evals/pricing.json").read_text(encoding="utf-8"))["models"]["claude-haiku-5-5"]
    assert cost_usd({"input_tokens": 100_000}, price) == pytest.approx(0.01)
    assert cost_usd({"input_tokens": 60_000, "cache_read_input_tokens": 60_000}, price) == pytest.approx(0.033)
    assert cost_usd({"input_tokens": 100_000, "batch": True}, price) == pytest.approx(0.005)


def cli(tmp_path, case, pred, *args):
    c, p = tmp_path / "c.jsonl", tmp_path / "p.jsonl"
    c.write_text(json.dumps(case) + "\n")
    p.write_text(pred if isinstance(pred, str) else json.dumps(pred) + "\n")
    return subprocess.run([sys.executable, ROOT / "evals/score.py", "--cases", c, "--run", f"r={p}", *args],
                          capture_output=True, text=True, encoding="utf-8", check=False)


def test_cli_exit_codes(tmp_path, case, good):
    row = {"doc_id": "d1", "extraction": good, "model": "claude-haiku-5-5", "usage": {"input_tokens": 1000}}
    ok = cli(tmp_path, case, row, "--out", tmp_path / "base.json")
    assert ok.returncode == 0, ok.stderr
    # One perfect document cannot demonstrate a 1% error rate, so the gate must still fail.
    assert cli(tmp_path, case, row, "--gate").returncode == 1
    assert cli(tmp_path, case, "not json").returncode == 2
    assert cli(tmp_path, case, (json.dumps(row) + "\n") * 2).returncode == 2


def test_cli_reports_regression(tmp_path, case, good):
    row = {"doc_id": "d1", "extraction": copy.deepcopy(good)}
    cli(tmp_path, case, row, "--out", tmp_path / "base.json")
    row["extraction"]["products"][0]["ndcs"] = []
    r = cli(tmp_path, case, row, "--gate", "--baseline", tmp_path / "base.json")
    assert r.returncode == 1 and "ndc F1 fell from 1.000" in r.stdout


def test_records_without_doses_are_counted_apart_and_their_errors_still_count(case, good):
    part = copy.deepcopy(good)
    part["doses"][0]["quote"] = "not on the label"
    part["products"][0]["ingredients"][0].update(value="125", per_value=None, per_unit=None, quote="125 mcg")
    r = score_run([{**case, "doc_id": k} for k in ("full", "part")], {"full": {"extraction": good}, "part": {"extraction": part}})
    v = r["verification"]
    assert r["outcomes"] == {"accepted": 1, "accepted_without_doses": 1, "dead_letter": 0, "no_output": 0}
    assert (v["accept_rate"], v["without_doses_rate"], v["silent_wrong_docs"], v["silent_wrong_rate"]) == (0.5, 0.5, 1, 0.5)
