import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent / "evals"))
from parser_effect import with_tables

TEXT = "ACMEDIG tablets\nHOW SUPPLIED\nStrength NDC\n5 mg 12345-678-90\n10 mg 12345-679-90\nREFERENCES\nnone\n"
TABLE = [["Strength", "NDC"], ["5 mg", "12345-678-90"], ["10 mg", "12345-679-90"]]


def test_a_table_is_added_inside_its_own_section_and_nothing_else_changes():
    out, used = with_tables(TEXT, [TABLE])
    assert used == 1 and "| 5 mg | 12345-678-90 |" in out
    assert out.index("| 10 mg") < out.index("REFERENCES") and out.startswith(TEXT[:TEXT.index("REFERENCES")].rstrip())
    assert with_tables(TEXT, []) == (TEXT, 0)


@pytest.mark.parametrize("leak", [
    [["Ingredient Name", "Basis of Strength", "Strength"], ["DIGOXIN", "DIGOXIN", "5 mg"]],
    [["Item Code", "Package Description"], ["NDC:12345-678-90", "100 in 1 BOTTLE"]]])
def test_the_answer_key_tables_are_not_added(leak):
    assert with_tables(TEXT, [leak]) == (TEXT, 0)
