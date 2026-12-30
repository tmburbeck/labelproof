"""Deterministic verification of one extraction against its source text.

No model calls, no network, no clock, no randomness: the same input always gives the same report.
Rule IDs are specified in docs/architecture/GUARDRAILS-SPEC.md. Keep the two in step.
"""

from __future__ import annotations

import contextlib
import itertools
import json
import re
from dataclasses import asdict, dataclass, field
from decimal import Decimal
from enum import StrEnum

from pydantic import ValidationError

from .citations import Match, Source, normalise
from .models import Extraction
from .ndc import NDC_RE, normalise_ndc, printed_in_pieces, product_ndc
from .sections import TITLE_CHARS, bodies, strength_places
from .units import (
    Mention,
    Quantity,
    UnitError,
    check_per_unit,
    equivalent,
    find_quantities,
    lookup,
    parse_number,
    same_quantity,
)

RULESET_VERSION = "1.13.0"


class Severity(StrEnum):
    BLOCK = "block"
    WARN = "warn"


class Verdict(StrEnum):
    ACCEPTED = "accepted"
    ACCEPTED_WITH_WARNINGS = "accepted_with_warnings"
    ACCEPTED_WITHOUT_DOSES = "accepted_without_doses"  # only doses failed: released with the doses withheld and marked as missing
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
        if blocks := self.blocks():
            return Verdict.ACCEPTED_WITHOUT_DOSES if all(f.path.startswith("doses") for f in blocks) else Verdict.DEAD_LETTER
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
    r"^[ \t\f]*(?:\d{1,2}[ .]+)?(?:BOXED WARNING|WARNINGS?|PRECAUTIONS|WARNINGS AND PRECAUTIONS|ADVERSE REACTIONS"
    r"|DRUG INTERACTIONS|OVERDOSAGE|DOSAGE AND ADMINISTRATION|INDICATIONS AND USAGE|DESCRIPTION"
    r"|CLINICAL PHARMACOLOGY|HOW SUPPLIED[^\n.]{0,60})[ \t]*:?[ \t]*$", re.MULTILINE)
# Older labels never say "boxed warning"; the box is only a "WARNING: SUBJECT IN CAPITALS" line.
_BOXED = re.compile(r"(?i:boxed warning)|^[ \t\f]*WARNINGS?:[ \t]*[A-Z][A-Z ,/()-]{7,}$", re.MULTILINE)

# "Creatinine clearance 70 mL/min" is a fact about the patient's kidneys, not an amount of drug.
_KIDNEY = re.compile(r"clearance|\bcr\.?cl|\bcl\s?cr|gfr\b", re.IGNORECASE)
KIDNEY_WORD_WITHIN = 60  # characters before the number

CI_BLOCK_BELOW = Decimal("0.80")
CI_WARN_BELOW = Decimal("0.95")
# "[see Warnings and Precautions (5.7, 5.9)]" and "(5.1)" point elsewhere. A quote without them has lost nothing.
_CROSS_REFERENCE = re.compile(r"[\[(]\s*(?:see\b[^\[\]()]*(?:\([^()]*\)[^\[\]()]*)*|\d+(?:\.\d+)?(?:\s*,\s*\d+(?:\.\d+)?)*\s*)[\])]", re.IGNORECASE)

# "5.631 grams of fosfomycin tromethamine (equivalent to 3 grams of fosfomycin)": the first number is the weight of the salt.
_EQUIVALENT_TO = re.compile(r"(?:(?!\.\s)[^;]){0,100}?\bequivalent\s+to\b", re.IGNORECASE)
_WEIGHED = {"mass", "activity"}

# "40 mg daily" is 40 mg/day. "0.5 mg twice daily" is not 0.5 mg/day, so no count may stand in between.
_DAILY = re.compile(
    r"(?:\s*(?:to|or|-|\u2013)\s*[\d.,]+\s*[A-Za-z]+(?:/[A-Za-z]+)?)?"
    r"(?:\s+of(?:\s+(?!(?:once|twice|two|three|four|five|six|times?|every|each|divided)\b)[A-Za-z]+){1,4}?)?"
    r"[\s-]*(?:total\s+daily\s+dose|(?:once\s+)?(?:daily|(?:a|per|each)\s+day))\b(?!\s+every)", re.IGNORECASE)


