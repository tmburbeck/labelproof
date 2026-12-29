"""Damage every strength the scorer calls correct, and count what the old and the new scorer say about it.

    uv run python evals/scorer_damage.py runs/fresh2-v7.jsonl data/dev/fresh-2.jsonl 0 8

The last two arguments pick a slice, so slices can run side by side. Development runs only.
"""

from __future__ import annotations

import copy
import json
import sys
from collections import Counter
from decimal import Decimal
from pathlib import Path

from labelproof.scoring import CORRECT, SPURIOUS_GROUNDED, UNSETTLED, score_document
from labelproof.units import UnitError, find_quantities, parse_number

SWAP = {"mg": "mcg", "mcg": "mg", "g": "mg", "%": "mg"}
FIELDS = ("value", "unit", "per_value", "per_unit")
MAX_OTHER = 25


def read(path: str) -> list[dict]:
    return [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines()]


def strengths(case: dict, pred: dict, strict: bool) -> set[str]:
    return {i.status for i in score_document(case, pred, strict=strict)["items"] if i.field == "ingredient_strength"}


def verdict(statuses: set[str]) -> str:
    return "unsettled" if UNSETTLED in statuses else "accepted" if statuses <= {CORRECT, SPURIOUS_GROUNDED} else "wrong"


def damages(text: str, item: dict):
    try:
        yield "ten times", {"value": str(parse_number(item["value"]) * Decimal(10))}
    except UnitError:
        return
    yield "other unit", {"unit": SWAP.get(item["unit"], "mg")}
    seen = dict.fromkeys((str(q.value), q.unit, str(q.per_value) if q.per_value else None, q.per_unit)
                         for q in (m.quantity for m in find_quantities(text)) if q.unit in SWAP)
    for values in list(seen)[:MAX_OTHER]:
        yield "other amount on the label", dict(zip(FIELDS, values, strict=True))


def main(run: str, cases: str, part: str = "0", parts: str = "1") -> None:
    by_id = {c["doc_id"]: c for c in read(cases)}
    counts: Counter = Counter()
    for pred in read(run)[int(part)::int(parts)]:
        case = by_id.get(pred["doc_id"])
        if not case or not isinstance(pred["extraction"], dict) or strengths(case, pred, False) != {CORRECT}:
            continue
        for kind, change in damages(case["text"], pred["extraction"]["products"][0]["ingredients"][0]):
            bad = copy.deepcopy(pred)
            item = bad["extraction"]["products"][0]["ingredients"][0]
            item.update(change)
            old, new = (verdict(strengths(case, bad, strict)) for strict in (True, False))
            counts[kind, old, new] += 1
            if old != new:
                print(f"{pred['doc_id'][:8]} {old} -> {new}: {item['name']} {[item[f] for f in FIELDS]}")
    for (kind, old, new), n in sorted(counts.items()):
        print(f"{n:5} {kind}: scorer 1 {old}, scorer 2 {new}")


if __name__ == "__main__":
    main(*sys.argv[1:])
