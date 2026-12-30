# QA plan and results

One test per item in [PLAN.md](PLAN.md): QA-1.4 tests item 1.4. An item is done when its test passes and the evidence is written here.

**Rules**
- Record the command, the date and what it printed. "Works" is not evidence.
- A skipped test is not a pass. A failed test stays recorded; add the re-test below it.
- Each failure gets a row in [BUGLOG.md](BUGLOG.md) and a regression test.

**Status:** ✅ passed · ❌ failed · ⬜ not run

## Run this at the end of every phase

| Check | Command | Expect |
|---|---|---|
| Tests | `uv run pytest -q` | All pass, **0 skipped** |
| Lint | `uv run ruff check .` | `All checks passed!` |
| Guardrails | `uv run python evals/fault_injection.py --cases data/dev/cases.jsonl` | Every must-catch fault caught; blocked correct records explained |
| Docs | Compare rule tables with `guardrails.py` | Same rules and severities |

## Phase 0: Verification core

| ID | Test | Expect | Status |
|---|---|---|---|
| QA-0.1 | `pytest tests/test_units.py` | Exact conversions; `units → mg` refused; list, fraction and compound units parsed | ✅ |
| QA-0.2 | `pytest tests/test_citations.py` | Typography forgiven; changed digits or units never; `5 mg` inside `2.5 mg` flagged | ✅ |
| QA-0.3 | `pytest tests/test_guardrails.py tests/test_ndc.py` | Every rule fires on its own fault; a good record has no findings; bad JSON never raises | ✅ |
| QA-0.4 | `pytest tests/test_spl.py`, then build cases from 16 real labels | Key absent from the text; leaks rejected; 16 written, 0 rejected | ✅ |
| QA-0.5 | `pytest tests/test_scoring.py` | Errors classified; missing output counted; exit codes 0, 1, 2; regression detected | ✅ |
| QA-0.6 | Fault injection on 16 real labels | All must-catch faults blocked; no correct record blocked | ✅ |
| QA-0.7 | `pytest tests/test_schema.py` on PostgreSQL 16 | No double claims; blocked work cannot be accepted; worker cannot read the key | ✅ |
| QA-0.8 | Run the `Stop` hook command by hand | Exit 0 when tests pass, 2 when one fails | ✅ |

