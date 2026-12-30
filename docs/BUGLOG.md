# Bug log

Every defect found while building, how it was found, and the fix. Newest phase last.

**Direction** matters most: an *escape* lets a wrong value through; a *false alarm* blocks a right one; a *benchmark*
bug makes the score misleading.

## Phase 0, 2026-12-28

| # | Bug | Direction | Found by |
|---|---|---|---|
| 1 | `mg/kg/day` read as `mg/kg` | Escape | Trying sample phrases |
| 2 | Only the first route kept in the answer key | Benchmark | Real label: digoxin |
| 3 | Highlights text placed inside each section | Benchmark | Real label: sertraline |
| 4 | Boxed warnings missed on older labels | Escape | Real label: diclofenac |
| 5 | Strength with a bracketed equivalent not recognised | False alarm | Real label: digoxin |
| 6 | Dropped denominator accepted | Escape | Fault injection |
| 7 | NDC printed against the next word was blocked | False alarm | Fault injection |
| 8 | Only one route per product in the schema | Benchmark | Fault injection |
| 9 | `BRAND- generic` titles blocked | False alarm | Unit test |
| 10 | Lease fencing had no test for a reused worker name | Test gap | Breaking the code on purpose |
| 11 | A locking fault made the test suite hang | Test gap | Breaking the code on purpose |
| 12 | Leak check relied on headings that wrap across lines | Benchmark | Official PDFs |

### 1. `mg/kg/day` read as `mg/kg`
**Cause:** the quantity pattern allowed one denominator. **Effect:** a daily dose and a per-dose amount compared as equal.
**Fix:** compound denominators, compared part by part. **Test:** `test_equivalent_quantities`, `UNIT-03` cases.

### 2. Only the first route kept in the answer key
**Cause:** `find` where `iterfind` was needed. **Effect:** digoxin injection had one route in the key; the XML lists three. A
correct answer would have been marked wrong. **Fix:** collect all routes. **Test:** `test_answer_key`.

### 3. Highlights text placed inside each section
**Cause:** SPL nests the Highlights summary inside the section it summarises. **Effect:** contraindications looked longer than they are
(667 characters against 456 on sertraline), so a complete extraction appeared truncated. **Fix:** print Highlights at the top, as the label
does. **Test:** `test_text_excludes_the_answer_key`.

### 4. Boxed warnings missed on older labels
**Cause:** the rule searched for the phrase "boxed warning"; older labels show only `WARNING: SUBJECT IN CAPITALS`. **Effect:** a missing
boxed warning would have passed. **Fix:** match that heading as well. No false matches on the 8 labels without a box.
**Test:** `test_boxed_warning_found_without_the_phrase`. **Still open:** see metformin below.

### 5. Strength with a bracketed equivalent not recognised
**Cause:** the label prints `250 mcg [0.25 mg] per 1 mL`; the pattern expected the denominator straight after the unit. **Effect:** a correct
strength would have been blocked. **Fix:** allow one bracketed equivalent, and `in N mL`. **Test:** `test_find_quantities`.

### 6. Dropped denominator accepted
**Cause:** introduced by fix 5. `500 mcg in 2 mL` was allowed to mean a plain 500 mcg, which is right for a dose and wrong for a strength.
**Effect:** a concentration could be released as an absolute amount. **Fix:** the looser reading applies to doses only.
**Test:** `test_diluted_strength_needs_its_denominator`. **Lesson:** run fault injection after every loosening, now a rule in `.claude/rules/`.

### 7. NDC printed against the next word was blocked
**Cause:** a letter touching a digit counted as cutting a word, and the metformin source has no space after the NDC. **Fix:** only digit-digit
and letter-letter joins count as cuts. **Test:** `test_letter_digit_boundary_is_clean`.

### 8. Only one route per product in the schema
**Cause:** `route` was a single value. **Effect:** a complete answer could not be expressed for multi-route products. **Fix:** `routes` is a list.

### 9. `BRAND- generic` titles blocked
**Cause:** rejoining words split across lines also joined `ACMEDIG- digoxin` into one word. That is DailyMed's usual title style, so many correct
labels would have been dead-lettered. **Fix:** compare words both joined and split. **Test:** `test_value_support_handles_hyphens`.

