# Postmortems

One for each distinct way the pipeline failed on the benchmark or in the stress test. Each links to a run, names the test that reproduces the cause, and shows
the same documents before and after.

| | What went wrong | Released to a user? | Found in |
|---|---|---|---|
| [1](PM-001-amount-lost-its-volume.md) | 2 mg in each 5 mL became 2 mg | **Yes, 2 records** | Runs `bench-150`, `bench9-50` |
| [2](PM-002-wrong-company.md) | The manufacturer was named instead of the label's company | **Yes, 4 records** | Run `bench-150` |
| [3](PM-003-document-vanished.md) | A label with an unreadable PDF vanished from the run | No, but nobody was told | Collecting labels for run `stress-1` |
| [4](PM-004-scrambled-text.md) | Overlapping lines were read letter by letter | No | Run `stress-1` |
| [5](PM-005-merge-stall.md) | Three long labels used up every attempt | No | Run `stress-1` |

Smaller bugs are in the [bug log](../BUGLOG.md). The answers of the runs are stored in `evals/results/`.
