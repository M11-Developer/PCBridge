"""Arabic display helper for Tk (tkinter cannot join letters or reorder right-to-left text).

shape(text) turns logical Arabic text into the joined, visually ordered form that Tk can draw.
Use it ONLY for what is displayed. Copy, save and search always use the original text.
The two vendored pure-Python libraries live in vendor/ (arabic-reshaper MIT, python-bidi LGPL-3).
If they are missing, the text is shown as it is.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

_VENDOR = Path(__file__).resolve().parent / "vendor"
if _VENDOR.is_dir() and str(_VENDOR) not in sys.path:
    sys.path.append(str(_VENDOR))

try:
    import arabic_reshaper
    from bidi.algorithm import get_display
    _READY = True
except Exception:  # pragma: no cover - only when vendor/ is removed
    _READY = False

_ARABIC = re.compile("[\u0600-\u06FF\u0750-\u077F\uFB50-\uFDFF\uFE70-\uFEFF]")


def shape(text: str) -> str:
    if not text or not _READY or not _ARABIC.search(text):
        return text
    try:
        return get_display(arabic_reshaper.reshape(text))
    except Exception:
        return text