### 10 and 11. Gaps in the schema tests
Eleven deliberate breakages were made to check the tests can fail. Removing the attempt check **survived**: the fencing test used two worker
names, so the name check hid it. **Fix:** `test_stale_attempt_is_refused_even_for_the_same_worker`. Removing `SKIP LOCKED` hung until the
60-second limit; **fix:** a 2-second lock timeout. All 11 breakages are now caught.

### 12. Leak check relied on headings that wrap across lines
**Cause:** in PDF text, `Basis of Strength` can split over two lines. **Effect:** none yet, since another marker caught every PDF tried, but two
labels had very little margin. A miss would put the answer key in the model's input. **Fix:** also look for `UNII:` codes, present in every
ingredient table. **Test:** `test_leaked_key_is_rejected`.

## Phase 1, 2026-12-28

| # | Bug | Direction | Found by |
|---|---|---|---|
| 13 | DailyMed answers `None` with status 200 when a label has no XML; the download stopped | Neither | Sampling run |
| 14 | A heading straight after a page break was not recognised | Escape | Dev PDFs |
| 15 | Contraindications coverage measured against the wrong copy of the text | False alarm | Dev PDFs |
| 16 | Percent strengths never matched the key | Benchmark | Dev PDFs |
| 17 | `100,000 USP Nystatin Units` and `50 mg PE per mL` not parsed | False alarm | Dev PDFs |
| 18 | Three faults in the fault injector itself | Benchmark | Dev PDFs |

**13.** Fix: treat it as "not available" and remember it. Test: `test_download_is_atomic_and_remembers_missing`.
**14.** `pdftotext` puts a form feed before the first line of a page, and the patterns allowed only spaces. A missing section at the top of a
page went unnoticed. Test: `test_heading_after_a_page_break`.
**15.** The same sentence is often in Highlights too, and the first copy was counted, giving 0% coverage for complete answers. Fix: search inside the
section. Test: `test_coverage_is_measured_inside_the_section`.
**16.** Creams print `5%`; the key says `50 mg/g`. Fix: equal by definition, in scoring only. Test: `test_percent_equivalence_is_for_scoring_only`.
**17.** Test: `test_unit_wording_from_real_labels`.
**18.** It crashed on phone numbers shaped like NDCs and when naming blocked PDF cases, and it counted two harmless changes as escapes: 10 → 100 where
the quote also lists 100, and a "cut" quote that exists elsewhere across a line break. Both looked like rule failures until traced.

## Phase 2, 2026-12-28

| # | Bug | Direction | Found by |
|---|---|---|---|
| 19 | Table truth contained hidden LaTeX source that is not on the page | Benchmark | Checking truth against PDFs |
| 20 | The fix for 19 compared reused `lxml` object ids, so it worked only by luck | Benchmark | Its own regression test |
| 21 | Prose tables passed the "mostly numeric" filter because sentences contained digits | Benchmark | Checking truth against PDFs |
| 22 | A missing Python package was recorded as a parser failure, scoring that parser zero | Benchmark | Smoke test |
| 23 | Boxed warnings that exist only as drawn lines went unnoticed: 23 of 144 boxed test labels | Escape | Phase 1 checks |
| 24 | `pdftotext` put spaces inside words and numbers on 85 of 550 PDFs, all made 2016 to 2021 | Both | Phase 1 checks |

**19, 20.** Test: `test_latex_source_is_not_visible_text`. **21.** A numeric cell is now at most 40 characters. Test:
`test_prose_with_digits_is_not_a_numeric_table`. **22.** Import errors now stop the run. Bugs 19 to 22 were fixed before any parser was scored on the final table set.
**23.** Fix: `boxes.py` finds the bars, and COV-01 blocks if no boxed warning was extracted. Now 143 of 144 are found, with no false hit on 356 others. Test: `tests/test_boxes.py`.
**24.** Fix: the source text now comes from `pdfplumber` (ADR-001).

## Phase 3, 2026-12-28

