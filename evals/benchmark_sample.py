"""Pick the benchmark labels by the rule fixed in docs/LIMITATIONS.md before any model saw a test label.

    python evals/benchmark_sample.py --cases data/test/cases.jsonl --size 150 --out data/test/benchmark-150.jsonl

Prints counts and a fingerprint of the chosen ids, never the labels, so nobody tunes on what they read here.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

SEED = "labelproof-5.1:"


def order(doc_id: str) -> str:
    return hashlib.sha256((SEED + doc_id).encode()).hexdigest()


def pick(cases: list[dict], size: int) -> list[dict]:
    if len({c["doc_id"] for c in cases}) != len(cases):
        raise ValueError("a label appears twice")
    if size > len(cases):
        raise ValueError(f"asked for {size} of {len(cases)} labels")
    return sorted(cases, key=lambda c: order(c["doc_id"]))[:size]


def readable(case: dict) -> dict:
    """The replacement `dailymed.source_text` makes. The stored benchmark is older than that fix, and PostgreSQL cannot store NUL."""
    return case | {"text": case["text"].replace("\0", "\ufffd"),
                   "drawn_boxes": [b.replace("\0", "\ufffd") for b in case.get("drawn_boxes") or []]}


def fingerprint(cases: list[dict]) -> str:
    return hashlib.sha256("\n".join(c["doc_id"] for c in cases).encode()).hexdigest()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--cases", type=Path, required=True)
    ap.add_argument("--size", type=int, required=True)
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args()
    cases = [json.loads(line) for line in a.cases.open(encoding="utf-8")]
    chosen = pick(cases, a.size)
    changed = sum(readable(c)["text"] != c["text"] for c in chosen)
    with a.out.open("w", encoding="utf-8") as f:
        f.writelines(json.dumps(readable(c), ensure_ascii=False) + "\n" for c in chosen)
    print(f"{len(chosen)} of {len(cases)} labels, ids {fingerprint(chosen)[:16]}, unreadable characters replaced in {changed}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
