import copy
import json

import pytest

from labelproof.guardrails import Severity, Verdict, company_line, uncovered, verify


def rules(x, text, severity=Severity.BLOCK, **kw):
    return {f.rule for f in verify(x, text, **kw).findings if f.severity is severity}


def ing(x):
    return x["products"][0]["ingredients"][0]


def test_good_extraction_is_accepted(good, text):
    r = verify(good, text)
    assert r.findings == [] and r.verdict is Verdict.ACCEPTED


def test_deterministic(good, text):
    ing(good)["unit"] = "mg"
    assert verify(good, text).to_dict() == verify(json.dumps(good), text).to_dict()


def set_(path, value):
    def edit(x):
        for k in path[:-1]:
            x = x[k]
        x[path[-1]] = value
    return edit


I = ("products", 0, "ingredients", 0)

CASES = [
    ("CIT-01", set_((*I, "quote"), "Digoxin solution 50 mcg/mL exactly")),
    ("CIT-02", set_(("contraindications", 0, "quote"), "entricular fibrillation.")),
    ("CIT-03", set_(("products", 0, "name", "value"), "Lanoxin")),
    ("CIT-03", set_((*I, "name"), "warfarin")),
    ("NUM-01", set_((*I, "value"), "fifty")),
    ("NUM-01", set_((*I, "value"), "0")),
    ("NUM-02", set_((*I, "value"), "500")),
    ("UNIT-01", set_((*I, "unit"), "spoonfuls")),
    ("UNIT-01", set_((*I, "unit"), "mL")),
    ("UNIT-02", set_((*I, "unit"), "mg")),
    ("UNIT-03", lambda x: ing(x).update(per_unit=None, per_value=None)),
    ("UNIT-03", set_((*I, "per_value"), "5")),
    ("NDC-01", lambda x: x["products"][0]["ndcs"][0].update(value="678-90", quote="678-90")),
    ("COV-01", set_(("contraindications",), [])),
    ("COV-01", set_(("boxed_warning",), None)),
    ("COV-02", lambda x: x["contraindications"].pop()),
    ("COV-03", set_(("products",), [])),
    ("COV-03", set_(("products", 0, "ingredients"), [])),
    ("ENV-02", set_(("confidence",), 0.99)),
    ("ENV-02", lambda x: x.pop("products")),
]


@pytest.mark.parametrize("rule,edit", CASES, ids=[f"{r}-{i}" for i, (r, _) in enumerate(CASES)])
def test_each_rule_blocks(rule, edit, good, text):
    x = copy.deepcopy(good)
    edit(x)
    assert rule in rules(x, text)
    assert verify(x, text).verdict is Verdict.DEAD_LETTER


def test_a_denominator_may_come_first_and_cannot_be_dropped(good, text):
    line = "Each 5 mL contains digoxin 7 mcg as the base."
    text = text.replace("50 mcg/mL.", "50 mcg/mL and 7 mcg/5 mL.")
    ing(good).update(quote=line, value="7", per_value="5", per_unit="mL")
    assert not rules(good, text + "\n" + line)
    ing(good)["quote"] = "digoxin 7 mcg as the base."  # the label around the quote still says "Each 5 mL"
    assert not rules(good, text + "\n" + line)
    ing(good).update(per_value=None, per_unit=None)
    assert rules(good, text + "\n" + line) == {"UNIT-03", "VOL-02"}


def test_a_quote_that_stops_before_the_denominator_is_blocked(good, text):
    ing(good).update(quote="50 mcg", per_value=None, per_unit=None)
    assert rules(good, text) == {"UNIT-03", "VOL-02"}


def test_capitals_in_a_name_only_warn_but_stay_exact_elsewhere(good, text):
    good["labeler"] = {"value": "ACME LABS", "quote": "ACME LABS INC."}
    r = verify(good, text)
    assert [f.rule for f in r.findings] == ["CIT-04"] and r.verdict is Verdict.ACCEPTED_WITH_WARNINGS
    good["labeler"] = {"value": "ACME LAB", "quote": "ACME LAB"}  # still may not cut a word
    assert "CIT-01" in rules(good, text)
    good["labeler"] = None
    ing(good)["quote"] = ing(good)["quote"].upper()
    assert "CIT-01" in rules(good, text)


