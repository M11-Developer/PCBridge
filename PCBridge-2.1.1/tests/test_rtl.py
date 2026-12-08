from __future__ import annotations

from rtl import shape


def test_shape_joins_arabic():
    out = shape("مرحبا بك")
    assert out != "مرحبا بك"
    # shaped Arabic uses presentation forms
    assert any("\uFE70" <= ch <= "\uFEFF" for ch in out)


def test_shape_keeps_non_arabic():
    assert shape("hello 123") == "hello 123"
    assert shape("") == ""


def test_shape_handles_mixed():
    out = shape("PC Bridge 2.1.1")
    assert "PC Bridge" in out
