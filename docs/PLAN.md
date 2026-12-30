# Plan and checklist

**Goal:** extract structured data from public drug labels, prove how accurate it is against official
FDA data, and show that errors are caught rather than released.

**Headline measure:** the *silent wrong rate*, the share of accepted documents containing a wrong
value. Accuracy alone is not enough: a 98% accurate extractor that hides its 2% is unusable here.

A box is ticked only when the matching test in [QA.md](QA.md) has passed and its evidence is recorded.
The QA test for item 1.4 is QA-1.4.

## Scope

| | In | Out, for now |
|---|---|---|
| Sources | DailyMed labels (extraction), PubMed Central (table-parsing benchmark) | CMS Part D formularies: already structured files, so nothing to extract. Useful later as an NDC cross-check |
| Fields | Labeler, product, form, routes, NDCs, active ingredients and strengths, boxed warning, contraindications, doses | Adverse-event tables until Phase 4 |
| Use | Benchmark and portfolio project | Any clinical decision |

## Phase 0: Verification core (complete)

Built first so every later phase has a pass/fail check to run against.

- [x] 0.1 Unit parsing and exact conversion
- [x] 0.2 Citation matching
- [x] 0.3 Guardrail rules, version 1.0.0
- [x] 0.4 Answer-key builder from SPL XML, with a leak check
- [x] 0.5 Scoring script with gates and run comparison
- [x] 0.6 Fault injection against real labels
- [x] 0.7 Database schema with dead-letter queue
- [x] 0.8 Claude Code project configuration

**Exit:** met. 152 tests pass, and all 11 must-catch fault types are blocked wherever they apply on 16 real labels.

## Phase 1: Real data

- [x] 1.1 Network access to `dailymed.nlm.nih.gov` and `dailymed-data.nlm.nih.gov`
- [x] 1.2 Downloader: PDF and XML of the same label *version*, resumable, polite request rate, SHA-256 recorded
- [x] 1.3 Sampling frame, stratified by label format (current or older), dosage form, repackager or manufacturer, boxed warning, single or multiple ingredients. At most 3 labels per ingredient
- [x] 1.4 Frozen manifests: 500 test, 50 dev, no ingredient in both
- [x] 1.5 Remove the rendered product-data table from PDF text, and reject any case where it survives
- [x] 1.6 Hand-check 20 answer keys against their PDFs
- [x] 1.7 Load documents and keys into PostgreSQL
- [x] 1.8 Put the repository on GitHub with CI running tests and lint

**Exit:** 550 cases built, zero leaks, at least 19 of 20 hand-checked keys fully correct.

**Result, 2026-12-28:** met. 550 cases, no leaks, 20 of 20 keys correct. The sample is balanced
on dosage form and label format only; boxed warnings, repackagers and combinations are recorded, not balanced. Repackager is
inferred from a source-NDC entry in the XML.

> **The accept-rate gate has little headroom.** Even a perfect extraction is blocked on 64 of 500 test labels, mostly because the
> strength is not in the label text in a comparable form (medical gases, salt against base). The ceiling is 87.2%; the gate is 80%.

> 1.5 decides whether the benchmark means anything. **All 6 official PDFs checked on 2026-12-28 end with the coded
> product table**: ingredients, strengths and NDCs, the same data as the answer key. Leave it in and the model
> just copies the answers. Cutting at the "Product Information" heading removed it from all 5 PDFs tried.

## Phase 2: Parsing, and ADR-001

- [x] 2.1 Table set: 100 tables from two-column PubMed Central PDFs, with truth from the paired XML
- [x] 2.2 Adapters: `pdftotext`, `pdfplumber`, Docling, Marker, with versions pinned and licences checked. Include the 85 labels with damaged spacing (bug log, open issues)
- [x] 2.3 Score structure: cell F1, header association, row integrity
- [x] 2.4 Score consequence: same prompt and model, only the parser changes, compare extraction F1. `pdfplumber` stays; Docling's tables showed no benefit, so it is not connected
- [x] 2.5 Write ADR-001 with the measured results and the choice

**Exit:** ADR-001 quotes numbers from a stored run, including seconds per page. **Met 2026-12-29.**

## Phase 3: Extraction

