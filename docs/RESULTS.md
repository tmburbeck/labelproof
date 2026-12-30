# Benchmark results

**Verdict: the targets are not met.** The checks do not make either free model safe enough to run without a person. The larger model was slower and
showed no improvement in safety on the 50 labels both models read.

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

## Small against larger free model, the same 50 labels (2026-12-30)

Qwen3.5 4B against Qwen3.5 9B. Same prompt, rules, schema, PDF reader and settings. Reasoning was off for both. The 50 were fixed in advance.

| Measure | Small (4B) | Larger (9B) |
|---|---|---|
| Released in full | 18 (36%) | 19 (38%) |
| Released without doses, marked **DOSES MISSING** | 11 (22%) | 8 (16%) |
| Held back for a person | 21 (42%) | 23 (46%) |
| **Released with a wrong value** | **1 of 29 (3.4%, 95% interval 0.6% to 17.2%)** | **2 of 27 (7.4%, 2.1% to 23.4%)** |
| Same, with the original stricter scorer | 1 of 29 | 3 of 27 |
| Released with something missing, no wrong value | 4 of 29 (13.8%) | 6 of 27 (22.2%) |
| F1: strength / NDC / boxed warning | 0.846 / 0.957 / 0.941 | 0.718 / 0.973 / 0.914 |
| F1: labeler / dosage form / route | 0.970 / 0.960 / 0.979 | 1.000 / 0.980 / 0.979 |
| Contraindications recall | 96.4% | 97.9% |
| Time per label, median / 95th percentile | 142 s / 266 s | 216 s / 424 s |
| Tokens in / out | 263,385 / 27,224 | 266,364 / 24,828 |
| Cost | $0 | $0 |

**What this shows:** the larger model took about 1.5 times as long. **What it does not show:** which model is more accurate. The intervals
overlap widely, and 50 labels are too few to tell. The larger model's lower strength score may be chance.

The larger model's two records scored wrong:

| Record | What happened | Real error? |
|---|---|---|
| Mupirocin cream | Released as 20 mg. The label says 20 mg **per gram**. The quote stored in the record contains "per gram", and no rule noticed that the value had dropped it | **Yes.** The same kind as the cough syrup |
| Meropenem vials | Released as 500 mg and 1 g vials, as the label says. The key adds a liquid volume | No. It still counts in the score |

The small model's one is a repackaged drug with the manufacturer named instead of the repackager, already in the list of six. So each model released one real error here.

## Does the model read the label, or remember the drug? (2026-12-30)

One strength was changed to an odd number throughout the text of 50 development labels, for example 20 mg to 23 mg. A model answering from memory would give the old number.
The small model read them with the same prompt and rules. The larger model was not tested this way.

| Strength the model gave | Released | Held back |
|---|---|---|
| The new number: it read the label | 28 | 11 |
| **The old number: it remembered** | **0** | **0** |
| Neither | 5 | 6 |

- **Neither, released (5):** each gave a different strength of the same product, such as `2,000 mg/100 mL` where the changed number was the `20 mg/mL` beside it. These labels do not test memory.
- **Neither, held back (6):** three answers were cut off, and three gave another amount.
- **One old number came back as a dose.** On a diazepam label the model quoted a dose of "20 mg", which the altered label does not print. A dose table there still
  lists 20 without a unit, so it may have been read or remembered. The quote rule rejected it, and the record was released marked **DOSES MISSING**.

No sign that this model answers strengths from memory. With 0 of 39 clear answers, a rate of up to about 9% cannot be ruled out.

## The new rules on 40 unseen labels (run `fresh3-v7`, 2026-12-30)

The benchmark inspired ruleset 1.13.0, so it cannot test it. These 40 development-side labels were read by the small model with the rules frozen, and the score was stored before any record was read.

| | 40 unseen labels, rules 1.13.0 |
|---|---|
| Released in full | 11 (27.5%) |
| Released without doses | 6 |
| Held back | 23 |
| Released with a wrong value, as scored | 1 of 17 (5.9%, 95% interval 1.0% to 27.0%) |
| Released with something missing, as scored | 2 of 17 |
| Strength / NDC / company F1 | 0.747 / 0.923 / 0.974 |

**The three flagged records, read against their labels by the author of the rules:**
- **Wrong value:** the record says 300 mg/1.62 mL and the key 185 mg/mL. The label prints both, so this is rounding and not a mistake. The scored figure stays as it is.
- **Missing, 1:** the key has product codes that this label prints only in its package labeling. The record has the codes from How Supplied.
- **Missing, 2:** the record covers 81% of a contraindications section, under the scorer's floor. Its three listed reasons are all there.

