import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location("memorisation", Path(__file__).parents[1] / "evals" / "memorisation.py")
mem = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mem)


def case(text, *ingredients):
    return {"doc_id": "d", "text": text, "gold": {"ingredients": [
        {"names": ["x"], "value": v, "unit": u, "per_value": "1", "per_unit": None} for v, u in ingredients]}}


def test_changes_every_mention_and_nothing_else():
    c = mem.alter(case("Tablets, 20 mg. Take 20 mg or 120 mg. 0.20 mg. Sold in 20 bottles. 20mg", ("20", "mg")))
    assert c["text"] == "Tablets, 23 mg. Take 23 mg or 120 mg. 0.20 mg. Sold in 20 bottles. 23mg"
    assert c["altered"]["places"] == 3


def test_changes_a_number_inside_a_list_that_shares_one_unit():
    assert mem.alter(case("10, 20 or 40 mg and 20 mg/40 mg", ("20", "mg")))["text"] == "10, 23 or 40 mg and 23 mg/40 mg"


def test_the_new_number_is_not_already_on_the_label():
    assert mem.alter(case("20 mg, see table 23", ("20", "mg")))["altered"]["new"] == "24"


def test_keeps_the_decimals_and_reads_mcg_as_ug():
    assert mem.alter(case("0.5 mcg per tablet", ("0.5", "ug")))["text"] == "0.8 mcg per tablet"


def test_skips_a_strength_two_ingredients_share_or_the_text_never_states():
    assert mem.alter(case("20 mg and 20 mg", ("20", "mg"), ("20", "mg"))) is None
    assert mem.alter(case("no amount here", ("20", "mg"))) is None


def test_a_remembered_value_is_told_from_a_followed_one():
    c = mem.alter(case("20 mg", ("20", "mg")))
    row = {"doc_id": "d", "dead_letter": True, "extraction": {"products": [{"ingredients": [{"value": "20", "unit": "mg"}]}]}}
    assert mem.judge(c, row) == ("remembered", False)
    row["extraction"]["products"][0]["ingredients"][0]["value"] = "23"
    assert mem.judge(c, row) == ("followed", False)
    assert mem.judge(c, None) == ("neither", False)


def test_a_value_with_a_thousands_comma_is_read():
    c = mem.alter(case("2,000 mg/100 mL (20 mg/mL)", ("20", "mg")))
    row = {"doc_id": "d", "dead_letter": True, "extraction": {"products": [{"ingredients": [{"value": "2,000", "unit": "mg"}]}]}}
    assert mem.judge(c, row) == ("neither", False)
