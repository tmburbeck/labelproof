"""Runs and the worker: claim, extract, verify, then accept or dead-letter.

Every model call is committed before its result is used, so a crash cannot hide one. The final verdict, findings and
job state are committed together. Stopping and starting again is safe: finished jobs are never repeated.
"""

from __future__ import annotations

import re
import subprocess
import time
from dataclasses import dataclass
from http.client import HTTPException

import psycopg
from psycopg.types.json import Jsonb
from psycopg.types.multirange import Int4Multirange
from psycopg.types.range import Int4Range

from labelproof import chunker, prompt
from labelproof.client import CallFailed, Reply, spend_guard
from labelproof.guardrails import RULESET_VERSION, Verdict, uncovered, verify
from labelproof.repair import repair
from labelproof.sections import pick

BREAKER_AFTER = 50
BREAKER_RATE = 0.5
# Text printed over other text comes out letter by letter. In 2,099 labels the scrambled ones reach 70% and the next highest is 16%.
SCRAMBLED_ABOVE = 0.3
STOPPED = {"max_tokens": "output_truncated", "refusal": "refusal", "schema_enforcement_failed": "schema_invalid"}


Spans = list[tuple[int, int]]


class RunMismatch(RuntimeError):
    pass


class RunStopped(RuntimeError):
    pass


def _git() -> tuple[str, bool]:
    def out(*a: str) -> str:
        return subprocess.run(["git", *a], capture_output=True, text=True, encoding="utf-8", check=True).stdout.strip()
    try:
        return out("rev-parse", "HEAD"), bool(out("status", "--porcelain", "--untracked-files=no"))
    except (OSError, subprocess.CalledProcessError):
        return "unknown", True


def _identity(client) -> dict:
    return {"model": client.model, "effort": getattr(client, "effort", None), "prompt_sha256": prompt.PROMPT_SHA256,
            "schema_sha256": prompt.SCHEMA_SHA256, "ruleset_version": RULESET_VERSION}


def _settings(client) -> dict:
    return {"backend": type(client).__name__, "context": client.context, "max_output": client.max_output}


def start_run(conn: psycopg.Connection, client, name: str, split: str, *, limit: int | None = None, max_attempts: int = 5,
              budget_usd: float = 0) -> int:
    """Create a run and queue its documents. Needs the schema owner: workers cannot read which split a label is in."""
    spend_guard(budget_usd)
    commit, dirty = _git()
    with conn.transaction():
        texts = conn.execute(
            # A document without a text is queued too: it must end in the dead-letter queue, not disappear.
            """SELECT d.id, t.parser, t.parser_version FROM pipeline.documents d
               JOIN evals.answer_keys k ON k.document_id = d.id LEFT JOIN pipeline.document_texts t ON t.document_id = d.id
               WHERE k.split = %s ORDER BY d.source_id LIMIT %s""", (split, limit)).fetchall()
        parsers = {t[1:] for t in texts if t[1]}
        if len(parsers) != 1:
            raise RunMismatch(f"a run needs documents from exactly one parser version, found {sorted(parsers) or 'no documents'}")
        i, (parser, version) = _identity(client), parsers.pop()
        run = conn.execute(
            """INSERT INTO pipeline.runs (name, model, effort, prompt_sha256, schema_sha256, ruleset_version, parser,
                 parser_version, git_commit, max_attempts, budget_usd, settings)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id""",
            (name, *i.values(), parser, version, commit, max_attempts, budget_usd,
             Jsonb(_settings(client) | {"uncommitted_changes": dirty, "split": split}))).fetchone()[0]
        conn.cursor().executemany("INSERT INTO pipeline.jobs (run_id, document_id) VALUES (%s, %s)", [(run, t[0]) for t in texts])
    return run


def single_letters(text: str) -> float:
    words = re.findall(r"[A-Za-z]+", text)
    return sum(len(w) == 1 for w in words) / len(words) if len(words) >= 50 else 0.0


def _body(text: str, spans: Spans) -> str:
    return prompt.GAP.join(text[a:b] for a, b in spans)


