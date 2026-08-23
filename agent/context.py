"""Bootstrap context assembly: fit the agent's opening world-state in a token budget.

The manifest is the only knowledge artifact read here — folders are pulled
lazily by the agent when a task matches their use_when / applies_to.
"""

from __future__ import annotations

from pathlib import Path


def load_knowledge_entries(knowledge_dir: Path) -> list[dict]:
    """Manifest-driven list of knowledge folders.

    Reads knowledge/manifest.yaml if present; otherwise falls back to walking
    the tree for _meta.yaml files so folders still work unregistered.
    """
    kdir = Path(knowledge_dir)
    entries: list[dict] = []
    manifest = kdir / "manifest.yaml"
    if manifest.exists():
        try:
            import yaml

            data = yaml.safe_load(manifest.read_text(encoding="utf-8")) or {}
            for f in data.get("folders", []):
                entries.append(f)
            if entries:
                return entries
        except Exception:
            pass  # fall through to walk
    for meta in sorted(kdir.rglob("_meta.yaml")):
        d: dict = {}
        try:
            import yaml

            d = yaml.safe_load(meta.read_text(encoding="utf-8")) or {}
        except Exception:
            pass
        try:
            rel = meta.parent.relative_to(kdir).as_posix()
        except ValueError:
            continue
        entries.append(
            {
                "folder": rel,
                "kind": d.get("kind", "reference"),
                "applies_to": d.get("applies_to"),
                "use_when": d.get("use_when"),
                "summary": d.get("summary") or d.get("title"),
            }
        )
    return entries


def build_bootstrap(mem, knowledge_dir: Path, max_chars: int = 20000) -> str:
    pack = mem.context_pack()
    L: list[str] = []

    L.append("=== OPEN PLANS ===")
    if pack["active_plans"]:
        for p in pack["active_plans"]:
            L.append(f"plan #{p['id']} [{p['slug']}] {p['goal']}")
            for t in p["tasks"]:
                L.append(f"  - task #{t['id']} ({t['status']}): {t['description']}")
                L.append(
                    f"    acceptance: {t['acceptance']} | verifier: {t['verifier'] or 'NONE — name one'}"
                )
    else:
        L.append("(none yet — create a plan with verifiers before writing code)")

    L.append("\n=== MISTAKE LEDGER (do not repeat) ===")
    if pack["recent_mistakes"]:
        for m in pack["recent_mistakes"]:
            L.append(
                f"- {m['description']} | cause: {m['root_cause'] or '-'} | lesson: {m['lesson'] or '-'}"
            )
    else:
        L.append("(clean so far)")

    L.append("\n=== RECENT DECISIONS (the why) ===")
    if pack["recent_decisions"]:
        for d in pack["recent_decisions"]:
            L.append(
                f"- {d['summary']} | why: {d['rationale'] or '-'} | commit: {d['commit_sha'] or '-'}"
            )
    else:
        L.append("(none yet)")

    L.append("\n=== FILE NOTES ===")
    if pack["file_notes"]:
        for f in pack["file_notes"]:
            extra = f" | {f['context_notes']}" if f["context_notes"] else ""
            L.append(f"- {f['path']}: {f['summary'] or '-'}{extra}")
    else:
        L.append("(none yet)")

    L.append("\n=== KNOWLEDGE FOLDERS (read a folder before touching its domain) ===")
    for e in load_knowledge_entries(knowledge_dir):
        L.append(
            f"- {e['folder']} [{e.get('kind')}]: {e.get('summary')} — "
            f"use when: {e.get('use_when') or '-'}"
        )

    text = "\n".join(L)
    return text[:max_chars]