**Evidence, 2026-12-28**
- Suite: `152 passed`, none skipped. Lint clean.
- Cases: `16 cases written, 0 files rejected`.
- Fault injection: exit 0, 16 of 16 correct records accepted, 11 of 11 must-catch faults blocked. Table in [GUARDRAILS-SPEC](architecture/GUARDRAILS-SPEC.md#5-measured-results).
- Can the tests fail? 11 deliberate breakages in the source and schema: 10 caught at first, 11 after adding a test (BUGLOG 10).
- Hook command: exit 0 with the suite passing, exit 2 with a failing test added.
- Scorer on the oracle: strength, NDC, labeler, form and route F1 1.000; boxed warning 0.933; contraindications recall 93.5%. The shortfall comes from two labels whose sections lack a
  recognisable heading, so the oracle cannot find them. `--gate` correctly **fails**: 16 documents cannot support a 1% claim.

## Phase 1: Real data

| ID | Test | Expect | Status |
|---|---|---|---|
| QA-1.1 | Request label XML and PDF from DailyMed | HTTP 200 | ✅ |
| QA-1.2 | Download 20, kill it halfway, restart | 20 pairs, no duplicates, hashes match, PDF and XML versions agree | ✅ |
| QA-1.3 | Print the sample by stratum | Every stratum filled; no ingredient more than 3 times | ✅ |
| QA-1.4 | Build the manifests twice; compare; intersect ingredients | Identical files; empty intersection | ✅ |
| QA-1.5 | Search all PDF text for the product-table headings; then plant one | None found; the planted case is rejected | ✅ |
| QA-1.6 | Two passes by hand over 20 random keys | At least 19 fully correct; each mismatch explained | ✅ |
| QA-1.7 | Load twice; query `evals.answer_keys` as the worker | Second load adds nothing; permission denied | ✅ |
| QA-1.8 | Open a pull request with a failing test | CI fails and names the test; schema tests ran rather than skipped | ✅ |

**Evidence, 2026-12-28**
- QA-1.1: 6 labels requested. PDF 200 for all 6; XML 200 for 5, and 404 for metformin (likely withdrawn; its PDF is still served).
- Early check for 1.5: the leak detector fires on all 6 untouched PDFs, in both `pdftotext` modes, and on none of the 5 after cutting. QA-1.5 stays open until it covers all 550.
- Fault injection on those 5 official PDFs: 5 of 5 correct records accepted, all must-catch faults blocked, in both modes.
- QA-1.2: 20 labels, process killed with 16 of 40 files on disk. Restart fetched the other 24; 40 of 40 hashes match the manifest; no partial files.
- QA-1.3: all 16 strata filled (`manifests/summary.json`); no ingredient more than 3 times; 550 distinct labels.
- QA-1.4: selection repeated, files identical; no shared ingredient. The repeat used the same downloaded index and files. DailyMed changes daily, so a fresh index gives a different sample.
- QA-1.5: 0 of 550 texts contain a product-table marker. A planted table is rejected by `test_uncertain_cuts_are_refused`. At least 97% of the XML's words survive the cut in every dev label.
- QA-1.6: 20 random **dev** keys against the PDF's own product table, contraindications and boxed text: 20 correct. One pass by Claude, not two, and not by a pharmacist. Test keys were not opened.
- QA-1.7: 550 loaded; second load added 0; the worker role was refused.
- QA-1.8: pull request 1 set 1 mcg to 0.01 mg on purpose. CI run 52211161057 failed: 6 failed, 163 passed, naming `test_convert[250-ug-mg-0.25]` and others. Nothing skipped. Closed unmerged.
  CI reports a failure but does not *prevent* a merge: `main` has no branch protection.

## Phase 2: Parsing

| ID | Test | Expect | Status |
|---|---|---|---|
| QA-2.1 | Review 10 of the 100 table truths beside the PDF | All correct; merged cells handled consistently | ✅ |
| QA-2.2 | Run each adapter twice on 5 PDFs | Same output both times; versions and licences recorded | ✅ |
| QA-2.3 | Score a perfect table, a shuffled one, and one missing a row | 1.0; clearly lower; row loss visible | ✅ |
| QA-2.4 | Compare run configurations | Only the parser differs | ✅ |
| QA-2.5 | Rebuild every number in ADR-001 from its run id | All match | ✅ |

**Evidence, 2026-12-28**
- QA-2.1: 10 random truth tables compared by eye with the PDF page: 10 correct, merged cells included. An automatic search for each table's numbers in its PDF found two truth bugs first (bug log 19 and 21).
- QA-2.2: all six setups run twice on 5 papers: identical tables every time. Versions are stored with each run; licences are in ADR-001.
- QA-2.3: `tests/test_tablescore.py`. Perfect 1.0; swapped columns keep cell F1 at 1.0 but drop association to 0; a lost row shows in all three scores.
- QA-2.4 (2026-12-29): same model file, prompt, schema, rules and settings; only the text differs. 50 labels with `pdftotext`, and the 15 of 50 where Docling found a usable table. The `pdftotext` run was stopped by a time limit after 18 labels and resumed. Results in ADR-001; tests in `tests/test_parser_effect.py`.
- QA-2.5: all scores rebuilt from `evals/results/parsers/`, byte for byte the same file. The label table and the `1990` misread rebuild with `evals/parser_checks.py`. The 45 of 50 for `pdftotext` came from the benchmark file before this commit.
- Benchmark rebuilt with `pdfplumber` text: 550 cases, 0 leaks, all must-catch faults blocked on both splits.

## Phase 3: Extraction

| ID | Test | Expect | Status |
|---|---|---|---|
| QA-3.1 | Search the prompt for dev and test label text | None found | ✅ |
| QA-3.2 | Stub server returns each stop reason, 429, 500, timeout and broken JSON | Each reaches the reason in SYSTEM section 6; usage logged every time | ✅ |
| QA-3.3 | Chunk a 300,000-token text; then drop one chunk | Full coverage, no split tables; ENV-03 blocks the dropped one; a request over the model's window is refused before sending | ✅ |
| QA-3.4 | Four workers on 50 labels; kill one | Reconciliation: 50 total, 0 in flight, no duplicates | ✅ |
| QA-3.5 | Stop a 50-label local run partway, then restart | Finished labels not repeated; all 50 accounted for | ✅ |
| QA-3.6 | Start a $0 run with `ANTHROPIC_API_KEY` set | Refuses to start; no request sent | ✅ |
| QA-3.7 | Requeue, correct and discard one letter each; try an invalid correction | Recorded with name and reason; the invalid one refused | ✅ |

**Evidence, 2026-12-28**
- QA-3.1: checked again for prompt v6: no 8-word run of the prompt occurs in any of the 550 labels. The example label is invented. `tests/test_prompt.py` checks the example passes its own rules.
- QA-3.2: `test_every_failure_reaches_its_reason_and_is_logged`, ten cases against a stub server and a real database. `claude -p` is tested only with a stand-in command; it has not been run for real.
- QA-3.3: `tests/test_chunker.py`, on a generated text of 1.2 million characters, about 300,000 tokens. On the 50 dev labels at 30,000 characters per part: every character covered, none refused. Tables are recognised from their caption and from rows of numbers, so an uncaptioned table of words could still be cut.
- QA-3.4: `test_four_workers_with_one_killed_finish_every_label_exactly_once`: four real processes, one killed with SIGKILL while holding a label. 50 accepted, 0 in flight, no duplicates.
- QA-3.5: run `dev-v6-50`, 2026-12-28 to 29, Qwen3.5 4B. Stopped by hand four times, and once by a server that was shutting down (bug 41). After each stop the finished labels
  had the same state, attempt number, time stamp and number of model calls as before. End: 8 accepted, 42 dead-lettered, 0 in flight, no label extracted twice, $0. Results: [GUARDRAILS-SPEC](architecture/GUARDRAILS-SPEC.md#first-real-model-run).
- QA-3.6: `test_a_zero_budget_run_with_a_paid_key_sends_nothing`. The key's value is never printed.
- QA-3.7: `test_triage_requeue_correct_and_discard`. A correction that breaks a rule is refused and the letter stays open.

## Phase 4: Known gaps

| ID | Test | Expect | Status |
|---|---|---|---|
| QA-4.1 | `wrong_fact_real_quote` fault | Catch rate above 0 of 16; false alarms still 0 | ❌ caught, but more false alarms |
| QA-4.2 | `product_omitted` fault | Catch rate above 0 of 5; false alarms still 0 | ❌ caught, but more false alarms |
| QA-4.3 | Remove a product row, then a package-size row; swap the codes of two rows | Blocked; warned; blocked | ✅ How Supplied only |
| QA-4.7 | Make only the dose wrong; then a dose and a strength; then give no dose | Released with "DOSES MISSING" in the record, both columns, `status` and `released`, and the wrong dose nowhere in it; dead letter; released without doses | ✅ |
| QA-4.4 | Plant 3 wrong records among 50 accepted for review | Reviewer finds all 3 | ✅ (reviewer not independent) |

**Evidence, 2026-12-29**
- QA-4.1: test split, totals only: 285 of 390 caught, against 69 of 411 before Phase 4.
- QA-4.2: test split: 62 of 63 caught. The fault itself was wrong and was rebuilt first (bug 50).
- **The false-alarm condition failed for both.** Correct records blocked rose from 69 to 89 of 500 on the test split, and from 3 to 4 of 50 on the tuning labels.
- QA-4.7: `test_missing_doses_are_said_everywhere_the_record_is_read`, `test_a_bad_or_missing_dose_withholds_only_the_doses`, and `test_the_database_refuses_a_partial_release_that_is_not_only_about_doses`.
- QA-4.3: `test_a_dropped_table_row_is_blocked_for_a_product_and_warned_for_a_package_size` and `test_a_code_paired_with_another_rows_strength_is_blocked`.
- QA-4.4: 3 of 3 planted errors found among 50, and one real error (bug 53). [Who reviewed and how](architecture/GUARDRAILS-SPEC.md#review-of-released-records-by-eye).
- 4.5: run `fresh-v7`, 50 unseen labels, 0 unfinished, $0: [GUARDRAILS-SPEC](architecture/GUARDRAILS-SPEC.md#second-model-run-labels-nobody-had-tuned-on).
- 4.5, repeated under frozen rules: run `fresh2-v7`, 50 more unseen labels, 0 unfinished, $0. 15 accepted in full: [GUARDRAILS-SPEC](architecture/GUARDRAILS-SPEC.md#third-model-run-a-second-set-of-unseen-labels-rules-frozen).

## Phase 5: Benchmark

| ID | Test | Expect | Status |
|---|---|---|---|
| QA-5.0 | Damage every strength the scorer calls correct on three development runs; score with the old and new scorer | The new one accepts no wrong amount that the old one rejects | ✅ 6 of 1,971 newly accepted, all proven by the label |
| QA-5.1 | Recompute the 150 chosen labels from the rule in LIMITATIONS; score the run; check 10 "errors" by hand | Same 150; all accounted for; error labels right | ✅ with one note |
| QA-5.2 | Compare the two runs' configurations | Only the model differs; scores compared on the same 50 labels | ✅ |
| QA-5.3 | Recalculate the matrix from `model_calls`; check recorded spend | Figures match; spend is $0 | ✅ after a 3% token difference was explained |
| QA-5.4 | Pull request whose stored outputs come from a weakened prompt | CI fails, naming the field that dropped | ✅ |
| QA-5.5 | 50 labels with altered strengths | Every answer follows the altered text or is blocked | ✅ with one note |

**Evidence, 2026-12-30**
- QA-5.1: the rule in LIMITATIONS gives the same 150 ids (fingerprint `b666d5fcd8cc88d9`, tested in `tests/test_benchmark_sample.py`). 63 + 25 + 62 = 150. Ten
  flagged records read against the label: the 6 scored wrong, 2 only the old scorer calls wrong, and 2 scored as incomplete. 5 are real errors. The other 5 are
  differences in wording or in how the key records a vial, and one key names a route the label does not print. The score was not changed. Details in [RESULTS](RESULTS.md).
- QA-5.2: the two stored runs have the same prompt, schema, rules, PDF reader and settings. Only the model file and the code commit differ, and nothing under `src/`
  changed between those commits. 19 + 8 + 23 = 50. Both larger-model records scored wrong were read against the label: 1 is a real error.
- QA-5.3: tokens recalculated from `model_calls`. The 50-label figures match exactly. The 150-label figure was 878,938 against 905,810 in the log: a stopped and
  resumed run repeated the calls for two labels, and the scorer counts the last attempt only. RESULTS gives both. Recorded spend is $0.
- QA-5.4: `tests/test_regression.py` runs the CI command on weakened answers: one strength per product, no boxed warning, a wrong company, a label left out.
  Each fails and the first three name the field. Tested with altered answers, not with a real weaker prompt.
- QA-5.5: 39 of 50 gave the new number and none gave the old one as a strength. The other 11: 6 blocked, 5 released with another strength of the same product, so they do not
  test memory. One old number came back as a dose, with a quote the label does not print. Rule CIT-01 rejected it and the doses were withheld.

## Phase 6: Stress

| ID | Test | Expect | Status |
|---|---|---|---|
| QA-6.1 | 2,000+ documents, stand-in model | Finishes; the report says no real model was used | ✅ |
| QA-6.2 | Inject 5% each of 429, 500, broken JSON and truncation; kill a worker | Each reaches its expected reason | ✅ |
| QA-6.3 | `SELECT * FROM pipeline.run_reconciliation` | `total = accepted + dead_letter`, `in_flight = 0` | ✅ |
| QA-6.4 | Check each postmortem | Links to a run id; cause reproduced by a test; before and after on the same documents | ✅ |

**Evidence, 2026-12-30.** Reports: `evals/results/stress/`.
- QA-6.1: run `stress-2`, 2,100 labels including the 100 largest of those found. Its model is recorded as "stand-in (no model)" and the report says "none: a stand-in answered".
- QA-6.2: 4.2% to 5.7% of the labels for each kind, both once and every time, plus timeouts and wrong numbers. 73 workers killed at random and 10 labels that kill theirs every time. Each ended as planned.
- QA-6.3: `run_reconciliation` gives total 2,100 = 92 + 1,538 + 470, in flight 0, cost $0. All 2,100 collected labels are in the run. In run `stress-1` this check passed while a label
  was missing, so the report now also compares the run with the list of labels it was given.
- QA-6.4: five postmortems in `docs/postmortems/`, each with run ids, a test that reproduces the cause, and before and after on the same documents. `test_postmortems_are_complete` checks the run ids, the sections and that every named test exists.

## Phase 7: Final push

| ID | Test | Expect | Status |
|---|---|---|---|
| QA-7.1 | Check all six places for the paid-key note; compare its prices with the official page | Present, consistent and current | ✅ |
| QA-7.2 | Follow the README on a clean machine with no key set | Works from start to finish; nothing is billed | ✅ |
| QA-7.3 | Scan every commit for keys and `.env` | None found | ✅ |

**Evidence, 2026-12-30.**
- QA-7.1: the full note is in SYSTEM, with pointers from the other five places. The Haiku 5.5 and Opus 5.6 prices were compared with a web search of the official pricing pages on 2026-12-30; the page itself was not opened. The paid route was not run.
- QA-7.2: a fresh copy of `main` on Linux, with an empty home folder and no key: 439 tests passed, faults were injected and scored, all 550 labels were downloaded again, and a new database with a password was set up.
  The local model read 2 labels (1 released, 1 held back, $0), and the commands for results and weekly review were run; `requeue`, `correct` and `discard` are covered by tests only. With a key set and no budget, the run refused to start.
  This needed four corrections, bugs 67 to 70. **Not tested on Windows.** The model file was already on the computer, so its download was not repeated.
- QA-7.3: all 72 commits on every branch searched by file name, by the known shapes of keys (Anthropic, OpenAI, GitHub, Hugging Face, AWS, Google, Slack, private keys) and for assigned passwords. The compressed files were searched for
  most of the same shapes. None found.