def test_a_bare_quote_with_two_meanings_cannot_support_a_strength_without_its_denominator(good, text):
    text = text.replace("50 mcg/mL.", "50 mcg/mL and 7 mcg/mL.") + "\nEach mL contains digoxin 7 mcg. Inject 7 mcg once."
    ing(good).update(quote="7 mcg", value="7", per_value=None, per_unit=None)
    assert rules(good, text) == {"UNIT-03", "VOL-02"}
    ing(good).update(per_unit="mL")
    assert not rules(good, text)


@pytest.mark.parametrize("line,low,unit,per_unit,blocked", [
    ("If creatinine clearance is 70 mL/min or less, give less.", "70", "mL", "minute", True),
    ("If CrCl is 30 to 50 mL/min, give less.", "30", "mL", "minute", True),
    ("For eGFR below\n45 mL/min/1.73 m2, stop.", "45", "mL", "minute", True),
    ("Adults who weigh over 40 kg may start.", "40", "kg", None, True),
    ("Infuse at 2 mL/min for an hour.", "2", "mL", "minute", False),
    ("If creatinine clearance is low, give 10 mL once.", "10", "mL", None, False),
    ("If creatinine clearance is 70 mL/min, give 5 mg/kg.", "5", "mg", "kg", False),
])
def test_a_kidney_test_or_body_weight_is_not_a_dose(line, low, unit, per_unit, blocked, good, text):
    good["doses"] = [{"quote": line, "low": low, "high": None, "unit": unit, "per_unit": per_unit}]
    assert rules(good, text + "\n" + line) == ({"NUM-04"} if blocked else set())


def test_the_kidney_word_may_stand_before_the_quote(good, text):
    good["doses"] = [{"quote": "70 mL/min or less", "low": "70", "high": None, "unit": "mL", "per_unit": "minute"}]
    assert rules(good, text + "\nCreatinine clearance of 70 mL/min or less") == {"NUM-04"}


@pytest.mark.parametrize("raw", ["", "{", "null", "[]", "{}", '{"labeler":'])
def test_bad_output_never_raises(raw, text):
    assert "ENV-02" in rules(raw, text)


@pytest.mark.parametrize("reason", ["max_tokens", "refusal", "schema_enforcement_failed", "model_context_window_exceeded"])
def test_incomplete_stop_reason_blocks_even_valid_json(reason, good, text):
    assert "ENV-01" in rules(good, text, stop_reason=reason)


def test_unsent_chunk_blocks(good, text):
    n = len(text)
    assert uncovered(text, [(0, 200), (150, n)]) == 0
    left = uncovered(text, [(0, 200), (260, n)])
    assert left > 0 and "ENV-03" in rules(good, text, unsent=left)
    assert uncovered(text, [(0, 200), (260, n)], needed=[(50, 180), (300, n)]) == 0


def test_diluted_strength_needs_its_denominator(good, text):
    text = text.replace("50 mcg/mL", "500 mcg in 2 mL")
    ing(good).update(value="500", per_value="2", quote="500 mcg in 2 mL")
    assert not rules(good, text)
    ing(good).update(per_value=None, per_unit=None)
    assert "UNIT-03" in rules(good, text)


@pytest.mark.parametrize("old,new,rule", [
    ("50 mcg/mL", "50.0 mcg/mL", "UNIT-05"),
    ("50 mcg/mL", ".5 mcg/mL", "UNIT-05"),
    ("50 mcg/mL", "50 \u00b5g/mL", "UNIT-05"),
    ("50 mcg/mL", "50 mcg/mL and 0.5 mg (50 mcg)", "UNIT-06"),
    ("2.5 mg", "50 mg", "UNIT-04"),
])
def test_warnings_do_not_block(old, new, rule, good, text):
    text = text.replace(old, new, 1)
    if old == "50 mcg/mL":
        g = ing(good)
        g["quote"] = g["quote"].replace(old, new)
        g["value"] = {"50.0 mcg/mL": "50.0", ".5 mcg/mL": ".5"}.get(new, "50")
    r = verify(good, text)
    assert rule in {f.rule for f in r.findings}
    assert r.verdict is Verdict.ACCEPTED_WITH_WARNINGS, r.blocks()


