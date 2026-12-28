"""The prompt. Its hash is stored on every run, so changing one character makes a different run."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from labelproof.models import Extraction

VERSION = "v4"
SYSTEM = (Path(__file__).parent / "prompts" / f"{VERSION}.md").read_text(encoding="utf-8")
MAX_DOSES = 10
NUMBER = r"^(([0-9]{1,3}(,[0-9]{3})+|[0-9]{1,7})(\.[0-9]{1,6})?|\.[0-9]{1,6}|([0-9]{1,3}-)?[0-9]/[0-9])$"
_STRENGTH = ["ng", "mcg", "mg", "g", "kg", "mEq", "mmol", "units", "%"]
_TIME = ["minute", "hour", "day", "week", "dose"]
UNITS = {
    ("Ingredient", "unit"): _STRENGTH,
    ("Ingredient", "per_unit"): ["mL", "L", "mg", "g", *_TIME],
    ("Dose", "unit"): [*(u for u in _STRENGTH if u != "kg"), "mL", "L"],  # kg is a body weight
    ("Dose", "per_unit"): [*_TIME, *(b + t for b in ("kg", "m2") for t in ("", *("/" + t for t in _TIME)))],
}


def _schema() -> dict:
    """What the model may write: narrower than Extraction, which still checks what comes back.

    A number field holds only a number and a unit field only a known unit. This stops nonsense, not mistakes:
    a wrong but well-formed number is still caught by the guardrails.
    """
    schema = Extraction.model_json_schema()
    defs = schema["$defs"]

    def narrow(model: str, name: str, limit: dict) -> None:
        field = defs[model]["properties"][name]
        next(o for o in field.get("anyOf", [field]) if o["type"] == "string").update(limit)

    for model, name in (("Ingredient", "value"), ("Ingredient", "per_value"), ("Dose", "low"), ("Dose", "high")):
        narrow(model, name, {"pattern": NUMBER})
    for (model, name), words in UNITS.items():
        narrow(model, name, {"enum": words})
    schema["properties"]["doses"]["maxItems"] = MAX_DOSES
    return schema


SCHEMA = _schema()
PART = "This is part {n} of {total} of a longer label. Extract only what this part says; null and empty lists are normal here.\n"


def user_message(text: str, n: int = 1, total: int = 1) -> str:
    """The label as delimited data. '<|' starts a control token in most local models, so it is broken up.

    A quote that spans the change fails its citation check, which blocks the record: the safe direction.
    """
    body = text.replace("<|", "< |").replace("</label>", "< /label>")
    return (PART.format(n=n, total=total) if total > 1 else "") + f"<label>\n{body}\n</label>"


def _sha(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()


PROMPT_SHA256 = _sha(SYSTEM + PART)
SCHEMA_SHA256 = _sha(json.dumps(SCHEMA, sort_keys=True))
