"""The extraction contract. Used as the model's output schema and re-validated on receipt.

Numbers are strings so that "0.10" and "1,000" reach the validators exactly as the model wrote them.
Every claim carries a verbatim quote. Null means "the document does not state this".

Field order matters: a model writes fields in this order, so the quote comes before the numbers read from it.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Cited(_Strict):
    value: str
    quote: str


class Quoted(_Strict):
    quote: str


class Ingredient(_Strict):
    name: str
    quote: str
    value: str
    unit: str
    per_value: str | None
    per_unit: str | None


class Product(_Strict):
    name: Cited
    dosage_form: Cited | None
    routes: list[Cited]
    ndcs: list[Cited]
    ingredients: list[Ingredient]


class Dose(_Strict):
    quote: str
    low: str
    high: str | None
    unit: str
    per_unit: str | None


class Extraction(_Strict):
    labeler: Cited | None
    products: list[Product]
    boxed_warning: Quoted | None
    contraindications: list[Quoted]
    doses: list[Dose]
