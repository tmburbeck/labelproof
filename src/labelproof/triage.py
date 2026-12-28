"""Work through the dead-letter queue. A correction must pass the same rules as the model's output."""

from __future__ import annotations

import json
import re

import psycopg
from psycopg.types.json import Jsonb

from labelproof.citations import Source
from labelproof.guardrails import verify


class Refused(ValueError):
    pass


def letters(conn: psycopg.Connection, run: str | None = None, status: str = "open") -> list[tuple]:
    return conn.execute(
        """SELECT l.id, r.name, d.source_id, l.reason, l.attempt, coalesce(l.detail->>'error', l.detail->>'rules', l.detail->>'last_error', '')
           FROM pipeline.dead_letters l JOIN pipeline.jobs j ON j.id = l.job_id JOIN pipeline.runs r ON r.id = j.run_id
           JOIN pipeline.documents d ON d.id = j.document_id
           WHERE l.status = %s AND (%s::text IS NULL OR r.name = %s) ORDER BY l.reason, l.id""", (status, run, run)).fetchall()


def _source(conn: psycopg.Connection, letter: int) -> tuple[str, list[str]]:
    row = conn.execute(
        """SELECT t.content, t.drawn_boxes FROM pipeline.dead_letters l JOIN pipeline.jobs j ON j.id = l.job_id
           JOIN pipeline.runs r ON r.id = j.run_id JOIN pipeline.document_texts t ON t.document_id = j.document_id
             AND (t.parser, t.parser_version) = (r.parser, r.parser_version) WHERE l.id = %s""", (letter,)).fetchone()
    if row is None:
        raise Refused(f"dead letter {letter} does not exist, or its document has no text")
    return row


def _at(payload, path: str):
    """The claim a finding points at: 'products[0].ingredients[1]'."""
    for name, index in re.findall(r"([a-z_]+)|\[(\d+)\]", path):
        try:
            payload = payload[name] if name else payload[int(index)]
        except (KeyError, IndexError, TypeError):
            return None
    return payload


def evidence(text: str, claim) -> str:
    """The claim's quote in context, or the closest place its opening words occur."""
    quote = claim.get("quote") if isinstance(claim, dict) else None
    if not quote:
        return ""
    source, words = Source(text), quote.split()
    for n in range(len(words), 0, -1):
        if m := source.find(" ".join(words[:n])):
            around = " ".join(text[max(0, m.start - 80):m.end + 80].split())
            return f"{'in source' if n == len(words) else f'only the first {n} of {len(words)} words are in the source'}: ...{around}..."
    return "no part of the quote is in the source"


def show(conn: psycopg.Connection, letter: int) -> str:
    text, _ = _source(conn, letter)
    reason, status, detail, extraction, doc, uri = conn.execute(
        """SELECT l.reason, l.status, l.detail, l.extraction_id, d.source_id, d.storage_uri FROM pipeline.dead_letters l
           JOIN pipeline.jobs j ON j.id = l.job_id JOIN pipeline.documents d ON d.id = j.document_id WHERE l.id = %s""",
        (letter,)).fetchone()
    out = [f"Letter {letter} ({status}): {reason}", f"Document {doc}, {uri}", f"Detail {json.dumps(detail)}"]
    if extraction:
        payload = conn.execute("SELECT payload FROM pipeline.extractions WHERE id = %s", (extraction,)).fetchone()[0]
        for rule, severity, path, message in conn.execute(
                "SELECT rule, severity, path, message FROM pipeline.findings WHERE extraction_id = %s ORDER BY severity, id", (extraction,)):
            claim = _at(payload, path)
            out += ["", f"[{severity}] {rule} {path}: {message}"]
            if claim:
                out += [f"  claim: {json.dumps(claim, ensure_ascii=False)[:300]}", f"  {evidence(text, claim)}"]
    return "\n".join(out)


def payload(conn: psycopg.Connection, letter: int) -> dict | None:
    """The extraction as it stands, to edit into a correction."""
    row = conn.execute("SELECT e.payload FROM pipeline.dead_letters l JOIN pipeline.extractions e ON e.id = l.extraction_id "
                       "WHERE l.id = %s", (letter,)).fetchone()
    return row and row[0]


def resolve(conn: psycopg.Connection, letter: int, status: str, by: str, note: str, correction: dict | None = None) -> None:
    if not by.strip() or not note.strip():
        raise Refused("a resolution needs a name and a reason")
    if status == "corrected":
        text, boxes = _source(conn, letter)
        if blocks := verify(correction, text, drawn_boxes=boxes).blocks():
            raise Refused("the correction fails verification:\n" + "\n".join(f"  {f.rule} {f.path}: {f.message}" for f in blocks))
    conn.execute("SELECT pipeline.resolve_dead_letter(%s, %s, %s, %s, %s)",
                 (letter, status, by, note, None if correction is None else Jsonb(correction)))
