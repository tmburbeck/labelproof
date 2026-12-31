"""The README's charts show the published numbers, and the stored files are the ones the script draws."""

import re
import sys
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT / "evals"))
import charts


def test_the_stored_charts_are_current_and_shown_in_the_readme():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    for name, svg in charts.files().items():
        assert (charts.OUT / name).read_text(encoding="utf-8") == svg, f"{name}: run evals/charts.py"
        assert f"docs/images/{name}" in readme


def test_the_charts_use_the_published_numbers():
    results = (ROOT / "docs/RESULTS.md").read_text(encoding="utf-8")
    spec = (ROOT / "docs/architecture/GUARDRAILS-SPEC.md").read_text(encoding="utf-8")
    size = {150: "Small free model, 150", 50: "Small against larger", 40: "The new rules on 40"}
    for name, note, full, part, held, wrong in charts.RUNS:
        section = results.split("## " + size[full + part + held])[1].split("\n## ")[0]
        for label, n in (("Released in full", full), ("Released without doses", part), ("Held back", held)):
            row = next(line for line in section.splitlines() if line.startswith(f"| {label}"))
            assert re.search(rf"\| {n}\b", row), (name, note, label)
        assert f"{wrong} of {full + part}" in section, (name, note)
    for name, _, *pairs in charts.FAULTS:
        for caught, planted in filter(None, pairs):
            assert f"{caught:,} / {planted:,}" in spec, name
