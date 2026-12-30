"""Put a stored run's answers through today's repairs and rules, without a model.

    uv run python evals/replay.py --cases CASES --run runs/OLD.jsonl --out runs/NEW.jsonl

For before-and-after figures on the same labels. A label that was held back stays held back, because some reasons for that
(a cut-off answer, parts that disagree) are not in a stored run. So a replay can show new catches and new repairs, not new releases.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from score import read_jsonl

from labelproof.guardrails import Verdict, verify
from labelproof.models import Extraction
from labelproof.repair import repair


def replay(case: dict, pred: dict) -> dict:
    if not pred.get("extraction"):
        return pred
    raw = pred["extraction"]
    x = Extraction.model_validate(json.loads(raw) if isinstance(raw, str) else raw)
    repair(x, case["text"], case.get("drawn_boxes"))
    payload = x.model_dump()
    blocked = verify(payload, case["text"], drawn_boxes=case.get("drawn_boxes")).verdict is Verdict.DEAD_LETTER
    return pred | {"extraction": payload, "dead_letter": bool(pred.get("dead_letter")) or blocked}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--cases", type=Path, required=True)
    ap.add_argument("--run", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args()
    cases = {c["doc_id"]: c for c in read_jsonl(a.cases)}
    rows = [(p, replay(cases[p["doc_id"]], p)) for p in read_jsonl(a.run) if p["doc_id"] in cases]
    a.out.write_text("".join(json.dumps(new, ensure_ascii=False) + "\n" for _, new in rows), encoding="utf-8")
    held = sum(new.get("dead_letter", False) and not old.get("dead_letter", False) for old, new in rows)
    print(f"{len(rows)} labels replayed, {held} newly held back")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
