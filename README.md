# labelproof

labelproof is a data pipeline that turns FDA drug labels, published as long PDFs, into structured records that software can use. Each record
lists the label's products, strengths, drug codes (NDCs), doses, boxed warning and contraindications.

An AI model reads the label and must quote the exact words behind every value it reports. Ordinary code, with no AI involved, then checks each
quote, number, unit and drug code against the label. Records that pass are released. Records that fail go to a review queue (the dead-letter
queue) with the rule that stopped them.

It is built for work where a wrong value that looks right does real harm, such as `mg` in place of `mcg`. The project also measures how often
that still happens, by scoring its output against the structured data the FDA labels are published with.

**Status:** The pipeline works from PDF to released record (Phases 0 to 4). A comparison of PDF readers is under way, and the main benchmark
comes next. In the latest trial, a free local model read 50 labels nobody had tuned on:

| Outcome | Labels |
|---|---|
| Released in full | 15 (the target is 80%, or 40) |
| Released without doses, marked **DOSES MISSING** | 13 |
| Held back for review | 22 |

Of the 28 released, the scorer found none wrong and could not settle 3. That scorer was corrected after this trial; the original one called 7
wrong. [LIMITATIONS](docs/LIMITATIONS.md) explains why. See also [the plan](docs/PLAN.md), or [run it yourself](docs/RUN-LOCAL.md).

The benchmark is stored in `benchmark/`, because DailyMed changes daily and a new download gives different labels. Unpack it with
`mkdir -p data/dev data/test && gunzip -c benchmark/dev.jsonl.gz > data/dev/pdf-cases.jsonl && gunzip -c benchmark/test.jsonl.gz > data/test/cases.jsonl`.

```bash
uv sync
uv run pytest -q
uv run python -m labelproof.dailymed index    # list every prescription label
uv run python -m labelproof.dailymed sample   # choose and download 550; about 5 minutes, needs pdftotext
uv run python -m labelproof.dailymed build    # write the cases
uv run python evals/fault_injection.py --cases data/dev/pdf-cases.jsonl --oracle-out data/dev/oracle.jsonl
uv run python evals/score.py --cases data/dev/pdf-cases.jsonl --run oracle=data/dev/oracle.jsonl
```

| Document | Answers |
|---|---|
| [PROBLEM-AND-PURPOSE](docs/PROBLEM-AND-PURPOSE.md) | What problem this tackles, and what the project is for |
| [PLAN](docs/PLAN.md) | What gets built, in what order, and what "done" means |
| [SYSTEM](docs/architecture/SYSTEM.md) | How it works: pipeline, database schema, dead-letter queue |
| [ADR-001](docs/architecture/ADR-001-pdf-parsing.md) | Which PDF parsers, with benchmark results |
| [DECISIONS](docs/architecture/DECISIONS.md) | Why it is built this way, and what each choice costs |
| [GUARDRAILS-SPEC](docs/architecture/GUARDRAILS-SPEC.md) | Every validation rule and how runs are scored |
| [QA](docs/QA.md) | The test for each plan item, with recorded results |
| [RUN-LOCAL](docs/RUN-LOCAL.md) | How to run it on your own computer for free |
| [BUGLOG](docs/BUGLOG.md) | Each bug found and its fix |
| [LIMITATIONS](docs/LIMITATIONS.md) | What the results can and cannot support |
| [FUTURE-RESEARCH](docs/FUTURE-RESEARCH.md) | Untested ideas for better quality, with free and paid kept apart |

For research and engineering demonstration. Not for clinical use.
