# PM-005: three long labels used up every attempt with nothing wrong

| | |
|---|---|
| **Found in** | Run `stress-1`, 2026-12-30: 3 of 2,099 labels, all ciprofloxacin, about 130,000 characters each |
| **Severity** | Correct work lost and repeated five times. Nothing unsafe was released |
| **Status** | Fixed |

## What happened
The three labels had no planned fault. Each was tried five times and ended as `attempts_exhausted`, last error "lease expired". That is the message for a worker that died, but none had.

## Why
A label too long for one request is sent in parts, and the answers are merged. To drop a sentence that one part cut short, the merge compared every contraindication quote with every
other, and cleaned both texts again each time. With about 1,800 quotes that is millions of cleanings and takes **over 75 seconds**. The worker's claim on the label ran out after 30 seconds, another
worker took it, and the same thing happened again.

**How likely this is with a real model:** less. The stand-in quotes every line of a section that was found too long, 1,800 quotes in all. A real model's answer is limited to 3,000 tokens, so it gives far fewer, and the real
claim lasts 35 minutes. The cause was real, the stand-in made it visible.

## What changed
Each quote is cleaned once.

## Before and after

| | Before | After |
|---|---|---|
| Merging label `f67d727f` | Stopped after 75 s, unfinished | 2.5 s |
| The three labels | `attempts_exhausted` in run `stress-1` | Finished on the first attempt in run `stress-2` |

**Test:** `test_merging_hundreds_of_quotes_cleans_each_only_a_few_times`.