# "20 mg (2% w/w) of mupirocin, USP per gram" and "2 mg in each 5 mL". Not "500 mg in each 20 mL vial", which is a container.
_PER_AMOUNT = re.compile(
    r"\b(?:per|(?:in\s+)?each|in\s+every)\s+(?:[\d.]+\s*)?(?:mL|millilit(?:er|re)s?|g|gm|grams?|teaspoon(?:ful)?s?|tsp)\b"
    r"(?!\s*(?:\w+[\s-]+)?(?:vials?|ampuls?|ampoules?|ampules?|bottles?|syringes?|bags?|containers?|tubes?|packets?|cups?|tablets?|capsules?))", re.IGNORECASE)
_SPREAD = re.compile(r"\b(?:solution|suspension|syrup|elixir|liquid|drops|cream|ointment|gel|lotion)s?\b", re.IGNORECASE)
# Forms sold by a bare amount: a powder to be mixed, an injection in a vial, a measured spray, a single packet.
_DRY_OR_COUNTED = re.compile(r"\b(?:for|powder|granules?|injection|spray|aerosol|patch|film|metered|kit|tablet|capsule)\b", re.IGNORECASE)
_ONE_PIECE = re.compile(r"[\s-]*(?:(?:per|in\s+each|each|/)\s*)?(?:\w+\s+){0,2}?(?:packets?|sachets?|pumps?|actuations?|sprays?|doses?|cups?|vials?|syringes?|applicators?|ampuls?)\b", re.IGNORECASE)
# DailyMed prints these below the company, inside the title block.
_TITLE_NOTES = re.compile(r"^[ \t]*(?:Disclaimer:|Reference Label Set Id:)", re.MULTILINE)


WRAPS_AT = 70


def company_line(text: str) -> str | None:
    """The company a label belongs to. DailyMed prints it as the last line of the title block, above a row of dashes."""
    head, line, _ = text.partition("----------")
    if not line or len(head) > TITLE_CHARS:
        return None
    if note := _TITLE_NOTES.search(head):
        head = head[:note.start()]
    lines = [ln.strip() for ln in head.splitlines() if ln.strip()]
    if len(lines) < 2:
        return None  # one line alone is the product
    before = lines[-2]
    # A long company name runs over two lines. A product line has "BRAND- generic form", and its second line starts in lower case.
    wrapped = len(lines) > 2 and len(before) >= WRAPS_AT and before[0].isupper() and "- " not in before
    return f"{before} {lines[-1]}" if wrapped else lines[-1]


