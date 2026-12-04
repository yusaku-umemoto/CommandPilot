"""pypdfium2・Pillow を import できないときは、使うときに ``dependency_missing``（ほかの形式は読める）。"""

from __future__ import annotations

import sys

import pytest

from pilot_attachments import AttachmentError, sanitize_image

from . import builders as b
from .helpers import read


def test_pdf_without_pypdfium2(monkeypatch):
    data = b.pdf(["x"])  # 作る側で先に import しておく
    monkeypatch.setitem(sys.modules, "pypdfium2", None)
    with pytest.raises(AttachmentError) as caught:
        read("a.pdf", data)
    assert caught.value.code == "dependency_missing"
    assert caught.value.params == {"module": "pypdfium2"}
    assert read("a.txt", b"still readable").sections


def test_image_without_pillow(monkeypatch):
    data = b.png()
    monkeypatch.setitem(sys.modules, "PIL", None)
    with pytest.raises(AttachmentError) as caught:
        read("a.png", data)
    assert caught.value.code == "dependency_missing"
    assert caught.value.params == {"module": "Pillow"}
    with pytest.raises(AttachmentError) as caught:
        sanitize_image(data)
    assert caught.value.code == "dependency_missing"
    assert read("a.csv", b"a,b\n1,2\n").sections


def test_pdf_image_pages_without_pillow(monkeypatch):
    data = b.pdf(["x"])
    monkeypatch.setitem(sys.modules, "PIL", None)
    with pytest.raises(AttachmentError) as caught:
        read("a.pdf", data, pdf_image_pages=(1,))
    assert caught.value.code == "dependency_missing"
