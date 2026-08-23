# SIMPLEX

An autonomous coding agent with a deliberately **small loop** and deliberately **large
structure**: per-project memory, plan-first workflow, an enforced verify-before-commit
gate, a git-anchored decision ledger, manifest-driven knowledge folders (including
professional game disciplines), and an LXC sandbox it runs inside.

**Design principle:** keep the loop stupidly small (observe → act → verify → commit →
record); put all the intelligence in the artifacts the agent reads and writes, not in
extra loop machinery.

## The loop

```mermaid
flowchart TD
    A[Observe: bootstrap context from memory + knowledge manifest] --> B{Plan exists for goal?}
    B -- no --> C[plan_create + task_add with acceptance criteria AND verifiers]
    C --> D[Act: read / write / run]
    B -- yes --> D
    D --> E[Verify: task's verifier via verify tool]
    E -- red --> F[mistake entry: cause, fix, lesson] --> D
    E -- green --> G[git commit → SHA anchors the batch]
    G --> H[task_set done + decision entry with rationale]
    H --> B
    B -- plan complete --> I[finish: summary or honest blocker report]
```

## Quickstart (local dev, outside the sandbox)

```bash
pip install -r requirements.txt
python3 agent/memory.py --db simplex.db init
python3 agent/loop.py --prompt "Scaffold a small Python CLI that tracks todos"
```

Point `config/agent.yaml` at your Ollama endpoint first (local or tailnet).

## Web panel (easiest path)

A single-page control plane runs on the Proxmox host and does all of the above
from the browser — build template, create workspace (drag a game zip in),
run the agent and watch the log, view plans/mistakes/decisions, harvest a zip,
start/stop/destroy:

```bash
# on sutton-tech, after git clone of this repo to ~/simplex-ai
pip3 install --break-system-packages fastapi uvicorn
cp simpanel/simpanel.service /etc/systemd/system/
sed -i 's/change-me/<your-secret>/' /etc/systemd/system/simpanel.service
systemctl enable --now simpanel
```

Open `http://192.168.0.232:8771` (or `http://sutton-tech.tail84b2bd.ts.net:8771`).
Set `SIMPANEL_TOKEN` in the unit — it is a control plane, keep it behind a secret.

## Run in the sandbox (recommended)

### Proxmox (sutton-tech) — the pullable template

One-time manual step: add the **ubuntu-24.04** OS template in the Proxmox UI
(Datacenter → local → Templates → Add). Then on the Proxmox host:

```bash
# 1. Build the base template (VMID 901) — runtime + lockdown, no project code
MODE=lan ./scripts/setup-proxmox.sh template

# 2. One workspace per project (VMID 300-399, petri-style naming + guards)
MODE=lan ./scripts/setup-proxmox.sh clone jump-runner 301 /path/to/jump-runner-repo

# 3. Run the agent inside it
pct exec 301 -- bash -lc "cd /project && python3 agent/loop.py --prompt '...'"

# 4. Wipe a workspace (triple-guard: range + hostname + not the base)
./scripts/setup-proxmox.sh destroy 301
```

Template (901) = pullable artifact; clone = isolated sandbox with its own
`simplex.db`. Ollama stays on the DGX Spark (`qwen3.6:35-a3b`); the container
reaches it at `192.168.0.229:11434` (LAN) or `100.64.0.0/10` (tailnet) —
nothing else is reachable (`config/lxc/simplex.nft`).

### Standalone LXD (any Linux box)

```bash
./scripts/setup-lxc.sh
lxc exec simplex -- bash -lc "cd /project && python3 agent/loop.py --prompt '...'"
```

Setup creates an unprivileged Ubuntu 24.04 container, installs deps with egress
unlocked, pushes this repo to `/project`, then applies the egress lockdown
(`config/lxc/simplex.nft`): **the only outbound traffic allowed is DNS + port 11434**
(to the bridge host, or the tailnet range). That single rule is the security boundary
that makes a fully agentic loop safe to run.

## Memory CLI (human- or agent-facing)

```bash
python3 agent/memory.py --db simplex.db plan-create 0001-todo-cli "A todo CLI" --plan-path plans/0001-todo-cli.md
python3 agent/memory.py --db simplex.db task-add 1 1 "Define storage" "load/save round-trips" --verifier "pytest -q tests/test_store.py"
python3 agent/memory.py --db simplex.db decision "JSON file store" "zero deps, debuggable by hand"
python3 agent/memory.py --db simplex.db mistake "crash on empty file" "no guard for missing key" "added default" "check optional keys at boundary"
python3 agent/memory.py --db simplex.db context   # full JSON pack
```

## Adding knowledge / discipline folders

1. Put your material in `knowledge/<folder>/` (books, style examples, discipline briefs).
2. Write a `_meta.yaml` (`kind`, `summary`, `use_when`, `applies_to`, `rules`).
3. Add a row to `knowledge/manifest.yaml`.
4. Register it: `python3 agent/memory.py --db simplex.db knowledge-register "<folder>" discipline --use-when "..."`

The agent reads **only the manifest at bootstrap** (a few hundred tokens), then pulls a
folder's contents when a task matches its `use_when` / `applies_to`. Pre-loaded
disciplines: `game-dev/optimization` and `game-dev/level-design`.

## Enforcement (what the runtime actually refuses)

- `git commit` is **refused** while there are unverified writes since the last green
  `verify` run — the gate is in the tool dispatcher, not in the prompt.
- All file writes are confined to the project root.
- Memory writes go through the validated `Memory` class (schema-checked), not raw SQL.
- Budgets: hard turn cap per invocation; exhaustion produces a structured blocker report
  and a `budget_exhausted` session record.

## Layout

```
agent/        loop.py, tools.py, memory.py, context.py, schema.sql
config/       agent.yaml (runtime), lxc/ (container def + egress lockdown)
knowledge/    manifest.yaml + discipline/style folders
plans/        markdown plan mirrors (DB is canonical)
scripts/      setup-lxc.sh (host-side)
templates/    plan.md
```

## Roadmap (v2, only if needed)

- Embedding retrieval for very large knowledge folders (books) — grep first, vectors later.
- Parallel sub-agents for independent plan tasks.
- LXC snapshot-per-plan for one-command rollback of a rogue plan.
- Self-training data: the `sessions` table is already an audit trail of full runs.
