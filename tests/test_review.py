import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parents[1] / "evals"))
import review


@pytest.fixture
def files(tmp_path, good, text):
    cases, run = tmp_path / "cases.jsonl", tmp_path / "run.jsonl"
    good["products"][0]["dosage_form"] = {"value": "Tablets", "quote": "Tablets"}  # a wrong strength on a liquid is caught by rule VOL-02
    bad = json.loads(json.dumps(good))
    bad["products"][0]["ingredients"][0]["unit"] = "mg"
    records = {f"d{i}": good for i in range(5)} | {"blocked": bad}
    cases.write_text("".join(json.dumps({"doc_id": d, "text": text, "gold": {"secret": "KEY"}}) + "\n" for d in records))
    run.write_text("".join(json.dumps({"doc_id": d, "extraction": x}) + "\n" for d, x in records.items()))
    return ["--cases", str(cases), "--run", str(run), "--out", str(tmp_path / "out")], tmp_path / "out"


def test_the_sheet_holds_released_records_only_and_never_the_key(files):
    args, out = files
    assert review.main(["sheet", *args, "--size", "50", "--seed", "a"]) == 0
    sheet = (out / "sheet.md").read_text()
    assert sheet.count("\n## ") == 5 and "blocked" not in sheet and "KEY" not in sheet and "[[" in sheet


def test_a_planted_error_passes_every_rule_and_is_named_only_by_check(files, capsys):
    args, out = files
    review.main(["sheet", *args, "--size", "5", "--seed", "a", "--plant", "1"])
    (number, what), = json.loads((out / "planted.json").read_text()).items()
    assert what not in (out / "sheet.md").read_text() + capsys.readouterr().out
    assert review.main(["check", "--out", str(out), "--found", number]) == 0
    assert review.main(["check", "--out", str(out), "--found", "none"]) == 1 and "MISSED" in capsys.readouterr().out


def test_too_few_records_to_plant_errors_in_ends_quickly_and_says_so(files, capsys, monkeypatch):
    """It used to try 5,000 times, which took minutes on a short run and then failed."""
    args, out = files
    calls, real = [], review._verdict
    monkeypatch.setattr(review, "_verdict", lambda *a: calls.append(1) or real(*a))
    assert review.main(["sheet", *args, "--size", "2", "--seed", "a", "--plant", "3"]) == 0
    assert "of 3 errors could be planted" in capsys.readouterr().out
    assert len(json.loads((out / "planted.json").read_text())) <= 2 and len(calls) < 100
