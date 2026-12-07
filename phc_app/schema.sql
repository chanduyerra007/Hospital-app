-- PostgreSQL 13+. Safe to run repeatedly (the app also runs it at startup).
CREATE TABLE IF NOT EXISTS patients(
 id BIGSERIAL PRIMARY KEY, full_name TEXT, dob DATE, sex_at_birth TEXT, mobile TEXT,
 created_at TIMESTAMPTZ NOT NULL DEFAULT now());

CREATE TABLE IF NOT EXISTS questionnaire_versions(
 id SERIAL PRIMARY KEY, code TEXT NOT NULL, version_no INT NOT NULL,
 status TEXT NOT NULL CHECK (status IN ('draft','in_review','approved','published','retired')),
 config_json JSONB NOT NULL, checksum TEXT NOT NULL, approved_by TEXT, published_at TIMESTAMPTZ,
 UNIQUE (code, version_no));

CREATE TABLE IF NOT EXISTS sessions(
 id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
 patient_id BIGINT REFERENCES patients(id),
 version_id INT NOT NULL REFERENCES questionnaire_versions(id),
 status TEXT NOT NULL DEFAULT 'in_progress' CHECK (status IN ('in_progress','submitted','superseded')),
 current_section INT NOT NULL DEFAULT 0,
 started_at TIMESTAMPTZ NOT NULL DEFAULT now(), last_saved_at TIMESTAMPTZ, submitted_at TIMESTAMPTZ);

CREATE TABLE IF NOT EXISTS group_instances(
 session_id UUID NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
 group_path TEXT NOT NULL, idx INT NOT NULL CHECK (idx >= 0), active BOOLEAN NOT NULL DEFAULT TRUE,
 PRIMARY KEY (session_id, group_path, idx));

CREATE TABLE IF NOT EXISTS answers(
 session_id UUID NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
 path TEXT NOT NULL, value JSONB,
 state TEXT NOT NULL DEFAULT 'ok' CHECK (state IN ('ok','unknown','declined')),
 active BOOLEAN NOT NULL DEFAULT TRUE, updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
 PRIMARY KEY (session_id, path));

-- Append-only audit trail of every change
CREATE TABLE IF NOT EXISTS answer_events(
 id BIGSERIAL PRIMARY KEY, session_id UUID NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
 path TEXT, event TEXT NOT NULL, old_value JSONB, new_value JSONB, at TIMESTAMPTZ NOT NULL DEFAULT now());
CREATE INDEX IF NOT EXISTS answer_events_session_idx ON answer_events (session_id, at);

CREATE TABLE IF NOT EXISTS consents(
 id BIGSERIAL PRIMARY KEY, session_id UUID NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
 consent_type TEXT NOT NULL, text_version TEXT NOT NULL, given_at TIMESTAMPTZ NOT NULL DEFAULT now(), withdrawn_at TIMESTAMPTZ);

CREATE TABLE IF NOT EXISTS profile_snapshots(
 id BIGSERIAL PRIMARY KEY, session_id UUID NOT NULL REFERENCES sessions(id),
 version_no INT NOT NULL, profile_json JSONB NOT NULL, content_hash TEXT NOT NULL,
 submitted_at TIMESTAMPTZ NOT NULL DEFAULT now(), UNIQUE (session_id, version_no));

CREATE TABLE IF NOT EXISTS ai_summaries(
 id BIGSERIAL PRIMARY KEY, snapshot_id BIGINT NOT NULL REFERENCES profile_snapshots(id),
 model_name TEXT, prompt_version TEXT, status TEXT NOT NULL, summary_json JSONB,
 created_at TIMESTAMPTZ NOT NULL DEFAULT now());

-- Clinical rules, versioned. Each edit by staff creates a new published version.
CREATE TABLE IF NOT EXISTS rule_sets(
 id SERIAL PRIMARY KEY, version_no INT NOT NULL UNIQUE,
 status TEXT NOT NULL CHECK (status IN ('draft','published','retired')),
 rules_json JSONB NOT NULL, note TEXT, approved_by TEXT, published_at TIMESTAMPTZ,
 created_at TIMESTAMPTZ NOT NULL DEFAULT now());

CREATE TABLE IF NOT EXISTS packages(
 id BIGSERIAL PRIMARY KEY, snapshot_id BIGINT NOT NULL REFERENCES profile_snapshots(id),
 ruleset_id INT NOT NULL REFERENCES rule_sets(id), package_json JSONB NOT NULL,
 created_at TIMESTAMPTZ NOT NULL DEFAULT now());

-- Urgent-symptom alerts for staff
ALTER TABLE sessions ADD COLUMN IF NOT EXISTS urgent BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE sessions ADD COLUMN IF NOT EXISTS urgent_ack_at TIMESTAMPTZ;
ALTER TABLE sessions ADD COLUMN IF NOT EXISTS urgent_ack_by TEXT;
