"""Score extractions against the hidden answer key.

Two separate questions, never merged into one number:
  1. How good is the extractor?   precision / recall / F1 per field, over every document.
  2. What gets past verification? wrong values and omissions inside ACCEPTED documents only.
"""

from __future__ import annotations

import json
import random
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from decimal import Decimal
from itertools import pairwise
from math import sqrt

from pydantic import ValidationError

from .guardrails import RULESET_VERSION, Verdict, _words, verify
from .models import Extraction
from .ndc import NDC_RE, printed_in_pieces, product_ndc
from .units import Mention, Quantity, UnitError, equivalent, find_quantities, lookup, parse_number

SCORER_VERSION = "2"  # frozen for the benchmark; 1 is what strict=True still computes

CORRECT = "correct"
MISSING = "missing"
UNIT_ERROR = "unit_error"  # right digits, wrong unit, or off by a power of 1000
VALUE_ERROR = "value_error"  # right ingredient, wrong strength
SPURIOUS_GROUNDED = "spurious_grounded"  # not in the key, but the document does say it
SPURIOUS_UNGROUNDED = "spurious_ungrounded"  # in neither: a hallucination
UNANSWERABLE = "unanswerable"  # in the key, but absent from the text the pipeline was given
UNSETTLED = "unsettled"  # the label prints the record's strength and never prints the key's: a person has to decide

WRONG = {UNIT_ERROR, VALUE_ERROR, SPURIOUS_UNGROUNDED}
CI_RECALL_FLOOR = 0.90
FIELDS = ("ingredient_strength", "ndc", "labeler", "dosage_form", "route", "boxed_warning")


_CONTAINER = r"(?:vials?|packets?|sachets?|pouch(?:es)?|ampu?ls?|ampoules?)\b"
_KIND = r"(?:[A-Za-z-]+\s+){0,4}?"  # "single dose glass"
_PER_CONTAINER = re.compile(rf"[*\u2020]?\s*(?:[A-Za-z][A-Za-z\s-]{{0,40}}?\s)?(?:per|in\s+each)\s+{_KIND}{_CONTAINER}", re.IGNORECASE)
_CONTAINER_HOLDS = re.compile(rf"\b{_CONTAINER}\s+(?:that\s+)?contain(?:s|ing)\s+$", re.IGNORECASE)
_ENDS_IN_CONTAINER = re.compile(rf"{_CONTAINER}$", re.IGNORECASE)  # "150 mg per vial" is read as one amount, "per vial" included
_SENTENCE = re.compile(r"[.!?]\s+(?=[A-Z])")
MIX_TOLERANCE = Decimal("0.02")  # mixing tables round: 330 mg/mL x 3 mL = 990 mg for a 1 gram vial
MIX_NEAR = 80
SALT_GAP = 60
_SALT_LINK = re.compile(r"\b(?:equivalent\s+to|equal\s+to|present\s+as|as)\b", re.IGNORECASE)
_NAME_ENDS = re.compile(r"\s*(?:[,;:.()\[\]*]|free\s+(?:acid|base)\b|base\b|per\b|$)", re.IGNORECASE)


@dataclass(frozen=True)
class Item:
    field: str
    status: str
    gold: str | None
    predicted: str | None


def _q(value: str, unit: str, per_value: str | None, per_unit: str | None) -> Quantity | None:
    try:
        q = Quantity(parse_number(value), unit, parse_number(per_value) if per_value else None, per_unit)
        q.canonical()
        return q
    except (UnitError, ZeroDivisionError):
        return None


def _same_ingredient(predicted: str, names: list[str]) -> bool:
    drop = {"usp", "nf", "hcl"}
    p = _words(predicted.lower().replace("hcl", "hydrochloride")) - drop
    return any(p == _words(n) - drop for n in names) or any(
        p and (p <= _words(n) or _words(n) <= p) for n in names)


