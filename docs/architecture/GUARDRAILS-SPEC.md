# Guardrails and scoring specification

Ruleset 1.7.0. Code: `src/labelproof/guardrails.py`, `src/labelproof/repair.py`, `src/labelproof/scoring.py`.

## What this layer proves

A passing record means every value is **in the document, attached to that unit, in those words**.
It does not mean the value is the *right* one. A model that quotes the maximum daily dose as the tablet
strength passes every rule here. Section 5 measures that gap.

Rules use no model, network, clock or randomness, so any verdict can be reproduced from the stored text.

## 1. Verdicts

| Verdict | When | Effect |
|---|---|---|
| `accepted` | No findings | Released |
| `accepted_with_warnings` | Only `warn` findings | Released with the warnings attached |
| `dead_letter` | Any `block` finding | The whole document is withheld |

The model is never asked how confident it is. "Low confidence" means a named rule failed.

## 2. Rules

### Envelope
| Rule | Severity | Fails when |
|---|---|---|
| ENV-01 | block | Stop reason is not `end_turn` (`max_tokens`, `refusal`, `schema_enforcement_failed`, and so on), even if the JSON parses |
| ENV-02 | block | Output is not valid JSON, or does not match the schema. Unknown keys fail |
| ENV-03 | block | A section that a question needs was not sent in full. Which sections those are: `src/labelproof/sections.py` |
| ENV-04 | block | Two parts of a split label gave different labelers, or put one NDC on two products |

### Citations
| Rule | Severity | Fails when |
|---|---|---|
| CIT-01 | block | The quote is not in the source |
| CIT-02 | block | The quote starts or ends inside a number or word: `5 mg` taken from `2.5 mg` |
| CIT-03 | block | The value's words are not in its quote, or an ingredient is not named in the document |
| CIT-04 | warn | The quote for a name, company, dosage form or route differs from the source only in capital letters |

**Matching.** One full stop after the last word of a quote is ignored, because models add it to `None`. Try the exact text, then compare after undoing extraction typography: whitespace runs, soft
hyphens, zero-width characters, ligatures, curly quotes, dash variants, and hyphens between letters.
Digits, decimal points and units are never altered. Unicode NFKC is prohibited because it turns `10⁹` into `109`.
Offsets are computed by code, never taken from the model.

### Numbers
| Rule | Severity | Fails when |
|---|---|---|
| NUM-01 | block | Not a positive number. `1,000`, `.5` and `2-1/2` parse; `1,00` and `1e3` do not |
| NUM-02 | block | The number, with a unit, is not in the quote |
| NUM-03 | block | A dose range runs high to low |
| NUM-04 | block | A "dose" is a body weight (`40 kg`) or a kidney test result (`creatinine clearance 70 mL/min`) |

### Strengths
| Rule | Severity | Fails when |
|---|---|---|
| STR-01 | block | The label goes on to say the amount is "equivalent to" another one: `5.631 g fosfomycin tromethamine (equivalent to 3 g fosfomycin)`. The first number is the weight of the salt |
| STR-02 | block | Dosage Forms, How Supplied and the package label print strengths, and this is not one of them, after conversion |

Both catch a number that is really on the label but is the wrong fact. STR-02 ignores amounts per kg (doses) and grams beside a strength
in mg (tube sizes). It says nothing when those sections print no strength.

### Units
| Rule | Severity | Fails when |
|---|---|---|
| UNIT-01 | block | Unknown unit, or one that cannot express a strength (`mL`) |
| UNIT-02 | block | The quote attaches a different unit to that number. **The mg/mcg check** |
| UNIT-03 | block | The denominator differs: `mg/kg` against `mg/kg/day`, or `/mL` dropped |
| UNIT-04 | warn | The same number appears elsewhere with another unit of the same kind |
| UNIT-05 | warn | Error-prone notation in the source: `1.0 mg`, `.5 mg`, `µg`, `U`, `IU` |
| UNIT-06 | warn | The source equates two amounts that differ by a power of ten: `0.5 mg (50 mcg)` |

**Conversion.** Exact `Decimal` arithmetic within one dimension only: mass, volume, equivalents, amount,
activity, percent. `units → mg` is refused because it depends on the drug. Values are recorded **as printed**: if the
quote says `500 mcg`, the answer `0.5 mg` blocks under NUM-02. Code converts afterwards.

**Daily amounts.** `40 mg daily`, `40 mg once a day` and `9 mg total daily dose` support 40 or 9 mg/day. `40 mg twice daily` does not: that is 80 mg/day.

