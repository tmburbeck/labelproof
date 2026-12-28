from lxml import etree

from labelproof.pmc import grid, usable


def t(s):
    return etree.fromstring(f"<table>{s}</table>")


def test_spans_are_expanded():
    rows, head = grid(t('<thead><tr><th rowspan="2">Drug</th><th colspan="2">Dose</th></tr><tr><th>mg</th><th>mL</th></tr></thead>'
                        "<tbody><tr><td>A</td><td>5</td><td>1</td></tr></tbody>"))
    assert head == 2
    assert rows == [["Drug", "Dose", "Dose"], ["Drug", "mg", "mL"], ["A", "5", "1"]]


def test_ragged_table_is_rejected():
    assert grid(t("<tr><td>1</td><td>2</td></tr><tr><td>1</td></tr>")) is None


def test_usable_needs_header_and_numbers():
    body = [["x", "1", "2"]] * 5
    assert usable([["h", "a", "b"], *body], 1)
    assert not usable(body, 0)
    assert not usable([["h", "a", "b"], *[["x", "y", "z"]] * 5], 1)


def test_latex_source_is_not_visible_text():
    rows, _ = grid(t("<tr><td>a<break/>b<inline-formula><alternatives><tex-math>\\documentclass{x}</tex-math><math>h1</math>"
                     "</alternatives></inline-formula> mg</td></tr>"))
    assert rows == [["a bh1 mg"]]


def test_prose_with_digits_is_not_a_numeric_table():
    prose = "Patients were followed for 12 months after the second visit"
    assert not usable([["h", "a", "b"], *[["x", prose, prose]] * 5], 1)
