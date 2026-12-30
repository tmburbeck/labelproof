# System architecture

How a label becomes a verified record or a dead letter. Reasons are in [DECISIONS.md](DECISIONS.md); rules are in
[GUARDRAILS-SPEC.md](GUARDRAILS-SPEC.md).

**Status:** the verifier, scorer and database schema exist and are tested. So do the downloader, the source-text
parser and the box detector. So do the model clients, the chunker, the worker
and the triage command. Docling was tested and is not connected: the model reads plain text only.

## 1. Guarantees

1. **Nothing unverified is released.** The database refuses to mark a job accepted without a verified extraction free of blocking findings. If only doses failed, it releases the rest and marks the doses as missing.
2. **Nothing disappears.** Every document in a finished run is accepted, accepted without doses, or dead-lettered, and one query proves it.
3. **Every value is traceable** to its characters in a stored text, a parser version, a prompt hash and a model call.
4. **The pipeline cannot see the answer key.** Its database role has no access to that schema.

## 2. Pipeline

```mermaid
flowchart LR
  D[DailyMed PDF] --> P[Parse]
  P --> C[Chunk if needed]
  C --> E[Extract with the model]
  E --> V{Verify}
  V -->|pass| R[(Released)]
  V -->|block| Q[(Dead-letter queue)]
  Q -->|requeue| P
  Q -->|corrected| R
  X[DailyMed XML] --> K[(Answer key)]
  K --> S[Score]
  R --> S
  Q --> S
```

| Stage | Input → output | Fails to |
|---|---|---|
| **Acquire** | Set id → PDF and XML of the same version, SHA-256 | `fetch_failed` |
| **Parse** | PDF → source text (`pdfplumber`), drawn warning boxes. Product-data table removed. See [ADR-001](ADR-001-pdf-parsing.md) | `parse_failed` |
| **Chunk** | Text → character spans. One span unless over the limit | `input_too_large` |
| **Extract** | Span → JSON matching `models.py` | See section 6 |
| **Verify** | JSON + full text → findings and verdict | `guardrail_block` |
| **Score** | Verdicts + answer key → metrics | Not part of the pipeline; runs under its own role |

Each stage stores its output before the next begins. A retry reuses the stored parse, so it never pays for the same parse twice.

## 3. Extraction contract

Defined in `src/labelproof/models.py`; the same class generates the model's output schema and validates what comes back.

- Every claim carries a verbatim `quote`.
- Numbers are strings, so the validators see `0.10` and `1,000` as written.
- `null` or an empty list means the document does not say. Unknown keys are rejected.
- Values are transcribed as printed. The model does no conversion.

### Model request

The API settings below apply only to a direct API client, which is not built. Local backends need the same schema enforcement and stop-reason reporting.

| Setting | Value | Reason |
|---|---|---|
| Models | Two local open models, nothing paid | $0 budget, see decision 12 |
| Output | `output_config.format` with a JSON schema | Limits malformed JSON |
| Effort | Set explicitly and stored on the run | Both default to `medium`; a default could change |
| Cache | Breakpoint after the shared prompt | The prompt repeats for every label |
| Fallback model | None | A run must measure one model. A refusal is dead-lettered |

Label text is untrusted input. It goes in the user message between delimiters, the model gets no tools, and any
instruction hidden in a label can only change output that then has to pass verification.

### Using a paid API key (optional)

**Everything in this project runs without a key, and nobody has run it with one.** This is information for other users.

| With a key | Changes to |
|---|---|
| Models | For example Haiku 5.5 against Opus 5.6, instead of two free local models |
| What the results show | How Claude performs. Keep these results in separate columns, never merged with the local ones |
| Speed | Labels no longer wait for one computer. Start more workers to read several at once |
| Cost, 500 labels | About **$0.45 with Haiku 5.5 or $18 with Opus 5.6**, plus thinking |
| Data | Label text goes to Anthropic. Fine for public labels. Opus 5.6 requires 30-day retention |

**Where the cost comes from:** the 150-label benchmark used 905,810 tokens in and 82,848 out, scaled to 500 labels, at prices checked on 2026-12-30 ($0.10 / $0.50 per million for Haiku up to 100,000 tokens per prompt,
$4 / $20 for Opus). It is a rough guide: Claude counts tokens differently, Opus always thinks, and thinking is billed as output. Check current prices first.

**What does not change:** the rules, scorer, answer keys and targets.

