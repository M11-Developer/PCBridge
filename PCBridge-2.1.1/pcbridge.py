"""PC Bridge: one small local server. The Arena agent reaches it through a public tunnel.

Routes
  Agent (session token, through the tunnel):
    GET  /v1/status
    POST /v1/call            {"tool": "...", "args": {...}}
  Local only (this PC, the Chrome extension, launcher.py):
    GET  /local/status       state for the launcher (no Origin needed, Host must be local)
    POST /local/info         extension only (Origin chrome-extension://); POST because Chrome
                             sends no Origin header on extension GET requests
    POST /local/hello        extension only: "I am installed and running"
    POST /local/kill         stop all activity, revoke the session
    POST /local/resume       allow again, creates a new session
    POST /local/shutdown     quit the bridge
"""
from __future__ import annotations

import argparse
import hmac
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

HERE = Path(os.environ.get("PCBRIDGE_HOME") or (Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent))
sys.path.insert(0, str(HERE))

from policy import Policy, PolicyError  # noqa: E402
from tools import TIERS, Jobs, Tools, dispatch, preflight  # noqa: E402

MAX_BODY = 1_000_000
TUNNEL_URL_RE = re.compile(r"https://[a-zA-Z0-9-]+\.trycloudflare\.com")


def out(msg: str = "") -> None:
    """Console message. A broken console must never crash the bridge."""
    try:
        print(msg, flush=True)
    except (OSError, ValueError, UnicodeError):
        pass


def load_config() -> dict[str, Any]:
    cfg = json.loads((HERE / "config.json").read_text(encoding="utf-8"))
    home = os.environ.get("PCBRIDGE_HOME") or os.path.expanduser("~")
    cfg["home"] = home

    def expand(p: str) -> str:
        return os.path.normpath(os.path.join(home, p[2:])) if p.startswith("~/") or p == "~" else p

    cfg["projects_root"] = expand(os.environ.get("PCBRIDGE_PROJECTS", cfg["projects_root"]))
    cfg["autonomous_roots"] = [expand(r) for r in cfg.get("autonomous_roots", ["~"])]
    cfg["port"] = int(os.environ.get("PCBRIDGE_PORT", cfg.get("port", 8787)))
    return cfg


def audit_args(args: dict[str, Any]) -> dict[str, Any]:
    """Keep useful audit metadata without logging typed/clipboard/file contents or shell text."""
    safe: dict[str, Any] = {}
    for key, value in args.items():
        low = str(key).lower()
        if low in {"text", "content", "command", "password", "token", "secret"}:
            safe[key] = f"[REDACTED; {len(value)} chars]" if isinstance(value, str) else "[REDACTED]"
        elif low == "argv" and isinstance(value, list):
            safe[key] = value[:1] + ([f"[{len(value)-1} arguments omitted]"] if len(value) > 1 else [])
        else:
            safe[key] = value
    return safe


def bootstrap_text(public_url: str, token: str, expires_at: str) -> str:
    """The message the extension sends to the Arena agent when a new Agent chat opens."""
    if not public_url:
        return ""
    return f"""You can operate the user's Windows PC through a bridge. Use bash with curl. Your sandbox cannot reach the PC any other way.

RELAY={public_url}
SESSION={token}
(session expires {expires_at})

Call a tool (one call per command; always use --max-time 330):
  curl -s --max-time 330 -X POST "$RELAY/v1/call" -H "Authorization: Bearer $SESSION" -H "Content-Type: application/json" -d '{{"tool":"TOOL","args":{{...}}}}'

Check status:
  curl -s "$RELAY/v1/status" -H "Authorization: Bearer $SESSION"

Tools:
- list_projects {{}}
- list_dir {{"path": "..."}}
- read_file {{"path": "..."}}
- write_file {{"path": "...", "content": "full file text"}}
- run_command {{"argv": ["python", "app.py"], "cwd": "demo", "timeout_s": 60}}   (finite programs)
- start_job {{"argv": ["npm", "run", "dev"], "cwd": "my-app"}}   (servers; returns job_id)
- job_status {{"job_id": "..."}}   (running flag and recent output)
- stop_job {{"job_id": "..."}}
- run_shell {{"command": "...", "cwd": "...", "timeout_s": 120}}

Live control of the user's screen (Windows). Look first, then act, then look again:
- desktop_screenshot {{}}   returns the current frame; scale clicks: x_real = x_image * screen_w / image_w
- desktop_watch_changes {{"wait_ms": 10000, "interval_ms": 500}} waits for a visible change and returns the changed frame (near-live polling; not a zero-latency video stream)
- desktop_move {{"x": 100, "y": 200}}
- desktop_click {{"x": 100, "y": 200, "button": "left", "double": false}}
- desktop_scroll {{"amount": -3}}   (negative = down)
- desktop_type {{"text": "..."}}   types into the focused window (Arabic works)
- desktop_hotkey {{"keys": ["ctrl", "s"]}}   keys: ctrl shift alt win enter tab esc backspace delete arrows home end pageup pagedown space f1-f12 a-z 0-9
- list_windows {{}}   and   focus_window {{"title_contains": "Notepad"}}
- open_app {{"target": "notepad"}}   (a program name on PATH, or a full path to .exe/.lnk)
- clipboard_get {{}}   and   clipboard_set {{"text": "..."}}
- list_processes {{}}   and   kill_process {{"pid": 1234}}   or   {{"name": "app.exe"}}
Password managers and windows with passwords or credentials in the title are blocked automatically: do not try to read or type passwords. Windows system processes and PC Bridge itself cannot be stopped.

Relative paths are inside the user's projects folder ("ArenaProjects"). Absolute paths are allowed anywhere in the user's home folder.
Protected locations (SSH keys, browser profiles, password vaults, system folders) are refused. Do not try to get around refusals.

First, check /v1/status and reply "PC connected". Then ask the user what to build.
Work loop: write code, install dependencies, start the app with start_job, read the job output, test it, fix problems, repeat.
Results are JSON with "ok". If "ok" is false, read "error" and adapt. If an error says the owner stopped the agent, stop and tell the user."""


