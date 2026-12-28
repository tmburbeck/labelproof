"""National Drug Code formats.

Today: 10 digits as 4-4-2, 5-3-2 or 5-4-1. HIPAA billing: 11 digits, 5-4-2. From 2033-03-07 FDA
requires 12 digits, 6-4-2 (91 FR 10749), converted by adding leading zeros. All of them therefore
normalise to 6-4-2, which is the comparison key used here.
"""

from __future__ import annotations

import re

_PACKAGE = {(4, 4, 2), (5, 3, 2), (5, 4, 1), (5, 4, 2), (6, 4, 2)}
_PRODUCT = {(4, 4), (5, 3), (5, 4), (6, 4)}
NDC_RE = re.compile(r"(?<![\d-])\d{4,6}-\d{3,4}(?:-\d{1,2})?(?![\d-])")


def normalise_ndc(raw: str) -> str:
    """Return 'LLLLLL-PPPP' or 'LLLLLL-PPPP-KK'. Undashed NDCs are ambiguous and are rejected."""
    s = re.sub(r"^\s*NDC\s*(?:code)?\s*[:#]?\s*", "", raw, flags=re.IGNORECASE).strip()
    s = re.sub(r"[\u2010-\u2014\u2212]", "-", s)
    if not re.fullmatch(r"\d+(?:-\d+){1,2}", s):
        raise ValueError(f"not a dashed NDC: {raw!r}")
    parts = s.split("-")
    shape = tuple(len(p) for p in parts)
    if shape not in (_PACKAGE | _PRODUCT):
        raise ValueError(f"invalid NDC segment lengths {shape}: {raw!r}")
    widths = (6, 4, 2)
    return "-".join(p.zfill(w) for p, w in zip(parts, widths))


def product_ndc(raw: str) -> str:
    return "-".join(normalise_ndc(raw).split("-")[:2])
