"""Score one or more runs against the answer key, print a trade-off matrix, enforce gates.

    uv run python evals/score.py --cases data/dev/cases.jsonl --run oracle=data/dev/oracle.jsonl

--gate enforces the targets in gates.json. --regression fails only on results worse than --baseline; CI uses it on stored development
outputs, with no model calls. When a change makes results worse on purpose, rewrite evals/dev-baseline.json with --out in the same pull request.

Exit codes: 0 checks passed (or not requested), 1 a check failed, 2 bad input.

A run is JSONL, one object per document:
    {"doc_id", "model", "extraction", "stop_reason", "usage": {...}, "latency_ms"}
"extraction" is the raw model text or a parsed object. A case with no line is counted as no_output;
it is never dropped from the denominator.
"""

from __future__ import annotations

import argparse
import gzip
import json
import sys
from pathlib import Path

from labelproof.scoring import FIELDS, score_run

HERE = Path(__file__).parent


def read_jsonl(path: Path) -> list[dict]:
    with (gzip.open(path, "rt", encoding="utf-8") if path.suffix == ".gz" else path.open(encoding="utf-8")) as f:
        return [json.loads(line) for line in f if line.strip()]


def load_run(path: Path) -> tuple[dict[str, dict], str | None]:
    preds: dict[str, dict] = {}
    for row in read_jsonl(path):
        if row["doc_id"] in preds:
            raise ValueError(f"{path}: duplicate prediction for {row['doc_id']}")
        preds[row["doc_id"]] = row
    models = {p.get("model") for p in preds.values()}
    if len(models) > 1:
        raise ValueError(f"{path}: a run must use one model, found {sorted(map(str, models))}")
    return preds, models.pop() if models else None


def check_gates(result: dict, gates: dict, baseline: dict | None) -> list[str]:
    v, fails = result["verification"], []
    if (hi := v["wrong_or_unsettled_ci95"][1]) > gates["max_silent_wrong_ci95_upper"]:
        fails.append(f"silent wrong rate may be as high as {hi:.2%} (limit {gates['max_silent_wrong_ci95_upper']:.2%})")
    if (om := v["silent_omission_rate"]) is not None and om > gates["max_silent_omission_rate"]:
        fails.append(f"silent omission rate {om:.2%} (limit {gates['max_silent_omission_rate']:.2%})")
    if (ar := v["accept_rate"]) is None or ar < gates["min_accept_rate"]:
        fails.append(f"accept rate {ar or 0:.1%} (minimum {gates['min_accept_rate']:.0%})")
    if (no := result["outcomes"]["no_output"]) > gates["max_no_output"]:
        fails.append(f"{no} documents produced no output and no dead letter")
    for name, floor in gates["min_f1"].items():
        f1 = result["fields"][name]["f1"]
        if f1 is None or f1 < floor:
            fails.append(f"{name} F1 {'n/a' if f1 is None else f'{f1:.3f}'} (minimum {floor})")
    if baseline:
        fails += _f1_drops(result, gates, baseline)
    return fails


def _f1_drops(result: dict, gates: dict, baseline: dict) -> list[str]:
    fails = []
    for name in FIELDS:
        now, was = result["fields"][name]["f1"], baseline["fields"][name]["f1"]
        if was is not None and (now is None or was - now > gates["max_f1_drop_vs_baseline"]):
            fails.append(f"{name} F1 fell from {was:.3f} to {'n/a' if now is None else f'{now:.3f}'} against the baseline")
    return fails


def check_regression(result: dict, gates: dict, baseline: dict) -> list[str]:
    """Worse than the baseline in any way that matters. The absolute targets are not checked: they are known to be missed."""
    now, was, fails = result["verification"], baseline["verification"], _f1_drops(result, gates, baseline)
    if result["documents"] != baseline["documents"]:
        fails.append(f"{result['documents']} labels scored, the baseline has {baseline['documents']}")
    for key, what in (("silent_wrong_docs", "released records scored wrong"), ("unsettled_docs", "released records unsettled"),
                      ("silent_omission_docs", "released records with something missing")):
        if now[key] > was[key]:
            fails.append(f"{what} rose from {was[key]} to {now[key]}")
    for key, what in (("accept_rate", "accept rate"), ("without_doses_rate", "released in full or without doses")):
        a, b = (sum(v[k] or 0 for k in {"accept_rate", key}) for v in (now, was))
        if b - a > gates["max_f1_drop_vs_baseline"]:
            fails.append(f"{what} fell from {b:.1%} to {a:.1%}")
    a, b = result["contraindications_recall"], baseline["contraindications_recall"]
    if b is not None and (a is None or b - a > gates["max_f1_drop_vs_baseline"]):
        fails.append(f"contraindications recall fell from {b:.1%} to {_pct(a)}")
    return fails