@dataclass
class Worker:
    conn: psycopg.Connection  # autocommit
    client: object
    run_id: int
    name: str
    lease_s: float = 2100  # longer than one model call may take

    def __post_init__(self) -> None:
        self.conn.execute("SET ROLE labelproof_worker")
        cols = [*_identity(self.client), "settings", "parser", "parser_version", "budget_usd"]
        row = self.conn.execute(f"SELECT {', '.join(cols)} FROM pipeline.runs WHERE id = %s", (self.run_id,)).fetchone()
        if row is None:
            raise RunMismatch(f"run {self.run_id} does not exist")
        run = dict(zip(cols, row, strict=True))
        now = _identity(self.client) | _settings(self.client)
        was = run | run["settings"]
        if changed := [k for k, v in now.items() if was.get(k) != v]:
            raise RunMismatch(f"{', '.join(changed)} changed since this run started. Start a new run instead.")
        spend_guard(run["budget_usd"])
        self.down = False
        self.parser, self.budget = (run["parser"], run["parser_version"]), run["budget_usd"]

    def work(self, *, max_jobs: int | None = None, poll_s: float = 5, on_done=lambda *a: None) -> int:
        """Work until the run has nothing left in flight. Returns the number of jobs this worker handled."""
        done = 0
        while max_jobs is None or done < max_jobs:
            self._breaker()
            job = self.conn.execute("SELECT id, document_id, attempt FROM pipeline.claim_jobs(%s, %s, 1, make_interval(secs => %s))",
                                    (self.run_id, self.name, self.lease_s)).fetchone()
            if job is None:
                left = self.conn.execute("SELECT count(*) FROM pipeline.jobs WHERE run_id = %s AND state IN ('queued', 'running')",
                                         (self.run_id,)).fetchone()[0]
                if not left:
                    return done
                time.sleep(poll_s)  # another worker is busy, or a retry is waiting out its delay
                continue
            start = time.monotonic()
            try:
                state, why = self.handle(*job)
            except KeyboardInterrupt:
                self._fail(job[0], job[2], CallFailed("api_error", "stopped by the operator", True))
                raise
            except psycopg.Error as e:
                if e.sqlstate != "LP001":
                    raise
                state, why = "lost", "the lease expired and another worker has the job"
            done += 1
            on_done(job[1], state, why, time.monotonic() - start)
            if self.down:
                raise RunStopped("the model server stopped answering. Start it again, then run the same command to continue.")
        return done

    def handle(self, job: int, document: int, attempt: int) -> tuple[str, str]:
        try:
            return self._extract(job, document, attempt)
        except CallFailed as e:
            # A schema failure is worth one retry. A guardrail failure is never retried: see SYSTEM.md section 6.
            if e.once or e.reason == "schema_invalid":
                e.retryable = e.retryable and attempt == 1
            # A dead server is not the label's fault. Without this, it would use up every label's attempts within seconds.
            # A server that is shutting down answers 503 to labels while its health check still says it is well.
            alive = getattr(self.client, "alive", None)
            self.down = e.reason == "api_error" and alive is not None and (
                (e.reply is not None and e.reply.http_status == 503) or not alive())
            return self._fail(job, attempt, e), str(e)

    def _extract(self, job: int, document: int, attempt: int) -> tuple[str, str]:
        row = self.conn.execute("SELECT id, content, drawn_boxes FROM pipeline.document_texts "
                                "WHERE document_id = %s AND (parser, parser_version) = (%s, %s)", (document, *self.parser)).fetchone()
        if row is None:
            raise CallFailed("parse_failed", "no text stored for this document", False)
        text_id, text, boxes = row
        if (share := single_letters(text)) > SCRAMBLED_ABOVE:
            raise CallFailed("parse_failed", f"the text is scrambled: {share:.0%} of its words are single letters", False)
        wanted = {q: pick(text, q, boxes) or [(0, len(text))] for q in prompt.QUESTIONS}
        chunks = self._chunks(job, text_id, text, wanted)
        parts = []
        for chunk, question, spans, n, total in chunks:
            self.conn.execute("SELECT pipeline.renew_lease(%s, %s, %s, make_interval(secs => %s))", (job, self.name, attempt, self.lease_s))
            raw = self._call(job, attempt, chunk, question, prompt.user_message(_body(text, spans), n, total))
            try:
                parts.append(prompt.read(raw, question))
            except (ValueError, KeyError, TypeError, AttributeError, RecursionError) as e:
                raise CallFailed("schema_invalid", str(e)[:300], True) from e
        merged, conflicts = chunker.merge(parts)
        repairs = repair(merged, text, boxes)
        payload = merged.model_dump()
        unsent = sum(uncovered(text, [s for _, asked, spans, *_ in chunks if asked == q for s in spans], need) for q, need in wanted.items())
        report = verify(payload, text, unsent=unsent, drawn_boxes=boxes, conflicts=conflicts)
        report.findings += repairs
        return self._finish(job, attempt, payload, report)

    def _chunks(self, job: int, text_id: int, text: str, wanted: dict[str, Spans]) -> list[tuple[int, str, Spans, int, int]]:
        """(chunk id, question, spans, n, of how many for this question): one request each."""
        def stored() -> list[tuple[int, str, Spans, int, int]]:
            return [(i, q, [(r.lower, r.upper) for r in spans], n, total) for i, q, spans, n, total in self.conn.execute(
                "SELECT id, question, spans, row_number() OVER w, count(*) OVER (PARTITION BY question) FROM pipeline.chunks "
                "WHERE job_id = %s WINDOW w AS (PARTITION BY question ORDER BY ordinal) ORDER BY ordinal", (job,)).fetchall()]
        if found := stored():
            return found  # a retry sends exactly what the first attempt sent
        limit = self.client.input_limit

        def fits(question: str, spans: Spans) -> bool:
            return self.client.count(prompt.SYSTEMS[question], prompt.user_message(_body(text, spans), 99, 99)) <= limit

        requests: list[tuple[str, Spans]] = []
        try:
            for q, spans in wanted.items():
                if fits(q, spans):
                    requests.append((q, spans))
                    continue
                for a, b in spans:
                    requests += [(q, [(a + s, a + e)]) for s, e in
                                 chunker.split(text[a:b], lambda s, e, a=a, q=q: fits(q, [(a + s, a + e)]))]
        except chunker.TooLarge as e:
            raise CallFailed("input_too_large", str(e), False) from e
        except (OSError, ValueError, KeyError, HTTPException) as e:  # the token counter is a server call
            raise CallFailed("api_error", f"counting tokens: {type(e).__name__}: {e}", True) from e
        with self.conn.transaction():
            for n, (q, spans) in enumerate(requests):
                self.conn.execute("INSERT INTO pipeline.chunks (job_id, document_text_id, ordinal, question, spans) VALUES (%s, %s, %s, %s, %s)",
                                  (job, text_id, n, q, Int4Multirange([Int4Range(*s) for s in spans])))
        return stored()

    def _call(self, job: int, attempt: int, chunk: int, question: str, user: str) -> str:
        if self.budget > 0:
            spent = self.conn.execute("SELECT cost_usd FROM pipeline.run_reconciliation WHERE run_id = %s", (self.run_id,)).fetchone()[0]
            if spent >= self.budget:
                raise CallFailed("budget_exceeded", f"${spent} spent of ${self.budget}", False)
        try:
            reply = self.client.call(prompt.SYSTEMS[question], user, prompt.SCHEMAS[question])
        except CallFailed as e:
            self._log(job, attempt, chunk, e.reply)
            raise
        self._log(job, attempt, chunk, reply)
        if reply.stop_reason != "end_turn":
            reason = STOPPED.get(reply.stop_reason, "api_error")
            raise CallFailed(reason, f"model stopped with {reply.stop_reason!r}", reason in ("schema_invalid", "api_error"), reply)
        return reply.text or ""

    def _log(self, job: int, attempt: int, chunk: int, r: Reply) -> None:
        self.conn.execute(
            """INSERT INTO pipeline.model_calls (job_id, chunk_id, attempt, model, request_id, http_status, stop_reason, input_tokens,
                 cache_write_tokens, cache_read_tokens, output_tokens, cost_usd, latency_ms, raw_output)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
            (job, chunk, attempt, r.model, r.request_id, r.http_status, r.stop_reason, r.input_tokens, r.cache_write_tokens,
             r.cache_read_tokens, r.output_tokens, r.cost_usd, r.latency_ms, r.text and r.text.replace("\0", "\ufffd")))

    def _finish(self, job: int, attempt: int, payload: dict, report) -> tuple[str, str]:
        try:
            with self.conn.transaction():
                # First, so a worker that lost its lease writes nothing.
                self.conn.execute("SELECT pipeline.renew_lease(%s, %s, %s, make_interval(secs => %s))", (job, self.name, attempt, self.lease_s))
                x = self.conn.execute(
                    "INSERT INTO pipeline.extractions (job_id, attempt, payload, ruleset_version, verdict, verified_at) "
                    "VALUES (%s, %s, %s, %s, %s, now()) RETURNING id",
                    (job, attempt, Jsonb(payload), RULESET_VERSION, report.verdict.value)).fetchone()[0]
                self.conn.cursor().executemany(
                    "INSERT INTO pipeline.findings (extraction_id, rule, severity, path, message) VALUES (%s, %s, %s, %s, %s)",
                    [(x, f.rule, f.severity.value, f.path, f.message.replace("\0", "\ufffd")) for f in report.findings])
                rules = sorted({f.rule for f in report.blocks()})
                if report.verdict is Verdict.ACCEPTED_WITHOUT_DOSES:
                    self.conn.execute("SELECT pipeline.accept_without_doses(%s, %s, %s, %s)", (job, self.name, attempt, Jsonb({"rules": rules})))
                    return report.verdict.value, "DOSES MISSING: " + ", ".join(rules)
                if report.verdict is not Verdict.DEAD_LETTER:
                    self.conn.execute("SELECT pipeline.accept_job(%s, %s, %s)", (job, self.name, attempt))
                    return "accepted", ", ".join(sorted({f.rule for f in report.findings}))
                self._fail(job, attempt, CallFailed("guardrail_block", ", ".join(rules), False), {"rules": rules})
                return "dead_letter", ", ".join(rules)
        except psycopg.DataError as e:  # PostgreSQL cannot store NUL characters in JSON
            raise CallFailed("schema_invalid", f"output cannot be stored: {e}", True) from e

    def _fail(self, job: int, attempt: int, e: CallFailed, detail: dict | None = None) -> str:
        detail = detail or {"error": e.message.replace("\0", "\ufffd")}
        return self.conn.execute("SELECT pipeline.fail_job(%s, %s, %s, %s, %s, %s)",
                                 (job, self.name, attempt, e.reason, Jsonb(detail), e.retryable)).fetchone()[0]

    def _breaker(self) -> None:
        """Stop when most of the first 50 finished jobs failed: the prompt or model is broken, not the labels."""
        n, dead = self.conn.execute(
            """SELECT count(*), count(*) FILTER (WHERE state = 'dead_letter') FROM
               (SELECT state FROM pipeline.jobs WHERE run_id = %s AND state IN ('accepted', 'accepted_without_doses', 'dead_letter')
                ORDER BY updated_at LIMIT %s) f""", (self.run_id, BREAKER_AFTER)).fetchone()
        waiting = self.conn.execute("SELECT EXISTS (SELECT 1 FROM pipeline.jobs WHERE run_id = %s AND state = 'queued')",
                                    (self.run_id,)).fetchone()[0]
        if waiting and n >= BREAKER_AFTER and dead / n > BREAKER_RATE:
            raise RunStopped(f"{dead} of the first {n} jobs were dead-lettered. The rest stay queued.")
