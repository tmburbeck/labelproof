"""Finish what the model left incomplete, using only what the label prints. Every change is reported as a warning.

The model's own words stay in pipeline.model_calls. The guardrails check the repaired record like any other.
"""

from __future__ import annotations

from .citations import Source
from .guardrails import Finding, Severity
from .models import Extraction, Quoted
from .units import UnitError, find_quantities, lookup, parse_number


def _printed_denominator(values: list[str], unit: str, quote: str) -> tuple[str | None, str] | None:
    """(per_value, per_unit) when the quote prints exactly one for these numbers: "5 mg/kg", or "5 to 10 mg/kg/day"."""
    try:
        want, numbers = lookup(unit), [parse_number(v) for v in values]
    except UnitError:
        return None
    printed = [{(m.quantity.per_value, m.quantity.per_unit) for m in find_quantities(quote)
                if m.quantity.value == n and lookup(m.quantity.unit) == want} for n in numbers]
    if len(printed[-1]) != 1:
        return None
    (last,) = printed[-1]
    if last[1] is None or any(not p or p - {last, (None, None)} for p in printed[:-1]):
        return None
    return (None if last[0] is None else str(last[0])), last[1]


def repair(x: Extraction, text: str, drawn_boxes: list[str] | None = None) -> list[Finding]:
    """Change x in place and say what was changed."""
    notes = []

    def note(rule: str, path: str, message: str) -> None:
        notes.append(Finding(rule, Severity.WARN, path, message))

    for i, p in enumerate(x.products):
        for j, g in enumerate(p.ingredients):
            if g.per_unit is None and (per := _printed_denominator([g.value], g.unit, g.quote)):
                g.per_value, g.per_unit = per
                note("FIX-01", f"products[{i}].ingredients[{j}]", f"denominator {per[0] or ''}{per[1]} taken from the quote")
    for i, d in enumerate(x.doses):
        if d.per_unit is None and (per := _printed_denominator([v for v in (d.low, d.high) if v], d.unit, d.quote)) and per[0] in (None, "1"):
            d.per_unit = per[1]
            note("FIX-01", f"doses[{i}]", f"denominator {per[1]} taken from the quote")

    if x.boxed_warning is None and drawn_boxes:
        src = Source(text)
        for box, n in ((b, n) for b in drawn_boxes for n in (40, 20, 12, 6, 3)):
            if (m := src.find(" ".join(box.split()[:n]))) and m.clean:
                x.boxed_warning = Quoted(quote=text[m.start:m.end])
                note("FIX-02", "boxed_warning", "the model gave none; taken from the box drawn on the page")
                break
    return notes
