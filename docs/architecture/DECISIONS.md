# Architecture decisions

Why each choice was made, what it costs, and what would change it. "Best" means best for this
project: one developer, thousands of documents rather than millions, and a wrong answer costing far more than a missing one.

**Evidence** says how well supported each choice is. *Tested* means something in this repository demonstrated
it. *Reasoned* means it rests on documentation or argument and should be revisited with data.

| # | Decision | Main cost | Evidence |
|---|---|---|---|
| 1 | Verify with code, not a second model | Cannot judge meaning | Tested |
| 2 | Quotes inside the JSON, not the Citations API | More output tokens | Documented |
| 3 | One bad field withholds the document; a bad dose withholds only the doses, and the record says so | Lower accept rate | Reasoned |
| 4 | Transcribe as printed; code converts | Blocks some correct answers | Reasoned |
| 5 | Hand-written text normalisation | Must be maintained | Tested |
| 6 | No automatic retry for guardrail failures | More human review | Reasoned |
| 7 | PostgreSQL as store and queue | Limited throughput | Tested, small scale |
| 8 | Safety rules inside the database | Logic in SQL | Tested |
| 9 | Whole label in one request | Larger prompts | Reasoned |
| 10 | Two sources with different jobs | Results do not transfer fully | Tested in part |
| 11 | Silent wrong rate is the headline | Needs many documents | Tested |
| 12 | Two free local models only | Says nothing about paid models | Reasoned |
| 13 | Local, resumable bulk runs | Slow | Reasoned |
| 14 | Python | Slower than compiled code | Reasoned |

## 1. Verify with deterministic code, not a second model

**Why.** An LLM judge can share the extractor's mistake, gives different answers on different days, and costs money for
every check. A substring check either finds the quote or does not, and an auditor can rerun it.

**Alternatives.** An LLM judge; asking the model for a confidence score; running twice and comparing.

**Trade-off.** Code proves a value is present, not that it is the right one. In fault injection, wrong facts with real quotes
passed 16 of 16 times. That is the largest known weakness.

**Revisit when** Phase 4 shows cross-section checks cannot close the gap. A judge could then be added as an extra
reason to *block*, never as a reason to accept.

## 2. Quotes inside the JSON, not the Citations API

**Why.** The API returns a 400 error when citations and structured outputs are combined, so it is one or the other.
This pipeline needs a strict schema, and matching a quote to the source is easy to do in code.

**Alternatives.** Citations with free text, then parse it; two calls per document.

**Trade-off.** The model can misquote, which the Citations API would prevent. Every misquote becomes a dead letter. Quotes also
add output tokens, the expensive kind.

**Revisit when** the two features work together, or CIT-01 turns out to be a leading block reason.

## 3. One blocking finding withholds the whole document, unless it is about a dose

**Why.** A partly released record looks complete to whoever reads it. A missing contraindication reads as "no contraindication".

**Doses are the one exception (changed 2026-12-29, decided by the project owner).** When every failure is about a dose, the rest is released
as `accepted_without_doses`. Doses fail most often, because the model rewords them, and every other field has passed its own checks. All doses
are left out, not only the failed one: a list with one dose silently missing is more dangerous than no list.

**How a reader is told.** The database does the marking, so no program can forget it. The record says `"doses": null` and carries the
sentence "DOSES MISSING..." inside itself and in two columns beside it. `status`, `released` and the score table count these records apart,
and never as part of the accept rate. An open dead letter asks a person for the doses.

**Alternatives.** Withhold everything, as before; drop only the failed dose; release every good field and mark the bad ones.

**Trade-off.** A program that ignores the notice shows a record without doses. Any other bad field still withholds everything: one bad NDC
withholds nine good fields.

**Revisit when** a reader misses the notice, or another field turns out to block as often as doses do.

## 4. Transcribe as printed; code converts

**Why.** Conversion is where tenfold and thousandfold errors begin. A transcribed number can be matched to its quote; a converted
one cannot be told apart from an invented one.

**Alternatives.** Ask the model for normalised units.

**Trade-off.** A model that correctly turns `500 mcg` into `0.5 mg` is blocked. The prompt has to say so clearly.

**Revisit when** NUM-02 blocks are mostly correct conversions despite the prompt.

## 5. Hand-written text normalisation

**Why.** Standard Unicode NFKC turns `10⁹` into `109`. The explicit table here only undoes typography and cannot touch a digit.

**Alternatives.** NFKC; fuzzy matching with a similarity threshold, where `5 mg` and `5 mcg` score as nearly identical.

**Trade-off.** New PDF artefacts need new entries. Until then they cause false alarms, which is the safe direction.

**Revisit when** CIT-01 false alarms cluster on one character pattern.

## 6. Guardrail failures are not retried automatically

**Why.** Retrying until the checks pass selects for output that satisfies the checks, right or not.

**Alternatives.** Retry once with the findings in the prompt, a common pattern that does raise pass rates.

**Trade-off.** More manual review, including for one-off mistakes a retry would have fixed.

**Revisit when** a measured experiment on dev shows retry-with-findings leaves the silent wrong rate unchanged.

## 7. PostgreSQL as both store and queue

**Why.** Recording a result and finishing its job happen in one transaction, so neither can exist without the other.
With a separate queue, that gap is where documents go missing. It is also one service to run instead of two.

