"""PC Bridge Console: the one window of PC Bridge. Start it with PCBridge.bat.

From this window you can run Setup / Start / Stop, run the system check, run any .py or .bat
file in the PCBridge folder, and see every message and error in one console.
"نسخ ذكي" copies a report (environment, the problems found, the fix, the last lines) that can
be pasted into a chat so the problem can be solved.
"""
from __future__ import annotations

import argparse
import base64
import io
import json
import os
import re
import socket
import subprocess
import sys
import threading
import time
import traceback
from pathlib import Path

HERE = Path(os.environ.get("PCBRIDGE_HOME") or (Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent))
sys.path.insert(0, str(HERE))

import console_core as core  # noqa: E402
from rtl import shape as ar  # noqa: E402

ASSETS = HERE / "assets"
CRASH_LOG = HERE / "data" / "logs" / "crash.log"
MAX_VISIBLE = 2000
# One window at a time: the open window holds this local port. A second launch hands its request
# over through data/logs/inbox.txt and exits, so no extra console or window appears.
LOCK_PORT = 47891
INBOX = HERE / "data" / "logs" / "inbox.txt"
ACTIONS_ALLOWED = ("setup", "start", "stop")

THEME = {
    "bg": "#16171b", "panel": "#202127", "panel2": "#2b2d36", "log": "#0f1013",
    "text": "#ece9e4", "muted": "#8a8f9a", "error": "#ff6b6b", "warn": "#ffbd59",
    "ok": "#6fd98a", "info": "#8fbcff", "src": "#c3a0ff", "accent": "#d9a441", "line": "#3a3d48",
}
FONT = ("Tahoma", 10)
FONT_B = ("Tahoma", 10, "bold")
FONT_TITLE = ("Tahoma", 16, "bold")
FILTERS = [("all", "الكل"), ("errors", "أخطاء بس"), ("warn", "تحذيرات وأخطاء"),
           ("bridge", "سطور البريدج"), ("mine", "ملاحظاتي"), ("check", "فحص النظام")]
LEVEL_MARK = {"error": "✖", "warn": "⚠", "ok": "✔", "info": "•"}


def _write_crash(text: str) -> None:
    try:
        CRASH_LOG.parent.mkdir(parents=True, exist_ok=True)
        with CRASH_LOG.open("a", encoding="utf-8") as fh:
            fh.write(f"\n--- {time.strftime('%Y-%m-%d %H:%M:%S')} ---\n{text}\n")
    except OSError:
        pass


def open_path(path: Path) -> str:
    try:
        if os.name == "nt":
            os.startfile(str(path))  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(path)])
        else:
            subprocess.Popen(["xdg-open", str(path)])
        return ""
    except Exception as exc:  # the window must not die because a folder could not open
        return f"ما قدرتش أفتح {path}: {exc}"


def projects_root() -> Path:
    try:
        cfg = json.loads((HERE / "config.json").read_text(encoding="utf-8"))
        return Path(os.path.expanduser(str(cfg.get("projects_root", "~/ArenaProjects"))))
    except (OSError, ValueError):
        return Path(os.path.expanduser("~/ArenaProjects"))


def _lines_of(text: str) -> list[str]:
    return text.splitlines() or [""]


import tkinter as tk  # noqa: E402  (after the path setup above)
from tkinter import ttk, messagebox  # noqa: E402


