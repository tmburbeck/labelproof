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


PIECES_WITHIN = 120
_OPEN_PREFIX = re.compile(r"(?<![\d-])(\d{4,6})-(?!\d)")  # a labeler code whose product code is somewhere else


def printed_in_pieces(ndc: str, text: str) -> bool:
    """ "71610-" on one table line and "680-45" on the next are one code, when no other open prefix stands between them."""
    labeler, _, rest = ndc.partition("-")
    if "-" not in rest or ndc in text:
        return False
    for m in re.finditer(rf"(?<![\d-]){re.escape(rest)}(?![\d-])", text):
        open_prefixes = _OPEN_PREFIX.findall(text[max(0, m.start() - PIECES_WITHIN):m.start()])
        if open_prefixes and open_prefixes[-1] == labeler:
            return True
    return False
