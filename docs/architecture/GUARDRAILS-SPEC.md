# Guardrails and scoring specification

Ruleset 1.13.0. Code: `src/labelproof/guardrails.py`, `src/labelproof/repair.py`, `src/labelproof/scoring.py`.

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
| `accepted_without_doses` | Every `block` finding is about a dose | Released **without any doses and marked as missing them**. A dead letter asks a person for the doses |
| `dead_letter` | Any other `block` finding | The whole document is withheld |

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
| CIT-05 | warn | An NDC is printed in two pieces, broken across a table column: `71610-` on one line and `680-45` within the next 120 characters, with no other open prefix between |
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
| STR-03 | block | A transdermal patch whose strength is printed as a rate (`3.9 mg/day`) has an amount with no rate (`36 mg`, what the patch holds) |

All three catch a number that is really on the label but is the wrong fact. STR-02 ignores amounts per kg (doses) and grams beside a strength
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

### Amounts that lost their volume or weight
`2 mg in each 5 mL` recorded as `2 mg` has a real quote and a right number, and means something else. Both rules look only at a strength recorded without a "per" part.

| Rule | Severity | Fails when |
|---|---|---|
| VOL-01 | block | The record's own quote says `per gram`, `each 5 mL` or similar. `Each 20 mL vial` names a container and does not count |
| VOL-02 | block | The product is a solution, suspension, syrup, cream, ointment, gel or lotion. Powders to be mixed, injections and sprays are left out, and so is an amount the label states per packet, dose, pump or cup |

### Coverage: catching what is missing
| Rule | Severity | Fails when |
|---|---|---|
| COV-01 | block | The source has a boxed warning or contraindications section, or the page has a drawn warning box, and nothing was extracted |
| COV-02 | block below 80%, warn below 95% | Quotes cover too little of the contraindications section. References such as `[see Warnings (5.7)]` are not counted |
| COV-03 | block | No product, or a product without an active ingredient |
| TAB-01 | block | How Supplied prints a code next to another product's strength and not next to its own. Used when every product in the record has a code. The strengths before and after the code both count as next to it |
| STR-04 | block | An ingredient is not in the label's title, which names the active ingredients. Skipped when the text has no DailyMed title line |
| LAB-01 | block | The company is not the one in the label's title block, which DailyMed prints above a row of dashes. A repackager's label also names the manufacturer. Skipped when there is no title block |
| COV-07 | warn | How Supplied lists a package size that the record lacks, for a product the record has |
| COV-06 | block | One product lists the same ingredient and strength twice: a second strength was probably misread, such as a 10 g vial given as another 1 g |
| COV-05 | block | No dose was extracted, but the dosage section prints an amount with a unit, or no dosage section was found. An empty list therefore means "the label prints none" |
| COV-04 | block | How Supplied or the package label lists an NDC product code that was not extracted |

Citation rules cannot see omissions, because a missing item has no quote to check. COV rules exist for that.

### Repairs
Before the check, `repair.py` corrects five things the model often gets wrong, using only what the label prints. Each repair is stored as a
warning, the model's own answer stays in `pipeline.model_calls`, and the repaired record goes through every rule above.

| Rule | Severity | What was changed |
|---|---|---|
| FIX-01 | warn | A denominator was added, because the quote prints exactly one for that number: `5 mg/kg` |
| FIX-02 | warn | The model gave no boxed warning, so it was taken from the box drawn on the page |
| FIX-04 | warn | A dose range with equal ends became one amount: `5 to 5 mg` is 5 mg |
| FIX-05 | warn | The model named another company or none, so the company was taken from the label's title block |
| FIX-03 | warn | "Per day", "per week" or "per hour" was removed from a dose, because the label does not print it: `2.5 mg twice daily` is 2.5 mg, not 2.5 mg/day. Only when the rules block the dose with it and pass it without it |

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
| **unsettled** | The label prints the record's amount and never prints the key's. A person has to read it | − | − |
| spurious_ungrounded | In neither key nor document: a hallucination | − | |
| spurious_grounded | Not in the key, but the document says it | reported apart | |
| unanswerable | In the key, but not in the text supplied | excluded | excluded |