def _container_holds(text: str, mentions: list[Mention], key: Quantity, said: Quantity, strict: bool = False) -> bool:
    """ "1 gram" for a key of 330 mg/mL is right only if the label proves that one container holds 1 gram in total.

    Two proofs are needed. The label says so: "1 gram per vial", "vial containing 1 gram". And it fits the key: the key gives the same amount
    (150 mg/5 mL, 5 g/5 g), or the label's mixing table prints the key's concentration beside a volume that multiplies up to the amount.
    """
    if not strict and said.per_unit == "each" and said.per_value in (None, 1):
        said = Quantity(said.value, said.unit)  # "10 mg/vial"
    if said.per_unit or not key.per_unit or lookup(key.unit).dimension != "mass" or lookup(said.unit).dimension != "mass":
        return False

    def grams(q: Quantity) -> Decimal:
        return q.value * lookup(q.unit).factor

    amount = grams(said)
    same = [m for m in mentions if lookup(m.quantity.unit).dimension == "mass" and grams(m.quantity) == amount
            and (m.quantity.per_unit in (None, "each"))]
    if not any(_PER_CONTAINER.match(text, m.end) or _ENDS_IN_CONTAINER.search(text[m.start:m.end]) or _CONTAINER_HOLDS.search(text[max(0, m.start - 60):m.start]) for m in same):
        return False
    if grams(key) == amount:
        return True
    for c in mentions:
        if not (c.quantity.per_unit in ("mL", "L") and equivalent(c.quantity, key)):
            continue
        # "Transfer 5 mL to the vial ... a solution yielding 2 mg/mL": the added volume and the result stand in one sentence.
        begin = max((m.end() for m in _SENTENCE.finditer(text, 0, c.start)), default=0)
        added = [m.quantity for m in mentions if begin <= m.start < c.start and lookup(m.quantity.unit).dimension == "volume" and not m.quantity.per_unit]
        if not strict and len(added) == 1 and re.search(r"\bvials?\b", text[begin:c.start], re.IGNORECASE) and _multiplies(c.quantity, added[0], amount):
            return True
        near = [m for m in mentions if m is not c and m.quantity.per_unit is None and abs(m.start - c.start) <= MIX_NEAR]
        volumes = [m.quantity for m in near if lookup(m.quantity.unit).dimension == "volume"]
        if not any(m in near for m in same):
            continue
        if any(_multiplies(c.quantity, v, amount) for v in volumes):
            return True
    return False


def _multiplies(concentration: Quantity, volume: Quantity, amount: Decimal) -> bool:
    per_ml = concentration.value * lookup(concentration.unit).factor / ((concentration.per_value or 1) * lookup(concentration.per_unit).factor)
    return abs(per_ml * volume.value * lookup(volume.unit).factor - amount) <= MIX_TOLERANCE * amount


def _named(text: str, m: Mention, name: str) -> bool:
    """The label ties this amount to exactly this name: "clemastine 0.5 mg", "0.7 mg bromfenac free acid", but not "0.67 mg clemastine fumarate"."""
    words = r"\W+".join(map(re.escape, re.findall(r"[\w-]+", name)))
    if not words:
        return False
    if re.search(rf"(?<![\w-]){words}(?:,?\s+USP)?[\s:,]*$", text[max(0, m.start - 120):m.start], re.IGNORECASE):
        return True
    after = re.match(rf"\s*(?:of\s+)?{words}(?:,?\s+USP)?(?![\w-])", text[m.end:m.end + 120], re.IGNORECASE)
    return bool(after and _NAME_ENDS.match(text, m.end + after.end()))


def _other_form(text: str, mentions: list[Mention], names: list[str], key: Quantity, name: str, said: Quantity) -> bool:
    """The key gives the salt and the record the base, or the reverse. Right only if the label equates the two amounts and ties the record's to its name.

    "clemastine 0.5 mg (present as clemastine fumarate 0.67 mg)" proves clemastine 0.5 mg, not clemastine fumarate 0.5 mg.
    """
    def is_said(m: Mention) -> bool:
        return equivalent(m.quantity, said) and _named(text, m, name)

    for a, b in pairwise(m for m in mentions if lookup(m.quantity.unit).dimension != "volume"):
        between = text[a.end:b.start]
        if len(between) > SALT_GAP or _SENTENCE.search(between) or not _SALT_LINK.search(between):
            continue
        for mine, other in ((a, b), (b, a)):
            if is_said(mine) and equivalent(other.quantity, key) and any(_named(text, other, n) for n in names):
                return True
    return False


