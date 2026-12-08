from __future__ import annotations

import json
import subprocess
from pathlib import Path

EXT = Path(__file__).resolve().parents[1] / "extension"


def test_manifest_is_valid():
    m = json.loads((EXT / "manifest.json").read_text(encoding="utf-8"))
    assert m["manifest_version"] == 3
    assert m["version"] == "2.1.1"
    assert m["background"]["service_worker"] == "background.js"
    assert m["action"]["default_popup"] == "popup.html"
    matches = m["content_scripts"][0]["matches"]
    assert "https://arena.ai/*" in matches


def test_manifest_files_exist():
    m = json.loads((EXT / "manifest.json").read_text(encoding="utf-8"))
    for size, rel in m["action"]["default_icon"].items():
        assert (EXT / rel).is_file()
    for rel in m["icons"].values():
        assert (EXT / rel).is_file()
    assert (EXT / m["background"]["service_worker"]).is_file()
    assert (EXT / m["action"]["default_popup"]).is_file()


def test_selectors_cover_core_elements():
    text = (EXT / "selectors.js").read_text(encoding="utf-8")
    for key in ["composer", "sendButton", "assistantMessage", "stopButton"]:
        assert key in text
    assert "window.PCB_SELECTORS" in text


def test_popup_references_script_and_buttons():
    html = (EXT / "popup.html").read_text(encoding="utf-8")
    assert 'src="popup.js"' in html
    for btn in ["open", "send", "copy", "resume", "kill"]:
        assert f'id="{btn}"' in html


def test_javascript_syntax():
    for name in ["background.js", "popup.js", "content.js", "selectors.js"]:
        result = subprocess.run(["node", "--check", str(EXT / name)],
                                capture_output=True, text=True)
        assert result.returncode == 0, f"{name}: {result.stderr}"


def test_extension_assets_present():
    assert (EXT / "assets" / "dashboard-hero.jpg").is_file()
    assert (EXT / "icons" / "icon128.png").is_file()


def test_config_json_valid():
    import json as _json
    cfg = _json.loads((Path(__file__).resolve().parents[1] / "config.json").read_text(encoding="utf-8"))
    assert isinstance(cfg["port"], int)
    assert isinstance(cfg["autonomous_roots"], list)