class State:
    def __init__(self, cfg: dict[str, Any]) -> None:
        self.cfg = cfg
        self.port = cfg["port"]
        self.data = Path(os.environ.get("PCBRIDGE_DATA") or (HERE / "data"))
        (self.data / "logs").mkdir(parents=True, exist_ok=True)
        self.policy = Policy(
            mode="autonomous", home=Path(cfg["home"]), projects_root=Path(cfg["projects_root"]),
            autonomous_roots=[Path(r) for r in cfg["autonomous_roots"]],
            shell_enabled=bool(cfg.get("shell_enabled", False)),
            allow_secret_names=bool(cfg.get("allow_secret_names", False)),
            max_timeout_s=int(cfg.get("max_timeout_s", 300)),
            extra_deny=list(cfg.get("extra_deny", [])),
        )
        self.policy.projects_root.mkdir(parents=True, exist_ok=True)
        self.jobs = Jobs(self.data / "jobs")
        self.tools = Tools(self.policy, self.jobs)
        self.lock = threading.Lock()
        self.kill_flag = self.data / "KILL"
        self.audit_file = self.data / "logs" / "audit.jsonl"
        self.public_url = os.environ.get("PCBRIDGE_PUBLIC_URL", "")  # testing only
        self.tunnel_error = ""
        self.extension_seen = 0.0  # time.time() of the last hello from the extension
        self.session: dict[str, Any] | None = None
        self.killed = self.kill_flag.exists()
        if not self.killed:
            self.session = self._make_session()

    # ----- sessions ----------------------------------------------------
    def _make_session(self) -> dict[str, Any]:
        hours = float(self.cfg.get("session_hours", 12))
        return {"token": secrets.token_urlsafe(32), "calls": 0,
                "max_calls": int(self.cfg.get("max_calls", 3000)),
                "expires": datetime.now() + timedelta(hours=hours)}

    def authorize(self, header: str) -> tuple[int, str]:
        """Return (0, "") when the session is valid, otherwise (http_code, message)."""
        with self.lock:
            if self.killed:
                return 423, "the owner has stopped all agent activity"
            s = self.session
            if s is None:
                return 403, "session revoked"
            token = header[7:].strip() if header.startswith("Bearer ") else ""
            if not token or not hmac.compare_digest(token, s["token"]):
                return 401, "unknown session token"
            if datetime.now() > s["expires"]:
                return 403, "session expired"
            if s["calls"] >= s["max_calls"]:
                return 429, "call budget for this session is used up"
            s["calls"] += 1
            return 0, ""

    def kill(self) -> int:
        with self.lock:
            self.killed = True
            self.session = None
        self.kill_flag.write_text("stopped by owner", encoding="utf-8")
        n = self.jobs.stop_all()
        self.audit(event="kill", jobs_stopped=n)
        return n

    def resume(self) -> None:
        with self.lock:
            self.killed = False
            self.session = self._make_session()
        if self.kill_flag.exists():
            self.kill_flag.unlink()
        self.audit(event="resume")

    def info(self) -> dict[str, Any]:
        with self.lock:
            s = self.session
            active = bool(s) and not self.killed
            expires = s["expires"].strftime("%Y-%m-%d %H:%M") if s else ""
            ready = active and bool(self.public_url)
            return {
                "ok": True, "online": True, "killed": self.killed,
                "public_url": self.public_url,
                "tunnel_error": self.tunnel_error,
                "token": s["token"] if ready else "",
                "expires_at": expires,
                "bootstrap": bootstrap_text(self.public_url, s["token"], expires) if ready else "",
            }

    def status(self) -> dict[str, Any]:
        with self.lock:
            seen = self.extension_seen
            return {
                "ok": True,
                "killed": self.killed,
                "session_active": bool(self.session) and not self.killed,
                "tunnel_ready": bool(self.public_url),
                "public_url": self.public_url,
                "tunnel_error": self.tunnel_error,
                "extension_seen_s_ago": round(time.time() - seen, 1) if seen else None,
            }

    def hello(self) -> None:
        with self.lock:
            self.extension_seen = time.time()

    def audit(self, **event: Any) -> None:
        event["ts"] = datetime.now().isoformat(timespec="seconds")
        with self.audit_file.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(event, ensure_ascii=False, default=str) + "\n")


