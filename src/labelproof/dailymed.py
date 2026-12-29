"""Build the benchmark from DailyMed: index, stratified sample, version-matched PDFs, cases.

    python -m labelproof.dailymed index  --work data/dailymed
    python -m labelproof.dailymed sample --work data/dailymed --manifests manifests
    python -m labelproof.dailymed build  --work data/dailymed --manifests manifests

Every step can be stopped and restarted. Files on disk are complete or absent, never partial.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections import Counter
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from functools import partial
from importlib.metadata import version
from pathlib import Path

import pdfplumber
from lxml import etree

from .boxes import drawn_boxes
from .spl import LEAK_MARKERS, NS, answer_key, parse

BASE = "https://dailymed.nlm.nih.gov/dailymed"
RX = "34391-3"  # LOINC: human prescription drug label
SEED = "labelproof-2026-1"
WORKERS = 4
PER_INGREDIENT = 3
SIZES = {"test": 500, "dev": 50}
FORMS = ("oral_solid", "oral_liquid", "injection", "other")
CELLS = [f"{f}/{fmt}" for f in FORMS for fmt in ("current", "older")]
# Ingredients of the 16 labels the rules were developed on. They may only appear in dev.
SEEN = {"alprazolam", "amoxicillin", "clavulanic acid", "atorvastatin", "azithromycin anhydrous", "azithromycin",
        "diclofenac", "digoxin", "hydrochlorothiazide", "lisinopril", "lisinopril anhydrous", "lithium cation",
        "metformin", "metoprolol", "naproxen", "omeprazole", "phenytoin", "prednisone", "sertraline", "warfarin"}


class Gone(Exception):
    """The server says this item does not exist."""


def fetch(url: str, tries: int = 5) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "labelproof/0.1"})
    for n in range(tries):
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code in (404, 410):
                raise Gone(url) from None
            if e.code not in (429, 500, 502, 503, 504) or n == tries - 1:
                raise
        except (urllib.error.URLError, TimeoutError, ConnectionError):
            if n == tries - 1:
                raise
        time.sleep(2**n)
    raise AssertionError("unreachable")


def save(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".part")
    tmp.write_bytes(data)
    tmp.rename(path)


def cached(path: Path, url: str, magic: bytes) -> Path | None:
    """Download once. A missing label is remembered so a restart makes the same decisions."""
    gone = path.with_name(path.name + ".gone")
    if path.exists():
        return path
    if gone.exists():
        return None
    try:
        data = fetch(url)
        if data.strip() == b"None":  # DailyMed's reply, with status 200, when a label has no XML
            raise Gone(url)
    except Gone:
        save(gone, b"")
        return None
    if not data.lstrip()[:64].startswith(magic):
        raise ValueError(f"unexpected content from {url}: {data[:40]!r}")
    save(path, data)
    return path


def _digest(*parts: str) -> str:
    return hashlib.sha256("|".join((SEED, *parts)).encode()).hexdigest()


# Index ------------------------------------------------------------------------------------------

def index(work: Path) -> None:
    def page(n: int) -> dict:
        return json.loads(fetch(f"{BASE}/services/v2/spls.json?doctype={RX}&pagesize=100&page={n}"))

    first = page(1)
    total = first["metadata"]["total_pages"]
    with ThreadPoolExecutor(WORKERS) as pool:
        pages = [first, *pool.map(page, range(2, total + 1))]
    rows = {r["setid"]: r for p in pages for r in p["data"]}
    want = first["metadata"]["total_elements"]
    if len(rows) < want * 0.99:
        raise RuntimeError(f"index incomplete: {len(rows)} of {want}")
    out = {"db_published_date": first["metadata"]["db_published_date"],
           "labels": sorted(rows.values(), key=lambda r: r["setid"])}
    save(work / "index.json", json.dumps(out).encode())
    print(f"{len(rows)} labels in the index (server reported {want})")


# Sample -----------------------------------------------------------------------------------------

def form_group(forms: list[str]) -> str:
    text = " ".join(forms).upper()
    if "INJECT" in text:
        return "injection"
    if re.search(r"TABLET|CAPSULE", text):
        return "oral_solid"
    if re.search(r"SYRUP|ELIXIR|SOLUTION|SUSPENSION|LIQUID|CONCENTRATE", text):
        return "oral_liquid"
    return "other"


def describe(root: etree._Element) -> dict | None:
    """Stratum and ingredient identity of a label, or None if it cannot be a benchmark case."""
    key = answer_key(root)
    if not key["ingredients"] or not key["dosage_forms"] or not key["ndcs"]:
        return None
    group = form_group(key["dosage_forms"])
    if group == "oral_liquid" and not any("ORAL" in r for r in key["routes"]):
        group = "other"
    current = root.find(".//h:excerpt", NS) is not None
    moieties = {re.sub(r"\s+", " ", e.text or "").strip().lower() for e in
                root.iterfind(".//h:ingredientSubstance/h:activeMoiety/h:activeMoiety/h:name", NS)} - {""}
    return {
        "stratum": f"{group}/{'current' if current else 'older'}",
        "ingredients": sorted(moieties or {i["names"][0] for i in key["ingredients"]}),
        "boxed_warning": key["boxed_warning"], "strengths": len(key["ingredients"]),
        # Repackager labels name the source manufacturer's NDC.
        "repackager": root.find(".//h:asEquivalentEntity", NS) is not None,
    }


def split_of(ingredients: list[str]) -> str | None:
    """Assign by ingredient, so no drug is in both splits. Mixed combinations are not used."""
    sides = {"dev" if i in SEEN or int(_digest("split", i)[:8], 16) % 100 < 15 else "test" for i in ingredients}
    return sides.pop() if len(sides) == 1 else None


def quotas() -> dict[tuple[str, str], int]:
    out = {}
    for split, size in SIZES.items():
        for i, cell in enumerate(CELLS):
            out[split, cell] = size // len(CELLS) + (i < size % len(CELLS))
    return out


def pdf_text(path: Path) -> str:
    return subprocess.run(["pdftotext", str(path), "-"], capture_output=True, text=True, encoding="utf-8", check=True).stdout


def versions_match(root: etree._Element, text: str) -> bool:
    """The PDF ends with "Revised: M/YYYY", which must equal the month of the XML's effectiveTime."""
    stamp = root.find("h:effectiveTime", NS).get("value")
    found = re.findall(r"Revised:\s*(\d{1,2})/(\d{4})", text)
    return bool(found) and (int(found[-1][1]), int(found[-1][0])) == (int(stamp[:4]), int(stamp[4:6]))


