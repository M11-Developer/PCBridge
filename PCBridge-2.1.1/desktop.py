"""Live desktop control for the Arena agent: see the screen, move the mouse, type, press keys,
list and focus windows, open programs, read and set the clipboard, list and stop processes.

Safety (fixed in code, not configurable):
- Password managers and credential windows: the agent cannot type, press keys, click, or take
  a screenshot while one of them is in front (checked by window title, before every action).
- Protected Windows processes (csrss, lsass, winlogon, services, ...) and this bridge itself
  can never be stopped.
- Programs can only be opened by name from PATH, or as a file that is not inside the Windows folders.
Everything is logged by the bridge audit log (data/logs/audit.jsonl).

Windows input uses SendInput / SetCursorPos from user32.dll (ctypes, no extra installs).
Screenshots use Pillow's ImageGrab when Pillow is installed (setup installs it).
Limits: Windows does not let normal programs send input to windows run as administrator.
"""
from __future__ import annotations

import base64
import ctypes
import io
import os
import re
import shutil
import subprocess
import time
from ctypes import wintypes
from pathlib import Path
from typing import Any

from policy import PolicyError

IS_WIN = os.name == "nt"

if IS_WIN:
    # Without this, Windows scales coordinates on 125%/150% screens and clicks land in the wrong place.
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)  # per-monitor DPI aware
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass

# Title fragments (lower case). If the foreground window title contains one, input and screenshots are refused.
SENSITIVE_TITLE_HINTS = (
    "password", "passwords", "keepass", "bitwarden", "1password", "lastpass", "dashlane", "keychain",
    "credential", "vault", "كلمة المرور", "كلمات المرور", "authenticator",
)

PROTECTED_PROCESSES = {
    "system", "idle", "registry", "memory compression", "smss.exe", "csrss.exe", "wininit.exe",
    "winlogon.exe", "services.exe", "lsass.exe", "lsaiso.exe", "svchost.exe", "dwm.exe",
    "fontdrvhost.exe", "sihost.exe", "taskhostw.exe", "explorer.exe", "searchhost.exe", "startmenuexperiencehost.exe",
    "cloudflared.exe", "system.exe",
}

KEYS = {
    "ctrl": 0x11, "shift": 0x10, "alt": 0x12, "win": 0x5B, "enter": 0x0D, "tab": 0x09, "esc": 0x1B,
    "backspace": 0x08, "delete": 0x2E, "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28,
    "home": 0x24, "end": 0x23, "pageup": 0x21, "pagedown": 0x22, "space": 0x20,
}
KEYS.update({f"f{i}": 0x6F + i for i in range(1, 13)})
KEYS.update({c: ord(c.upper()) for c in "abcdefghijklmnopqrstuvwxyz0123456789"})

TOOL_TIERS = {
    "desktop_screenshot": "T1", "desktop_watch_changes": "T1", "desktop_move": "T2", "desktop_click": "T3", "desktop_scroll": "T2",
    "desktop_type": "T3", "desktop_hotkey": "T3", "list_windows": "T0", "focus_window": "T2",
    "open_app": "T2", "clipboard_get": "T1", "clipboard_set": "T2", "list_processes": "T0",
    "kill_process": "T3",
}


class DesktopError(PolicyError):
    """Refused or failed. The agent gets the message as the tool result."""


# ----- guards -------------------------------------------------------------------
def foreground_title() -> str:
    if not IS_WIN:
        return ""
    user32 = ctypes.windll.user32
    hwnd = user32.GetForegroundWindow()
    n = user32.GetWindowTextLengthW(hwnd)
    buf = ctypes.create_unicode_buffer(n + 1)
    user32.GetWindowTextW(hwnd, buf, n + 1)
    return buf.value


def _guard_sensitive(action: str) -> None:
    title = foreground_title().lower()
    if title and any(h in title for h in SENSITIVE_TITLE_HINTS):
        raise DesktopError(f"{action} مرفوض: النافذة اللي قدامك ({title[:60]}) نافذة حساسة (كلمات مرور/مفاتيح). "
                           "اقفلها أو خليها مش قدام، وبعدين جرّب تاني.")


