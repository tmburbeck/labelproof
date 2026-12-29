-- labelproof schema. PostgreSQL 15+. Explained in docs/architecture/SYSTEM.md, section 5.
-- Apply once to an empty database, as a role that may create roles.
BEGIN;

DO $$ BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'labelproof_worker') THEN
    CREATE ROLE labelproof_worker NOLOGIN;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'labelproof_scorer') THEN
    CREATE ROLE labelproof_scorer NOLOGIN;
  END IF;
END $$;

CREATE SCHEMA pipeline;
CREATE SCHEMA evals;

------------------------------------------------------------------------------------------------
-- Inputs: immutable, content-addressed
------------------------------------------------------------------------------------------------
CREATE TABLE pipeline.documents (
  id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  source       text NOT NULL CHECK (source IN ('dailymed', 'pmc')),
  source_id    text NOT NULL,                       -- SPL set id, or PMCID
  version      text NOT NULL,
  sha256       text NOT NULL CHECK (sha256 ~ '^[0-9a-f]{64}$'),
  storage_uri  text NOT NULL,                       -- the PDF; bytes live outside the database
  retrieved_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (source, source_id, version)
);

CREATE TABLE pipeline.document_texts (
  id             bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  document_id    bigint NOT NULL REFERENCES pipeline.documents,
  parser         text NOT NULL,
  parser_version text NOT NULL,
  content        text NOT NULL CHECK (content <> ''),
  drawn_boxes    text[] NOT NULL DEFAULT '{}',  -- text inside boxes drawn on the page, which content does not show
  created_at     timestamptz NOT NULL DEFAULT now(),
  UNIQUE (document_id, parser, parser_version)
);

