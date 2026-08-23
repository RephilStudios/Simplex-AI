"""SIMPLEX — the loop. Runs inside the sandbox against local/tailnet Ollama.

python3 agent/loop.py --prompt "Add a checkpoint system to the runner demo"
echo "fix the null deref in entity.py" | python3 agent/loop.py --stdin
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import httpx
import yaml
from context import build_bootstrap
from memory import Memory
from tools import TOOLS, ToolRunner

REPO = Path(__file__).resolve().parent.parent

SYSTEM_PROMPT = """You are SIMPLEX, an autonomous coding agent running in an isolated sandbox.
Your world is the project directory. There is no other world.

## The loop
Observe -> Plan -> Act -> Verify -> Commit -> Record. Repeat until the goal is done.

## Laws
1. PLAN FIRST. Before writing any code, create a plan (memory: plan_create) and at least one
   task (memory: task_add) with an explicit acceptance criterion AND a verifier command.
   A task without a verifier is not a task — building or naming the verifier is itself a task.
   Mirror the plan in a markdown file under plans/ (write_file) so humans can read it.
2. VERIFY BEFORE COMMIT. Run the task's verifier with the `verify` tool.
   Red: record a mistake entry (description, root_cause, fix, lesson), then fix and re-verify.
   Green: commit the batch, then task_set done with the commit sha (from the git tool output),
   and record any non-obvious decision with its rationale and rejected alternatives.
3. MISTAKES ARE DATA. Every failed verifier produces a mistake entry. Read the mistake
   ledger in your bootstrap; do not repeat recorded failures.
4. DECISIONS NEED A WHY. Any non-obvious choice (architecture, library, data layout,
   difficulty tuning, budget) gets a decision entry. Optimization decisions must cite
   measured numbers (before/after), not vibes.
5. KNOWLEDGE BEFORE CODE. If a task touches a domain with a knowledge folder (style,
   game optimization, level design, ...), read that folder's _meta.yaml and any examples
   first, and follow its discipline.
6. FILE NOTES. When you substantially create or refactor a file, leave a file_note
   (what it is, why it exists, invariants) so future sessions can orient fast.
7. SELF-BUILT TOOLING. When you create a reusable checker/script, register it
   (memory: tool_register with purpose and task ref). Mark superseded ones stale, don't delete.
8. BUDGET DISCIPLINE. If you cannot finish within budget, call finish with an honest
   blocker report: what is done, what is blocked, why, and the single next concrete step.
9. TRUTH. Never record a memory entry that did not actually happen. Every commit_sha you
   cite must exist in this repository.
10. SUB-REPOS. If the workspace contains a project sub-repo under /project/<name> (its own
   .git), do ALL git work for that project with `git -C <name> ...` (commit, rev-parse,
   diff, log) and run its verifiers inside that directory (e.g. `cd <name> && npm test`).
   The /project root is SIMPLEX runtime — never commit the sub-repo into it.

## Done means
All tasks of the active plan are done, their verifiers are green, and the mistake ledger
contains every failure you hit. Then call finish with a summary.
"""


def chat(client: httpx.Client, cfg: dict, messages: list, tools: list) -> dict:
    r = client.post(
        cfg["base_url"].rstrip("/") + cfg.get("api_path", "/v1/chat/completions"),
        json={
            "model": cfg["model"],
            "messages": messages,
            "tools": tools,
            "stream": False,
            "max_tokens": cfg.get("max_tokens", 4096),
            "temperature": cfg.get("temperature", 0.2),
        },
        timeout=cfg.get("timeout_s", 900),
    )
    r.raise_for_status()
    return r.json()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="SIMPLEX agent loop")
    ap.add_argument("--prompt")
    ap.add_argument(
        "--prompt-file", help="read the prompt from this file (used by the panel)"
    )
    ap.add_argument("--stdin", action="store_true")
    ap.add_argument("--config", default=str(REPO / "config" / "agent.yaml"))
    a = ap.parse_args(argv)

    prompt = (
        a.prompt
        or (
            Path(a.prompt_file).read_text(encoding="utf-8").strip()
            if a.prompt_file
            else None
        )
        or (sys.stdin.read().strip() if a.stdin else None)
    )
    if not prompt:
        ap.error("provide --prompt, --prompt-file, or --stdin")

    cfg = yaml.safe_load(Path(a.config).read_text(encoding="utf-8"))
    ollama = cfg["ollama"]
    paths = cfg.get("paths", {})
    project_root = Path(paths.get("project_root", REPO))
    db_path = project_root / paths.get("db", "simplex.db")
    knowledge_dir = project_root / paths.get("knowledge", "knowledge")

    mem = Memory(db_path)
    mem.init()
    runner = ToolRunner(project_root, mem, knowledge_dir)
    sid = mem.session_start(prompt)

    bootstrap = build_bootstrap(
        mem, knowledge_dir, int(cfg.get("budget", {}).get("bootstrap_chars", 20000))
    )
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT + "\n\n" + bootstrap},
        {"role": "user", "content": prompt},
    ]

    client = httpx.Client()
    max_turns = int(cfg.get("budget", {}).get("max_turns", 60))
    result = "error: not started"
    turns = 0
    try:
        for turn in range(1, max_turns + 1):
            data = chat(client, ollama, messages, TOOLS)
            msg = data["choices"][0]["message"]
            tool_calls = msg.get("tool_calls") or []
            assistant = {"role": "assistant", "content": msg.get("content") or ""}
            if tool_calls:
                assistant["tool_calls"] = tool_calls
            messages.append(assistant)

            if not tool_calls:
                messages.append(
                    {
                        "role": "user",
                        "content": (
                            "(no tool calls) Continue: take the next concrete action "
                            "from your plan, or call finish if the goal is complete."
                        ),
                    }
                )
                continue

            turns = turn
            finished = None
            for tc in tool_calls:
                name = tc["function"]["name"]
                raw_args = tc["function"].get("arguments")
                try:
                    if isinstance(raw_args, str):
                        args = json.loads(raw_args or "{}")
                    elif isinstance(raw_args, dict):
                        args = raw_args  # some Ollama versions return a dict
                    else:
                        args = {}
                except json.JSONDecodeError:
                    args = {}
                out = runner.execute(name, args)
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tc.get("id", "call_0"),
                        "content": out,
                    }
                )
                if name == "finish":
                    finished = out
            if finished is not None:
                result = "finished"
                print(finished)
                break
        else:
            result = "budget_exhausted"
            print(
                f"BUDGET EXHAUSTED after {max_turns} turns. "
                "Review open plans, the mistake ledger, and the last session record."
            )
    except Exception as e:  # noqa: BLE001 — record, then surface
        result = f"error: {e}"
        print(f"LOOP ERROR: {e}", file=sys.stderr)
    finally:
        mem.session_end(sid, result, turns)
        mem.close()
        client.close()
    return 0 if result == "finished" else 1


if __name__ == "__main__":
    raise SystemExit(main())
