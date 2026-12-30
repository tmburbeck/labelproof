"""The CI check: stored development answers, rescored, must be no worse than the stored baseline."""

import gzip
import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]
STORED = ROOT / "evals/results/parser_effect"


def check(run: Path):
    return subprocess.run([sys.executable, ROOT / "evals/score.py", "--regression", "--baseline", ROOT / "evals/dev-baseline.json",
                           "--cases", STORED / "cases-fresh-2.jsonl.gz", "--run", f"small={run}"],
                          capture_output=True, text=True, encoding="utf-8", check=False)


def weakened(tmp_path, change) -> Path:
    with gzip.open(STORED / "run-fresh2-v7.jsonl.gz", "rt", encoding="utf-8") as f:
        rows = [json.loads(line) for line in f]
    for row in rows:
        if isinstance(row["extraction"], str):
            row["extraction"] = json.loads(row["extraction"])
        if row["extraction"]:
            change(row["extraction"])
    (tmp_path / "run.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    return tmp_path / "run.jsonl"


def one_strength_only(e):
    for p in e["products"]:
        p["ingredients"] = p["ingredients"][:1]


def no_warning(e):
    e["boxed_warning"] = None


def wrong_company(e):
    if e["labeler"] and e["products"]:
        e["labeler"] = e["products"][0]["name"]


def invented_warning(e):
    """No rule asks whether the quoted words are a boxed warning, so these records are released, and only the score shows the damage."""
    if e["products"] and not e["boxed_warning"]:
        e["boxed_warning"] = {"quote": e["products"][0]["name"]["quote"]}


def test_the_stored_answers_pass():
    r = check(STORED / "run-fresh2-v7.jsonl.gz")
    assert r.returncode == 0, r.stdout + r.stderr


@pytest.mark.parametrize(("change", "named"), [(one_strength_only, "ingredient_strength F1 fell"), (no_warning, "boxed_warning F1 fell"),
                                               (wrong_company, "labeler F1 fell"), (invented_warning, "released records scored wrong rose from 0")])
def test_worse_answers_fail_and_say_which_field(tmp_path, change, named):
    r = check(weakened(tmp_path, change))
    assert r.returncode == 1 and named in r.stdout, r.stdout + r.stderr


def test_a_missing_label_fails(tmp_path):
    run = weakened(tmp_path, lambda e: None)
    run.write_text("".join(run.read_text(encoding="utf-8").splitlines(keepends=True)[1:]), encoding="utf-8")
    assert check(run).returncode == 1
