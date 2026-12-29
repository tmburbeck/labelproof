# ADR-001: `pdfplumber` for text; Docling for tables, tested and not connected

**Status:** accepted 2026-12-28, changed 2026-12-29. Docling reads tables best, but adding its tables did not help the model (step 2.4, below), so it is not connected.

## Decision

- **`pdfplumber` 0.11.11 provides the source text.** Every quote is checked against it.
- **Docling 2.159.2 is the choice if table structure is ever needed**, as an addition for the model to read. It is not connected today. Quotes would
  never be checked against it, so a number it gets wrong would be blocked unless the same amount also appears in the source text.
- **Warning boxes are found from the lines drawn on the page** (`boxes.py`), which no text shows.

No single parser was good at both jobs, but on labels only the text job has been shown to matter.

## Evidence: tables

100 tables from 63 two-column PubMed Central papers (CC0 and CC BY), scored against the publisher's XML. *Association* is the share of numbers that
keep their own row label and column header. It matters most: the right dose under the wrong header is a wrong fact.

| Parser | Cell F1 | Association (95% CI) | Row integrity | Seconds per page |
|---|---|---|---|---|
| **Docling** | 0.904 | **0.788** (0.712-0.857) | 0.834 | 2.12 |
| Marker, OCR | 0.892 | 0.768 (0.686-0.842) | 0.824 | 0.69 |
| Marker, text only | 0.484 | 0.284 (0.191-0.383) | 0.390 | 0.22 |
| `pdftotext -layout` | 0.525 | 0.276 (0.201-0.355) | 0.759 | 0.01 |
| `pdfplumber`, text strategy | 0.149 | 0.077 (0.045-0.112) | 0.201 | 0.31 |
| `pdfplumber`, line strategy | 0.099 | 0.070 (0.010-0.140) | 0.075 | 0.25 |

Docling and Marker OCR are tied: the difference is 0.021 (95% CI -0.025 to 0.069). Both beat splitting text on spaces by about 0.5.

**Tiebreak: can it change a number?** Marker OCR reads the page image. Where a cell could be lined up by row and column, it turned `1990` into `990`
once in 2,138 cells (PMC9012531, Table 2). Docling misread none in 2,293; in one table it glued neighbouring text onto two values.
One misread is weak evidence on rates, but reading digits from an image can fail this way and copying them from the file cannot.

## Evidence: drug labels

Eight dev labels, six with damaged spacing. "Quantities" are the amounts in the label's XML that can still be found.

| Parser | Quantities kept | Damaged spacing | Seconds per label |
|---|---|---|---|
| `pdftotext` | 402 of 404 | `10 0 0 0 0` for 100000 | 0.1 |
| **`pdfplumber`** | **402 of 404** | Repaired | 1.4 |
| Docling | 388 of 404 | Mostly repaired | 30 |
| Marker, OCR | 383 of 404 | Mostly repaired | 6 |

With all 50 dev labels, a perfect answer is accepted on 46 with `pdfplumber` and 45 with `pdftotext`. No other field got worse.

## Evidence: effect on what the model extracts (step 2.4)

Same 50 development labels, model, prompt and rules (1.12.0). Only the text given to the model changes. Scored with scorer 2; doses are not scored.

| | `pdfplumber` | `pdftotext` |
|---|---|---|
| Accepted / without doses / held back | 15 / 13 / 22 | 16 / 10 / 24 |
| Released and wrong | 0 of 28 | **2 of 26** |
| Released and unsettled | 3 | 3 |
| F1: strength / NDC | 0.727 / 0.905 | 0.775 / 0.875 |
| F1: labeler / boxed warning | 0.959 / 1.000 | 0.842 / 0.875 |
| Contraindications recall | 93.6% | 91.3% |
| Median time per label | 118 s | 131 s |

Both wrong records have a wrong company name. One copied damaged spacing (`Phys icians`), which `pdfplumber` repairs. The other named the
manufacturer instead of the repackager. The label names both, so that one may be chance rather than the parser.

Docling found a usable table in the sections the model reads on only **15 of the 50** labels. Its tables were added to the `pdfplumber` text of those 15:

| | `pdfplumber` alone | With Docling tables |
|---|---|---|
| Accepted / without doses / held back | 2 / 6 / 7 | 3 / 4 / 8 |
| Released and wrong | 0 of 8 | 0 of 7 |
| F1: strength / NDC | 0.704 / 0.982 | 0.623 / 0.982 |
| Median time per label | 141 s | 169 s, plus about 30 s to parse |

Two labels moved up to a full release, but one of them (ceftriaxone) left out the adult limit of 4 grams a day. One label (Veltassa) gained a missing
product code and was then held back by another rule.

**Conclusion.** `pdfplumber` stays. Docling is not worth its time and 6 GB here. The samples are small, one run each, and most differences could be
chance: this shows no visible benefit, not proof of harm.

## Trade-offs

- Not connecting Docling means the model sees tables as plain lines of text. If it were connected, there would be two parsers to pin. Docling needs about 6 GB of packages in this setup, plus its model files.
- Docling at 30 seconds a label means about 4 hours for 500 and 17 for 2,000 on this 4-core machine. Results are stored, so it runs once.
- A number may be right in the source text and placed under the wrong header by Docling. No rule catches that: about 1 number in 5 in these
  journal tables did not keep both its headings, or could not be matched to them. Plan item 4.3 (tables) has to address it.
- `pdfplumber` reads straight across two-column pages. DailyMed PDFs are single-column; journal papers would need another source text.

## Licences

`pdfplumber` MIT. Docling MIT, its models Apache-2.0 and CDLA-Permissive-2.0. Marker's code is Apache-2.0, but its model weights are free only for
research, personal use and companies under $5M in funding or revenue. Docling has no such limit, another reason to prefer it.

## Limits of this evidence

- Journal tables stand in for label tables, whose XML has no independent table truth.
- Header matching is strict, so all scores are lower bounds: `P-value*` against `P-valuea` counts as a miss for every parser.
- 10 of the 100 truth tables were checked by eye against the PDF. All 10 matched.
- Timings are from one 4-core machine with no graphics card, one parser at a time.

**Rebuild the numbers:** `mkdir -p runs/parsers && for f in evals/results/parsers/*.gz; do gunzip -c $f > runs/parsers/$(basename ${f%.gz}); done && uv run python evals/parsers.py score`, then `uv run python evals/parser_checks.py labels` and `digits`

**Rebuild step 2.4:** `mkdir -p runs/effect && for f in evals/results/parser_effect/*.gz; do gunzip -c $f > runs/effect/$(basename ${f%.gz}); done`, then
`uv run python evals/score.py --cases runs/effect/CASES.jsonl --run NAME=runs/effect/RUN.jsonl` with these pairs: `cases-fresh-2` and `run-fresh2-v7`;
`cases-effect-pdftotext` and `run-effect-pdftotext`; `cases-docling15-plain-text` with `run-docling15-baseline` and with `run-effect-docling`.

**Revisit when** a larger model can use tables better, or a faster parser matches Docling without reading digits from images.
