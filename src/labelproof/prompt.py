"""The prompt. Its hash is stored on every run, so changing one character makes a different run."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from labelproof.models import Extraction

VERSION = "v3"
SYSTEM = (Path(__file__).parent / "prompts" / f"{VERSION}.md").read_text(encoding="utf-8")
SCHEMA = Extraction.model_json_schema()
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
