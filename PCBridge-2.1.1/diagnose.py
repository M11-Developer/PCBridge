"""Turns console output into plain Arabic explanations and a copy-ready report.

Used by console_app.py: every line gets a level (error / warn / ok / info), known error
patterns are matched to a title, an explanation and a fix, and build_report() writes the
text that the user pastes to Arena/Claude so the problem can be solved quickly.
"""
from __future__ import annotations

import os
import platform
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Callable

HERE = Path(os.environ.get("PCBRIDGE_HOME") or (Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent))

ERROR_WORDS = ("Traceback", "Error:", "Exception", "✖", "فشل", "ما قدرتش", "مش قادر", "ما اشتغلش", "اتقفل بسبب")
WARN_WORDS = ("⚠", "لسه", "مش متصلة", "مش جاهز", "تحذير")
OK_WORDS = ("✔", "✓", "تم ", "اتوقف", "جاهز")


def level_of(line: str) -> str:
    """error | warn | ok | info. Error words win over warn words, warn over ok."""
    if any(w in line for w in ERROR_WORDS) or re.search(r"\b(PermissionError|OSError|ValueError|KeyError|TypeError)\b", line):
        return "error"
    if any(w in line for w in WARN_WORDS):
        return "warn"
    if any(w in line for w in OK_WORDS):
        return "ok"
    return "info"


# (pattern, title, what it means, how to fix)
RULES: list[tuple[str, str, str, str]] = [
    (r"\b31\b.*not functioning|not functioning|\[Errno 31\]|, 31, None\)",
     "Windows رفض الكتابة (خطأ 31: الجهاز مش شغال)",
     "Windows منع البرنامج يكتب الملف ده. غالباً السبب مكان المجلد (Desktop أو OneDrive) أو برنامج حماية.",
     "1) انقل مجلد PCBridge لـ C:\\PCBridge. 2) لو فيه برنامج حماية، ضيف المجلد في الاستثناءات. 3) شغّل PCBridge.bat تاني."),
    (r"PermissionError|Permission denied|Errno 13|Access is denied|WinError 5\b",
     "الصلاحيات مانعة الوصول للملف",
     "البرنامج حاول يفتح ملف أو مجلد ومعندوش صلاحية.",
     "اقفل أي برنامج فاتح الملف (زي Explorer أو المحرر)، وشغّل PCBridge من مجلد عليه صلاحية كتابة (زي C:\\PCBridge)."),
    (r"UnicodeEncodeError|UnicodeDecodeError|charmap|codec can't",
     "مشكلة ترميز الحروف (العربي)",
     "الكونسول أو الملف مش بيفهم بعض الحروف.",
     "الإصدار الجديد بيحل ده تلقائياً. حدّث الملفات من الزيب الأحدث وشغّل PCBridge.bat."),
    (r"ModuleNotFoundError: No module named '([\w.]+)'",
     "مكتبة Python ناقصة",
     "البرنامج محتاج مكتبة مش موجودة في الجهاز.",
     "البرنامج المفروض ميحتاجش مكتبات خارجية. ابعت التقرير ده عشان نعرف المكتبة دي بتيجي منين."),
    (r"المنفذ \d+ مشغول|Address already in use|WinError 10048",
     "المنفذ 8787 مشغول",
     "في برنامج تاني (أو نسخة قديمة من PC Bridge) شغال على نفس المنفذ.",
     "اضغط «إيقاف» في الكونسول، أو اقفل نافذة PC Bridge القديمة، وبعدين «تشغيل»."),
    (r"CERTIFICATE_VERIFY_FAILED|certificate verify failed|unable to get issuer certificate|شهادة HTTPS.*غير موثوقة",
     "شهادة HTTPS غير موثوقة",
     "اتصال HTTPS وصل إلى الخادم لكن سلسلة الشهادة لم تُقبل. قد يكون مخزن شهادات Windows قديمًا أو يوجد Proxy مؤسسي.",
     "اضبط ساعة وتحديثات Windows. على جهاز عمل، اطلب من مسؤول الشبكة تثبيت شهادة الشركة الجذرية في Trusted Root Certification Authorities. أو ضع ملف CA بصيغة PEM موثوقًا في tls_ca_bundle داخل config.json. لا تعطّل التحقق من الشهادات ولا تستخدم خيار --insecure."),
    (r"فشل التنزيل|مقدرتش أحمّل|URLError|urlopen error|getaddrinfo|Name or service not known|timed out",
     "مشكلة في الاتصال بالإنترنت أو تنزيل الأداة",
     "البرنامج مقدرش يوصل لـ GitHub (تنزيل cloudflared) أو لـ Arena.",
     "اتأكد إن النت شغال. لو GitHub محجوب عندك، جرّب VPN أو غيّر DNS، وبعدين اضغط «إعداد» تاني."),
    (r"ما لقيتش متصفح|متصفح مدعوم",
     "مفيش متصفح مدعوم",
     "لازم Google Chrome أو Brave أو Microsoft Edge متثبت.",
     "ثبّت Chrome أو Brave أو Edge، وبعدين اضغط «إعداد»."),
    (r"الإضافة مش متصلة|extension_seen",
     "الإضافة مش متصلة بالبرنامج",
     "الإضافة مش متحمّلة في نفس المتصفح اللي اتفتح، أو Arena لسه مااتفتحش.",
     "في المتصفح اللي اتفتح: Developer mode ← Load unpacked ← مجلد extension. وافتح Arena من تاني."),
    (r"العنوان العام مش جاهز|tunnel_error|cloudflared وقف|لسه مش جاهز بعد دقيقة",
     "العنوان العام (النفق) مش جاهز",
     "أداة cloudflared مقدرتش تفتح الاتصال بالإنترنت.",
     "اتأكد من النت، واقرأ data\\logs\\tunnel.log. لو الملف فيه أخطاء، ابعته في التقرير."),
    (r"البرنامج ما اشتغلش|البرنامج مش شغال",
     "برنامج PC Bridge ما اشتغلش",
     "الخادم المحلي مبيردش، غالباً بيقفل بسبب خطأ.",
     "اقرأ سطور [bridge] في الكونسول (آخر حاجة اتطبعت)، ولو فيها خطأ ابعته في التقرير."),
    (r"Traceback \(most recent call last\)",
     "خطأ برمجي غير متوقع",
     "البرنامج وقع في خطأ مش متوقعه. التفاصيل تحت.",
     "اضغط «نسخ ذكي» وابعت التقرير كامل."),
]