def remove_product_data(text: str) -> str:
    """Drop the coded product tables that DailyMed appends. They are the answer key."""
    hit = LEAK_MARKERS.search(text)
    if hit is None:
        raise ValueError("no product table found; the layout may have changed")
    heads = [m.start() for m in re.finditer(r"^[ \t\f]*Product Information[ \t]*$", text[:hit.start()], re.MULTILINE)]
    if not heads:
        raise ValueError("product table has no heading to cut at")
    out = text[:heads[-1]]
    if LEAK_MARKERS.search(out):
        raise ValueError("answer key still present after the cut")
    return out


def sample(work: Path, manifests: Path) -> None:
    idx = json.loads((work / "index.json").read_text(encoding="utf-8"))
    order = sorted(idx["labels"], key=lambda r: _digest("order", r["setid"]))
    need, used, rejected = quotas(), Counter(), Counter()
    chosen: list[dict] = []

    def load_xml(row: dict):
        return row, cached(work / "xml" / f"{row['setid']}.xml", f"{BASE}/services/v2/spls/{row['setid']}.xml", b"<?xml")

    def wanted(row: dict) -> bool:
        form = row["title"].rsplit("[", 1)[0]
        guess = form_group([form])
        # "SOLUTION" in a title may be oral or not, so those stay eligible for both groups.
        groups = {guess, "other"} if guess == "oral_liquid" else {guess}
        return any(n for (_, cell), n in need.items() if cell.split("/")[0] in groups)

    pos, scanned = 0, 0
    with ThreadPoolExecutor(WORKERS) as pool:
        while any(need.values()) and pos < len(order):
            batch = []
            while len(batch) < 40 and pos < len(order):
                if wanted(order[pos]):
                    batch.append(order[pos])
                pos += 1
            for row, path in pool.map(load_xml, batch):  # map keeps order, so choices are repeatable
                scanned += 1
                if path is None:
                    rejected["XML not available"] += 1
                    continue
                try:
                    root = parse(path)
                    info = describe(root)
                except (ValueError, AttributeError, etree.XMLSyntaxError):
                    info = None
                if info is None:
                    rejected["no coded strength, form or NDC"] += 1
                    continue
                split = split_of(info["ingredients"])
                if split is None:
                    rejected["ingredients span both splits"] += 1
                    continue
                if any(used[i] >= PER_INGREDIENT for i in info["ingredients"]):
                    rejected["ingredient limit reached"] += 1
                    continue
                if not need[split, info["stratum"]]:
                    continue
                pdf = cached(work / "pdf" / f"{row['setid']}.pdf", f"{BASE}/downloadpdffile.cfm?setId={row['setid']}", b"%PDF")
                if pdf is None:
                    rejected["PDF not available"] += 1
                    continue
                text = pdf_text(pdf)
                if not versions_match(root, text):
                    rejected["PDF and XML revisions differ"] += 1
                    continue
                try:
                    remove_product_data(text)
                except ValueError as e:
                    rejected[str(e)] += 1
                    continue
                need[split, info["stratum"]] -= 1
                used.update(info["ingredients"])
                chosen.append({
                    "doc_id": row["setid"], "version": root.find("h:versionNumber", NS).get("value"),
                    "split": split, **info,
                    "xml_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                    "pdf_sha256": hashlib.sha256(pdf.read_bytes()).hexdigest()})
            print(f"scanned {scanned}, chosen {len(chosen)}, still needed {sum(need.values())}", file=sys.stderr, flush=True)

    manifests.mkdir(parents=True, exist_ok=True)
    for split in SIZES:
        rows = sorted((c for c in chosen if c["split"] == split), key=lambda c: c["doc_id"])
        (manifests / f"{split}.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    summary = {
        "seed": SEED, "index_date": idx["db_published_date"], "index_labels": len(idx["labels"]),
        "xml_scanned": scanned, "rejected": dict(rejected.most_common()),
        "unfilled": {f"{s} {c}": n for (s, c), n in need.items() if n},
        "splits": {split: {
            "documents": len(rows := [c for c in chosen if c["split"] == split]),
            "strata": dict(sorted(Counter(r["stratum"] for r in rows).items())),
            "boxed_warning": sum(r["boxed_warning"] for r in rows),
            "repackager": sum(r["repackager"] for r in rows),
            "several_ingredients": sum(len(r["ingredients"]) > 1 for r in rows),
            "distinct_ingredients": len({i for r in rows for i in r["ingredients"]}),
        } for split in SIZES},
        "shared_ingredients": len(set.intersection(*({i for c in chosen if c["split"] == s for i in c["ingredients"]} for s in SIZES))),
    }
    (manifests / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2))


# Build ------------------------------------------------------------------------------------------

def source_text(path: Path) -> str:
    """The text that quotes are checked against. See ADR-001 for why this is pdfplumber and not pdftotext."""
    with pdfplumber.open(path) as doc:
        text = "\n\f".join(p.extract_text() or "" for p in doc.pages)
    return text.replace("\0", "\ufffd")  # a glyph without a known character; PostgreSQL cannot store NUL


def _case(work: Path, row: dict) -> str:
    xml, pdf = work / "xml" / f"{row['doc_id']}.xml", work / "pdf" / f"{row['doc_id']}.pdf"
    for path, want in ((xml, row["xml_sha256"]), (pdf, row["pdf_sha256"])):
        if hashlib.sha256(path.read_bytes()).hexdigest() != want:
            raise ValueError(f"{path.name} does not match the manifest")
    return json.dumps({
        "doc_id": row["doc_id"], "version": row["version"], "stratum": row["stratum"],
        "source_sha256": row["pdf_sha256"], "xml_sha256": row["xml_sha256"],
        "gold": answer_key(parse(xml)), "text": remove_product_data(source_text(pdf)),
        "drawn_boxes": [b["text"] for b in drawn_boxes(pdf)],
        "text_source": f"pdfplumber {version('pdfplumber')}"}, ensure_ascii=False)


def build(work: Path, manifests: Path, out_root: Path) -> None:
    for split in SIZES:
        rows = [json.loads(line) for line in (manifests / f"{split}.jsonl").read_text(encoding="utf-8").splitlines()]
        with ProcessPoolExecutor() as pool:
            lines = list(pool.map(partial(_case, work), rows, chunksize=4))
        save(out_root / split / "cases.jsonl" if split == "test" else out_root / "dev" / "pdf-cases.jsonl",
             ("\n".join(lines) + "\n").encode())
        print(f"{split}: {len(lines)} cases")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("step", choices=("index", "sample", "build"))
    ap.add_argument("--work", type=Path, default=Path("data/dailymed"))
    ap.add_argument("--manifests", type=Path, default=Path("manifests"))
    ap.add_argument("--out", type=Path, default=Path("data"))
    a = ap.parse_args(argv)
    if a.step == "index":
        index(a.work)
    elif a.step == "sample":
        sample(a.work, a.manifests)
    else:
        build(a.work, a.manifests, a.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