class Handler(BaseHTTPRequestHandler):
    server_version = "PCBridge/1.0"
    protocol_version = "HTTP/1.1"

    @property
    def st(self) -> State:
        return self.server.state  # type: ignore[attr-defined]

    def log_message(self, fmt: str, *args: Any) -> None:  # keep the console quiet
        return

    # ----- helpers -----------------------------------------------------
    def _origin(self) -> str:
        return self.headers.get("Origin", "")

    def _via_tunnel(self) -> bool:
        # cloudflared forwards from 127.0.0.1, so public requests are recognised by their headers.
        return any(k.lower().startswith("cf-") or k.lower() == "x-forwarded-for" for k in self.headers)

    def _host_is_local(self) -> bool:
        return self.headers.get("Host", "").split(":")[0] in ("127.0.0.1", "localhost")

    def _local_ok(self) -> bool:
        return (not self._via_tunnel() and self._host_is_local()
                and (self._origin() == "" or self._origin().startswith("chrome-extension://")))

    def _extension_ok(self) -> bool:
        return (not self._via_tunnel() and self._host_is_local()
                and self._origin().startswith("chrome-extension://"))

    def _json(self, code: int, obj: dict[str, Any]) -> None:
        data = json.dumps(obj, ensure_ascii=False, default=str).encode("utf-8")
        self.send_response(code)
        self._cors()
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _cors(self) -> None:
        origin = self._origin()
        if origin.startswith("chrome-extension://"):
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
            self.send_header("Access-Control-Allow-Private-Network", "true")

    def _body(self) -> dict[str, Any]:
        n = int(self.headers.get("Content-Length") or 0)
        if n > MAX_BODY:
            raise ValueError("body too large")
        raw = self.rfile.read(n) if n else b"{}"
        obj = json.loads(raw.decode("utf-8") or "{}")
        if not isinstance(obj, dict):
            raise ValueError("body must be a JSON object")
        return obj

    # ----- routes ------------------------------------------------------
    def do_OPTIONS(self) -> None:
        self.send_response(204)
        self._cors()
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self) -> None:
        path = self.path.split("?")[0]
        if path == "/health":
            return self._json(200, {"ok": True})
        if path == "/v1/status":
            code, err = self.st.authorize(self.headers.get("Authorization", ""))
            if code:
                return self._json(code, {"ok": False, "error": err})
            return self._json(200, {"ok": True, "device_online": True, "killed": self.st.killed})
        if path == "/local/status":
            if not self._local_ok():
                return self._json(403, {"ok": False, "error": "local only"})
            return self._json(200, self.st.status())
        return self._json(404, {"ok": False, "error": "not found"})

    def do_POST(self) -> None:
        path = self.path.split("?")[0]
        try:
            if path == "/v1/call":
                return self._call()
            # POST, not GET: Chrome sends no Origin header on extension GET requests.
            if path == "/local/info":
                if not self._extension_ok():
                    return self._json(403, {"ok": False, "error": "extension only"})
                return self._json(200, self.st.info())
            if path == "/local/hello":
                if not self._extension_ok():
                    return self._json(403, {"ok": False, "error": "extension only"})
                self.st.hello()
                return self._json(200, {"ok": True, "killed": self.st.killed})
            if path in ("/local/kill", "/local/resume", "/local/shutdown"):
                if not self._local_ok():
                    return self._json(403, {"ok": False, "error": "local only"})
                if path == "/local/kill":
                    n = self.st.kill()
                    return self._json(200, {"ok": True, "killed": True, "jobs_stopped": n})
                if path == "/local/resume":
                    self.st.resume()
                    return self._json(200, {"ok": True, "killed": False})
                self._json(200, {"ok": True, "shutting_down": True})
                threading.Thread(target=self.server.shutdown, daemon=True).start()
                return None
            return self._json(404, {"ok": False, "error": "not found"})
        except ValueError as exc:
            return self._json(400, {"ok": False, "error": str(exc)})

    def _call(self) -> None:
        code, err = self.st.authorize(self.headers.get("Authorization", ""))
        if code:
            return self._json(code, {"ok": False, "error": err})
        body = self._body()
        tool = str(body.get("tool", ""))
        args = body.get("args") or {}
        if tool not in TIERS:
            return self._json(200, {"ok": False, "error": f"unknown tool '{tool}'"})
        if not isinstance(args, dict):
            return self._json(200, {"ok": False, "error": "args must be an object"})
        try:
            preflight(self.st.tools, tool, args)
            result = dispatch(self.st.tools, tool, args)
            self.st.audit(event="call", tool=tool, ok=True, args=audit_args(args))
            return self._json(200, {"ok": True, "result": result})
        except PolicyError as exc:
            self.st.audit(event="call", tool=tool, ok=False, error=str(exc), args=audit_args(args))
            return self._json(200, {"ok": False, "error": str(exc)})
        except Exception as exc:  # the agent must always get an answer
            self.st.audit(event="call", tool=tool, ok=False, error=repr(exc))
            return self._json(200, {"ok": False, "error": f"internal error: {type(exc).__name__}: {exc}"})


