"""Tool schemas + dispatcher for the SIMPLEX loop.

Enforcement lives here, not in the prompt:
  * `git commit` is refused while there are unverified writes since the last
    green `verify` run (the commit gate)
  * all file access is confined to the project root
  * self-built tools/verifiers must be registered via memory (tools_registry)
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

MAX_READ_BYTES = 200_000
GREP_LIMIT = 60
RUN_TIMEOUT = 300
RESULT_CAP = 16_000


class ToolRunner:
    def __init__(self, project_root, mem, knowledge_dir):
        self.root = Path(project_root).resolve()
        self.mem = mem
        self.kdir = Path(knowledge_dir)
        self.dirtied = 0  # writes since last green verify

    # -- dispatch -----------------------------------------------------------
    def execute(self, name: str, args: dict) -> str:
        handler = getattr(self, f"_t_{name}", None)
        if handler is None:
            return f"ERROR: unknown tool '{name}'"
        try:
            return str(handler(**args))[:RESULT_CAP]
        except TypeError as e:
            return f"ERROR: bad arguments for {name}: {e}"
        except Exception as e:  # noqa: BLE001 — tool errors must feed back to the model
            return f"ERROR: {name} failed: {e}"

    def _safe_path(self, path: str) -> Path:
        p = (self.root / path).resolve()
        if p != self.root and self.root not in p.parents:
            raise ValueError(f"path escapes project root: {path}")
        return p

    # -- file tools -----------------------------------------------------------
    def _t_read_file(self, path: str, start_line: int = 1, end_line: int = 0) -> str:
        p = self._safe_path(path)
        if not p.is_file():
            return f"ERROR: no such file: {path}"
        data = p.read_bytes()
        if len(data) > MAX_READ_BYTES:
            return f"ERROR: file exceeds {MAX_READ_BYTES} bytes — read a line range"
        lines = data.decode("utf-8", "replace").splitlines()
        a = max(1, int(start_line))
        b = min(int(end_line) or len(lines), len(lines))
        numbered = [f"{i:6d}\t{line}" for i, line in enumerate(lines[a - 1 : b], a)]
        return f"-- {path} ({a}-{b}/{len(lines)}) --\n" + "\n".join(numbered)

    def _t_write_file(self, path: str, content: str) -> str:
        p = self._safe_path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
        self.dirtied += 1
        return f"wrote {len(content)} bytes to {path} (verify required before commit)"

    def _t_list_dir(self, path: str = ".") -> str:
        base = self._safe_path(path)
        if not base.exists():
            return f"ERROR: no such directory: {path}"
        out = [
            e.name + ("/" if e.is_dir() else "")
            for e in sorted(base.iterdir(), key=lambda x: (x.is_file(), x.name))
        ]
        return "\n".join(out) or "(empty)"

    def _t_grep(self, pattern: str, path: str = ".", limit: int = GREP_LIMIT) -> str:
        rx = re.compile(pattern, re.IGNORECASE)
        base = self._safe_path(path)
        files = [base] if base.is_file() else sorted(base.rglob("*"))
        matches: list[str] = []
        for f in files:
            if not f.is_file() or f.stat().st_size > MAX_READ_BYTES:
                continue
            try:
                lines = f.read_text("utf-8", "replace").splitlines()
            except OSError:
                continue
            for i, line in enumerate(lines, 1):
                if rx.search(line):
                    matches.append(
                        f"{f.relative_to(self.root)}:{i}: {line.strip()[:200]}"
                    )
                    if len(matches) >= limit:
                        return "\n".join(matches) + f"\n({limit} matches, truncated)"
        return "\n".join(matches) or "(no matches)"

    # -- shell / verify / git ---------------------------------------------------
    def _shell(self, command: str) -> str:
        try:
            p = subprocess.run(
                command,
                shell=True,
                cwd=self.root,
                capture_output=True,
                text=True,
                timeout=RUN_TIMEOUT,
            )
        except subprocess.TimeoutExpired:
            return f"ERROR: command timed out after {RUN_TIMEOUT}s"
        return (
            f"exit_code={p.returncode}\n"
            f"stdout:\n{p.stdout[-8000:]}\n"
            f"stderr:\n{p.stderr[-4000:]}"
        )

    def _t_run(self, command: str) -> str:
        """General commands (setup, inspection). Does NOT open the commit gate."""
        return self._shell(command)

    def _t_verify(self, command: str) -> str:
        """The task's acceptance verifier. Green opens the commit gate."""
        out = self._shell(command)
        if out.startswith("exit_code=0"):
            self.dirtied = 0
            out += "\n[VERIFY GREEN — commit gate opened]"
        else:
            out += (
                "\n[VERIFY RED — record a mistake entry (description, root_cause, fix, "
                "lesson), then fix and re-verify]"
            )
        return out

    def _t_git(self, args: str) -> str:
        if "commit" in args.split():
            if self.dirtied > 0:
                return (
                    "GATE: unverified writes since the last green verify. "
                    "Run the task's verifier with the verify tool first. Refusing commit."
                )
        out = self._shell(f"git {args}")
        if "commit" in args.split() and not out.startswith("ERROR"):
            head = self._shell("git rev-parse HEAD").strip().splitlines()
            if head:
                out += f"\nHEAD: {head[-1].strip()}"
        return out

    # -- memory -----------------------------------------------------------------
    def _t_memory(self, action: str, **kw) -> str:
        m = self.mem
        if action == "plan_create":
            return f"created plan {m.plan_create(kw['slug'], kw['goal'], kw.get('plan_path'), kw.get('commit_sha'))}"
        if action == "plan_set":
            m.plan_set(
                int(kw["plan_id"]), kw["status"], kw.get("note"), kw.get("commit_sha")
            )
            return "ok"
        if action == "task_add":
            return f"created task {m.task_add(int(kw['plan_id']), int(kw['ordinal']), kw['description'], kw['acceptance'], kw.get('verifier'))}"
        if action == "task_set":
            m.task_set(int(kw["task_id"]), kw["status"], kw.get("commit_sha"))
            return "ok"
        if action == "decision":
            return f"recorded decision {m.decision_add(kw['summary'], kw.get('rationale'), kw.get('alternatives'), kw.get('plan_id'), kw.get('commit_sha'))}"
        if action == "decision_supersede":
            m.decision_supersede(int(kw["decision_id"]))
            return "ok"
        if action == "mistake":
            return f"recorded mistake {m.mistake_add(kw['description'], kw.get('root_cause'), kw.get('fix'), kw.get('lesson'))}"
        if action == "file_note":
            m.file_note(
                kw["path"], kw.get("summary"), kw.get("notes"), kw.get("commit_sha")
            )
            return "ok"
        if action == "knowledge_register":
            m.knowledge_register(
                kw["folder"],
                kw["kind"],
                kw.get("applies_to"),
                kw.get("use_when"),
                kw.get("summary"),
            )
            return "ok"
        if action == "tool_register":
            m.tool_register(kw["name"], kw.get("purpose"), kw.get("task_ref"))
            return "ok"
        if action == "tool_stale":
            m.tool_stale(kw["name"])
            return "ok"
        if action == "context":
            import json

            return json.dumps(m.context_pack(), default=str)
        return f"ERROR: unknown memory action {action!r}"

    # -- knowledge ---------------------------------------------------------------
    def _t_knowledge(self, query: str = "") -> str:
        from context import load_knowledge_entries

        entries = load_knowledge_entries(self.kdir)
        toks = [t for t in re.split(r"[^a-z0-9]+", (query or "").lower()) if t]
        scored = []
        for e in entries:
            hay = " ".join(
                filter(
                    None,
                    [
                        e.get("folder"),
                        e.get("use_when"),
                        e.get("applies_to"),
                        e.get("summary"),
                    ],
                )
            ).lower()
            score = sum(1 for t in toks if t in hay) if toks else 1
            scored.append((score, e))
        scored.sort(key=lambda x: -x[0])
        lines: list[str] = []
        for score, e in scored[:8]:
            folder = e["folder"]
            lines.append(
                f"[match={score}] {folder} ({e.get('kind')}): {e.get('summary')}"
            )
            lines.append(f"    use_when: {e.get('use_when')}")
            if (self.kdir / folder / "_meta.yaml").exists():
                lines.append(
                    f"    -> read_file {folder}/_meta.yaml for the full discipline, then any material in the folder"
                )
        return "\n".join(lines) or "(no knowledge folders found)"

    # -- finish -------------------------------------------------------------------
    def _t_finish(self, summary: str) -> str:
        return f"FINISH_REQUESTED: {summary}"