def _need_windows(action: str) -> None:
    if not IS_WIN:
        raise DesktopError(f"{action} متاح على ويندوز بس (الجهاز ده مش ويندوز).")


# ----- Windows input structures ------------------------------------------------------
if IS_WIN:
    ULONG_PTR = ctypes.c_size_t

    class MOUSEINPUT(ctypes.Structure):
        _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                    ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]

    class KEYBDINPUT(ctypes.Structure):
        _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                    ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]

    class HARDWAREINPUT(ctypes.Structure):
        _fields_ = [("uMsg", wintypes.DWORD), ("wParamL", wintypes.WORD), ("wParamH", wintypes.WORD)]

    class _InputUnion(ctypes.Union):
        _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]

    class INPUT(ctypes.Structure):
        _fields_ = [("type", wintypes.DWORD), ("u", _InputUnion)]

    INPUT_MOUSE, INPUT_KEYBOARD = 0, 1
    KEYEVENTF_KEYUP, KEYEVENTF_UNICODE = 0x0002, 0x0004
    MOUSE_FLAGS = {"left": (0x0002, 0x0004), "right": (0x0008, 0x0010), "middle": (0x0020, 0x0040)}
    MOUSEEVENTF_WHEEL = 0x0800

    def _send(inputs: list) -> None:
        arr = (INPUT * len(inputs))(*inputs)
        sent = ctypes.windll.user32.SendInput(len(inputs), arr, ctypes.sizeof(INPUT))
        if sent != len(inputs):
            raise DesktopError("ويندوز منعني أبعت الإدخال (ممكن نافذة مفتوحة كـ Administrator)")


# ----- actions -----------------------------------------------------------------------
def screenshot(max_side: int = 1280) -> dict[str, Any]:
    _guard_sensitive("لقطة الشاشة")
    try:
        from PIL import ImageGrab
    except ImportError as exc:
        raise DesktopError("لقطة الشاشة محتاجة Pillow. اضغط «إعداد» في نافذة PC Bridge عشان يتنصّب.") from exc
    try:
        try:
            img = ImageGrab.grab(all_screens=True)  # every monitor, as one picture
        except TypeError:
            img = ImageGrab.grab()
    except Exception as exc:
        raise DesktopError(f"ما قدرتش أاخد لقطة للشاشة: {exc}") from exc
    img = img.convert("RGB")
    screen = list(img.size)
    scale = min(1.0, max_side / max(img.size))
    if scale < 1.0:
        img = img.resize((int(img.width * scale), int(img.height * scale)))
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=80)
    return {"screen": screen, "image": [img.width, img.height], "mime": "image/jpeg",
            "image_base64": base64.b64encode(buf.getvalue()).decode("ascii")}



def watch_changes(wait_ms: int = 10000, interval_ms: int = 500, max_side: int = 800, threshold: float = 0.025) -> dict[str, Any]:
    """Wait briefly for a visible-screen change and return the changed frame.

    This is near-real-time polling, not an OS-native zero-latency video stream. The tool is
    intentionally bounded so an MCP client can call it repeatedly without a permanent watcher.
    """
    _guard_sensitive("مراقبة الشاشة")
    try:
        from PIL import ImageChops, ImageGrab
    except ImportError as exc:
        raise DesktopError("مراقبة الشاشة تحتاج Pillow. شغّل إعداد PC Bridge أولاً.") from exc
    wait_ms = max(500, min(int(wait_ms), 25000))
    interval_ms = max(250, min(int(interval_ms), 2000))
    max_side = max(320, min(int(max_side), 1280))

    def frame():
        _guard_sensitive("مراقبة الشاشة")
        try:
            shot = ImageGrab.grab(all_screens=True)
        except TypeError:
            shot = ImageGrab.grab()
        shot = shot.convert("RGB")
        screen = list(shot.size)
        scale = min(1.0, max_side / max(shot.size))
        if scale < 1.0:
            shot = shot.resize((int(shot.width * scale), int(shot.height * scale)))
        tiny = shot.resize((64, 64))
        return shot, tiny, screen

    started = time.monotonic()
    before, prev, screen = frame()
    deadline = started + wait_ms / 1000
    stop_root = Path(os.environ.get("PCBRIDGE_HOME") or Path(__file__).resolve().parent)
    stop_flag = Path(os.environ.get("PCBRIDGE_DATA") or (stop_root / "data")) / "KILL"
    changed = False
    difference = 0.0
    while time.monotonic() < deadline:
        if stop_flag.exists():
            raise DesktopError("PC Bridge was paused by the owner; screen watch stopped.")
        time.sleep(interval_ms / 1000)
        after, curr, screen = frame()
        delta = ImageChops.difference(prev, curr).convert("L")
        hist = delta.histogram()
        difference = sum(i * n for i, n in enumerate(hist)) / (255 * 64 * 64)
        if difference >= max(0.002, min(float(threshold), 0.5)):
            before, changed = after, True
            break
        prev = curr
    buf = io.BytesIO()
    before.save(buf, format="JPEG", quality=78)
    return {"changed": changed, "difference_ratio": round(difference, 4), "screen": screen,
            "image": [before.width, before.height], "mime": "image/jpeg",
            "image_base64": base64.b64encode(buf.getvalue()).decode("ascii"),
            "waited_ms": round((time.monotonic() - started) * 1000)}


