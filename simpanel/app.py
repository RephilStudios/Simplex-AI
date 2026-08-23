"""SIMPLEX panel — thin web control plane over Proxmox (pct) on the host.

Everything heavy already exists: base template (901), egress lockdown, the
agent loop, the memory layer. This just orchestrates `pct` from the browser.

Run (on the Proxmox host, e.g. sutton-tech):
  pip3 install --break-system-packages fastapi uvicorn
  SIMPANEL_REPO_DIR=~/simplex-ai python3 -m uvicorn app:app --host 0.0.0.0 --port 8771

Security: set SIMPANEL_TOKEN=<secret> and bind to your LAN/tailnet only.
Anyone who can reach this port can provision and run containers — it is a
control plane, not a sandbox.
"""

from __future__ import annotations

import base64
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

HERE = Path(__file__).resolve().parent
REPO_DIR = Path(os.environ.get("SIMPANEL_REPO_DIR", str(Path.home() / "simplex-ai")))
BASE_VMID = 901
RANGE = range(300, 400)
PREFIX = "simplex-"
TOKEN = os.environ.get("SIMPANEL_TOKEN", "")

app = FastAPI(title="SIMPLEX panel")


# --------------------------------------------------------------------------- infra
def _sh(cmd: list[str], timeout: int = 600) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired as e:
        raise HTTPException(504, f"timed out: {' '.join(cmd[:4])}...") from e


def _pct(*args: str, timeout: int = 600) -> str:
    r = _sh(["pct", *args], timeout=timeout)
    if r.returncode != 0:
        raise HTTPException(500, (r.stderr or r.stdout or "pct failed").strip()[:2000])
    return r.stdout


def _hostname(vmid: int) -> str:
    cfg = _pct("config", str(vmid))
    for line in cfg.splitlines():
        if line.startswith("hostname="):
            return line.split("=", 1)[1]
    return ""


def _project_name(vmid: int) -> str:
    m = re.match(rf"{PREFIX}(?P<name>.+)-{vmid}$", _hostname(vmid))
    return m.group("name") if m else _hostname(vmid)


def _guard(vmid: int) -> None:
    """Triple-guard: range, not-base, hostname prefix (Petri conventions)."""
    if vmid not in RANGE:
        raise HTTPException(400, f"vmid {vmid} outside 300-399")
    if vmid == BASE_VMID:
        raise HTTPException(400, "refusing to touch the base template")
    if not _hostname(vmid).startswith(PREFIX):
        raise HTTPException(400, "not a simplex- workspace")


def _base_present() -> bool:
    try:
        _pct("config", str(BASE_VMID))
        return True
    except HTTPException:
        return False


def _workspaces() -> list[dict]:
    out = []
    for line in _pct("list").splitlines():
        parts = line.split()
        if len(parts) < 3 or not parts[0].isdigit():
            continue
        vmid, name, status = int(parts[0]), parts[1], parts[2]
        if vmid == BASE_VMID:
            continue
        if vmid in RANGE and name.startswith(PREFIX):
            m = re.match(rf"{PREFIX}(?P<name>.+)-{vmid}$", name)
            out.append(
                {
                    "vmid": vmid,
                    "name": name,
                    "project": m.group("name") if m else name,
                    "status": status,
                }
            )
    return sorted(out, key=lambda w: w["vmid"])


def _running(vmid: int) -> bool:
    try:
        out = _pct(
            "exec",
            str(vmid),
            "--",
            "bash",
            "-lc",
            "test -d /proc/$(cat /project/.agent/run.pid 2>/dev/null) && echo running || echo done",
            timeout=30,
        )
        return "running" in out
    except HTTPException:
        return False


@app.middleware("http")
async def _auth(request: Request, call_next):
    if TOKEN and request.url.path.startswith("/api/"):
        if request.headers.get("x-sim-token") != TOKEN:
            raise HTTPException(401, "missing or bad X-SIM-TOKEN")
    return await call_next(request)


# --------------------------------------------------------------------------- routes
@app.get("/api/health")
def health():
    return {"ok": True, "repo": str(REPO_DIR), "base_template": _base_present()}


@app.post("/api/template")
def build_template():
    """One-time / rebuild: build base template 901 from the repo's setup script."""
    script = REPO_DIR / "scripts" / "setup-proxmox.sh"
    if not script.exists():
        raise HTTPException(
            500, f"repo not found at {REPO_DIR} — set SIMPANEL_REPO_DIR"
        )
    r = _sh(["bash", str(script), "template"], timeout=3600)
    if r.returncode != 0:
        raise HTTPException(500, (r.stderr or r.stdout)[-3000:])
    return {"ok": True, "output": r.stdout[-3000:]}


@app.get("/api/workspaces")
def list_workspaces():
    return {"base_template": _base_present(), "workspaces": _workspaces()}


