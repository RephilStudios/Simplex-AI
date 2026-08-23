# SIMPLEX Architecture

## 1. Two sources of truth, anchored to each other

- **Git** = truth about *what the code is now* (history, diffs, rollback).
- **SQLite** (`simplex.db`, one per project, checked in) = truth about *why*
  (plans, tasks, decisions, mistakes, file context, knowledge registry, sessions).

Every memory row that affects code stores a `commit_sha`. Consequences:

- "Why did we do it this way?" → query `decisions` → `git show <sha>`.
- Rollback = `git revert` + mark affected rows `superseded`.
- A memory entry whose SHA doesn't exist was never made → hallucination detection for free.

### Tables

| Table | Purpose |
|---|---|
| `sessions` | Every invocation: prompt, turns, outcome — audit trail / future training data |
| `plans` | Top-level goals: active / done / abandoned (+reason), opened & closed commit |
| `tasks` | Sub-tasks; each carries `acceptance` + `verifier` at plan time |
| `decisions` | The why: summary, rationale, rejected alternatives, status, commit |
| `mistakes` | The ledger: description, root_cause, fix, lesson — surfaced every bootstrap |
| `file_notes` | Per-file context: summary + notes, anchored to last commit seen |
| `knowledge` | Registry of knowledge folders (mirrors `knowledge/manifest.yaml`) |
| `tools_registry` | Agent-built tools/verifiers: purpose, linked task, active/stale |

## 2. The loop

Single loop, hard budgets, objective exit conditions. `agent/loop.py` calls the Ollama
OpenAI-compatible endpoint (`/v1/chat/completions`) with the tool schemas from
`agent/tools.py`, executes tool calls, and appends results. Rules that matter:

1. **Plan first** — no code before a plan + task with an explicit verifier.
2. **Verify before commit** — enforced in the dispatcher: `git commit` is refused until
   a green `verify` has run since the last write. This is the single biggest
   reliability lever in the system.
3. **Mistakes are data** — every red verifier → `mistakes` row; the ledger is injected
   at every bootstrap so failures don't repeat.
4. **Decisions need a why** — non-obvious choices get a `decisions` row with rationale
   and rejected alternatives.
5. **Budget discipline** — turn cap; on exhaustion the agent must emit an honest
   blocker report (done / blocked / why / next step).
6. **Truth** — memory entries must describe events that actually happened.

## 3. Verification tiers

- **Tier 1 (system):** build/test/lint — the project's own toolchain.
- **Tier 2 (agent-built, per-task):** purpose-specific verifiers in
  `.agent/tools/`, registered in `tools_registry` with purpose + task ref.
  "Create verifier X" is a *task*, so self-built tooling is auditable.
- **Tier 3 (ad-hoc):** `run` one-liners — cheap, unenforced, fine.

## 4. Knowledge = manifest-driven context injection

`knowledge/manifest.yaml` is the only knowledge artifact read at bootstrap. Each
folder carries a `_meta.yaml` with `kind` (style | discipline | reference),
`use_when`, `applies_to`, and dense rules. No vector DB in v1 — grep + manifest
gets 90% of the value; embeddings are a v2 escape hatch for whole books.

Pre-loaded disciplines (v0):

- `game-dev/optimization` — measure-first, frame budgets, zero-allocation steady
  state, spatial partitioning, batching/culling, SoA memory layout. Optimization
  decisions must cite measured numbers.
- `game-dev/level-design` — flow, guided attention (3–4 cues, not 10), wayfinding,
  learning loops, safe-space rhythm, reward cadence, fail-forward, difficulty levers
  ordered information > position > resources > raw stats, ~5min pacing loops.
- `python-style` — reference module to mimic for project Python.

## 5. Sandbox contract (LXC, Ubuntu 24.04, unprivileged)

```
Host:  orchestrator-ish scripts only (setup, file push, run agent)
     │  project + simplex.db = the ONLY world
Container:
  • unprivileged, CPU/mem limits
  • static bridge 10.66.66.0/24
  • egress lockdown (nftables in container netns, policy drop):
      DNS → gateway, 11434 → 10.66.66.0/24 (local Ollama)
      100.64.0.0/10 (tailnet mode: Ollama via Tailscale)
```

Ollama is reached either on the LXC bridge host (default, cleanest) or over the
tailnet (tailscaled in the container; `simplex.nft` allows the 100.64.0.0/10 range).
Everything else is dropped — that's why a fully agentic loop is acceptable inside.

## 6. Deliberately NOT built (v1)

- Vector DB / RAG infra
- Multi-agent orchestration (single agent, strong artifacts)
- Per-action LLM reflection passes (reflection happens at task boundaries)
- Fine-tuning on knowledge folders (context injection instead)
