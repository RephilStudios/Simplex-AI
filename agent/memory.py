"""SIMPLEX memory layer: thin, validated access to the per-project SQLite DB.

Importable as a module and usable as a CLI:

  python3 agent/memory.py --db simplex.db init
  python3 agent/memory.py --db simplex.db plan-create 0001-slug "Goal" --plan-path plans/0001-slug.md
  python3 agent/memory.py --db simplex.db task-add 1 1 "Define storage" "round-trips" --verifier "pytest -q"
  python3 agent/memory.py --db simplex.db decision "JSON store" "zero deps"
  python3 agent/memory.py --db simplex.db mistake "crash" "null deref" "guard" "check ptrs"
  python3 agent/memory.py --db simplex.db context
"""
from __future__ import annotations

import argparse
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

SCHEMA_PATH = Path(__file__).resolve().parent / "schema.sql"


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class Memory:
    def __init__(self, db_path: str | Path):
        self.db_path = str(db_path)
        self.conn = sqlite3.connect(self.db_path)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")

    # -- lifecycle -------------------------------------------------------
    def init(self) -> None:
        self.conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    # -- sessions ----------------------------------------------------------
    def session_start(self, prompt: str) -> int:
        cur = self.conn.execute(
            "INSERT INTO sessions (started_at, prompt) VALUES (?, ?)", (_now(), prompt)
        )
        self.conn.commit()
        return int(cur.lastrowid)

    def session_end(self, session_id: int, outcome: str, turns: int = 0) -> None:
        self.conn.execute(
            "UPDATE sessions SET finished_at = ?, outcome = ?, turns = ? WHERE id = ?",
            (_now(), outcome, turns, session_id),
        )
        self.conn.commit()

    # -- plans & tasks ------------------------------------------------------
    def plan_create(self, slug: str, goal: str, plan_path: str | None = None,
                    commit_sha: str | None = None) -> int:
        cur = self.conn.execute(
            "INSERT INTO plans (slug, goal, plan_path, created_at, created_commit) "
            "VALUES (?, ?, ?, ?, ?)",
            (slug, goal, plan_path, _now(), commit_sha),
        )
        self.conn.commit()
        return int(cur.lastrowid)

    def plan_set(self, plan_id: int, status: str, close_note: str | None = None,
                 commit_sha: str | None = None) -> None:
        self.conn.execute(
            "UPDATE plans SET status = ?, closed_at = ?, closed_commit = ?, close_note = ? "
            "WHERE id = ?",
            (status, _now(), commit_sha, close_note, plan_id),
        )
        self.conn.commit()

    def task_add(self, plan_id: int, ordinal: int, description: str, acceptance: str,
                 verifier: str | None = None) -> int:
        cur = self.conn.execute(
            "INSERT INTO tasks (plan_id, ordinal, description, acceptance, verifier, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (plan_id, ordinal, description, acceptance, verifier, _now()),
        )
        self.conn.commit()
        return int(cur.lastrowid)

    def task_set(self, task_id: int, status: str, commit_sha: str | None = None) -> None:
        self.conn.execute(
            "UPDATE tasks SET status = ?, commit_sha = COALESCE(?, commit_sha), updated_at = ? "
            "WHERE id = ?",
            (status, commit_sha, _now(), task_id),
        )
        self.conn.commit()

    # -- decisions & mistakes ------------------------------------------------
    def decision_add(self, summary: str, rationale: str | None = None,
                     alternatives: str | None = None, plan_id: int | None = None,
                     commit_sha: str | None = None) -> int:
        cur = self.conn.execute(
            "INSERT INTO decisions (summary, rationale, alternatives, plan_id, commit_sha, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (summary, rationale, alternatives, plan_id, commit_sha, _now()),
        )
        self.conn.commit()
        return int(cur.lastrowid)

    def decision_supersede(self, decision_id: int) -> None:
        self.conn.execute("UPDATE decisions SET status = 'superseded' WHERE id = ?", (decision_id,))
        self.conn.commit()

    def mistake_add(self, description: str, root_cause: str | None = None,
                    fix: str | None = None, lesson: str | None = None) -> int:
        cur = self.conn.execute(
            "INSERT INTO mistakes (description, root_cause, fix, lesson, created_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (description, root_cause, fix, lesson, _now()),
        )
        self.conn.commit()
        return int(cur.lastrowid)

    # -- file notes -----------------------------------------------------------
    def file_note(self, path: str, summary: str | None = None,
                  context_notes: str | None = None, commit_sha: str | None = None) -> None:
        self.conn.execute(
            """
            INSERT INTO file_notes (path, summary, context_notes, last_seen_commit, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(path) DO UPDATE SET
              summary          = COALESCE(excluded.summary, file_notes.summary),
              context_notes    = COALESCE(excluded.context_notes, file_notes.context_notes),
              last_seen_commit = COALESCE(excluded.last_seen_commit, file_notes.last_seen_commit),
              updated_at       = excluded.updated_at
            """,
            (path, summary, context_notes, commit_sha, _now()),
        )
        self.conn.commit()

    # -- knowledge & tools registries ------------------------------------------
    def knowledge_register(self, folder: str, kind: str, applies_to: str | None = None,
                           use_when: str | None = None, summary: str | None = None) -> None:
        self.conn.execute(
            """
            INSERT INTO knowledge (folder, kind, applies_to, use_when, summary, registered_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(folder) DO UPDATE SET
              kind = excluded.kind, applies_to = excluded.applies_to,
              use_when = excluded.use_when, summary = excluded.summary
            """,
            (folder, kind, applies_to, use_when, summary, _now()),
        )
        self.conn.commit()

    def tool_register(self, name: str, purpose: str | None = None,
                      task_ref: str | None = None) -> None:
        self.conn.execute(
            """
            INSERT INTO tools_registry (name, purpose, task_ref, created_at) VALUES (?, ?, ?, ?)
            ON CONFLICT(name) DO UPDATE SET purpose = excluded.purpose, task_ref = excluded.task_ref
            """,
            (name, purpose, task_ref, _now()),
        )
        self.conn.commit()

    def tool_stale(self, name: str) -> None:
        self.conn.execute("UPDATE tools_registry SET status = 'stale' WHERE name = ?", (name,))
        self.conn.commit()

    # -- reads -------------------------------------------------------------------
    def _rows(self, sql: str, *params) -> list[dict]:
        return [dict(r) for r in self.conn.execute(sql, params).fetchall()]

    def active_plans(self) -> list[dict]:
        return self._rows("SELECT * FROM plans WHERE status = 'active' ORDER BY id DESC")

    def tasks_for(self, plan_id: int) -> list[dict]:
        return self._rows("SELECT * FROM tasks WHERE plan_id = ? ORDER BY ordinal", plan_id)

    def recent_mistakes(self, limit: int = 10) -> list[dict]:
        return self._rows("SELECT * FROM mistakes ORDER BY id DESC LIMIT ?", limit)

    def recent_decisions(self, limit: int = 10) -> list[dict]:
        return self._rows(
            "SELECT * FROM decisions WHERE status = 'active' ORDER BY id DESC LIMIT ?", limit
        )

    def file_notes(self, paths: list[str] | None = None) -> list[dict]:
        if paths:
            q = ",".join("?" * len(paths))
            return self._rows(f"SELECT * FROM file_notes WHERE path IN ({q}) ORDER BY path", *paths)
        return self._rows("SELECT * FROM file_notes ORDER BY updated_at DESC LIMIT 25")

    def sessions(self, limit: int = 5) -> list[dict]:
        return self._rows("SELECT * FROM sessions ORDER BY id DESC LIMIT ?", limit)

    def context_pack(self) -> dict:
        pack = {
            "active_plans": [],
            "recent_mistakes": self.recent_mistakes(),
            "recent_decisions": self.recent_decisions(),
            "file_notes": self.file_notes(),
            "recent_sessions": self.sessions(),
        }
        for p in self.active_plans():
            pack["active_plans"].append({**p, "tasks": self.tasks_for(p["id"])})
        return pack