@app.post("/api/workspaces")
async def create_workspace(request: Request):
    body = await request.json()
    name = re.sub(r"[^a-z0-9-]+", "-", (body.get("name") or "").lower()).strip("-")
    if not name or len(name) > 40:
        raise HTTPException(400, "name required (lowercase, max 40 chars)")
    if not _base_present():
        raise HTTPException(500, "base template 901 missing — build it first")
    used = {w["vmid"] for w in _workspaces()}
    vmid = next((v for v in RANGE if v not in used), None)
    if vmid is None:
        raise HTTPException(500, "no free vmid in 300-399")

    _pct("clone", str(BASE_VMID), str(vmid), f"{PREFIX}{name}-{vmid}")
    try:
        game_zip = body.get("game_zip")  # base64 of a zip, optional
        if game_zip:
            up = Path(tempfile.gettempdir()) / f"simplex-up-{vmid}-{time.time_ns()}.zip"
            up.write_bytes(base64.b64decode(game_zip))
            _pct("push", str(vmid), str(up), "/tmp/game.zip")
            _pct(
                "exec",
                str(vmid),
                "--",
                "python3",
                "-c",
                "import zipfile, shutil, pathlib;"
                f"d=pathlib.Path('/project/{name}');"
                "d.mkdir(parents=True, exist_ok=True);"
                "zipfile.ZipFile('/tmp/game.zip').extractall(d);"
                "top=[x for x in d.iterdir() if not x.name.startswith('.')];"
                "if len(top)==1 and top[0].is_dir() and (top[0]/'.git').exists() and not (d/'.git').exists():"
                " [shutil.move(str(i), str(d/i.name)) for i in top[0].iterdir()];"
                " top[0].rmdir()",
            )
            up.unlink(missing_ok=True)
        else:
            _pct("exec", str(vmid), "--", "mkdir", "-p", f"/project/{name}")
    except HTTPException:
        try:
            _pct("stop", str(vmid))
        except HTTPException:
            pass
        try:
            _pct("delete", str(vmid))
        except HTTPException:
            pass
        raise
    _pct("start", str(vmid))
    return {
        "ok": True,
        "vmid": vmid,
        "name": name,
        "hint": "workspace started — give it a prompt or push a repo later",
    }


@app.post("/api/workspaces/{vmid}/start")
def start(vmid: int):
    _guard(vmid)
    _pct("start", str(vmid))
    return {"ok": True}


@app.post("/api/workspaces/{vmid}/stop")
def stop(vmid: int):
    _guard(vmid)
    _pct("stop", str(vmid))
    return {"ok": True}


@app.post("/api/workspaces/{vmid}/destroy")
async def destroy(vmid: int, request: Request):
    _guard(vmid)
    try:
        body = await request.json()
    except Exception:
        body = {}
    if body.get("confirm") != _project_name(vmid):
        raise HTTPException(400, "confirm must exactly match the project name")
    try:
        _pct("stop", str(vmid))
    except HTTPException:
        pass
    _pct("delete", str(vmid))
    return {"ok": True}


@app.post("/api/workspaces/{vmid}/run")
async def run(vmid: int, request: Request):
    _guard(vmid)
    body = await request.json()
    prompt = (body.get("prompt") or "").strip()
    if not prompt:
        raise HTTPException(400, "prompt required")
    if _running(vmid):
        raise HTTPException(409, "agent already running in this workspace")
    pf = Path(tempfile.gettempdir()) / f"simplex-prompt-{vmid}-{time.time_ns()}.txt"
    pf.write_text(prompt, encoding="utf-8")
    try:
        _pct("exec", str(vmid), "--", "mkdir", "-p", "/project/.agent")
        _pct("push", str(vmid), str(pf), "/project/.agent/prompt.txt")
        _pct(
            "exec",
            str(vmid),
            "--",
            "bash",
            "-lc",
            "cd /project && nohup python3 agent/loop.py --prompt-file /project/.agent/prompt.txt "
            "> /project/.agent/run.log 2>&1 & echo $! > /project/.agent/run.pid",
        )
    finally:
        pf.unlink(missing_ok=True)
    return {"ok": True, "hint": "agent started — poll /log"}


@app.get("/api/workspaces/{vmid}/log")
def log(vmid: int, after: int = 0):
    _guard(vmid)
    try:
        out = _pct(
            "exec",
            str(vmid),
            "--",
            "bash",
            "-lc",
            f"tail -n +{after + 1} /project/.agent/run.log 2>/dev/null; "
            "echo TOTAL=$(( $(wc -l < /project/.agent/run.log 2>/dev/null || echo 0) ))",
            timeout=30,
        )
    except HTTPException:
        return {"lines": [], "total": 0, "running": False}
    lines = out.splitlines()
    total = 0
    if lines and lines[-1].startswith("TOTAL="):
        total = int(lines[-1].split("=", 1)[1])
        lines = lines[:-1]
    return {"lines": lines, "total": total, "running": _running(vmid)}


@app.get("/api/workspaces/{vmid}/memory")
def memory(vmid: int):
    _guard(vmid)
    out = _pct(
        "exec",
        str(vmid),
        "--",
        "python3",
        "/project/agent/memory.py",
        "--db",
        "/project/simplex.db",
        "context",
        timeout=60,
    )
    return json.loads(out)


@app.post("/api/workspaces/{vmid}/harvest")
def harvest(vmid: int):
    """Pull the project sub-repo out of the container and hand back a zip."""
    _guard(vmid)
    name = _project_name(vmid)
    dest = Path(tempfile.gettempdir()) / f"simplex-harvest-{vmid}-{int(time.time())}"
    dest.mkdir(parents=True, exist_ok=True)
    try:
        _pct("pull", str(vmid), f"/project/{name}", str(dest / name), timeout=3600)
        zpath = dest / f"simplex-{name}-{vmid}.zip"
        r = _sh([sys.executable, "-m", "zipfile", "-c", str(zpath), str(dest / name)])
        if r.returncode != 0:
            raise HTTPException(500, (r.stderr or r.stdout)[-1000:])
        return FileResponse(
            zpath, media_type="application/zip", filename=f"simplex-{name}-{vmid}.zip"
        )
    finally:
        shutil.rmtree(dest, ignore_errors=True)


app.mount("/", StaticFiles(directory=HERE / "static", html=True), name="ui")