# --------------------------------------------------------------------------- schemas
def _fn(name: str, description: str, properties: dict, required: list[str]) -> dict:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {
                "type": "object",
                "properties": properties,
                "required": required,
            },
        },
    }


_MEMORY_PROPS = {
    "action": {
        "type": "string",
        "enum": [
            "plan_create",
            "plan_set",
            "task_add",
            "task_set",
            "decision",
            "decision_supersede",
            "mistake",
            "file_note",
            "knowledge_register",
            "tool_register",
            "tool_stale",
            "context",
        ],
    },
    "slug": {"type": "string"},
    "goal": {"type": "string"},
    "plan_path": {"type": "string"},
    "plan_id": {"type": "integer"},
    "ordinal": {"type": "integer"},
    "description": {"type": "string"},
    "acceptance": {"type": "string"},
    "verifier": {"type": "string"},
    "task_id": {"type": "integer"},
    "status": {"type": "string"},
    "commit_sha": {"type": "string"},
    "note": {"type": "string"},
    "summary": {"type": "string"},
    "rationale": {"type": "string"},
    "alternatives": {"type": "string"},
    "decision_id": {"type": "integer"},
    "lesson": {"type": "string"},
    "path": {"type": "string"},
    "notes": {"type": "string"},
    "folder": {"type": "string"},
    "kind": {"type": "string"},
    "applies_to": {"type": "string"},
    "use_when": {"type": "string"},
    "name": {"type": "string"},
    "purpose": {"type": "string"},
    "task_ref": {"type": "string"},
}

