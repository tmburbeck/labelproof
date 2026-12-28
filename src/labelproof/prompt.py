"""The prompt. Its hash is stored on every run, so changing one character makes a different run."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from labelproof.models import Extraction

VERSION = "v6"
SYSTEM = (Path(__file__).parent / "prompts" / f"{VERSION}.md").read_text(encoding="utf-8")
MAX_DOSES = 10
NUMBER = r"^(([0-9]{1,3}(,[0-9]{3})+|[0-9]{1,7})(\.[0-9]{1,6})?|\.[0-9]{1,6}|([0-9]{1,3}-)?[0-9]/[0-9])$"
STRENGTH_UNITS = ["mcg", "mg", "g", "ng", "mEq", "mmol", "units", "%"]
STRENGTH_PER = ["mL", "L", "g", "mg", "hour", "day", "dose"]
DOSE_UNITS = [*STRENGTH_UNITS, "mL", "L"]
_BODY, _TIME = ["kg", "lb", "m2"], ["minute", "hour", "day", "week", "dose"]
DOSE_PER = [*_BODY, *_TIME, *(f"{b}/{t}" for b in _BODY for t in _TIME)]
# A unit is written as the label prints it, "mg/5 mL" or "mg/kg/day"; read() splits it. Asked for the parts one by one,
# small models invented a "per" that the label does not have.
STRENGTH_UNIT = rf"^({'|'.join(STRENGTH_UNITS)})(/([0-9.]{{1,6}} )?({'|'.join(STRENGTH_PER)}))?$"


def _schema() -> dict:
    """What the model writes: narrower than Extraction, which still checks what comes back.

    A number field holds only a number and a unit field only a known unit. This stops nonsense, not mistakes:
    a wrong but well-formed number is still caught by the guardrails.
    """
    schema = Extraction.model_json_schema()
    ingredient, dose = schema["$defs"]["Ingredient"], schema["$defs"]["Dose"]
    for model, fields in ((ingredient, ("per_value", "per_unit")), (dose, ("per_unit",))):
        for f in fields:
            del model["properties"][f]
            model["required"].remove(f)
    ingredient["properties"]["unit"]["pattern"] = STRENGTH_UNIT
    dose["properties"]["unit"]["enum"] = [*DOSE_UNITS, *(f"{u}/{p}" for u in DOSE_UNITS for p in DOSE_PER)]
    for field in (ingredient["properties"]["value"], dose["properties"]["low"], dose["properties"]["high"]["anyOf"][0]):
        field["pattern"] = NUMBER
    schema["properties"]["doses"]["maxItems"] = MAX_DOSES
    return schema


def read(raw: str) -> Extraction:
    """The model's answer as an Extraction. Raises ValueError, KeyError or TypeError when it is not one."""
    x = json.loads(raw)
    for p in x["products"]:
        for i in p["ingredients"]:
            if "per_unit" not in i:
                i["unit"], _, per = i["unit"].partition("/")
                value, _, unit = per.rpartition(" ")
                i["per_value"], i["per_unit"] = value or None, unit or None
    for d in x["doses"]:
        if "per_unit" not in d:
            d["unit"], _, per = d["unit"].partition("/")
            d["per_unit"] = per or None
    return Extraction.model_validate(x)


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
