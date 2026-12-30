import hashlib
import importlib.util
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location("benchmark_sample", Path(__file__).parents[1] / "evals" / "benchmark_sample.py")
sample = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sample)
CASES = [{"doc_id": f"label-{i}"} for i in range(40)]


def test_follows_the_published_rule():
    ids = sorted((c["doc_id"] for c in CASES), key=lambda d: hashlib.sha256(b"labelproof-5.1:" + d.encode()).hexdigest())
    assert [c["doc_id"] for c in sample.pick(CASES, 15)] == ids[:15]


def test_file_order_does_not_matter_and_smaller_samples_are_the_start_of_larger_ones():
    assert sample.pick(CASES[::-1], 15) == sample.pick(CASES, 15) == sample.pick(CASES, 30)[:15]


def test_refuses_repeats_and_short_files():
    with pytest.raises(ValueError):
        sample.pick(CASES + CASES[:1], 5)
    with pytest.raises(ValueError):
        sample.pick(CASES, 41)


def test_nul_becomes_one_visible_mark_and_nothing_moves():
    case = {"doc_id": "a", "text": "5\0mg", "drawn_boxes": ["\0x"]}
    assert sample.readable(case) == {"doc_id": "a", "text": "5\ufffdmg", "drawn_boxes": ["\ufffdx"]}