TOOLS = [
    _fn(
        "read_file",
        "Read a file (line-numbered, capped at 200KB).",
        {
            "path": {"type": "string"},
            "start_line": {"type": "integer"},
            "end_line": {"type": "integer"},
        },
        ["path"],
    ),
    _fn(
        "write_file",
        "Create or overwrite a file inside the project.",
        {"path": {"type": "string"}, "content": {"type": "string"}},
        ["path", "content"],
    ),
    _fn("list_dir", "List a directory.", {"path": {"type": "string"}}, []),
    _fn(
        "grep",
        "Regex search across project files.",
        {
            "pattern": {"type": "string"},
            "path": {"type": "string"},
            "limit": {"type": "integer"},
        },
        ["pattern"],
    ),
    _fn(
        "run",
        "Run a shell command in the project (setup, inspection, build). "
        "Does NOT open the commit gate.",
        {"command": {"type": "string"}},
        ["command"],
    ),
    _fn(
        "verify",
        "Run the task's acceptance verifier. Green opens the commit gate; "
        "red means record a mistake entry, fix, re-verify.",
        {"command": {"type": "string"}},
        ["command"],
    ),
    _fn(
        "git",
        "Run a git command (status, add, diff, log, show, commit, rev-parse). "
        "commit is REFUSED until a green verify has run since the last write.",
        {"args": {"type": "string"}},
        ["args"],
    ),
    _fn(
        "memory",
        "Plan/task/decision/mistake/file-note/knowledge/tool registry operations. "
        "See the action enum; supply the fields for that action.",
        _MEMORY_PROPS,
        ["action"],
    ),
    _fn(
        "knowledge",
        "Find knowledge folders (style, disciplines, references) matching a query.",
        {"query": {"type": "string"}},
        [],
    ),
    _fn(
        "finish",
        "End the run. Only call when the goal is done (all verifiers green) "
        "or you are blocked — include an honest status report.",
        {"summary": {"type": "string"}},
        ["summary"],
    ),
]
