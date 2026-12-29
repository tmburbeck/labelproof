# labelproof

Extracts structured data from FDA drug labels and refuses to release anything it cannot verify.
A model proposes, with a verbatim quote for every claim. Deterministic code checks each claim against
the source. Whatever fails goes to a dead-letter queue with the rule that stopped it.

**Status:** Phases 0 and 1 are complete. Phase 2 lacks one step that needs model results. Phase 3 is complete. Phase 4 is under way: on 50 labels
nobody had tuned on, a free local model had 20 accepted (the target is 80%). Of those 20, one held a real wrong value, which a new rule now blocks.
A record whose doses alone fail is released without them and says **DOSES MISSING**; it is never counted as fully accepted. See [the plan](docs/PLAN.md), or [run it yourself](docs/RUN-LOCAL.md).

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
