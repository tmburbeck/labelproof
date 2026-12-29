"""Does the PDF parser change what the model extracts? Same prompt, model and rules; only the text differs (plan item 2.4).

    python evals/parser_effect.py pdftotext --cases data/dev/fresh-2.jsonl --out data/dev/effect-pdftotext.jsonl
    python evals/parser_effect.py docling   --cases data/dev/fresh-2.jsonl --tables docling.jsonl --out data/dev/effect-docling.jsonl

`docling` keeps the pdfplumber text and writes each table a second time, as a grid, at the end of the section it stands in. DailyMed prints
the answer key as tables on the last pages, so a row is used only if every word in it is also in the text that the key was cut from.
Load each file into its own database, run it, and score the export against --cases, so quotes are checked against the pdfplumber text.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
from pathlib import Path

from labelproof.dailymed import LEAK_MARKERS, pdf_text, remove_product_data
from labelproof.sections import bodies

SECTIONS = ("supplied", "forms", "dosage")  # what the products and doses questions read
WORD = re.compile(r"[\w.%/-]+")


def with_tables(text: str, tables: list[list[list[str]]]) -> tuple[str, int]:
    """The text with each usable table written again at the end of its section, and how many were used."""
    at, grids, done = bodies(text), {}, set()
    for name in (n for n in SECTIONS if n in at):
        here = set(WORD.findall(text[slice(*at[name])]))
        for i, rows in enumerate(tables):
            kept = [r for r in rows if any(c.strip() for c in r) and set(WORD.findall(" ".join(r))) <= here]
            if i in done or len(kept) < max(2, 0.8 * len(rows)) or max(map(len, kept)) < 2:
                continue
            done.add(i)
            grids.setdefault(name, []).append("\n".join("| " + " | ".join(" ".join(c.split()) for c in r) + " |" for r in kept))
    out = text
    for name in sorted(grids, key=lambda n: -at[n][1]):  # from the back, so earlier positions stay true
        end = at[name][1]
        out = out[:end].rstrip("\n") + "\nTable, as a grid:\n" + "\n\n".join(grids[name]) + "\n" + out[end:]
    if LEAK_MARKERS.search(out):
        raise ValueError("answer key present in a table")
    return out, len(done)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("parser", choices=("pdftotext", "docling"))
    ap.add_argument("--cases", type=Path, required=True)
    ap.add_argument("--pdfs", type=Path, default=Path("data/dailymed/pdf"))
    ap.add_argument("--tables", type=Path, help="one JSON object per label: doc_id and tables, each table a list of rows")
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args()
    cases = [json.loads(line) for line in a.cases.read_text(encoding="utf-8").splitlines()]
    if a.parser == "pdftotext":
        version = subprocess.run(["pdftotext", "-v"], check=False, capture_output=True, text=True, encoding="utf-8").stderr.split()[2]
        for c in cases:
            c["text"] = remove_product_data(pdf_text(a.pdfs / f"{c['doc_id']}.pdf")).replace("\0", "\ufffd")
            c["text_source"] = f"pdftotext {version}"
    else:
        tables = {r["doc_id"]: [t["rows"] for t in r["tables"]] for r in map(json.loads, a.tables.read_text(encoding="utf-8").splitlines())}
        changed = []
        for c in cases:
            c["text"], used = with_tables(c["text"], tables[c["doc_id"]])
            c["text_source"] = "pdfplumber+docling 2.159.2"
            if used:  # an unchanged label would give the same answer again
                changed.append(c)
                print(f"{c['doc_id'][:8]} {used} tables")
        cases = changed
    a.out.write_text("".join(json.dumps(c, ensure_ascii=False) + "\n" for c in cases), encoding="utf-8")
    print(f"{len(cases)} labels")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
