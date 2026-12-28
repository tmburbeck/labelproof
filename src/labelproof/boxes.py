"""Find warning boxes that exist only as lines drawn on the page.

DailyMed draws a box as thick black bars. Text extraction drops them, so a label can carry a boxed
warning that nothing in its text reveals. A box is a thick horizontal bar joined to a side bar at both ends.
"""

from __future__ import annotations

import ctypes
import re
from pathlib import Path

import pypdfium2 as pdfium
import pypdfium2.raw as c

THICK = (1.2, 5.0)  # points
MIN_WIDTH = 150
MIN_HEIGHT = 15
JOIN = 4  # how far bars may miss each other


def _black(obj: pdfium.PdfObject) -> bool:
    rgba = [ctypes.c_uint() for _ in range(4)]
    return bool(c.FPDFPageObj_GetFillColor(obj.raw, *map(ctypes.byref, rgba))) and all(v.value < 60 for v in rgba[:3]) and rgba[3].value > 200


def _bars(page: pdfium.PdfPage) -> tuple[list, list]:
    flat, tall = [], []
    for obj in page.get_objects(filter=[c.FPDF_PAGEOBJ_PATH], max_depth=4):
        x0, y0, x1, y1 = obj.get_bounds()
        w, h = x1 - x0, y1 - y0
        if THICK[0] <= h <= THICK[1] and w >= MIN_WIDTH and _black(obj):
            flat.append((x0, y0, x1, y1))
        elif THICK[0] <= w <= THICK[1] and h >= MIN_HEIGHT and _black(obj):
            tall.append((x0, y0, x1, y1))
    return flat, tall


def _side(tall: list, x: float, y0: float, y1: float) -> list:
    """Side bars at x whose top meets the horizontal bar between y0 and y1."""
    return [t for t in tall if abs((t[0] + t[2]) / 2 - x) <= JOIN and y0 - JOIN <= t[3] <= y1 + JOIN]


def drawn_boxes(pdf: Path) -> list[dict]:
    """Page number and text of each box whose top edge is drawn. A box may run on to the next page."""
    out = []
    doc = pdfium.PdfDocument(str(pdf))
    try:
        for n, page in enumerate(doc, 1):
            flat, tall = _bars(page)
            for x0, y0, x1, y1 in flat:
                left, right = _side(tall, x0, y0, y1), _side(tall, x1, y0, y1)
                if left and right:
                    bottom = max(0, min(t[1] for t in left))
                    text = page.get_textpage().get_text_bounded(left=x0, bottom=bottom, right=x1, top=y1)
                    if re.search(r"\w", text):
                        out.append({"page": n, "text": re.sub(r"\s+", " ", text).strip()})
    finally:
        doc.close()
    return out