- [x] 3.1 Prompt version 1, developed on the dev split only
- [x] 3.2 Model client with a local backend and a `claude -p` backend: structured output, stop reasons, usage logging
- [x] 3.3 Chunker with overlap and merge, used only above the token limit
- [x] 3.4 Worker: claim, extract, verify, accept or dead-letter
- [x] 3.5 Resumable bulk runs on the local model (replaces Message Batches, which is paid)
- [x] 3.6 Spend guard: refuse to start if a paid API key is configured, unless `budget_usd` is above 0
- [x] 3.7 Dead-letter triage command: list, show evidence, requeue, correct, discard

**Exit:** 50 dev labels run end to end, and every one is accepted or dead-lettered.

**Result, 2026-12-29:** met. 8 accepted, 42 dead-lettered, 0 in flight. No accepted label had a scored error, but **the accept rate is 16% against a
target of 80%**. See [the results](architecture/GUARDRAILS-SPEC.md#first-real-model-run).

## Phase 4: Close the known gaps

- [x] 4.1 Cross-section agreement: a strength must be one that Dosage Forms, How Supplied or the package label prints
- [x] 4.2 Product completeness: every NDC product code in How Supplied or on the package label must be extracted
- [x] 4.3 Tables: every product row must be extracted, and a code must not carry another row's strength. Dosing tables are not checked
- [x] 4.4 Weekly review of a random sample of *released* records: `evals/review.py`
- [x] 4.5 Raise the accept rate for free: send only the sections that hold the answers, and ask for products, doses and warnings separately. 16% became 40%, then 30%, on two sets of labels nobody had tuned on; the 80% target is not met
- [x] 4.7 Release a record whose doses alone failed, with the doses clearly marked as missing
- [x] 4.6 Clear the false alarms found by hand in the 50-label run, and block inactive ingredients listed as active

**Exit:** the two known-escape faults have a measured catch rate above zero, with no new false alarms on dev.

## Phase 5: Benchmark

- [x] 5.0 Fix the scorer where it calls a right record wrong, using development labels only; publish the old score beside the new one
- [x] 5.1 Small local model with a strict prompt on 150 of the 500 test labels, [chosen in advance](LIMITATIONS.md). Targets missed: [results](RESULTS.md)
- [x] 5.2 Larger local model (Qwen3.5 9B, reasoning off, as in 5.1) on the first 50 of those labels, same prompt and rules, compared on those 50 only. The planned Claude comparison was dropped on 2026-12-30: free models only. The larger model was slower and showed no gain in safety: [results](RESULTS.md)
- [x] 5.3 Published matrix: accuracy, silent error, latency, tokens, and list-price cost for comparison: [results](RESULTS.md)
- [x] 5.4 CI: rescore stored dev outputs on every pull request, with no model calls; fresh runs by hand
- [x] 5.5 Memorisation check: alter strengths in 50 labels; the output must follow the altered text. No old strength came back: [results](RESULTS.md)

**Exit:** gates evaluated on the test split. A failed gate is published as a failure.

## Phase 6: Stress and postmortems

- [ ] 6.1 Run 2,000+ documents, including the largest labels available, with a stand-in for the model that returns stored or broken answers
- [ ] 6.2 Inject rate limits, malformed JSON, timeouts and worker kills
- [ ] 6.3 Reconcile: accepted + dead-lettered = submitted
- [ ] 6.4 A postmortem for each distinct failure class that occurs, with before and after scores

**Exit:** zero unaccounted documents; every postmortem links to a run id.

## Phase 7: Final push

- [ ] 7.1 Add the "Using a paid API key" note, below, to each place listed, with measured numbers in place of estimates
- [ ] 7.2 README shows the final results, the main [limitations](LIMITATIONS.md) beside them, and how to reproduce them
- [ ] 7.3 Check the full git history for keys and `.env` files, then push

**Exit:** a new reader can run the project for free, and knows exactly what a key would add.

### Note to place in 7.1: using a paid API key

**This is information for other people who use the project. The project itself is finished without a key, a payment or a subscription.**

**A key is optional.** Everything runs without one. The verifier, scorer, answer keys and gates do not change.

| With a key | Changes to |
|---|---|
| Models | Haiku 5.5 against Opus 5.6 on all 500 labels, instead of two free local models |
| What the results show | How Claude performs. Local results must stay in the matrix as separate columns, never merged |
| Speed | Bulk runs through Message Batches: most finish within an hour, 24 hours at most, and the `waiting` job state comes into use |
| Context | 1M-token window, so labels should not need chunking. Keep Haiku prompts under 100,000 tokens; above that it costs 5 times more per token |
| Latency row | Needs a separate standard run of about 50 labels, because batches give no latency |
| Cost | Estimated for 500 labels: $1.70 Haiku, $67 Opus, half in batch. Check current prices first |
| Data | Label text goes to Anthropic. Fine for public labels; Opus 5.6 requires 30-day retention |

**To switch:** set `ANTHROPIC_API_KEY` in the environment, never in a file that is committed; set the run's `budget_usd` above 0, or the
spend guard (3.6) refuses to start; set a spend limit in the Claude Console as well; run the 50 dev labels before the 500.

| Place | What to add |
|---|---|
| `README.md` | Two lines: optional, and what it adds, linking to the full note |
| `docs/architecture/SYSTEM.md`, Model request | The full note |
| `docs/architecture/DECISIONS.md`, 12 and 13 | What the paid run changed, if one was made |
| `.env.example` | `ANTHROPIC_API_KEY=` left empty, with a comment that it is optional and billed |
| Model client, where it reads the key | One comment pointing to the note |
| Results matrix | Label each column free or paid |

## Budget: $0

**Free models only, to the end** (confirmed 2026-12-30). Phases 1, 2 and 6 and the fault injection make no model calls. The rest uses:

| Route | Used for | Limits |
|---|---|---|
| Open model running locally | Every model run, including the 150-label benchmark | Needs a suitable computer; slower; results describe that model, not Claude |

The code can also call a Claude subscription (`claude -p`) or, with a key, the paid API. This project uses neither.

### Hardware assumption

Acer Aspire 16 with **16 GB memory and no NVIDIA card** (assumed, not confirmed). Consequences:

- Quantised models of roughly 4 to 8 billion parameters fit beside Windows. The "larger" arm is therefore modest, perhaps
  8 to 14 billion with little else open. Model choice is made in 3.2, after checking what is current and its licence.
- Reading a 16,000-token label on built-in graphics is likely to take minutes. **Time 3 dev labels before planning any bulk run.**
- A label plus prompt and output needs a context window of about 32,000 tokens or more, and that also uses memory. Chunking (3.3) will probably be needed.
- Measured: about 9 minutes per label on average, or 78 hours for 500. The benchmark therefore uses 150 labels fixed in advance, and the 1% gate
  cannot pass. See [LIMITATIONS](LIMITATIONS.md).

For reference, the paid route was estimated at $1.70 (Haiku 5.5) and $67 (Opus 5.6) for 500 labels.

## Risks

| Risk | Response |
|---|---|
| Answer key leaks into the input (confirmed in every PDF checked) | 1.5, plus a leak check that rejects the case |
| PDF and XML are different versions | Seen already: warfarin moved from version 20 to 22 since the dev copy, and metformin's XML is gone (404) while its PDF still downloads. 1.2 pairs them by version |
| PDF text has stray spaces inside words (`caps ule-s haped`) | A quote with the space "corrected" would be blocked. Measure in 3.1; compare parsers in 2.2 |
| The key disagrees with the label text (repackagers list strengths they do not supply) | Scorer separates "described in the document" from "invented" |
| The model answers from memory | 5.5, and every value needs a quote |
| Correctly quoted but wrong fact | Not caught today. 4.1, 4.2 and 4.4 |
| Rules tuned to the test set | Test split is unreadable by Claude Code, and by the worker's database role |
| Too few documents to support the claim | Gates use the upper confidence bound, not the point estimate |

## Two adjustments to the original brief

1. **Context overflow depends on the model.** Local models often run with small context windows to fit in memory, and some tools
   cut long input without an error. The largest dev label is about 29,000 tokens, so this is a real risk. The client must
   compare the token count with the window before sending, and Phase 6 tests it.
2. **Postmortems are written after incidents, not before.** "Incident 002" stays unwritten until a run produces it.

## Claude Code practices used

From the official docs: [best practices](https://code.claude.com/docs/en/best-practices),
[memory](https://code.claude.com/docs/en/memory), [hooks](https://code.claude.com/docs/en/hooks-guide).

| Guidance | Here |
|---|---|
| Give Claude a check that returns pass or fail | Phase 0 comes first; the test command is in `CLAUDE.md` |
| Enforce rules that have no exceptions outside `CLAUDE.md` | `Stop` hook runs the tests; deny rules cover `.env` and the test split |
| Keep `CLAUDE.md` short | Commands, conventions and gotchas only |
| Scope rules to the code they concern | `.claude/rules/guardrails.md` loads only for verification code |
| Ask for evidence, not claims | QA records the command and its output |

A `Read` deny rule does not stop a script from opening a file, so the database role is the stronger protection for the answer key.