def test_boxed_warning_found_without_the_phrase(good):
    # Older-format labels only carry the capitalised heading (seen on a real diclofenac label).
    from labelproof.guardrails import _BOXED
    assert _BOXED.search("x\nWARNING: RISK OF SERIOUS CARDIOVASCULAR EVENTS\ny")
    assert not _BOXED.search("x\nWARNINGS\ny")


@pytest.mark.parametrize("value,quote", [("contraindicated", "contra-\nindicated"), ("ACMEDIG", "ACMEDIG- digoxin"),
                                         ("low-dose", "low-dose")])
def test_value_support_handles_hyphens(value, quote, good, text):
    good["labeler"] = {"value": value, "quote": quote}
    assert not rules(good, text + quote)


def test_heading_after_a_page_break(good, text):
    good["contraindications"] = []
    assert "COV-01" in rules(good, text.replace("4 CONTRAINDICATIONS", "\f4 CONTRAINDICATIONS"))


def test_coverage_is_measured_inside_the_section(good, text):
    # The same sentences appear first in Highlights.
    summary = "Ventricular fibrillation.\nKnown hypersensitivity to digoxin or other forms of digitalis.\n"
    assert not rules(good, summary + text)


def test_drawn_box_must_be_reported(good, text):
    good["boxed_warning"] = None
    plain = text.replace("WARNING: RISK OF TOXICITY", "Risk of toxicity").replace("complete boxed warning", "details")
    assert "COV-01" not in rules(good, plain)
    assert "COV-01" in rules(good, plain, drawn_boxes=["Risk of toxicity"])


def test_the_weight_of_the_salt_is_not_the_strength(good, text):
    line = "Each tablet contains 7.5 mg of digoxin citrate (equivalent to 6 mg of digoxin)."
    ing(good).update(quote="7.5 mg of digoxin citrate", value="7.5", unit="mg", per_value=None, per_unit=None)
    assert "STR-01" in rules(good, text + "\n" + line)
    ing(good).update(quote="6 mg of digoxin", value="6")
    assert "STR-01" not in rules(good, text + "\n" + line)


@pytest.mark.parametrize("value,unit,blocked", [("62.5", "mcg", False), ("0.125", "mg", False), ("7", "mg", True), ("300", "mcg", True)])
def test_a_strength_must_stand_where_the_label_lists_its_strengths(value, unit, blocked, good, text):
    ing(good).update(quote=f"{value} {unit} was studied", value=value, unit=unit, per_value=None, per_unit=None)
    assert ("STR-02" in rules(good, f"{text}\n{value} {unit} was studied")) is blocked


def test_tube_sizes_are_not_strengths_and_percent_is_compared(good, text):
    ing(good).update(quote="0.5 mg/g", value="0.5", unit="mg", per_value="1", per_unit="g")
    plain = text.replace("Digoxin oral solution: 50 mcg/mL. Tablets: 62.5 mcg, 125 mcg and 2.5 mg.", "Digoxin oral solution: {}") + "\nIt has 0.5 mg/g."
    assert "STR-02" not in rules(good, plain.format("30 g tube."))
    assert "STR-02" not in rules(good, plain.format("0.05%, 30 g tube."))
    assert "STR-02" in rules(good, plain.format("0.1%, 30 g tube."))


@pytest.mark.parametrize("line,low,ok", [
    ("Take 40 mg daily.", "40", True), ("Take 40 mg once daily.", "40", True), ("Take 5 mg to 60 mg per day.", "5", True),
    ("Take 75 mg of digoxin a day.", "75", True), ("The 9 mg total daily dose", "9", True),
    ("Take 40 mg twice daily.", "40", False), ("Take 75 mg of digoxin three times a day.", "75", False), ("Take 40 mg.", "40", False),
    ("Take 40 mg daily every other week.", "40", False)])
