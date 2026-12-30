import pytest

from labelproof.guardrails import Severity
from labelproof.models import Extraction
from labelproof.repair import repair


@pytest.fixture
def x(good):
    return Extraction.model_validate(good)


@pytest.mark.parametrize("quote,low,high,per", [
    ("5 mg/kg", "5", None, "kg"), ("5 to 10 mg/kg/day", "5", "10", "kg/day"), ("5 mg to 10 mg per day", "5", "10", "day"),
    ("5 mg", "5", None, None), ("5 mg/kg or 5 mg/day", "5", None, None), ("5 mg/kg to 10 mg/day", "5", "10", None),
    ("5 mg/5 mL", "5", None, None), ("7 mg/kg", "5", None, None)])
def test_a_denominator_is_added_only_when_the_quote_prints_exactly_one(quote, low, high, per, x, text):
    d = x.doses[0]
    d.quote, d.low, d.high, d.unit, d.per_unit = quote, low, high, "mg", None
    notes = repair(x, text)
    assert d.per_unit == per and [n.rule for n in notes] == (["FIX-01"] if per else [])
    assert all(n.severity is Severity.WARN for n in notes)


def test_a_strength_gets_its_volume_and_a_wrong_one_is_left_for_the_guardrails(x, text):
    i = x.products[0].ingredients[0]
    i.quote, i.value, i.unit, i.per_value, i.per_unit = "250 mg/5 mL", "250", "mg", None, None
    assert [n.rule for n in repair(x, text)] == ["FIX-01"] and (i.per_value, i.per_unit) == ("5", "mL")
    i.per_value, i.per_unit = "1", "mL"
    assert repair(x, text) == [] and i.per_value == "1"


def test_a_drawn_box_the_model_missed_is_filled_in_from_the_page(x, text):
    x.boxed_warning = None
    assert [n.rule for n in repair(x, text, ["WARNING: RISK OF TOXICITY See full words the text orders otherwise"])] == ["FIX-02"]
    assert x.boxed_warning.quote.startswith("WARNING: RISK OF TOXICITY")
    x.boxed_warning = None
    assert repair(x, text, ["not in the text at all"]) == [] and x.boxed_warning is None
    assert repair(x, text) == [] and x.boxed_warning is None


@pytest.mark.parametrize("line,low,high,per,after", [
    ("Take 5 mg twice daily.", "5", None, "day", None), ("Take 2.5 to 5 mg two times a day.", "2.5", "5", "week", None),
    ("Take 40 mg daily.", "40", None, "day", "day"),                    # right as it is
    ("Take 100 mg/day (50 mg twice daily).", "50", "100", "day", "day"),  # two different amounts: blocked, not guessed
    ("Apply 4.5 mg/9 hours.", "4.5", None, "week", "week"), ("Take 5 mg/kg twice daily.", "5", None, "day", "day")])
def test_a_time_the_label_does_not_print_is_removed(line, low, high, per, after, x, text):
    d = x.doses[0]
    d.quote, d.low, d.high, d.unit, d.per_unit = line, low, high, "mg", per
    x.doses = [d]
    notes = repair(x, text + "\n" + line)
    assert d.per_unit == after and [n.rule for n in notes] == ([] if after else ["FIX-03"])


def test_a_time_printed_just_outside_the_quote_is_kept(x, text):
    d = x.doses[0]
    d.quote, d.low, d.high, d.unit, d.per_unit = "up to 77 mg", "77", None, "mg", "day"
    assert repair(x, text + "\nTake up to 77 mg/day.") == [] and d.per_unit == "day"


def test_a_range_with_equal_ends_is_one_amount(x, text):
    d = x.doses[0]
    d.quote, d.low, d.high, d.unit, d.per_unit = "one 5 mg tablet two to three times a day", "5", "5", "mg", None
    assert "FIX-04" in [n.rule for n in repair(x, text)] and d.high is None


def test_the_company_is_taken_from_the_title_when_the_model_names_another(x, text):
    page = "ACMEDIG- digoxin solution\nBryant Ranch Prepack\n----------\n" + text
    assert [n.rule for n in repair(x, page)] == ["FIX-05"]
    assert (x.labeler.value, x.labeler.quote) == ("Bryant Ranch Prepack", "Bryant Ranch Prepack")
    assert repair(x, page) == []