def move(x: int, y: int) -> dict[str, Any]:
    _need_windows("تحريك الماوس")
    _guard_sensitive("تحريك الماوس")
    x, y = int(x), int(y)
    ctypes.windll.user32.SetCursorPos(x, y)
    return {"moved_to": [x, y]}


def click(x: int, y: int, button: str = "left", double: bool = False) -> dict[str, Any]:
    _need_windows("الضغط بالماوس")
    _guard_sensitive("الضغط")
    if button not in MOUSE_FLAGS:
        raise DesktopError("الزرار لازم يكون left أو right أو middle")
    down, up = MOUSE_FLAGS[button]
    ctypes.windll.user32.SetCursorPos(int(x), int(y))
    count = 2 if double else 1
    for _ in range(count):
        _send([INPUT(INPUT_MOUSE, _InputUnion(mi=MOUSEINPUT(0, 0, 0, down, 0, 0))),
               INPUT(INPUT_MOUSE, _InputUnion(mi=MOUSEINPUT(0, 0, 0, up, 0, 0)))])
    return {"clicked": [int(x), int(y)], "button": button, "double": bool(double)}


def scroll(amount: int = -3) -> dict[str, Any]:
    _need_windows("التمرير")
    _guard_sensitive("التمرير")
    amount = max(-50, min(50, int(amount)))
    _send([INPUT(INPUT_MOUSE, _InputUnion(mi=MOUSEINPUT(0, 0, ctypes.c_ulong(amount * 120).value,
                                                         MOUSEEVENTF_WHEEL, 0, 0)))])
    return {"scrolled": amount}


def type_text(text: str) -> dict[str, Any]:
    _need_windows("الكتابة")
    _guard_sensitive("الكتابة")
    if not isinstance(text, str) or not text:
        raise DesktopError("النص لازم يكون نص مش فاضي")
    if len(text) > 2000:
        raise DesktopError("النص أطول من 2000 حرف. قسّمه")
    inputs = []
    for ch in text:
        code = ord(ch)
        if code > 0xFFFF:  # characters outside the Basic Multilingual Plane: send as a pair
            for part in (0xD800 + ((code - 0x10000) >> 10), 0xDC00 + ((code - 0x10000) & 0x3FF)):
                inputs.append(INPUT(INPUT_KEYBOARD, _InputUnion(ki=KEYBDINPUT(0, part, KEYEVENTF_UNICODE, 0, 0))))
                inputs.append(INPUT(INPUT_KEYBOARD, _InputUnion(ki=KEYBDINPUT(0, part, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP, 0, 0))))
            continue
        inputs.append(INPUT(INPUT_KEYBOARD, _InputUnion(ki=KEYBDINPUT(0, code, KEYEVENTF_UNICODE, 0, 0))))
        inputs.append(INPUT(INPUT_KEYBOARD, _InputUnion(ki=KEYBDINPUT(0, code, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP, 0, 0))))
    for i in range(0, len(inputs), 64):
        _send(inputs[i:i + 64])
    return {"typed_chars": len(text)}