def is_company(value: str, line: str) -> bool:
    """Part of the name is enough ("Bryant" for "Bryant Ranch Prepack"), and a long name may be broken over two lines."""
    a, b = _words(value), _words(line)
    return bool(a and b) and (a <= b or b <= a)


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
        if path.rpartition(".")[2].startswith("routes"):  # "taken orally" supports "oral"
            words -= {w for w in words if w + "ly" in _words(quote)}
            if not words and _words(value):
                return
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

            def daily(m: Mention) -> bool:
                q = m.quantity
                per_day = Quantity(q.value, q.unit, q.per_value, f"{q.per_unit}/day" if q.per_unit else "day")
                return is_dose and same_quantity(per_day, claim) and bool(_DAILY.match(quote, m.end))

            # Read the amount where the quote stands. Its denominator may be just outside the quote: "Each mL contains | 5 mg",
            # or "5 mg | /mL". Where a quote stands in several places, any reading may support a claim. But a bare
            # "5 mg" cannot support a strength of 5 mg if in one of those places the label says 5 mg/mL.
            places = self.src.places(quote)
            read = [m for m in self.doc_quantities if m.quantity.value == v and lookup(m.quantity.unit) == lookup(unit)
                    and any(a <= m.start < b for a, b in places)] or same_number
            hides = not is_dose and not per_unit and any(m.quantity.per_unit in CONCENTRATION for m in read)
            if hides or not (any(agrees(m) for m in read) or any(daily(m) for m in same_number)):
                says = ", ".join(sorted({str(m.quantity) for m in read}))
                self.add("UNIT-03", path, f"claimed {claim}, but the label says {says}: denominator differs")
        self.notation(path, quote)
        return v

    def strength(self, path: str, value: Decimal, unit: str, per_value: str | None, per_unit: str | None, quote: str) -> None:
        """A number that is on the label but is not the strength the product is sold by."""
        mine = lookup(unit)
        if mine.dimension not in _WEIGHED:
            return
        amount = value * mine.factor

        def same_amount(q: Quantity) -> bool:
            u = lookup(q.unit)
            return u.dimension == mine.dimension and q.value * u.factor == amount

        spans = self.src.places(quote)
        here = [m for m in self.doc_quantities if same_amount(m.quantity) and any(a <= m.start < b for a, b in spans)]
        if here and all(self.salt_weight(m, same_amount) for m in here):
            self.add("STR-01", path, f"{value} {unit} is stated as equivalent to another amount: "
                     "it is the weight of the salt, not the strength")

        printed = [m.quantity for a, b in strength_places(self.src.text) for m in find_quantities(self.src.text[a:b])]
        # "30 g" beside a strength in mg is the size of the tube, and "5 mg/kg" is a dose.
        rivals = [q for q in printed if lookup(q.unit).dimension == mine.dimension and (q.per_unit is None or q.per_unit in CONCENTRATION)
                  and (lookup(q.unit).canonical != "g" or mine.canonical == "g")]
        rivals = rivals or [q for q in printed if lookup(q.unit).dimension == "percent"]
        claim = Quantity(value, unit, parse_number(per_value) if per_value else None, per_unit)
        if rivals and not any(same_amount(q) or equivalent(q, claim) for q in printed):
            seen = ", ".join(sorted({str(q) for q in rivals})[:6])
            self.add("STR-02", path, f"{claim} is not among the strengths in Dosage Forms, How Supplied and the package label ({seen})")

    def lost_amount(self, path: str, form: str, value: str, unit: str, quote: str) -> None:
        """"2 mg in each 5 mL" recorded as 2 mg: right number, right unit, and the meaning is gone. Only for a strength without a "per" part."""
        if lookup(unit).dimension not in _WEIGHED:
            return
        if m := _PER_AMOUNT.search(quote):
            self.add("VOL-01", path, f"claimed {value} {unit}, but its own quote says {m.group()!r}")
        elif _SPREAD.search(form) and not _DRY_OR_COUNTED.search(form):
            v, u = parse_number(value), lookup(unit)
            told = [m for a, b in strength_places(self.src.text) for m in find_quantities(self.src.text[a:b])
                    if m.quantity.value == v and lookup(m.quantity.unit) == u and _ONE_PIECE.match(self.src.text[a:b], m.end)]
            if not told:
                self.add("VOL-02", path, f"claimed {value} {unit} for a {form}, without the volume or weight that holds it")

    def company(self, value: str) -> None:
        line = company_line(self.src.text)
        if line and not is_company(value, line):
            self.add("LAB-01", "labeler", f"{value!r} is not the company in the label's title, {line!r}")

    def patch_rate(self, path: str, form: str, value: str, unit: str, per_unit: str | None) -> None:
        """A patch that releases 3.9 mg a day holds 36 mg. It is sold by the first number."""
        if per_unit in ("day", "hour") or "transdermal" not in (form + self.src.text[:1500]).lower():
            return
        rates = {str(m.quantity) for a, b in strength_places(self.src.text) for m in find_quantities(self.src.text[a:b])
                 if m.quantity.per_unit in ("day", "hour")}
        if rates:
            self.add("STR-03", path, f"{value} {unit} is not a rate, but the label gives this patch's strength as one ({', '.join(sorted(rates)[:6])})")

    def salt_weight(self, m: Mention, same_amount) -> bool:
        after = self.src.text[m.end:m.end + 260]
        hit = _EQUIVALENT_TO.match(after)
        if not hit:
            return False
        told = [n.quantity for n in find_quantities(after[hit.end():hit.end() + 80]) if lookup(n.quantity.unit).dimension in _WEIGHED]
        return bool(told) and not any(same_amount(q) for q in told)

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
        elsewhere = {i for m in _CROSS_REFERENCE.finditer(body.text) for i in range(*m.span())}
        want = {i for i, ch in enumerate(body.text) if ch.isalnum()} - elsewhere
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


    def ndc_coverage(self, values: list[str]) -> None:
        def products(raw: list[str]) -> set[str]:
            out = set()
            for n in raw:
                with contextlib.suppress(ValueError):  # NDC-shaped, but not one
                    out.add(product_ndc(n))
            return out
        text = self.src.text
        printed = products([n for a, b in strength_places(text) for n in NDC_RE.findall(text[a:b])])
        if left := printed - products(values):
            self.add("COV-04", "products.ndcs", f"How Supplied or the package label also lists {', '.join(sorted(left)[:6])}")
        given = {_code(n) for n in values}
        a, b = bodies(text).get("supplied") or (0, 0)
        sizes = {n for n in NDC_RE.findall(text[a:b]) if n.count("-") == 2 and _code(n) not in given and products([n]) <= products(values)}
        if sizes:
            self.add("COV-07", "products.ndcs", f"package sizes not listed: {', '.join(sorted(sizes)[:6])}", Severity.WARN)

    def table_rows(self, products: list) -> None:
        """The strengths printed next to a code, before and after it, must include its own. After a swap the first or last row shows it."""
        held = []
        for p in products:
            held.append(set())
            for g in p.ingredients:
                with contextlib.suppress(UnitError, ValueError):  # reported elsewhere
                    held[-1].add(Quantity(parse_number(g.value), g.unit, parse_number(g.per_value) if g.per_value else None, g.per_unit).canonical())
        if len(products) < 2 or not all(p.ndcs for p in products):
            return
        a, b = bodies(self.src.text).get("supplied") or (0, 0)
        part, known = self.src.text[a:b], set().union(*held)
        marks = [(m.start(), _code(m.group())) for m in NDC_RE.finditer(part)]
        marks += [(m.start, q) for m in find_quantities(part) if (q := m.quantity.canonical()) in known]
        runs = [(is_code, {v for _, v in run}) for is_code, run in itertools.groupby(sorted(marks, key=lambda m: m[0]), key=lambda m: isinstance(m[1], str))]
        for i, p in enumerate(products):
            for j, n in enumerate(p.ndcs):
                # Runs alternate between codes and amounts, so the runs on both sides of a code are the amounts next to it.
                near = [set().union(*(amounts for _, amounts in (*runs[max(0, k - 1):k], *runs[k + 1:k + 2])))
                        for k, (is_code, codes) in enumerate(runs) if is_code and _code(n.value) in codes]
                if near and all(x and not x & held[i] for x in near):
                    self.add("TAB-01", f"products[{i}].ndcs[{j}]", f"How Supplied prints {n.value} next to another product's strength, not next to its own")

    def dose_coverage(self, found: int) -> None:
        """An empty list must mean that the label prints no dose, not that the model gave none."""
        if found:
            return
        span = bodies(self.src.text).get("dosage")
        if span is None:
            self.add("COV-05", "doses", "no dose extracted, and no dosage section found to confirm that there is none")
        elif amounts := [str(m.quantity) for m in find_quantities(self.src.text[slice(*span)]) if lookup(m.quantity.unit).dimension != "percent"]:
            self.add("COV-05", "doses", f"no dose extracted, but the dosage section prints {', '.join(dict.fromkeys(amounts[:6]))}")


