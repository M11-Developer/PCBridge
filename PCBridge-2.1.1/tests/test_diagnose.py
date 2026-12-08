from __future__ import annotations

import pytest

import diagnose


@pytest.mark.parametrize("line,level", [
    ("Traceback (most recent call last):", "error"),
    ("PermissionError: Access is denied", "error"),
    ("✖ البرنامج وقف", "error"),
    ("⚠ المجلد جوه OneDrive", "warn"),
    ("الإضافة مش متصلة لسه", "warn"),
    ("✔ الإعداد خلص", "ok"),
    ("تم التحميل", "ok"),
    ("جاري تشغيل البرنامج", "info"),
])
def test_level_of(line, level):
    assert diagnose.level_of(line) == level


def test_classify_known_patterns():
    text = "Traceback (most recent call last):\nPermissionError: Access is denied"
    issues = diagnose.classify(text)
    titles = {i["title"] for i in issues}
    assert any("صلاحيات" in t for t in titles)


def test_classify_certificate_problem():
    issues = diagnose.classify("ssl CERTIFICATE_VERIFY_FAILED")
    assert any("شهادة" in i["title"] for i in issues)


def test_classify_no_issues():
    assert diagnose.classify("everything is fine ✔") == []


def test_build_report_structure():
    lines = [{"text": "✖ PermissionError: boom", "level": "error", "src": "app"},
             {"text": "普通 line", "level": "info", "src": "app"}]
    text, issues = diagnose.build_report(lines)
    assert "# تقرير مشكلة PC Bridge" in text
    assert "## البيئة" in text and "## آخر سطور من الكونسول" in text
    assert issues


def test_env_summary_keys():
    info = diagnose.env_summary({"extra": "x"})
    for key in ["نظام التشغيل", "Python", "مجلد البرنامج", "cloudflared"]:
        assert key in info
    assert info["extra"] == "x"
