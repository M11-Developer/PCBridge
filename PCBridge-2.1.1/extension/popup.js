// Toolbar popup: shows the three connection states and the main buttons.
const $ = (id) => document.getElementById(id);
const ask = (type) => new Promise((resolve) => {
  try {
    chrome.runtime.sendMessage({ type }, (res) => resolve(res || { ok: false, data: {} }));
  } catch (e) {
    resolve({ ok: false, data: {} });
  }
});
const say = (text, kind) => { $("msg").textContent = text; $("msg").style.color = kind === "bad" ? "#ff8a8a" : kind === "good" ? "#7be39a" : "#c9ccd4"; };
const chip = (id, state, text) => { const el = $(id); el.className = "chip " + state; el.lastElementChild.textContent = text; };

async function refresh() {
  const res = await ask("info");
  const info = res.data || {};
  if (!res.ok) {
    chip("c-bridge", "bad", "البرنامج: مش شغال. افتح PC Bridge من سطح المكتب");
    chip("c-ext", "warn", "الإضافة: مستنية البرنامج");
    chip("c-tunnel", "warn", "الاتصال بالإنترنت: —");
    return;
  }
  chip("c-bridge", info.killed ? "warn" : "ok", info.killed ? "البرنامج: موقوف (اضغط تشغيل)" : "البرنامج: شغال ✔");
  chip("c-ext", info.extension_seen_s_ago != null ? "ok" : "warn",
       info.extension_seen_s_ago != null ? "الإضافة: متصلة بالبرنامج ✔" : "الإضافة: مش متصلة لسه");
  if (info.tunnel_error) chip("c-tunnel", "bad", "الاتصال بالإنترنت: " + info.tunnel_error);
  else chip("c-tunnel", info.public_url ? "ok" : "warn", info.public_url ? "الاتصال بالإنترنت: جاهز ✔" : "الاتصال بالإنترنت: بيتجهز…");
}

$("open").addEventListener("click", () => chrome.tabs.create({ url: "https://arena.ai/agent" }));
$("send").addEventListener("click", async () => {
  say("افتح شات Agent في Arena: الإعداد بيتبعت لوحده. لو مبعتش، اضغط «إرسال» داخل الصفحة.", "");
  chrome.tabs.create({ url: "https://arena.ai/agent" });
});
$("copy").addEventListener("click", async () => {
  const res = await ask("info");
  if (!res.ok || !(res.data || {}).bootstrap) return say("الإعداد مش جاهز. اتأكد إن PC Bridge شغال", "bad");
  await navigator.clipboard.writeText(res.data.bootstrap);
  say("اتنسخ الإعداد. الصقه في الشات", "good");
});
$("resume").addEventListener("click", async () => {
  const res = await ask("resume");
  say(res.ok ? "اتشغّل من تاني ✔" : "مش قادر أشغّله. افتح PC Bridge", res.ok ? "good" : "bad");
  refresh();
});
$("kill").addEventListener("click", async () => {
  const res = await ask("kill");
  say(res.ok ? "Arena اتوقف عن الجهاز ✔" : "مش قادر أوقفه. افتح PC Bridge واضغط إيقاف", res.ok ? "good" : "bad");
  refresh();
});

refresh();
setInterval(refresh, 3000);
