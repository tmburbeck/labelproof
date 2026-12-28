"""Compare PDF parsers on the table set.

    python evals/parsers.py run   --parser pdfplumber --out runs/parsers
    python evals/parsers.py score --out runs/parsers

`run` stores each parser's raw tables, seconds and version, so scores can be rebuilt without parsing again.
"""

from __future__ import annotations

import argparse
import importlib.metadata as md
import json
import random
import re
import statistics
import subprocess
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from labelproof.tablescore import score_table

METRICS = ("cell_f1", "association", "row_integrity")
_docling = None
_marker: dict = {}


def pdftotext(pdf: str) -> list:
    """No table model: each page is one grid, split where the layout leaves two or more spaces."""
    text = subprocess.run(["pdftotext", "-layout", pdf, "-"], capture_output=True, text=True, encoding="utf-8", check=True).stdout
    return [[re.split(r"\s{2,}", line.strip()) for line in page.splitlines() if line.strip()] for page in text.split("\f")]


def _plumber(pdf: str, settings: dict) -> list:
    import pdfplumber
    with pdfplumber.open(pdf) as d:
        return [[[c or "" for c in r] for r in t] for p in d.pages for t in p.extract_tables(settings)]


def pdfplumber_lines(pdf: str) -> list:
    return _plumber(pdf, {})


def pdfplumber_text(pdf: str) -> list:
    return _plumber(pdf, {"vertical_strategy": "text", "horizontal_strategy": "text"})


def docling(pdf: str) -> list:
    global _docling
    if _docling is None:
        from docling.datamodel.base_models import InputFormat
        from docling.datamodel.pipeline_options import PdfPipelineOptions
        from docling.document_converter import DocumentConverter, PdfFormatOption
        opts = PdfPipelineOptions(do_ocr=False, do_table_structure=True)
        _docling = DocumentConverter(format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=opts)})
    doc = _docling.convert(pdf).document
    return [[[c.text for c in row] for row in t.data.grid] for t in doc.tables]


def html_tables(html: str) -> list:
    """Every table in an HTML page as a grid. Uneven rows are padded, not rejected."""
    from lxml import html as lx

    from labelproof.pmc import expand
    out = []
    for t in lx.fromstring(html).iter("table"):
        rows = expand(t)
        width = max(map(len, rows), default=0)
        out.append([r + [""] * (width - len(r)) for r in rows])
    return out


def _marker_html(pdf: str, mode: str) -> list:
    if mode not in _marker:
        from marker.config.parser import ConfigParser
        from marker.converters.pdf import PdfConverter
        from marker.models import create_model_dict
        cfg = ConfigParser({"mode": mode, "output_format": "html", "disable_image_extraction": True, "pdftext_workers": 1})
        _marker[mode] = PdfConverter(config=cfg.generate_config_dict(), artifact_dict=create_model_dict(load_indra=True, no_server=True),
                                     processor_list=cfg.get_processors(), renderer=cfg.get_renderer())
    return html_tables(_marker[mode](pdf).html)


def marker_text(pdf: str) -> list:
    return _marker_html(pdf, "no_ocr")


def marker_ocr(pdf: str) -> list:
    return _marker_html(pdf, "fast")


PARSERS = {"pdftotext": (pdftotext, None), "pdfplumber": (pdfplumber_lines, "pdfplumber"),
           "pdfplumber-text": (pdfplumber_text, "pdfplumber"), "docling": (docling, "docling"),
           "marker-text": (marker_text, "marker-pdf"), "marker-ocr": (marker_ocr, "marker-pdf")}