def _score_strengths(gold: list[dict], x: Extraction, text: str, forms: list[str], strict: bool = False) -> list[Item]:
    items: list[Item] = []
    found = find_quantities(text)
    # A liquid is sold by its concentration, so 10 mg for 10 mg/mL stays an error even if the vial does hold 10 mg.
    dry = any(w in f.upper() for f in forms for w in ("POWDER", "GRANULE"))
    mentions = [m.quantity for m in found]

    def in_text(q: Quantity | None) -> bool:
        return q is not None and any(equivalent(m, q) for m in mentions)

    keys = [(g["names"], _q(g["value"], g["unit"], g["per_value"], g["per_unit"])) for g in gold]
    preds: list[tuple[str, Quantity | None, str]] = []
    for p in x.products:
        for i in p.ingredients:
            entry = (i.name, _q(i.value, i.unit, i.per_value, i.per_unit),
                     f"{i.name} {i.value} {i.unit}" + (f"/{i.per_value or ''} {i.per_unit}" if i.per_unit else ""))
            if entry not in preds:
                preds.append(entry)

    open_keys, open_preds = [], list(preds)
    for names, q in keys:
        label = f"{names[0]} {q}"
        mine = [p for p in open_preds if _same_ingredient(p[0], names) and p[1] and q]
        hit = next((p for p in mine if equivalent(p[1], q)), None) or next(
            (p for p in mine if (dry and _container_holds(text, found, q, p[1], strict)) or
             (not strict and _other_form(text, found, names, q, p[0], p[1]))), None)
        if hit:
            open_preds.remove(hit)
            items.append(Item("ingredient_strength", CORRECT, label, hit[2]))
        else:
            open_keys.append((names, q, label))
    # A leftover key and a leftover prediction for the same ingredient are one error, not two.
    for names, q, label in open_keys:
        near = next((p for p in open_preds if _same_ingredient(p[0], names)), None)
        if near:
            open_preds.remove(near)
            status = _strength_error(q, near[1])
            if not strict and status == VALUE_ERROR and q and not in_text(q) and in_text(near[1]):
                status = UNSETTLED
            items.append(Item("ingredient_strength", status, label, near[2]))
        elif in_text(q):
            items.append(Item("ingredient_strength", MISSING, label, None))
        else:
            items.append(Item("ingredient_strength", UNANSWERABLE, label, None))
    for name, q, shown in open_preds:
        grounded = in_text(q) and _words(name) <= _words(text)
        items.append(Item("ingredient_strength",
                          SPURIOUS_GROUNDED if grounded else SPURIOUS_UNGROUNDED, None, shown))
    return items


def _strength_error(gold: Quantity | None, pred: Quantity | None) -> str:
    if gold is None or pred is None:
        return VALUE_ERROR
    if gold.value == pred.value and lookup(gold.unit) != lookup(pred.unit):
        return UNIT_ERROR
    a, b = gold.canonical(), pred.canonical()
    if a[0] == b[0] and a[2] and b[2]:
        ratio = max(a[2] / b[2], b[2] / a[2])
        if ratio in (Decimal(1000), Decimal(1000000)):
            return UNIT_ERROR
    return VALUE_ERROR


def _score_set(field: str, gold: set[str], pred: set[str], answerable) -> list[Item]:
    items = [Item(field, CORRECT, g, g) for g in sorted(gold & pred)]
    items += [Item(field, MISSING if answerable(g) else UNANSWERABLE, g, None) for g in sorted(gold - pred)]
    items += [Item(field, SPURIOUS_GROUNDED if answerable(p) else SPURIOUS_UNGROUNDED, None, p)
              for p in sorted(pred - gold)]
    return items


_FORM_MODIFIERS = {"film", "coated", "extended", "delayed", "release", "for", "chewable", "oral"}
_ROUTE_WORDS = {"intranasal": "nasal"}
_CROSS_REFERENCE = re.compile(r"[\[(]\s*see\b(?:[^\[\]()]|\([^()]*\))*[\])]", re.IGNORECASE)  # "[see Warnings (5.2)]" is not a contraindication
_COMPANY = {"inc", "llc", "ltd", "limited", "corp", "corporation", "company", "co", "usa", "pharmaceuticals"}


