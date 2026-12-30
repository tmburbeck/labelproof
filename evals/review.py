"""Review a random sample of released records against the label, by eye.

    python evals/review.py sheet --cases data/dev/fresh-1.jsonl --run runs/fresh-v7.jsonl --size 20 --seed 2026-W53 --out runs/review
    python evals/review.py check --out runs/review --found 3,17

`sheet` writes sheet.md: every value beside the part of the label it should agree with. It never shows the answer key.
`--plant 3` damages three records in ways that pass every rule, and writes which ones to planted.json. Write your findings down before you run
`check`, which opens that file. It measures the reviewer: a review that misses planted errors says little about the real ones.
"""

from __future__ import annotations

import argparse
import copy
import json
import random
from pathlib import Path

from labelproof.citations import Source
from labelproof.guardrails import CONCENTRATION, Verdict, contraindications_span, uncovered, verify
from labelproof.models import Extraction
from labelproof.repair import repair
from labelproof.sections import bodies
from labelproof.units import find_quantities, lookup

RELEASED = {Verdict.ACCEPTED, Verdict.ACCEPTED_WITH_WARNINGS, Verdict.ACCEPTED_WITHOUT_DOSES}


def _verdict(payload: dict, case: dict) -> Verdict:
    return verify(payload, case["text"], drawn_boxes=case.get("drawn_boxes")).verdict


def released(cases: list[Path], runs: list[Path]) -> list[tuple[dict, dict]]:
    """(case, record) for everything the current rules release. The repairs are applied, as the pipeline does."""
    by_id = {c["doc_id"]: c for p in cases for c in map(json.loads, p.open(encoding="utf-8"))}
    out = []
    for r in (json.loads(line) for p in runs for line in p.open(encoding="utf-8")):
        if not r.get("extraction") or r["doc_id"] not in by_id:
            continue
        case, x = by_id[r["doc_id"]], Extraction.model_validate(r["extraction"])
        repair(x, case["text"], case.get("drawn_boxes"))
        payload = x.model_dump()
        if (v := _verdict(payload, case)) in RELEASED:
            if v is Verdict.ACCEPTED_WITHOUT_DOSES:
                payload["doses"] = []
            out.append((case, payload))
    return sorted(out, key=lambda t: t[0]["doc_id"])


def _strengths(payload: dict) -> list[dict]:
    return [g for p in payload["products"] for g in p["ingredients"]]


def _wrong_strength(payload: dict, case: dict, rng: random.Random) -> str | None:
    g = rng.choice(_strengths(payload))
    was = f"{g['value']} {g['unit']}"
    others = [m for m in find_quantities(case["text"]) if lookup(m.quantity.unit).dimension == lookup(g["unit"]).dimension
              and m.quantity.per_unit in (None, *CONCENTRATION) and str(m.quantity.value) != g["value"]]
    if not others:
        return None
    m = rng.choice(others)
    q = m.quantity
    g.update(value=str(q.value), unit=m.raw_unit, per_unit=q.per_unit, per_value=q.per_value and str(q.per_value), quote=case["text"][m.start:m.end])
    return f"strength {was} became {q}"


def _lost_strength(payload: dict, case: dict, rng: random.Random) -> str | None:
    p = rng.choice(payload["products"])
    if len({(g["value"], g["unit"]) for g in p["ingredients"]}) < 2:
        return None
    gone = p["ingredients"].pop(rng.randrange(len(p["ingredients"])))
    return f"strength {gone['value']} {gone['unit']} removed"


def _wrong_dose(payload: dict, case: dict, rng: random.Random) -> str | None:
    if not payload["doses"]:
        return None
    d = rng.choice(payload["doses"])
    others = [m for m in find_quantities(case["text"]) if lookup(m.quantity.unit).dimension == lookup(d["unit"]).dimension
              and m.quantity.per_unit is None and str(m.quantity.value) != d["low"]]
    if not others:
        return None
    m, was = rng.choice(others), f"{d['low']} {d['unit']}"
    d.update(low=str(m.quantity.value), high=None, unit=m.raw_unit, per_unit=None, quote=case["text"][m.start:m.end])
    return f"dose {was} became {m.quantity}"


def plant(chosen: list[tuple[dict, dict]], n: int, rng: random.Random) -> dict[int, str]:
    """Damage up to n records, and say which. With few records there may be nothing to damage that the rules would miss."""
    done: dict[int, str] = {}
    faults = [_wrong_strength, _lost_strength, _wrong_dose]

    def one(first: int) -> bool:
        for fault in faults[first:] + faults[:first]:
            for i in rng.sample(range(len(chosen)), len(chosen)):
                case, good = chosen[i]
                if i in done or fault(copy.deepcopy(good), case, rng) is None:
                    continue
                before = _verdict(good, case)
                for _ in range(4):  # another wrong value may pass where the first did not
                    payload = copy.deepcopy(good)
                    if (what := fault(payload, case, rng)) and _verdict(payload, case) is before:
                        chosen[i], done[i] = (case, payload), what
                        return True
        return False

    while len(done) < n and one(len(done) % len(faults)):
        pass
    if len(done) < n:
        print(f"note: only {len(done)} of {n} errors could be planted; the rules caught the rest, or there was nothing to change")
    return done