def classify(text: str) -> list[dict]:
    """Find known problems in a block of console text."""
    issues: list[dict] = []
    seen: set[str] = set()
    for pattern, title, meaning, fix in RULES:
        m = re.search(pattern, text, flags=re.IGNORECASE)
        if m and title not in seen:
            seen.add(title)
            issues.append({"title": title, "meaning": meaning, "fix": fix, "match": m.group(0)[:120]})
    return issues


def env_summary(extra: dict | None = None) -> dict:
    info = {
        "نظام التشغيل": platform.platform(),
        "Python": sys.version.split()[0],
        "مجلد البرنامج": str(HERE),
        "داخل OneDrive": "نعم" if "onedrive" in str(HERE).lower() else "لا",
    }
    try:
        from browsers import WinEnv  # noqa: F401
        import launcher
        from browsers import pick_browser
        b = pick_browser(launcher.make_env())
        info["المتصفح المستخدم"] = f"{b.name} ({'الافتراضي' if b.is_default else 'احتياطي'})" if b else "مفيش"
    except Exception as exc:  # diagnostics must never fail
        info["المتصفح المستخدم"] = f"تعذّر الفحص: {type(exc).__name__}"
    info["cloudflared"] = "موجود" if (HERE / "bin" / "cloudflared.exe").exists() else "مش موجود"
    if extra:
        info.update(extra)
    return info


