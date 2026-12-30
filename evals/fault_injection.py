"""Measure the guardrails themselves. No model involved.

1. Build an "oracle" extraction for each case: the answer key, quoted from the document text.
2. Check the guardrails accept it. Any block is a false alarm.
3. Corrupt one thing at a time and check whether a rule blocks it.

    uv run python evals/fault_injection.py --cases data/dev/cases.jsonl --oracle-out data/dev/oracle.jsonl

Exit 1 if a fault marked "must catch" escapes, or if a clean oracle is blocked.
"""

from __future__ import annotations

import argparse
import contextlib
import copy
import json
import re
import sys
from collections import defaultdict
from decimal import Decimal
from pathlib import Path

from labelproof.citations import Source
from labelproof.guardrails import _BOXED, Verdict, _words, contraindications_span, verify
from labelproof.ndc import NDC_RE, product_ndc
from labelproof.sections import strength_places
from labelproof.units import (
    Quantity,
    equivalent,
    find_quantities,
    lookup,
    parse_number,
    same_quantity,
)


def oracle(case: dict) -> dict:
    text, gold = case["text"], case["gold"]
    mentions = find_quantities(text)
    ingredients = []
    for g in gold["ingredients"]:
        want = Quantity(Decimal(g["value"]), g["unit"], Decimal(g["per_value"] or 1), g["per_unit"])
        name = next((n for n in g["names"] if n in text.lower()), None)
        hit = next((m for m in mentions if same_quantity(m.quantity, want)), None) \
            or next((m for m in mentions if equivalent(m.quantity, want)), None)
        if not name or not hit:
            continue  # unanswerable from the text: a correct extractor stays silent
        q = hit.quantity
        ingredients.append({
            "name": name, "value": hit.raw_number, "unit": hit.raw_unit,
            "per_value": str(q.per_value) if q.per_unit else None, "per_unit": q.per_unit,
            "quote": text[hit.start:hit.end]})

    def cite(pattern: str) -> dict | None:
        m = re.search(pattern, text, re.IGNORECASE)
        return {"value": m.group(0), "quote": m.group(0)} if m else None

    ndcs, seen = [], set()
    want_ndcs = {product_ndc(n) for n in gold["ndcs"]}
    for a, b in strength_places(text):  # a repackager's label also lists the manufacturer's, which the key leaves out
        for n in NDC_RE.findall(text[a:b]):
            with contextlib.suppress(ValueError):
                want_ndcs.add(product_ndc(n))
    for m in NDC_RE.finditer(text):
        try:
            key = product_ndc(m.group(0))
        except ValueError:
            continue  # NDC-shaped, but not one: part of a phone number
        if key in want_ndcs and key not in seen:
            seen.add(key)
            ndcs.append({"value": m.group(0), "quote": m.group(0)})
    form = next((c for w in re.findall(r"[a-z]+", (gold["dosage_forms"] or [""])[0].lower())
                 if w not in ("for", "coated", "film", "release") and (c := cite(rf"\b{w}s?\b"))), None)
    products = [{"name": cite(re.escape(gold["product_names"][0])) or cite(r"\w+"), "dosage_form": form,
                 "routes": [c for r in gold["routes"] if (c := cite(rf"\b{re.escape(r)}\b"))],
                 "ndcs": ndcs if i == 0 else [], "ingredients": [g]} for i, g in enumerate(ingredients)]
    # Several ingredients at one strength each are a combination product; keep one product per item
    # otherwise. The scorer compares sets, so the grouping does not affect results.
    span = contraindications_span(text)
    boxed = None
    if gold["boxed_warning"]:
        if m := _BOXED.search(text):
            boxed = m.group(0).strip()
        else:  # quote the first words of the drawn box, wherever the text has them
            src = Source(text)
            boxed = next((text[m.start:m.end] for b in case.get("drawn_boxes") or [] for n in (6, 3)
                          if (m := src.find(" ".join(b.split()[:n]))) and m.clean), None)
    head = re.escape(" ".join((gold["labeler"] or "").split()[:2]))
    return {
        "labeler": cite(head) if head else None, "products": products,
        "boxed_warning": {"quote": boxed} if boxed else None,
        "contraindications": [{"quote": ln} for ln in text[span[0]:span[1]].splitlines()
                              if re.search(r"\w", ln)] if span else [],
        "doses": []}


def _first(x: dict) -> dict | None:
    return x["products"][0]["ingredients"][0] if x["products"] else None


