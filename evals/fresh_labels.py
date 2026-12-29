"""Draw development labels that no rule or prompt was tuned on.

    uv run python evals/fresh_labels.py --size 50 --name fresh-1

Same source, order, strata and checks as the main sample. Only development-side ingredients, and none that is in an earlier
development sample. The test split is not read. Writes manifests/NAME.jsonl and data/dev/NAME.jsonl.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from collections import Counter
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from functools import partial
from pathlib import Path

from lxml import etree

from labelproof import dailymed as d


def _look(work: Path, row: dict) -> dict | None:
    """The label's description, if it is on the development side."""
    path = d.cached(work / "xml" / f"{row['setid']}.xml", f"{d.BASE}/services/v2/spls/{row['setid']}.xml", b"<?xml")
    try:
        root = d.parse(path) if path else None
        info = d.describe(root) if root is not None else None
    except (ValueError, AttributeError, etree.XMLSyntaxError):
        return None
    if info is None or d.split_of(info["ingredients"]) != "dev":
        return None
    return {"doc_id": row["setid"], "version": root.find("h:versionNumber", d.NS).get("value"), "split": "dev", **info,
            "xml_sha256": hashlib.sha256(path.read_bytes()).hexdigest()}


def _with_pdf(work: Path, c: dict) -> dict | None:
    pdf = d.cached(work / "pdf" / f"{c['doc_id']}.pdf", f"{d.BASE}/downloadpdffile.cfm?setId={c['doc_id']}", b"%PDF")
    if pdf is None:
        return None
    text = d.pdf_text(pdf)
    try:
        d.remove_product_data(text)
    except ValueError:
        return None
    if not d.versions_match(d.parse(work / "xml" / f"{c['doc_id']}.xml"), text):
        return None
    return c | {"pdf_sha256": hashlib.sha256(pdf.read_bytes()).hexdigest()}


def draw(work: Path, manifests: Path, size: int, name: str) -> list[dict]:
    seen = set(d.SEEN)
    for m in manifests.glob("*.jsonl"):
        if m.stem == "dev" or (m.stem.startswith("fresh-") and m.stem != name):
            seen |= {i for line in m.read_text(encoding="utf-8").splitlines() for i in json.loads(line)["ingredients"]}
    need = {cell: size // len(d.CELLS) + (i < size % len(d.CELLS)) for i, cell in enumerate(d.CELLS)}
    order = sorted(json.loads((work / "index.json").read_text(encoding="utf-8"))["labels"], key=lambda r: d._digest("order", r["setid"]))
    used, chosen, pos = Counter(), [], 0
    with ThreadPoolExecutor(d.WORKERS) as pool:
        while any(need.values()) and pos < len(order):
            open_forms = {cell.split("/")[0] for cell, n in need.items() if n}
            batch = []
            while len(batch) < 80 and pos < len(order):
                guess = d.form_group([order[pos]["title"].rsplit("[", 1)[0]])
                # "SOLUTION" in a title may be oral or not, so it is looked at for both groups.
                if open_forms & ({guess, "other"} if guess == "oral_liquid" else {guess}):
                    batch.append(order[pos])
                pos += 1
            for c in filter(None, pool.map(partial(_look, work), batch)):  # map keeps the order, so the draw is repeatable
                if not need[c["stratum"]] or seen & set(c["ingredients"]) or any(used[i] >= d.PER_INGREDIENT for i in c["ingredients"]):
                    continue
                if full := _with_pdf(work, c):
                    need[c["stratum"]] -= 1
                    used.update(c["ingredients"])
                    chosen.append(full)
            print(f"looked at {pos}, chosen {len(chosen)}, needed {({k: v for k, v in need.items() if v})}", flush=True)
    return sorted(chosen, key=lambda c: c["doc_id"])


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--size", type=int, default=50)
    ap.add_argument("--name", default="fresh-1")
    ap.add_argument("--work", type=Path, default=Path("data/dailymed"))
    a = ap.parse_args()
    rows = draw(a.work, Path("manifests"), a.size, a.name)
    Path("manifests", f"{a.name}.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    with ProcessPoolExecutor() as pool:
        lines = list(pool.map(partial(d._case, a.work), rows, chunksize=4))
    d.save(Path("data/dev") / f"{a.name}.jsonl", ("\n".join(lines) + "\n").encode())
    print(f"{len(rows)} labels")


if __name__ == "__main__":
    main()
