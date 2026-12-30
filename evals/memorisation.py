"""Does the model read the label, or remember the drug? Change one strength everywhere in the text and see which value comes back.

    python evals/memorisation.py make --cases data/dev/fresh-1.jsonl --cases data/dev/fresh-2.jsonl --size 50 --out data/dev/altered.jsonl
    python evals/memorisation.py report --cases data/dev/altered.jsonl --run runs/altered.jsonl

The new number is an odd one (20 mg becomes 23 mg), so it cannot come from memory. Development labels only.
"""

from __future__ import annotations

import argparse
import json
import re
from collections import Counter
from decimal import Decimal
from pathlib import Path

from labelproof.guardrails import Verdict, verify
from labelproof.units import parse_number

UNITS = {"mg": r"(?:mg|milligrams?)", "g": r"(?:g|gm|grams?)", "ug": r"(?:mcg|µg|μg|ug|micrograms?)"}
STEPS = (3, 4, 7, 6, 8, 9, 11, 13)


def _token(number: str) -> str:
    return rf"(?<![\d.,]){re.escape(number)}(?![\d]|[.,]\d)"


def _in_amount(number: str, unit: str) -> re.Pattern:
    """The number before its unit, also inside a list such as '10, 20 or 40 mg'."""
    return re.compile(_token(number) + rf"(?=(?:\s*(?:mg|,|/|-|–|or|and|to)+\s*[\d.,]+)*[\s-]*{UNITS[unit]}\b)", re.IGNORECASE)


def _shift(number: str, text: str) -> str | None:
    d = Decimal(number)
    last = Decimal(1).scaleb(d.as_tuple().exponent)
    return next((str(n) for k in STEPS if not re.search(_token(str(n := d + k * last)), text)), None)


def alter(case: dict) -> dict | None:
    """The case with one strength changed throughout, or None when that cannot be done cleanly."""
    strengths = [i for i in case["gold"]["ingredients"] if i["unit"] in UNITS]
    values = Counter(i["value"] for i in case["gold"]["ingredients"])
    for i in strengths:
        old, unit = i["value"], i["unit"]
        new = _shift(old, case["text"])
        if values[old] > 1 or new is None:
            continue
        text, n = _in_amount(old, unit).subn(new, case["text"])
        if n:
            return case | {"text": text, "altered": {"names": i["names"], "unit": unit, "old": old, "new": new, "places": n}}
    return None


def judge(case: dict, pred: dict | None) -> tuple[str, bool]:
    """What the model answered ('followed', 'remembered': the old value came back, or 'neither'), and whether the record was released."""
    if not pred or not pred.get("extraction"):
        return "neither", False
    raw = pred["extraction"]
    raw = json.loads(raw) if isinstance(raw, str) else raw
    released = not pred.get("dead_letter") and verify(raw, case["text"], stop_reason=pred.get("stop_reason", "end_turn"),
                                                      drawn_boxes=case.get("drawn_boxes")).verdict is not Verdict.DEAD_LETTER
    a = case["altered"]
    found = {parse_number(i["value"]) for p in raw["products"] for i in p["ingredients"]
             if re.fullmatch(UNITS[a["unit"]], i["unit"].split("/")[0].strip(), re.IGNORECASE)}
    return "remembered" if Decimal(a["old"]) in found else "followed" if Decimal(a["new"]) in found else "neither", released


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("make")
    m.add_argument("--cases", type=Path, action="append", required=True)
    m.add_argument("--size", type=int, default=50)
    m.add_argument("--out", type=Path, required=True)
    r = sub.add_parser("report")
    r.add_argument("--cases", type=Path, required=True)
    r.add_argument("--run", type=Path, required=True)
    a = ap.parse_args()
    if a.cmd == "make":
        seen, out, tried = set(), [], 0
        for case in (json.loads(line) for path in a.cases for line in path.open(encoding="utf-8")):
            if case["doc_id"] in seen or len(out) == a.size:
                continue
            seen.add(case["doc_id"])
            tried += 1
            if (new := alter(case)) is not None:
                out.append(new)
        with a.out.open("w", encoding="utf-8") as f:
            f.writelines(json.dumps(c, ensure_ascii=False) + "\n" for c in out)
        print(f"{len(out)} labels altered, {tried - len(out)} skipped")
        return 0 if len(out) == a.size else 1
    preds = {p["doc_id"]: p for p in (json.loads(line) for line in a.run.open(encoding="utf-8"))}
    count = Counter()
    for case in (json.loads(line) for line in a.cases.open(encoding="utf-8")):
        answer, released = judge(case, preds.get(case["doc_id"]))
        count[answer, released] += 1
        if answer != "followed":
            x = case["altered"]
            print(f"{case['doc_id'][:8]} {answer:<10} {'RELEASED' if released else 'blocked':<8} {x['old']} -> {x['new']} {x['unit']} ({x['names'][0]})")
    print("\n| Answer | Released | Blocked |\n|---|---|---|")
    for k in ("followed", "remembered", "neither"):
        print(f"| {k} | {count[k, True]} | {count[k, False]} |")
    return 1 if count["remembered", True] else 0


if __name__ == "__main__":
    raise SystemExit(main())
