"""Score extracted tables against the publisher's XML.

Cell F1         are the cell contents there at all
Association     does each number still sit with its own row label and column header
Row integrity   share of rows whose numbers all stay together, in order

Association is the one that matters for doses: a correct number under the wrong header is a wrong fact.
"""

from __future__ import annotations

import re
from collections import Counter

from .citations import normalise

Grid = list[list[str]]


def norm(s: str) -> str:
    """Ignore spacing and case. Digits, signs and decimal points are never changed."""
    return re.sub(r"\s+", "", normalise(s)[0]).lower().replace("\u00b7", ".")


def _norm_grid(g: Grid) -> Grid:
    return [[norm(c) for c in r] for r in g]


def _cells(g: Grid) -> Counter:
    return Counter(c for r in g for c in r if c)


def cell_f1(truth: Grid, got: Grid) -> float:
    # Spans repeat a cell in the truth; parsers differ on that, so count each distinct text per row once.
    a = Counter(c for r in truth for c in dict.fromkeys(r) if c)
    b = Counter(c for r in got for c in dict.fromkeys(r) if c)
    hit = sum((a & b).values())
    return 2 * hit / (sum(a.values()) + sum(b.values())) if hit else 0.0


def _has_digit(s: str) -> bool:
    return any(c.isdigit() for c in s)


def _facts(truth: Grid, head: int) -> list[tuple[str, str, str]]:
    """(row label, lowest column header, value) for each numeric body cell.

    A value merged down several rows of one label counts once: leaving the repeats blank is a fair reading.
    """
    leaf = [next((truth[h][c] for h in range(head - 1, -1, -1) if truth[h][c]), "") for c in range(len(truth[0]))]
    body = truth[head:]
    return [(r[0], leaf[c], r[c]) for i, r in enumerate(body) for c in range(1, len(r))
            if _has_digit(r[c]) and r[0] and leaf[c] and not (i and body[i - 1][0] == r[0] and body[i - 1][c] == r[c])]


def association(truth: Grid, head: int, got: Grid) -> float | None:
    facts = _facts(truth, head)
    if not facts:
        return None
    hit = 0
    for label, header, value in facts:
        for i, row in enumerate(got):
            if label not in row[:2] or value not in row:
                continue
            if any(v == value and any(header in got[k][c] for k in range(i) if c < len(got[k]))
                   for c, v in enumerate(row)):
                hit += 1
                break
    return hit / len(facts)


def row_integrity(truth: Grid, head: int, got: Grid) -> float | None:
    rows = [[c for c in r if _has_digit(c)] for r in truth[head:]]
    rows = [r for r in rows if r]
    if not rows:
        return None

    def inside(want: list[str], row: list[str]) -> bool:
        it = iter(row)
        return all(any(w == c for c in it) for w in want)

    return sum(any(inside(w, r) for r in got) for w in rows) / len(rows)


def score_table(truth: Grid, head: int, tables: list[Grid]) -> dict:
    """Score the predicted table that shares most cells with the truth. No table found scores zero."""
    t = _norm_grid(truth)
    best = max((_norm_grid(g) for g in tables), key=lambda g: cell_f1(t, g), default=[])
    return {"cell_f1": cell_f1(t, best), "association": association(t, head, best),
            "row_integrity": row_integrity(t, head, best)}
