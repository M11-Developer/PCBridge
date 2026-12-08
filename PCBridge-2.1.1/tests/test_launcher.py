from __future__ import annotations

import json
import ssl
from pathlib import Path

import pytest

import browsers
import launcher


def fake_browser(root: Path, rel: str) -> str:
    path = (root / "Program Files").joinpath(*rel.split("\\"))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("fake", encoding="utf-8")
    return str(path)


def test_pick_default_browser(tmp_path):
    fake_browser(tmp_path, r"BraveSoftware\Brave-Browser\Application\brave.exe")
    env = browsers.make_sim_env(str(tmp_path), "BraveHTML")
    b = browsers.pick_browser(env)
    assert b is not None and b.key == "brave" and b.is_default is True
    assert b.profile_dir == "chrome-profile-brave"


def test_unsupported_default_falls_back(tmp_path):
    fake_browser(tmp_path, r"Google\Chrome\Application\chrome.exe")
    env = browsers.make_sim_env(str(tmp_path), "FirefoxHTML")
    b = browsers.pick_browser(env)
    assert b is not None and b.key == "chrome" and b.is_default is False
    assert "مش متوافق" in b.reason


def test_no_browser_returns_none(tmp_path):
    env = browsers.make_sim_env(str(tmp_path), "FirefoxHTML")
    assert browsers.pick_browser(env) is None


def test_browser_by_key(tmp_path):
    fake_browser(tmp_path, r"Microsoft\Edge\Application\msedge.exe")
    env = browsers.make_sim_env(str(tmp_path), "ChromeHTML")
    b = browsers.browser_by_key(env, "edge")
    assert b is not None and b.key == "edge"
    assert browsers.browser_by_key(env, "brave") is None


def test_browser_profile_mode():
    assert launcher.browser_profile_mode() == "own"


def test_tls_verification_error_detection():
    assert launcher._tls_verification_error(Exception("certificate_verify_failed")) is True
    assert launcher._tls_verification_error(Exception("CERTIFICATE_VERIFY_FAILED")) is True
    cause = Exception("boom")
    err = OSError("wrap")
    err.__cause__ = cause
    assert launcher._tls_verification_error(err) is False
    inner = ssl.SSLCertVerificationError("bad cert")
    outer = OSError("wrap")
    outer.__cause__ = inner
    assert launcher._tls_verification_error(outer) is True


def test_verified_ssl_context_loads():
    ctx = launcher._verified_ssl_context()
    assert isinstance(ctx, ssl.SSLContext)
    assert ctx.verify_mode == ssl.CERT_REQUIRED


def test_validate_cloudflared_rejects_bad_files(tmp_path):
    small = tmp_path / "small.exe"
    small.write_bytes(b"MZ" + b"\0" * 10)
    with pytest.raises(OSError):
        launcher._validate_cloudflared_file(small)
    html = tmp_path / "page.exe"
    html.write_text("<html>blocked</html>", encoding="utf-8")
    with pytest.raises(OSError):
        launcher._validate_cloudflared_file(html)


def test_validate_cloudflared_accepts_pe(tmp_path):
    good = tmp_path / "good.exe"
    good.write_bytes(b"MZ" + b"\0" * 2_000_000)
    launcher._validate_cloudflared_file(good)


def test_download_rejects_non_exe(tmp_path):
    src = tmp_path / "not-an-exe.bin"
    src.write_text("hello", encoding="utf-8")
    dest = tmp_path / "cloudflared.exe"
    assert launcher.download(src.as_uri(), dest, attempts=1) is False
    assert not dest.exists()


def test_find_cloudflared_none_when_absent(monkeypatch, tmp_path):
    import pcbridge
    monkeypatch.setattr(pcbridge, "HERE", tmp_path)
    monkeypatch.setattr(pcbridge.shutil, "which", lambda _name: None)
    assert pcbridge.find_cloudflared() is None


def test_find_cloudflared_local_copy(monkeypatch, tmp_path):
    import pcbridge
    (tmp_path / "bin").mkdir()
    exe = tmp_path / "bin" / "cloudflared.exe"
    exe.write_bytes(b"MZ" + b"\0" * 2_000_000)
    monkeypatch.setattr(pcbridge, "HERE", tmp_path)
    monkeypatch.setattr(pcbridge.shutil, "which", lambda _name: None)
    assert pcbridge.find_cloudflared() == str(exe)


def test_config_defaults():
    cfg = json.loads((launcher.HERE / "config.json").read_text(encoding="utf-8"))
    assert cfg["port"] == 8787
    assert cfg["shell_enabled"] is True
    assert cfg["use_tunnel"] is True
