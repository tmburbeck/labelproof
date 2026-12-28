"""Table benchmark: tables from two-column PubMed Central PDFs, with truth from the paired XML.

    python -m labelproof.pmc --work data/pmc --manifests manifests --tables 100

Papers come from the official PMC open-data bucket. Only CC0 and CC BY papers are used.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import re
import subprocess
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from lxml import etree

from .dailymed import Gone, cached, fetch

BASE = "https://pmc-oa-opendata.s3.amazonaws.com"
SEED = "labelproof-tables-1"
LICENCES = {"CC0", "CC BY"}
MAX_PER_PAPER = 2


def cell_text(e: etree._Element) -> str:
    """Visible text. Formulas carry their LaTeX source beside the rendered form; that is not on the page."""
    parts = []

    def walk(n: etree._Element) -> None:
        if n.tag != "tex-math":
            parts.append(n.text if isinstance(n.tag, str) and n.text else "")
            parts.append(" " if n.tag == "break" else "")
            for c in n:
                walk(c)
                parts.append(c.tail or "")

    walk(e)
    return re.sub(r"\s+", " ", "".join(parts)).strip()


def _fill(row: list[str], pending: dict[int, tuple[int, str]]) -> None:
    """Append cells that a rowspan carries down from the rows above."""
    while len(row) in pending:
        left, text = pending.pop(len(row))
        if left > 1:
            pending[len(row)] = (left - 1, text)
        row.append(text)


def expand(table: etree._Element) -> list[list[str]]:
    """Rows with every rowspan and colspan written out. Raises ValueError on a span that is not a number."""
    rows: list[list[str]] = []
    pending: dict[int, tuple[int, str]] = {}  # column -> (rows left, text) from a rowspan above
    for tr in table.iterfind(".//tr"):
        row: list[str] = []
        for c in tr:
            if c.tag not in ("td", "th"):
                continue
            _fill(row, pending)
            cs, rs = int(c.get("colspan") or 1), int(c.get("rowspan") or 1)
            for _ in range(cs):
                if rs > 1:
                    pending[len(row)] = (rs - 1, cell_text(c))
                row.append(cell_text(c))
        _fill(row, pending)
        rows.append(row)
    return rows


def grid(table: etree._Element) -> tuple[list[list[str]], int] | None:
    """Rows and the number of header rows, or None if the table is malformed."""
    try:
        rows = expand(table)
    except ValueError:
        return None
    if not rows or len({len(r) for r in rows}) != 1:
        return None
    return rows, len(table.findall("./thead/tr"))


def usable(rows: list[list[str]], head: int) -> bool:
    """A table whose errors would matter: a header, several rows and columns, mostly numeric body."""
    if not head or not (4 <= len(rows) - head <= 40 and 3 <= len(rows[0]) <= 12):
        return False
    body = [c for r in rows[head:] for c in r[1:] if c]
    return len(body) >= 8 and sum(len(c) <= 40 and any(ch.isdigit() for ch in c) for c in body) / len(body) >= 0.5


def two_column(pdf: Path) -> bool:
    """True if most text pages have lines starting in both halves with an empty gutter between them."""
    out = subprocess.run(["pdftotext", "-bbox-layout", str(pdf), "-"], capture_output=True, text=True, encoding="utf-8", check=True).stdout
    root = etree.fromstring(out.encode(), etree.XMLParser(recover=True))
    yes = total = 0
    for page in root.iter("{*}page"):
        mid = float(page.get("width")) / 2
        lines = [(float(e.get("xMin")), float(e.get("xMax"))) for e in page.iter("{*}line")]
        if len(lines) < 40:
            continue
        total += 1
        left = sum(b <= mid + 6 for _, b in lines)
        right = sum(a >= mid - 6 for a, _ in lines)
        yes += left > 0.25 * len(lines) and right > 0.25 * len(lines) and left + right > 0.75 * len(lines)
    return total >= 2 and yes / total >= 0.5


def candidate(n: int) -> str | None:
    """First paper at or after a random PMC number."""
    keys = re.findall(r"<Key>([^<]+)</Key>", fetch(f"{BASE}/?list-type=2&max-keys=1&start-after=PMC{n}").decode())
    return keys[0].split("/")[0] if keys else None


def examine(work: Path, n: int) -> tuple[str, dict | None]:
    try:
        pid = candidate(n)
        if pid is None:
            return "no paper", None
        meta = json.loads(fetch(f"{BASE}/{pid}/{pid}.json"))
        if meta.get("license_code") not in LICENCES or meta.get("is_retracted") or meta.get("is_historical_ocr"):
            return "licence, retracted or scanned", None
        if not meta.get("pdf_url") or not meta.get("xml_url"):
            return "no PDF or XML", None
        xml = cached(work / f"{pid}.xml", f"{BASE}/{pid}/{pid}.xml", b"<")
        if xml is None:
            return "no PDF or XML", None
        root = etree.parse(str(xml), etree.XMLParser(resolve_entities=False, no_network=True, huge_tree=True))
        tables = []
        for wrap in root.iter("table-wrap"):
            found = wrap.findall(".//table")
            g = grid(found[0]) if len(found) == 1 else None
            if g and usable(*g):
                tables.append({"label": cell_text(wrap.find("label")) if wrap.find("label") is not None else "",
                               "rows": g[0], "header_rows": g[1]})
        if not tables:
            return "no suitable table", None
        pdf = cached(work / f"{pid}.pdf", f"{BASE}/{pid}/{pid}.pdf", b"%PDF")
        if pdf is None:
            return "no PDF or XML", None
        if not two_column(pdf):
            return "not two-column", None
        return "used", {"paper": pid, "licence": meta["license_code"], "doi": meta.get("doi"), "citation": meta.get("citation"),
                        "pdf_sha256": hashlib.sha256(pdf.read_bytes()).hexdigest(), "tables": tables}
    except (Gone, ValueError, etree.XMLSyntaxError, subprocess.CalledProcessError):
        return "unreadable", None


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--work", type=Path, default=Path("data/pmc"))
    ap.add_argument("--manifests", type=Path, default=Path("manifests"))
    ap.add_argument("--tables", type=int, default=100)
    a = ap.parse_args(argv)
    rng = random.Random(SEED)
    chosen: list[dict] = []
    seen: set[str] = set()
    why: Counter = Counter()
    with ThreadPoolExecutor(8) as pool:
        while len(chosen) < a.tables and sum(why.values()) < 6000:
            batch = [rng.randrange(6_000_000, 12_500_000) for _ in range(80)]
            for reason, paper in pool.map(lambda n: examine(a.work, n), batch):
                why[reason] += 1
                if paper is None or paper["paper"] in seen:
                    continue
                seen.add(paper["paper"])
                tables = paper.pop("tables")
                for i in sorted(rng.sample(range(len(tables)), min(MAX_PER_PAPER, len(tables)))):
                    chosen.append({"table_id": f"{paper['paper']}#{i}", **paper, **tables[i]})
            print(f"{len(chosen)} tables from {len(seen)} papers {dict(why)}", file=sys.stderr, flush=True)
    chosen = chosen[:a.tables]
    a.manifests.mkdir(parents=True, exist_ok=True)
    (a.manifests / "tables.jsonl").write_text("".join(json.dumps(c, ensure_ascii=False) + "\n" for c in chosen), encoding="utf-8")
    print(f"{len(chosen)} tables, {len({c['paper'] for c in chosen})} papers")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