**What the new rules did:** in 2 of the 17 released records the model named the manufacturer or brand company, and FIX-05 put in the right one. Without it, 3 of 17 would have been scored wrong. VOL-02 fired once, on a record other rules
also blocked. LAB-01 never had to block anything.

**Limits:** 17 released records are far too few to show a rate under 1%. The accept rate is lower than on the benchmark (42%), on a sample too small to say why. None of the 40 is an oral liquid, because no unused one was left, so the
syrup error is not tested here. Two of the 40 were used to correct how the company line is read, before the run.

Stored in `evals/results/fresh-3/`.

## Stress test: 2,100 real labels, no model (2026-12-30)

**This says nothing about a model's accuracy.** A stand-in answered in the model's place, and failed on purpose for about one label in four. Everything else was real: the PDFs, database, queue, retries, rules
and dead letters. Four workers ran at once, and one was killed without warning about every 8 seconds.

| Run `stress-2` | Labels |
|---|---|
| Released in full | 92 |
| Released without doses, marked **DOSES MISSING** (the stand-in never gives doses) | 1,538 |
| Held back for a person | 470 |
| **Lost, stuck, or ended somewhere unexpected** | **0** |

| Planned failure | Labels | Ended as |
|---|---|---|
| Too many requests: once / every time | 95 / 24 | Recovered on retry / dead letter `rate_limited` |
| Server error: once / every time | 71 / 17 | Recovered / `api_error` |
| Broken JSON: once / every time | 62 / 42 | Recovered / `schema_invalid` |
| No answer in time: once / every time | 14 / 9 | Recovered / `api_error` |
| Answer cut off | 104 | `output_truncated` |
| Strength ten times too large | 97 | `guardrail_block`, all 97 |
| Kills its worker every time | 10 | `attempts_exhausted` |
| PDF unreadable or scrambled (not planned) | 3 | `parse_failed` |

It took 10 minutes, mostly waiting between retries, with 73 random kills and 6,345 stand-in calls. The labels are development side only; the longest has 185,000 characters and 24 had to be split into parts.

**The first run, `stress-1`, failed.** It lost a label before it began and gave up on three healthy ones. Those bugs were fixed before `stress-2`. See the [postmortems](postmortems/README.md).

## Tokens and cost, recalculated from the call log

| Run | Labels | Calls | Tokens in / out | Paid |
|---|---|---|---|---|
| Small | 150 | 447 | 905,810 / 82,848 | $0 |
| Small, the shared 50 | 50 | 148 | 263,385 / 27,224 | $0 |
| Larger | 50 | 150 | 266,364 / 24,828 | $0 |

The 150-label row is 3% higher than the table at the top (878,938 in). The run was stopped and resumed, which repeated the calls for two labels, and the scorer counts only the last attempt.
**The higher figure is what the run really used.**

For comparison only, the same token counts at list price (checked 2026-12-28) would cost about $0.13 for 150 labels with Haiku 5.5 and $5.28 with Opus 5.6.
No paid model was run: every column in this document is a free local model. [What a paid key would add](architecture/SYSTEM.md#using-a-paid-api-key-optional). Paid models count tokens differently, so these are rough.

Times come from one shared computer without a graphics card, with other light work running at times.

## Rebuild

```bash
gunzip -c benchmark/test.jsonl.gz > data/test/cases.jsonl
uv run python evals/benchmark_sample.py --cases data/test/cases.jsonl --size 150 --out data/test/benchmark-150.jsonl
gunzip -c evals/results/benchmark/run-small-150.jsonl.gz > runs/bench-150.jsonl
uv run python evals/score.py --cases data/test/benchmark-150.jsonl --run small=runs/bench-150.jsonl

# the 50 labels both models read
uv run python evals/benchmark_sample.py --cases data/test/cases.jsonl --size 50 --out data/test/benchmark-50.jsonl
gunzip -c evals/results/benchmark/run-larger-50.jsonl.gz > runs/bench9-50.jsonl
uv run python -c "import json; d = lambda l: json.loads(l)['doc_id']; k = {d(l) for l in open('data/test/benchmark-50.jsonl')}; open('runs/bench-small-50.jsonl', 'w').writelines(l for l in open('runs/bench-150.jsonl') if d(l) in k)"
uv run python evals/score.py --cases data/test/benchmark-50.jsonl --run small=runs/bench-small-50.jsonl --run larger=runs/bench9-50.jsonl

# the memory check
gunzip -c evals/results/benchmark/altered-50-labels.jsonl.gz > data/dev/altered.jsonl
gunzip -c evals/results/benchmark/run-altered-50.jsonl.gz > runs/altered.jsonl
uv run python evals/memorisation.py report --cases data/dev/altered.jsonl --run runs/altered.jsonl
```
