from decimal import Decimal as D

import pytest

from labelproof.units import (
    Quantity,
    UnitError,
    convert,
    equivalent,
    find_quantities,
    lookup,
    parse_number,
    same_quantity,
)


@pytest.mark.parametrize("value,src,dst,want", [
    ("1", "mg", "mcg", "1000"), ("250", "ug", "mg", "0.25"), ("0.1", "g", "mg", "100"),
    ("5", "\u00b5g", "\u03bcg", "5"), ("0.5", "L", "mL", "500"),
])
def test_convert(value, src, dst, want):
    assert convert(D(value), src, dst) == D(want)


@pytest.mark.parametrize("src,dst", [("units", "mg"), ("mEq", "mg"), ("mL", "mg"), ("mmol", "mEq")])
def test_incompatible_units_refuse(src, dst):
    with pytest.raises(UnitError):
        convert(D(1), src, dst)


def test_unknown_unit():
    with pytest.raises(UnitError):
        lookup("mgg")


@pytest.mark.parametrize("raw,want", [("1,000", "1000"), (".5", "0.5"), ("2-1/2", "2.5"), ("2\u00bd", "2.5"), ("0.10", "0.10")])
def test_parse_number(raw, want):
    assert parse_number(raw) == D(want)


@pytest.mark.parametrize("raw", ["", "1,00", "5-10", "ten", "1.2.3", "-5", "1e3", "."])
def test_parse_number_rejects(raw):
    with pytest.raises(UnitError):
        parse_number(raw)


@pytest.mark.parametrize("text,want", [
    ("Tablets: 1, 2, 2-1/2, 3 and 5 mg", ["1 mg", "2 mg", "2.5 mg", "3 mg", "5 mg"]),
    ("20/12.5 mg", ["20 mg", "12.5 mg"]),
    ("1,000 mg", ["1000 mg"]),
    ("10 mg-20 mg", ["10 mg", "20 mg"]),
    ("100 mg/kg/day", ["100 mg/kg/day"]),
    ("125 mg cefdinir per 5 mL", ["125 mg/5mL", "5 mL"]),
    ("0.06 mg of the drug per lb of body weight", ["0.06 mg/lb"]),
    ("5 mg once per day", ["5 mg"]),
    ("Each mL contains prochlorperazine 5 mg and sodium 12 mg. Give 5 mg.", ["5 mg/mL", "12 mg/mL", "5 mg"]),
    ("Each 5 mL of suspension contains 100 mg or 200 mg", ["5 mL", "100 mg/5mL", "200 mg/5mL"]),
    ("Each gram of the 0.05% gel contains 0.5 mg (0.05%)", ["0.05 %", "0.5 mg/g", "0.05 %"]),
    ("Each tablet contains 5 mg", ["5 mg"]),
    ("INR 2-3 for 5 days", []),
    ("250 mcg [0.25 mg] per 1 mL", ["250 mcg/mL", "0.25 mg", "1 mL"]),  # Sandoz digoxin injection
])
def test_find_quantities(text, want):
    assert [str(m.quantity) for m in find_quantities(text)] == want


def test_equivalent_quantities():
    assert same_quantity(Quantity(D(125), "mg", D(5), "mL"), Quantity(D(25), "mg", D(1), "mL"))
    assert same_quantity(Quantity(D(250), "ug", D(1), "mL"), Quantity(D("0.25"), "mg", D(1), "mL"))
    assert not same_quantity(Quantity(D(5), "mg", None, "kg"), Quantity(D(5), "mg", None, "kg/day"))
    assert same_quantity(Quantity(D(5), "mg", D(1), "tablet"), Quantity(D(5), "mg"))


def test_percent_equivalence_is_for_scoring_only():
    pct = Quantity(D("0.005"), "%")
    assert equivalent(pct, Quantity(D("0.05"), "mg", D(1), "g"))
    assert equivalent(Quantity(D("0.05"), "g", D(100), "g"), Quantity(D("0.05"), "%"))
    assert equivalent(Quantity(D(3), "mg", D(1), "mL"), Quantity(D("0.3"), "%"))
    assert not equivalent(pct, Quantity(D("0.5"), "mg", D(1), "g"))
    assert not equivalent(pct, Quantity(D("0.05"), "mg"))
    assert not same_quantity(pct, Quantity(D("0.05"), "mg", D(1), "g"))


@pytest.mark.parametrize("text,want", [("100,000 USP Nystatin Units per gram", "100000 unit/g"), ("50 mg PE per mL", "50 mg/mL")])
def test_unit_wording_from_real_labels(text, want):
    assert str(find_quantities(text)[0].quantity) == want
