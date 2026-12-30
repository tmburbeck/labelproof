"""Collect labels for the stress test: real PDFs, development-side ingredients only, the largest labels first.

    uv run python evals/stress_labels.py --size 2100

Leaves out the ingredients of the newest fresh sample, which is kept for testing new rules. Safe to stop and start again.
Writes manifests/stress.jsonl and data/stress/cases.jsonl, and prints how many labels were turned down and why.
"""

from __future__ import annotations

import argparse
import json
import re
from collections import Counter
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor, as_completed
from functools import partial
from pathlib import Path

from fresh_labels import _look, _with_pdf

from labelproof import dailymed as d

LARGEST = 100


FORM = r"\b(?:TABLET|CAPSULE|SOLUTION|SUSPENSION|INJECT|CREAM|OINTMENT|GEL|SYRUP|LIQUID|POWDER|PATCH|SPRAY|LOTION|AEROSOL|FILM|KIT|ELIXIR|GRANULE|SUPPOSITORY)"


def _likely_dev(title: str) -> bool:
    """Guess the side from the drug name in the title, to avoid downloading most of DailyMed. The XML decides."""
    m = re.search(r"\(([^)]+)\)", title)
    name = m.group(1) if m else re.split(FORM, title.rsplit("[", 1)[0], maxsplit=1)[0]
    name = re.sub(r"\b(hydrochloride|sodium|potassium|hcl|sulfate|tartrate|maleate|succinate|calcium|mesylate|er|extended|delayed|release)\b", " ", name.lower())
    names = [" ".join(n.split()) for n in re.split(r",| and ", name) if n.strip()]
    return bool(names) and d.split_of(names) == "dev"


def candidates(work: Path, held: set[str], held_ids: set[str], size: int) -> list[dict]:
    rows = [r for r in json.loads((work / "index.json").read_text(encoding="utf-8"))["labels"] if r["setid"] not in held_ids]
    rows = [r for r in rows if (work / "xml" / f"{r['setid']}.xml").exists() or _likely_dev(r["title"])]
    rows.sort(key=lambda r: d._digest("stress", r["setid"]))
    found: list[dict] = []
    with ThreadPoolExecutor(d.WORKERS) as pool:
        for n in range(0, len(rows), 200):
            found += [c for c in pool.map(partial(_look, work), rows[n:n + 200]) if c and not held & set(c["ingredients"])]
            print(f"looked at {n + 200} of {len(rows)}, {len(found)} usable", flush=True)
            if len(found) >= size * 1.6:
                break
    found.sort(key=lambda c: -(work / "xml" / f"{c['doc_id']}.xml").stat().st_size)
    return found[:LARGEST] + sorted(found[LARGEST:], key=lambda c: d._digest("stress", c["doc_id"]))


def _build(work: Path, out: Path, row: dict) -> None:
    path = out / "each" / f"{row['doc_id']}.json"
    if path.exists():
        return
    try:
        case = d._case(work, row)
    except Exception as e:  # noqa: BLE001 - any reason: a label that cannot be read stays in the test, and the pipeline must account for it
        key = d.answer_key(d.parse(work / "xml" / f"{row['doc_id']}.xml"))
        case = json.dumps({"doc_id": row["doc_id"], "version": row["version"], "stratum": row["stratum"], "source_sha256": row["pdf_sha256"],
                           "xml_sha256": row["xml_sha256"], "gold": key, "text": None, "parse_error": f"{type(e).__name__}: {e}"})
        print(row["doc_id"], "could not be read:", e, flush=True)
    d.save(path, case.encode())


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--size", type=int, default=2100)
    ap.add_argument("--hold-out", type=Path, default=Path("manifests/fresh-3.jsonl"))
    ap.add_argument("--work", type=Path, default=Path("data/dailymed"))
    ap.add_argument("--out", type=Path, default=Path("data/stress"))
    a = ap.parse_args()
    kept = [json.loads(line) for line in a.hold_out.read_text(encoding="utf-8").splitlines()]
    rows, count = [], Counter()
    todo = candidates(a.work, {i for r in kept for i in r["ingredients"]}, {r["doc_id"] for r in kept}, a.size)
    with ThreadPoolExecutor(d.WORKERS) as pool:
        for n in range(0, len(todo), 100):
            for row in pool.map(partial(_with_pdf, a.work), todo[n:n + 100]):
                count["used" if row else "turned down: no PDF, or the PDF and the XML are different versions"] += 1
                rows += [row] if row else []
            print(f"{len(rows)} labels with a PDF", flush=True)
            if len(rows) >= a.size:
                break
    rows = rows[:a.size]
    with ProcessPoolExecutor() as pool:
        jobs = [pool.submit(_build, a.work, a.out, r) for r in rows]
        for n, job in enumerate(as_completed(jobs), 1):
            job.result()
            if n % 100 == 0:
                print(f"{n} PDFs read", flush=True)
    rows.sort(key=lambda r: r["doc_id"])
    Path("manifests/stress.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    d.save(a.out / "cases.jsonl", b"".join((a.out / "each" / f"{r['doc_id']}.json").read_bytes() + b"\n" for r in rows))
    print(dict(count), f"\n{len(rows)} labels written")


if __name__ == "__main__":
    main()
