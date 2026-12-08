"""PC Bridge launcher. The .bat files call this file; it does the real work.

  python launcher.py setup   one-time: check cloudflared, open the browser so the extension can be loaded
  python launcher.py start   start PC Bridge, open Arena in the current default browser
  python launcher.py stop    stop PC Bridge and the public address

Environment (testing only):
  PCB_SIM_ROOT      folder that acts as a fake C: drive (see WinSim)
  PCB_SIM_PROGID    fake default-browser ProgId, e.g. BraveHTML
  PCB_NO_BROWSER=1  do not launch a browser
"""
from __future__ import annotations

import json
import os
import shutil
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(os.environ.get("PCBRIDGE_HOME") or (Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent))
sys.path.insert(0, str(HERE))

from browsers import Browser, WinEnv, make_sim_env, pick_browser  # noqa: E402

CLOUDFLARED_URL = ("https://github.com/cloudflare/cloudflared/releases/latest/download/"
                   "cloudflared-windows-amd64.exe")
ARENA_AGENT_URL = "https://arena.ai/agent"
EXTENSION_DIR = HERE / "extension"
BIN = HERE / "bin"
GET_BROWSER_HELP = ("ما لقيتش متصفح مدعوم. ثبّت واحد من دول: Google Chrome أو Brave أو Microsoft Edge، "
                    "وبعدين اضغط «إعداد» تاني في نافذة PC Bridge.")


LOG_FILE = HERE / "data" / "launcher.log"
ASSETS_DIR = HERE / "assets"


def say(msg: str = "") -> None:
    """Print a message and also keep it in data\\launcher.log. Never raises: a broken console must not stop setup."""
    try:
        print(msg, flush=True)
    except (OSError, ValueError, UnicodeError):
        pass
    try:
        LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
        with LOG_FILE.open("a", encoding="utf-8") as fh:
            fh.write(msg + "\n")
    except OSError:
        pass


WRITE_HELP = (
    "⚠ Windows منعني أكتب ملفات في مجلد PCBridge.\n"
    "   الأسباب الشائعة: المجلد داخل OneDrive، أو برنامج حماية (Antivirus / Controlled Folder Access) بيمنع الكتابة.\n"
    "   الحل: انقل مجلد PCBridge لمكان زي C:\\PCBridge (مش على Desktop ولا OneDrive)، وبعدين افتح PC Bridge من هناك واضغط «إعداد».\n"
    "   ولو الحماية هي السبب، ضيف المجلد ده للاستثناءات في برنامج الحماية."
)


def write_check() -> bool:
    """Writes a tiny test file. Returns False and explains when the folder is not writable."""
    if "onedrive" in str(HERE).lower():
        say("⚠ المجلد جوه OneDrive، وده ممكن يسبب مشاكل. الأفضل تنقله لـ C:\\PCBridge.")
    try:
        BIN.mkdir(parents=True, exist_ok=True)
        probe = BIN / ".write-test"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        return True
    except OSError as exc:
        say(WRITE_HELP)
        say(f"   (التفاصيل: {exc})")
        return False


def safe_write(path: Path, text: str) -> None:
    """Best-effort state file. A failure here must not stop the user."""
    try:
        path.write_text(text, encoding="utf-8")
    except OSError as exc:
        say(f"⚠ ما قدرتش أكتب {path.name} ({exc.strerror or exc}). مش مشكلة كبيرة، هكمل.")


def port() -> int:
    cfg = json.loads((HERE / "config.json").read_text(encoding="utf-8"))
    return int(os.environ.get("PCBRIDGE_PORT", cfg.get("port", 8787)))


def make_env() -> WinEnv:
    root = os.environ.get("PCB_SIM_ROOT")
    if root:
        return make_sim_env(root, os.environ.get("PCB_SIM_PROGID", "BraveHTML"))
    return WinEnv()


# ----- talking to the bridge -------------------------------------------------
def bridge_call(method: str, path: str, timeout: float = 4) -> dict | None:
    req = urllib.request.Request(f"http://127.0.0.1:{port()}{path}", method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read() or b"{}")
    except urllib.error.HTTPError as exc:
        try:
            return json.loads(exc.read() or b"{}")
        except ValueError:
            return {"ok": False, "error": f"HTTP {exc.code}"}
    except (urllib.error.URLError, OSError, ValueError):
        return None


def bridge_status() -> dict | None:
    return bridge_call("GET", "/local/status")


