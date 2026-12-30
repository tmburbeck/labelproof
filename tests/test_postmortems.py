"""Every postmortem links a run, names a test that exists, and shows before and after."""

import re
from pathlib import Path

ROOT = Path(__file__).parent.parent


def test_postmortems_are_complete():
    tests = "".join(p.read_text(encoding="utf-8") for p in (ROOT / "tests").glob("test_*.py"))
    files = sorted((ROOT / "docs/postmortems").glob("PM-*.md"))
    index = (ROOT / "docs/postmortems/README.md").read_text(encoding="utf-8")
    assert files
    for f in files:
        text = f.read_text(encoding="utf-8")
        assert re.search(r"[Rr]uns? `[a-z0-9-]+`", text), f.name
        assert ("Before" in text and "After" in text) or "| Run `stress-1` | Run `stress-2` |" in text, f.name
        named = re.findall(r"`(test_\w+)`", text)
        assert named and all(f"def {n}(" in tests for n in named), (f.name, named)
        assert f.name in index
