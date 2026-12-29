import pytest

from labelproof.citations import Source


@pytest.mark.parametrize("source,quote", [
    ("dose is\n  5 mg daily", "dose is 5 mg daily"),
    ("contra-\nindicated in", "contraindicated in"),
    ("low-\ndose", "low-dose"),
    ("ef\ufb01cacy", "efficacy"),
    ("5\u201310 mg", "5-10 mg"),
    ("5 \u00b5g", "5 \u03bcg"),
])
def test_typography_is_forgiven(source, quote):
    m = Source(source).find(quote)
    assert m and m.clean


@pytest.mark.parametrize("source,quote", [
    ("5 mg", "5 mcg"), ("5 \u00b5g", "5 mg"), ("5.0 mg", "50 mg"),
    ("10\u2079 cells", "109 cells"),  # NFKC would make these equal
    ("5-\n10 mg", "510 mg"),
    ("not recommended", "recommended for all"),
])
def test_content_changes_are_not_forgiven(source, quote):
    assert Source(source).find(quote) is None


@pytest.mark.parametrize("source,quote", [
    ("2.5 mg", "5 mg"), ("15 mg", "5 mg"), ("1,500 mg", "500 mg"), (".5 mg", "5 mg"), ("5 mg", "5 m"),
    ("1.5 mg", "1"),
])
def test_cut_tokens_are_not_clean(source, quote):
    m = Source(source).find(quote)
    assert m and not m.clean


def test_prefers_a_clean_occurrence():
    m = Source("2.5 mg or 5 mg").find("5 mg")
    assert m.clean and m.start == 10


def test_letter_digit_boundary_is_clean():
    assert Source("NDC 68645-300-59Store below").find("68645-300-59").clean


def test_offsets_point_into_the_original():
    src = "x  contra-\nindicated  y"
    m = Source(src).find("contraindicated")
    assert src[m.start:m.end] == "contra-\nindicated"


def test_empty_quote():
    assert Source("abc").find("  ") is None


def test_only_a_full_stop_after_a_word_is_forgiven():
    s = Source("Contraindications: None (4)\nGive 2.5 mg/mL")
    assert s.find("None.") and s.places("None.")
    assert s.find("Nothing.") is None and s.find("None!") is None and not s.find("2.").clean