# ----- cloudflared -------------------------------------------------------------
def _tls_verification_error(exc: BaseException) -> bool:
    """Recognize certificate-chain errors without ever treating them as permission to skip TLS."""
    current: object = exc
    seen: set[int] = set()
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        if isinstance(current, ssl.SSLCertVerificationError):
            return True
        text = str(current).lower()
        if "certificate_verify_failed" in text or "certificate verify failed" in text:
            return True
        current = getattr(current, "reason", None) or getattr(current, "__cause__", None)
    return False


def _configured_ca_files() -> list[str]:
    paths = [os.environ.get("PCBRIDGE_CA_BUNDLE", ""),
             os.environ.get("SSL_CERT_FILE", ""),
             os.environ.get("REQUESTS_CA_BUNDLE", "")]
    try:
        cfg = json.loads((HERE / "config.json").read_text(encoding="utf-8"))
        paths.append(str(cfg.get("tls_ca_bundle", "")))
    except (OSError, ValueError):
        pass
    return [os.path.expandvars(os.path.expanduser(p)) for p in paths if p.strip()]


def _verified_ssl_context() -> ssl.SSLContext:
    """Create a verified context using certifi, custom admin CAs, and Windows trust stores."""
    context = ssl.create_default_context()
    # PyInstaller sometimes omits CA metadata unless collected explicitly; add certifi if present.
    try:
        import certifi
        context.load_verify_locations(cafile=certifi.where())
    except (ImportError, OSError, ssl.SSLError):
        pass
    for ca_file in _configured_ca_files():
        try:
            context.load_verify_locations(cafile=ca_file)
            say(f"تم تحميل شهادة موثوقة إضافية من: {ca_file}")
        except (OSError, ssl.SSLError) as exc:
            say(f"تحذير: تعذر تحميل ملف شهادة TLS المخصص {ca_file}: {exc}")
    # OpenSSL-based Python builds may not automatically inherit roots installed by an
    # organization in the Windows certificate manager. Import public X.509 roots only.
    if os.name == "nt" and hasattr(ssl, "enum_certificates"):
        pem_certs: list[str] = []
        for store in ("ROOT",):
            try:
                certs = ssl.enum_certificates(store)
            except (OSError, ssl.SSLError):
                continue
            for cert_bytes, encoding, _trust in certs:
                if encoding == "x509_asn":
                    try:
                        pem_certs.append(ssl.DER_cert_to_PEM_cert(cert_bytes))
                    except (ValueError, ssl.SSLError):
                        continue
        if pem_certs:
            try:
                context.load_verify_locations(cadata="\n".join(pem_certs))
            except (OSError, ssl.SSLError) as exc:
                say(f"تحذير: تعذر دمج شهادات Windows الموثوقة: {exc}")
    return context


def _download_with_curl(url: str, target: Path, windows: bool | None = None) -> tuple[bool, str]:
    """Verified fallback using Windows curl/Schannel. Deliberately never passes -k/--insecure."""
    if windows is None:
        windows = os.name == "nt"
    if not windows:
        return False, "curl.exe fallback is Windows-only"
    curl = shutil.which("curl.exe") or shutil.which("curl")
    if not curl:
        return False, "curl.exe is not available"
    command = [curl, "--fail", "--location", "--silent", "--show-error", "--retry", "2",
               "--connect-timeout", "20", "--max-time", "180", "--output", str(target)]
    ca_files = _configured_ca_files()
    if ca_files and Path(ca_files[0]).is_file():
        command += ["--cacert", ca_files[0]]
    command.append(url)
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=200,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if result.returncode == 0:
            return True, ""
        return False, (result.stderr or f"curl exited with code {result.returncode}").strip()
    except (OSError, subprocess.SubprocessError) as exc:
        return False, str(exc)


def _validate_cloudflared_file(path: Path) -> None:
    size = path.stat().st_size
    if size < 1_000_000:
        raise OSError("الملف الذي تم تنزيله أصغر من المتوقع")
    with path.open("rb") as stream:
        if stream.read(2) != b"MZ":
            raise OSError("الملف الذي تم تنزيله ليس ملف Windows EXE (قد تكون صفحة حظر/تسجيل دخول)")


