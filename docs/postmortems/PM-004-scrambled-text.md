# PM-004: lines printed over each other come out letter by letter

| | |
|---|---|
| **Found in** | Run `stress-1`, 2026-12-30: 3 of 2,100 labels, one of them the unreadable label of [PM-003](PM-003-document-vanished.md) |
| **Severity** | Low. All were held back, but for a misleading reason and after wasted model time |
| **Status** | Detected and dead-lettered. The text itself is not repaired |

## What happened
A warfarin label from Physicians Total Care begins `WPhAysRicFiAanRsI NT oStOalD CIaUrMe, I-n wca.rfarin sodium tablet`. That is two lines, "WARFARIN SODIUM- warfarin sodium tablet" and
"Physicians Total Care, Inc.", woven together.

## Why
In these PDFs neighbouring lines overlap on the page. `pdfplumber` orders letters by their position, so it mixes the two lines. `pdftotext` reads the same files correctly.

## What changed
Before any model call, the share of one-letter words is checked. In the scrambled labels that are readable it is 70% and 72%. The highest of the other 2,097 is 16%. Above 30% the
label is dead-lettered as `parse_failed`, with that reason.

None of the 690 benchmark and development labels is scrambled, so no published result changes.

## Before and after

| The two scrambled labels | Run `stress-1` | Run `stress-2` |
|---|---|---|
| Result | Dead letter, `guardrail_block` | Dead letter, `parse_failed` |
| Model calls | {CALLS1} | {CALLS2} |

**Test:** `test_a_scrambled_text_is_dead_lettered_before_the_model_sees_it`.

## What is still open
- Reading such a label again with `pdftotext` would probably save it. See [FUTURE-RESEARCH](../FUTURE-RESEARCH.md).
- A label with only one scrambled page stays under 30%. There the quote rules are the protection.
