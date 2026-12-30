# PM-001: a syrup released as 2 mg instead of 2 mg in each 5 mL

| | |
|---|---|
| **Found in** | Run `bench-150` (small model) and run `bench9-50` (larger model), 2026-12-30 |
| **Severity** | The most dangerous kind: released, with a real quote and a right number, and the meaning gone |
| **Status** | Fixed in ruleset 1.13.0, rules VOL-01 and VOL-02 |

## What happened
- **Cough syrup, small model.** The label gives 2, 30 and 10 mg in each 5 mL. The record gave 2, 30 and 10 mg.
- **Skin cream, larger model.** The label gives 20 mg per gram. The record gave 20 mg.

## Why nothing stopped it
UNIT-03 already blocks a dropped "per" part, but only when the text reader attaches it to the number, as in `50 mg/mL`. Here it stood apart:
"each 5 mL" was in an earlier line, and "per gram" came after `(2% w/w) of mupirocin, USP`. To UNIT-03 these were plain amounts.
The cream's own quote contained "per gram", and no rule read it.

## What changed
- **VOL-01:** if the record has no "per" part and its own quote says `per gram`, `each 5 mL` or similar, block it.
- **VOL-02:** if the product is a liquid, cream, ointment, gel or lotion, a strength without a volume or weight is blocked, unless the label sells it by the packet, dose, pump or cup.

## Before and after, same stored answers

| | Before | After |
|---|---|---|
| Records released with this error, 150 + 50 benchmark labels | 2 | 0 |
| Correct stand-in records newly blocked, 2,099 other labels | | 5. All five give a tablet's strength to a "solution", a mistake of the stand-in |
| Times VOL-01 or VOL-02 fired on 143 stored development answers | | 14, all on a strength the key also calls wrong |

All 14 development records were already held back for another reason, so they show no false alarm but no new catch either.

**Tests:** `test_an_amount_that_lost_its_volume_is_blocked`, `test_a_single_packet_of_gel_may_have_a_bare_amount`.

## What is still open
- A test on unseen oral liquids. None were left on the development side. On 40 other unseen labels VOL-02 fired once, on a record that was already blocked.
- A wrong volume with a real quote. These rules only see a missing one.
- An injection that lost its volume, when the text reader does not attach it. Injections are left out because a vial may rightly be "500 mg".
