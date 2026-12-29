# Limitations

What the results of this project can and cannot support. Read this before quoting any number from it.
Limits that depend on a run not yet done are marked *planned*.

## The benchmark is a sample (*planned*)

A free model on an ordinary computer takes about 9 minutes per label on average, so 500 labels would take about 78 hours. The benchmark therefore
scores **150 of the 500 test labels**, about 23 hours. The larger model runs on the first 50 of those 150.

**How the 150 are chosen.** Sort the test labels by the SHA-256 of `labelproof-5.1:` followed by the label's `doc_id`, and take the first
150. This was fixed on 2026-12-28, before any model had run on a test label, so nobody can pick easy ones. The size does not change
after scoring starts. A label that fails or times out counts as a failure and is not replaced.

**What it costs.** The target is to show that fewer than 1% of accepted labels contain a wrong value. The sample cannot show that,
even if it finds no errors:

| Accepted labels, none wrong | What that supports (95% interval) |
|---|---|
| 24 (16% of the 150 accepted, the rate on the 50 development labels) | Under 13.8% |
| 75 (half of the 150 accepted) | Under 4.9% |
| 120 (80% of the 150 accepted) | Under 3.1% |
| 150 | Under 2.5% |
| 381 | Under 1%, the target |

So **the 1% gate will be reported as not met**, and the limit will not be loosened to make it pass. Running all 500 would not be enough either: at the 16% accept
rate seen so far it gives about 80 accepted and supports "under 4.6%". Raising the accept rate matters more than adding labels.

## The stress test does not run a model on 2,000 documents (*planned*)

All 2,000+ documents go through the real queue, database, rules and dead-letter handling. The model's part is played by a stand-in that
returns stored or deliberately broken answers. That tests whether documents get lost, repeated or wrongly released under load. It says
nothing about how accurate a model is on 2,000 documents, or how fast. Model failures come only from the labels a real model has read.

## What is not measured

- **Doses.** The official data has no answers for them. They are checked against the text by rules, but not scored.
- **How common each kind of label is.** The labels are balanced by dosage form and label format, not drawn in proportion to the market.
  Rates here are not rates for all FDA labels.
- **Other documents.** Only prescription drug labels in PDF are covered.

## What the checks miss

- **A real quote attached to the wrong fact.** In fault injection, 69 of 411 were caught.
- **A product left out entirely.** 0 of 92 were caught.
- **Correct records are also blocked.** 69 of 500 perfect test records went to a person, mostly because the strength is not in the text
  in a comparable form.

These figures are for ruleset 1.5.0; [Phase 4](PLAN.md) works on the first two.

## How far to trust the evaluation

- The same author wrote the rules and the injected faults.
- One rule, UNIT-03, was adjusted four times with the test totals in view, so for that rule the test split is not untouched.
- Results describe small, compressed open models on one computer. They say little about larger or paid models.
- Scoring is lenient on some names and forms. The [scoring rules](architecture/GUARDRAILS-SPEC.md) list each case.

**Not for clinical use.**