def test_a_daily_amount_may_be_printed_in_words(line, low, ok, good, text):
    good["doses"] = [{"low": low, "high": None, "unit": "mg", "per_unit": "day", "quote": line}]
    assert rules(good, text + "\n" + line) == (set() if ok else {"UNIT-03"})


def test_cross_references_do_not_count_as_missing_contraindications(good, text):
    more = text.replace("Ventricular fibrillation.", "Ventricular fibrillation [see Warnings and Precautions (5.7, 5.9), Adverse Reactions (6.1)].")
    good["contraindications"][0]["quote"] = "Ventricular fibrillation"
    assert "COV-02" not in {f.rule for f in verify(good, more).findings}
    lost = text.replace("Ventricular fibrillation.", "Ventricular fibrillation.\n\nPre-existing hypocalcemia.")
    assert "COV-02" in rules(good, lost)


def test_every_ndc_in_how_supplied_must_be_extracted(good, text):
    assert "COV-04" in rules(good, text.replace("NDC 12345-678-90", "NDC 12345-678-90 and 12345-679-90"))
    assert "COV-04" not in rules(good, text.replace("NDC 12345-678-90", "NDC 12345-678-90 and 12345-678-30"))
    assert "COV-04" not in rules(good, text + "\nCompared with NDC 55555-444-33")


def test_orally_supports_oral_only_for_a_route(good, text):
    good["products"][0]["routes"] = [{"value": "oral", "quote": "Take orally"}]
    assert not rules(good, text + "\nTake orally")
    good["products"][0]["name"] = {"value": "oral", "quote": "Take orally"}
    assert "CIT-03" in rules(good, text + "\nTake orally")


def test_a_patch_is_sold_by_its_rate_not_by_what_it_holds(good, text):
    ing(good).update(quote="contains 36 mg", value="36", unit="mg", per_value=None, per_unit=None)
    page = "Digoxin transdermal system\n" + text + "\nHOW SUPPLIED\nEach patch, 3.9 mg/day, contains 36 mg of digoxin. NDC 0143-1240-01"
    assert "STR-03" in rules(good, page)
    assert "STR-03" not in rules(good, page.replace("transdermal system", "tablet"))
    ing(good).update(quote="3.9 mg/day", value="3.9", per_value="1", per_unit="day")
    assert "STR-03" not in rules(good, page)


@pytest.mark.parametrize("rule,edit", [
    ("NUM-03", lambda x: x["doses"][0].update(low="10", high="5")), ("UNIT-03", set_(("doses", 0, "per_unit"), "kg")),
    ("CIT-01", set_(("doses", 0, "quote"), "Give 5 to 10 mcg/kg/day at noon")), ("COV-05", set_(("doses",), []))])
def test_a_bad_or_missing_dose_withholds_only_the_doses(rule, edit, good, text):
    edit(good)
    r = verify(good, text)
    assert rule in {f.rule for f in r.blocks()} and r.verdict is Verdict.ACCEPTED_WITHOUT_DOSES
    ing(good).update(unit="mg")  # and with any other field wrong, nothing is released
    assert verify(good, text).verdict is Verdict.DEAD_LETTER


def test_no_doses_is_accepted_only_when_the_dosage_section_prints_none(good, text):
    good["doses"] = []
    page = "Acme cream\n2 DOSAGE AND ADMINISTRATION\nApply a thin film twice daily.\n3 DOSAGE FORMS AND STRENGTHS\nCream\n"
    assert "COV-05" not in rules(good, page)
    assert "COV-05" in rules(good, page.replace("a thin film", "2 g"))
    assert "COV-05" in rules(good, page.replace("DOSAGE AND ADMINISTRATION", "HOW TO USE"))


def test_the_same_strength_twice_on_one_product_is_a_misreading(good, text):
    good["products"][0]["ingredients"].append(copy.deepcopy(ing(good)))
    assert "COV-06" in {f.rule for f in verify(good, text).blocks()}


