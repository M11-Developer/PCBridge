"""Tools the agent can call. Every tool gets validated args and returns a dict."""
from __future__ import annotations

import os
import signal
import subprocess
import time
import uuid
from pathlib import Path
from typing import Any

from policy import Policy, PolicyError

MAX_OUTPUT = 60_000
IS_WIN = os.name == "nt"


def cut(text: str, limit: int = MAX_OUTPUT) -> tuple[str, bool]:
    if len(text) <= limit:
        return text, False
    half = limit // 2
    return f"{text[:half]}\n...[{len(text) - limit} chars omitted]...\n{text[-half:]}", True


def _text(b: bytes | str | None) -> str:
    if b is None:
        return ""
    return b.decode("utf-8", "replace") if isinstance(b, bytes) else b


def kill_tree(pid: int) -> None:
    if IS_WIN:
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"],
                       capture_output=True, timeout=30)
    else:
        try:
            os.killpg(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass


class Jobs:
    """Long-running processes (dev servers, watchers). Output goes to log files."""

    def __init__(self, log_dir: Path) -> None:
        self.dir = log_dir
        self.dir.mkdir(parents=True, exist_ok=True)
        self.jobs: dict[str, dict[str, Any]] = {}

    def start(self, argv: list[str], work: Path) -> dict[str, Any]:
        job_id = uuid.uuid4().hex[:8]
        log_path = self.dir / f"{job_id}.log"
        fh = open(log_path, "wb")
        kwargs: dict[str, Any] = {}
        if IS_WIN:
            kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
        else:
            kwargs["start_new_session"] = True
        proc = subprocess.Popen(argv, cwd=str(work), stdout=fh, stderr=subprocess.STDOUT,
                                stdin=subprocess.DEVNULL, **kwargs)
        self.jobs[job_id] = {"proc": proc, "log": log_path, "fh": fh, "argv": argv,
                             "started": time.time()}
        return {"job_id": job_id, "pid": proc.pid, "argv": argv, "cwd": str(work)}

    def status(self, job_id: str, tail_chars: int = 8000) -> dict[str, Any]:
        job = self.jobs.get(job_id)
        if not job:
            raise PolicyError(f"unknown job '{job_id}'")
        code = job["proc"].poll()
        text = job["log"].read_bytes().decode("utf-8", "replace")
        tail = text[-tail_chars:]
        return {"job_id": job_id, "running": code is None, "exit_code": code,
                "uptime_s": round(time.time() - job["started"], 1), "output_tail": tail,
                "output_truncated": len(text) > tail_chars}

    def stop(self, job_id: str) -> dict[str, Any]:
        job = self.jobs.get(job_id)
        if not job:
            raise PolicyError(f"unknown job '{job_id}'")
        if job["proc"].poll() is None:
            kill_tree(job["proc"].pid)
            try:
                job["proc"].wait(timeout=10)
            except subprocess.TimeoutExpired:
                pass
        job["fh"].close()
        return {"job_id": job_id, "stopped": True, "exit_code": job["proc"].poll()}

    def stop_all(self) -> int:
        n = 0
        for jid, job in list(self.jobs.items()):
            if job["proc"].poll() is None:
                self.stop(jid)
                n += 1
        return n


class Tools:
    def __init__(self, policy: Policy, jobs: Jobs) -> None:
        self.p = policy
        self.jobs = jobs

    # T0 -------------------------------------------------------------
    def list_projects(self) -> dict[str, Any]:
        root = Path(self.p.projects_root)
        root.mkdir(parents=True, exist_ok=True)
        names = sorted(d.name for d in root.iterdir() if d.is_dir() and not d.name.startswith("."))
        return {"projects_root": str(root), "projects": names}

    def list_dir(self, path: str = ".") -> dict[str, Any]:
        target = self.p.check_path(path)
        if not target.is_dir():
            raise PolicyError(f"not a folder: {target}")
        entries = []
        for child in sorted(target.iterdir())[:500]:
            try:
                entries.append({"name": child.name, "is_dir": child.is_dir(),
                                "size": child.stat().st_size if child.is_file() else None})
            except OSError:
                continue
        return {"path": str(target), "entries": entries}

    def read_file(self, path: str, max_chars: int = 200_000) -> dict[str, Any]:
        target = self.p.check_path(path)
        if not target.is_file():
            raise PolicyError(f"not a file: {target}")
        text, truncated = cut(target.read_text(encoding="utf-8", errors="replace"), max_chars)
        return {"path": str(target), "content": text, "truncated": truncated}

    def job_status(self, job_id: str) -> dict[str, Any]:
        return self.jobs.status(job_id)

    # T1 -------------------------------------------------------------
    def write_file(self, path: str, content: str) -> dict[str, Any]:
        if not isinstance(content, str):
            raise PolicyError("content must be a string")
        target = self.p.check_path(path, write=True)
        target.parent.mkdir(parents=True, exist_ok=True)
        created = not target.exists()
        target.write_text(content, encoding="utf-8", newline="\n")
        return {"path": str(target), "bytes": len(content.encode("utf-8")), "created": created}

    # T2 -------------------------------------------------------------
    def run_command(self, argv: list[str], cwd: str | None = None, timeout_s: int = 60) -> dict[str, Any]:
        full, work = self.p.check_command(argv, cwd)
        timeout = max(1, min(int(timeout_s), self.p.max_timeout_s))
        timed_out = False
        try:
            proc = subprocess.run(full, cwd=str(work), capture_output=True, shell=False,
                                  timeout=timeout)
            code, out, err = proc.returncode, _text(proc.stdout), _text(proc.stderr)
        except subprocess.TimeoutExpired as exc:
            code, timed_out = None, True
            out, err = _text(exc.stdout), _text(exc.stderr)
        out, c1 = cut(out)
        err, c2 = cut(err)
        return {"argv": argv, "cwd": str(work), "exit_code": code, "timed_out": timed_out,
                "stdout": out, "stderr": err, "truncated": c1 or c2}

    def start_job(self, argv: list[str], cwd: str | None = None) -> dict[str, Any]:
        full, work = self.p.check_command(argv, cwd)
        return self.jobs.start(full, work)

    def stop_job(self, job_id: str) -> dict[str, Any]:
        return self.jobs.stop(job_id)

    # T3 (autonomous + shell_enabled only) ---------------------------
    def run_shell(self, command: str, cwd: str | None = None, timeout_s: int = 120) -> dict[str, Any]:
        self.p.check_shell(command)
        work = self.p.check_path(cwd) if cwd else Path(self.p.projects_root)
        timeout = max(1, min(int(timeout_s), self.p.max_timeout_s))
        exe = ["powershell", "-NoProfile", "-Command", command] if IS_WIN else ["/bin/sh", "-c", command]
        timed_out = False
        try:
            proc = subprocess.run(exe, cwd=str(work), capture_output=True, timeout=timeout)
            code, out, err = proc.returncode, _text(proc.stdout), _text(proc.stderr)
        except subprocess.TimeoutExpired as exc:
            code, timed_out = None, True
            out, err = _text(exc.stdout), _text(exc.stderr)
        out, c1 = cut(out)
        err, c2 = cut(err)
        return {"cwd": str(work), "exit_code": code, "timed_out": timed_out,
                "stdout": out, "stderr": err, "truncated": c1 or c2}


TIERS = {
    "list_projects": "T0", "list_dir": "T0", "read_file": "T0", "job_status": "T0",
    "write_file": "T1",
    "run_command": "T2", "start_job": "T2", "stop_job": "T2",
    "run_shell": "T3",
}


import desktop  # noqa: E402  (live desktop control, see desktop.py)

TIERS.update(desktop.TOOL_TIERS)
for _name in desktop.TOOL_TIERS:
    setattr(Tools, _name, lambda self, _n=_name, **kw: desktop.run(_n, kw))


def dispatch(tools: Tools, name: str, args: dict[str, Any]) -> dict[str, Any]:
    if name not in TIERS:
        raise PolicyError(f"unknown tool '{name}'")
    if not isinstance(args, dict):
        raise PolicyError("args must be an object")
    return getattr(tools, name)(**args)


def preflight(tools: Tools, name: str, args: dict[str, Any]) -> None:
    """Validate without acting, so the human is never asked about a refused action."""
    if name not in TIERS:
        raise PolicyError(f"unknown tool '{name}'")
    p = tools.p
    if name in ("read_file", "list_dir"):
        p.check_path(args.get("path", "."))
    elif name == "write_file":
        p.check_path(args.get("path", ""), write=True)
    elif name in ("run_command", "start_job"):
        p.check_command(args.get("argv", []), args.get("cwd"))
    elif name == "run_shell":
        p.check_shell(args.get("command", ""))
