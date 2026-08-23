-- SIMPLEX per-project memory schema (idempotent — safe to re-run)
PRAGMA journal_mode = WAL;

CREATE TABLE IF NOT EXISTS sessions (
  id           INTEGER PRIMARY KEY,
  started_at   TEXT NOT NULL,
  prompt       TEXT,
  turns        INTEGER DEFAULT 0,
  outcome      TEXT,
  finished_at  TEXT
);

CREATE TABLE IF NOT EXISTS plans (
  id             INTEGER PRIMARY KEY,
  slug           TEXT UNIQUE NOT NULL,
  goal           TEXT NOT NULL,
  status         TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','done','abandoned')),
  plan_path      TEXT,
  created_at     TEXT NOT NULL,
  created_commit TEXT,
  closed_at      TEXT,
  closed_commit  TEXT,
  close_note     TEXT
);

CREATE TABLE IF NOT EXISTS tasks (
  id          INTEGER PRIMARY KEY,
  plan_id     INTEGER NOT NULL REFERENCES plans(id) ON DELETE CASCADE,
  ordinal     INTEGER NOT NULL,
  description TEXT NOT NULL,
  acceptance  TEXT NOT NULL,
  verifier    TEXT,
  status      TEXT NOT NULL DEFAULT 'open'
              CHECK (status IN ('open','in_progress','done','blocked','superseded')),
  commit_sha  TEXT,
  updated_at  TEXT
);

CREATE TABLE IF NOT EXISTS decisions (
  id           INTEGER PRIMARY KEY,
  plan_id      INTEGER REFERENCES plans(id) ON DELETE SET NULL,
  summary      TEXT NOT NULL,
  rationale    TEXT,
  alternatives TEXT,
  status       TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','superseded')),
  commit_sha   TEXT,
  created_at   TEXT
);

CREATE TABLE IF NOT EXISTS mistakes (
  id           INTEGER PRIMARY KEY,
  description  TEXT NOT NULL,
  root_cause   TEXT,
  fix          TEXT,
  lesson       TEXT,
  commit_sha   TEXT,
  created_at   TEXT
);

CREATE TABLE IF NOT EXISTS file_notes (
  id               INTEGER PRIMARY KEY,
  path             TEXT UNIQUE NOT NULL,
  summary          TEXT,
  context_notes    TEXT,
  last_seen_commit TEXT,
  updated_at       TEXT
);

CREATE TABLE IF NOT EXISTS knowledge (
  id             INTEGER PRIMARY KEY,
  folder         TEXT UNIQUE NOT NULL,
  kind           TEXT NOT NULL,
  applies_to     TEXT,
  use_when       TEXT,
  summary        TEXT,
  registered_at  TEXT
);

CREATE TABLE IF NOT EXISTS tools_registry (
  id         INTEGER PRIMARY KEY,
  name       TEXT UNIQUE NOT NULL,
  purpose    TEXT,
  task_ref   TEXT,
  status     TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','stale')),
  created_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_tasks_plan ON tasks(plan_id);
CREATE INDEX IF NOT EXISTS idx_decisions_plan ON decisions(plan_id);