def hotkey(keys: list) -> dict[str, Any]:
    _need_windows("اختصارات الكيبورد")
    _guard_sensitive("اختصار الكيبورد")
    if not isinstance(keys, list) or not keys or len(keys) > 4:
        raise DesktopError("keys لازم تكون قايمة من 1 لـ 4 مفاتيح، زي [\"ctrl\", \"s\"]")
    codes = []
    for k in keys:
        name = str(k).lower()
        if name not in KEYS:
            raise DesktopError(f"المفتاح '{k}' مش معروف")
        codes.append(KEYS[name])
    downs = [INPUT(INPUT_KEYBOARD, _InputUnion(ki=KEYBDINPUT(c, 0, 0, 0, 0))) for c in codes]
    ups = [INPUT(INPUT_KEYBOARD, _InputUnion(ki=KEYBDINPUT(c, 0, KEYEVENTF_KEYUP, 0, 0))) for c in reversed(codes)]
    _send(downs + ups)
    return {"pressed": [str(k).lower() for k in keys]}


def list_windows() -> dict[str, Any]:
    _need_windows("قايمة النوافذ")
    user32 = ctypes.windll.user32
    found: list[dict] = []
    proto = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def _cb(hwnd, _lp):
        if user32.IsWindowVisible(hwnd):
            n = user32.GetWindowTextLengthW(hwnd)
            if n:
                buf = ctypes.create_unicode_buffer(n + 1)
                user32.GetWindowTextW(hwnd, buf, n + 1)
                found.append({"title": buf.value, "handle": int(hwnd)})
        return True

    user32.EnumWindows(proto(_cb), 0)
    return {"windows": found[:200], "foreground": foreground_title()}


def focus_window(title_contains: str) -> dict[str, Any]:
    _need_windows("تحديد النافذة")
    if not isinstance(title_contains, str) or len(title_contains.strip()) < 2:
        raise DesktopError("اكتب جزء من اسم النافذة (حرفين على الأقل)")
    needle = title_contains.strip().lower()
    for w in list_windows()["windows"]:
        if needle in w["title"].lower():
            if any(h in w["title"].lower() for h in SENSITIVE_TITLE_HINTS):
                raise DesktopError("النافذة دي حساسة (كلمات مرور/مفاتيح)، مش هفتحها")
            ctypes.windll.user32.SetForegroundWindow(wintypes.HWND(w["handle"]))
            return {"focused": w["title"]}
    raise DesktopError(f"مفيش نافذة اسمها فيها '{title_contains}'")


