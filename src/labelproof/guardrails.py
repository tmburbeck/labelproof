"""Deterministic verification of one extraction against its source text.

No model calls, no network, no clock, no randomness: the same input always gives the same report.
Rule IDs are specified in docs/architecture/GUARDRAILS-SPEC.md. Keep the two in step.
"""

from __future__ import annotations

import itertools
import json
import re
from dataclasses import asdict, dataclass, field
from decimal import Decimal
from enum import StrEnum

from pydantic import ValidationError

from .citations import Match, Source, normalise
from .models import Extraction
from .ndc import normalise_ndc
from .units import (
    Mention,
    Quantity,
    UnitError,
    check_per_unit,
    find_quantities,
    lookup,
    parse_number,
    same_quantity,
)

RULESET_VERSION = "1.6.0"


class Severity(StrEnum):
    BLOCK = "block"
    WARN = "warn"


class Verdict(StrEnum):
    ACCEPTED = "accepted"
    ACCEPTED_WITH_WARNINGS = "accepted_with_warnings"
    DEAD_LETTER = "dead_letter"


@dataclass(frozen=True)
class Finding:
    rule: str
    severity: Severity
    path: str
    message: str


@dataclass
class Report:
    findings: list[Finding] = field(default_factory=list)
    ruleset: str = RULESET_VERSION

    @property
    def verdict(self) -> Verdict:
        if any(f.severity is Severity.BLOCK for f in self.findings):
            return Verdict.DEAD_LETTER
        return Verdict.ACCEPTED_WITH_WARNINGS if self.findings else Verdict.ACCEPTED

    def blocks(self) -> list[Finding]:
        return [f for f in self.findings if f.severity is Severity.BLOCK]

    def to_dict(self) -> dict:
        return {"verdict": self.verdict.value, "ruleset": self.ruleset,
                "findings": [asdict(f) for f in self.findings]}


CONCENTRATION = {"mL", "L", "g", "mg"}  # denominators of a product; "mg/kg" and "mg/day" are doses
STRENGTH_DIMENSIONS = {"mass", "activity", "equivalent", "amount", "percent"}

_CI_HEADING = re.compile(r"^[ \t\f]*(?:4[ .]*)?CONTRAINDICATIONS[ \t]*:?[ \t]*$", re.MULTILINE)
_NEXT_HEADING = re.compile(
    r"^[ \t\f]*(?:5[ .]+)?(?:BOXED WARNING|WARNINGS?|PRECAUTIONS|WARNINGS AND PRECAUTIONS|ADVERSE REACTIONS"
    r"|DRUG INTERACTIONS|OVERDOSAGE|DOSAGE AND ADMINISTRATION|INDICATIONS AND USAGE|DESCRIPTION"
    r"|CLINICAL PHARMACOLOGY)[ \t]*:?[ \t]*$", re.MULTILINE)
# Older labels never say "boxed warning"; the box is only a "WARNING: SUBJECT IN CAPITALS" line.
_BOXED = re.compile(r"(?i:boxed warning)|^[ \t\f]*WARNINGS?:[ \t]*[A-Z][A-Z ,/()-]{7,}$", re.MULTILINE)

# "Creatinine clearance 70 mL/min" is a fact about the patient's kidneys, not an amount of drug.
_KIDNEY = re.compile(r"clearance|\bcr\.?cl|\bcl\s?cr|gfr\b", re.IGNORECASE)
KIDNEY_WORD_WITHIN = 60  # characters before the number

CI_BLOCK_BELOW = Decimal("0.50")
CI_WARN_BELOW = Decimal("0.80")


def contraindications_span(text: str) -> tuple[int, int] | None:
    """The longest CONTRAINDICATIONS section body. Longest, because Highlights and the table of
    contents repeat the heading."""
    best = None
    for h in _CI_HEADING.finditer(text):
        nxt = _NEXT_HEADING.search(text, h.end())
        end = nxt.start() if nxt else len(text)
        if best is None or end - h.end() > best[1] - best[0]:
            best = (h.end(), end)
    return best


