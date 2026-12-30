import copy
import random

import pytest

from labelproof import chunker
from labelproof.guardrails import uncovered, verify
from labelproof.models import Extraction


def limit(n):
    return lambda a, b: b - a <= n


def long_label(chars: int) -> tuple[str, list[str]]:
    rnd, out, tables, size, n = random.Random(1), [], [], 0, 0
    while size < chars:
        n += 1
        table = f"Table {n}: Exposure by dose\n" + "".join(
            f"{rnd.randint(1, 900)} mg {rnd.random():.3f} {rnd.random():.3f} {rnd.random():.3f}\n" for _ in range(30))
        section = f"{n % 17 + 1} SECTION HEADING {n}\n" + "Plain sentence about the drug and its use.\n" * 40 + table
        out.append(section)
        tables.append(table)
        size += len(section)
    return "".join(out), tables


def test_a_300_000_token_label_is_fully_covered_and_no_table_is_cut():
    text, tables = long_label(1_200_000)  # about 4 characters per token
    spans = chunker.split(text, limit(60_000))
    assert len(spans) > 15 and uncovered(text, spans) == 0
    assert all(b - a <= 60_000 for a, b in spans)
    for t in tables:
        at = text.index(t)
        assert any(a <= at and at + len(t) <= b for a, b in spans), "a table was split"
        for a, b in spans:  # nor may an overlap start or end inside one
            assert not at < a < at + len(t) and not at < b < at + len(t)


def test_neighbours_overlap_by_at_most_five_percent():
    text, _ = long_label(300_000)
    spans = chunker.split(text, limit(40_000))
    overlaps = [spans[i][1] - spans[i + 1][0] for i in range(len(spans) - 1)]
    assert all(0 <= o <= 2_000 for o in overlaps) and any(overlaps)


def test_dropping_a_part_is_blocked(good):
    text, _ = long_label(200_000)
    spans = chunker.split(text, limit(40_000))
    rules = {f.rule for f in verify(good, text, unsent=uncovered(text, spans[:2] + spans[3:])).blocks()}
    assert "ENV-03" in rules


def test_a_label_that_fits_is_not_split(text):
    assert chunker.split(text, limit(10**6)) == [(0, len(text))]


def test_a_table_too_big_for_one_request_is_refused_not_truncated():
    with pytest.raises(chunker.TooLarge):
        chunker.split("1 USES\nText.\nTable 1: Doses\n" + "10 mg 20 mg 30 mg\n" * 500 + "2 DOSAGE\nText.\n", limit(2_000))


def parts(good, n=2):
    return [Extraction.model_validate(copy.deepcopy(good)) for _ in range(n)]


def test_merging_repeats_changes_nothing(good):
    merged, conflicts = chunker.merge(parts(good, 3))
    assert merged == Extraction.model_validate(good) and conflicts == []


def test_merge_combines_what_each_part_saw(good):
    a, b = parts(good)
    a.products[0].ndcs, a.contraindications, a.boxed_warning = [], a.contraindications[:1], None
    b.labeler, b.products[0].dosage_form, b.contraindications = None, None, b.contraindications[1:]
    merged, conflicts = chunker.merge([a, b])
    assert merged == Extraction.model_validate(good) and conflicts == []


def test_same_name_different_strength_stays_two_products(good):
    a, b = parts(good)
    b.products[0].ingredients[0].value, b.products[0].ndcs = "100", []
    assert len(chunker.merge([a, b])[0].products) == 2


def test_a_cut_off_repeat_of_a_sentence_is_dropped(good):
    a, b = parts(good)
    b.contraindications[1].quote = "Known hypersensitivity to digoxin"
    assert [q.quote for q in chunker.merge([a, b])[0].contraindications] == [q["quote"] for q in good["contraindications"]]


def test_disagreement_between_parts_is_blocked(good, text):
    a, b = parts(good)
    b.labeler.value = "Other Labs"
    b.products[0].ingredients[0].value = "62.5"  # same NDC, now on two products
    merged, conflicts = chunker.merge([a, b])
    assert conflicts == ["labeler", "products.ndcs 12345-678-90"]
    assert "ENV-04" in {f.rule for f in verify(merged.model_dump(), text, conflicts=conflicts).blocks()}


def test_merging_hundreds_of_quotes_cleans_each_only_a_few_times(good, monkeypatch):
    """Three long labels used to stall here for over a minute, five times, until their attempts ran out."""
    calls, real = [], chunker.normalise
    monkeypatch.setattr(chunker, "normalise", lambda s: calls.append(1) or real(s))
    good["contraindications"] = [{"quote": f"Sentence number {i} of a long section."} for i in range(500)]
    whole = Extraction.model_validate(good)
    good["contraindications"] = []
    merged, _ = chunker.merge([whole, Extraction.model_validate(good)])
    assert len(merged.contraindications) == 500
    assert len(calls) < 2000
