// Service worker. The only part that talks to the PC Bridge program on 127.0.0.1:8787.
// Requests come from this extension, so the bridge sees a chrome-extension:// Origin.
const BRIDGE = "http://127.0.0.1:8787";

async function bridge(path, method = "GET") {
  try {
    const res = await fetch(BRIDGE + path, { method, cache: "no-store" });
    const data = await res.json().catch(() => ({}));
    return { ok: res.ok, status: res.status, data };
  } catch (err) {
    return { ok: false, status: 0, data: { error: "offline" } };
  }
}

chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
  (async () => {
    if (msg.type === "info") {
      // "hello" tells the bridge the extension is installed and working.
      bridge("/local/hello", "POST");
      return sendResponse(await bridge("/local/info", "POST"));
    }
    if (msg.type === "kill") return sendResponse(await bridge("/local/kill", "POST"));
    if (msg.type === "resume") return sendResponse(await bridge("/local/resume", "POST"));
    if (msg.type === "open") { chrome.tabs.create({ url: "https://arena.ai/agent" }); return sendResponse({ ok: true }); }
    sendResponse({ ok: false, status: 0, data: { error: "unknown message" } });
  })();
  return true; // keep the channel open for the async reply
});
