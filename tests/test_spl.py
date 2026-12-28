import pytest

from labelproof.spl import case

SPL = """<document xmlns="urn:hl7-org:v3"><title>ACMEDIG solution</title><setId root="s1"/><versionNumber value="3"/>
<author><assignedEntity><representedOrganization><name>Acme Labs Inc.</name></representedOrganization></assignedEntity></author>
<component><structuredBody>
<component><section><code code="48780-1"/><title>PRODUCT DATA SECRET</title><subject><manufacturedProduct><manufacturedProduct>
 <code code="12345-678" codeSystem="2.16.840.1.113883.6.69"/><name>Acmedig</name><formCode displayName="SOLUTION"/>
 <asEquivalentEntity><definingMaterialKind><code code="99999-999" codeSystem="2.16.840.1.113883.6.69"/></definingMaterialKind></asEquivalentEntity>
 <ingredient classCode="IACT"><ingredientSubstance><name>WATER</name></ingredientSubstance></ingredient>
 <ingredient classCode="ACTIB"><quantity><numerator value="50" unit="ug"/><denominator value="1" unit="mL"/></quantity>
  <ingredientSubstance><name>DIGOXIN</name></ingredientSubstance></ingredient></manufacturedProduct>
 <consumedIn><substanceAdministration><routeCode displayName="ORAL"/></substanceAdministration></consumedIn>
 <consumedIn><substanceAdministration><routeCode displayName="BUCCAL"/></substanceAdministration></consumedIn>
</manufacturedProduct></subject></section></component>
<component><section><code code="34070-3"/><title>4 CONTRAINDICATIONS</title><text><paragraph>None{extra}.</paragraph>
 <table><tr><td>a</td><td>b</td></tr></table></text>
 <excerpt><highlight><text><paragraph>Short form</paragraph></text></highlight></excerpt></section></component>
</structuredBody></component></document>"""


def build(tmp_path, extra=""):
    p = tmp_path / "x.xml"
    p.write_text(SPL.replace("{extra}", extra))
    return case(p)


def test_answer_key(tmp_path):
    g = build(tmp_path)["gold"]
    assert g["ingredients"] == [{"names": ["digoxin"], "value": "50", "unit": "ug", "per_value": "1", "per_unit": "mL"}]
    assert g["routes"] == ["BUCCAL", "ORAL"] and g["ndcs"] == ["12345-678"] and not g["boxed_warning"]


def test_text_excludes_the_answer_key(tmp_path):
    t = build(tmp_path)["text"]
    assert "SECRET" not in t and "12345" not in t and "WATER" not in t
    assert "a\tb" in t
    assert t.index("Short form") < t.index("4 CONTRAINDICATIONS")


@pytest.mark.parametrize("marker", ["Basis of Strength", "AMOXICILLIN (UNII: 804826J2HU) Basis of 600 mg Strength"])
def test_leaked_key_is_rejected(tmp_path, marker):
    with pytest.raises(ValueError, match="leaked"):
        build(tmp_path, f" {marker}")


def test_external_entities_are_not_resolved(tmp_path):
    p, secret = tmp_path / "x.xml", tmp_path / "secret"
    secret.write_text("TOPSECRET")
    p.write_text(f'<!DOCTYPE d [<!ENTITY e SYSTEM "file://{secret}">]>' + SPL.replace("{extra}", "&e;"))
    assert "TOPSECRET" not in case(p)["text"]