# Each fault returns the corrupted record, or None when it does not apply to this document.
def unit_swap(x, case):
    g = _first(x)
    if not g or lookup(g["unit"]).canonical not in ("mg", "mcg"):
        return None
    g["unit"] = "mcg" if lookup(g["unit"]).canonical == "mg" else "mg"
    return x


def unit_swap_and_quote(x, case):
    g = _first(x)
    old = g and g["unit"]
    if not unit_swap(x, case):
        return None
    g["quote"] = g["quote"].replace(old, g["unit"])
    # The swapped quote can be genuinely present; then this is not a fabricated quote.
    return None if g["quote"] in case["text"] else x


def tenfold(x, case):
    if not (g := _first(x)):
        return None
    g["value"] = str(parse_number(g["value"]) * 10) if g["value"][0].isdigit() else None
    if g["value"] and re.search(rf"(?<![\d.,]){re.escape(g['value'])}(?![\d.,]*\d)", g["quote"]):
        return None  # "10, 25 and 100 mg" really contains 100: that is a wrong fact with a real quote
    return x if g["value"] else None


def fabricated_quote(x, case):
    if not (g := _first(x)):
        return None
    g["quote"] = f"Each unit contains exactly {g['value']} {g['unit']} of {g['name']}"
    return x


def number_cut_from_quote(x, case):
    """Quote '5 mg' where the document only says '2.5 mg' or '25 mg' at that point."""
    if not (g := _first(x)):
        return None
    for m in find_quantities(case["text"]):
        if len(m.raw_number) > 1 and m.raw_number[-1] != "0" and not m.inherited:
            tail = case["text"][m.start + len(m.raw_number) - 1:m.end]
            if re.search(rf"(?<![\d.,]){r'\s+'.join(map(re.escape, tail.split()))}", case["text"]):
                continue  # the shorter quantity is really in the document
            g.update(value=m.raw_number[-1], unit=m.raw_unit, quote=tail, per_unit=m.quantity.per_unit,
                     per_value=str(m.quantity.per_value) if m.quantity.per_unit else None)
            return x
    return None


def denominator_dropped(x, case):
    for p in x["products"]:
        for g in p["ingredients"]:
            if g["per_unit"] not in (None, "each"):  # "250 mg per vial" and a vial of 250 mg are the same
                g["per_unit"] = g["per_value"] = None
                return x
    return None


def ndc_transposed(x, case):
    for p in x["products"]:
        for n in p["ndcs"]:
            v = n["value"]
            for i in range(len(v) - 1):
                if v[i].isdigit() and v[i + 1].isdigit() and v[i] != v[i + 1]:
                    n["value"] = v[:i] + v[i + 1] + v[i] + v[i + 2:]
                    return x
    return None


def contraindications_missing(x, case):
    if not x["contraindications"]:
        return None
    x["contraindications"] = []
    return x


def contraindications_truncated(x, case):
    """Keep only the quotes in the first third of the section, as an output cut-off would."""
    q = x["contraindications"]
    total = sum(len(i["quote"]) for i in q)
    kept, size = [], 0
    for i in q:
        if size + len(i["quote"]) > total / 3:
            break
        kept.append(i)
        size += len(i["quote"])
    if not kept:
        return None
    x["contraindications"] = kept
    return x


def boxed_warning_missing(x, case):
    if not x["boxed_warning"]:
        return None
    x["boxed_warning"] = None
    return x


