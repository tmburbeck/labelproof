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
    silent["products"][0]["dosage_form"] = {"value": "Tablets", "quote": "Tablets"}  # as a solution, rule VOL-02 would catch it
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
    part["products"][0]["dosage_form"] = {"value": "Tablets", "quote": "Tablets"}
    r = score_run([{**case, "doc_id": k} for k in ("full", "part")], {"full": {"extraction": good}, "part": {"extraction": part}})
    v = r["verification"]
    assert r["outcomes"] == {"accepted": 1, "accepted_without_doses": 1, "dead_letter": 0, "no_output": 0}
    assert (v["accept_rate"], v["without_doses_rate"], v["silent_wrong_docs"], v["silent_wrong_rate"]) == (0.5, 0.5, 1, 0.5)


TABLE = "Vial Amount of Approximate Available\nSize Diluent Concentration Volume\n{size} 2.5 mL 330 mg/mL {volume}\n"


@pytest.mark.parametrize(("key", "said", "line", "ok"), [
    (("330", "mg", "1", "mL"), ("1", "g"), "1 gram* per vial\n" + TABLE.format(size="1 gram", volume="3 mL"), True),
    (("150", "mg", "5", "mL"), ("150", "mg"), "Single dose glass vial containing 150 mg of digoxin", True),
    (("150", "mg", "5", "mL"), ("0.15", "g"), "Digoxin for Injection 150 mg per vial", True),
    (("5", "g", "5", "g"), ("5", "g"), "For oral suspension: 5 g per packet", True),
    # the label never says what a vial holds
    (("330", "mg", "1", "mL"), ("1", "g"), "A 1 gram dose.\n" + TABLE.format(size="1 gram", volume="3 mL"), False),
    (("150", "mg", "5", "mL"), ("150", "mg"), "Give 150 mg once.", False),
    # a vial holds 1 gram, but the mixing table does not multiply up to it, or is missing, or is for another size
    (("330", "mg", "1", "mL"), ("1", "g"), "1 gram per vial\n" + TABLE.format(size="1 gram", volume="6 mL"), False),
    (("330", "mg", "1", "mL"), ("1", "g"), "1 gram per vial. Mixed, it is 330 mg/mL.", False),
    (("330", "mg", "1", "mL"), ("1", "g"), "1 gram per vial\n" + TABLE.format(size="500 mg", volume="3 mL"), False),
    # what is per vial is a concentration, or another amount
    (("330", "mg", "1", "mL"), ("330", "mg"), "330 mg/mL per vial", False),
    (("150", "mg", "5", "mL"), ("15", "mg"), "150 mg per vial, 15 mg", False)])
def test_a_vial_strength_counts_only_when_the_label_proves_what_the_vial_holds(case, good, key, said, line, ok):
    case["text"] = "digoxin\n" + line
    case["gold"]["dosage_forms"] = ["INJECTION, POWDER, FOR SOLUTION"]
    case["gold"]["ingredients"] = [dict(zip(("value", "unit", "per_value", "per_unit"), key, strict=True), names=["digoxin"])]
    good["products"][0]["ingredients"][0].update(value=said[0], unit=said[1], per_value=None, per_unit=None)
    assert (statuses(case, good) == ["correct"]) is ok
    case["gold"]["dosage_forms"] = ["INJECTION, SOLUTION"]  # a liquid is sold by its concentration
    assert statuses(case, good) != ["correct"]


def test_another_companys_ndc_printed_in_two_pieces_is_not_a_hallucination(case, good):
    good["products"][0]["ndcs"].append({"value": "71610-680-45", "quote": "71610-680-45"})
    assert "spurious_ungrounded" in statuses(case, good, "ndc")
    case["text"] += "\nCount 5 mg\n71610-\n45 680-45\n"
    assert statuses(case, good, "ndc") == ["correct", "spurious_grounded"]


BOTH_FORMS = "Each 5 mL contains clemastine 0.5 mg (present as clemastine fumarate 0.67 mg)."
SALT_FIRST = "Each mL contains 0.805 mg clemastine sodium (equivalent to 0.7 mg clemastine free acid)."


@pytest.mark.parametrize(("key", "name", "said", "line", "ok"), [
    (("0.67", "mg", "5", "mL"), "clemastine", ("0.5", "mg", "5", "mL"), BOTH_FORMS, True),
    (("0.5", "mg", "5", "mL"), "clemastine fumarate", ("0.67", "mg", "5", "mL"), BOTH_FORMS, True),
    (("0.7", "mg", "1", "mL"), "clemastine sodium", ("0.0805", "%", None, None), SALT_FIRST, True),
    # the amount of one form under the name of the other
    (("0.67", "mg", "5", "mL"), "clemastine fumarate", ("0.5", "mg", "5", "mL"), BOTH_FORMS, False),
    (("0.7", "mg", "1", "mL"), "clemastine", ("0.805", "mg", "1", "mL"), SALT_FIRST, False),
    # two amounts side by side that the label does not equate
    (("0.67", "mg", "5", "mL"), "clemastine", ("0.5", "mg", "5", "mL"), "Each 5 mL contains clemastine 0.5 mg and clemastine fumarate 0.67 mg.", False)])
def test_salt_and_base_match_only_when_the_label_equates_them(case, good, key, name, said, line, ok):
    fields = ("value", "unit", "per_value", "per_unit")
    case["text"] = line
    case["gold"]["ingredients"] = [dict(zip(fields, key, strict=True), names=["clemastine", "clemastine fumarate", "clemastine sodium"])]
    good["products"][0]["ingredients"][0].update(dict(zip(fields, said, strict=True)), name=name)
    assert (statuses(case, good) == ["correct"]) is ok
    old = [i.status for i in score_document(case, {"extraction": good}, strict=True)["items"] if i.field == "ingredient_strength"]
    assert old == ["value_error"]


@pytest.mark.parametrize(("volume", "ok"), [("5 mL", True), ("10 mL", False)])
def test_a_vial_matches_the_mixed_liquid_when_the_label_gives_the_sum(case, good, volume, ok):
    case["text"] = f"digoxin 10 mg/vial. Transfer {volume} of Sterile Water to the vial and mix to obtain a solution yielding 2 mg/mL."
    case["gold"]["dosage_forms"] = ["INJECTION, POWDER, FOR SOLUTION"]
    case["gold"]["ingredients"][0].update(value="2", unit="mg")
    good["products"][0]["ingredients"][0].update(value="10", unit="mg", per_value="1", per_unit="each")
    assert (statuses(case, good) == ["correct"]) is ok


def test_a_key_the_label_never_prints_is_unsettled_and_still_counts_at_the_gate(case, good):
    case["gold"]["ingredients"][0]["value"] = "5"  # the label says 50 mcg/mL
    assert statuses(case, good) == ["unsettled"]
    r = score_run([case], {"d1": {"extraction": good}})
    v = r["verification"]
    assert (v["silent_wrong_docs"], v["unsettled_docs"], v["strict"]["silent_wrong_docs"]) == (0, 1, 1)
    assert v["wrong_or_unsettled_ci95"][0] > 0 and r["fields"]["ingredient_strength"]["f1"] == 0
    good["products"][0]["ingredients"][0]["value"] = "777"  # printed nowhere either
    assert statuses(case, good) == ["value_error"]


def test_cross_references_are_not_contraindications(case, good):
    case["gold"]["contraindications"] += " [see Warnings and Precautions ( 5.2 ) and Adverse Reactions ( 6.2 )]"
    assert score_document(case, {"extraction": good})["contraindications_recall"] == 1
    assert score_document(case, {"extraction": good}, strict=True)["contraindications_recall"] < 1