class _Checker:
    def __init__(self, text: str):
        self.src = Source(text)
        self.doc_quantities = find_quantities(text)
        self.report = Report()

    def add(self, rule: str, path: str, message: str, severity: Severity = Severity.BLOCK) -> None:
        self.report.findings.append(Finding(rule, severity, path, message))

    # Citations -------------------------------------------------------------------------------
    def quote(self, path: str, quote: str) -> Match | None:
        m = self.src.find(quote)
        if m is None:
            self.add("CIT-01", path, f"quote not found in source: {quote[:120]!r}")
            return None
        if not m.clean:
            self.add("CIT-02", path, f"quote cuts through a number or word in the source: {quote[:120]!r}")
            return None
        return m

    def cited_text(self, path: str, value: str, quote: str) -> None:
        if self.src.find(quote) is None and self.src.has_in_other_capitals(quote):
            # No name, form, route or company becomes a different one through its capitals. Every other quote stays exact.
            self.add("CIT-04", path, f"quote differs from the source in capital letters: {quote[:120]!r}", Severity.WARN)
        else:
            self.quote(path, quote)
        words = _words(value)
        # Joined as well as split: "contra-\nindicated" is one word, "BRAND- generic" is two.
        if not words or not words <= _words(quote) | _words(quote, join_hyphens=True):
            self.add("CIT-03", path, f"value {value!r} is not supported by its quote {quote[:120]!r}")

    # Quantities ------------------------------------------------------------------------------
    def quantity(self, path: str, value: str, unit: str, per_value: str | None,
                 per_unit: str | None, quote: str, *, is_dose: bool = False) -> Decimal | None:
        try:
            v = parse_number(value)
            pv = parse_number(per_value) if per_value is not None else None
            if v <= 0 or (pv is not None and pv <= 0):
                raise UnitError(f"must be greater than zero: {value!r}")
        except UnitError as e:
            self.add("NUM-01", path, str(e))
            return None
        try:
            lookup(unit)
            if per_unit:
                check_per_unit(per_unit)
        except UnitError as e:
            self.add("UNIT-01", path, str(e))
            return v

        claim = Quantity(v, unit, pv, per_unit)
        mentions = find_quantities(quote)
        same_number = [m for m in mentions if m.quantity.value == v]
        if not same_number:
            # A correct conversion (quote says 500 mcg, value says 0.5 mg) still blocks. Values are
            # transcribed as printed; conversion is code's job.
            self.add("NUM-02", path, f"number {value} with a unit does not appear in quote {quote[:120]!r}")
        elif not any(lookup(m.quantity.unit) == lookup(unit) for m in same_number):
            seen = ", ".join(sorted({m.raw_unit for m in same_number}))
            self.add("UNIT-02", path, f"claimed {value} {unit}, but the quote attaches {seen} to {value}")
        else:
            def agrees(m: Mention) -> bool:
                # "500 mg in 100 mL" may be a 500 mg dose, but as a strength it needs the mL.
                return same_quantity(m.quantity, claim) or (
                    is_dose and m.diluted and same_quantity(Quantity(v, m.quantity.unit), claim))

            # Read the amount where the quote stands. Its denominator may be just outside the quote: "Each mL contains | 5 mg",
            # or "5 mg | /mL". Where a quote stands in several places, any reading may support a claim. But a bare
            # "5 mg" cannot support a strength of 5 mg if in one of those places the label says 5 mg/mL.
            places = self.src.places(quote)
            read = [m for m in self.doc_quantities if m.quantity.value == v and lookup(m.quantity.unit) == lookup(unit)
                    and any(a <= m.start < b for a, b in places)] or same_number
            hides = not is_dose and not per_unit and any(m.quantity.per_unit in CONCENTRATION for m in read)
            if hides or not any(agrees(m) for m in read):
                says = ", ".join(sorted({str(m.quantity) for m in read}))
                self.add("UNIT-03", path, f"claimed {claim}, but the label says {says}: denominator differs")
        self.notation(path, quote)
        return v

    def measures_patient(self, path: str, value: str, unit: str, at: Match) -> None:
        """A body weight or a kidney test result given as a dose. The number and unit are real, the meaning is not."""
        try:
            v, u = parse_number(value), lookup(unit)
        except UnitError:
            return
        if u.canonical in ("kg", "lb"):
            self.add("NUM-04", path, f"{value} {unit} is a body weight, not a dose")
            return
        if u.dimension != "volume":
            return
        begin = max(0, at.start - KIDNEY_WORD_WITHIN)
        before = self.src.text[begin:at.end]
        same = [m for m in find_quantities(before)
                if begin + m.end > at.start and m.quantity.value == v and lookup(m.quantity.unit) == u]
        if same and all(m.quantity.per_unit and _KIDNEY.search(before[max(0, m.start - KIDNEY_WORD_WITHIN):m.start]) for m in same):
            self.add("NUM-04", path, f"{value} {unit} is a kidney test result, not a dose")

    def notation(self, path: str, quote: str) -> None:
        """Error-prone notation in the source, and inconsistent stated equivalences."""
        mentions = find_quantities(quote)
        for m in mentions:
            if re.fullmatch(r"\d+\.0+", m.raw_number):
                self.add("UNIT-05", path, f"trailing zero: {m.raw_number} {m.raw_unit}", Severity.WARN)
            elif m.raw_number.startswith("."):
                self.add("UNIT-05", path, f"no leading zero: {m.raw_number} {m.raw_unit}", Severity.WARN)
            if m.raw_unit.lower() in {"\u00b5g", "\u03bcg", "u", "iu"}:
                self.add("UNIT-05", path, f"error-prone unit symbol {m.raw_unit!r}", Severity.WARN)
        for a, b in itertools.pairwise(mentions):
            if quote[a.end:b.start].strip() != "(" or quote[b.end:b.end + 1] != ")":
                continue
            qa, qb = a.quantity, b.quantity
            if qa.per_unit or qb.per_unit or lookup(qa.unit).dimension != lookup(qb.unit).dimension \
                    or lookup(qa.unit) == lookup(qb.unit):
                continue
            ratio = qa.canonical()[2] / qb.canonical()[2]
            if ratio != 1 and ratio.normalize().as_tuple().digits == (1,):
                self.add("UNIT-06", path, f"source equates {qa} with {qb}, off by a factor of ten", Severity.WARN)

    def unit_conflict(self, path: str, value: Decimal, unit: str) -> None:
        mine = lookup(unit)
        others = {m.quantity.unit for m in self.doc_quantities
                  if m.quantity.value == value and lookup(m.quantity.unit).dimension == mine.dimension
                  and lookup(m.quantity.unit) != mine}
        if others:
            self.add("UNIT-04", path, f"{value} appears with {mine.canonical} here and with "
                     f"{', '.join(sorted(others))} elsewhere in the document", Severity.WARN)

    # Coverage --------------------------------------------------------------------------------
    def contraindication_coverage(self, quotes: list[str]) -> None:
        section = contraindications_span(self.src.text)
        if section is None:
            return
        # Search inside the section: the same sentence often appears earlier, in Highlights.
        body = Source(self.src.text[slice(*section)])
        want = {i for i, ch in enumerate(body.text) if ch.isalnum()}
        if not want:
            return
        if not quotes:
            self.add("COV-01", "contraindications", "section is present in the source but nothing was extracted")
            return
        got = {i for q in quotes if (m := body.find(q)) for i in range(m.start, m.end)} & want
        ratio = Decimal(len(got)) / len(want)
        if ratio < CI_WARN_BELOW:
            sev = Severity.BLOCK if ratio < CI_BLOCK_BELOW else Severity.WARN
            self.add("COV-02", "contraindications", f"quotes cover {ratio:.0%} of the section: possible truncation", sev)


