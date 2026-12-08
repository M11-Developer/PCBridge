"""Find the Windows default browser (Brave, Chrome, Edge, ...) and the folder it is installed in.

The default browser is read from the user's registry choice for the https protocol.
Only Chromium-based browsers can load the extension, so Firefox and others are skipped.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

# Order matters only for the fallback when the default browser is not supported.
CANDIDATES = [
    {"key": "brave", "name": "Brave", "progid": ["brave"],
     "exe": [r"BraveSoftware\Brave-Browser\Application\brave.exe"]},
    {"key": "chrome", "name": "Google Chrome", "progid": ["chrome"],
     "exe": [r"Google\Chrome\Application\chrome.exe"]},
    {"key": "edge", "name": "Microsoft Edge", "progid": ["msedge", "edge"],
     "exe": [r"Microsoft\Edge\Application\msedge.exe"]},
    {"key": "vivaldi", "name": "Vivaldi", "progid": ["vivaldi"],
     "exe": [r"Vivaldi\Application\vivaldi.exe"]},
]
UNSUPPORTED_PROGIDS = ["firefox", "opera", "safari"]  # Opera is Chromium-based but its install path varies


@dataclass
class Browser:
    key: str
    name: str
    exe: str
    is_default: bool
    reason: str  # short Arabic explanation shown to the user

    @property
    def profile_dir(self) -> str:
        return f"chrome-profile-{self.key}"


class WinEnv:
    """Real Windows access. Tests use a fake with the same methods."""

    def get(self, name: str) -> str:
        return os.environ.get(name, "")

    def default_progid(self) -> str:
        try:
            import winreg  # type: ignore[import-not-found]
        except ImportError:  # not Windows
            return ""
        try:
            key = winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\Shell\Associations\UrlAssociations\https\UserChoice")
            value, _ = winreg.QueryValueEx(key, "ProgId")
            return str(value)
        except OSError:
            return ""

    def exists(self, path: str) -> bool:
        return Path(path).is_file()


def install_roots(env: WinEnv) -> list[str]:
    roots = [env.get("ProgramFiles"), env.get("ProgramFiles(x86)"), env.get("LocalAppData")]
    return [r for r in roots if r]


def installed_path(env: WinEnv, candidate: dict) -> str | None:
    for root in install_roots(env):
        for rel in candidate["exe"]:
            full = str(Path(root).joinpath(*rel.split("\\")))  # works on Windows and in tests
            if env.exists(full):
                return full
    return None


def _match_progid(progid: str) -> dict | None:
    low = progid.lower()
    for c in CANDIDATES:
        if any(p in low for p in c["progid"]):
            return c
    return None


def pick_browser(env: WinEnv) -> Browser | None:
    """Return the browser to use, or None when no supported browser is installed."""
    progid = env.default_progid()
    default = _match_progid(progid) if progid else None
    if default:
        exe = installed_path(env, default)
        if exe:
            return Browser(default["key"], default["name"], exe, True,
                           f"المتصفح الافتراضي عندك هو {default['name']}، هنستخدمه.")
    # default is unsupported or not found: use the first installed supported browser
    first_reason = ""
    if progid and not default:
        low = progid.lower()
        if any(u in low for u in UNSUPPORTED_PROGIDS):
            first_reason = "المتصفح الافتراضي مش متوافق مع الإضافة (لازم Chromium زي Chrome أو Brave أو Edge). "
    for c in CANDIDATES:
        exe = installed_path(env, c)
        if exe:
            reason = first_reason + f"هنستخدم {c['name']} لأنه متثبت عندك."
            return Browser(c["key"], c["name"], exe, False, reason)
    return None


def browser_by_key(env: WinEnv, key: str) -> Browser | None:
    for c in CANDIDATES:
        if c["key"] == key:
            exe = installed_path(env, c)
            if exe:
                return Browser(c["key"], c["name"], exe, False, "")
    return None


def make_sim_env(root: str, registry_progid: str) -> WinEnv:
    """A simulated Windows: folder `root` is the fake C drive; registry value is fixed."""
    base = Path(root)

    class SimEnv(WinEnv):
        def get(self, name: str) -> str:
            mapping = {
                "ProgramFiles": str(base / "Program Files"),
                "ProgramFiles(x86)": str(base / "Program Files (x86)"),
                "LocalAppData": str(base / "Users" / "user" / "AppData" / "Local"),
            }
            return mapping.get(name, os.environ.get(name, ""))

        def default_progid(self) -> str:
            return registry_progid

    return SimEnv()


__all__ = ["Browser", "WinEnv", "pick_browser", "browser_by_key", "make_sim_env", "CANDIDATES"]
