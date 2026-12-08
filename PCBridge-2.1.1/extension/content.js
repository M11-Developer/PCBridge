// Runs on arena.ai. Adds a small Arabic panel and, on a new Agent chat, sends the setup message once.
// A send only counts as done when the message box is really empty afterwards. Otherwise the text stays
// in the box and the panel says so (no false "sent" message).
(function () {
  const S = window.PCB_SELECTORS || {};
  const SENT_PREFIX = "pcb_sent:";
  let statusEl = null;

  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

  function isVisible(el) {
    if (!el || !el.getClientRects || el.getClientRects().length === 0) return false;
    const st = getComputedStyle(el);
    return st.visibility !== "hidden" && st.display !== "none";
  }

  // First VISIBLE element matching the list (in order), never our own panel.
  function pick(list) {
    for (const sel of list || []) {
      const hit = [...document.querySelectorAll(sel)].find((el) => !el.closest("#pcb-panel") && isVisible(el));
      if (hit) return hit;
    }
    return null;
  }

  function ask(type) {
    return new Promise((resolve) => {
      try {
        chrome.runtime.sendMessage({ type }, (res) => resolve(res || { ok: false, data: {} }));
      } catch (e) {
        resolve({ ok: false, data: {} });
      }
    });
  }

  function isAgentPage() {
    return location.pathname.startsWith("/agent");
  }

  function sentKey() {
    return SENT_PREFIX + location.pathname + location.search;
  }

  function textOf(el) {
    return el.value !== undefined && el.tagName !== "DIV" ? el.value : el.textContent;
  }

  function setComposerText(el, text) {
    el.focus();
    if (el.tagName === "TEXTAREA" || el.tagName === "INPUT") {
      const proto = el.tagName === "TEXTAREA" ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
      Object.getOwnPropertyDescriptor(proto, "value").set.call(el, text);
      el.dispatchEvent(new Event("input", { bubbles: true }));
      return;
    }
    // contenteditable (rich editors): insertText keeps the editor's own state in sync
    document.execCommand("selectAll", false, null);
    if (!document.execCommand("insertText", false, text)) {
      el.textContent = text;
      el.dispatchEvent(new InputEvent("input", { bubbles: true, data: text, inputType: "insertText" }));
    }
  }

  function composerIsEmpty(el) {
    const value = textOf(el);
    return !value || !value.trim();
  }

  // After clicking send, the box must empty. Waits up to ~6 seconds.
  async function confirmSent(composer, text) {
    const marker = text.trim().slice(0, 40);
    for (let i = 0; i < 12; i++) {
      await sleep(500);
      const el = pick(S.composer) || composer;
      const value = textOf(el) || "";
      if (!value.includes(marker)) return true;
    }
    return false;
  }

  // One attempt. Returns true only when the message was really sent (or nothing needed sending).
  // force=true comes from the panel button: the user asked for it, so skip the automatic checks.
  async function trySetup(force = false) {
    if (!isAgentPage()) return true;
    if (!force && sessionStorage.getItem(sentKey())) return true;
    if (!force && (pick(S.assistantMessage) || pick(S.stopButton))) return true; // chat already has replies

    const res = await ask("info");
    const info = res.data || {};
    if (!res.ok) {
      setStatus("البرنامج مش بيرد. افتح PC Bridge واضغط «تشغيل»", "bad");
      return false;
    }
    if (info.killed) {
      setStatus("Arena موقوف عن الجهاز. اضغط «تشغيل» في PC Bridge الأول", "bad");
      return false;
    }
    if (!info.bootstrap) {
      setStatus("العنوان العام لسه مش جاهز. استنى دقيقة وجرّب تاني", "bad");
      return false;
    }

    const composer = pick(S.composer);
    if (!composer) {
      setStatus("ما لقيتش خانة الكتابة في الصفحة. اضغط «تشخيص الصفحة» وابعتلي النتيجة", "bad");
      return false;
    }
    if (!composerIsEmpty(composer)) {
      setStatus("خانة الكتابة فيها كلام. امسحه وجرّب تاني (أو ابعت الإعداد بإيدك)", "bad");
      return false; // do not overwrite what the user typed
    }

    await sleep(1200); // let the page settle
    setComposerText(composer, info.bootstrap);
    await sleep(500);
    let send = pick(S.sendButton);
    for (let i = 0; i < 6 && (!send || send.disabled); i++) {
      await sleep(300);
      send = pick(S.sendButton);
    }
    if (send && !send.disabled) send.click();
    else composer.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", code: "Enter", keyCode: 13, bubbles: true }));

    const sent = await confirmSent(composer, info.bootstrap);
    if (!sent) {
      setStatus("الإعداد اتكتب في الخانة بس ما اتبعتش. ابعته بإيدك (Enter)، أو اضغط «تشخيص الصفحة» وابعتلي النتيجة", "bad");
      return false;
    }
    sessionStorage.setItem(sentKey(), "1");
    setStatus("تم إرسال إعداد الجهاز لـ Arena ✔", "good");
    return true;
  }

  let busy = false;
  async function autoSetup() {
    if (busy) return;
    busy = true;
    try {
      await trySetup();
    } finally {
      busy = false;
    }
  }

  // ----- diagnostics: what the page looks like, so the selectors can be fixed ------------
  function describe(el) {
    if (!el) return null;
    return {
      tag: el.tagName.toLowerCase(),
      id: el.id || "",
      cls: String(el.className || "").slice(0, 80),
      role: el.getAttribute("role") || "",
      placeholder: el.getAttribute("placeholder") || "",
      aria: el.getAttribute("aria-label") || "",
      visible: isVisible(el),
      disabled: !!el.disabled,
      contentEditable: el.isContentEditable === true,
      snippet: (el.outerHTML || "").slice(0, 600),
    };
  }

  function probe() {
    const out = { url: location.href, time: new Date().toISOString(), selectors: {}, page: {} };
    for (const name of ["composer", "sendButton", "assistantMessage", "stopButton"]) {
      out.selectors[name] = (S[name] || []).map((sel) => {
        const all = [...document.querySelectorAll(sel)].filter((e) => !e.closest("#pcb-panel"));
        return { selector: sel, total: all.length, visible: all.filter(isVisible).length, first: describe(all.find(isVisible) || all[0] || null) };
      });
    }
    out.page.textareas = document.querySelectorAll("textarea").length;
    out.page.contentEditable = document.querySelectorAll("[contenteditable]").length;
    out.page.visibleButtons = [...document.querySelectorAll("button")]
      .filter(isVisible)
      .slice(0, 40)
      .map((b) => ({ aria: b.getAttribute("aria-label") || "", type: b.getAttribute("type") || "", text: (b.textContent || "").trim().slice(0, 30), disabled: !!b.disabled }));
    return out;
  }

  // ----- floating panel (on arena.ai) ------------------------------------------
  const ICON = (typeof chrome !== "undefined" && chrome.runtime && chrome.runtime.getURL)
    ? chrome.runtime.getURL("icons/icon48.png") : "";
  let dotEl = null;

  function setStatus(text, kind) {
    if (!statusEl) return;
    statusEl.textContent = text;
    const color = kind === "bad" ? "#ff8a8a" : kind === "good" ? "#7be39a" : "#c9ccd4";
    statusEl.style.color = color;
    if (dotEl) dotEl.style.background = kind === "bad" ? "#ff6b6b" : kind === "good" ? "#4cd27a" : "#d9a441";
  }

  function btn(label, onClick, primary) {
    const b = document.createElement("button");
    b.textContent = label;
    b.style.cssText = [
      "display:block;width:100%;margin:6px 0 0;padding:8px 10px;border-radius:9px;cursor:pointer;",
      "font:600 12.5px system-ui,Tahoma,sans-serif;text-align:right;transition:filter .15s;",
      primary ? "border:0;background:#d9a441;color:#15161a;" : "border:1px solid #3a3d48;background:#24262e;color:#ece9e4;",
    ].join("");
    b.addEventListener("mouseenter", () => { b.style.filter = "brightness(1.12)"; });
    b.addEventListener("mouseleave", () => { b.style.filter = ""; });
    b.addEventListener("click", onClick);
    return b;
  }

  async function refreshStatus() {
    const res = await ask("info");
    const info = res.data || {};
    if (!res.ok) return setStatus("البرنامج مش شغال. افتح PC Bridge من سطح المكتب واضغط «تشغيل»", "bad");
    if (info.killed) return setStatus("Arena موقوف عن الجهاز. اضغط «تشغيل».", "bad");
    if (info.tunnel_error) return setStatus("⚠ " + info.tunnel_error, "bad");
    if (!info.public_url) return setStatus("بتجهز الاتصال بالجهاز... استنى دقيقة", "");
    setStatus("الجهاز متصل ✔ — Arena يقدر يتحكم فيه", "good");
  }

  function buildPanel() {
    const box = document.createElement("div");
    box.id = "pcb-panel";
    box.style.cssText = [
      "position:fixed;bottom:14px;right:14px;z-index:2147483647;width:270px;direction:rtl;",
      "background:#16171b;color:#ece9e4;border:1px solid #3a3d48;border-radius:14px;padding:12px;",
      "box-shadow:0 10px 30px rgba(0,0,0,.35);font:12.5px system-ui,Tahoma,sans-serif;",
    ].join("");

    const head = document.createElement("div");
    head.style.cssText = "display:flex;align-items:center;gap:8px;";
    if (ICON) {
      const img = document.createElement("img");
      img.src = ICON;
      img.width = 28;
      img.height = 28;
      img.style.cssText = "border-radius:7px;flex:0 0 auto;";
      head.append(img);
    }
    const titles = document.createElement("div");
    titles.style.cssText = "flex:1;";
    const title = document.createElement("div");
    title.textContent = "PC Bridge";
    title.style.cssText = "font-weight:700;font-size:14px;";
    const sub = document.createElement("div");
    sub.textContent = "التحكم في جهازك";
    sub.style.cssText = "color:#8a8f9a;font-size:11px;";
    titles.append(title, sub);
    const toggle = document.createElement("button");
    toggle.textContent = "–";
    toggle.title = "طي / فرد";
    toggle.style.cssText = "width:26px;height:26px;border-radius:8px;border:1px solid #3a3d48;background:#24262e;color:#ece9e4;cursor:pointer;font-size:16px;line-height:1;";
    head.append(titles, toggle);

    const statusRow = document.createElement("div");
    statusRow.style.cssText = "display:flex;gap:8px;align-items:flex-start;margin-top:10px;background:#1f2127;border-radius:10px;padding:8px;";
    dotEl = document.createElement("span");
    dotEl.style.cssText = "width:9px;height:9px;border-radius:50%;margin-top:4px;background:#d9a441;flex:0 0 auto;";
    statusEl = document.createElement("div");
    statusEl.style.cssText = "line-height:1.5;";
    statusRow.append(dotEl, statusEl);

    const body = document.createElement("div");
    body.append(
      btn("إرسال إعداد الجهاز للشات", async () => {
        setStatus("بيتبعت...", "");
        await trySetup(true); // trySetup always sets the reason when it fails
      }, true),
      btn("نسخ الإعداد", async () => {
        const res = await ask("info");
        if (!res.ok || !(res.data || {}).bootstrap) return setStatus("الإعداد مش جاهز. افتح PC Bridge واضغط «تشغيل»", "bad");
        await navigator.clipboard.writeText(res.data.bootstrap);
        setStatus("اتنسخ الإعداد. الصقه في الشات", "good");
      }),
      btn("تشخيص الصفحة (ينسخ تقرير)", async () => {
        const report = JSON.stringify(probe(), null, 2);
        try {
          await navigator.clipboard.writeText(report);
          setStatus("اتنسخ تقرير الصفحة. الصقه في محادثة PC Bridge", "good");
        } catch (e) {
          console.log("PCB probe", report);
          setStatus("ما قدرتش أنسخ التقرير. شوفه في الكونسول (F12) وابعته", "bad");
        }
      }),
      btn("تشغيل", async () => {
        const res = await ask("resume");
        setStatus(res.ok ? "اتشغّل من تاني. اضغط «إرسال إعداد الجهاز للشات»" : "مش قادر أشغّله. افتح PC Bridge واضغط «تشغيل»", res.ok ? "good" : "bad");
      }),
      btn("إيقاف كل حاجة", async () => {
        const res = await ask("kill");
        setStatus(res.ok ? "Arena اتوقف عن الجهاز ✔" : "مش قادر أوقفه. افتح PC Bridge واضغط «إيقاف»", res.ok ? "good" : "bad");
      }),
    );

    const caps = document.createElement("div");
    caps.textContent = "الصلاحيات: الشاشة · الماوس · الكيبورد · البرامج · الحافظة · العمليات. محجوب: كلمات المرور وملفات النظام.";
    caps.style.cssText = "margin-top:8px;color:#8a8f9a;font-size:10.5px;line-height:1.5;";

    let collapsed = false;
    toggle.addEventListener("click", () => {
      collapsed = !collapsed;
      body.style.display = collapsed ? "none" : "block";
      caps.style.display = collapsed ? "none" : "block";
      statusRow.style.display = collapsed ? "none" : "flex";
      toggle.textContent = collapsed ? "+" : "–";
      box.style.width = collapsed ? "auto" : "270px";
    });

    box.append(head, statusRow, body, caps);
    document.body.appendChild(box);
  }

  function start() {
    if (document.getElementById("pcb-panel")) return;
    buildPanel();
    refreshStatus();
    setInterval(refreshStatus, 15000);
    autoSetup();
    // Keep trying while the page is still loading or the address is not ready yet.
    setInterval(() => {
      if (isAgentPage() && !sessionStorage.getItem(sentKey())) autoSetup();
    }, 4000);
  }

  // Arena is a single-page app: react to URL changes too.
  let lastUrl = location.href;
  setInterval(() => {
    if (location.href !== lastUrl) {
      lastUrl = location.href;
      autoSetup();
    }
  }, 1000);

  if (document.readyState === "complete") start();
  else window.addEventListener("load", start);
})();