def _pct(x, digits=1) -> str:
    return "n/a" if x is None else f"{x:.{digits}%}"


def matrix(results: dict[str, dict]) -> str:
    rows = [("Documents", lambda r: str(r["documents"])),
            ("Accepted", lambda r: _pct(r["verification"]["accept_rate"])),
            ("Accepted WITHOUT DOSES", lambda r: _pct(r["verification"]["without_doses_rate"])),
            ("Silent wrong (95% CI)", lambda r: f"{_pct(r['verification']['silent_wrong_rate'])} "
             f"({_pct(r['verification']['silent_wrong_ci95'][0])}-{_pct(r['verification']['silent_wrong_ci95'][1])})"),
            ("Unsettled, a person must read", lambda r: str(r["verification"]["unsettled_docs"])),
            ("Silent wrong, strict old scoring", lambda r: str(r["verification"]["strict"]["silent_wrong_docs"])),
            ("Silent omission", lambda r: _pct(r["verification"]["silent_omission_rate"])),
            ("Errors caught / false alarms", lambda r: f"{r['verification']['caught_docs']} / {r['verification']['false_alarm_docs']}")]
    for f in FIELDS:
        rows.append((f"F1 {f}", lambda r, f=f: "n/a" if r["fields"][f]["f1"] is None else f"{r['fields'][f]['f1']:.3f}"))
    rows += [("Contraindications recall", lambda r: _pct(r["contraindications_recall"])),
             ("Latency p50 / p95", lambda r: "n/a" if r["latency_ms"]["p50"] is None else
              f"{r['latency_ms']['p50'] / 1000:.1f}s / {r['latency_ms']['p95'] / 1000:.1f}s"),
             ("Tokens in / out", lambda r: f"{r['tokens']['input_tokens'] + r['tokens']['cache_creation_input_tokens'] + r['tokens']['cache_read_input_tokens']:,} / {r['tokens']['output_tokens']:,}"),
             ("Cost", lambda r: "n/a" if r["cost_usd"] is None else f"${r['cost_usd']:.4f}")]
    names = list(results)
    out = ["| | " + " | ".join(names) + " |", "|---|" + "---|" * len(names)]
    out += [f"| {label} | " + " | ".join(get(results[n]) for n in names) + " |" for label, get in rows]
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--cases", type=Path, required=True)
    ap.add_argument("--run", action="append", required=True, metavar="NAME=PATH", help="repeat to compare runs")
    ap.add_argument("--out", type=Path, help="write full JSON results here")
    ap.add_argument("--gate", action="store_true", help="enforce evals/gates.json")
    ap.add_argument("--regression", action="store_true", help="fail only on results worse than --baseline")
    ap.add_argument("--baseline", type=Path, help="earlier --out file; needs --gate or --regression, and a run of the same name")
    args = ap.parse_args(argv)
    if args.gate and args.regression:
        ap.error("choose --gate or --regression")
    if args.baseline and not (args.gate or args.regression):
        ap.error("--baseline needs --gate or --regression")
    if args.regression and not args.baseline:
        ap.error("--regression needs --baseline")

    try:
        cases = read_jsonl(args.cases)
        if not cases:
            raise ValueError(f"{args.cases} has no cases")
        pricing = json.loads((HERE / "pricing.json").read_text(encoding="utf-8"))["models"]
        results = {}
        for spec in args.run:
            name, sep, path = spec.partition("=")
            if not sep:
                raise ValueError(f"--run needs NAME=PATH, got {spec!r}")
            preds, model = load_run(Path(path))
            if model is not None and model not in pricing:
                print(f"note: no price for {model!r}; cost not computed", file=sys.stderr)
            results[name] = {"model": model, **score_run(cases, preds, pricing.get(model))}
        baseline = json.loads(args.baseline.read_text(encoding="utf-8")) if args.baseline else {}
        if args.baseline and (missing := set(results) - set(baseline)):
            raise ValueError(f"baseline has no run named {sorted(missing)}")
    except (OSError, ValueError, KeyError) as e:  # JSONDecodeError is a ValueError
        print(f"error: {type(e).__name__}: {e}", file=sys.stderr)
        return 2

    print(matrix(results))
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(results, indent=2, default=str) + "\n", encoding="utf-8")
    if not (args.gate or args.regression):
        return 0
    gates, failed = json.loads((HERE / "gates.json").read_text(encoding="utf-8")), False
    for name, r in results.items():
        fails = check_regression(r, gates, baseline[name]) if args.regression else check_gates(r, gates, baseline.get(name))
        failed |= bool(fails)
        print(f"\n{'regression' if args.regression else 'gate'} {name}: {'FAIL' if fails else 'pass'}")
        for f in fails:
            print(f"  - {f}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
