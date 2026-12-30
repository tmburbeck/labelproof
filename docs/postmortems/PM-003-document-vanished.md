# PM-003: a label whose PDF cannot be read vanished from the run

| | |
|---|---|
| **Found in** | Collecting labels for run `stress-1`, 2026-12-30: 1 of 2,100 labels |
| **Severity** | Breaks the project's first promise, that every document is accounted for |
| **Status** | Fixed |

## What happened
One PDF could not be read. The label was left out, and run `stress-1` reported 2,099 of 2,099 labels accounted for.
**The reconciliation was correct and useless:** it can only count labels that were queued.

## Why
`start_run` queued documents that have a stored text. A document without one had no job, so no state, no dead letter and no total to be missing from.
The reason `parse_failed` existed in the code, but no document could ever reach it. Earlier runs did not show this, because their samples were chosen from PDFs that could be read.

## What changed
- `start_run` queues every document of the split, with or without a text. One without ends in the dead-letter queue as `parse_failed`.
- The loader and the stress test keep a label whose PDF fails, instead of dropping it.

## Before and after

| | Run `stress-1` | Run `stress-2` |
|---|---|---|
| Labels collected | 2,100 | 2,100 |
| Labels in the run | 2,099 | {TOTAL2} |
| The unreadable label | Not mentioned | Dead letter, `parse_failed` |

**Tests:** `test_a_document_without_a_text_is_dead_lettered_and_not_lost`, `test_a_case_whose_pdf_could_not_be_read_is_loaded_without_a_text`.

## What is still open
A document that never reaches the `documents` table is still invisible. A real deployment has to compare the run with the list of files it was given.
