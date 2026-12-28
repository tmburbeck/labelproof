# Ideas for future research

Ways to improve quality that are outside the current plan. Nothing here is needed to finish the project, and nothing here has been tested.
**The project's budget is $0.** Ideas that cost money are listed separately so that the choice is explicit.

## What we have seen so far

From the first 10-label run on Qwen3 4B, a small free model (prompt v2, development labels, still running when this was written):

| Problem | Seen on | Already being tried |
|---|---|---|
| Reuses the prompt's example sentence as if it were in the label | 2 labels | Prompt v3 |
| Repeats the same product until the output limit | 1 label | Lower output limit, which saves time but does not fix it |
| Drops the "per mL" from a strength, or puts the drug's name in the unit | 2 labels | Prompt v3 |

The rules blocked all of these. They cost accepted records, not correctness.

## Free ideas

| Idea | What it might improve | What it costs |
|---|---|---|
| Ask for one field group at a time instead of the whole record | Copied examples, repeated products, cut-off answers | More calls per label, so more time |
| Send only the sections each field needs | Speed, and distraction from unrelated text | A missed heading would hide facts, so COV rules must cover it |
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