def _code(ndc: str) -> str:
    try:
        return normalise_ndc(ndc)
    except ValueError:
        return ndc


def _name_words(s: str) -> set[str]:
    return set(re.findall(r"[a-z]{4,}", s.lower()))  # not "20" or "usp", which many names share


def _words(s: str, *, join_hyphens: bool = False) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", normalise(s, join_hyphens=join_hyphens)[0].lower()))


def uncovered(text: str, spans: list[tuple[int, int]], needed: list[tuple[int, int]] | None = None) -> int:
    """Count of non-space characters in the needed parts of the text (by default all of it) that no request covered."""
    missing = 0
    for pos, stop in needed or [(0, len(text))]:
        for s, e in sorted(spans):
            missing += len(re.sub(r"\s", "", text[pos:min(stop, max(pos, s))]))
            pos = max(pos, e)
        missing += len(re.sub(r"\s", "", text[pos:stop])) if pos < stop else 0
    return missing


def verify(raw: str | dict, source_text: str, *, stop_reason: str = "end_turn",
           unsent: int = 0, drawn_boxes: list[str] | None = None,
           conflicts: list[str] | None = None) -> Report:
    """Check an extraction. Never raises on bad model output: every failure becomes a finding.

    unsent counts the characters a question needed that no request held (uncovered).
    drawn_boxes holds the text of boxes found as lines on the page (boxes.py), which the text itself does not show.
    conflicts names the fields on which the parts of a split label disagreed (chunker.merge).
    """
    c = _Checker(source_text)

    if stop_reason != "end_turn":
        c.add("ENV-01", "$", f"model stopped with {stop_reason!r}; the output is not complete")
    if unsent:
        c.add("ENV-03", "$", f"{unsent} source characters were never sent to the model")
    for name in conflicts or []:
        c.add("ENV-04", name, "parts of the label gave different answers")
    try:
        x = Extraction.model_validate(json.loads(raw) if isinstance(raw, str) else raw)
    except (json.JSONDecodeError, ValidationError, RecursionError) as e:
        c.add("ENV-02", "$", f"output does not match the schema: {str(e)[:300]}")
        return c.report

    if x.labeler:
        c.cited_text("labeler", x.labeler.value, x.labeler.quote)
        c.company(x.labeler.value)
    head, line, _ = source_text.partition("----------")  # DailyMed prints "BRAND- active ingredients form", the company, then a line
    title = head.lower() if line and len(head) <= TITLE_CHARS else ""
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
            if n.quote == n.value and printed_in_pieces(n.value, source_text):
                c.add("CIT-05", path, f"{n.value} is printed in two pieces, broken across a table column", Severity.WARN)
            else:
                c.cited_text(path, n.value, n.quote)
            try:
                normalise_ndc(n.value)
            except ValueError as e:
                c.add("NDC-01", path, str(e))
        if not p.ingredients:
            c.add("COV-03", f"{base}.ingredients", "no active ingredient extracted")
        listed = [(g.name.lower(), g.value, g.unit, g.per_value, g.per_unit) for g in p.ingredients]
        if twice := next((g for g in listed if listed.count(g) > 1), None):
            c.add("COV-06", f"{base}.ingredients", f"{twice[0]} {twice[1]} {twice[2]} is listed twice: a second strength was probably misread")
        for j, g in enumerate(p.ingredients):
            path = f"{base}.ingredients[{j}]"
            c.quote(path, g.quote)
            v = c.quantity(path, g.value, g.unit, g.per_value, g.per_unit, g.quote)
            try:
                if lookup(g.unit).dimension not in STRENGTH_DIMENSIONS:
                    c.add("UNIT-01", path, f"{g.unit} cannot express a strength")
                elif v is not None:
                    c.unit_conflict(path, v, g.unit)
                    c.strength(path, v, g.unit, g.per_value, g.per_unit, g.quote)
                    if g.per_unit is None:
                        c.lost_amount(path, p.dosage_form.value if p.dosage_form else "", g.value, g.unit, g.quote)
                    c.patch_rate(path, p.dosage_form.value if p.dosage_form else "", g.value, g.unit, g.per_unit)
            except UnitError:
                pass  # already reported by UNIT-01
            if not _words(g.name) <= _words(source_text):
                c.add("CIT-03", path, f"ingredient {g.name!r} is not named in the source")
            elif title and not any(w in title for w in _name_words(g.name)):  # part of a word is enough: aprepitant in fosaprepitant
                c.add("STR-04", path, f"{g.name!r} is not in the label's title, which names the active ingredients: it is probably an inactive one")

    c.ndc_coverage([n.value for p in x.products for n in p.ndcs])
    c.table_rows(x.products)
    c.dose_coverage(len(x.doses))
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
