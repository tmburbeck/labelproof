# Problem and purpose

**In one sentence:** labelproof shows how to use an AI model to pull facts out of medical documents without releasing a fact nobody can verify.

## The problem

Facts such as drug strengths, doses and warnings are often locked in long PDFs written for people. Software needs them as structured data. AI
models can do the conversion, but they have a flaw that matters here: **when a model is wrong, the answer looks the same as when it is right.**

A wrong answer that looks wrong gets fixed. One that looks right is passed on and used. In this project that is a *silent error*, and it is
what everything here is built to prevent.

| Silent error | Why it is easy to miss |
|---|---|
| `mg` instead of `mcg` | One letter, and a thousandfold difference in dose |
| 5 mg instead of 5 mg/mL | The number is right. The meaning is not |
| A warning left out | Nothing on the page says something is missing |
| A dose the document never states | It reads like every other dose |

**This happens in practice.** In our first test runs, a small model read two labels for injectable drugs and reported doses taken "orally once
daily". Neither label says so. The model had adapted an example sentence from its own instructions. The checks blocked both records.

### Why the usual answers fall short

- **"The model is 98% accurate."** That does not say which 2% is wrong, so every record is in doubt.
- **"Ask the model how confident it is."** A model can be confident and wrong.
- **"Have a second model check."** Useful, but it can make the same mistake, and it cannot show proof.
- **"Have a person check everything."** Reliable, but then the automation has saved little.

## The purpose

labelproof treats the model as a source of proposals, never as an authority.

1. **Every fact needs evidence.** The model must give the exact words in the document that support each claim.
2. **Ordinary code checks the evidence.** Fixed rules compare quotes, numbers, units and drug codes with the source. The same input always gets
   the same verdict, and no AI is involved in the decision.
3. **Failures are kept and explained.** A record that breaks a blocking rule goes to a review queue, with the rule and the source text beside
   it. A person can then retry, correct or discard it.
4. **The result is measured.** Real FDA labels are published both as PDFs and as structured data. The pipeline sees only the PDF text. The
   structured version is a hidden answer key.

The main question is therefore not "how often is the model right?" but **"of the records we released, how many contain a wrong value?"** The goal
is at most 1%, counting statistical uncertainty.

### The trade

The project prefers rejecting a good record to releasing a bad one. A weak model therefore gives few accepted records, not many wrong ones. That
costs review time, so the project also aims to accept at least 80% of labels. **It has not reached that yet:** the small free models tried so far
have most of their records rejected.

## Why drug labels

FDA labels already exist as structured data, so nobody needs this project to read them. **That is why they were chosen:** the right answers are
known, so errors can be counted. They are also public, free, varied and full of the details that matter, such as units and dose ranges.

The same approach could apply where no answer key exists, such as clinical protocols, formulary PDFs or lab reports. Each would need its own fields,
rules and tests. This project does not show that it works on them.

## Who it is for

- **Engineers** building document extraction where a wrong value is worse than a missing one
- **Reviewers of AI systems** who want an example of measurable, testable safeguards
- **The project's owner**, as a complete example of AI engineering: design, evaluation, failure analysis and operation at no cost

## What it does not do

- **It is not for clinical use.** It gives no medical advice and must not guide care.
- **It does not judge whether a label is correct,** only whether the extracted data matches it.
- **It does not catch everything.** The largest known gap is a real quote attached to the wrong fact, for example a true strength given to the
  wrong product. Missing items are only partly detected. Known gaps are listed in the [bug log](BUGLOG.md#open) and scheduled in the
  [plan](PLAN.md). [LIMITATIONS](LIMITATIONS.md) says what the results can and cannot support.

## Read next

[How it works](architecture/SYSTEM.md) · [Why it is built this way](architecture/DECISIONS.md) · [The rules and scoring](architecture/GUARDRAILS-SPEC.md) ·
[Test results](QA.md)