**What gets past verification?** Counted over *released* documents: accepted, and accepted without doses.

| Measure | Definition |
|---|---|
| Silent wrong rate | Released documents with a unit error, value error or hallucination |
| Unsettled | Released documents with an unsettled item and no wrong one. **The gate counts them as wrong** |
| Silent wrong, strict | The same rate under scorer 1, always printed beside the new one |
| Silent omission rate | Released documents missing an answerable item, or with contraindications recall under 90% |
| Caught / false alarms | Dead-lettered documents with, and without, a real error |

A document with no output stays in the denominator. Field intervals resample whole documents (fixed seed);
document rates use Wilson intervals.

### Matching is lenient in these places
- An ingredient matches the salt, active moiety or reference name, because the key may use any of them.
- Dosage form and route match on shared words: the key says `TABLET, FILM COATED`, labels say "tablets".
- The labeler matches when one name's significant words contain the other's.
- A percentage matches its definition: 1% is 10 mg/g by weight or 10 mg/mL by volume. Scoring only; the guardrails still need the unit as printed.
- The boxed warning is scored as present or absent.
- **What a vial or packet holds.** Labels of powders and granules print the total, `1 gram per vial`; the key often gives the concentration after
  mixing, `330 mg/mL`. The total counts as correct only when the label proves both of these:
  1. **The container holds that amount:** `1 gram per vial`, `vial containing 1 gram`. A 1 gram *dose* proves nothing.
  2. **It fits the key.** The key gives the same amount (`150 mg/5 mL`, `5 g/5 g`), or the label's mixing table multiplies up to it within 2%, for the same
     vial size: 330 mg/mL × 3 mL = 990 mg.

  Liquids are excluded: `10 mg` for 10 mg/mL stays an error, even if the vial does hold 10 mg. Decided with the project owner on 2026-12-29, before any
  test label was scored by a model run.
- **The added water, in a sentence** (scorer 2). "Transfer 5 mL to the vial … yielding 2 mg/mL" proves 10 mg per vial, as a mixing table does.
- **Salt and base** (scorer 2). The key may give one and the record the other. That is correct only when the label equates the two amounts, "clemastine 0.5 mg
  (present as clemastine fumarate 0.67 mg)", **and** ties the record's amount to the record's name. Clemastine *fumarate* 0.5 mg stays an error.
- `intranasal` matches the key's `NASAL`, and "[see Warnings (5.2)]" is not counted as part of a contraindication (scorer 2).

### Scorer 2, fixed on 2026-12-29 before the benchmark

Scorer 2 was written after reading the 7 records that scorer 1 called wrong on unseen development labels. **Both scores are always published.**

| Released development records | Scorer 1: wrong | Scorer 2: wrong | Scorer 2: unsettled |
|---|---|---|---|
| Tuning labels, 28 released in the stored run | 0 | 0 | 0 |
| First fresh set, 18 released in the stored run | 0 | 0 | 0 |
| Second fresh set, 28 released | 7 | 0 | 3 |

The 3 unsettled are fluocinonide, acetic acid and Atelvia. The zero is by design, because the rules were written to fit those records. The benchmark is the test.

**Does it forgive real errors?** 88 correct records were damaged in three ways: the strength times ten, the unit swapped, and up to 25 other amounts printed on the same label.
Of 1,971 damaged strengths, scorer 2 accepts 6 that scorer 1 rejects. In all 6, from 5 labels, the label itself proves that the amount equals the key's, so they are right (`evals/scorer_damage.py`). It
moves 22 more, all from one label (Lokelma), from wrong to unsettled, where the gate still counts them.

### Gates (`evals/gates.json`)

| Gate | Limit |
|---|---|
| Silent wrong rate, unsettled records included, **upper 95% bound** | 1% |
| Silent omission rate | 2% |
| Accept rate, records without doses **not** counted | at least 80% |
| Documents with no output | 0 |
| F1: strength / NDC / boxed warning | 0.98 / 0.97 / 0.99 |
| F1 drop against baseline | 0.01 |

