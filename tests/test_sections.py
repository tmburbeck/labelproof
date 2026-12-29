from labelproof.sections import bodies, pick, strength_places

LABEL = """ZORVEXA tablets
Acme
CONTRAINDICATIONS
See section 4
FULL PRESCRIBING INFORMATION
WARNING: PAW NUMBNESS
Numb for a day.
2 DOSAGE AND ADMINISTRATION
Give 5 mg.
3 DOSAGE FORMS AND STRENGTHS
Tablets: 5 mg
4 CONTRAINDICATIONS
Do not use in pets with quellamide allergy or blue fur.
5 WARNINGS AND PRECAUTIONS
Filler. NDC 11111-222-33 is an older pack.
16 HOW SUPPLIED/STORAGE AND HANDLING
Bottles of 30, NDC 99999-123-30
PACKAGE LABEL.PRINCIPAL DISPLAY PANEL
ZORVEXA 5 mg
"""


def sent(text, question, **kw):
    spans = pick(text, question, **kw)
    return None if spans is None else [text[a:b] for a, b in spans]


def test_the_longest_section_wins_over_highlights():
    a, b = bodies(LABEL)["contraindications"]
    assert "quellamide" in LABEL[a:b] and "Filler" not in LABEL[a:b]


def test_each_question_gets_the_sections_that_answer_it():
    assert sent(LABEL, "doses") == ["2 DOSAGE AND ADMINISTRATION\nGive 5 mg.\n"]
    warnings = "".join(sent(LABEL, "warnings"))
    assert "Numb for a day" in warnings and "quellamide" in warnings and "Filler" not in warnings
    products = "".join(sent(LABEL + "x" * 3000, "products"))
    assert all(s in products for s in ("Acme", "Tablets: 5 mg", "99999-123-30", "11111-222-33"))


def test_a_missing_section_sends_the_whole_label():
    assert pick(LABEL.replace("2 DOSAGE AND ADMINISTRATION", "Directions"), "doses") is None
    assert pick(LABEL.replace("CONTRAINDICATIONS", "Do not"), "warnings") is None
    assert pick(LABEL.replace("HOW SUPPLIED", "PACKS"), "products") is None
    assert pick("", "products") is None


def test_a_drawn_box_without_a_known_title_is_found_or_everything_is_sent():
    text = LABEL.replace("WARNING: PAW NUMBNESS", "Paw numbness alert")
    assert "Numb for a day" in "".join(sent(text, "warnings", drawn_boxes=["Paw numbness alert Numb for a day."]))
    assert pick(text, "warnings", ["a box whose words the text does not hold"]) is None


def test_strengths_are_read_from_forms_supply_and_package():
    text = "".join(LABEL[a:b] for a, b in strength_places(LABEL))
    assert "Tablets: 5 mg" in text and "ZORVEXA 5 mg" in text and "Give 5 mg" not in text
