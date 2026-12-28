# Commands
- Install: `uv sync`
- All tests (about 5 s): `uv run pytest -q`; one file: `uv run pytest -q tests/test_units.py`
- Lint: `uv run ruff check .`
- Guardrail fault injection: `uv run python evals/fault_injection.py --cases data/dev/pdf-cases.jsonl` (exits 1 if any correct record is blocked; 4 of 50 is the current baseline)

# Conventions
- Budget is $0. Never call a paid API or set up billing. Ask before any `claude -p` run: it uses the owner's plan limits.
- `docs/PLAN.md` is the source of truth for scope. Tick an item only when its tests in `docs/QA.md` pass, and record the evidence there.
- Every bug found gets a row in `docs/BUGLOG.md` and a regression test.
- Numbers from documents are strings or `Decimal`. Never `float`.
- Never write a benchmark result, incident or postmortem that did not come from a run you can cite.

# Gotchas
- `data/` is not in git. Text built from SPL XML (`text_source: spl-narrative`) is a development stand-in, not a PDF benchmark.
- `data/test/` is the held-out split. Never read it or tune against it; score it with `evals/score.py` only.
- Schema tests start their own PostgreSQL and skip if the server binaries are missing. A skip is not a pass.