@pytest.mark.parametrize(("table", "ok"), [
    ("Count 5 mg 10 mg\n71610-\n-\n45 680-45\n", True), ("15 gram NDC 71610-\ntubes 680-45\n", True),
    ("Count 5 mg 10 mg\n71610-\n-\n45 680-46\n", False),             # another package code
    ("NDC 71610-\n51407-\n680-45\n", False), ("680-45\n", False),    # another company's prefix is nearer, or there is none
    ("NDC 71610-\n" + "filler words " * 20 + "680-45\n", False), ("NDC 71610-\n1680-45\n", False)])
def test_an_ndc_broken_across_a_table_column_is_accepted_with_a_warning(table, ok, good, text):
    good["products"][0]["ndcs"].append({"value": "71610-680-45", "quote": "71610-680-45"})
    r = verify(good, text + "\n" + table)
    assert ("CIT-05" in {f.rule for f in r.findings}, "CIT-01" in {f.rule for f in r.blocks()}) == (ok, not ok)


def _two_products(good, strengths, per_value=None, per_unit=None):
    """The good product, once with each strength and its own code."""
    out = []
    for value, code in strengths:
        p = copy.deepcopy(good["products"][0])
        p["ingredients"][0] |= {"value": value, "unit": "mg", "per_value": per_value, "per_unit": per_unit}
        p["ndcs"] = [{"value": code, "quote": code}]
        out.append(p)
    good["products"] = out


@pytest.mark.parametrize("layout", [
    "5 mg white round NDC 11111-222-01\n10 mg blue oval NDC 11111-333-01\n",
    "5 mg tablets: white, round\nBottles of 60:\nNDC 11111-222-01\n10 mg tablets: blue\nBottles of 60:\nNDC 11111-333-01\n",
    "NDC 11111-222-01 5 mg\nNDC 11111-333-01 10 mg\n"])
def test_a_code_paired_with_another_rows_strength_is_blocked(layout, good, text):
    for codes, blocked in ((("11111-222-01", "11111-333-01"), False), (("11111-333-01", "11111-222-01"), True)):
        _two_products(good, zip(("5", "10"), codes))
        assert ("TAB-01" in {f.rule for f in verify(good, text + "\nHOW SUPPLIED\n" + layout).blocks()}) == blocked


def test_the_contents_of_a_vial_are_not_another_products_concentration(good, text):
    _two_products(good, (("1", "11111-222-01"), ("10", "11111-333-01")), "1", "mL")
    table = "\nHOW SUPPLIED\n10 mg/10 mL vial NDC 11111-222-01\n10 mg vial NDC 11111-222-01\n10 mg/mL vial NDC 11111-333-01\n"
    assert "TAB-01" not in {f.rule for f in verify(good, text + table).findings}


def test_a_table_with_the_strengths_across_the_top_proves_no_pairing(good, text):
    for codes in (("11111-222-01", "11111-333-01"), ("11111-333-01", "11111-222-01")):
        _two_products(good, zip(("5", "10"), codes))
        assert "TAB-01" not in {f.rule for f in verify(good, text + "\nHOW SUPPLIED\nCount 5 mg 10 mg\n30 11111-222-01 11111-333-01\n").findings}


def test_a_dropped_table_row_is_blocked_for_a_product_and_warned_for_a_package_size(good, text):
    _two_products(good, (("5", "11111-222-01"), ("10", "11111-333-01")))
    text = text.replace(" NDC 12345-678-90", "") + "\nHOW SUPPLIED\n5 mg NDC 11111-222-01\n5 mg NDC 11111-222-05\n10 mg NDC 11111-333-01\n"
    whole = verify(good, text)
    assert "COV-04" not in {f.rule for f in whole.blocks()} and "COV-07" in {f.rule for f in whole.findings} - {f.rule for f in whole.blocks()}
    good["products"].pop()
    assert "COV-04" in {f.rule for f in verify(good, text).blocks()}


