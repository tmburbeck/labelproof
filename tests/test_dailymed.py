from collections import Counter

import pytest
from lxml import etree

from labelproof import dailymed as dm

TABLE = "Product Information\nProduct Type\nItem Code (Source)\nNDC:1-1\nIngredient Name\nX (UNII: ABC)\n"


def test_product_table_is_removed():
    assert dm.remove_product_data("Dose 5 mg\nPrincipal Display Panel\n" + TABLE) == "Dose 5 mg\nPrincipal Display Panel\n"


def test_earlier_heading_with_the_same_words_does_not_truncate_the_label():
    text = "Product Information\nReal content 5 mg\n" + TABLE
    assert "Real content 5 mg" in dm.remove_product_data(text)


@pytest.mark.parametrize("text", ["no table here", "X (UNII: ABC)\nProduct Information\n"])
def test_uncertain_cuts_are_refused(text):
    with pytest.raises(ValueError):
        dm.remove_product_data(text)


@pytest.mark.parametrize("text,ok", [("Revised: 8/2025 x Revised: 6/2026", True), ("Revised: 8/2025", False),
                                     ("Revised: 6/2026 x Revised: 7/2026", False), ("", False)])
def test_versions_match(text, ok):
    root = etree.fromstring('<document xmlns="urn:hl7-org:v3"><effectiveTime value="20260624"/></document>')
    assert dm.versions_match(root, text) is ok


def test_quotas_add_up():
    q = dm.quotas()
    assert {s: sum(n for (t, _), n in q.items() if t == s) for s in dm.SIZES} == dm.SIZES


def test_split_is_by_ingredient():
    assert dm.split_of(["warfarin"]) == "dev"  # rules were developed on it
    sides = Counter(dm.split_of([f"drug{i}"]) for i in range(1000))
    assert 100 < sides["dev"] < 200
    test_drug = next(f"drug{i}" for i in range(99) if dm.split_of([f"drug{i}"]) == "test")
    assert dm.split_of(["warfarin", test_drug]) is None


def test_download_is_atomic_and_remembers_missing(tmp_path, monkeypatch):
    calls = []

    def fake(url):
        calls.append(url)
        if "gone" in url:
            raise dm.Gone(url)
        if "none" in url:
            return b"None"
        return b"<html>error" if "bad" in url else b"%PDF-1"

    monkeypatch.setattr(dm, "fetch", fake)
    for _ in range(2):
        assert dm.cached(tmp_path / "a", "ok", b"%PDF") and dm.cached(tmp_path / "b", "gone", b"%PDF") is None
    assert len(calls) == 2
    assert dm.cached(tmp_path / "d", "none", b"<?xml") is None
    with pytest.raises(ValueError):
        dm.cached(tmp_path / "c", "bad", b"%PDF")
    assert not (tmp_path / "c").exists()


def test_nul_in_a_pdf_is_replaced(monkeypatch):
    class Page:
        def extract_text(self):
            return "5\0mg"

    class Doc:
        pages = (Page(), Page())

        def __enter__(self):
            return self

        def __exit__(self, *a):
            pass

    monkeypatch.setattr(dm.pdfplumber, "open", lambda path: Doc())
    assert dm.source_text("x.pdf") == "5\ufffdmg\n\f5\ufffdmg"