| # | Bug | Direction | Found by |
|---|---|---|---|
| 25 | A worker could claim jobs from another run, so one model's results could be filed under another's name | Benchmark | Reading the schema while writing the worker |
| 26 | `<\|im_end\|>` inside a label was read by the model server as a real control token, not as text | Escape | Probing the real server |
| 27 | Merging the parts of a split label changed the order of the items | Neither | Its own test |
| 28 | Files were read without naming an encoding. On Windows, `®` and `µ` would have been misread | Both | Writing the Windows instructions |
| 29 | Prompt v1's own example quoted `NDC 99999-123-30`, so the model wrote `NDC ` where the label prints `NDC:`, and correct records were blocked | False alarm | First real run |
| 30 | The model server grew to 13.9 GB and was killed for lack of memory. Its prompt cache may use 8 GB by default | Neither | First 10-label run |
| 31 | After the server died, the run went on and used up every remaining label's attempts within seconds: 5 labels were dead-lettered for no fault of their own | False alarm | First 10-label run |
| 32 | A label that timed out after 30 minutes would have been tried five times | Neither | First 10-label run |
| 33 | The model reused the prompt's example dose, `Take 25 mg to 50 mg orally once daily.`, with new numbers, on two injectable drugs. CIT-01 blocked both | False alarm | First 10-label run |
| 34 | The run stored the model's full path, so moving the file made the run impossible to resume, and exports showed private folder names | Neither | Reading an export |
| 35 | The model could write `daily` as a number or `topical system` as a unit, and wrote strengths before copying the sentence that supports them | False alarm | Comparing three models |
| 36 | `creatinine clearance 70 mL/min` was accepted as a dose of 70 mL per minute | **Escape** | Reading the first label accepted with prompt v4 |
| 37 | `Each mL contains digoxin 5 mg` was read as 5 mg. The right answer, 5 mg/mL, was blocked and the wrong one, 5 mg, was accepted. 16 of 50 dev labels print a strength in this way or as `5 mg digoxin per mL` | **Escape** and false alarm | Reading dead letters |
| 38 | The fault test for dropped denominators skipped exactly those labels, so it reported 229 of 229 while 44 more were never tried | Benchmark | Fixing 37 |
| 39 | Asked for the parts of a unit one by one, the model invented `per m2` for plain mg doses | False alarm | Reading dead letters |
| 40 | A correct drug name copied in different capitals (`Nystatin Cream` for `NYSTATIN CREAM`) was blocked as a false quote | False alarm | Reading dead letters |
| 41 | A model server that was shutting down answered 503 while its health check still passed. The run sent it all 14 waiting labels and used up an attempt on each | Pipeline | 50-label run |
| 42 | The weight of the salt was accepted as the strength: 23.75 mg metoprolol succinate for the 25 mg tablet, 5.631 g fosfomycin tromethamine for the 3 g sachet | **Escape** | Trial of prompt v7 |
| 43 | A label that lost its whole Hypocalcemia contraindication was accepted, because the rule blocked only below 50% coverage | **Escape** | Trial of prompt v7 |
| 44 | A repackager's second product code was missed and nothing noticed | **Escape** | Trial of prompt v7 |
| 45 | `40 mg daily` recorded as 40 mg/day was blocked, because only `40 mg/day` and `40 mg per day` were understood | False alarm | Trial of prompt v7 |
| 46 | The heading "How Supplied" did not end the contraindications section, so coverage was measured over too much text | False alarm | The prompt's own example |
| 47 | One PDF's text held NUL characters, which PostgreSQL refuses, so none of the batch was loaded | Pipeline | Loading fresh labels |
| 48 | A patch's drug content was accepted as its strength: 36 mg of oxybutynin, where the label sells it as 3.9 mg/day | **Escape** | 50 fresh labels |
| 49 | `2.5 mg twice daily` recorded as 2.5 mg/day. Rightly blocked, but the label prints the answer, so a person was not needed | Needless block | 50 fresh labels |
| 50 | The planted error "product left out" left the product's code on another product, which no real omission does, so rule COV-04 could never catch it | Test | 0 of 8 after the rule was added |
| 51 | A record with an empty dose list was fully accepted, though the label gives doses: fentanyl injection was one of 2 in 20 | **Escape** | Building `accepted_without_doses` |
| 52 | The scorer called `5 g per packet`, `1 gram vial` and `150 mg vial` wrong, because the key gives 5 g/5 g, 330 mg/mL and 150 mg/5 mL. The first fix also forgave `10 mg` for a 10 mg/mL liquid | Benchmark | 50 fresh labels; the second part by replaying old runs |
| 53 | A 10 gram bulk vial was released as a second 1 gram vial. The key does not list the bulk vial, so the score did not see it either | **Escape** | Review by eye (4.4) |
| 54 | A correct NDC was blocked as a false quote when a table column broke it in two, `71610-` and `680-45` | False alarm | Reading dead letters |
| 55 | The first version of the table rule compared a code only with its own line. It caught 0 of 3 swapped rows on real labels, which print the strength above the code | Check that missed | Swapping rows in real records |
| 56 | The first version of the inactive-ingredient rule blocked fosaprepitant and valacyclovir, whose keys name aprepitant and acyclovir | False alarm | Checking against the key |
| 57 | While updating the figures, the assistant printed a report with the reasons for about 40 blocked **test** labels. The rule is totals only | Process | Noticed at once |
| 58 | The scorer called 7 of 28 released records wrong, and all 7 say what the label says: base against salt, percent against mg/mL, vial against mixed liquid, one tablet split in two, and one key that is wrong by a factor of ten. Scorer 2 accepts the first kinds when the label proves them and marks the rest unsettled | Benchmark | 50 more unseen labels |
| 59 | Three of the 150 benchmark labels could not be loaded: the stored benchmark file still held NUL characters. Bug 47 fixed the PDF reader but not the file made before it | Benchmark | Loading the sample, before the run |
| 60 | The published token count for the 150-label run was 3% too low. The scorer counts a label's last attempt only, and stopping and resuming the run had repeated the calls for two labels | Benchmark | Recalculating the totals from the call log |
| 61 | The memory check's report crashed on a strength written `2,000` | Benchmark | First real run of the report |
| 62 | A document whose PDF could not be read was left out of the run without a word, and the totals still added up | **Lost document** | Collecting 2,100 labels. [PM-003](postmortems/PM-003-document-vanished.md) |
| 63 | Merging the parts of three long labels took over a minute, so their claims ran out and they were tried five times and given up | Pipeline | Stress run `stress-1`. [PM-005](postmortems/PM-005-merge-stall.md) |
| 64 | The first version of the company rule took a disclaimer line, and half of a name that runs over two lines, for the company | False alarm | Checking the title line on other labels |
| 65 | Two injected faults were not errors: "Akorn, Inc." for "Akorn", and "250 mg" for "250 mg per vial". A strength printed as a fraction crashed the injection | Benchmark | Injecting faults into 2,099 labels |
| 66 | The stress test restarted a worker forever when the rules had changed under the run | Test tool | First trial of the stress test |
| 67 | The run guide created the database without naming its text encoding, so loading labels failed where PostgreSQL does not default to UTF-8 | **Setup fails** | Following the guide from a fresh copy |
| 68 | The guide relied on llama.cpp's default port, which has changed from 8080 to 9931. The program then said only "Connection refused" | **Setup fails** | Same |
| 69 | The weekly review seemed to hang on a short run: it tried 5,000 times to plant an error the rules would miss | Test tool | Same |
| 70 | The README's main steps downloaded a new sample over the stored benchmark | Docs | Same |