def _singular(words: set[str]) -> set[str]:
    return {w[:-1] if w.endswith("s") and len(w) > 3 else w for w in words}


def _score_one_of(field: str, gold: list[str], preds: list[str], text: str, key) -> list[Item]:
    """Fields whose key uses a controlled vocabulary ("TABLET, FILM COATED") and whose label text
    does not ("tablets"). A key entry is met when its significant words overlap a prediction."""
    items, used = [], set()
    text_words = _singular(_words(text))
    for g in gold:
        want = key(g)
        hit = next((p for p in preds if want & key(p)), None)
        if hit:
            used.add(hit)
            items.append(Item(field, CORRECT, g, hit))
        else:
            items.append(Item(field, MISSING if want & text_words else UNANSWERABLE, g, None))
    for p in dict.fromkeys(preds):
        if p not in used and not any(key(g) & key(p) for g in gold):
            items.append(Item(field, SPURIOUS_GROUNDED if key(p) <= text_words else SPURIOUS_UNGROUNDED, None, p))
    return items


def _score_labeler(gold: str | None, pred: str | None, text: str) -> list[Item]:
    def key(s: str) -> set[str]:
        return (_words(s) - _COMPANY) or _words(s)

    if gold is None:
        return []
    want = key(gold)
    here = re.search(r"\W+".join(map(re.escape, re.findall(r"\w+", gold)[:2])), text, re.IGNORECASE) is not None
    if pred is None:
        return [Item("labeler", MISSING if here else UNANSWERABLE, gold, None)]
    if want <= key(pred) or key(pred) <= want:
        return [Item("labeler", CORRECT, gold, pred)]
    # Naming the manufacturer when the key wants the repackager is a wrong value if the
    # repackager is in the text, and unanswerable if it is not.
    if here:
        return [Item("labeler", VALUE_ERROR, gold, pred)]
    return [Item("labeler", UNANSWERABLE, gold, pred)]


def _norm_products(ndcs) -> set[str]:
    out = set()
    for n in ndcs:
        try:
            out.add(product_ndc(n))
        except ValueError:
            out.add(f"invalid:{n}")
    return out


def text_recall(gold: str, quotes: list[str]) -> float | None:
    """Share of the answer key's words that the quotes contain, counting repeats."""
    want = Counter(re.findall(r"[a-z0-9]+", gold.lower()))
    if not want:
        return None
    got = Counter(re.findall(r"[a-z0-9]+", " ".join(quotes).lower()))
    return sum((want & got).values()) / sum(want.values())


