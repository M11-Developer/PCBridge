"""Shared test setup: keep every write inside a temporary folder, never in the repo."""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("PCBRIDGE_HOME", str(ROOT))
os.environ.setdefault("PCBRIDGE_NO_TUNNEL", "1")
os.environ.setdefault("PCB_NO_BROWSER", "1")

BASE_TMP = Path(tempfile.mkdtemp(prefix="pcbridge-tests-"))
COUNTER = {"n": 0}


def _fresh(name: str) -> Path:
    COUNTER["n"] += 1
    path = BASE_TMP / f"{COUNTER['n']}-{name}"
    path.mkdir(parents=True, exist_ok=True)
    return path


@pytest.fixture()
def home(tmp_path: Path) -> Path:
    return tmp_path


@pytest.fixture()
def projects(tmp_path: Path) -> Path:
    path = tmp_path / "ArenaProjects"
    path.mkdir(parents=True, exist_ok=True)
    return path


@pytest.fixture()
def data_dir(tmp_path: Path) -> Path:
    path = tmp_path / "data"
    (path / "logs").mkdir(parents=True, exist_ok=True)
    return path


@pytest.fixture()
def state(home: Path, projects: Path, data_dir: Path, monkeypatch: pytest.MonkeyPatch):
    """A real State object backed only by temporary folders."""
    monkeypatch.setenv("PCBRIDGE_HOME", str(ROOT))
    monkeypatch.setenv("PCBRIDGE_DATA", str(data_dir))
    monkeypatch.setenv("PCBRIDGE_PROJECTS", str(projects))
    monkeypatch.setenv("PCBRIDGE_PUBLIC_URL", "https://test.trycloudflare.com")
    import pcbridge
    cfg = pcbridge.load_config()
    cfg["home"] = str(home)
    cfg["autonomous_roots"] = [str(home)]
    cfg["projects_root"] = str(projects)
    return pcbridge.State(cfg)