def _words(s: str, *, join_hyphens: bool = False) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", normalise(s, join_hyphens=join_hyphens)[0].lower()))


def uncovered(text: str, spans: list[tuple[int, int]]) -> int:
    """Count of non-space characters in text that no processed chunk covered."""
    missing, pos = 0, 0
    for s, e in sorted(spans):
        missing += len(re.sub(r"\s", "", text[pos:max(pos, s)]))
        pos = max(pos, e)
    return missing + len(re.sub(r"\s", "", text[pos:]))


def verify(raw: str | dict, source_text: str, *, stop_reason: str = "end_turn",
           chunk_spans: list[tuple[int, int]] | None = None, drawn_boxes: list[str] | None = None,
           conflicts: list[str] | None = None) -> Report:
    """Check an extraction. Never raises on bad model output: every failure becomes a finding.

    drawn_boxes holds the text of boxes found as lines on the page (boxes.py), which the text itself does not show.
    conflicts names the fields on which the parts of a split label disagreed (chunker.merge).
    """
    c = _Checker(source_text)

    if stop_reason != "end_turn":
        c.add("ENV-01", "$", f"model stopped with {stop_reason!r}; the output is not complete")
    if chunk_spans is not None and (n := uncovered(source_text, chunk_spans)):
        c.add("ENV-03", "$", f"{n} source characters were never sent to the model")
    for name in conflicts or []:
        c.add("ENV-04", name, "parts of the label gave different answers")
    try:
        x = Extraction.model_validate(json.loads(raw) if isinstance(raw, str) else raw)
    except (json.JSONDecodeError, ValidationError, RecursionError) as e:
        c.add("ENV-02", "$", f"output does not match the schema: {str(e)[:300]}")
        return c.report

    if x.labeler:
        c.cited_text("labeler", x.labeler.value, x.labeler.quote)
    if not x.products:
        c.add("COV-03", "products", "no products extracted")
    for i, p in enumerate(x.products):
        base = f"products[{i}]"
        c.cited_text(f"{base}.name", p.name.value, p.name.quote)
        if p.dosage_form:
            c.cited_text(f"{base}.dosage_form", p.dosage_form.value, p.dosage_form.quote)
        for j, r in enumerate(p.routes):
            c.cited_text(f"{base}.routes[{j}]", r.value, r.quote)
        for j, n in enumerate(p.ndcs):
            path = f"{base}.ndcs[{j}]"
            c.cited_text(path, n.value, n.quote)
            try:
                normalise_ndc(n.value)
            except ValueError as e:
                c.add("NDC-01", path, str(e))
        if not p.ingredients:
            c.add("COV-03", f"{base}.ingredients", "no active ingredient extracted")
        for j, g in enumerate(p.ingredients):
            path = f"{base}.ingredients[{j}]"
            c.quote(path, g.quote)
            v = c.quantity(path, g.value, g.unit, g.per_value, g.per_unit, g.quote)
            try:
                if lookup(g.unit).dimension not in STRENGTH_DIMENSIONS:
                    c.add("UNIT-01", path, f"{g.unit} cannot express a strength")
                elif v is not None:
                    c.unit_conflict(path, v, g.unit)
            except UnitError:
                pass  # already reported by UNIT-01
            if not _words(g.name) <= _words(source_text):
                c.add("CIT-03", path, f"ingredient {g.name!r} is not named in the source")

    for i, d in enumerate(x.doses):
        path = f"doses[{i}]"
        at = c.quote(path, d.quote)
        for n in {d.low, d.high} - {None} if at else ():
            c.measures_patient(path, n, d.unit, at)
        per_value = "1" if d.per_unit else None
        low = c.quantity(path, d.low, d.unit, per_value, d.per_unit, d.quote, is_dose=True)
        if d.high is not None:
            high = c.quantity(path, d.high, d.unit, per_value, d.per_unit, d.quote, is_dose=True)
            if low is not None and high is not None and low > high:
                c.add("NUM-03", path, f"range is reversed: {d.low} to {d.high}")

    if x.boxed_warning:
        c.quote("boxed_warning", x.boxed_warning.quote)
    elif _BOXED.search(source_text):
        c.add("COV-01", "boxed_warning", "source refers to a boxed warning but none was extracted")
    elif drawn_boxes:
        c.add("COV-01", "boxed_warning", f"the page has a drawn warning box but none was extracted: {drawn_boxes[0][:80]!r}")

    found = [q.quote for i, q in enumerate(x.contraindications) if c.quote(f"contraindications[{i}]", q.quote)]
    c.contraindication_coverage(found)

    # The same notation warning can be reached from both ends of a dose range.
    c.report.findings = list(dict.fromkeys(c.report.findings))
    return c.report
