"""Unit parsing, exact conversion, and quantity mentions in text.

All arithmetic is Decimal. Floats are never used: 0.1 + 0.2 must not decide a dose check.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation


@dataclass(frozen=True)
class Unit:
    canonical: str
    dimension: str
    factor: Decimal  # multiply by this to reach the dimension's base unit


def _u(canonical: str, dimension: str, factor: str, *aliases: str) -> dict[str, Unit]:
    unit = Unit(canonical, dimension, Decimal(factor))
    return {a.lower(): unit for a in (canonical, *aliases)}


# Aliases include UCUM spellings used in SPL XML (ug, [iU], meq) and spellings used in label text.
# "µ" (U+00B5) and "μ" (U+03BC) look identical and are different characters; both are listed.
UNITS: dict[str, Unit] = {
    **_u("ng", "mass", "0.000001", "nanogram", "nanograms"),
    **_u("mcg", "mass", "0.001", "ug", "\u00b5g", "\u03bcg", "microgram", "micrograms"),
    **_u("mg", "mass", "1", "milligram", "milligrams"),
    **_u("g", "mass", "1000", "gm", "gram", "grams"),
    **_u("kg", "mass", "1000000", "kilogram", "kilograms"),
    **_u("lb", "mass", "453592.37", "lbs", "pound", "pounds"),
    **_u("mL", "volume", "1", "cc", "milliliter", "milliliters"),
    **_u("L", "volume", "1000", "liter", "liters"),
    **_u("mEq", "equivalent", "1", "milliequivalent", "milliequivalents"),
    **_u("mmol", "amount", "1", "millimole", "millimoles"),
    # Deliberately separate from mass: units of activity never convert to mg without a drug-specific
    # potency, so the conversion must fail rather than guess.
    **_u("unit", "activity", "1", "units", "u", "iu", "[iu]", "[usp'u]",
         "international unit", "international units", "usp units"),
    **_u("%", "percent", "1"),
}

# Things that can appear after "/" or "per" without being a convertible unit.
PER_WORDS = {
    "m2": "m2", "m\u00b2": "m2", "day": "day", "hour": "hour", "hr": "hour", "h": "hour",
    "minute": "minute", "min": "minute", "week": "week", "dose": "dose",
    "tablet": "each", "tablets": "each", "capsule": "each", "capsules": "each", "each": "each",
    "1": "each", "{each}": "each", "vial": "each", "patch": "each", "suppository": "each",
}


class UnitError(ValueError):
    pass


def check_per_unit(per_unit: str) -> None:
    """Raise UnitError unless every part of a denominator such as 'kg/day' is known."""
    for part in per_unit.strip().lower().split("/"):
        if part not in PER_WORDS:
            lookup(part)


def lookup(unit: str) -> Unit:
    try:
        return UNITS[unit.strip().lower()]
    except KeyError:
        raise UnitError(f"unknown unit {unit!r}") from None


def convert(value: Decimal, src: str, dst: str) -> Decimal:
    a, b = lookup(src), lookup(dst)
    if a.dimension != b.dimension:
        raise UnitError(f"cannot convert {a.canonical} ({a.dimension}) to {b.canonical} ({b.dimension})")
    return value * a.factor / b.factor


FRACTIONS = {"1/2": "0.5", "1/4": "0.25", "3/4": "0.75", "\u00bd": "0.5", "\u00bc": "0.25", "\u00be": "0.75"}


def parse_number(raw: str) -> Decimal:
    """Parse a label number: '1,000', '.5', '2-1/2', '2½'. Raises UnitError for anything else."""
    s = raw.strip()
    for frac, dec in FRACTIONS.items():
        if s.endswith(frac):
            whole = s[: -len(frac)].rstrip("- ")
            return (parse_number(whole) if whole else Decimal(0)) + Decimal(dec)
    if not re.fullmatch(r"(?:\d{1,3}(?:,\d{3})+|\d+)?(?:\.\d+)?", s) or not s:
        raise UnitError(f"not a number: {raw!r}")
    try:
        return Decimal(s.replace(",", ""))
    except InvalidOperation:
        raise UnitError(f"not a number: {raw!r}") from None


@dataclass(frozen=True)
class Quantity:
    """value unit [per per_value per_unit], e.g. 250 mg per 5 mL."""

    value: Decimal
    unit: str
    per_value: Decimal | None = None
    per_unit: str | None = None

    def canonical(self) -> tuple[str, str, Decimal]:
        """(dimension, per-dimension, amount in base units). Equal tuples mean equal quantities."""
        u = lookup(self.unit)
        amount = self.value * u.factor
        denominator = self.per_value or Decimal(1)
        names = []
        # "kg/day" is a compound denominator: mg/kg/day is not mg/kg.
        for part in filter(None, (self.per_unit or "").strip().lower().split("/")):
            if part in PER_WORDS:
                names.append(PER_WORDS[part])
            else:
                p = lookup(part)
                denominator *= p.factor
                names.append(p.dimension)
        per = "/".join(n for n in names if n != "each")
        return u.dimension, per, (amount / denominator).normalize()

    def __str__(self) -> str:
        per = ""
        if self.per_unit:
            per = f"/{self.per_value if self.per_value not in (None, 1) else ''}{self.per_unit}"
        return f"{self.value} {self.unit}{per}"


@dataclass(frozen=True)
class Mention:
    quantity: Quantity
    raw_number: str
    raw_unit: str
    start: int
    end: int
    inherited: bool  # unit came from a later number in a list: the 1 in "1, 2 and 5 mg"
    diluted: bool  # "500 mg in 100 mL": a concentration, or a 500 mg dose; both readings are valid


def _alternation(words) -> str:
    return "|".join(re.escape(w) for w in sorted(words, key=len, reverse=True))


_NUM = (
    r"(?:\d+[- ]?(?:1/2|1/4|3/4)(?![\d.])|\d*[\u00bd\u00bc\u00be]"
    r"|\d{1,3}(?:,\d{3})+(?:\.\d+)?(?!\d)|\d+(?:\.\d+)?|\.\d+)"
)
_UNIT = rf"(?:{_alternation(UNITS)})(?![A-Za-z])"
_PER = rf"(?:{_alternation(UNITS)}|{_alternation(w for w in PER_WORDS if w not in ('1', '{each}'))})(?![A-Za-z])"
_NUM_RE = re.compile(rf"(?<![A-Za-z\d.])({_NUM})", re.IGNORECASE)
_TAIL_RE = re.compile(
    rf"(?P<list>(?:\s*(?:,\s*and|,\s*or|,|/|-|\u2013|\band\b|\bor\b|\bto\b)\s*{_NUM})*)"
    rf"\s*-?\s*(?:USP\s+(?:[A-Za-z]+\s+)?(?=units\b))?(?P<unit>{_UNIT})(?:\s+PE\b)?"
    rf"(?:(?:\s*[\[(]\s*{_NUM}\s*{_UNIT}\s*[\])])?"  # 250 mcg [0.25 mg] per 1 mL
    rf"\s*(?:/|\bper\b|(?P<in>\bin\b)(?=\s*{_NUM}\s*(?:mL|L)\b))\s*(?P<pv>{_NUM})?\s*(?P<pu>{_PER})"
    rf"(?:\s*(?:/|\bper\b)\s*(?P<pu2>{_PER}))?)?",
    re.IGNORECASE,
)


_AMOUNT = _alternation(a for a, u in UNITS.items() if u.dimension in ("mass", "volume"))
# "125 mg cefdinir per 5 mL": the drug's name stands between the unit and its denominator.
_LATE_PER = re.compile(rf"(?:\s+[A-Za-z'()-]+){{1,6}}?\s+per\s+(?P<pv>{_NUM})?\s*(?P<pu>{_AMOUNT}|m2|m\u00b2)(?![A-Za-z])", re.IGNORECASE)
# "Each mL contains prochlorperazine 5 mg": the denominator comes first and holds to the end of the sentence.
_EACH = re.compile(rf"\beach\s+(?P<pv>{_NUM})?\s*(?P<pu>{_AMOUNT})(?![A-Za-z])(?:(?!\.\s).){{0,80}}?\bcontains?\b"
                   r"(?P<body>(?:(?!\.\s).){0,400})", re.IGNORECASE | re.DOTALL)


def find_quantities(text: str) -> list[Mention]:
    """Every number+unit in text, with units distributed over lists and ranges."""
    out: list[Mention] = []
    each = [(e.start("body"), e.end("body"), e["pv"], e["pu"]) for e in _EACH.finditer(text)]
    for m in _NUM_RE.finditer(text):
        # Skip digits that are the tail of a longer number, such as the 000 in 1,000.
        if m.start() >= 2 and text[m.start() - 1] == "," and text[m.start() - 2].isdigit() \
                and re.match(r"\d{3}(?!\d)", text[m.start():]):
            continue
        tail = _TAIL_RE.match(text, m.end())
        if not tail:
            continue
        unit, end = lookup(tail["unit"]), tail.end()
        pv, pu = tail["pv"], "/".join(filter(None, (_per_name(tail["pu"]), _per_name(tail["pu2"])))) or None
        if not pu and unit.dimension not in ("volume", "percent"):
            if late := _LATE_PER.match(text, end):
                pv, pu, end = late["pv"], _per_name(late["pu"]), late.end()
            elif outer := next((e for e in each if e[0] <= m.start() < e[1]), None):
                pv, pu = outer[2], _per_name(outer[3])
        try:
            q = Quantity(parse_number(m.group(1)), unit.canonical,
                         parse_number(pv) if pv else (Decimal(1) if pu else None), pu)
        except UnitError:
            continue
        out.append(Mention(q, m.group(1), tail["unit"], m.start(), end, bool(tail["list"]),
                           bool(tail["in"])))
    return out


def _per_name(raw: str | None) -> str | None:
    if raw is None:
        return None
    return PER_WORDS.get(raw.lower()) or lookup(raw).canonical


def equivalent(a: Quantity, b: Quantity) -> bool:
    """same_quantity, or equal by the definition of percent: 1% is 10 mg/g by weight, 10 mg/mL by volume.

    For scoring only. The guardrails compare units as printed.
    """
    if same_quantity(a, b):
        return True
    try:
        pct, other = sorted((a.canonical(), b.canonical()), key=lambda c: c[0] != "percent")
    except UnitError:
        return False
    if pct[:2] != ("percent", "") or other[0] != "mass" or other[1] not in ("mass", "volume"):
        return False
    return pct[2] == other[2] * (100 if other[1] == "mass" else Decimal("0.1"))


def same_quantity(a: Quantity, b: Quantity) -> bool:
    try:
        return a.canonical() == b.canonical()
    except UnitError:
        return False
