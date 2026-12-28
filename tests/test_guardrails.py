import copy
import json

import pytest

from labelproof.guardrails import Severity, Verdict, verify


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
    ("NUM-03", lambda x: x["doses"][0].update(low="10", high="5")),
    ("UNIT-01", set_((*I, "unit"), "spoonfuls")),
    ("UNIT-01", set_((*I, "unit"), "mL")),
    ("UNIT-02", set_((*I, "unit"), "mg")),
    ("UNIT-03", lambda x: ing(x).update(per_unit=None, per_value=None)),
    ("UNIT-03", set_((*I, "per_value"), "5")),
    ("UNIT-03", set_(("doses", 0, "per_unit"), "kg")),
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


@pytest.mark.parametrize("raw", ["", "{", "null", "[]", "{}", '{"labeler":'])
def test_bad_output_never_raises(raw, text):
    assert "ENV-02" in rules(raw, text)


@pytest.mark.parametrize("reason", ["max_tokens", "refusal", "schema_enforcement_failed", "model_context_window_exceeded"])
def test_incomplete_stop_reason_blocks_even_valid_json(reason, good, text):
    assert "ENV-01" in rules(good, text, stop_reason=reason)


def test_unsent_chunk_blocks(good, text):
    n = len(text)
    assert not rules(good, text, chunk_spans=[(0, 200), (150, n)])
    assert "ENV-03" in rules(good, text, chunk_spans=[(0, 200), (260, n)])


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
