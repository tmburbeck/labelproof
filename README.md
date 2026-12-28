# labelproof

Extracts structured data from FDA drug labels and refuses to release anything it cannot verify.
A model proposes, with a verbatim quote for every claim. Deterministic code checks each claim against
the source. Whatever fails goes to a dead-letter queue with the rule that stopped it.

**Status:** Phases 0 and 1 are complete, and Phase 2 except for a step that needs the model: guardrails, scorer, database schema, and a benchmark of 550 real labels. The model has not
been called yet and there are no accuracy results. See [the plan](docs/PLAN.md).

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
| [PLAN](docs/PLAN.md) | What gets built, in what order, and what "done" means |
| [SYSTEM](docs/architecture/SYSTEM.md) | How it works: pipeline, database schema, dead-letter queue |
| [ADR-001](docs/architecture/ADR-001-pdf-parsing.md) | Which PDF parsers, with benchmark results |
| [DECISIONS](docs/architecture/DECISIONS.md) | Why it is built this way, and what each choice costs |
| [GUARDRAILS-SPEC](docs/architecture/GUARDRAILS-SPEC.md) | Every validation rule and how runs are scored |
| [QA](docs/QA.md) | The test for each plan item, with recorded results |
| [BUGLOG](docs/BUGLOG.md) | Each bug found and its fix |

For research and engineering demonstration. Not for clinical use.