class SmartCopy(tk.Toplevel):
    """The 'نسخ ذكي' window: a report to paste into the chat, plus a box for what you were doing."""

    def __init__(self, app: "App") -> None:
        super().__init__(app)
        self.app = app
        self.report = ""
        self.title("نسخ ذكي — تقرير المشكلة")
        self.configure(bg=THEME["bg"])
        self.geometry("880x660")
        self.transient(app)

        tk.Label(self, text=ar("نسخ ذكي: بيجمع الأخطاء والحل المقترح والبيئة في تقرير واحد."),
                 font=FONT_B, fg=THEME["text"], bg=THEME["bg"], anchor="e").pack(fill="x", padx=14, pady=(12, 0))
        tk.Label(self, text=ar("اكتب تحت كمان إيه كنت بتعمله وقت المشكلة (اختياري) — ده بيخلي الحل أدق."),
                 font=FONT, fg=THEME["muted"], bg=THEME["bg"], anchor="e").pack(fill="x", padx=14, pady=(2, 6))
        self.note = tk.Text(self, height=3, font=FONT, bg=THEME["panel2"], fg=THEME["text"],
                            insertbackground=THEME["text"], relief="flat", padx=8, pady=6)
        self.note.pack(fill="x", padx=14)
        self.note.bind("<KeyRelease>", lambda e: self.refresh())

        tk.Label(self, text=ar("المشاكل اللي اتعرفت عليها"), font=FONT_B, fg=THEME["warn"],
                 bg=THEME["bg"], anchor="e").pack(fill="x", padx=14, pady=(10, 2))
        self.issues_box = self._readonly_box(self, height=8)
        self.issues_box.pack(fill="x", padx=14)

        tk.Label(self, text=ar("نص التقرير (هو اللي هيتنسخ)"), font=FONT_B, fg=THEME["info"],
                 bg=THEME["bg"], anchor="e").pack(fill="x", padx=14, pady=(10, 2))
        box = tk.Frame(self, bg=THEME["bg"])
        box.pack(fill="both", expand=True, padx=14)
        self.report_box = self._readonly_box(box, height=14)
        sb = tk.Scrollbar(box, command=self.report_box.yview)
        self.report_box.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.report_box.pack(side="left", fill="both", expand=True)

        bottom = tk.Frame(self, bg=THEME["bg"])
        bottom.pack(fill="x", padx=14, pady=10)
        self.status = tk.Label(bottom, text="", font=FONT, fg=THEME["ok"], bg=THEME["bg"])
        self.status.pack(side="left")
        _button(bottom, "قفل", self.destroy).pack(side="right", padx=4)
        _button(bottom, "احفظه كملف", self.save).pack(side="right", padx=4)
        _button(bottom, "انسخ التقرير", self.copy, primary=True).pack(side="right", padx=4)

        self.refresh()
        self.note.focus_set()

    def _readonly_box(self, parent, height: int) -> tk.Text:
        return tk.Text(parent, height=height, font=FONT, bg=THEME["log"], fg=THEME["text"], relief="flat",
                       padx=8, pady=6, wrap="word", state="disabled")

    def _fill(self, box: tk.Text, lines: list[str]) -> None:
        box.configure(state="normal")
        box.delete("1.0", "end")
        box.insert("end", "\n".join(ar(l) for l in lines))
        box.configure(state="disabled")

    def refresh(self) -> None:
        note = self.note.get("1.0", "end").strip()
        self.report, issues = core.build_smart_report(self.app.console, note)
        issue_lines: list[str] = []
        for i, it in enumerate(issues, 1):
            issue_lines += [f"{i}. {it['title']}", f"    المعنى: {it['meaning']}", f"    الحل: {it['fix']}", ""]
        if not issue_lines:
            issue_lines = ["مفيش مشكلة معروفة لسه. لو فيه مشكلة، اعمل نسخ ذكي بعد ما تحصل، أو اكتب الخطأ في الملاحظات."]
        self._fill(self.issues_box, issue_lines)
        self._fill(self.report_box, _lines_of(self.report))

    def copy(self) -> None:
        self.app.clipboard_clear()
        self.app.clipboard_append(self.report)
        self.app.update()  # keeps the clipboard after this window closes
        self.status.configure(text=ar("اتنسخ ✔ — ألصقه في محادثة Arena وابعته"), fg=THEME["ok"])

    def save(self) -> None:
        path = core.save_report(self.report)
        self.status.configure(text=ar(f"اتحفظ في: {path}"), fg=THEME["ok"])
        self.app.console.add(f"التقرير اتحفظ في {path}", "app", "info")