def download(url: str, dest: Path, attempts: int = 3) -> bool:
    tmp = dest.with_suffix(".part")
    for i in range(1, attempts + 1):
        try:
            say(f"تنزيل الأداة (محاولة {i} من {attempts})...")
            context = _verified_ssl_context()
            with urllib.request.urlopen(url, timeout=60, context=context) as resp, tmp.open("wb") as out:
                shutil.copyfileobj(resp, out)
            _validate_cloudflared_file(tmp)
            tmp.replace(dest)
            return True
        except (urllib.error.URLError, OSError, ssl.SSLError) as exc:
            if tmp.exists():
                tmp.unlink()
            say(f"  تعذر تنزيل Python HTTPS: {exc}")
            if _tls_verification_error(exc):
                say("فشل التحقق من شهادة TLS؛ سأجرب curl.exe مع مخزن شهادات ويندوز (مع استمرار التحقق، دون تعطيله).")
                ok, curl_error = _download_with_curl(url, tmp)
                if ok:
                    try:
                        _validate_cloudflared_file(tmp)
                        tmp.replace(dest)
                        return True
                    except OSError as validation_error:
                        say(f"  رفضت الملف المحمّل: {validation_error}")
                else:
                    say(f"  تعذر تنزيل curl الآمن أيضًا: {curl_error}")
                say("تحقق من وقت/شهادات Windows أو الـ Proxy. إذا كانت الشبكة مؤسسية، ضع شهادة الجذر الرسمية في tls_ca_bundle داخل config.json؛ لا توقف التحقق من TLS.")
                break
            time.sleep(2 * i)
    if tmp.exists():
        tmp.unlink()
    return False


def ensure_cloudflared() -> bool:
    exe = BIN / "cloudflared.exe"
    if exe.exists():
        try:
            _validate_cloudflared_file(exe)
            return True
        except OSError as exc:
            say(f"نسخة cloudflared الموجودة تالفة أو غير مكتملة ({exc})؛ سأعيد تنزيلها بأمان.")
            try:
                exe.unlink()
            except OSError as unlink_error:
                say(f"مقدرش أستبدل الملف القديم: {unlink_error}")
                return False
    BIN.mkdir(parents=True, exist_ok=True)
    say("أداة الاتصال (cloudflared) مش موجودة، هنحمّلها دلوقتي.")
    if download(CLOUDFLARED_URL, exe):
        say("تم تحميل الأداة ✔")
        return True
    say("مقدرتش أحمّل الأداة. اتأكد إن الإنترنت شغال، واضغط «إعداد» تاني في نافذة PC Bridge.")
    return False


# ----- browser ----------------------------------------------------------------
def marker(key: str) -> Path:
    return BIN / f"setup-{key}.done"


def browser_profile_mode() -> str:
    try:
        cfg = json.loads((HERE / "config.json").read_text(encoding="utf-8"))
        return str(cfg.get("browser_profile", "own"))
    except (OSError, ValueError):
        return "own"


def open_browser(browser: Browser, *urls: str) -> None:
    """Open one browser window with all the given tabs (one process, so one profile lock)."""
    if os.environ.get("PCB_NO_BROWSER") == "1":
        return
    args = [browser.exe]
    if browser_profile_mode() == "dedicated":
        profile = HERE / browser.profile_dir
        profile.mkdir(parents=True, exist_ok=True)
        args.append(f"--user-data-dir={profile}")
    # "own" (default): no --user-data-dir, so the window uses YOUR profile with your logins and extensions.
    args += ["--no-first-run", "--no-default-browser-check", *urls]
    kwargs: dict = {}
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "DETACHED_PROCESS", 0x8)
    else:
        kwargs["start_new_session"] = True
        kwargs["stdout"] = subprocess.DEVNULL
        kwargs["stderr"] = subprocess.DEVNULL
    try:
        subprocess.Popen(args, **kwargs)
    except OSError as exc:
        say(f"⚠ ما قدرتش أفتح {browser.name}: {exc}. افتحه بإيدك وادخل على {' و'.join(urls)}")


def extension_steps(browser: Browser) -> None:
    say("")
    say(f"المتصفح اللي هنستخدمه: {browser.name}")
    say("الإضافة لازم تتحمّل مرة واحدة في المتصفح ده. الخطوات (هتتفتح لوحدها):")
    say("  1. فعّل Developer mode (الزرار فوق على اليمين).")
    say("  2. اضغط Load unpacked واختار المجلد:")
    say(f"     {EXTENSION_DIR}")
    say("  3. لو Arena طلب تسجيل دخول، سجّل دخول.")
    say("بعد كده اقفل نافذة المتصفح، وافتح PC Bridge من سطح المكتب واضغط «تشغيل».")


