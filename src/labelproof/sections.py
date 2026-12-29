"""Find the parts of a label that answer each question, so the model does not have to read all of it.

A label averages about 12,000 tokens and the answers sit in a few sections. When a section a question needs cannot be found,
`pick` returns None and the caller sends the whole label: a missed heading costs time, never a silent gap.
"""

from __future__ import annotations

import re
from itertools import pairwise

from .citations import Source
from .ndc import NDC_RE

_TITLES = {
    "boxed": r"BOXED WARNING|WARNINGS?:[^\n]{3,120}",
    "indications": r"INDICATIONS?(?: (?:AND|&) USAGE)?",
    "dosage": r"DOSAGE (?:AND|&) ADMINISTRATION",
    "forms": r"DOSAGE FORMS? (?:AND|&) STRENGTHS?",
    "contraindications": r"CONTRAINDICATIONS?",
    "warnings": r"WARNINGS?(?: (?:AND|&) PRECAUTIONS)?|PRECAUTIONS",
    "adverse": r"ADVERSE REACTIONS",
    "interactions": r"DRUG INTERACTIONS",
    "populations": r"USE IN SPECIFIC POPULATIONS",
    "abuse": r"DRUG ABUSE AND DEPENDENCE",
    "overdosage": r"OVERDOSAGE",
    "description": r"DESCRIPTION",
    "pharmacology": r"CLINICAL PHARMACOLOGY",
    "toxicology": r"NON-?CLINICAL TOXICOLOGY",
    "studies": r"CLINICAL STUDIES",
    "references": r"REFERENCES",
    "supplied": r"HOW SUPPLIED[^\n.]{0,60}",
    "counseling": r"PATIENT COUNSELING INFORMATION",
    "package": r"(?:PACKAGE LABEL|PRINCIPAL DISPLAY PANEL)[^\n]{0,80}",
}
_HEADING = re.compile(r"^[ \t\f]*(?:\d{1,2}[ .]+)?(?:" + "|".join(f"(?P<{k}>{v})" for k, v in _TITLES.items()) + r")[ \t]*:?[ \t]*$",
                      re.MULTILINE)
TITLE_CHARS = 1500       # product name, dosage form, route and labeler
DESCRIPTION_CHARS = 5000  # "Each mL contains"
PACKAGE_CHARS = 6000      # every panel after the first package heading, for NDCs printed only there
BOX_CHARS = 3000
NEAR_NDC = 400


def bodies(text: str) -> dict[str, tuple[int, int]]:
    """The longest section under each heading, heading included. Highlights and the contents page repeat the headings."""
    marks = [(m.start(), m.lastgroup) for m in _HEADING.finditer(text)]
    found: dict[str, tuple[int, int]] = {}
    for (start, name), (end, _) in pairwise([*marks, (len(text), None)]):
        if name not in found or end - start > found[name][1] - found[name][0]:
            found[name] = (start, end)
    return found


def strength_places(text: str) -> list[tuple[int, int]]:
    """Where a label states what the product is sold as: Dosage Forms, How Supplied and the package panels."""
    at = bodies(text)
    spans = [at[name] for name in ("forms", "supplied") if name in at]
    if panels := [m.start() for m in _HEADING.finditer(text) if m.lastgroup == "package"]:
        spans.append((panels[0], len(text)))
    return _joined(spans)


def _joined(spans: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """In reading order, with overlaps merged."""
    out: list[tuple[int, int]] = []
    for a, b in sorted(spans):
        if out and a <= out[-1][1]:
            out[-1] = (out[-1][0], max(b, out[-1][1]))
        else:
            out.append((a, b))
    return out


def pick(text: str, question: str, drawn_boxes: list[str] | None = None) -> list[tuple[int, int]] | None:
    """Spans to send for 'products', 'warnings' or 'doses', or None for the whole label."""
    at = bodies(text)
    match question:
        case "products":
            if "supplied" not in at or not {"forms", "description"} & at.keys():
                return None
            spans = [(0, min(TITLE_CHARS, len(text))), at["supplied"]]
            spans += [at["forms"]] if "forms" in at else []
            if "description" in at:
                a, b = at["description"]
                spans.append((a, min(b, a + DESCRIPTION_CHARS)))
            if panels := [m.start() for m in _HEADING.finditer(text) if m.lastgroup == "package"]:
                spans.append((panels[0], min(len(text), panels[0] + PACKAGE_CHARS)))
            for m in NDC_RE.finditer(text):  # repackagers print theirs in odd places
                if not any(x <= m.start() and m.end() <= y for x, y in spans):
                    spans.append((max(0, m.start() - NEAR_NDC), min(len(text), m.end() + NEAR_NDC // 4)))
        case "warnings":
            if "contraindications" not in at:
                return None
            spans = [at["contraindications"]]
            if "boxed" in at:
                spans.append(at["boxed"])
            elif drawn_boxes:  # a box drawn on the page whose title is not a heading we know
                places = [m for b in drawn_boxes if (m := Source(text).find(b[:60].rsplit(" ", 1)[0]))]
                if len(places) < len(drawn_boxes):
                    return None
                spans += [(m.start, min(len(text), m.start + BOX_CHARS)) for m in places]
        case "doses":
            if "dosage" not in at:
                return None
            spans = [at["dosage"]]
        case _:
            raise ValueError(question)
    return _joined(spans)
