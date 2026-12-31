# labelproof

labelproof is a data pipeline that turns FDA drug labels, published as long PDFs, into structured records that software can use. Each record
lists the label's products, strengths, drug codes (NDCs), doses, boxed warning and contraindications.

An AI model reads the label and must quote the exact words behind every value it reports. Ordinary code, with no AI involved, then checks each
quote, number, unit and drug code against the label. Records that pass are released. Records that fail go to a review queue (the dead-letter
queue) with the rule that stopped them.

```mermaid
flowchart TD
  PDF["FDA label (PDF)"] --> TEXT["Read the text"]
  TEXT --> AI["AI model finds each value and quotes the words behind it"]
  AI --> CHECK{"Rules check every quote, number, unit and code (no AI)"}
  CHECK -->|"everything passes"| FULL["Released in full"]
  CHECK -->|"only the doses fail"| PART["Released without doses, marked DOSES MISSING"]
  CHECK -->|"anything else fails"| HELD["Held back, with the rule that stopped it"]
  TEXT -->|"cannot be read"| HELD
  HELD --> PERSON["A person corrects it"]
  PERSON -->|"checked again"| CHECK
```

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

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/outcomes-dark.svg">
  <img src="docs/images/outcomes-light.svg" alt="Stacked bars of what happened to each label. Main benchmark: 42% released in full, 16.7% released without doses, 41.3% held back. The target was 80% released in full. The other runs released between 27.5% and 38% in full.">
</picture>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/wrong-values-dark.svg">
  <img src="docs/images/wrong-values-light.svg" alt="Rate of released records scored wrong, with 95% intervals. 6 of 88, 1 of 29, 2 of 27 and 1 of 17. No interval lies fully below the 1% target.">
</picture>

The runs used different labels, except the middle two, so a higher or lower dot does not show that one is better.

The errors led to new rules, and a stress test then put 2,100 labels through the system without losing one. On 40 more unseen labels the model released 17, one of them scored wrong.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/planted-errors-dark.svg">
  <img src="docs/images/planted-errors-light.svg" alt="Share of planted errors caught by the old and new rules. Twelve kinds: 100% and 100%. A product left out: 97% and 97%. Wrong company: 4% and 100%. Real quote with the wrong fact: 59% and 62%. One strength left out: 0% and 0%.">
</picture>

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