def build_report(lines: list[dict], extra_env: dict | None = None) -> tuple[str, list[dict]]:
    """Returns (markdown text to copy, issues found). lines = console lines with a 'text' key."""
    text_all = "\n".join(l["text"] for l in lines)
    recent = lines[-80:]
    issues = classify("\n".join(l["text"] for l in lines[-400:]))
    errors = [l["text"] for l in lines if l.get("level") == "error"][-15:]
    env = env_summary(extra_env)

    out = ["# تقرير مشكلة PC Bridge", ""]
    out.append("## البيئة")
    for k, v in env.items():
        out.append(f"- {k}: {v}")
    out.append("")
    out.append("## المشاكل اللي اتعرفت عليها")
    if issues:
        for i, it in enumerate(issues, 1):
            out.append(f"{i}. **{it['title']}**")
            out.append(f"   - المعنى: {it['meaning']}")
            out.append(f"   - الحل المقترح: {it['fix']}")
    else:
        out.append("- مفيش مشكلة معروفة اتعرفت. ابعت آخر السطور تحت عشان نشوفها.")
    out.append("")
    if errors:
        out.append("## آخر أخطاء في الكونسول")
        out += [f"- `{e[:300]}`" for e in errors]
        out.append("")
    out.append("## آخر سطور من الكونسول")
    out.append("```")
    out += [f"[{l.get('src', 'app')}] {l['text']}" for l in recent]
    out.append("```")
    out.append("")
    out.append("> اكتب فوق التقرير ده إيه اللي كنت بتعمله لما المشكلة ظهرت، وابعته.")
    return "\n".join(out), issues


# ----- diagnostics (the "فحص النظام" button) ------------------------------------
def run_checks(add: Callable[[str, str], None]) -> None:
    """Runs quick checks and reports each one through add(text, level)."""
    add(f"Python {sys.version.split()[0]} على {platform.system()} {platform.release()}", "info")

    if "onedrive" in str(HERE).lower():
        add("المجلد جوه OneDrive. ده ممكن يسبب مشاكل: انقله لـ C:\\PCBridge", "warn")
    else:
        add("المجلد مش جوه OneDrive ✔", "ok")

    try:
        BIN = HERE / "bin"
        BIN.mkdir(parents=True, exist_ok=True)
        probe = BIN / ".diag-probe"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        add("أقدر أكتب في مجلد البرنامج ✔", "ok")
    except OSError as exc:
        add(f"مش قادر أكتب في مجلد البرنامج: {exc}. انقله لـ C:\\PCBridge", "error")

    try:
        import launcher
        from browsers import pick_browser
        b = pick_browser(launcher.make_env())
        if b is None:
            add("ما لقيتش متصفح مدعوم (Chrome أو Brave أو Edge)", "error")
        else:
            add(f"المتصفح: {b.name} — {b.reason}", "ok" if b.is_default else "warn")
    except Exception as exc:
        add(f"فحص المتصفح مش متاح على الجهاز ده ({type(exc).__name__}). ده طبيعي خارج ويندوز", "warn")

    add("cloudflared موجود ✔" if (HERE / "bin" / "cloudflared.exe").exists()
        else "cloudflared مش موجود. اضغط «إعداد» عشان يتنزّل", "ok" if (HERE / "bin" / "cloudflared.exe").exists() else "warn")

    ext = HERE / "extension" / "manifest.json"
    add("إضافة المتصفح موجودة ✔" if ext.exists() else "ملفات الإضافة ناقصة (مجلد extension)",
        "ok" if ext.exists() else "error")

    try:
        import launcher
        st = launcher.bridge_status()
        if st is None:
            add("PC Bridge مش شغال دلوقتي (ده طبيعي لو لسه ماشغّلتوش)", "info")
        else:
            add(f"PC Bridge شغال ✔ — الإضافة: {'متصلة' if st.get('extension_seen_s_ago') is not None else 'مش متصلة'}",
                "ok" if st.get("extension_seen_s_ago") is not None else "warn")
    except Exception as exc:
        add(f"تعذّر الاتصال بـ PC Bridge: {exc}", "warn")

    try:
        from launcher import _verified_ssl_context, _tls_verification_error
        tls_context = _verified_ssl_context()
    except Exception:
        tls_context, _tls_verification_error = None, lambda _exc: False
    for name, url in (("GitHub", "https://github.com"), ("Arena", "https://arena.ai/agent")):
        try:
            with urllib.request.urlopen(url, timeout=8, context=tls_context) as r:
                add(f"الاتصال بـ {name} شغال ✔ (HTTP {r.status})", "ok")
        except urllib.error.HTTPError as exc:
            add(f"الاتصال بـ {name} شغال ✔ (HTTP {exc.code})", "ok")
        except Exception as exc:
            if _tls_verification_error(exc):
                add(f"شهادة HTTPS لـ {name} غير موثوقة: {exc}. تم تفعيل fallback آمن باستخدام شهادات Windows عند التنزيل.", "warn")
            else:
                add(f"مقدرش أوصل لـ {name}: {type(exc).__name__}. اتأكد من النت", "warn")
    add("الفحص خلص.", "info")
