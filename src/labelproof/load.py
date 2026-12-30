"""Load benchmark cases into PostgreSQL. Safe to repeat: existing rows are left alone.

    python -m labelproof.load --dsn postgresql://... --split dev --cases data/dev/pdf-cases.jsonl

Run as the schema owner. The worker role cannot write answer keys, by design.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import psycopg


def _parser(source: str) -> tuple[str, str]:
    """'pdfplumber 0.11.11' as name and version."""
    name, _, version = source.partition(" ")
    return name, version or "unknown"


def load(conn: psycopg.Connection, cases: Path, split: str) -> int:
    added = 0
    with conn.transaction(), cases.open(encoding="utf-8") as f:
        for line in f:
            c = json.loads(line)
            row = conn.execute(
                """INSERT INTO pipeline.documents (source, source_id, version, sha256, storage_uri)
                   VALUES ('dailymed', %s, %s, %s, %s) ON CONFLICT (source, source_id, version) DO NOTHING RETURNING id""",
                (c["doc_id"], c["version"], c["source_sha256"], f"dailymed/pdf/{c['doc_id']}.pdf")).fetchone()
            if row is None:
                same = conn.execute("SELECT sha256 FROM pipeline.documents WHERE source = 'dailymed' AND source_id = %s AND version = %s",
                                    (c["doc_id"], c["version"])).fetchone()
                if same[0] != c["source_sha256"]:
                    raise ValueError(f"{c['doc_id']} version {c['version']} is already loaded with different content")
                continue
            if c["text"] is not None:  # None: the PDF could not be read. The document is kept, and a run sends it to the dead-letter queue.
                conn.execute("INSERT INTO pipeline.document_texts (document_id, parser, parser_version, content, drawn_boxes) "
                             "VALUES (%s, %s, %s, %s, %s)",
                             (row[0], *_parser(c["text_source"]), c["text"], c.get("drawn_boxes") or []))
            conn.execute("INSERT INTO evals.answer_keys (document_id, split, stratum, gold, xml_sha256) VALUES (%s, %s, %s, %s, %s)",
                         (row[0], split, c["stratum"], json.dumps(c["gold"]), c["xml_sha256"]))
            added += 1
    return added


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dsn", required=True)
    ap.add_argument("--split", choices=("dev", "test"), required=True)
    ap.add_argument("--cases", type=Path, required=True)
    a = ap.parse_args()
    with psycopg.connect(a.dsn) as conn:
        print(f"{load(conn, a.cases, a.split)} documents added")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
