import pytest

from labelproof.ndc import normalise_ndc, product_ndc


@pytest.mark.parametrize("raw,want", [
    ("0093-1713-01", "000093-1713-01"), ("12345-678-90", "012345-0678-90"),
    ("12345-6789-0", "012345-6789-00"), ("NDC 12345-0678-90", "012345-0678-90"),
    ("012345-0678-90", "012345-0678-90"), ("70518-0255", "070518-0255"),
])
def test_normalise(raw, want):
    assert normalise_ndc(raw) == want


@pytest.mark.parametrize("raw", ["1234567890", "123-456-78", "12345-67-890", "", "12345-6789-012"])
def test_reject(raw):
    with pytest.raises(ValueError):
        normalise_ndc(raw)


def test_product():
    assert product_ndc("12345-678-90") == product_ndc("12345-0678-90") == "012345-0678"