def score_document(case: dict, pred: dict | None, strict: bool = False) -> dict:
    """strict compares with the key as it was before 2026-12-29: no salts, mixing sentences, unsettled items or cross-references."""
    gold, text = case["gold"], case["text"]
    if pred is None:
        x, report = None, None
        outcome = "no_output"
    else:
        report = verify(pred.get("extraction"), text, stop_reason=pred.get("stop_reason", "end_turn"),
                        drawn_boxes=case.get("drawn_boxes"))
        # The pipeline can dead-letter for reasons a second look at the output cannot see, such as conflicting parts.
        if pred.get("dead_letter") or report.verdict is Verdict.DEAD_LETTER:
            outcome = "dead_letter"
        else:
            outcome = "accepted_without_doses" if report.verdict is Verdict.ACCEPTED_WITHOUT_DOSES else "accepted"
        try:
            raw = pred.get("extraction")
            x = Extraction.model_validate(json.loads(raw) if isinstance(raw, str) else raw)
        except (json.JSONDecodeError, ValidationError):
            x = None
    unusable = x is None
    x = x or Extraction(labeler=None, products=[], boxed_warning=None, contraindications=[], doses=[])

    items = _score_strengths(gold["ingredients"], x, text, gold["dosage_forms"], strict)
    claimed = [n.value for p in x.products for n in p.ndcs]
    text_ndcs = _norm_products(NDC_RE.findall(text) + [n for n in claimed if printed_in_pieces(n, text)])
    items += _score_set("ndc", _norm_products(gold["ndcs"]),
                        _norm_products(claimed), text_ndcs.__contains__)
    items += _score_labeler(gold["labeler"], x.labeler.value if x.labeler else None, text)
    items += _score_one_of("dosage_form", gold["dosage_forms"],
                           [p.dosage_form.value for p in x.products if p.dosage_form], text,
                           lambda s: _singular(_words(s)) - _FORM_MODIFIERS or _singular(_words(s)))
    items += _score_one_of("route", gold["routes"], [r.value for p in x.products for r in p.routes], text,
                           lambda s: {w if strict else _ROUTE_WORDS.get(w, w) for w in _words(s)} - {"for", "use", "administration", "only"})
    if gold["boxed_warning"]:
        items.append(Item("boxed_warning", CORRECT if x.boxed_warning else MISSING, "present", None))
    elif x.boxed_warning:
        items.append(Item("boxed_warning", SPURIOUS_UNGROUNDED, None, "present"))

    listed = gold["contraindications"] if strict else _CROSS_REFERENCE.sub(" ", gold["contraindications"])
    ci = text_recall(listed, [q.quote for q in x.contraindications])
    return {
        "doc_id": case["doc_id"], "outcome": outcome, "unusable": unusable, "items": items,
        "contraindications_recall": ci,
        "wrong": any(i.status in WRONG for i in items),
        "unsettled": any(i.status == UNSETTLED for i in items),
        "omission": any(i.status == MISSING for i in items) or (ci is not None and ci < CI_RECALL_FLOOR),
        "rules": sorted({f.rule for f in report.blocks()}) if report else [],
        "usage": (pred or {}).get("usage") or {}, "latency_ms": (pred or {}).get("latency_ms"),
    }


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n == 0:
        return 0.0, 1.0
    p = k / n
    centre, half = p + z * z / (2 * n), z * sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return max(0.0, (centre - half) / (1 + z * z / n)), min(1.0, (centre + half) / (1 + z * z / n))


def _prf(counts: Counter) -> tuple[float | None, float | None, float | None]:
    c = counts[CORRECT]
    wrong = sum(counts[s] for s in WRONG) + counts[UNSETTLED]  # never flatters the model
    missed = counts[MISSING] + counts[UNIT_ERROR] + counts[VALUE_ERROR] + counts[UNSETTLED]
    p = c / (c + wrong) if c + wrong else None
    r = c / (c + missed) if c + missed else None
    f = 2 * p * r / (p + r) if p and r else (0.0 if p is not None or r is not None else None)
    return p, r, f


def _bootstrap_f1(docs: list[dict], field: str, rounds: int = 1000, seed: int = 20260101):
    """95% interval, resampling whole documents: errors within a label are not independent."""
    per_doc = [Counter(i.status for i in d["items"] if i.field == field) for d in docs]
    rng = random.Random(seed)
    values = []
    for _ in range(rounds):
        f = _prf(sum((rng.choice(per_doc) for _ in per_doc), Counter()))[2]
        if f is not None:
            values.append(f)
    values.sort()
    return [values[int(0.025 * len(values))], values[int(0.975 * len(values)) - 1]] if values else None


def _percentile(xs: list[float], p: float) -> float | None:
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(p * len(xs)))] if xs else None