def _around(text: str, quote: str, room: int = 70) -> str:
    m = Source(text).find(quote)
    return "(quote not found)" if not m else " ".join(f"{text[max(0, m.start - room):m.start]}[[{text[m.start:m.end]}]]{text[m.end:m.end + room]}".split())


def _section(text: str, name: str, chars: int) -> str:
    at = bodies(text).get(name)
    return "(no such heading)" if at is None else " ".join(text[at[0]:at[1]].split())[:chars]


def entry(number: int, case: dict, x: dict) -> str:
    text = case["text"]
    out = [f"## {number}. {case['doc_id']}", "", f"Title: {' '.join(text[:160].split())}"]
    for p in x["products"]:
        out.append(f"- **{p['name']['value']}** | form: {p['dosage_form'] and p['dosage_form']['value']} | route: "
                   f"{', '.join(r['value'] for r in p['routes'])} | NDC: {', '.join(n['value'] for n in p['ndcs'])}")
        for g in p["ingredients"]:
            per = f" per {g['per_value'] or ''} {g['per_unit']}" if g["per_unit"] else ""
            out.append(f"  - {g['name']}: **{g['value']} {g['unit']}{per}** <- {_around(text, g['quote'])}")
    out += [f"- labeler: {x['labeler'] and x['labeler']['value']}", f"- boxed warning: {'yes' if x['boxed_warning'] else 'none'}"]
    span = contraindications_span(text)
    if span is None:
        out.append(f"- contraindications: {len(x['contraindications'])} quotes, and no such section found in the label")
    else:
        at = [m for q in x["contraindications"] for m in Source(text).places(q["quote"])]
        out.append(f"- contraindications: {len(x['contraindications'])} quotes; {uncovered(text, at, [span])} characters of the section are in none of them")
    if not x["doses"]:
        out.append("- doses: none in the record")
    for d in x["doses"]:
        high = f" to {d['high']}" if d["high"] else ""
        out.append(f"- dose: **{d['low']}{high} {d['unit']}{'/' + d['per_unit'] if d['per_unit'] else ''}** <- {_around(text, d['quote'], 50)}")
    out += [f"- label, Dosage Forms: {_section(text, 'forms', 350)}", f"- label, How Supplied: {_section(text, 'supplied', 450)}", ""]
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("sheet")
    s.add_argument("--cases", type=Path, action="append", required=True)
    s.add_argument("--run", type=Path, action="append", required=True)
    s.add_argument("--size", type=int, default=20)
    s.add_argument("--seed", required=True, help="for example the week, so that anyone can draw the same sample")
    s.add_argument("--plant", type=int, default=0)
    c = sub.add_parser("check")
    c.add_argument("--found", required=True, help="numbers of the records you think are wrong, for example 3,17; or none")
    for p in (s, c):
        p.add_argument("--out", type=Path, required=True)
    a = ap.parse_args(argv)
    key = a.out / "planted.json"

    if a.cmd == "check":
        planted = {int(k): v for k, v in json.loads(key.read_text(encoding="utf-8")).items()}
        found = set() if a.found == "none" else {int(n) for n in a.found.split(",")}
        for n, what in sorted(planted.items()):
            print(f"{'found ' if n in found else 'MISSED'} {n}: {what}")
        print(f"{len(found & planted.keys())} of {len(planted)} planted errors found; also marked: {sorted(found - planted.keys()) or 'nothing'}")
        return 0 if planted.keys() <= found else 1

    pool = released(a.cases, a.run)
    rng = random.Random(a.seed)
    chosen = rng.sample(pool, min(a.size, len(pool)))
    # Planted errors use a seed nobody chose, so they cannot be worked out from the command.
    planted = plant(chosen, a.plant, random.SystemRandom()) if a.plant else {}
    a.out.mkdir(parents=True, exist_ok=True)
    key.write_text(json.dumps({i + 1: w for i, w in planted.items()}, indent=1), encoding="utf-8")
    (a.out / "sheet.md").write_text(f"# {len(chosen)} of {len(pool)} released records, seed {a.seed}\n\n"
                                    + "\n".join(entry(i + 1, c, x) for i, (c, x) in enumerate(chosen)), encoding="utf-8")
    print(f"{len(chosen)} of {len(pool)} released records written to {a.out / 'sheet.md'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