def choose_browser(env: WinEnv) -> Browser | None:
    browser = pick_browser(env)
    if browser is None:
        say(GET_BROWSER_HELP)
        return None
    say(browser.reason)
    return browser


# ----- commands ---------------------------------------------------------------
def make_desktop_shortcut() -> bool:
    """Creates 'PC Bridge' on the desktop (the real desktop folder, also when OneDrive moved it)."""
    if os.name != "nt":
        return False
    def q(text: str) -> str:  # PowerShell single-quoted string
        return "'" + str(text).replace("'", "''") + "'"
    script = ("$d=[Environment]::GetFolderPath('Desktop');"
              "$s=(New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path $d 'PC Bridge.lnk'));"
              f"$s.TargetPath={q(HERE / 'PCBridge.bat')};"
              f"$s.WorkingDirectory={q(HERE)};"
              f"$s.IconLocation={q(str(ASSETS_DIR / 'icon.ico') + ',0')};"
              "$s.WindowStyle=7;$s.Description='PC Bridge Console';$s.Save()")
    try:
        res = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script],
                             capture_output=True, text=True, timeout=40)
    except (OSError, subprocess.SubprocessError):
        return False
    return res.returncode == 0


def ensure_pillow() -> bool:
    """Install screen-capture support for source installs; PyInstaller builds bundle Pillow."""
    if getattr(sys, "frozen", False):
        return True
    try:
        import importlib.util
        if importlib.util.find_spec("PIL") is not None:
            return True
    except (ImportError, ValueError):
        pass
    say("بث الشاشة يحتاج Pillow؛ بحمّله الآن...")
    proc = subprocess.run([sys.executable, "-m", "pip", "install", "Pillow>=10"],
                          capture_output=True, text=True, timeout=180)
    if proc.returncode == 0:
        say("تم تجهيز دعم لقطة الشاشة ✔")
        return True
    say("⚠ تعذر تثبيت Pillow. ستظل أدوات الملفات تعمل، لكن لقطة الشاشة تحتاج: py -3 -m pip install Pillow")
    if proc.stderr:
        say(proc.stderr[-1500:])
    return False


def cmd_setup() -> int:
    say("=== إعداد PC Bridge ===")
    if not ensure_pillow():
        return 1
    if not write_check():
        return 1
    browser = choose_browser(make_env())
    if browser is None:
        return 1
    if not ensure_cloudflared():
        return 1
    safe_write(BIN / "browser.json", json.dumps({"key": browser.key, "exe": browser.exe}))
    extension_steps(browser)
    open_browser(browser, "chrome://extensions")
    safe_write(marker(browser.key), "ok")
    if make_desktop_shortcut():
        say("✔ اتعمل اختصار «PC Bridge» على سطح المكتب.")
    else:
        say("⚠ ما قدرتش أعمل اختصار على سطح المكتب. شغّل PCBridge.bat من مجلد PCBridge.")
    say("")
    say("الإعداد خلص. دلوقتي افتح PC Bridge (من سطح المكتب أو PCBridge.bat) واضغط «تشغيل».")
    return 0


def wait_for(check, seconds: int, label: str) -> bool:
    end = time.time() + seconds
    while time.time() < end:
        if check():
            return True
        time.sleep(2)
    say(f"  ({label}: لسه مستنيين...)")
    return False


