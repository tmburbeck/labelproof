# Benchmark results

**Verdict: the targets are not met.** The checks do not make this small free model safe enough to run without a person.

## Small free model, 150 test labels (2026-12-30)

Qwen3.5 4B, prompt v7, rules 1.12.0, scorer 2, all frozen before the run. The labels were [chosen in advance](LIMITATIONS.md). All 150 are accounted for.

| Measure | Result | Target | Met |
|---|---|---|---|
| Released in full | 63 (42.0%) | 80% | No |
| Released without doses, marked **DOSES MISSING** | 25 (16.7%) | none | |
| Held back for a person | 62 (41.3%) | none | |
| **Released with a wrong value** | **6 of 88 (6.8%, 95% interval 3.2% to 14.1%)** | upper bound 1% | No |
| Same, with the original stricter scorer | 8 of 88 | | |
| Released with something missing, no wrong value | 12 of 88 (13.6%) | 2% | No |
| F1: strength / NDC / boxed warning | 0.783 / 0.960 / 0.980 | 0.98 / 0.97 / 0.99 | No |
| F1: labeler / dosage form / route | 0.956 / 0.966 / 0.960 | none | |
| Contraindications recall | 95.1% | none | |
| Time per label, median / 95th percentile | 131 s / 525 s | none | |
| Tokens in / out | 878,938 / 82,262 | none | |
| Cost | $0 | $0 | Yes |

Of the 62 held back, 40 held a scored error and 22 did not. Doses are checked by rules but not scored, so some of the 22 may have had wrong doses.

## The six records scored wrong

The score was committed first (`37c6b1b`), and the records were read afterwards. The reader is the author of the rules, not an independent reviewer.

| Records | What happened | Real error? |
|---|---|---|
| **1** | A cough syrup released as 2, 30 and 10 mg. The label says those amounts are in **each 5 mL**. The volume was lost | **Yes, and the most dangerous kind** |
| 3 | A repackaged or distributed drug where the record names the manufacturer, not the company the label belongs to | Yes |
| 1 | The drug name given as the company | Yes |
| 1 | Atropine with the route `intraosseous`, which the label prints. The key says `intramedullary` | No. It still counts in the score |

So five are real, and none of the five was caught by a rule. The syrup is the exact failure this project was built to stop: the quote is genuine, the number is right,
and the meaning is not. The quote ended before the words "each 5 mL", and no rule asks for them on a liquid.

Two of the 12 "something missing" records were read as well. Both were wording: `Transdermal System` for a patch, and a one-line summary of the only
contraindication. The other ten were not read.

**No rule was changed after these results.** A new rule could now catch these cases, but testing it on the same labels would prove nothing.

## Rebuild

```bash
gunzip -c benchmark/test.jsonl.gz > data/test/cases.jsonl
uv run python evals/benchmark_sample.py --cases data/test/cases.jsonl --size 150 --out data/test/benchmark-150.jsonl
gunzip -c evals/results/benchmark/run-small-150.jsonl.gz > runs/bench-150.jsonl
uv run python evals/score.py --cases data/test/benchmark-150.jsonl --run small=runs/bench-150.jsonl
```
