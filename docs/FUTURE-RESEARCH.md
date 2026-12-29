# Ideas for future research

Ways to improve quality that are outside the current plan. Nothing here is needed to finish the project, and nothing here has been tested.
**The project's budget is $0.** Ideas that cost money are listed separately so that the choice is explicit.

## What we have tried so far

The same 10 development labels, except the last two rows, so every figure is rough.

| Setup | Accepted | Strength F1 | Median time per label |
|---|---|---|---|
| Qwen3 4B, prompt v2 | 1 | 0.14 | 13 min |
| Granite 4.0 Tiny, prompt v3 | 0 | 0.19 | 2 min |
| Qwen3.5 4B, prompt v3 | 0 | 0.44 | 7 min |
| Qwen3.5 4B, prompt v5 | 5 | 0.89 | 7 min |
| Qwen3.5 4B, prompt v6, **all 50 labels** | 8 of 50 | 0.72 | 7 min (mean 9) |
| Qwen3.5 4B, prompt v7, **50 fresh labels** | 20 of 50 | 0.75 | 2 min |

Prompts were tuned on those 10 labels, and they flattered the model: v6 accepted 4 of the 10 and only 4 of the other 40.

**Tried without the model: reading the full unit from the quote.** The model often quotes `1000 mg/day` and then answers `mg`. Letting code complete the unit, replayed on the 50 stored
answers, accepts 9 labels instead of 8. Not adopted yet: most labels are blocked for more than one reason, so no single fix gains much.

**Open: releasing the rest of a record when only its doses fail.** First ruled out: under prompt v6, 4 of the 12 labels that failed only on doses also had
a missing item or wrong strength that no rule reported. The rules added since change that. It would now accept 31 of 50 tuning labels instead of 23, and 33 of
50 fresh labels instead of 21. Of the 20 added, 2 have a strength the scorer calls wrong (both `1 gram vial` against a concentration in the key) and 2 count
as incomplete. It also changes what "accepted" means, so the owner decides.

**Tried and dropped: a rule that every strength in Dosage Forms must be extracted.** It caught 8 of 18 planted omissions and blocked 23 of 47 correct records.

**The answer format mattered as much as the model.** From v3 to v5 the model stayed the same. What changed: the quote is written before the numbers, number and unit
fields accept only numbers and known units, and a unit is copied as printed (`mg/5 mL`) instead of being taken apart. Two rules that misread
correct strengths were also fixed, so part of the rise in accepted labels comes from the rules.

## Free ideas

| Idea | What it might improve | What it costs |
|---|---|---|
| Let the model pick from quotes that code has already found | Changed quotes, because the model would no longer type them | More code. Facts the code does not find would be lost |
| A larger or newer free model | Most problems | More memory and time. May not fit a 16 GB laptop |
| Two free models that must agree | Wrong facts that are quoted correctly, which no rule catches today | About twice the time, and more labels for a person to review |
| Fine-tune a small free model on labels outside both splits | Format and quoting mistakes | Needs a GPU, and strict checks that no test label is used |

## Ideas that would cost money or use plan limits

Only with the owner's agreement. Step 7.1 of the plan covers what a paid key would change.

| Idea | What it might improve |
|---|---|
| A larger hosted model for every label | Accept rate and speed |
| A larger hosted model only for dead letters | Accept rate, at a fraction of the cost |

## Rule for all of them

Judge an idea on the development split first, then once on the test split. **A higher accept rate counts only if the silent wrong rate stays
within its limit.** Loosening a rule to accept more records is not an improvement.
