# ADR-001: Two parsers, one for text and one for tables

**Status:** accepted 2026-12-28. Step 2.4, which compares model output with each parser, may still change it.

## Decision

- **`pdfplumber` 0.11.11 provides the source text.** Every quote is checked against it.
- **Docling 2.159.2 provides table structure**, as an addition for the model to read. Quotes are never checked against it, so a number
  Docling gets wrong is blocked unless the same amount also appears in the source text.
- **Warning boxes are found from the lines drawn on the page** (`boxes.py`), which no text shows.

No single parser was good at both jobs.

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

## Trade-offs

- Two parsers to run and pin. Docling needs about 6 GB of packages in this setup, plus its model files.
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

**Revisit when** 2.4 disagrees with this ranking, or a faster parser matches Docling without reading digits from images.
