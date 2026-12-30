# Limitations

What the results of this project can and cannot support. Read this before quoting any number from it.

## The benchmark is a sample

A free model on an ordinary computer now takes about 2 minutes per label, so 150 labels take about 5 hours and 500 about 17. When the sample was fixed it
took 9 minutes, and 500 labels would have taken 78 hours. The benchmark scores **150 of the 500 test labels**. The larger model runs on the first 50 of those 150.

**How the 150 are chosen.** Sort the test labels by the SHA-256 of `labelproof-5.1:` followed by the label's `doc_id`, and take the first
150. This was fixed on 2026-12-28, before any model had run on a test label, so nobody can pick easy ones. The size does not change
after scoring starts. A label that fails or times out counts as a failure and is not replaced. `evals/benchmark_sample.py` makes the choice.

**If the safety stop triggers.** The pipeline halts a run when more than half of the first 50 labels are held back. On development labels 44% were, so
this can happen by chance. Decided on 2026-12-29, before any result was seen: the stop will be reported, the settings will not change, and the
remaining labels will still be run, so that all 150 count.

**What it costs.** The target is to show that fewer than 1% of accepted labels contain a wrong value. The sample cannot show that,
even if it finds no errors:

| Accepted labels, none wrong | What that supports (95% interval) |
|---|---|
| 45 (30% of the 150 accepted, the lower of two rates on labels nobody had tuned on) | Under 7.9% |
| 60 (40% accepted, the higher of the two) | Under 6.0% |
| 75 (half of the 150 accepted) | Under 4.9% |
| 120 (80% of the 150 accepted) | Under 3.1% |
| 150 | Under 2.5% |
| 381 | Under 1%, the target |

So **the 1% gate will be reported as not met**, and the limit will not be loosened to make it pass. Running all 500 would not be enough either: at the 30% to 40%
accept rates seen so far it gives 150 to 200 accepted and supports "under 2.5%" at worst and "under 1.9%" at best. Raising the accept rate matters more than adding labels.

## The stress test does not run a model on 2,000 documents

All 2,100 labels go through the real queue, database, rules and dead-letter handling. The model's part is played by a stand-in that
returns the answer key, without doses, or deliberately broken answers. That tests whether documents get lost, repeated or wrongly released under load. It says
nothing about how accurate a model is on 2,000 documents, or how fast. Model failures come only from the labels a real model has read.

## What is not measured

- **Doses.** The official data has no answers for them. They are checked against the text by rules, but not scored. A dose list holds at most 10 doses,
  and nothing checks that it is complete. In one test run a ceftriaxone record was released in full without the adult limit of 4 grams a day.
- **Some released records have no doses at all.** On 50 fresh labels, 12 were released that way against 19 in full. Each one says
  "DOSES MISSING" inside the record. They are never counted in the accept rate.
- **How common each kind of label is.** The labels are balanced by dosage form and label format, not drawn in proportion to the market.
  Rates here are not rates for all FDA labels.
- **Other documents.** Only prescription drug labels in PDF are covered.

## What the checks miss

- **A real quote attached to the wrong fact.** In fault injection, 285 of 390 were caught.
- **A wrong volume or weight.** Ruleset 1.13.0 blocks a liquid or cream whose strength lost its volume, after two such records were released on the benchmark.
  A volume that is there but wrong, and an injection that lost its volume, may still pass.
- **The company, outside DailyMed.** The rule reads it from DailyMed's title block. A document without one is not checked.
- **One strength left out,** when every product code is there. 0 of 86 were caught. A whole product left out, code included, was caught 62 times of 63.
- **Correct records are also blocked.** 89 of 500 perfect test records went to a person, mostly because the strength is not in the text
  in a comparable form.

On 50 unseen labels under frozen rules, the scorer called **7 of 28 released records wrong**. Read against the label text, all 7 say what the label says: the
key gives the salt instead of the base, the liquid instead of the vial, or in one case a number ten times too small. That reading was done by
the author of the rules, so the scored figure is the one reported. **The answer key is not always right.**
A newer scorer accepts 4 of the 7 and marks 3 as unsettled, for a person to read. It was written to fit these records, so the benchmark reports both scores.

These figures are for ruleset 1.12.0. A free model has made a real mistake that passed the rules of the day: 1 wrong value in 20 accepted fresh labels.
A new rule blocks that one. The next unseen kind may pass too.

## How far to trust the evaluation

- **Reasoning was switched off for both models.** The brief asked for a larger reasoning model. On this hardware, long reasoning on 50 labels was expected to take too long (not measured),
  so the comparison is between a smaller and a larger model, not between quick and careful thinking.
- The same author wrote the rules and the injected faults, and reviewed the released records by eye. Nobody independent or medically trained has.
- The test labels are meant to be seen as totals only. On 2026-12-29 the assistant saw why about 40 of them were blocked (bug 57). No rule was changed because of it.
- **Rules VOL-01, VOL-02 and LAB-01 were written after reading benchmark errors,** so the benchmark can no longer measure them. The published benchmark figures are from before them.
- One rule, UNIT-03, was adjusted four times with the test totals in view, so for that rule the test split is not untouched.
- **The model comparison covers only 50 labels.** That is too few to say which model is more accurate.
- Results describe small, compressed open models on one computer. They say little about larger or paid models.
- Scoring is lenient on some names and forms. The [scoring rules](architecture/GUARDRAILS-SPEC.md) list each case.

**Not for clinical use.**