------------------------------------------------------------------------------------------------
-- Work
------------------------------------------------------------------------------------------------
CREATE TABLE pipeline.runs (
  id              bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  name            text NOT NULL UNIQUE,
  model           text NOT NULL,
  effort          text CHECK (effort IN ('low', 'medium', 'high', 'xhigh', 'max')),  -- null for local models
  prompt_sha256   text NOT NULL,
  schema_sha256   text NOT NULL,
  ruleset_version text NOT NULL,
  parser          text NOT NULL,
  parser_version  text NOT NULL,
  git_commit      text NOT NULL,
  max_attempts    int NOT NULL DEFAULT 5 CHECK (max_attempts BETWEEN 1 AND 20),
  budget_usd      numeric(10,2) NOT NULL DEFAULT 0 CHECK (budget_usd >= 0),
  settings        jsonb NOT NULL DEFAULT '{}',       -- backend, context window, output limit, uncommitted changes
  created_at      timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE pipeline.jobs (
  id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  run_id       bigint NOT NULL REFERENCES pipeline.runs,
  document_id  bigint NOT NULL REFERENCES pipeline.documents,
  state        text NOT NULL DEFAULT 'queued'
               CHECK (state IN ('queued', 'running', 'waiting', 'accepted', 'accepted_without_doses', 'dead_letter')),
  attempt      int NOT NULL DEFAULT 0,              -- also the fencing token, see claim_jobs
  available_at timestamptz NOT NULL DEFAULT now(),
  locked_by    text,
  lease_until  timestamptz,
  batch_id     text,                                -- Message Batches id while waiting
  updated_at   timestamptz NOT NULL DEFAULT now(),
  UNIQUE (run_id, document_id),
  CHECK ((state = 'running') = (locked_by IS NOT NULL AND lease_until IS NOT NULL)),
  CHECK (state <> 'waiting' OR batch_id IS NOT NULL)
);
CREATE INDEX jobs_claimable ON pipeline.jobs (available_at) WHERE state = 'queued';
CREATE INDEX jobs_leases ON pipeline.jobs (lease_until) WHERE state = 'running';

CREATE TABLE pipeline.chunks (
  id               bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  job_id           bigint NOT NULL REFERENCES pipeline.jobs,
  document_text_id bigint NOT NULL REFERENCES pipeline.document_texts,
  ordinal          int NOT NULL CHECK (ordinal >= 0),
  question         text NOT NULL CHECK (question IN ('products', 'warnings', 'doses')),
  spans            int4multirange NOT NULL,           -- the characters of the text that were sent
  UNIQUE (job_id, ordinal),
  CHECK (NOT isempty(spans) AND lower(spans) >= 0)
);

-- Append-only: one row per API response, including failures. Cost and latency come from here.
CREATE TABLE pipeline.model_calls (
  id                 bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  job_id             bigint NOT NULL REFERENCES pipeline.jobs,
  chunk_id           bigint REFERENCES pipeline.chunks,
  attempt            int NOT NULL,
  model              text NOT NULL,                 -- the model that answered, from the response
  request_id         text,
  is_batch           boolean NOT NULL DEFAULT false,
  http_status        int,
  stop_reason        text,
  input_tokens       bigint NOT NULL DEFAULT 0,
  cache_write_tokens bigint NOT NULL DEFAULT 0,
  cache_read_tokens  bigint NOT NULL DEFAULT 0,
  output_tokens      bigint NOT NULL DEFAULT 0,
  cost_usd           numeric(12,6) NOT NULL DEFAULT 0,
  latency_ms         int,                           -- null for batch: queue time is not latency
  raw_output         text,
  created_at         timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX model_calls_job ON pipeline.model_calls (job_id);

------------------------------------------------------------------------------------------------
-- Results
------------------------------------------------------------------------------------------------
CREATE TABLE pipeline.extractions (
  id              bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  job_id          bigint NOT NULL REFERENCES pipeline.jobs,
  attempt         int NOT NULL,
  payload         jsonb NOT NULL,
  ruleset_version text,
  verdict         text CHECK (verdict IN ('accepted', 'accepted_with_warnings', 'accepted_without_doses', 'dead_letter')),
  verified_at     timestamptz,
  UNIQUE (job_id, attempt),
  CHECK ((verdict IS NULL) = (verified_at IS NULL) AND (verdict IS NULL) = (ruleset_version IS NULL))
);

CREATE TABLE pipeline.findings (
  id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  extraction_id bigint NOT NULL REFERENCES pipeline.extractions,
  rule          text NOT NULL,                      -- e.g. UNIT-02
  severity      text NOT NULL CHECK (severity IN ('block', 'warn')),
  path          text NOT NULL,                      -- e.g. products[0].ingredients[1]
  message       text NOT NULL
);
CREATE INDEX findings_extraction ON pipeline.findings (extraction_id);
CREATE INDEX findings_rule ON pipeline.findings (rule);

------------------------------------------------------------------------------------------------
-- Dead-letter queue
------------------------------------------------------------------------------------------------
CREATE TABLE pipeline.dead_letters (
  id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  job_id        bigint NOT NULL REFERENCES pipeline.jobs,
  extraction_id bigint REFERENCES pipeline.extractions,  -- null if it failed before extraction
  attempt       int NOT NULL,
  reason        text NOT NULL CHECK (reason IN (
                  'fetch_failed', 'parse_failed', 'input_too_large', 'rate_limited', 'api_error',
                  'refusal', 'output_truncated', 'schema_invalid', 'batch_expired',
                  'guardrail_block', 'doses_withheld', 'attempts_exhausted', 'budget_exceeded')),
  detail        jsonb NOT NULL DEFAULT '{}',
  status        text NOT NULL DEFAULT 'open'
                CHECK (status IN ('open', 'requeued', 'corrected', 'discarded')),
  assigned_to   text,
  resolved_by   text,
  resolution    text,
  corrected_payload jsonb,
  created_at    timestamptz NOT NULL DEFAULT now(),
  resolved_at   timestamptz,
  CHECK ((status = 'open') = (resolved_at IS NULL)),
  CHECK (status = 'open' OR (resolved_by <> '' AND resolution <> ''
         AND resolved_by IS NOT NULL AND resolution IS NOT NULL)),
  CHECK ((status = 'corrected') = (corrected_payload IS NOT NULL))
);
CREATE UNIQUE INDEX dead_letters_one_open ON pipeline.dead_letters (job_id) WHERE status = 'open';
CREATE INDEX dead_letters_triage ON pipeline.dead_letters (reason, created_at) WHERE status = 'open';

------------------------------------------------------------------------------------------------
-- State transitions. Workers call these; they cannot update jobs directly.
------------------------------------------------------------------------------------------------

-- Claim up to p_limit jobs of one run: a run measures one model, so a worker must never take another run's job. SKIP LOCKED lets workers claim concurrently without blocking.
-- attempt increases on every claim, so a worker that lost its lease holds a stale number and
-- every later call it makes is refused.
CREATE FUNCTION pipeline.claim_jobs(p_run bigint, p_worker text, p_limit int, p_lease interval)
RETURNS SETOF pipeline.jobs LANGUAGE plpgsql SECURITY DEFINER SET search_path = pipeline, pg_temp AS $$
DECLARE j pipeline.jobs;
BEGIN
  -- Crashed workers: return the job to the queue, or dead-letter it when attempts have run out.
  FOR j IN SELECT * FROM jobs WHERE state = 'running' AND lease_until < now() FOR UPDATE SKIP LOCKED LOOP
    IF j.attempt >= (SELECT max_attempts FROM runs WHERE id = j.run_id) THEN
      INSERT INTO dead_letters (job_id, attempt, reason, detail)
      VALUES (j.id, j.attempt, 'attempts_exhausted', jsonb_build_object('last_error', 'lease expired', 'worker', j.locked_by));
      UPDATE jobs SET state = 'dead_letter', locked_by = NULL, lease_until = NULL, updated_at = now() WHERE id = j.id;
    ELSE
      UPDATE jobs SET state = 'queued', locked_by = NULL, lease_until = NULL, updated_at = now() WHERE id = j.id;
    END IF;
  END LOOP;

  RETURN QUERY
  UPDATE jobs SET state = 'running', attempt = jobs.attempt + 1, locked_by = p_worker,
                  lease_until = now() + p_lease, updated_at = now()
  WHERE jobs.id IN (SELECT q.id FROM jobs q WHERE q.run_id = p_run AND q.state = 'queued' AND q.available_at <= now()
                    ORDER BY q.available_at, q.id LIMIT p_limit FOR UPDATE SKIP LOCKED)
  RETURNING jobs.*;
END $$;

-- Lock a job and prove the caller still owns it.
CREATE FUNCTION pipeline.owned_job(p_job bigint, p_worker text, p_attempt int)
RETURNS pipeline.jobs LANGUAGE plpgsql SECURITY DEFINER SET search_path = pipeline, pg_temp AS $$
DECLARE j pipeline.jobs;
BEGIN
  SELECT * INTO j FROM jobs WHERE id = p_job FOR UPDATE;
  IF NOT FOUND OR j.state <> 'running' OR j.locked_by <> p_worker OR j.attempt <> p_attempt THEN
    RAISE EXCEPTION 'job % is not held by % at attempt %', p_job, p_worker, p_attempt USING ERRCODE = 'LP001';
  END IF;
  RETURN j;
END $$;

-- Extend the lease before each slow model call. Refused once the job belongs to someone else.
CREATE FUNCTION pipeline.renew_lease(p_job bigint, p_worker text, p_attempt int, p_lease interval)
RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path = pipeline, pg_temp AS $$
BEGIN
  PERFORM owned_job(p_job, p_worker, p_attempt);
  UPDATE jobs SET lease_until = now() + p_lease, updated_at = now() WHERE id = p_job;
END $$;

-- Park a job while the Message Batches API works on it. No lease is held.
CREATE FUNCTION pipeline.wait_for_batch(p_job bigint, p_worker text, p_attempt int, p_batch text)
RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path = pipeline, pg_temp AS $$
BEGIN
  PERFORM owned_job(p_job, p_worker, p_attempt);
  UPDATE jobs SET state = 'waiting', batch_id = p_batch, locked_by = NULL, lease_until = NULL,
                  updated_at = now() WHERE id = p_job;
END $$;

-- Take a parked job back to handle its batch result. Same attempt: the batch was that attempt.
CREATE FUNCTION pipeline.resume_batch_job(p_job bigint, p_worker text, p_batch text, p_lease interval)
RETURNS pipeline.jobs LANGUAGE plpgsql SECURITY DEFINER SET search_path = pipeline, pg_temp AS $$
DECLARE j pipeline.jobs;
BEGIN
  UPDATE jobs SET state = 'running', locked_by = p_worker, lease_until = now() + p_lease, updated_at = now()
  WHERE id = p_job AND state = 'waiting' AND batch_id = p_batch RETURNING * INTO j;
  IF NOT FOUND THEN
    RAISE EXCEPTION 'job % is not waiting for batch %', p_job, p_batch USING ERRCODE = 'LP001';
  END IF;
  RETURN j;
END $$;

CREATE FUNCTION pipeline.accept_job(p_job bigint, p_worker text, p_attempt int)
RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path = pipeline, pg_temp AS $$
BEGIN
  PERFORM owned_job(p_job, p_worker, p_attempt);
  UPDATE jobs SET state = 'accepted', locked_by = NULL, lease_until = NULL, updated_at = now()
  WHERE id = p_job;
END $$;

-- Everything but the doses passed. The checked facts are released with the doses marked as missing (see
-- released_extractions), and a dead letter asks a person for the doses.
CREATE FUNCTION pipeline.accept_without_doses(p_job bigint, p_worker text, p_attempt int, p_detail jsonb)
RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path = pipeline, pg_temp AS $$
BEGIN
  PERFORM owned_job(p_job, p_worker, p_attempt);
  INSERT INTO dead_letters (job_id, extraction_id, attempt, reason, detail)
  VALUES (p_job, (SELECT id FROM extractions WHERE job_id = p_job AND attempt = p_attempt), p_attempt, 'doses_withheld', p_detail);
  UPDATE jobs SET state = 'accepted_without_doses', locked_by = NULL, lease_until = NULL, updated_at = now()
  WHERE id = p_job;
END $$;

-- Retryable failures back off exponentially (30 s doubling to 1 h, plus up to 20% jitter) until
-- max_attempts. Everything else goes straight to the dead-letter queue. Returns the new state.
CREATE FUNCTION pipeline.fail_job(p_job bigint, p_worker text, p_attempt int, p_reason text,
                                  p_detail jsonb, p_retryable boolean)
RETURNS text LANGUAGE plpgsql SECURITY DEFINER SET search_path = pipeline, pg_temp AS $$
DECLARE j pipeline.jobs; max_n int; delay_s double precision;
BEGIN
  j := owned_job(p_job, p_worker, p_attempt);
  SELECT max_attempts INTO max_n FROM runs WHERE id = j.run_id;
  IF p_retryable AND j.attempt < max_n THEN
    delay_s := least(3600, 30 * power(2, j.attempt - 1)) * (1 + random() * 0.2);
    UPDATE jobs SET state = 'queued', locked_by = NULL, lease_until = NULL, batch_id = NULL,
                    available_at = now() + make_interval(secs => delay_s), updated_at = now() WHERE id = p_job;
    RETURN 'queued';
  END IF;
  INSERT INTO dead_letters (job_id, extraction_id, attempt, reason, detail)
  VALUES (p_job, (SELECT id FROM extractions WHERE job_id = p_job AND attempt = p_attempt),
          p_attempt, p_reason, p_detail);
  UPDATE jobs SET state = 'dead_letter', locked_by = NULL, lease_until = NULL, updated_at = now() WHERE id = p_job;
  RETURN 'dead_letter';
END $$;

-- Human resolution. 'requeued' runs the job again; 'corrected' stores a reviewed payload;
-- 'discarded' records that the document will not be extracted.
CREATE FUNCTION pipeline.resolve_dead_letter(p_id bigint, p_status text, p_by text, p_resolution text,
                                             p_payload jsonb DEFAULT NULL)
RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path = pipeline, pg_temp AS $$
DECLARE v_job bigint;
BEGIN
  UPDATE dead_letters SET status = p_status, resolved_by = p_by, resolution = p_resolution,
                          corrected_payload = p_payload, resolved_at = now()
  WHERE id = p_id AND status = 'open' AND p_status <> 'open' RETURNING job_id INTO v_job;
  IF NOT FOUND THEN
    RAISE EXCEPTION 'dead letter % is not open', p_id USING ERRCODE = 'LP002';
  END IF;
  IF p_status = 'requeued' THEN
    -- attempt keeps counting so it stays unique per extraction; the job gets one more try.
    UPDATE jobs SET state = 'queued', batch_id = NULL, available_at = now(), updated_at = now() WHERE id = v_job;
  END IF;
END $$;

------------------------------------------------------------------------------------------------
-- Invariants the application cannot bypass
------------------------------------------------------------------------------------------------
CREATE FUNCTION pipeline.check_terminal_state() RETURNS trigger LANGUAGE plpgsql
SECURITY DEFINER SET search_path = pipeline, pg_temp AS $$
DECLARE cur pipeline.jobs;
BEGIN
  SELECT * INTO cur FROM jobs WHERE id = NEW.id;
  IF cur.state = 'accepted' AND NOT EXISTS (
      SELECT 1 FROM extractions e WHERE e.job_id = cur.id AND e.attempt = cur.attempt
        AND e.verdict IN ('accepted', 'accepted_with_warnings')
        AND NOT EXISTS (SELECT 1 FROM findings f WHERE f.extraction_id = e.id AND f.severity = 'block')) THEN
    RAISE EXCEPTION 'job % accepted without a verified extraction free of blocking findings', cur.id
      USING ERRCODE = 'LP003';
  END IF;
  IF cur.state = 'accepted_without_doses' AND NOT EXISTS (
      SELECT 1 FROM extractions e JOIN dead_letters d ON d.extraction_id = e.id AND d.reason = 'doses_withheld' AND d.status <> 'requeued'
      WHERE e.job_id = cur.id AND e.attempt = cur.attempt AND e.verdict = 'accepted_without_doses'
        AND NOT EXISTS (SELECT 1 FROM findings f WHERE f.extraction_id = e.id AND f.severity = 'block'
                        AND f.path NOT LIKE 'doses%')) THEN
    RAISE EXCEPTION 'job % released without doses, but another field is blocked or no dead letter asks for the doses', cur.id
      USING ERRCODE = 'LP003';
  END IF;
  IF cur.state = 'dead_letter' AND NOT EXISTS (
      SELECT 1 FROM dead_letters d WHERE d.job_id = cur.id AND d.status <> 'requeued') THEN
    RAISE EXCEPTION 'job % is dead-lettered without a dead letter', cur.id USING ERRCODE = 'LP003';
  END IF;
  RETURN NULL;
END $$;
CREATE CONSTRAINT TRIGGER jobs_terminal_state AFTER INSERT OR UPDATE ON pipeline.jobs
  DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION pipeline.check_terminal_state();

-- A blocking finding must not be added after acceptance, and evidence must not be rewritten.
CREATE FUNCTION pipeline.refuse_change() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  RAISE EXCEPTION '% on %.% is not allowed: the table is append-only', TG_OP, TG_TABLE_SCHEMA, TG_TABLE_NAME
    USING ERRCODE = 'LP004';
END $$;
CREATE TRIGGER findings_append_only BEFORE UPDATE OR DELETE ON pipeline.findings
  FOR EACH ROW EXECUTE FUNCTION pipeline.refuse_change();
CREATE TRIGGER model_calls_append_only BEFORE UPDATE OR DELETE ON pipeline.model_calls
  FOR EACH ROW EXECUTE FUNCTION pipeline.refuse_change();
CREATE TRIGGER document_texts_immutable BEFORE UPDATE ON pipeline.document_texts
  FOR EACH ROW EXECUTE FUNCTION pipeline.refuse_change();

CREATE FUNCTION pipeline.freeze_accepted() RETURNS trigger LANGUAGE plpgsql
SECURITY DEFINER SET search_path = pipeline, pg_temp AS $$
DECLARE v_extraction bigint;
BEGIN
  v_extraction := CASE TG_TABLE_NAME WHEN 'findings' THEN (to_jsonb(NEW)->>'extraction_id')::bigint
                                     ELSE (to_jsonb(NEW)->>'id')::bigint END;
  IF EXISTS (SELECT 1 FROM extractions e JOIN jobs j ON j.id = e.job_id
             WHERE e.id = v_extraction AND j.state IN ('accepted', 'accepted_without_doses')) THEN
    RAISE EXCEPTION 'extraction % is already accepted; re-verify it in a new run', v_extraction
      USING ERRCODE = 'LP004';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER findings_frozen BEFORE INSERT ON pipeline.findings
  FOR EACH ROW EXECUTE FUNCTION pipeline.freeze_accepted();
CREATE TRIGGER extractions_frozen BEFORE UPDATE ON pipeline.extractions
  FOR EACH ROW EXECUTE FUNCTION pipeline.freeze_accepted();

------------------------------------------------------------------------------------------------
-- Read models
------------------------------------------------------------------------------------------------
-- The only relation consumers may read. Dead-lettered data appears only after a named person
-- corrected it, and is labelled as such.
-- Missing doses are said three times: in the columns missing and notice, and inside the payload, so a copy of the JSON alone still
-- says it. There "doses" is null, never an empty list: an empty list means that the dosage section prints no amount with a unit.
CREATE FUNCTION pipeline.doses_missing_notice() RETURNS text LANGUAGE sql IMMUTABLE AS $$
  SELECT 'DOSES MISSING. The doses on this label could not be verified and were left out. Do not read this record as complete: look up the doses in the label itself.'
$$;
CREATE VIEW pipeline.released_extractions AS
SELECT j.run_id, j.document_id, e.payload, e.verdict, 'verified' AS provenance, e.verified_at AS released_at,
       '{}'::text[] AS missing, NULL::text AS notice
FROM pipeline.jobs j JOIN pipeline.extractions e ON e.job_id = j.id AND e.attempt = j.attempt
WHERE j.state = 'accepted'
UNION ALL
SELECT j.run_id, j.document_id,
       e.payload || jsonb_build_object('doses', NULL, 'missing', jsonb_build_object('doses', pipeline.doses_missing_notice())),
       e.verdict, 'verified', e.verified_at, '{doses}', pipeline.doses_missing_notice()
FROM pipeline.jobs j JOIN pipeline.extractions e ON e.job_id = j.id AND e.attempt = j.attempt
WHERE j.state = 'accepted_without_doses'
  AND NOT EXISTS (SELECT 1 FROM pipeline.dead_letters d WHERE d.job_id = j.id AND d.status = 'corrected')
UNION ALL
SELECT j.run_id, j.document_id, d.corrected_payload, NULL, 'human_corrected', d.resolved_at, '{}', NULL
FROM pipeline.jobs j JOIN pipeline.dead_letters d ON d.job_id = j.id
WHERE j.state IN ('dead_letter', 'accepted_without_doses') AND d.status = 'corrected';

-- A run is finished when in_flight = 0. total always equals the other four added together.
CREATE VIEW pipeline.run_reconciliation AS
SELECT r.id AS run_id, r.name, count(j.id) AS total,
       count(j.id) FILTER (WHERE j.state = 'accepted') AS accepted,
       count(j.id) FILTER (WHERE j.state = 'accepted_without_doses') AS accepted_without_doses,
       count(j.id) FILTER (WHERE j.state = 'dead_letter') AS dead_letter,
       count(j.id) FILTER (WHERE j.state IN ('queued', 'running', 'waiting')) AS in_flight,
       (SELECT coalesce(sum(c.cost_usd), 0) FROM pipeline.model_calls c JOIN pipeline.jobs k ON k.id = c.job_id
        WHERE k.run_id = r.id) AS cost_usd,
       r.budget_usd
FROM pipeline.runs r LEFT JOIN pipeline.jobs j ON j.run_id = r.id GROUP BY r.id;

------------------------------------------------------------------------------------------------
-- Hidden answer key. The worker role has no access to this schema at all.
------------------------------------------------------------------------------------------------
CREATE TABLE evals.answer_keys (
  document_id bigint PRIMARY KEY REFERENCES pipeline.documents,
  split       text NOT NULL CHECK (split IN ('dev', 'test')),
  stratum     text NOT NULL,
  gold        jsonb NOT NULL,
  xml_sha256  text NOT NULL
);
CREATE TABLE evals.scores (
  id         bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  run_id     bigint NOT NULL REFERENCES pipeline.runs,
  split      text NOT NULL CHECK (split IN ('dev', 'test')),
  scorer_git_commit text NOT NULL,
  result     jsonb NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now()
);

------------------------------------------------------------------------------------------------
-- Privileges
------------------------------------------------------------------------------------------------
REVOKE ALL ON ALL FUNCTIONS IN SCHEMA pipeline FROM PUBLIC;
GRANT USAGE ON SCHEMA pipeline TO labelproof_worker, labelproof_scorer;
GRANT SELECT ON ALL TABLES IN SCHEMA pipeline TO labelproof_worker, labelproof_scorer;
GRANT INSERT ON pipeline.documents, pipeline.document_texts, pipeline.chunks, pipeline.model_calls,
                pipeline.extractions, pipeline.findings TO labelproof_worker;
GRANT UPDATE (ruleset_version, verdict, verified_at) ON pipeline.extractions TO labelproof_worker;
GRANT EXECUTE ON FUNCTION
  pipeline.claim_jobs, pipeline.renew_lease, pipeline.wait_for_batch, pipeline.resume_batch_job,
  pipeline.accept_job, pipeline.accept_without_doses, pipeline.fail_job TO labelproof_worker;
GRANT EXECUTE ON FUNCTION pipeline.doses_missing_notice TO labelproof_worker, labelproof_scorer;
GRANT USAGE ON SCHEMA evals TO labelproof_scorer;
GRANT SELECT ON evals.answer_keys TO labelproof_scorer;
GRANT SELECT, INSERT ON evals.scores TO labelproof_scorer;

COMMIT;
