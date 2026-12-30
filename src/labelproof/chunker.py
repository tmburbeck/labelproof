"""Split a label that does not fit the model, and merge what comes back.

Cuts fall between lines, at a section heading when one is near, never inside a table. Each part repeats about the
last 5% of the one before. A block that cannot be cut and does not fit raises TooLarge: it is never truncated.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from itertools import pairwise

from labelproof.citations import normalise
from labelproof.models import Extraction, Product

OVERLAP = 0.05
_HEADING = re.compile(r"^[ \t\f]*(?:\d{1,2}(?:\.\d{1,2})*[ .]+[A-Z]|[A-Z][A-Z ,/&()-]{7,}$)")
_CAPTION = re.compile(r"^[ \t\f]*(?:Table|TABLE)[ \t]+\d+")
_NUMBER = re.compile(r"\d")


class TooLarge(ValueError):
    pass


def _lines(text: str) -> list[tuple[int, int]]:
    ends = [m.end() for m in re.finditer(r"\n", text)]
    if not ends or ends[-1] != len(text):
        ends.append(len(text))
    return list(pairwise([0, *ends]))


def cut_points(text: str) -> dict[int, bool]:
    """Offsets where a cut is allowed, and whether a section heading starts there.

    Plain text has no table markup. A table is taken to run from its caption to the next heading, and any two
    neighbouring lines that both hold three or more numbers are also kept together.
    """
    points, in_table, previous_dense = {}, False, False
    for start, end in _lines(text):
        line = text[start:end].rstrip("\n")
        heading, caption = bool(_HEADING.match(line)), bool(_CAPTION.match(line))
        dense = sum(bool(_NUMBER.search(w)) for w in line.split()) >= 3
        if heading or caption:
            in_table = False
        if start and not in_table and not (dense and previous_dense):
            points[start] = heading
        in_table = in_table or caption
        previous_dense = dense
    return points


def split(text: str, fits: Callable[[int, int], bool]) -> list[tuple[int, int]]:
    """Spans that together cover the text. `fits(start, end)` says whether a span fits in one request."""
    if fits(0, len(text)):
        return [(0, len(text))]
    points = cut_points(text)
    stops = [*points, len(text)]
    spans, start, covered = [], 0, 0
    while covered < len(text):
        ahead = [p for p in stops if p > covered]
        lo, hi = 0, len(ahead)  # the furthest stop that fits; fitting only gets harder with distance
        while lo < hi:
            mid = (lo + hi) // 2
            lo, hi = (mid + 1, hi) if fits(start, ahead[mid]) else (lo, mid)
        if lo == 0:
            if start < covered:  # the overlap itself may be what does not fit
                start = covered
                continue
            raise TooLarge(f"characters {covered} to {ahead[0]} cannot be split and do not fit")
        end = ahead[lo - 1]
        if end < len(text):  # prefer a heading in the last third of the span
            headings = [p for p in ahead[:lo] if points.get(p) and p - start > (end - start) * 2 / 3]
            end = headings[-1] if headings else end
        spans.append((start, end))
        covered = end
        back = [p for p in points if start < p < end and p >= end - (end - start) * OVERLAP]
        start = back[0] if back else end
    return spans


def _key(s: str | None) -> str:
    return normalise(s)[0].casefold().strip() if s else ""


def _strengths(p: Product) -> frozenset:
    return frozenset((_key(i.name), i.value, _key(i.unit), i.per_value or "1", _key(i.per_unit)) for i in p.ingredients)


def _union(items: list, key: Callable) -> list:
    """First of each kind, in the order first seen."""
    seen: dict = {}
    for i in items:
        seen.setdefault(key(i), i)
    return list(seen.values())


def merge(parts: list[Extraction]) -> tuple[Extraction, list[str]]:
    """One record from the parts, and the fields on which they disagree."""
    if len(parts) == 1:
        return parts[0], []
    conflicts = []
    labelers = _union([p.labeler for p in parts if p.labeler], lambda c: _key(c.value))
    if len(labelers) > 1:
        conflicts.append("labeler")

    products: list[Product] = []
    for p in (q for part in parts for q in part.products):
        same = next((o for o in products if _key(o.name.value) == _key(p.name.value) and _strengths(o) == _strengths(p)
                     and (not o.dosage_form or not p.dosage_form or _key(o.dosage_form.value) == _key(p.dosage_form.value))), None)
        if same is None:
            products.append(p.model_copy(deep=True))
            continue
        same.dosage_form = same.dosage_form or p.dosage_form
        same.routes = _union(same.routes + p.routes, lambda c: _key(c.value))
        same.ndcs = _union(same.ndcs + p.ndcs, lambda c: _key(c.value))
    owners: dict[str, int] = {}
    for i, p in enumerate(products):
        for n in p.ndcs:
            if owners.setdefault(_key(n.value), i) != i:
                conflicts.append(f"products.ndcs {n.value}")

    quotes = _union([q for p in parts for q in p.contraindications], lambda q: _key(q.quote))
    keys = [_key(q.quote) for q in quotes]  # once each: a long label has hundreds of quotes, and every one is compared with every other
    quotes = [q for i, q in enumerate(quotes) if not any(i != j and keys[i] in k for j, k in enumerate(keys))]
    boxed = [p.boxed_warning for p in parts if p.boxed_warning]
    doses = _union([d for p in parts for d in p.doses], lambda d: (d.low, d.high, _key(d.unit), _key(d.per_unit), _key(d.quote)))
    return Extraction(labeler=labelers[0] if labelers else None, products=products,
                      boxed_warning=max(boxed, key=lambda q: len(q.quote), default=None),
                      contraindications=quotes, doses=doses), conflicts