def _one(job: tuple[str, str]) -> dict:
    name, pdf = job
    t0 = time.perf_counter()
    try:
        tables, error = PARSERS[name][0](pdf), None
    except ImportError:
        raise  # our setup is broken; that says nothing about the parser
    except Exception as e:  # noqa: BLE001 - a parser crash is a result, not a reason to stop
        tables, error = [], f"{type(e).__name__}: {e}"[:200]
    pages = re.search(r"Pages:\s+(\d+)", subprocess.run(["pdfinfo", pdf], check=False, capture_output=True, text=True, encoding="utf-8").stdout)
    return {"paper": Path(pdf).stem, "seconds": time.perf_counter() - t0, "pages": int(pages[1]), "error": error, "tables": tables}


def run(a: argparse.Namespace) -> None:
    papers = list(dict.fromkeys(t["paper"] for t in a.truth))
    dist = PARSERS[a.parser][1]
    version = md.version(dist) if dist else subprocess.run(["pdftotext", "-v"], check=False, capture_output=True, text=True, encoding="utf-8").stderr.split("\n")[0]
    a.out.mkdir(parents=True, exist_ok=True)
    with ProcessPoolExecutor(a.workers) as pool, (a.out / f"{a.parser}.jsonl").open("w", encoding="utf-8") as f:
        f.write(json.dumps({"parser": a.parser, "version": version, "workers": a.workers}) + "\n")
        for r in pool.map(_one, [(a.parser, str(a.work / f"{p}.pdf")) for p in papers]):
            f.write(json.dumps(r, ensure_ascii=False) + "\n")


def interval(rows: list[tuple[str, float]], n: int = 2000) -> tuple[float, float]:
    """95% bootstrap over papers, since tables from one paper are alike."""
    by: dict[str, list[float]] = {}
    for p, v in rows:
        by.setdefault(p, []).append(v)
    rng, groups = random.Random(0), list(by.values())
    means = sorted(sum(map(sum, s)) / sum(map(len, s)) for s in (rng.choices(groups, k=len(groups)) for _ in range(n)))
    return means[int(n * 0.025)], means[int(n * 0.975)]


def score(a: argparse.Namespace) -> None:
    result = {}
    print("| Parser | Version | Cell F1 | Association (95% CI) | Row integrity | Seconds per page | Failures |\n|---|---|---|---|---|---|---|")
    for path in sorted(a.out.glob("*.jsonl")):
        head, *rows = map(json.loads, path.read_text(encoding="utf-8").splitlines())
        by = {r["paper"]: r for r in rows}
        per = {t["table_id"]: {"paper": t["paper"], **score_table(t["rows"], t["header_rows"], by[t["paper"]]["tables"])} for t in a.truth}
        mean = {m: statistics.fmean(s[m] for s in per.values() if s[m] is not None) for m in METRICS}
        lo, hi = interval([(s["paper"], s["association"]) for s in per.values() if s["association"] is not None])
        spp = sum(r["seconds"] for r in rows) / sum(r["pages"] for r in rows)
        fails = sum(r["error"] is not None for r in rows)
        result[head["parser"]] = {**head, **mean, "association_ci": [lo, hi], "seconds_per_page": spp, "failures": fails, "tables": per}
        print(f"| {head['parser']} | {head['version']} | {mean['cell_f1']:.3f} | {mean['association']:.3f} ({lo:.3f}-{hi:.3f}) | "
              f"{mean['row_integrity']:.3f} | {spp:.2f} | {fails} |")
    (a.out / "scores.json").write_text(json.dumps(result, indent=1) + "\n", encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("step", choices=("run", "score"))
    ap.add_argument("--parser", choices=PARSERS)
    ap.add_argument("--work", type=Path, default=Path("data/pmc"))
    ap.add_argument("--truth", type=Path, default=Path("manifests/tables.jsonl"))
    ap.add_argument("--out", type=Path, default=Path("runs/parsers"))
    ap.add_argument("--workers", type=int, default=4)
    a = ap.parse_args()
    a.truth = [json.loads(line) for line in a.truth.read_text(encoding="utf-8").splitlines()]
    if a.step == "run":
        if not a.parser:
            ap.error("run needs --parser")
        run(a)
    else:
        score(a)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