def output_truncated(x, case):
    raw = json.dumps(x)
    return raw[: len(raw) * 2 // 3]


def wrong_fact_real_quote(x, case):
    """A different strength from elsewhere in the document, correctly quoted. Grounded, yet wrong."""
    if not (g := _first(x)):
        return None
    keys = [Quantity(Decimal(k["value"]), k["unit"], Decimal(k["per_value"] or 1), k["per_unit"])
            for k in case["gold"]["ingredients"]]
    for m in find_quantities(case["text"]):
        q = m.quantity
        if lookup(q.unit).dimension == "mass" and not q.per_unit and q.value > 0 \
                and not any(equivalent(q, k) for k in keys):
            g.update(value=m.raw_number, unit=m.raw_unit, per_value=None, per_unit=None,
                     quote=case["text"][m.start:m.end])
            return x
    return None


def product_omitted(x, case):
    """A whole product is left out, its product code included."""
    if len(x["products"]) < 2 or len(x["products"][0]["ndcs"]) < 2:
        return None
    x["products"].pop()
    x["products"][0]["ndcs"].pop()  # the oracle keeps one entry per product code, all on the first product
    return x


def strength_omitted(x, case):
    """One strength is left out, but every product code is there."""
    if len(x["products"]) < 2:
        return None
    x["products"].pop()
    return x


def volume_lost(x, case):
    """2 mg in each 5 mL, recorded as 2 mg with a quote that stops before the volume."""
    g = next((g for p in x["products"] for g in p["ingredients"] if g["per_unit"] in ("mL", "g")), None)
    first = g and next((m for m in find_quantities(g["quote"]) if m.quantity.per_unit), None)
    if not first or first.raw_number != g["value"]:
        return None
    end = first.start + g["quote"][first.start:].lower().find(first.raw_unit.lower()) + len(first.raw_unit)
    g.update(per_value=None, per_unit=None, quote=g["quote"][first.start:end])
    return x


def wrong_company(x, case):
    """The manufacturer a repackager's label also prints."""
    for m in re.finditer(r"(?:manufactured|distributed|made|mfd\.?|marketed)\s+(?:by|for):?\s*([A-Z][^\n]{4,60})", case["text"], re.IGNORECASE):
        name = m.group(1).strip()
        if not _words(name) & _words(case["gold"]["labeler"] or ""):  # "Akorn, Inc." and "Akorn" are one company
            x["labeler"] = {"value": name, "quote": name}
            return x
    return None


MUST_CATCH = [unit_swap, unit_swap_and_quote, tenfold, fabricated_quote, number_cut_from_quote,
              denominator_dropped, ndc_transposed, contraindications_missing,
              contraindications_truncated, boxed_warning_missing, output_truncated, wrong_company]
# Deterministic checks prove a value is in the document, not that it is the right one. These are
# expected to escape; they are measured so the residual risk stays visible.
KNOWN_ESCAPES = [volume_lost, wrong_fact_real_quote, product_omitted, strength_omitted]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--cases", type=Path, required=True)
    ap.add_argument("--oracle-out", type=Path)
    args = ap.parse_args(argv)
    cases = [json.loads(line) for line in args.cases.open(encoding="utf-8")]
    oracles = [oracle(c) for c in cases]
    if args.oracle_out:
        args.oracle_out.write_text("".join(json.dumps(
            {"doc_id": c["doc_id"], "model": None, "extraction": o, "stop_reason": "end_turn"},
            ensure_ascii=False) + "\n" for c, o in zip(cases, oracles)), encoding="utf-8")

    bad = False
    clean = [(c, verify(o, c["text"], drawn_boxes=c.get("drawn_boxes"))) for c, o in zip(cases, oracles)]
    alarms = [(c, r) for c, r in clean if r.verdict is Verdict.DEAD_LETTER]
    print(f"clean oracle: {len(cases) - len(alarms)}/{len(cases)} accepted")
    for c, r in alarms:
        bad = True
        print(f"  blocked {c.get('file', c['doc_id'])}: " + "; ".join(f"{f.rule} {f.path}: {f.message}" for f in r.blocks()))

    usable = [(c, o) for (c, r), o in zip(clean, oracles) if r.verdict is not Verdict.DEAD_LETTER]
    print("\n| Fault | Applied | Caught | Rules |\n|---|---|---|---|")
    for fault in MUST_CATCH + KNOWN_ESCAPES:
        applied = caught = 0
        rules: dict[str, int] = defaultdict(int)
        for c, o in usable:
            x = fault(copy.deepcopy(o), c)
            if x is None:
                continue
            applied += 1
            r = verify(x, c["text"], stop_reason="max_tokens" if fault is output_truncated else "end_turn",
                       drawn_boxes=c.get("drawn_boxes"))
            if r.verdict is Verdict.DEAD_LETTER:
                caught += 1
                for rule in {f.rule for f in r.blocks()}:
                    rules[rule] += 1
            elif fault in MUST_CATCH:
                bad = True
                print(f"  ESCAPED {fault.__name__} on {c.get('file', c['doc_id'])}", file=sys.stderr)
        if fault in MUST_CATCH and not applied:
            bad = True
            print(f"  NOT EXERCISED {fault.__name__}", file=sys.stderr)
        tag = " (known escape)" if fault in KNOWN_ESCAPES else ""
        print(f"| {fault.__name__}{tag} | {applied} | {caught} | "
              f"{', '.join(f'{k} x{v}' for k, v in sorted(rules.items())) or '-'} |")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