def find_cloudflared() -> str | None:
    local = HERE / "bin" / "cloudflared.exe"
    if local.exists():
        return str(local)
    return shutil.which("cloudflared")


def start_tunnel(st: State) -> subprocess.Popen | None:
    exe = find_cloudflared()
    if not exe:
        st.tunnel_error = "برنامج cloudflared مش موجود. اضغط «إعداد» في نافذة PC Bridge الأول."
        return None
    log_path = st.data / "logs" / "tunnel.log"
    log = log_path.open("a", encoding="utf-8", errors="replace")
    proc = subprocess.Popen(
        [exe, "tunnel", "--no-autoupdate", "--url", f"http://127.0.0.1:{st.port}"],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1,
        encoding="utf-8", errors="replace",
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    (st.data / "tunnel.pid").write_text(str(proc.pid), encoding="utf-8")

    def read() -> None:
        assert proc.stdout is not None
        for line in proc.stdout:
            log.write(line)
            log.flush()
            m = TUNNEL_URL_RE.search(line)
            if m and not st.public_url:
                st.public_url = m.group(0)
                st.tunnel_error = ""
                out(f"العنوان العام جاهز: {st.public_url}")
        if not st.public_url:
            st.tunnel_error = "cloudflared وقف قبل ما يجهز العنوان. راجع data\\logs\\tunnel.log"

    def watchdog() -> None:
        time.sleep(60)
        if not st.public_url and proc.poll() is None:
            st.tunnel_error = "العنوان العام لسه مش جاهز بعد دقيقة. اتأكد إن الإنترنت شغال."

    threading.Thread(target=read, daemon=True).start()
    threading.Thread(target=watchdog, daemon=True).start()
    return proc


def stop_tunnel(st: State, proc: subprocess.Popen | None) -> None:
    if proc and proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
    pid_file = st.data / "tunnel.pid"
    if pid_file.exists():
        pid_file.unlink()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-tunnel", action="store_true")
    ap.add_argument("--selftest", action="store_true", help="check config and exit")
    args = ap.parse_args()
    cfg = load_config()
    try:
        st = State(cfg)
    except OSError as exc:
        out(f"ما قدرتش أعمل مجلد المشاريع ({cfg['projects_root']}): {exc}")
        out("غيّر projects_root في config.json لمكان تقدر تكتب فيه، زي C:\\Users\\<اسمك>\\ArenaProjects")
        sys.exit(4)
    if args.selftest:
        out(f"config ok. projects folder: {st.policy.projects_root}")
        return
    try:
        srv = ThreadingHTTPServer(("127.0.0.1", st.port), Handler)  # local interface only
    except OSError:
        out(f"المنفذ {st.port} مشغول ببرنامج تاني. لو PC Bridge شغال من قبل، افتح PC Bridge واضغط «إيقاف» الأول.")
        sys.exit(3)
    srv.state = st  # type: ignore[attr-defined]
    out(f"PC Bridge شغال على http://127.0.0.1:{st.port}")
    out(f"مجلد المشاريع: {st.policy.projects_root}")
    no_tunnel = args.no_tunnel or not cfg.get("use_tunnel", True) or os.environ.get("PCBRIDGE_NO_TUNNEL") == "1"
    tunnel = None
    if not no_tunnel:
        out("جاري تجهيز العنوان العام لـ Arena...")
        tunnel = start_tunnel(st)
    out("البرنامج شغال في الخلفية. لإيقافه افتح PC Bridge واضغط «إيقاف».")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        st.jobs.stop_all()
        stop_tunnel(st, tunnel)
        srv.server_close()
        out("PC Bridge اتقفل.")


if __name__ == "__main__":
    main()
