"use strict";

/* ----- features grid ----- */
const FEATURES = [
  ["01-desktop-control.jpg", "التحكم في سطح المكتب", "لقطة للشاشة، ثم انقر أو اكتب بعد مراجعة الهدف."],
  ["02-live-observer.jpg", "مراقبة التغييرات", "انتظر التغيّر المرئي واحصل على إطار حديث عند الطلب."],
  ["03-mcp-network.jpg", "خادم MCP المحلي", "اعرض إعداد MCP لإضافته إلى عميل مساعد متوافق."],
  ["04-ai-assistants.jpg", "مساعدات متعددة", "كل عميل MCP محلي متوافق يمكنه استخدام الأدوات نفسها."],
  ["05-privacy-shield.jpg", "الأمان والخصوصية", "راجع حدود الوصول وسياسة الصدفة قبل التوصيل."],
  ["06-project-files.jpg", "ملفات المشاريع", "افتح مساحة العمل الافتراضية للمشاريع."],
  ["07-jobs-console.jpg", "المهام والكونسول", "اعرض حالة العملية الحالية وسجلها."],
  ["08-system-health.jpg", "تشخيص النظام", "افحص الاتصال والبيئة والإعدادات الأساسية."],
  ["09-audit-history.jpg", "سجل النشاط", "افتح سجل التدقيق المحلي لمراجعة استدعاءات الأدوات."],
  ["10-setup-connection.jpg", "إعداد الاتصال", "ابدأ إعداد Arena والمتصفح والنفق."],
];

const grid = document.getElementById("featuresGrid");
for (const [img, title, desc] of FEATURES) {
  const card = document.createElement("article");
  card.className = "card";
  card.innerHTML = `<img src="/assets/menus/${img}" alt="" loading="lazy">
    <div class="body"><h3>${title}</h3><p>${desc}</p></div>`;
  grid.appendChild(card);
}

/* ----- demo console ----- */
const log = document.getElementById("log");
const screenBody = document.getElementById("screenBody");
const cursor = document.getElementById("cursor");
const shot = document.getElementById("shot");

function stamp() {
  const d = new Date();
  return d.toTimeString().slice(0, 8);
}

function line(text, cls) {
  const span = document.createElement("span");
  span.className = cls || "t";
  span.textContent = text;
  log.appendChild(span);
  log.appendChild(document.createTextNode("\n"));
  log.scrollTop = log.scrollHeight;
}

function request(tool, args) {
  line(`[${stamp()}] → tools/call ${tool} ${JSON.stringify(args)}`, "req");
}

function response(obj, ok = true) {
  line(`[${stamp()}] ← ${JSON.stringify(obj, null, 0)}`, ok ? "res" : "err");
  log.scrollTop = log.scrollHeight;
}

let busy = false;
async function run(tool, args, result, ok = true, visual) {
  if (busy) return;
  busy = true;
  request(tool, args);
  if (visual) visual();
  await new Promise((r) => setTimeout(r, 420));
  response({ ok, result }, ok);
  busy = false;
}

const actions = {
  screenshot() {
    run("desktop_screenshot", {}, {
      screen: [1920, 1080], image: [1280, 720], mime: "image/jpeg", bytes: 48213,
    }, true, () => {
      shot.classList.add("show");
      setTimeout(() => shot.classList.remove("show"), 1600);
    });
  },
  move() {
    const x = 120 + Math.round(Math.random() * 700);
    const y = 90 + Math.round(Math.random() * 220);
    run("desktop_move", { x, y }, { moved_to: [x, y] }, true, () => {
      cursor.style.left = (x / 1920 * 100) + "%";
      cursor.style.top = (y / 1080 * 100) + "%";
    });
  },
  click() {
    run("desktop_click", { x: 640, y: 360, button: "left", double: false },
      { clicked: [640, 360], button: "left", double: false }, true, () => {
        cursor.style.transform = "scale(.82)";
        setTimeout(() => (cursor.style.transform = ""), 220);
      });
  },
  windows() {
    run("list_windows", {}, {
      windows: [
        { title: "مستكشف الملفات", handle: 4301 },
        { title: "PC Bridge Console", handle: 4302 },
        { title: "Notepad", handle: 4303 },
      ],
      foreground: "PC Bridge Console",
    });
  },
  open() {
    run("open_app", { target: "notepad" }, { started: "C:\\Windows\\notepad.exe" });
  },
  read() {
    run("read_file", { path: "demo/note.txt" }, {
      path: "C:\\Users\\user\\ArenaProjects\\demo\\note.txt",
      content: "مرحبا من PC Bridge — ده ملف تجريبي.",
      truncated: false,
    });
  },
  cmd() {
    run("run_command", { argv: ["python", "-c", "print('hi')"], timeout_s: 60 }, {
      argv: ["python", "-c", "print('hi')"], exit_code: 0, stdout: "hi\n", stderr: "",
    });
  },
  mcp() {
    run("tools/call", { name: "list_projects", arguments: {} }, {
      content: [{ type: "text", text: '{"projects_root":"C:\\\\Users\\\\user\\\\ArenaProjects","projects":[]}' }],
      structuredContent: { projects_root: "C:\\Users\\user\\ArenaProjects", projects: [] },
      isError: false,
    });
  },
};

document.querySelectorAll(".tool").forEach((btn) => {
  btn.addEventListener("click", () => actions[btn.dataset.act]());
});

document.getElementById("clearLog").addEventListener("click", () => {
  log.innerHTML = "";
  line("السجل اتمسح — جرّب أي أداة من تحت.", "t");
});

line("PC Bridge — محاكاة محلية. اضغط أي أداة من تحت عشان تشوف الطلب والرد.", "t");

/* ----- copy buttons ----- */
document.querySelectorAll(".copy").forEach((btn) => {
  btn.addEventListener("click", async () => {
    const el = document.getElementById(btn.dataset.copy);
    try {
      await navigator.clipboard.writeText(el.innerText);
      btn.textContent = "اتنسخ ✔";
    } catch (e) {
      btn.textContent = "انسخ يدويًا";
    }
    setTimeout(() => (btn.textContent = "انسخ"), 1600);
  });
});
