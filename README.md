# labelproof

labelproof is a data pipeline that turns FDA drug labels, published as long PDFs, into structured records that software can use. Each record
lists the label's products, strengths, drug codes (NDCs), doses, boxed warning and contraindications.

An AI model reads the label and must quote the exact words behind every value it reports. Ordinary code, with no AI involved, then checks each
quote, number, unit and drug code against the label. Records that pass are released. Records that fail go to a review queue (the dead-letter
queue) with the rule that stopped them.

It is built for work where a wrong value that looks right does real harm, such as `mg` in place of `mcg`. The project also measures how often
that still happens, by scoring its output against the structured data the FDA labels are published with.

**Status:** The pipeline works from PDF to released record, and the main benchmark is done. **It missed its targets.** A larger free model was slower and showed no gain in safety on 50 labels. The small free local
model read 150 test labels chosen in advance:

| Outcome | Labels |
|---|---|
| Released in full | 63 (42%; the target is 80%) |
| Released without doses, marked **DOSES MISSING** | 25 |
| Held back for review | 62 |
| **Released with a wrong value** | **6 of the 88 released** (6.8%; the target is under 1%) |
| Released with something missing | 12 of the 88 released (13.6%; the target is 2%) |

The errors led to new rules, and a stress test then put 2,100 labels through the system without losing one. On 40 more unseen labels the model released 17, one of them scored wrong.

Read by hand, five of the six are real errors, and one matches the label. See [the results](docs/RESULTS.md), [what they can support](docs/LIMITATIONS.md),
[the plan](docs/PLAN.md), or [run it yourself](docs/RUN-LOCAL.md).

The benchmark is stored in `benchmark/`, because DailyMed changes daily and a new download gives different labels. Unpack it with
`mkdir -p data/dev data/test && gunzip -c benchmark/dev.jsonl.gz > data/dev/pdf-cases.jsonl && gunzip -c benchmark/test.jsonl.gz > data/test/cases.jsonl`.

```bash
uv sync
uv run pytest -q
uv run python evals/fault_injection.py --cases data/dev/pdf-cases.jsonl --oracle-out data/dev/oracle.jsonl
uv run python evals/score.py --cases data/dev/pdf-cases.jsonl --run oracle=data/dev/oracle.jsonl
```

**To make a new sample instead** (about 20 minutes, needs `pdftotext`):

```bash
uv run python -m labelproof.dailymed index    # list every prescription label
uv run python -m labelproof.dailymed sample   # choose and download 550
uv run python -m labelproof.dailymed build    # write the cases
```

This replaces the stored labels and the lists in `manifests/`, so results after it cannot be compared with the published ones. To undo it, run
`git checkout manifests` and unpack `benchmark/` again.

**A paid API key is optional.** Everything here runs without one. It would let you test Claude models instead of small local ones: [what it adds and costs](docs/architecture/SYSTEM.md#using-a-paid-api-key-optional).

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
| [RESULTS](docs/RESULTS.md) | How well it did on the benchmark, and what went wrong |
| [Postmortems](docs/postmortems/README.md) | Five failures: what happened, why, and before and after |
| [LIMITATIONS](docs/LIMITATIONS.md) | What the results can and cannot support |
| [FUTURE-RESEARCH](docs/FUTURE-RESEARCH.md) | Untested ideas for better quality, with free and paid kept apart |

For research and engineering demonstration. Not for clinical use.
