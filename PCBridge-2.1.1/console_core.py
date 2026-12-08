"""PC Bridge Console: the logic behind the window (no GUI code here).

- Console  : keeps every line the app shows (app, setup/start/stop output, bridge log, your notes).
- Runner   : runs ONE job at a time (setup, start, stop, or any .py/.bat file in this folder)
             and streams its output into the Console. Output is read as UTF-8.
- Bridge   : polls the bridge (status, extension, tunnel) and copies data/logs/bridge.log into the Console.

The window itself lives in console_app.py.
"""
from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
from collections import deque
from pathlib import Path

HERE = Path(os.environ.get("PCBRIDGE_HOME") or (Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent))
sys.path.insert(0, str(HERE))

import diagnose  # noqa: E402

DATA = HERE / "data" / "logs"
CONSOLE_LOG = DATA / "console.log"
BRIDGE_LOG = DATA / "bridge.log"
REPORTS_DIR = HERE / "data" / "reports"
MAX_LINES = 5000
ACTIONS = ("setup", "start", "stop")
ACTION_LABELS = {"setup": "إعداد", "start": "تشغيل", "stop": "إيقاف"}
RUNNABLE_SUFFIXES = (".py", ".bat")


def console_python() -> str:
    """The Python used for child jobs. Prefer python.exe over pythonw.exe so pipes behave."""
    exe = sys.executable or "python"
    if os.name == "nt" and exe.lower().endswith("pythonw.exe"):
        cand = exe[: -len("pythonw.exe")] + "python.exe"
        if os.path.exists(cand):
            return cand
    return exe


def _hidden_window_kwargs() -> dict:
    # On Windows, a child console program started from a GUI would open its own cmd window.
    if os.name == "nt":
        return {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)}
    return {}


class Console:
    """Every line shown in the window. Thread-safe. Lines are numbered so the UI can ask for 'new ones'."""

    def __init__(self) -> None:
        self.lines: deque[dict] = deque(maxlen=MAX_LINES)
        self.lock = threading.Lock()
        self.seq = 0
        DATA.mkdir(parents=True, exist_ok=True)

    def add(self, text: str, src: str = "app", level: str | None = None) -> None:
        for line in (str(text).splitlines() or [""]):
            entry_level = level or diagnose.level_of(line)
            with self.lock:
                self.seq += 1
                self.lines.append({"i": self.seq, "t": time.strftime("%H:%M:%S"),
                                   "level": entry_level, "src": src, "text": line})
            try:
                with CONSOLE_LOG.open("a", encoding="utf-8") as fh:
                    fh.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} [{src}] {line}\n")
            except OSError:
                pass  # the window must never crash because a log file is locked

    def since(self, after: int) -> list[dict]:
        with self.lock:
            out = [l for l in reversed(self.lines) if l["i"] > after]
        out.reverse()
        return out

    def snapshot(self) -> list[dict]:
        with self.lock:
            return list(self.lines)

    def clear(self) -> None:
        with self.lock:
            self.lines.clear()
        self.add("الكونسول اتمسح. الملف الكامل لسه موجود في data\\logs\\console.log", "app", "info")


