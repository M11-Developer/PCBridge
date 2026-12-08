// ---------------------------------------------------------------------------
// DOM selectors for arena.ai. These are GUESSES until checked on the real page.
// The content script uses the first VISIBLE match of each list, in order.
// If sending fails, open the PC Bridge panel on arena.ai and press "تشخيص الصفحة":
// it copies a report that shows which selectors match, and that report fixes these lists.
// ---------------------------------------------------------------------------
window.PCB_SELECTORS = {
  composer: [
    // Seen on arena.ai/agent: the empty box says "Ask anything..."
    "textarea[placeholder*='Ask' i]",
    "[contenteditable='true'][data-placeholder*='Ask' i]",
    "[contenteditable='true'][aria-label*='Ask' i]",
    "textarea[placeholder]",
    "textarea",
    "[contenteditable='true'][role='textbox']",
    "[role='textbox']",
    "[contenteditable='true']",
  ],
  sendButton: [
    "button[type='submit']",
    "button[aria-label*='Send' i]",
    "button[aria-label*='Submit' i]",
    "button[aria-label*='إرسال']",
    "button[data-testid*='send' i]",
  ],
  assistantMessage: ["[data-role='assistant']", "[class*='markdown']", ".prose"],
  // Used to detect that a reply is still streaming.
  stopButton: ["button[aria-label*='Stop' i]"],
};
