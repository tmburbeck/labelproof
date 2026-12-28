import pytest

TEXT = """ACMEDIG- digoxin solution
Acme Labs Inc.

WARNING: RISK OF TOXICITY

See full prescribing information for complete boxed warning.

3 DOSAGE FORMS AND STRENGTHS

Digoxin oral solution: 50 mcg/mL. Tablets: 62.5 mcg, 125 mcg and 2.5 mg.
Give 5 to 10 mcg/kg/day. NDC 12345-678-90

4 CONTRAINDICATIONS

Ventricular fibrillation.

Known hypersensitivity to digoxin or other forms of digitalis.

5 WARNINGS AND PRECAUTIONS

None listed.
"""


@pytest.fixture
def text():
    return TEXT


@pytest.fixture
def good():
    return {
        "labeler": {"value": "Acme Labs", "quote": "Acme Labs Inc."},
        "products": [{
            "name": {"value": "ACMEDIG", "quote": "ACMEDIG- digoxin solution"},
            "dosage_form": {"value": "solution", "quote": "Digoxin oral solution"},
            "routes": [{"value": "oral", "quote": "Digoxin oral solution"}],
            "ndcs": [{"value": "12345-678-90", "quote": "NDC 12345-678-90"}],
            "ingredients": [{"name": "digoxin", "value": "50", "unit": "mcg", "per_value": "1",
                             "per_unit": "mL", "quote": "Digoxin oral solution: 50 mcg/mL"}]}],
        "boxed_warning": {"quote": "WARNING: RISK OF TOXICITY"},
        "contraindications": [{"quote": "Ventricular fibrillation."},
                              {"quote": "Known hypersensitivity to digoxin or other forms of digitalis."}],
        "doses": [{"low": "5", "high": "10", "unit": "mcg", "per_unit": "kg/day", "quote": "Give 5 to 10 mcg/kg/day"}],
    }
