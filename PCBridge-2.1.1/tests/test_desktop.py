from __future__ import annotations

import os

import pytest

import desktop


def test_key_map():
    assert desktop.KEYS["ctrl"] == 0x11
    assert desktop.KEYS["shift"] == 0x10
    assert desktop.KEYS["alt"] == 0x12
    assert desktop.KEYS["win"] == 0x5B
    assert desktop.KEYS["enter"] == 0x0D
    assert desktop.KEYS["f1"] == 0x70 and desktop.KEYS["f12"] == 0x7B
    assert desktop.KEYS["a"] == 0x41 and desktop.KEYS["0"] == 0x30


@pytest.mark.skipif(os.name != "nt", reason="Windows input flags")
def test_mouse_flags():
    assert set(desktop.MOUSE_FLAGS) == {"left", "right", "middle"}


def test_sensitive_hints_include_arabic():
    hints = " ".join(desktop.SENSITIVE_TITLE_HINTS)
    assert "password" in hints and "كلمة المرور" in hints


def test_protected_processes():
    assert {"lsass.exe", "csrss.exe", "cloudflared.exe", "explorer.exe"} <= desktop.PROTECTED_PROCESSES


def test_tool_tiers_match_tools():
    assert set(desktop.TOOL_TIERS) == set(desktop.TOOLS)
    assert desktop.TOOL_TIERS["desktop_screenshot"] == "T1"
    assert desktop.TOOL_TIERS["desktop_click"] == "T3"
    assert desktop.TOOL_TIERS["list_windows"] == "T0"


@pytest.mark.skipif(os.name == "nt", reason="non-Windows behaviour")
def test_need_windows_raises():
    with pytest.raises(desktop.DesktopError):
        desktop._need_windows("test")


@pytest.mark.skipif(os.name == "nt", reason="non-Windows behaviour")
def test_screenshot_requires_display():
    with pytest.raises(desktop.DesktopError):
        desktop.screenshot()


@pytest.mark.skipif(os.name == "nt", reason="non-Windows behaviour")
def test_open_app_missing_target():
    with pytest.raises(desktop.DesktopError):
        desktop.open_app("definitely-not-a-real-program-xyz")


def test_focus_window_requires_title():
    with pytest.raises(desktop.DesktopError):
        desktop.focus_window("x")


def test_open_app_rejects_non_executable():
    with pytest.raises(desktop.DesktopError):
        desktop.open_app(__file__)


def test_run_wraps_type_errors():
    with pytest.raises(desktop.DesktopError):
        desktop.run("focus_window", {"title_contains": 123})


def test_watch_changes_runs_end_to_end(monkeypatch):
    """Regression: this used to raise NameError because time was never imported."""
    from PIL import Image
    import PIL.ImageGrab as IG
    monkeypatch.setattr(IG, "grab", lambda *a, **k: Image.new("RGB", (800, 600), (12, 12, 12)))
    out = desktop.watch_changes(wait_ms=700, interval_ms=250)
    assert out["changed"] is False
    assert out["difference_ratio"] == 0.0
    assert out["image_base64"] and out["waited_ms"] >= 600