**To use one:**
1. Install [Claude Code](https://code.claude.com/docs). The program calls it as `claude -p`, which uses `ANTHROPIC_API_KEY` when it is set.
2. Copy `.env.example` to `.env`, put the key there, and never commit that file. Set a spend limit in the Claude Console too.
3. Give the run a budget. Without one it refuses to start: `uv run --env-file .env labelproof run NAME --claude MODEL --budget 2 --limit 50`.
4. Run the 50 development labels before any test label.

The budget is checked before each request, so a run can go over it by the requests already under way.

**Not built:** a direct API client and Message Batches, which cost half and take up to 24 hours. Batches would also put the unused `waiting` job state to work.

### Chunking

Each label gets three requests: products, warnings and doses, each with the sections that can answer it, or the whole label when a heading is missing (decision 9). The limit is the model's context window, minus the prompt and reserved output. Above it, split at section boundaries, never inside a
table, repeating the previous 5% as overlap. Merge by removing items with the same value and source position; if two chunks
disagree on the labeler or give one NDC to two products, ENV-04 blocks the record. ENV-03 then confirms that every chosen section was sent in full.

The client counts tokens before sending and refuses input over the limit, because some local runtimes cut long input without an error.
ENV-03 cannot see that: it checks what was sent, not what the model read.

## 4. Job lifecycle

```mermaid
stateDiagram-v2
  [*] --> queued
  queued --> running: claim_jobs
  running --> waiting: wait_for_batch
  waiting --> running: resume_batch_job
  running --> queued: fail_job, retryable
  running --> queued: lease expired
  running --> accepted: accept_job
  running --> accepted_without_doses: accept_without_doses
  running --> dead_letter: fail_job
  accepted_without_doses --> queued: resolve, requeued
  dead_letter --> queued: resolve, requeued
  accepted --> [*]
  accepted_without_doses --> [*]
  dead_letter --> [*]
```

- **Claiming** uses `FOR UPDATE SKIP LOCKED`, so workers never wait for each other or take the same job.
- **Leases** recover crashed workers. An expired lease returns the job to the queue at the next claim.
- **Fencing:** each claim raises `attempt`, and every later call must present it. A worker that stalled past its lease cannot overwrite its replacement's result.
- **One run per worker.** A claim names its run. A worker refuses a run whose model, prompt, schema, rules or limits differ from its own.
- **Slow calls:** a worker renews its lease before each model call, and a lease outlasts the longest call allowed.
- **Batches** (unused while the budget is $0) park the job in `waiting` without a lease, since a batch can take up to 24 hours. The batch poller must also resolve expired batches, because a `waiting` job never times out by itself.

## 5. Database schema

PostgreSQL 15 or later; tested on 16. Full DDL: [`db/schema.sql`](../../db/schema.sql).

```mermaid
erDiagram
  documents ||--o{ document_texts : "parsed as"
  documents ||--o{ jobs : ""
  runs ||--o{ jobs : ""
  jobs ||--o{ chunks : ""
  document_texts ||--o{ chunks : ""
  jobs ||--o{ model_calls : ""
  jobs ||--o{ extractions : "one per attempt"
  extractions ||--o{ findings : ""
  jobs ||--o{ dead_letters : ""
  documents ||--o| answer_keys : "evals schema"
  runs ||--o{ scores : "evals schema"
```

### Schema `pipeline`

| Table | One row per | Important columns and constraints |
|---|---|---|
| `documents` | Label version | Unique `(source, source_id, version)`; `sha256`; `storage_uri`. File bytes live outside the database |
| `document_texts` | Document × parser version | `content`, `drawn_boxes`. Cannot be updated, because quote offsets point into it |
| `runs` | Configuration | Model, effort, prompt hash, schema hash, ruleset, parser, git commit, `max_attempts`, `budget_usd` |
| `jobs` | Run × document | `state`, `attempt`, lease, `available_at`, `batch_id`. Unique `(run_id, document_id)` |
| `chunks` | One request: which question it asks and which parts of the text it holds | `question`, `spans`, `ordinal` |
| `model_calls` | API response, failures included | Tokens by type, cost, latency, `stop_reason`, `request_id`, raw output. Append-only |
| `extractions` | Job attempt | `payload` (JSONB), `verdict`, `ruleset_version`. Frozen once accepted |
| `findings` | Failed rule | `rule`, `severity`, `path`, `message`. Append-only |
| `dead_letters` | Dead-lettering | See section 6 |

### Schema `evals`

| Table | One row per | Notes |
|---|---|---|
| `answer_keys` | Document | `gold`, `split` (dev or test), `stratum`, `xml_sha256` |
| `scores` | Scoring of a run | Full result JSON and the scorer's git commit |

### Views

| View | Purpose |
|---|---|
| `released_extractions` | The only relation consumers should read. `provenance` is `verified` or `human_corrected`. `missing` and `notice` say when a record has no doses |
| `run_reconciliation` | Total, accepted, accepted without doses, dead-lettered, in flight, and cost against budget |

### Enforced by the database

| Rule | How | Error |
|---|---|---|
| Accepted jobs have a clean, verified extraction | Deferred constraint trigger | `LP003` |
| A release without doses is blocked on nothing but doses, and has a dead letter asking for them | Same trigger | `LP003` |
| Dead-lettered jobs have a dead letter | Same trigger | `LP003` |
| Only the current claim holder can finish a job | `owned_job` | `LP001` |
| Accepted results and evidence cannot be rewritten | Triggers | `LP004` |
| At most one open dead letter per job | Partial unique index | `23505` |
| A resolution has a name and a reason | Check constraint | `23514` |

### Roles

| Role | Can | Cannot |
|---|---|---|
| `labelproof_worker` | Insert evidence; move jobs through the functions | Read `evals`, update `jobs` directly, resolve dead letters |
| `labelproof_scorer` | Read `pipeline` and `evals`; insert scores | Change pipeline data |
| Schema owner | Everything, including resolving dead letters | |

A database superuser or the schema owner can still disable triggers. These controls stop mistakes and buggy code, not a hostile administrator.

## 6. Dead-letter queue

A dead letter is a decision waiting for a person, not an error log. It holds the reason, the attempt, the
extraction with its findings when there is one, and a `detail` object.

### Reasons and handling

| Reason | Cause | Automatic retry | Usual resolution |
|---|---|---|---|
| `fetch_failed` | Download error | Yes | Requeue |
| `parse_failed` | Unreadable or empty PDF | No | Fix the parser, requeue |
| `input_too_large` | A single table exceeds the chunk limit | No | Special handling or discard |
| `rate_limited` | HTTP 429 after SDK retries | Yes | Lower concurrency, requeue |
| `api_error` | 5xx, timeout, connection | Yes. A timeout only once | Requeue |
| `refusal` | Model declined | No | Review the text; correct by hand |
| `output_truncated` | `stop_reason: max_tokens` | No | Raise the limit or chunk, requeue |
| `schema_invalid` | `schema_enforcement_failed`, or fails validation | Yes, once | Check the schema allows "not stated" |
| `batch_expired` | Batch passed 24 hours | Yes | Requeue |
| `guardrail_block` | A rule failed | **No** | Review the findings |
| `doses_withheld` | Only doses failed. The rest is already released, marked as missing its doses | **No** | Read the doses from the PDF and correct |
| `attempts_exhausted` | Worker crashed on every attempt | Already retried | Investigate the document |
| `budget_exceeded` | Run reached its budget | No | Approve budget, requeue |

**Guardrail failures are never retried automatically.** Re-sampling until something passes selects for output that fools the
checks. It would lower the dead-letter rate while raising the silent error rate.

Retry delay is 30 s, doubling to at most 1 h, plus up to 20% jitter, until `runs.max_attempts`.

### Resolution

| Status | Effect |
|---|---|
| `requeued` | One more attempt. A further failure opens a new dead letter, so history is kept. A record released without doses is taken back until the new attempt ends |
| `corrected` | The reviewer's payload is released, labelled `human_corrected` |
| `discarded` | Not released. Still counted in reconciliation. For `doses_withheld`, the record stays released without doses and keeps its notice |

A corrected payload is **not** re-verified by the database. `labelproof letters correct` runs `verify` first and refuses a payload that fails.

### A record without its doses

The notice travels with the record, so a copy of the JSON alone still carries it. `null` means missing; an empty list means the dosage section prints no amount with a unit.

```json
{"products": [...], "doses": null, "missing": {"doses": "DOSES MISSING. The doses on this label could not be verified and were left out. Do not read this record as complete: look up the doses in the label itself."}}
```

The dose the model read is not in the released record. It stays in `extractions` as evidence for the reviewer.

### Useful queries

```sql
-- What needs attention, largest group first
SELECT reason, count(*), min(created_at) AS oldest
FROM pipeline.dead_letters WHERE status = 'open' GROUP BY reason ORDER BY count(*) DESC;

-- Which rules block most, for one run
SELECT f.rule, count(DISTINCT e.job_id) AS documents
FROM pipeline.findings f JOIN pipeline.extractions e ON e.id = f.extraction_id
JOIN pipeline.jobs j ON j.id = e.job_id
WHERE j.run_id = 1 AND f.severity = 'block' GROUP BY f.rule ORDER BY documents DESC;

-- Is the run finished, and did anything go missing?
SELECT * FROM pipeline.run_reconciliation WHERE run_id = 1;
```

## 7. Failure modes

| Failure | What happens |
|---|---|
| Worker dies mid-call | Lease expires and the job is retried. The call's cost is lost from `model_calls` if it died before writing |
| Worker finishes after losing its lease | Refused, `LP001` |
| Output cut off but still valid JSON | ENV-01 blocks on the stop reason |
| Chunker drops text | ENV-03 blocks |
| Model server dies | The run stops with a message. The label in progress loses one attempt; the rest stay queued |
| Rate limits | SDK retries, then job backoff, then dead letter |
| A bad prompt blocks everything | Dead-letter rate spikes. The worker stops the run when over 50% of its first 50 finished jobs were dead-lettered |
| A rule is found to be wrong | Fix it, bump the version, run again. Accepted results stay as they were |

## 8. What to watch

Dead-letter rate by reason; findings per rule; accept rate per stratum; p95 latency; cost against budget; oldest
open dead letter; age of the oldest `waiting` job. A *falling* dead-letter rate after a prompt change needs
checking as well: it can mean the output got better at passing, not better.