The upper bound makes sample size matter. With 500 accepted documents and no silent errors the bound is
0.76%; with one it is 1.1% and the gate fails. Small samples cannot pass, by design. These limits are
starting positions, to be confirmed after the dev run and **before** the test split is scored.

**On every pull request** CI scores 50 stored development answers again with today's rules and scorer, and compares them with `evals/dev-baseline.json`
(`score.py --regression`). It fails if any F1, the contraindications recall or the release rates fall by more than 0.01, or if one more released record is
wrong, unsettled or incomplete. It does not check the targets above, which are known to be missed. No model runs, so a new prompt or model needs
a fresh run by hand, stored in place of the old one. A change that makes a number worse on purpose must rewrite the baseline in the same pull request, where a reader sees it.

## 5. Measured results

Fault injection, 2026-12-29, ruleset 1.12.0, on `pdfplumber` text of 600 official DailyMed PDFs. Each fault corrupts one thing in an
otherwise correct record. Cells show caught / applied. No model was involved.

| Fault | Dev, 50 tuning labels | Dev, 50 fresh labels | Test, 500 labels | Main rule |
|---|---|---|---|---|
| Unit swapped, mg and mcg | 41 / 41 | 36 / 36 | 357 / 357 | UNIT-02 |
| Unit swapped in value and quote | 41 / 41 | 36 / 36 | 351 / 351 | CIT-01 |
| Tenfold error | 45 / 45 | 43 / 43 | 405 / 405 | NUM-02 |
| Fabricated quote | 46 / 46 | 43 / 43 | 409 / 409 | CIT-01 |
| Number cut out of a longer one | 44 / 44 | 43 / 43 | 404 / 404 | CIT-02 |
| Denominator dropped | 30 / 30 | 22 / 22 | 253 / 253 | UNIT-03 |
| NDC digits transposed | 43 / 43 | 39 / 39 | 387 / 387 | CIT-03 |
| Contraindications missing | 45 / 45 | 41 / 41 | 388 / 388 | COV-01 |
| Contraindications truncated | 24 / 24 | 25 / 25 | 198 / 198 | COV-02 |
| Boxed warning missing | 16 / 16 | 13 / 13 | 122 / 122 | COV-01 |
| Output cut off | 46 / 46 | 43 / 43 | 409 / 409 | ENV-01, ENV-02 |
| **Wrong fact, real quote** | 36 / 45 | 31 / 42 | 285 / 390 | STR-02 |
| **A product left out** | 7 / 7 | 6 / 6 | 62 / 63 | COV-04 |
| **One strength left out** | 0 / 9 | 0 / 8 | 0 / 86 | none |