**Alternatives.** Redis or SQS (a second system to keep consistent); Temporal or Airflow (strong tools, heavy for one
pipeline); SQLite (no `SKIP LOCKED`, one writer at a time).

**Trade-off.** Lower throughput than a dedicated broker. Here each job waits on a model call lasting seconds, so the model is the
bottleneck, not the queue. Load has not been measured.

**Revisit when** claiming jobs becomes a visible share of run time, or several services need the same events.

## 8. Safety rules live in the database

**Why.** Application checks protect only the code that remembers to call them. A constraint also covers a script, a notebook,
and next year's rewrite.

**Alternatives.** Enforce in Python only.

**Trade-off.** Logic in SQL is harder to read and debug, and ties the project to PostgreSQL. Rule changes need a migration.

**Revisit when** probably never for the acceptance rule; the retry logic could move to Python if it grows.

## 9. Three short questions, each with only the sections that can answer it

**Why.** Until prompt v6 a request held the whole label, about 45,000 characters, and asked for everything at once. A small free model was slow
(560 s a label on average) and careless: 8 of 50 development labels were accepted. Now products, warnings and doses are asked separately, with about 4,500, 1,100
and 3,400 characters. In a trial on the same 50 labels this took 116 s a label.

**The danger** is a section that is not found, because then nothing in the answer shows that something is missing. So the choice is made by fixed code
(`sections.py`), not by search or a model; if a heading is missing, that question gets the whole label; every product code in the label is sent with
the text around it; ENV-03 checks that all chosen sections were sent; and the COV rules read the whole label, not only what was sent.

**Alternatives.** The whole label in one request (the old choice, still the fallback); retrieval by similarity (cheaper to write, but a miss is silent).

**Trade-off.** Three requests repeat three sets of instructions. A fact printed only in an unusual section can be missed: a strength given only
under Clinical Pharmacology, for example. A text too long for the model is still split, never cut off.

**Revisit when** a larger model with cached input makes the whole label affordable. The two can then be compared on the same labels.

## 10. DailyMed for extraction, PubMed Central for table parsing

**Why.** SPL XML has coded strengths, NDCs and routes, which makes a trustworthy key. PubMed Central's open bucket holds each article's PDF
beside its XML, with real journal layouts, so it suits the multi-column table benchmark. CMS formularies are structured
already and offer nothing to extract.

**Alternatives.** Labels for everything; hand-annotated data (better, but slow).

**Trade-off.** A parser that wins on journal articles may not win on labels. It did: `pdfplumber` was last on journal
tables and best on label text. Docling won on tables, but its tables did not help the model on labels, so only `pdfplumber` is
connected ([ADR-001](ADR-001-pdf-parsing.md)).
The key also covers only coded fields: free-text doses have no official answer, so they are verified but not scored.

**Revisit when** the parser ranking differs between the two sources.

## 11. The silent wrong rate is the headline measure

**Why.** F1 treats a caught error and a released one alike. Users only ever meet the released ones.

**Alternatives.** F1 or exact-match accuracy as the headline.

**Trade-off.** Proving a small rate takes many documents. Even with zero errors, 500 accepted documents support only "below 0.76%". It can also be
gamed by accepting almost nothing, which is why the accept rate has its own gate.

The benchmark is a 150-label sample, so it [cannot pass the 1% gate](../LIMITATIONS.md) even with no errors. The gate stays at 1% and the failure is published.

**Revisit when** never as a principle.

## 12. Free models: two local ones, and nothing paid

**Why.** The project has a $0 budget. A small and a larger open model still answer the question in the brief: does verification make
a cheap model safe enough? The verifier and scorer do not care which model wrote the output. The small one is Qwen3.5 4B, the best of three
tried on 10 development labels ([results](../FUTURE-RESEARCH.md)).

**Alternatives.** Haiku 5.5 against Opus 5.6, the first choice, first estimated at about $69 in total for 500 labels, now about $18; free hosted tiers, which have rate limits and terms that change.

**Trade-off.** Results say nothing about Claude or any other paid model. A 50-label Claude sample was planned and dropped on 2026-12-30, to keep
the project free from start to finish. Local models are
slower and probably less accurate, so expect a lower accept rate. That does make the guardrails work harder, which suits this project.

**Revisit when** API credits become available. Only the model client changes. No paid run was made; [what a key would add](SYSTEM.md#using-a-paid-api-key-optional).

## 13. Bulk runs are local and resumable

**Why.** Message Batches is paid. The job queue already survives interruptions, so a slow local run can stop and continue for days.

**Alternatives.** Message Batches, at half price; bulk runs through a Claude subscription, which is meant for ordinary individual use.

**Trade-off.** Hours or days instead of about an hour. Latency describes one computer, not a service. The `waiting` state in the schema stays unused.

**Revisit when** a budget exists.

## 14. Python

**Why.** The parsers under test, the Anthropic SDK, `lxml` and Pydantic are all here, and one class can define both the model's schema and its validator.

**Alternatives.** TypeScript (weaker PDF tooling); Go or Rust (fast, but the pipeline spends its time waiting on the network).

**Trade-off.** Slower CPU work and weaker compile-time checks. PDF parsing may need several processes.

**Revisit when** parsing, not the model, dominates run time.