class FeatureGallery(tk.Toplevel):
    """Visual module launcher: ten illustrated cards for the most-used product areas."""
    FEATURES = [
        ("01-desktop-control.jpg", "التحكم في سطح المكتب", "لقطة للشاشة، ثم انقر أو اكتب بعد مراجعة الهدف.", "screen"),
        ("02-live-observer.jpg", "مراقبة التغييرات", "انتظر التغيّر المرئي واحصل على إطار حديث عند الطلب.", "watch"),
        ("03-mcp-network.jpg", "خادم MCP المحلي", "اعرض إعداد MCP لإضافته إلى عميل مساعد متوافق.", "mcp"),
        ("04-ai-assistants.jpg", "مساعدات متعددة", "كل عميل MCP محلي متوافق يمكنه استخدام الأدوات نفسها.", "mcp"),
        ("05-privacy-shield.jpg", "الأمان والخصوصية", "راجع حدود الوصول وسياسة الصدفة قبل التوصيل.", "config"),
        ("06-project-files.jpg", "ملفات المشاريع", "افتح مساحة العمل الافتراضية للمشاريع.", "projects"),
        ("07-jobs-console.jpg", "المهام والكونسول", "اعرض حالة العملية الحالية وسجلها.", "jobs"),
        ("08-system-health.jpg", "تشخيص النظام", "افحص الاتصال والبيئة والإعدادات الأساسية.", "diagnose"),
        ("09-audit-history.jpg", "سجل النشاط", "افتح سجل التدقيق المحلي لمراجعة استدعاءات الأدوات.", "audit"),
        ("10-setup-connection.jpg", "إعداد الاتصال", "ابدأ إعداد Arena والمتصفح والنفق.", "setup"),
    ]

    def __init__(self, app: "App") -> None:
        super().__init__(app)
        self.app = app
        self.title(ar("مركز المزايا — PC Bridge"))
        self.configure(bg=THEME["bg"])
        self.geometry("820x720")
        self.minsize(650, 560)
        tk.Label(self, text=ar("مركز المزايا"), font=FONT_TITLE, bg=THEME["bg"],
                 fg=THEME["text"], anchor="e").pack(fill="x", padx=18, pady=(14, 2))
        tk.Label(self, text=ar("عشر أدوات مرئية للوصول السريع إلى ميزات PC Bridge"),
                 font=FONT, bg=THEME["bg"], fg=THEME["muted"], anchor="e").pack(fill="x", padx=18, pady=(0, 10))
        shell = tk.Frame(self, bg=THEME["bg"])
        shell.pack(fill="both", expand=True, padx=12, pady=(0, 14))
        canvas = tk.Canvas(shell, bg=THEME["bg"], highlightthickness=0)
        bar = tk.Scrollbar(shell, command=canvas.yview)
        canvas.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)
        inner = tk.Frame(canvas, bg=THEME["bg"])
        window_id = canvas.create_window((0, 0), window=inner, anchor="nw")
        inner.bind("<Configure>", lambda _e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind("<Configure>", lambda e: canvas.itemconfigure(window_id, width=e.width))
        self._images = []
        for i, (asset, title, desc, action) in enumerate(self.FEATURES):
            card = tk.Frame(inner, bg=THEME["panel"], highlightbackground=THEME["line"], highlightthickness=1)
            card.grid(row=i // 2, column=i % 2, sticky="nsew", padx=7, pady=7)
            inner.grid_columnconfigure(i % 2, weight=1, uniform="card")
            try:
                from PIL import Image, ImageTk
                picture = Image.open(ASSETS / "menus" / asset).convert("RGB")
                picture.thumbnail((320, 150), Image.Resampling.LANCZOS)
                photo = ImageTk.PhotoImage(picture)
                self._images.append(photo)
                tk.Label(card, image=photo, bg=THEME["panel"], bd=0).pack(fill="x", padx=8, pady=(8, 4))
            except Exception:
                tk.Label(card, text="PC BRIDGE", font=FONT_B, bg=THEME["panel2"], fg=THEME["accent"],
                         height=5).pack(fill="x", padx=8, pady=(8, 4))
            tk.Label(card, text=ar(title), font=FONT_B, bg=THEME["panel"], fg=THEME["text"],
                     anchor="e").pack(fill="x", padx=10, pady=(2, 0))
            tk.Label(card, text=ar(desc), font=FONT, bg=THEME["panel"], fg=THEME["muted"],
                     anchor="e", justify="right", wraplength=330).pack(fill="x", padx=10, pady=(2, 5))
            _button(card, "فتح الميزة", lambda key=action: self.launch(key), primary=True).pack(
                anchor="e", padx=9, pady=(0, 9))

    def launch(self, key: str) -> None:
        app = self.app
        if key in ("screen", "watch"):
            app.screen_preview(wait_for_change=(key == "watch"))
        elif key == "mcp":
            path = HERE / "mcp-client-config.example.json"
            if path.exists(): open_path(path)
            app.console.add("افتح README.md لخطوات ربط عميل MCP؛ يجب أن يدعم العميل MCP محليًا.", "app", "info")
        elif key == "config":
            open_path(HERE / "config.json")
        elif key == "projects":
            app.open_projects()
        elif key == "jobs":
            app.console.add(f"حالة العملية: {app.runner.status()}", "app", "info")
        elif key == "diagnose":
            app.diagnose()
        elif key == "audit":
            path = HERE / "data" / "logs" / "audit.jsonl"
            if path.exists(): open_path(path)
            else: app.console.add("لا يوجد سجل تدقيق بعد؛ سيظهر بعد أول استدعاء أداة.", "app", "info")
        elif key == "setup":
            app.action("setup")


def _button(parent, label: str, command, primary: bool = False) -> tk.Button:
    return tk.Button(parent, text=ar(label), command=command, font=FONT_B,
                     bg=THEME["accent"] if primary else THEME["panel2"],
                     fg="#15161a" if primary else THEME["text"],
                     activebackground=THEME["line"], activeforeground=THEME["text"],
                     relief="flat", bd=0, padx=12, pady=6, cursor="hand2")


class App(tk.Tk):
    def __init__(self, lock: socket.socket | None = None) -> None:
        super().__init__()
        self.lock_sock = lock
        self.title("PC Bridge")
        self.configure(bg=THEME["bg"])
        self.geometry("1140x740")
        self.minsize(900, 560)

        self.console = core.Console()
        self.runner = core.Runner(self.console)
        self.stop_event = threading.Event()
        self.bridge: dict = {}
        self.bridge_lock = threading.Lock()
        self.bridge_checked = False
        self.visible: list[dict] = []
        self.seen = 0
        self.view_key: tuple | None = None
        self.checking = False
        self.file_list: list[str] = []
        self.last_status = ""
        self.autoscroll = tk.BooleanVar(value=True)
        self.filter_key = "all"
        self.search_var = tk.StringVar()
        self.note_var = tk.StringVar()
        self.file_var = tk.StringVar()
        self.logo = None
        self._set_icon()
        self._build()
        self._bind_keys()

        self.console.add("PC Bridge — كل الرسايل والأخطاء بتظهر هنا.", "app", "info")
        self.console.add("من فوق: إعداد / تشغيل / إيقاف / فحص النظام، أو شغّل أي ملف .py أو .bat جوه المجلد.", "app", "info")
        self.console.add("قفل النافذة مش بيوقف البرنامج. لو عايز توقفه اضغط «إيقاف».", "app", "info")
        threading.Thread(target=core.bridge_log_follow, args=(self.console, self.stop_event), daemon=True).start()
        threading.Thread(target=self._poll_bridge, daemon=True).start()
        self.diagnose()
        self.after(300, self._tick)
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    # ----- setup -----------------------------------------------------------
    def _set_icon(self) -> None:
        try:
            if os.name == "nt" and (ASSETS / "icon.ico").exists():
                self.iconbitmap(str(ASSETS / "icon.ico"))
        except tk.TclError:
            pass
        try:
            img = tk.PhotoImage(file=str(ASSETS / "icon.png"))
            self.iconphoto(True, img)
            self._icon_img = img
            self.logo = img.subsample(16, 16)  # 512px -> 32px for the header
        except tk.TclError:
            self.logo = None

    def _build(self) -> None:
        bg, panel = THEME["bg"], THEME["panel"]

        head = tk.Frame(self, bg=panel)
        head.pack(fill="x")
        if self.logo is not None:
            tk.Label(head, image=self.logo, bg=panel).pack(side="left", padx=(14, 8), pady=8)
        title = tk.Frame(head, bg=panel)
        title.pack(side="left", pady=6)
        tk.Label(title, text="PC Bridge", font=FONT_TITLE, fg=THEME["text"], bg=panel).pack(anchor="w")
        tk.Label(title, text=ar("كونسول التشغيل — كل حاجة في مكان واحد"), font=FONT,
                 fg=THEME["muted"], bg=panel).pack(anchor="w")
        self.chip_bridge = tk.Label(head, text="", font=FONT_B, bg=panel, fg=THEME["muted"], padx=10)
        self.chip_ext = tk.Label(head, text="", font=FONT_B, bg=panel, fg=THEME["muted"], padx=10)
        self.chip_tunnel = tk.Label(head, text="", font=FONT_B, bg=panel, fg=THEME["muted"], padx=10)
        for chip in (self.chip_tunnel, self.chip_ext, self.chip_bridge):
            chip.pack(side="right", padx=(0, 6), pady=14)

        toolbar = tk.Frame(self, bg=bg)
        toolbar.pack(fill="x", padx=12, pady=(10, 4))
        _button(toolbar, "إعداد", lambda: self.action("setup")).pack(side="right", padx=3)
        _button(toolbar, "تشغيل", lambda: self.action("start"), primary=True).pack(side="right", padx=3)
        _button(toolbar, "إيقاف", lambda: self.action("stop")).pack(side="right", padx=3)
        _button(toolbar, "فحص النظام", self.diagnose).pack(side="right", padx=3)
        _button(toolbar, "إلغاء العملية", self.cancel).pack(side="right", padx=3)
        _button(toolbar, "نسخ ذكي (F6)", self.smart_copy, primary=True).pack(side="left", padx=3)
        _button(toolbar, "مركز المزايا", self.open_feature_gallery).pack(side="left", padx=3)

        files = tk.Frame(self, bg=bg)
        files.pack(fill="x", padx=12, pady=4)
        _button(files, "شغّل الملف", self.run_selected).pack(side="right", padx=3)
        self.file_box = ttk.Combobox(files, textvariable=self.file_var, state="readonly", width=34, font=FONT)
        self.file_box.pack(side="right", padx=3)
        self.refresh_files()
        tk.Label(files, text=ar("شغّل أي ملف:"), font=FONT, fg=THEME["muted"], bg=bg).pack(side="right", padx=(6, 2))

        self.filter_box = ttk.Combobox(files, state="readonly", width=16, font=FONT,
                                       values=[ar(label) for _, label in FILTERS])
        self.filter_box.current(0)
        self.filter_box.bind("<<ComboboxSelected>>", self._on_filter)
        self.filter_box.pack(side="left", padx=3)
        self.search_entry = tk.Entry(files, textvariable=self.search_var, font=FONT, width=22,
                                     bg=THEME["panel2"], fg=THEME["text"], insertbackground=THEME["text"],
                                     relief="flat")
        self.search_entry.pack(side="left", padx=3, ipady=3)
        tk.Label(files, text=ar("بحث:"), font=FONT, fg=THEME["muted"], bg=bg).pack(side="left", padx=(6, 2))
        tk.Checkbutton(files, text=ar("تتبع آخر سطر"), variable=self.autoscroll, font=FONT,
                       fg=THEME["muted"], bg=bg, selectcolor=THEME["panel2"], activebackground=bg,
                       activeforeground=THEME["text"]).pack(side="left", padx=8)

        body = tk.Frame(self, bg=bg)
        body.pack(fill="both", expand=True, padx=12, pady=4)
        self.text = tk.Text(body, wrap="word", font=FONT, bg=THEME["log"], fg=THEME["text"], relief="flat",
                            padx=12, pady=8, state="disabled", insertbackground=THEME["text"],
                            selectbackground="#3b4a66", spacing1=2, cursor="arrow")
        sb = tk.Scrollbar(body, command=self.text.yview)
        self.text.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.text.pack(side="left", fill="both", expand=True)
        for name in ("error", "warn", "ok", "info"):
            self.text.tag_configure(name, foreground=THEME[name])
        self.text.tag_configure("src", foreground=THEME["src"], font=FONT_B)
        self.text.tag_configure("time", foreground=THEME["muted"])
        self.menu = tk.Menu(self, tearoff=0, font=FONT)
        self.menu.add_command(label=ar("انسخ السطر ده"), command=self._copy_line)
        self.menu.add_command(label=ar("انسخ كل الأخطاء"), command=self.copy_errors)
        self.text.bind("<Button-3>", self._show_menu)

        note = tk.Frame(self, bg=bg)
        note.pack(fill="x", padx=12, pady=4)
        _button(note, "أضف ملاحظة", self.add_note).pack(side="right", padx=3)
        self.note_entry = tk.Entry(note, textvariable=self.note_var, font=FONT, bg=THEME["panel2"],
                                   fg=THEME["text"], insertbackground=THEME["text"], relief="flat")
        self.note_entry.pack(side="right", fill="x", expand=True, padx=3, ipady=5)
        self.note_entry.bind("<Return>", lambda e: self.add_note())
        tk.Label(note, text=ar("ملاحظتك:"), font=FONT, fg=THEME["muted"], bg=bg).pack(side="right", padx=(6, 2))

        foot = tk.Frame(self, bg=panel)
        foot.pack(fill="x", side="bottom")
        self.status_job = tk.Label(foot, text="", font=FONT, fg=THEME["text"], bg=panel, padx=12, pady=6)
        self.status_job.pack(side="left")
        self.status_counts = tk.Label(foot, text="", font=FONT, fg=THEME["muted"], bg=panel, padx=12)
        self.status_counts.pack(side="left")
        for label, cmd in (("امسح", self.clear), ("افتح مجلد البيانات", self.open_data),
                           ("مجلد المشاريع", self.open_projects), ("احفظ السجل", self.save_log),
                           ("نسخ الأخطاء", self.copy_errors), ("نسخ الكل", self.copy_all)):
            tk.Button(foot, text=ar(label), command=cmd, font=FONT, bg=panel, fg=THEME["text"],
                      activebackground=THEME["line"], activeforeground=THEME["text"], relief="flat",
                      bd=0, padx=10, pady=6, cursor="hand2").pack(side="right", padx=2)

    def open_feature_gallery(self) -> None:
        FeatureGallery(self)

    def screen_preview(self, wait_for_change: bool = False) -> None:
        """Capture now or wait briefly for a screen change, without blocking the main UI."""
        win = tk.Toplevel(self)
        win.title(ar("مراقبة الشاشة — PC Bridge"))
        win.configure(bg=THEME["bg"])
        win.geometry("1000x700")
        status = tk.Label(win, text="", bg=THEME["bg"], fg=THEME["muted"], font=FONT_B)
        status.pack(fill="x", padx=12, pady=8)
        image_label = tk.Label(win, bg=THEME["log"])
        image_label.pack(fill="both", expand=True, padx=12, pady=4)
        state = {"photo": None, "closed": False}
        def update_image(payload: dict | None, error: str = "") -> None:
            if state["closed"] or not win.winfo_exists(): return
            if error:
                status.configure(text=ar(error), fg=THEME["error"])
                return
            try:
                from PIL import Image, ImageTk
                raw = base64.b64decode(payload["image_base64"])
                pic = Image.open(io.BytesIO(raw)).convert("RGB")
                pic.thumbnail((960, 590), Image.Resampling.LANCZOS)
                state["photo"] = ImageTk.PhotoImage(pic)
                image_label.configure(image=state["photo"])
                label = "اتغيرت الشاشة" if payload.get("changed") else "لقطة الشاشة الحالية"
                status.configure(text=ar(f"{label} — {payload.get('screen', [])}"), fg=THEME["ok"])
            except Exception as exc:
                status.configure(text=ar(f"تعذر عرض اللقطة: {exc}"), fg=THEME["error"])
        def capture() -> None:
            status.configure(text=ar("بجهز لقطة الشاشة…" if not wait_for_change else "بستنى تغيّر الشاشة (حتى 8 ثوانٍ)…"),
                             fg=THEME["warn"])
            def work() -> None:
                try:
                    import desktop
                    data = desktop.watch_changes(wait_ms=8000, interval_ms=400) if wait_for_change else desktop.screenshot()
                    win.after(0, lambda: update_image(data))
                except Exception as exc:
                    win.after(0, lambda err=str(exc): update_image(None, err))
            threading.Thread(target=work, daemon=True).start()
        _button(win, "تحديث اللقطة", capture, primary=True).pack(anchor="e", padx=14, pady=6)
        win.protocol("WM_DELETE_WINDOW", lambda: (state.update(closed=True), win.destroy()))
        capture()

    def _bind_keys(self) -> None:
        self.bind("<F5>", lambda e: self.diagnose())
        self.bind("<F6>", lambda e: self.smart_copy())
        self.bind("<Control-l>", lambda e: self.clear())
        self.bind("<Control-f>", lambda e: self.search_entry.focus_set())

    # ----- console rendering ----------------------------------------------
    def _match(self, l: dict) -> bool:
        key = self.filter_key
        if key == "errors" and l["level"] != "error":
            return False
        if key == "warn" and l["level"] not in ("error", "warn"):
            return False
        if key == "bridge" and l["src"] != "bridge":
            return False
        if key == "mine" and l["src"] != "ملاحظتي":
            return False
        if key == "check" and l["src"] != "فحص":
            return False
        q = self.search_var.get().strip().lower()
        return not q or q in l["text"].lower()

    def _insert(self, l: dict) -> None:
        self.text.insert("end", f"{l['t']}  ", ("time",))
        self.text.insert("end", f"[{ar(l['src'])}] ", ("src",))
        msg = l["text"]
        mark = LEVEL_MARK.get(l["level"], "•")
        if msg[:1] in ("✔", "✖", "⚠", "•", "▶", "⏹"):  # the line already has its own marker
            mark = ""
        self.text.insert("end", f"{mark} {ar(msg)}\n" if mark else f"{ar(msg)}\n", (l["level"],))
        self.visible.append(l)

    def _render_all(self) -> None:
        snapshot = self.console.snapshot()
        self.seen = snapshot[-1]["i"] if snapshot else 0
        shown = [l for l in snapshot if self._match(l)][-MAX_VISIBLE:]
        self.text.configure(state="normal")
        self.text.delete("1.0", "end")
        self.visible = []
        for l in shown:
            self._insert(l)
        self.text.configure(state="disabled")
        if self.autoscroll.get():
            self.text.see("end")

    def _append(self, new: list[dict]) -> None:
        shown = [l for l in new if self._match(l)]
        if not shown:
            return
        self.text.configure(state="normal")
        for l in shown:
            self._insert(l)
        extra = len(self.visible) - MAX_VISIBLE
        if extra > 0:
            self.text.delete("1.0", f"{extra + 1}.0")
            del self.visible[:extra]
        self.text.configure(state="disabled")
        if self.autoscroll.get():
            self.text.see("end")

    def _tick(self) -> None:
        try:
            key = (self.filter_key, self.search_var.get().strip().lower())
            if key != self.view_key:
                self.view_key = key
                self._render_all()
            else:
                new = self.console.since(self.seen)
                if new:
                    self.seen = new[-1]["i"]
                    self._append(new)
            self._refresh_status()
            self._check_inbox()
            if self.file_list != core.list_runnable():
                self.refresh_files()
        except Exception:  # never let the refresh loop die
            self.console.add(traceback.format_exc(), "app", "error")
        finally:
            self.after(400, self._tick)

    def _refresh_status(self) -> None:
        job = ar(self.runner.status())
        counts = self.console.snapshot()
        errors = sum(1 for l in counts if l["level"] == "error")
        warns = sum(1 for l in counts if l["level"] == "warn")
        self.status_counts.configure(text=ar(f"أخطاء: {errors}   تحذيرات: {warns}"),
                                     fg=THEME["error"] if errors else THEME["muted"])
        if job != self.last_status:
            self.last_status = job
            self.status_job.configure(text=job, fg=THEME["accent"] if self.runner.busy() else THEME["text"])
        with self.bridge_lock:
            st = dict(self.bridge)
        self._refresh_chips(st)

    def _refresh_chips(self, st: dict) -> None:
        if not self.bridge_checked:
            self.chip_bridge.configure(text=ar("البريدج: بيتفحص…"), fg=THEME["muted"])
            self.chip_ext.configure(text=ar("الإضافة: …"), fg=THEME["muted"])
            self.chip_tunnel.configure(text=ar("النفق: …"), fg=THEME["muted"])
            return
        if not st.get("online"):
            self.chip_bridge.configure(text=ar("● البريدج: مش شغال"), fg=THEME["muted"])
            self.chip_ext.configure(text=ar("● الإضافة: —"), fg=THEME["muted"])
            self.chip_tunnel.configure(text=ar("● النفق: —"), fg=THEME["muted"])
            return
        if st.get("killed"):
            self.chip_bridge.configure(text=ar("● البريدج: متوقف"), fg=THEME["warn"])
        else:
            self.chip_bridge.configure(text=ar("● البريدج: شغال"), fg=THEME["ok"])
        self.chip_ext.configure(text=ar("● الإضافة: متصلة" if st.get("extension") else "● الإضافة: مش متصلة"),
                                fg=THEME["ok"] if st.get("extension") else THEME["warn"])
        if st.get("tunnel"):
            self.chip_tunnel.configure(text=ar("● النفق: جاهز"), fg=THEME["ok"])
        elif st.get("tunnel_error"):
            self.chip_tunnel.configure(text=ar("● النفق: فيه مشكلة"), fg=THEME["error"])
        else:
            self.chip_tunnel.configure(text=ar("● النفق: مستني"), fg=THEME["warn"])

    def _poll_bridge(self) -> None:
        while not self.stop_event.is_set():
            st = core.bridge_state()
            with self.bridge_lock:
                self.bridge = st
                self.bridge_checked = True
            time.sleep(3)

    # ----- actions ---------------------------------------------------------
    def action(self, name: str) -> None:
        res = self.runner.run_action(name)
        if res not in ("started", "failed"):
            self.console.add(res, "app", "warn")

    def run_selected(self) -> None:
        rel = self.file_var.get().strip()
        if not rel:
            self.console.add("اختار ملف من القائمة الأول.", "app", "warn")
            return
        res = self.runner.run_file(rel)
        if res not in ("started", "failed"):
            self.console.add(res, "app", "warn")

    def cancel(self) -> None:
        self.runner.cancel()

    def diagnose(self) -> None:
        if self.checking:
            return
        self.checking = True

        def _run() -> None:
            try:
                self.console.add("▶ فحص النظام", "فحص", "info")
                core.run_checks_into(self.console)
            finally:
                self.checking = False

        threading.Thread(target=_run, daemon=True).start()

    def _check_inbox(self) -> None:
        """Requests sent by a second launch (for example setup.bat while the window is open)."""
        if not INBOX.exists():
            return
        try:
            request = INBOX.read_text(encoding="utf-8").strip()
            INBOX.unlink()
        except OSError:
            return
        if request in ACTIONS_ALLOWED:
            self.console.add(f"طلب من نافذة تانية: {request}", "app", "info")
            self.action(request)
        else:  # "focus": just bring this window to the front
            self.deiconify()
            self.lift()
            self.focus_force()

    def smart_copy(self) -> None:
        SmartCopy(self)

    def add_note(self) -> None:
        text = self.note_var.get().strip()
        if not text:
            return
        self.console.add(text[:500], "ملاحظتي", "info")
        self.note_var.set("")

    def refresh_files(self) -> None:
        self.file_list = core.list_runnable()
        self.file_box.configure(values=self.file_list)
        if self.file_var.get() not in self.file_list and self.file_list:
            self.file_var.set(self.file_list[0])

    def _on_filter(self, _event=None) -> None:
        self.filter_key = FILTERS[self.filter_box.current()][0]

    def clear(self) -> None:
        self.console.clear()
        self.view_key = None

    def copy_all(self) -> None:
        self._copy_text("\n".join(f"{l['t']} [{l['src']}] {l['text']}" for l in self.console.snapshot()),
                        "اتنسخ الكونسول كله")

    def copy_errors(self) -> None:
        errs = [l for l in self.console.snapshot() if l["level"] == "error"]
        if not errs:
            self.console.add("مفيش أخطاء دلوقتي.", "app", "ok")
            return
        self._copy_text("\n".join(f"{l['t']} [{l['src']}] {l['text']}" for l in errs), "اتنسخت الأخطاء")

    def _copy_text(self, text: str, msg: str) -> None:
        self.clipboard_clear()
        self.clipboard_append(text)
        self.update()
        self.console.add(f"✔ {msg}", "app", "ok")

    def _copy_line(self) -> None:
        if self._menu_line is not None and 0 < self._menu_line <= len(self.visible):
            l = self.visible[self._menu_line - 1]
            self._copy_text(l["text"], "اتنسخ السطر")

    def _show_menu(self, event) -> None:
        idx = self.text.index(f"@{event.x},{event.y}")
        self._menu_line = int(idx.split(".")[0])
        self.menu.tk_popup(event.x_root, event.y_root)

    _menu_line: int | None = None

    def save_log(self) -> None:
        core.DATA.mkdir(parents=True, exist_ok=True)
        path = core.DATA / f"saved-{time.strftime('%Y%m%d-%H%M%S')}.txt"
        path.write_text("\n".join(f"{l['t']} [{l['src']}] {l['text']}" for l in self.console.snapshot()) + "\n",
                        encoding="utf-8")
        self.console.add(f"اتحفظ السجل في {path}", "app", "ok")

    def open_data(self) -> None:
        err = open_path(HERE / "data")
        if err:
            self.console.add(err, "app", "error")

    def open_projects(self) -> None:
        root = projects_root()
        root.mkdir(parents=True, exist_ok=True)
        err = open_path(root)
        if err:
            self.console.add(err, "app", "error")

    # ----- errors & closing -----------------------------------------------
    def report_callback_exception(self, exc, val, tb) -> None:
        """Any error inside a button or the window lands in the console, in red, with its traceback."""
        text = "".join(traceback.format_exception(exc, val, tb))
        _write_crash(text)
        self.console.add(text.rstrip(), "app", "error")

    def _on_close(self) -> None:
        if self.runner.busy():
            if not messagebox.askyesno("عملية شغالة", "في عملية شغالة. تقفلها؟"):
                return
            self.runner.cancel()
        self.stop_event.set()
        self.destroy()


def acquire_lock() -> socket.socket | None:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind(("127.0.0.1", LOCK_PORT))
        sock.listen(1)
        return sock
    except OSError:
        sock.close()
        return None


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="PC Bridge window")
    ap.add_argument("action", nargs="?", default="", choices=("", *ACTIONS_ALLOWED))
    args = ap.parse_args(argv)

    lock = acquire_lock()
    if lock is None:  # the window is already open: pass the request to it
        INBOX.parent.mkdir(parents=True, exist_ok=True)
        INBOX.write_text(args.action or "focus", encoding="utf-8")
        return 0
    try:
        app = App(lock)
    except Exception:  # cannot even open the window: keep the reason in a file
        _write_crash(traceback.format_exc())
        return 1
    if args.action:
        app.after(1200, lambda: app.action(args.action))
    app.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