def test_an_inactive_ingredient_listed_as_active_is_blocked(good, text):
    text = text.replace("Acme Labs Inc.\n", "Acme Labs Inc.\n----------\n", 1) + "\nEach mL also contains phenol 5 mg/mL.\n"
    assert "STR-04" not in {f.rule for f in verify(good, text).findings}
    prodrug = verify(good, text.replace("ACMEDIG- digoxin", "ACMEDIG- fosdigoxin", 1))
    assert "STR-04" not in {f.rule for f in prodrug.findings}
    good["products"][0]["ingredients"].append({"name": "phenol", "value": "5", "unit": "mg", "per_value": "1", "per_unit": "mL",
                                               "quote": "phenol 5 mg/mL"})
    assert {f.rule for f in verify(good, text).blocks()} >= {"STR-04"}
    assert "STR-04" not in {f.rule for f in verify(good, text.replace("----------\n", "")).findings}  # no title line: nothing to compare with


@pytest.mark.parametrize(("quote", "form", "rule"), [
    ("20 mg (2% w/w) of digoxin, USP per gram", "cream", "VOL-01"),      # the skin cream of the benchmark
    ("Each 5 mL contains digoxin 20 mg", "tablet", "VOL-01"),
    ("digoxin 20 mg", "syrup", "VOL-02"), ("digoxin 20 mg", "oral solution", "VOL-02"),   # the cough syrup of the benchmark
    ("digoxin 20 mg", "powder, for solution", None), ("digoxin 20 mg", "injection, solution", None), ("digoxin 20 mg", "tablet", None),
    ("20 mg of digoxin in each 20 mL vial", "injection", None)])
def test_an_amount_that_lost_its_volume_is_blocked(quote, form, rule, good, text):
    ing(good).update(quote=quote, value="20", unit="mg", per_value=None, per_unit=None)
    good["products"][0]["dosage_form"] = {"value": form, "quote": form}
    found = rules(good, f"{text}\n{quote}\n{form}\n")
    assert {r for r in found if r.startswith("VOL")} == ({rule} if rule else set())


def test_a_single_packet_of_gel_may_have_a_bare_amount(good, text):
    ing(good).update(quote="digoxin 20 mg", value="20", unit="mg", per_value=None, per_unit=None)
    good["products"][0]["dosage_form"] = {"value": "gel", "quote": "gel"}
    page = text + "\nHOW SUPPLIED\nDigoxin gel, digoxin 20 mg per packet. NDC 12345-678-90"
    assert "VOL-02" not in rules(good, page)
    assert "VOL-02" in rules(good, page.replace("per packet", "in a tube of 30 g"))


TITLE = "ACMEDIG- digoxin solution\nBryant Ranch Prepack\n{note}----------\nManufactured by Acme Labs Inc.\n"


@pytest.mark.parametrize("note", ["", "Reference Label Set Id: 1-2-3\n",
                                  "Disclaimer: This drug has not been found by FDA to be safe\nand effective, click here.\n",
                                  "Disclaimer: This homeopathic product has not been evaluated\nfor safety or efficacy.\n"])
def test_the_company_must_be_the_one_in_the_title(note, good, text):
    page = TITLE.format(note=note) + text
    for value, ok in (("Acme Labs", False), ("ACMEDIG", False), ("Bryant Ranch Prepack", True), ("Bryant Ranch", True)):
        good["labeler"] = {"value": value, "quote": value}
        assert ("LAB-01" not in rules(good, page)) == ok, value
    good["labeler"] = {"value": "Acme Labs", "quote": "Acme Labs"}
    assert "LAB-01" not in rules(good, text)  # no title block: nothing to compare with


def test_a_company_name_over_two_lines_is_read_whole():
    name = "The University of Utah DBA Cyclotron Radiochemistry Lab / Huntsman Cancer Institute"
    assert company_line("FLUDEOXYGLUCOSE- fludeoxyglucose injection\n" + name.replace("Cancer ", "Cancer\n") + "\n----------\n") == name
    long_product = "ACMEDIG- digoxin and a very long list of other ingredients that goes on, and on,\nsolution\nAcme Labs\n----------\n"
    assert company_line(long_product) == "Acme Labs"