# --------------------------------------------------------------------------- CLI
def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="SIMPLEX project memory CLI")
    ap.add_argument("--db", required=True)
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("init", help="create/upgrade schema")

    p = sub.add_parser("session-start"); p.add_argument("prompt")
    p = sub.add_parser("session-end")
    p.add_argument("session_id", type=int); p.add_argument("outcome"); p.add_argument("turns", type=int, default=0)

    p = sub.add_parser("plan-create")
    p.add_argument("slug"); p.add_argument("goal"); p.add_argument("--plan-path")

    p = sub.add_parser("plan-set")
    p.add_argument("plan_id", type=int); p.add_argument("status", choices=["done", "abandoned"])
    p.add_argument("--note"); p.add_argument("--commit")

    p = sub.add_parser("task-add")
    p.add_argument("plan_id", type=int); p.add_argument("ordinal", type=int)
    p.add_argument("description"); p.add_argument("acceptance"); p.add_argument("--verifier")

    p = sub.add_parser("task-set")
    p.add_argument("task_id", type=int)
    p.add_argument("status", choices=["open", "in_progress", "done", "blocked", "superseded"])
    p.add_argument("--commit")

    p = sub.add_parser("decision")
    p.add_argument("summary"); p.add_argument("rationale", nargs="?")
    p.add_argument("alternatives", nargs="?"); p.add_argument("--plan-id", type=int)
    p.add_argument("--commit")

    p = sub.add_parser("decision-supersede"); p.add_argument("decision_id", type=int)

    p = sub.add_parser("mistake")
    p.add_argument("description"); p.add_argument("root_cause", nargs="?")
    p.add_argument("fix", nargs="?"); p.add_argument("lesson", nargs="?")

    p = sub.add_parser("file-note")
    p.add_argument("path"); p.add_argument("summary", nargs="?")
    p.add_argument("notes", nargs="?"); p.add_argument("--commit")

    p = sub.add_parser("knowledge-register")
    p.add_argument("folder"); p.add_argument("kind")
    p.add_argument("--applies-to"); p.add_argument("--use-when"); p.add_argument("--summary")

    p = sub.add_parser("tool-register")
    p.add_argument("name"); p.add_argument("--purpose"); p.add_argument("--task-ref")

    p = sub.add_parser("tool-stale"); p.add_argument("name")

    sub.add_parser("context", help="print the bootstrap context pack as JSON")

    a = ap.parse_args(argv)
    mem = Memory(a.db)
    mem.init()
    try:
        if a.cmd == "init":
            print("ok")
        elif a.cmd == "session-start":
            print(mem.session_start(a.prompt))
        elif a.cmd == "session-end":
            mem.session_end(a.session_id, a.outcome, a.turns); print("ok")
        elif a.cmd == "plan-create":
            print(mem.plan_create(a.slug, a.goal, a.plan_path))
        elif a.cmd == "plan-set":
            mem.plan_set(a.plan_id, a.status, a.note, a.commit); print("ok")
        elif a.cmd == "task-add":
            print(mem.task_add(a.plan_id, a.ordinal, a.description, a.acceptance, a.verifier))
        elif a.cmd == "task-set":
            mem.task_set(a.task_id, a.status, a.commit); print("ok")
        elif a.cmd == "decision":
            print(mem.decision_add(a.summary, a.rationale, a.alternatives, a.plan_id, a.commit))
        elif a.cmd == "decision-supersede":
            mem.decision_supersede(a.decision_id); print("ok")
        elif a.cmd == "mistake":
            print(mem.mistake_add(a.description, a.root_cause, a.fix, a.lesson))
        elif a.cmd == "file-note":
            mem.file_note(a.path, a.summary, a.notes, a.commit); print("ok")
        elif a.cmd == "knowledge-register":
            mem.knowledge_register(a.folder, a.kind, a.applies_to, a.use_when, a.summary); print("ok")
        elif a.cmd == "tool-register":
            mem.tool_register(a.name, a.purpose, a.task_ref); print("ok")
        elif a.cmd == "tool-stale":
            mem.tool_stale(a.name); print("ok")
        elif a.cmd == "context":
            print(json.dumps(mem.context_pack(), indent=2))
    finally:
        mem.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