**Ruleset 1.13.0 on 2,099 other labels** (the stress test's, development side, 2026-12-30), against the rules before it:

| | 1.12.0 | 1.13.0 |
|---|---|---|
| Correct records accepted | 1,902 of 2,099 | 1,897 of 2,099 |
| Wrong company, the manufacturer a repackager also prints | 46 / 1,054 | **1,053 / 1,053** |
| Volume dropped from value and quote | 237 / 237 | 232 / 232 |
| Wrong fact, real quote | 1,099 / 1,876 | 1,152 / 1,871 |
| A product left out | 358 / 370 | 353 / 365 |
| One strength left out | 0 / 398 | 0 / 393 |
| Every other fault in the table above | all caught | all caught |

The planted volume fault was already caught by UNIT-03. The two real cases were laid out differently, so this fault does not stand for them: see [postmortem 1](../postmortems/PM-001-amount-lost-its-volume.md).
The 5 records newly blocked give a tablet's strength to a "solution", which is a mistake of the stand-in.

Under ruleset 1.5.0 the test split gave 69 of 411 for a wrong fact with a real quote. A product left out was 0 of 92, but that fault was
badly built (bug 50), so the two figures cannot be compared.

**Correct records wrongly blocked:** 4 of 50 tuning labels, 7 of 50 fresh, **91 of 500 test. Under ruleset 1.5.0 the test figure was 69, so the
new rules cost 22 more correct records.** Of the 89 blocked under ruleset 1.8.0, 47 trip COV-03: the strength is not in the text in a comparable form, such as
nitrogen gas. A record can trip more than one rule: COV-04 28, UNIT-03 23, STR-02 18, STR-01 4. All go to a person, which is the intended result.

**How far to trust this.** The same author wrote the rules and the faults, so this shows the rules do what they say, not how a real
model fails. Rules were changed after looking at dev labels only. For the test split only totals were meant to be viewed, but the reasons for about 40
blocked labels were once printed by mistake (bug 57); no rule came from them.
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

### Second model run: labels nobody had tuned on

Run `fresh-v7`, finished 2026-12-29: Qwen3.5 4B, prompt v7, ruleset 1.7.0, 50 labels drawn from the development side after the code was
frozen. None shares an active ingredient with the tuning labels or the test split (`manifests/fresh-1.jsonl`).

| Measure | Fresh labels, as run | Tuning labels, prompt v7 trial | Gate |
|---|---|---|---|
| Accept rate | **20 of 50 (40%)** | 22 of 50 (44%) | 80%: not met |
| Silent wrong | **2 of 20; 95% interval 2.8% to 30.1%** | 0 of 22 | 1%: not met |
| Silent omission | 3 of 20 (15%) | 2 of 22 | 2%: not met |
| No output | 1 of 50 (too long) | 0 | 0: not met |
| F1: strength / NDC / boxed warning | 0.748 / 0.991 / 1.000 | not computed | 0.98 / 0.97 / 0.99 |
| Contraindications recall | 90.8% | not computed | none |
| Time per label, median / 95th percentile | 113 s / 215 s | 116 s (mean) | none |

The five accepted labels with a scored problem, read by hand by the author of the rules:

| Label | What happened | Kind |
|---|---|---|
| Oxytrol patch | 36 mg, what the patch holds, instead of 3.9 mg/day | **A real wrong value.** Now blocked by STR-03 |
| Diazepam rectal gel | 5 mg/g is right for both syringes, but the 20 mg syringe is not listed | A real omission, minor |
| Elaprase | "injection" instead of "solution, concentrate" | Less exact than the label |
| Lokelma | `5 g per packet`, as the label says; the key says 5 g/5 g | A difference in notation |
| Carboprost | All 3 contraindications found; the key files the Warnings section under the same heading | An error in the key |

**After this run** the rules became 1.12.0: Oxytrol is blocked, and a record that fails only on doses is released without them. Replayed on the
same stored answers:

| | Fresh labels | Tuning labels |
|---|---|---|
| Accepted in full | 19 of 50 (38%) | 24 of 50 (48%) |
| Accepted **without doses** | 12 of 50 (24%) | 9 of 50 (18%) |
| Held back | 19 of 50 (38%) | 17 of 50 (34%) |
| Released with a value the scorer calls wrong | 0 of 31; 95% interval 0% to 11.0% | 0 of 33 |
| Released with a scored omission | 3 of 31 | 5 of 33 |

Three of the fresh labels, Lokelma and two vials of powder, counted as wrong until the scorer learned what a vial holds (section 4). The rule
was written after seeing them, so the zero is partly by design; the next draw is the test.
These 50 labels have now been used for development, so the next fair check needs a new draw.

### Third model run: a second set of unseen labels, rules frozen

Run `fresh2-v7`, finished 2026-12-29: Qwen3.5 4B, prompt v7, ruleset 1.12.0, frozen before the run. 50 new development-side labels that share no
active ingredient with any earlier set (`manifests/fresh-2.jsonl`). Nothing was changed between the run and this table.

| Measure | Result | Gate |
|---|---|---|
| Accepted in full | **15 of 50 (30%)** | 80%: not met |
| Accepted **without doses** | 13 of 50 (26%) | none |
| Held back | 22 of 50 (44%), 2 of them cut off for length | none |
| **Silent wrong, as scored** | **7 of 28 (25%); 95% interval 12.7% to 43.4%** | 1%: not met |
| Silent omission, as scored | 4 of 28 (14%) | 2%: not met |
| F1: strength / NDC / boxed warning | 0.667 / 0.905 / 1.000 | 0.98 / 0.97 / 0.99 |
| Contraindications recall | 92.3% | none |
| Time per label, median / 95th percentile | 118 s / 443 s | none |

**The 7 scored wrong, read against the label text by the author of the rules. Each record says what its label says:**

| Label | Record | Key | Why they differ |
|---|---|---|---|
| Clemastine syrup (2 labels) | clemastine 0.5 mg/5 mL | 0.67 mg/5 mL | The label prints both: 0.5 mg of the base, as 0.67 mg of the fumarate salt |
| Bromfenac drops | bromfenac sodium sesquihydrate 0.0805% | 0.7 mg/mL | The same, the other way round. The label's headline strength is 0.07%, so the record is right but less useful |
| Nipent | 10 mg per vial | 2 mg/mL | Powder in the vial, against the liquid after mixing |
| Fluocinonide ointment | 0.5 mg/g | 0.05 mg/g | **The key is wrong by a factor of ten.** The label says 0.05%, which is 0.5 mg/g |
| Acetic acid ear drops | 2% | 20.65 mg/mL | Percent by weight, against weight per volume |
| Atelvia | 35 mg | 30.1 mg + 4.9 mg | The key splits one 35 mg tablet into two forms of the ingredient |

Read this way, 0 of 28 released a wrong scored value; 95% interval 0% to 12.1%. That figure is a judgement by one reader who is not independent, so
**the scored 7 of 28 stays the reported result.** Neither figure covers doses, and neither supports the 1% target.

The 4 omissions with no wrong value: "topical" for an eye drop (a real loss), "intranasal" where the key says nasal, "oral solution" where the
label prints both that and syrup, and a contraindications list that lacks only the cross-references.

**What it means.** The accept rate on unseen labels is 30% to 40%, not the 48% seen on tuning labels: 35 of 100 over both fresh draws. The scorer compares notation too
literally, so on the benchmark its silent wrong rate will overstate real errors. Any scorer change must be made on these development labels and
fixed before the benchmark starts.

### Review of released records by eye

2026-12-29: 50 of the 64 released development records, drawn at random, 3 of them damaged in ways that pass every rule. The reviewer wrote down the findings
before opening the list of planted errors. **All 3 were found, and one real error that neither the rules nor the score had seen:** the label sells
cefazolin as a 1 gram vial and a 10 gram bulk vial, and the record gave 1 gram for both. The key lists only the 1 gram vial. Rule COV-06 now blocks it.

So 1 of the 47 undamaged records was wrong. **The reviewer was the assistant that wrote the rules,** not an independent or medically trained person,
so this is weaker evidence than a review by someone else. It knew that 3 errors were planted and what kinds the script makes.

### Table rows and inactive ingredients

Tried on the 99 stored development answers, all from the free model:

- **TAB-01** raised one flag, and it was right: the record gave prednisone 1 mg to a code that the label sells as 5 mg. Only 3 records pair codes
  with strengths at all, so this is thin evidence. When the codes of two rows were swapped in those 3, two were blocked. The third label,
  azithromycin, prints the total in each bottle, not the strength, so nothing on the row can be compared.
- **STR-04**: 135 of the 136 active ingredients in the key are named in the label's title. Of 26 inactive ingredients that the model had
  listed as active, 25 are not. The 136th is the water in a product with no active ingredient.

## 6. Known gaps

| Gap | Seen on | Plan |
|---|---|---|
| Correctly quoted wrong fact | Fault injection, 285 of 390 caught | 4.4 |
| Omitted product with a code of its own | Fault injection, 62 of 63 caught | Accepted |
| Omitted strength when every product code is present | Fault injection, 0 of 86 | 4.4 |
| Boxed warning with neither a marker in the text nor a drawn box | 1 of 144 boxed test labels | Accepted |
| Contraindications section with no heading found | 14 of 473 test labels, 1 of 48 dev | Same |
| Units inherited down a table column, such as `Dose (mcg)` | Digoxin label | Accepted: the record is held back, not released wrong |
| A dose dropped from a dosing table | Not detected | Accepted |
| A wrong code and strength pair in a table that prints only bottle totals | Azithromycin | Accepted |