def cmd_start() -> int:
    say("=== تشغيل PC Bridge ===")
    env = make_env()
    browser = choose_browser(env)
    if browser is None:
        return 1
    if not ensure_cloudflared():
        return 1
    if not write_check():
        return 1
    first_time = not marker(browser.key).exists()
    if first_time:
        say("أول مرة تستخدم المتصفح ده مع PC Bridge.")
        extension_steps(browser)

    status = bridge_status()
    if status is None:
        say("بشغّل البرنامج...")
        bridge_cmd = ([str(HERE / "PCBridgeWorker.exe"), "bridge"] if getattr(sys, "frozen", False)
                      else [sys.executable, str(HERE / "pcbridge.py")])
        # The bridge writes its output to data/logs/bridge.log; the PC Bridge Console shows it.
        log_dir = HERE / "data" / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        bridge_log = (log_dir / "bridge.log").open("w", encoding="utf-8")
        kwargs: dict = {"cwd": str(HERE), "stdin": subprocess.DEVNULL,
                        "stdout": bridge_log, "stderr": subprocess.STDOUT}
        if os.name == "nt":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        else:
            kwargs["start_new_session"] = True
        subprocess.Popen(bridge_cmd, **kwargs)
        if not wait_for(lambda: bridge_status() is not None, 20, "البرنامج"):
            say("البرنامج ما اشتغلش. اقرأ سطور [bridge] اللي فوق عشان تعرف السبب.")
            return 1
        status = bridge_status()
    elif status.get("killed"):
        say("كان فيه إيقاف سابق، هشغّله من جديد لأنك بدأت التشغيل.")
    if status and status.get("killed"):
        bridge_call("POST", "/local/resume")

    if first_time:
        # One window with two tabs: the extension page, then Arena.
        say("بفتح المتصفح على صفحة الإضافات وArena...")
        open_browser(browser, "chrome://extensions", ARENA_AGENT_URL)
        safe_write(marker(browser.key), "ok")
        say("")
        say("بعد ما تحمّل الإضافة وتقفل المتصفح، اضغط «تشغيل» في PC Bridge تاني عشان نتأكد إنها متصلة.")
        return 0

    say("بفتح Arena في المتصفح...")
    open_browser(browser, ARENA_AGENT_URL)

    say("بستنى الإضافة والعنوان العام (ممكن ياخد دقيقة)...")
    ext_ok = wait_for(lambda: (bridge_status() or {}).get("extension_seen_s_ago") is not None, 60,
                      "الإضافة")
    tun_ok = wait_for(lambda: bool((bridge_status() or {}).get("tunnel_ready")), 60, "العنوان العام")
    st = bridge_status() or {}
    say("")
    say("✔ الإضافة متصلة." if ext_ok else
        f"⚠ الإضافة مش متصلة لسه. تأكد إنها متحمّلة في {browser.name} (المجلد: {EXTENSION_DIR}) وإن Arena اتفتح.")
    if tun_ok:
        say("✔ العنوان العام جاهز. Arena هيتوصل بجهازك.")
        say("افتح شات الـ Agent الجديد: رسالة الإعداد هتتبعت لوحدها.")
    else:
        say(f"⚠ العنوان العام مش جاهز: {st.get('tunnel_error') or 'سبب غير معروف'}")
    say("البرنامج شغال في الخلفية. لإيقاف كل حاجة اضغط «إيقاف» في نافذة PC Bridge.")
    return 0 if (ext_ok and tun_ok) else 2


def kill_tunnel_leftover() -> None:
    """If the bridge died without cleaning up, stop the cloudflared it started."""
    pid_file = HERE / "data" / "tunnel.pid"
    if not pid_file.exists():
        return
    try:
        pid = int(pid_file.read_text(encoding="utf-8").strip())
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        else:
            os.kill(pid, 15)
    except (ValueError, OSError, subprocess.SubprocessError):
        pass
    pid_file.unlink(missing_ok=True)


def cmd_stop() -> int:
    say("=== إيقاف PC Bridge ===")
    if bridge_status() is None:
        kill_tunnel_leftover()
        say("PC Bridge مش شغال أصلاً.")
        return 0
    bridge_call("POST", "/local/shutdown")
    if not wait_for(lambda: bridge_status() is None, 15, "الإيقاف"):
        kill_tunnel_leftover()
        say("مش قادر أقفله بالطريقة العادية. اقفل نافذة PC Bridge يدوياً.")
        return 1
    kill_tunnel_leftover()
    say("اتوقف. Arena مش هيقدر يوصل لجهازك دلوقتي.")
    return 0


def main(argv: list[str]) -> int:
    cmd = argv[1] if len(argv) > 1 else ""
    handlers = {"setup": cmd_setup, "start": cmd_start, "stop": cmd_stop}
    if cmd not in handlers:
        say(__doc__)
        return 64
    try:
        return handlers[cmd]()
    except OSError as exc:  # any file or system error: explain instead of a traceback
        say("")
        in_folder = exc.filename is not None and str(HERE).lower() in str(exc.filename).lower()
        say(WRITE_HELP if (in_folder or exc.errno == 31) else f"⚠ حصلت مشكلة في الملفات: {exc}")
        say(f"   (التفاصيل: {exc})")
        return 1
    except KeyboardInterrupt:
        say("اتلغى التشغيل.")
        return 130


if __name__ == "__main__":
    sys.exit(main(sys.argv))
