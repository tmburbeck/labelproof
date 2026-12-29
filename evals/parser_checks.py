"""The two smaller checks behind ADR-001, rebuilt from stored parser output.

    python evals/parser_checks.py labels   # quantities kept on eight dev labels; needs data/dailymed/xml
    python evals/parser_checks.py digits   # numbers changed in table cells; needs runs/parsers
"""

from __future__ import annotations

import gzip
import json
import re
import sys
from pathlib import Path

from labelproof.spl import narrative_text, parse
from labelproof.tablescore import _norm_grid, cell_f1
from labelproof.units import find_quantities

NUM = re.compile(r"\d+(?:\.\d+)?")


def labels() -> None:
    print("| Parser | Quantities kept | Seconds per label |\n|---|---|---|")
    for path in sorted(Path("evals/results/label-text").glob("*.gz")):
        rows = [json.loads(line) for line in gzip.decompress(path.read_bytes()).splitlines()]
        kept = total = 0
        for r in rows:
            truth = narrative_text(parse(next(Path("data/dailymed/xml").glob(r["id"] + "*.xml"))))
            want = {str(m.quantity) for m in find_quantities(truth)}
            have = {str(m.quantity) for m in find_quantities(r["text"].replace("**", ""))}
            kept, total = kept + len(want & have), total + len(want)
        print(f"| {path.name.split('.')[0]} | {kept} of {total} | {sum(r['s'] for r in rows) / len(rows):.1f} |")


def digits() -> None:
    """Cells with the same row label and column header as the truth, but a different number."""
    tables = [json.loads(line) for line in Path("manifests/tables.jsonl").read_text(encoding="utf-8").splitlines()]
    for name in ("docling", "marker-ocr"):
        papers = {r["paper"]: r for r in map(json.loads, Path(f"runs/parsers/{name}.jsonl").read_text(encoding="utf-8").splitlines()[1:])}
        cells, wrong = 0, []
        for t in tables:
            truth, h = _norm_grid(t["rows"]), t["header_rows"]
            got = max((_norm_grid(g) for g in papers[t["paper"]]["tables"]), key=lambda g: cell_f1(truth, g), default=[])
            if cell_f1(truth, got) < 0.6:
                continue
            names, heads = [r[0] for r in truth[h:]], truth[h - 1]
            for r in truth[h:]:
                match = [x for x in got if x and x[0] == r[0]]
                if not r[0] or names.count(r[0]) > 1 or len(match) != 1:
                    continue
                for c in range(1, len(r)):
                    cols = [k for k in range(len(match[0])) if any(k < len(x) and x[k] == heads[c] for x in got[:4])]
                    if not heads[c] or heads.count(heads[c]) > 1 or len(cols) != 1 or not NUM.search(r[c]):
                        continue
                    cells += 1
                    value = match[0][cols[0]]
                    if NUM.search(value) and NUM.findall(value) != NUM.findall(r[c]):
                        wrong.append((t["table_id"], r[c], value))
        print(f"{name}: {cells} aligned cells, {len(wrong)} differ")
        for w in wrong:
            print("  ", *w, sep=" | ")


if __name__ == "__main__":
    {"labels": labels, "digits": digits}[sys.argv[1]]()
