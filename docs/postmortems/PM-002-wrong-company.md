# PM-002: the manufacturer named instead of the company the label belongs to

| | |
|---|---|
| **Found in** | Run `bench-150`, 2026-12-30: 4 of 88 released records |
| **Severity** | Wrong fact released. The company is real and printed on the label, but is not the one responsible for this product |
| **Status** | Fixed in ruleset 1.13.0, rule LAB-01 and repair FIX-05 |

## What happened
Three repackaged or distributed drugs named the manufacturer, and one record gave the drug's name as the company.

## Why nothing stopped it
The citation rule asks whether the name is on the label. It is. Nothing asked whether it is the right one.

## What changed
DailyMed prints the company in a fixed place: the last lines of the title block, above a row of dashes.
- **FIX-05:** if the model names another company or none, take it from there and record a warning.
- **LAB-01:** block any record, also one corrected by hand, that names a company other than that one.

## Before and after

| | Before | After |
|---|---|---|
| Released with a wrong company, 150 benchmark labels, same stored answers | 4 | 0 |
| Planted wrong company, 2,099 stress labels | 46 of 1,054 caught | 1,053 of 1,053 caught |
| Title line equals the answer key's company | | 2,097 of 2,097 labels where the block can be read |
| Model named the wrong company in a released record, 40 unseen labels (run `fresh3-v7`) | 2 of 17 | 0, both corrected by FIX-05 |

## What the first version got wrong
Both were found by checking it against other labels before use:
- A homeopathic label prints a different disclaimer under the company, and its last line was taken as the name.
- One name of 82 characters runs over two lines, and only "Institute" was read.

**Tests:** `test_the_company_must_be_the_one_in_the_title`, `test_a_company_name_over_two_lines_is_read_whole`,
`test_the_company_is_taken_from_the_title_when_the_model_names_another`.

## What is still open
The rule depends on DailyMed's layout. On another source it finds no title block and does nothing.