def cost_usd(usage: dict, price: dict) -> float:
    """Price one request. Prices are USD per million tokens."""
    prompt = sum(usage.get(k) or 0 for k in
                 ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"))
    long = price.get("long_prompt")
    if long and prompt > long["above_tokens"]:
        price = long
    total = (Decimal(usage.get("input_tokens") or 0) * Decimal(str(price["input"]))
             + Decimal(usage.get("output_tokens") or 0) * Decimal(str(price["output"]))
             + Decimal(usage.get("cache_creation_input_tokens") or 0) * Decimal(str(price["cache_write_5m"]))
             + Decimal(usage.get("cache_read_input_tokens") or 0) * Decimal(str(price["cache_read"])))
    if usage.get("batch"):
        total /= 2
    return float(total / 1_000_000)


def score_run(cases: list[dict], preds: dict[str, dict], price: dict | None = None) -> dict:
    unknown = sorted(set(preds) - {c["doc_id"] for c in cases})
    if unknown:
        raise ValueError(f"{len(unknown)} predictions have no benchmark case, e.g. {unknown[0]}")
    docs = [score_document(c, preds.get(c["doc_id"])) for c in cases]
    n = len(docs)
    outcomes = Counter(d["outcome"] for d in docs)
    accepted = [d for d in docs if d["outcome"] == "accepted"]
    partial = [d for d in docs if d["outcome"] == "accepted_without_doses"]
    released = accepted + partial  # an error is just as silent in a record whose doses are missing
    dead = [d for d in docs if d["outcome"] == "dead_letter"]

    fields = {}
    for name in FIELDS:
        counts = Counter(i.status for d in docs for i in d["items"] if i.field == name)
        p, r, f = _prf(counts)
        fields[name] = {"precision": p, "recall": r, "f1": f, "f1_ci95": _bootstrap_f1(docs, name),
                        "counts": dict(sorted(counts.items()))}
    recalls = [d["contraindications_recall"] for d in docs if d["contraindications_recall"] is not None]
    silent = sum(d["wrong"] for d in released)
    unsettled = sum(d["unsettled"] and not d["wrong"] for d in released)
    omitted = sum(d["omission"] and not d["wrong"] for d in released)
    old = [d for d in (score_document(c, preds.get(c["doc_id"]), strict=True) for c in cases) if d["outcome"].startswith("accepted")]
    rules: Counter = Counter(r for d in dead for r in d["rules"])
    latencies = [d["latency_ms"] for d in docs if d["latency_ms"] is not None]
    usages = [d["usage"] for d in docs if d["usage"]]

    by_error: dict[str, Counter] = defaultdict(Counter)
    for d in docs:
        for i in d["items"]:
            if i.status in WRONG or i.status == MISSING:
                by_error[i.status][d["outcome"]] += 1

    return {
        "ruleset": RULESET_VERSION,
        "scorer": SCORER_VERSION,
        "documents": n,
        "outcomes": {k: outcomes[k] for k in ("accepted", "accepted_without_doses", "dead_letter", "no_output")},
        "verification": {
            "accept_rate": len(accepted) / n if n else None,
            "without_doses_rate": len(partial) / n if n else None,  # never added to the accept rate
            "silent_wrong_docs": silent,
            "silent_wrong_rate": silent / len(released) if released else None,
            "silent_wrong_ci95": list(wilson(silent, len(released))),
            "unsettled_docs": unsettled,  # released, and neither right nor wrong until a person reads the label
            "wrong_or_unsettled_ci95": list(wilson(silent + unsettled, len(released))),
            "strict": {"silent_wrong_docs": sum(d["wrong"] for d in old), "silent_omission_docs": sum(d["omission"] and not d["wrong"] for d in old),
                       "silent_wrong_ci95": list(wilson(sum(d["wrong"] for d in old), len(old)))},
            "silent_omission_docs": omitted,
            "silent_omission_rate": omitted / len(released) if released else None,
            "caught_docs": sum(d["wrong"] or d["unsettled"] or d["omission"] or d["unusable"] for d in dead),
            "false_alarm_docs": sum(not (d["wrong"] or d["unsettled"] or d["omission"] or d["unusable"]) for d in dead),
            "blocking_rules": dict(rules.most_common()),
            "errors_by_outcome": {k: dict(v) for k, v in sorted(by_error.items())},
        },
        "fields": fields,
        "contraindications_recall": sum(recalls) / len(recalls) if recalls else None,
        "latency_ms": {"p50": _percentile(latencies, 0.50), "p95": _percentile(latencies, 0.95)},
        "tokens": {k: sum(u.get(k) or 0 for u in usages) for k in
                   ("input_tokens", "output_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")},
        "cost_usd": sum(cost_usd(u, price) for u in usages) if price and usages else None,
        "failures": [
            {"doc_id": d["doc_id"], "outcome": d["outcome"], "rules": d["rules"],
             "errors": [vars(i) for i in d["items"] if i.status in WRONG or i.status in (MISSING, UNSETTLED)]}
            for d in docs if d["wrong"] or d["unsettled"] or d["omission"] or d["outcome"] != "accepted"],
    }