class Runner:
    """Runs one job at a time and streams its output into the Console."""

    def __init__(self, console: Console) -> None:
        self.console = console
        self.job: dict | None = None  # {"name", "proc", "started"}
        self.lock = threading.Lock()

    # --- state -----------------------------------------------------------
    def busy(self) -> bool:
        return self.job is not None

    def status(self) -> str:
        job = self.job
        if not job:
            return "مفيش عملية شغالة"
        return f"شغّال: {job['name']} — {int(time.time() - job['started'])} ثانية"

    # --- running -----------------------------------------------------------
    def start_job(self, name: str, argv: list[str], cwd: Path = HERE) -> str:
        with self.lock:
            if self.job is not None:
                return f"في عملية شغالة دلوقتي ({self.job['name']}). استنى تخلص أو اضغط «إلغاء»."
            env = {**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8", "PCB_CONSOLE": "1"}
            self.console.add(f"▶ بدأ: {name}", "app", "info")
            try:
                proc = subprocess.Popen(argv, cwd=str(cwd), env=env, stdin=subprocess.DEVNULL,
                                        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                        text=True, encoding="utf-8", errors="replace", bufsize=1,
                                        **_hidden_window_kwargs())
            except OSError as exc:
                self.console.add(f"✖ ما قدرتش أبدأ {name}: {exc}", "app", "error")
                return "failed"
            self.job = {"name": name, "proc": proc, "started": time.time()}
        threading.Thread(target=self._pump, args=(name, proc), daemon=True).start()
        return "started"

    def _pump(self, name: str, proc: subprocess.Popen) -> None:
        assert proc.stdout is not None
        started = time.time()
        for line in proc.stdout:
            self.console.add(line.rstrip("\r\n"), name)
        rc = proc.wait()
        took = time.time() - started
        if rc == 0:
            self.console.add(f"✔ خلص {name} بنجاح ({took:.0f} ثانية)", "app", "ok")
        else:
            self.console.add(f"✖ {name} وقف بخطأ (كود {rc}). اضغط «نسخ ذكي» عشان نعرف السبب", "app", "error")
        self.job = None

    def cancel(self) -> str:
        job = self.job
        if not job:
            return "مفيش عملية شغالة."
        proc = job["proc"]
        try:
            proc.terminate()
        except OSError:
            pass

        def _force() -> None:
            time.sleep(4)
            if proc.poll() is None:
                try:
                    proc.kill()
                except OSError:
                    pass

        threading.Thread(target=_force, daemon=True).start()
        self.console.add(f"⏹ اتلغت {job['name']} من المستخدم", "app", "warn")
        return "cancelled"

    def run_action(self, action: str) -> str:
        if action in ACTIONS:
            if getattr(sys, "frozen", False):
                return self.start_job(action, [str(HERE / "PCBridgeWorker.exe"), action])
            return self.start_job(action, [console_python(), str(HERE / "launcher.py"), action])
        return f"إجراء غير معروف: {action}"

    def run_file(self, rel: str) -> str:
        target = safe_target(rel)
        if target is None:
            return "الملف لازم يكون .py أو .bat جوه مجلد PCBridge"
        if not target.is_file():
            return "الملف مش موجود"
        if target.suffix.lower() == ".bat":
            argv = ["cmd", "/c", str(target)] if os.name == "nt" else ["bash", str(target)]
        else:
            argv = ([str(HERE / "PCBridgeWorker.exe"), "script", str(target)]
                    if getattr(sys, "frozen", False) else [console_python(), str(target)])
        return self.start_job(rel, argv, cwd=target.parent)


def safe_target(rel: str) -> Path | None:
    """Only .py/.bat files inside the PCBridge folder (sub-folders allowed, '..' escapes refused)."""
    if not rel or ".." in Path(rel).parts:
        return None
    target = (HERE / rel).resolve()
    if HERE.resolve() not in target.parents:
        return None
    if target.suffix.lower() not in RUNNABLE_SUFFIXES:
        return None
    return target


def list_runnable() -> list[str]:
    files: list[str] = []
    for p in sorted(HERE.iterdir()):
        if p.is_file() and p.suffix.lower() in RUNNABLE_SUFFIXES and not p.name.startswith("."):
            files.append(p.name)
    tests = HERE / "tests"
    if tests.is_dir():
        files += [f"tests/{p.name}" for p in sorted(tests.glob("*.py"))]
    return files


def bridge_state() -> dict:
    """Fresh snapshot of the bridge. Blocks for a few seconds at most (network timeout)."""
    try:
        import launcher
        st = launcher.bridge_status()
    except Exception:
        st = None
    if not st:
        return {"online": False}
    return {"online": True, "killed": st.get("killed", False),
            "extension": st.get("extension_seen_s_ago") is not None,
            "tunnel": bool(st.get("tunnel_ready")), "tunnel_error": st.get("tunnel_error", "")}


def bridge_log_follow(console: Console, stop: threading.Event) -> None:
    """Copies new lines of data/logs/bridge.log into the console as [bridge]."""
    offset = 0
    while not stop.is_set():
        time.sleep(1)
        try:
            if not BRIDGE_LOG.exists():
                continue
            size = BRIDGE_LOG.stat().st_size
            if size < offset:
                offset = 0  # the bridge restarted and the file was rewritten
            if size == offset:
                continue
            with BRIDGE_LOG.open("r", encoding="utf-8", errors="replace") as fh:
                fh.seek(offset)
                chunk = fh.read()
                offset = fh.tell()
            for line in chunk.splitlines():
                if line.strip():
                    console.add(line, "bridge")
        except OSError:
            pass


def run_checks_into(console: Console) -> None:
    """The system check. diagnose.run_checks calls add(text, level), so we adapt it."""
    diagnose.run_checks(lambda text, level: console.add(text, "فحص", level))


def build_smart_report(console: Console, note: str = "") -> tuple[str, list[dict]]:
    lines = [{"text": l["text"], "level": l["level"], "src": l["src"]} for l in console.snapshot()]
    text, issues = diagnose.build_report(lines)
    note = note.strip()
    if note:
        text += f"\n\n## ما كنت بعمله وقت المشكلة\n{note}\n"
    return text, issues


def save_report(text: str) -> Path:
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    path = REPORTS_DIR / f"report-{time.strftime('%Y%m%d-%H%M%S')}.md"
    path.write_text(text, encoding="utf-8")
    return path