**Lists.** In `1, 2 and 5 mg`, every number takes the unit. `500 mg in 100 mL` may be a 500 mg *dose*, but as a
*strength* it must keep its denominator.

**Denominators away from the number.** `Each mL contains digoxin 5 mg` and `5 mg digoxin per mL` both mean 5 mg/mL. A quote is read where it
stands in the label, so a quote that stops just short of its denominator does not hide it. If a bare `5 mg` stands in several
places and one of them is a concentration, it cannot support a plain 5 mg strength; a longer quote can.

UNIT-05 follows the [Joint Commission "Do Not Use" list](https://www.jointcommission.org/facts_about_do_not_use_list/)
(`U`, `IU`, trailing zero, missing leading zero) and the
[ISMP list](https://online.ecri.org/hubfs/ISMP/Resources/ISMP_ErrorProneAbbreviation_List.pdf). They warn rather
than block because the defect is in the label, not the extraction.

### Identifiers
| Rule | Severity | Fails when |
|---|---|---|
| NDC-01 | block | Segments are not 4-4-2, 5-3-2, 5-4-1, 5-4-2 or 6-4-2 (or the product-only form), or there are no dashes |

NDCs are compared as 6-4-2. FDA requires that format from
[7 March 2033](https://www.federalregister.gov/documents/2026/03/05/2026-04368/revising-the-national-drug-code-format-and-drug-label-barcode-requirements),
converting existing codes by adding leading zeros. NDC-01 checks form only; CIT-03 catches wrong digits.

### Coverage: catching what is missing
| Rule | Severity | Fails when |
|---|---|---|
| COV-01 | block | The source has a boxed warning or contraindications section, or the page has a drawn warning box, and nothing was extracted |
| COV-02 | block below 80%, warn below 95% | Quotes cover too little of the contraindications section. References such as `[see Warnings (5.7)]` are not counted |
| COV-03 | block | No product, or a product without an active ingredient |
| COV-04 | block | How Supplied or the package label lists an NDC product code that was not extracted |

Citation rules cannot see omissions, because a missing item has no quote to check. COV rules exist for that.

### Repairs
Before the check, `repair.py` finishes two things the model often leaves out, using only what the label prints. Each repair is stored as a
warning, the model's own answer stays in `pipeline.model_calls`, and the repaired record goes through every rule above.

| Rule | Severity | What was changed |
|---|---|---|
| FIX-01 | warn | A denominator was added, because the quote prints exactly one for that number: `5 mg/kg` |
| FIX-02 | warn | The model gave no boxed warning, so it was taken from the box drawn on the page |

## 3. Adding or changing a rule

Update this table, bump `RULESET_VERSION`, add a test that fails without the change, and run fault injection before and after.

## 4. Scoring

`evals/score.py` compares runs with the answer key and answers two separate questions.

**How good is the extractor?** Precision, recall and F1 per field over *all* documents.

| Item status | Meaning | Precision | Recall |
|---|---|---|---|
| correct | Same quantity after conversion: `0.05 mg` = `50 ug` | + | + |
| missing | In the key and in the text, not extracted | | − |
| unit_error | Same digits with another unit, or off by exactly 1,000 or 1,000,000 | − | − |
| value_error | Right ingredient, wrong amount | − | − |
| spurious_ungrounded | In neither key nor document: a hallucination | − | |
| spurious_grounded | Not in the key, but the document says it | reported apart | |
| unanswerable | In the key, but not in the text supplied | excluded | excluded |

**What gets past verification?** Counted over *accepted* documents only.

| Measure | Definition |
|---|---|
| Silent wrong rate | Accepted documents with a unit error, value error or hallucination |
| Silent omission rate | Accepted documents missing an answerable item, or with contraindications recall under 90% |
| Caught / false alarms | Dead-lettered documents with, and without, a real error |

A document with no output stays in the denominator. Field intervals resample whole documents (fixed seed);
document rates use Wilson intervals.

### Matching is lenient in these places
- An ingredient matches the salt, active moiety or reference name, because the key may use any of them.
- Dosage form and route match on shared words: the key says `TABLET, FILM COATED`, labels say "tablets".
- The labeler matches when one name's significant words contain the other's.
- A percentage matches its definition: 1% is 10 mg/g by weight or 10 mg/mL by volume. Scoring only; the guardrails still need the unit as printed.
- The boxed warning is scored as present or absent.

### Gates (`evals/gates.json`)

| Gate | Limit |
|---|---|
| Silent wrong rate, **upper 95% bound** | 1% |
| Silent omission rate | 2% |
| Accept rate | at least 80% |
| Documents with no output | 0 |
| F1: strength / NDC / boxed warning | 0.98 / 0.97 / 0.99 |
| F1 drop against baseline | 0.01 |

The upper bound makes sample size matter. With 500 accepted documents and no silent errors the bound is
0.76%; with one it is 1.1% and the gate fails. Small samples cannot pass, by design. These limits are
starting positions, to be confirmed after the dev run and **before** the test split is scored.

## 5. Measured results

Fault injection, 2026-12-28, ruleset 1.5.0 (1.6.0 only turns some CIT-01 findings on names into CIT-04 warnings), on `pdfplumber` text of 550 official DailyMed PDFs. Each fault corrupts one thing in an
otherwise correct record. Cells show caught / applied. No model was involved.

| Fault | Dev, 50 labels | Test, 500 labels | Main rule |
|---|---|---|---|
| Unit swapped, mg and mcg | 42 / 42 | 378 / 378 | UNIT-02 |
| Unit swapped in value and quote | 42 / 42 | 372 / 372 | CIT-01 |
| Tenfold error | 46 / 46 | 427 / 427 | NUM-02 |
| Fabricated quote | 47 / 47 | 431 / 431 | CIT-01 |
| Number cut out of a longer one | 45 / 45 | 425 / 425 | CIT-02 |
| Denominator dropped | 31 / 31 | 273 / 273 | UNIT-03 |
| NDC digits transposed | 42 / 42 | 391 / 391 | CIT-03 |
| Contraindications missing | 46 / 46 | 409 / 409 | COV-01 |
| Contraindications truncated | 24 / 24 | 208 / 208 | COV-02 |
| Boxed warning missing | 16 / 16 | 131 / 131 | COV-01 |
| Output cut off | 47 / 47 | 431 / 431 | ENV-01, ENV-02 |
| **Wrong fact, real quote** | 10 / 46 | 69 / 411 | UNIT-03, by luck |
| **A product left out** | 0 / 9 | 0 / 92 | none |

**Correct records wrongly blocked:** 3 of 50 dev, 69 of 500 test. Under ruleset 1.0.0 these were 13 and 130. Most are COV-03: the
strength is not in the text in a comparable form, such as nitrogen gas. On the test split 16 are UNIT-03: the stand-in quotes a bare
`5 mg` that means different things in different places. All go to a person, which is the intended result.

**How far to trust this.** The same author wrote the rules and the faults, so this shows the rules do what they say, not how a real
model fails. Rules were changed after looking at dev labels only; for the test split, only totals were viewed.
UNIT-03 in ruleset 1.5.0 took four tries, and the test totals were seen after each, so for that rule the test split is no longer untouched.

### First real model run

Run `dev-v6-50`, finished 2026-12-29: Qwen3.5 4B, prompt v6, ruleset 1.6.0, all 50 development labels.

| Measure | Result | Gate |
|---|---|---|
| Silent wrong | 0 of 8 accepted; **upper 95% bound 32.4%** | 1%: not met |
| Silent omission | 0 of 8 | 2% |
| Accept rate | **16%** | 80%: not met |
| No output | 4 of 50 (3 too long, 1 timeout) | 0: not met |
| F1: strength / NDC / boxed warning | 0.715 / 0.879 / 0.812 | 0.98 / 0.97 / 0.99: not met |
| F1: labeler / dosage form / route | 0.938 / 0.947 / 0.971 | none |
| Contraindications recall | 81.5% | none |
| Time per label, median / 95th percentile | 407 s / 1,409 s | none |

These labels were used for development, so this is not a benchmark result.

**Blocks were mostly right.** Of 42 dead letters, 30 had an error the scorer sees. The other 12 were read by hand, by the author of the rules: 8 had
a wrong dose, which the scorer cannot see, such as `3 mg` taken from "three times a day". **4 were false alarms:** a full stop added to a quote, "None." where
the section says "None (4)", an NDC split across two table columns, and "dermatologic use" not accepted as topical.

## 6. Known gaps

| Gap | Seen on | Plan |
|---|---|---|
| Correctly quoted wrong fact | Fault injection, 69 of 411 caught | 4.1, 4.4 |
| Omitted product | Fault injection, 0 of 92 | 4.2 |
| Boxed warning with neither a marker in the text nor a drawn box | 1 of 144 boxed test labels | Accepted |
| Contraindications section with no heading found | 14 of 473 test labels, 1 of 48 dev | Same |
| Units inherited down a table column, such as `Dose (mcg)` | Digoxin label | 4.3 |
| Table rows dropped | Not yet tested | 4.3 |