def open_app(target: str, args: list | None = None) -> dict[str, Any]:
    if not isinstance(target, str) or not target.strip() or "\x00" in target:
        raise DesktopError("اكتب اسم البرنامج أو مساره")
    target = target.strip().strip('"')
    args = [str(a) for a in (args or [])][:20]
    path = Path(os.path.expandvars(os.path.expanduser(target)))
    if path.is_absolute() or os.sep in target or (os.altsep and os.altsep in target):
        if not path.is_file():
            raise DesktopError("الملف ده مش موجود")
        low = str(path.resolve()).lower()
        if IS_WIN and any(low.startswith(os.path.expandvars(p).lower()) for p in
                          ("%SystemRoot%", "%ProgramFiles%\\windowsapps")):
            raise DesktopError("مش هفتح برامج جوه مجلدات ويندوز النظام")
        if path.suffix.lower() not in (".exe", ".lnk", ".msi", ".bat", ".cmd"):
            raise DesktopError("مسموح بس .exe أو .lnk أو .msi أو .bat")
        exe = str(path)
    else:
        exe = shutil.which(target) or shutil.which(target + ".exe")
        if not exe:
            raise DesktopError(f"البرنامج '{target}' مش موجود في PATH. اكتب المسار الكامل")
    if IS_WIN:
        os.startfile(exe) if not args else subprocess.Popen([exe, *args], close_fds=True)  # noqa: SIM115
    else:
        subprocess.Popen([exe, *args], close_fds=True, start_new_session=True,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return {"started": exe}


def clipboard_get() -> dict[str, Any]:
    if not IS_WIN:
        raise DesktopError("الحافظة متاحة على ويندوز بس")
    out = subprocess.run(["powershell", "-NoProfile", "-Command", "Get-Clipboard -Raw"],
                         capture_output=True, text=True, timeout=15)
    text = out.stdout[:20000]
    return {"text": text}


def clipboard_set(text: str) -> dict[str, Any]:
    if not IS_WIN:
        raise DesktopError("الحافظة متاحة على ويندوز بس")
    if not isinstance(text, str) or len(text) > 20000:
        raise DesktopError("النص لازم يكون نص وما يعديش 20000 حرف")
    subprocess.run(["powershell", "-NoProfile", "-Command", "$input | Set-Clipboard"],
                   input=text, capture_output=True, text=True, timeout=15)
    return {"set_chars": len(text)}


def list_processes(limit: int = 200) -> dict[str, Any]:
    if IS_WIN:
        out = subprocess.run(["tasklist", "/FO", "CSV", "/NH"], capture_output=True, text=True, timeout=20).stdout
        rows = []
        for line in out.splitlines():
            parts = [p.strip('"') for p in line.split('","')]
            if len(parts) >= 2 and parts[1].isdigit():
                rows.append({"name": parts[0], "pid": int(parts[1])})
    else:
        rows = []
        for pid in (p for p in os.listdir("/proc") if p.isdigit()):
            try:
                name = Path(f"/proc/{pid}/comm").read_text().strip()
            except OSError:
                continue
            rows.append({"name": name, "pid": int(pid)})
    return {"processes": rows[: max(1, min(int(limit), 1000))], "count": len(rows)}


def kill_process(pid: int | None = None, name: str | None = None) -> dict[str, Any]:
    if (pid is None) == (name is None):
        raise DesktopError("اكتب pid أو name (واحد بس)")
    if name is not None and (not isinstance(name, str) or not re.fullmatch(r"[\w .\-]{1,80}", name)):
        raise DesktopError("اسم البرنامج غلط")
    targets = [{"pid": int(pid)}] if pid is not None else [p for p in list_processes(1000)["processes"]
                                                          if p["name"].lower() == name.lower()]
    if not targets:
        raise DesktopError("مفيش برنامج بالاسم ده شغّال")
    me = os.getpid()
    stopped = []
    for t in targets:
        pname = next((p["name"] for p in list_processes(1000)["processes"] if p["pid"] == t["pid"]), "")
        if t["pid"] == me or pname.lower() in PROTECTED_PROCESSES:
            raise DesktopError(f"مش هوقف '{pname or t['pid']}': ده برنامج نظام أو PC Bridge نفسه")
        if IS_WIN:
            subprocess.run(["taskkill", "/PID", str(t["pid"]), "/F"], capture_output=True, timeout=20)
        else:
            os.kill(t["pid"], 9)
        stopped.append({"pid": t["pid"], "name": pname})
    return {"stopped": stopped}


TOOLS = {
    "desktop_screenshot": screenshot, "desktop_watch_changes": watch_changes, "desktop_move": move, "desktop_click": click,
    "desktop_scroll": scroll, "desktop_type": type_text, "desktop_hotkey": hotkey,
    "list_windows": list_windows, "focus_window": focus_window, "open_app": open_app,
    "clipboard_get": clipboard_get, "clipboard_set": clipboard_set,
    "list_processes": list_processes, "kill_process": kill_process,
}


def run(name: str, args: dict[str, Any]) -> dict[str, Any]:
    """Runs one desktop tool. Raises DesktopError with an Arabic reason on refusal."""
    try:
        return TOOLS[name](**args)
    except DesktopError:
        raise
    except TypeError as exc:
        raise DesktopError(f"الأرقام أو الاختيارات غلط في الطلب: {exc}") from exc
    except OSError as exc:
        raise DesktopError(f"ويندوز رفض العملية: {exc}") from exc
