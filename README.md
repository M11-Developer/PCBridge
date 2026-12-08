# PC Bridge

> جسر محلي بين مساعدك الذكي وجهاز ويندوز — Local bridge between your AI assistant and Windows.

[![Release](https://img.shields.io/github/v/release/M11-Developer/PCBridge)](https://github.com/M11-Developer/PCBridge/releases)
[![License](https://img.shields.io/github/license/M11-Developer/PCBridge)](LICENSE)
[![Tests](https://img.shields.io/badge/tests-133%20passed%2C%201%20skipped-brightgreen)](PCBridge-2.1.1/tests)
[![Live site](https://img.shields.io/badge/live-pcbridge.vercel.app-blue)](https://pcbridge.vercel.app)

**الموقع الحي:** https://pcbridge.vercel.app · **الإصدار:** [v2.1.1](https://github.com/M11-Developer/PCBridge/releases/tag/v2.1.1)

---

## ما هو PC Bridge؟

PC Bridge يشغّل خادمًا محليًا على جهاز ويندوز ويوصّله بأي مساعد ذكاء اصطناعي يدعم بروتوكول **MCP**، أو بـ **Arena** عبر نفق `cloudflared` آمن. يشوف الشاشة، يتحكم في الماوس والكيبورد، ويشتغل على ملفات مشاريعك — وكل ده بسياسة أمان ثابتة في الكود وسجل تدقيق كامل.

## المزايا

- **23 أداة محلية** بمخططات JSON صحيحة وبروتوكول MCP `2025-03-26`.
- **تحكّم سطح مكتب:** لقطة شاشة، تحريك ماوس، نقر، كيبورد، قايمة نوافذ، فتح برامج.
- **نفق آمن** عبر `cloudflared` لـ Arena، مع TLS لا يُعطَّل أبدًا.
- **إضافة متصفح** للربط المحلي (توكن جلسة، ليس مفتاحًا ثابتًا).
- **خادم MCP stdio مستقل** يعمل مع Claude Desktop وCursor وVS Code.
- **سياسة أمان:** جذور مسموح بها، قائمة برامج، حرّاس صدفة ترفض الأوامر الخطيرة.
- **سجل تدقيق** لكل استدعاء في `data/logs/audit.jsonl`.
- **PCBBrowser Eye:** تحكم عام اختياري في المتصفح بمفتاح محلي على جهازك.

## التثبيت والتشغيل

1. حمّل آخر إصدار من [صفحة الإصدارات](https://github.com/M11-Developer/PCBridge/releases) أو من [الموقع الحي](https://pcbridge.vercel.app/#download).
2. فك المجلد في مسار قابل للكتابة مثل `C:\PCBridge`.
3. اضغط `PCBridge.exe` ← **إعداد** ← حمّل الإضافة من `chrome://extensions`.
4. اضغط **تشغيل** وافتح Arena.

من المصدر:

```bat
cd C:\PCBridge
py -3 -m pip install -r requirements.txt
PCBridge.bat
```

## عميل MCP

```json
{
  "mcpServers": {
    "pcbridge": {
      "command": "C:\\PCBridge\\PCBridgeWorker.exe",
      "args": ["mcp"],
      "env": { "PCBRIDGE_HOME": "C:\\PCBridge" }
    }
  }
}
```

## الاختبارات

```bat
py -3 -m pip install -r requirements-build.txt
py -3 -m pytest -q
```

النتيجة الحالية: **133 passed, 1 skipped**.

## البنية

```
PCBridge-2.1.1/      تطبيق ويندوز x64 (Tkinter) + خادم MCP stdio + الإضافة
PCBBrowser Eye/      خادم التحكم العام في المتصفح ( HMAC Bearer )
web/                 الموقع الحي (Vite + static) — المصدر المنشور على Vercel
```

الواجهة ↔ HTTP محلي `127.0.0.1:8787` ↔ نفق `cloudflared` لـ Arena + خادم MCP stdio + إضافة.

## الأمان

- لا يوجد بث شاشة صفري التأخير؛ المراقبة استطلاع محدود عند الطلب.
- TLS verification مفعّل دائمًا، مع fallback آمن عبر `curl.exe` ومخزن شهادات ويندوز.
- لا توقيع رقمي للملف التنفيذي، لذا قد يعرض SmartScreen تحذيرًا.

## التراخيص والحقوق

الكود مرخّص بـ [Apache-2.0](LICENSE).

**M11 — Mohamed El-Sayed Abdelfatah**
[YouTube @M11-Dev](https://youtube.com/@M11-Dev) · [GitHub](https://github.com/M11-Developer) · [TikTok @m11_dev](https://tiktok.com/@m11_dev) · [البورتفوليو](https://m-eleven.vercel.app/)
