"""Safety policy on the PC. This is the real boundary; the relay is not trusted.

Two modes:
  supervised  file access inside the projects folder; writes and commands ask the human.
  autonomous  file access anywhere under the chosen roots (default: the user's home);
              tools run without prompts. Hard denies below still apply, always.

Hard denies protect credentials and the operating system. They are not optional.
"""
from __future__ import annotations

import fnmatch
import os
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path

SECRET_NAME_PATTERNS = [
    ".env", ".env.*", "*.pem", "*.key", "*.p12", "*.pfx", "*.kdbx",
    "id_rsa*", "id_ed25519*", "id_ecdsa*", ".npmrc", ".pypirc", ".netrc",
    "credentials", "credentials.*", "secrets.*", "*.keystore",
]

# Relative to the home folder. Browser profiles, password vaults, SSH/cloud keys.
HOME_HARD_DENY = [
    ".ssh", ".gnupg", ".aws", ".azure", ".kube", ".docker",
    "AppData/Local/Google/Chrome/User Data",
    "AppData/Local/Microsoft/Edge/User Data",
    "AppData/Roaming/Mozilla/Firefox/Profiles",
    "AppData/Local/Mozilla/Firefox/Profiles",
    "AppData/Roaming/Microsoft/Credentials",
    "AppData/Local/Microsoft/Credentials",
    "AppData/Roaming/Microsoft/Protect",
    "AppData/Roaming/Microsoft/Vault",
    "AppData/Roaming/Bitwarden", "AppData/Local/1Password",
    "Library/Keychains", "Library/Application Support/Google/Chrome",
    "Library/Application Support/Firefox/Profiles",
]

# Absolute locations the agent may never write to (reads are still allowed).
SYSTEM_WRITE_DENY = [
    os.environ.get("SystemRoot", r"C:\Windows"),
    os.environ.get("ProgramFiles", r"C:\Program Files"),
    os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
    "/System", "/usr", "/bin", "/sbin", "/etc", "/Library",
]

# Shell commands that are refused even in autonomous mode. This is a guard
# against accidents, not a security boundary.
SHELL_DENY_PATTERNS = [
    r"\bformat\s+[a-z]:", r"\bdiskpart\b", r"\bbcdedit\b", r"\bcipher\s+/w\b",
    r"\bshutdown\b", r"\bmkfs\b", r"\bdd\s+if=", r"rm\s+-rf\s+/(\s|$)",
    r"Remove-Item.+-Recurse.+[A-Za-z]:\\\\?$", r"reg\s+delete\s+HKLM", r"Format-Volume",
]

COMMAND_ALLOWLIST = {
    "python", "python3", "py", "node", "npm", "npx", "pnpm", "yarn",
    "pip", "pip3", "git", "pytest", "uv", "code",
}


class PolicyError(Exception):
    """Refusal. The message is returned to the agent as the error text."""


def _norm(p: str | Path) -> str:
    return os.path.normcase(os.path.realpath(os.path.expanduser(str(p))))


def _within(path: str, root: str) -> bool:
    try:
        return os.path.commonpath([path, root]) == root
    except ValueError:
        return False  # different drives on Windows


@dataclass
class Policy:
    mode: str                          # "supervised" | "autonomous"
    home: Path                         # user home (hard-deny base)
    projects_root: Path
    autonomous_roots: list[Path]
    shell_enabled: bool = False
    allow_secret_names: bool = False
    max_timeout_s: int = 300
    extra_deny: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        if self.mode not in ("supervised", "autonomous"):
            raise ValueError("mode must be 'supervised' or 'autonomous'")
        self.home_n = _norm(self.home)
        self.projects_n = _norm(self.projects_root)
        self.roots_n = [_norm(self.projects_root)] if self.mode == "supervised" \
            else [_norm(r) for r in self.autonomous_roots]
        self.deny_n = [_norm(Path(self.home) / d) for d in HOME_HARD_DENY + self.extra_deny]
        self.system_n = [_norm(s) for s in SYSTEM_WRITE_DENY if s]

    @property
    def is_autonomous(self) -> bool:
        return self.mode == "autonomous"

    # ----- paths -------------------------------------------------------
    def check_path(self, raw: str, write: bool = False) -> Path:
        if not isinstance(raw, str) or not raw.strip() or "\x00" in raw:
            raise PolicyError("path must be a non-empty string")
        candidate = Path(os.path.expanduser(raw.strip()))
        if not candidate.is_absolute():
            candidate = Path(self.projects_root) / candidate
        resolved = _norm(candidate)

        if any(_within(resolved, d) for d in self.deny_n):
            raise PolicyError("this location is protected (credentials or browser data)")
        if write and any(_within(resolved, s) for s in self.system_n):
            raise PolicyError("writing to system folders is not allowed")
        name = os.path.basename(resolved).lower()
        if not self.allow_secret_names and any(fnmatch.fnmatch(name, p) for p in SECRET_NAME_PATTERNS):
            raise PolicyError(f"secret-looking file name is blocked: {name}")
        if not any(_within(resolved, r) for r in self.roots_n):
            raise PolicyError(f"path is outside the allowed folders: {resolved}")
        return Path(resolved)

    # ----- commands ----------------------------------------------------
    def check_command(self, argv: list[str], cwd: str | None) -> tuple[list[str], Path]:
        if not isinstance(argv, list) or not argv or not all(isinstance(a, str) for a in argv):
            raise PolicyError("argv must be a non-empty list of strings")
        exe = argv[0]
        base = os.path.splitext(os.path.basename(exe))[0].lower()
        if self.is_autonomous and self.shell_enabled:
            pass  # any program on this PC
        else:
            if os.sep in exe or (os.altsep and os.altsep in exe):
                raise PolicyError("use a bare program name from the allowlist")
            if base not in COMMAND_ALLOWLIST:
                raise PolicyError(f"program '{exe}' is not in the allowlist")
        resolved = shutil.which(exe)
        if not resolved:
            raise PolicyError(f"program '{exe}' was not found on this PC")
        work = self.check_path(cwd, write=False) if cwd else Path(self.projects_root)
        if not work.is_dir():
            raise PolicyError(f"working folder does not exist: {work}")
        return [resolved, *argv[1:]], work

    def check_shell(self, command: str) -> None:
        if not (self.is_autonomous and self.shell_enabled):
            raise PolicyError("shell access is off (needs autonomous mode and shell_enabled)")
        if not isinstance(command, str) or not command.strip():
            raise PolicyError("command must be a non-empty string")
        for pat in SHELL_DENY_PATTERNS:
            if re.search(pat, command, re.IGNORECASE):
                raise PolicyError("this command is refused by the safety guard")