**25.** `claim_jobs` now takes the run. Test: `test_workers_take_jobs_only_from_their_own_run`. **26.** The client breaks up `<|` before sending. Test:
`test_label_text_cannot_close_its_delimiter_or_send_control_tokens`. **27.** Test: `test_a_cut_off_repeat_of_a_sentence_is_dropped`.
**28.** Every read and write names UTF-8. A lint rule, PLW1514, catches most new cases. **29.** Prompt v2 asks for the bare value as the quote.
The rule itself was right and did not change.

**30.** `docs/RUN-LOCAL.md` now starts the server with `--cache-ram 0`; memory stays near 9.8 GB. **31.** When the server stops answering, the run stops and
says so; the label in progress loses one attempt. Test: `test_a_dead_model_server_stops_the_run_and_costs_one_attempt`. **32.** One retry only.
**33.** The example is now an absurd dose (drops on a pet's paw), so a copy is easy to spot. **34.** Only the file name is stored. **35.** The output schema allows only
numbers, known units and at most 10 doses, and puts the quote first. **36.** New rule NUM-04. Test: `test_a_kidney_test_or_body_weight_is_not_a_dose`.
Doses have no answer key, so the score would never have shown this one. **37, 38.** Ruleset 1.5.0 reads the amount where the quote stands in the
label: now 273 of 273. Tests: `test_a_denominator_may_come_first_and_cannot_be_dropped` and the one below it. **39.** Prompt v5: the model writes the
unit as printed, `mg/5 mL`, and code splits it.
**40.** For names, labeler, form and route, a difference in capitals only is now a warning, CIT-04. **41.** A 503 from the local server now stops the run at once.
Test: `test_a_server_that_is_shutting_down_stops_the_run_though_its_health_check_passes`. The script that started a new server before the old one had closed was fixed too.
**42.** Rules STR-01 and STR-02. With them, fault injection catches 36 of 45 wrong facts with a real quote on the development labels; before, 10 of 46. **43.** COV-02 now
blocks below 80% and leaves out cross-references. **44.** Rule COV-04. **45.** Those wordings now count, but `twice daily` does not. **46.** The heading list was extended. **47.** They become `\ufffd`, one for one, when the PDF is read. Test: `test_nul_in_a_pdf_is_replaced`.
**48.** Rule STR-03. Test: `test_a_patch_is_sold_by_its_rate_not_by_what_it_holds`. **49.** Repair FIX-03. Test: `test_a_time_the_label_does_not_print_is_removed`.
**50.** The fault now removes the code too. The old fault is kept under its true name, `strength_omitted`, and is still never caught.
**51.** Rule COV-05. Test: `test_no_doses_is_accepted_only_when_the_dosage_section_prints_none`.
**52.** The label must prove what the container holds, and only for dry products. Test: `test_a_vial_strength_counts_only_when_the_label_proves_what_the_vial_holds`.
**53.** Rule COV-06. Test: `test_the_same_strength_twice_on_one_product_is_a_misreading`.
**54.** Warning CIT-05. Test: `test_an_ndc_broken_across_a_table_column_is_accepted_with_a_warning`.
**55.** The strengths printed before and after a code are compared, however many lines away. Test: `test_a_code_paired_with_another_rows_strength_is_blocked`.
**56.** Part of a word in the title is enough. Test: `test_an_inactive_ingredient_listed_as_active_is_blocked`.
**57.** The stored report was cut down to totals. Rules TAB-01 and STR-04 were written before it was seen, and later rules use development labels only.
**58.** Scorer 2, with the old score published beside it. See [LIMITATIONS](LIMITATIONS.md). Tests are in `tests/test_scoring.py`.
**59.** The sample script makes the same one-for-one replacement, so the model, the rules and the scorer read the same text. Test: `test_nul_becomes_one_visible_mark_and_nothing_moves`.
**60.** RESULTS now gives both figures and says the higher one is what the run used. Accuracy was not affected. **61.** The report now reads numbers the way the rules do.
Test: `test_a_value_with_a_thousands_comma_is_read`.
**62.** `start_run` queues every document, and one without a text is dead-lettered. Test: `test_a_document_without_a_text_is_dead_lettered_and_not_lost`.
**63.** Each quote is cleaned once. Test: `test_merging_hundreds_of_quotes_cleans_each_only_a_few_times`. **64.** Notes under the company are skipped and a long name is joined.
Tests: `test_the_company_must_be_the_one_in_the_title` and `test_a_company_name_over_two_lines_is_read_whole`. **65.** Names are compared by their words, amounts per container are
left alone, and numbers are read the way the rules read them. **66.** A worker that refuses to continue is not replaced.
**67.** The guide now asks for UTF-8. **68.** The guide names the port, and the program says which address it tried and what to start. Test: `test_a_missing_server_is_named_with_what_to_do`.
**69.** Each record is tried a few times and the sheet says how many errors were planted. Test: `test_too_few_records_to_plant_errors_in_ends_quickly_and_says_so`. **70.** The download is now a separate, marked step.
Bugs 42 to 44 were in the rules all along. Earlier runs accepted too few labels to show them.

## Open

| Issue | Direction | Plan |
|---|---|---|
| Correctly quoted wrong fact can still pass when it is not a strength, or when the label does not list its strengths | Escape | 4.4 |
| Omitted product passes when its product code is not printed under How Supplied or on the package label | Escape | 4.2 |
| Omitted strength passes when every product code is there. Seen once in 50 fresh labels: a 20 mg syringe of the same 5 mg/g gel. A rule was tried and dropped: it caught 8 of 18 and blocked 23 of 47 correct records | Escape | 4.4 |
| Contraindications heading not found: 14 of 473 test labels | Escape | Phase 4 |
| The stand-in for a perfect answer still omits something on 47 of 436 accepted test labels, mostly contraindications, dosage form and strength. The stand-in is a simple text search, so a model may do better, but the 2% gate is unproven | Benchmark | Before 5.1 |
