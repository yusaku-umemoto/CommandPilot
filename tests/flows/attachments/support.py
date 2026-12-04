"""資料の添付の試験の共通の道具（REQ-72）。架空の資料を、試験の中で作る（tests/pilot_attachments/builders.py の作り方を使う）。"""

from __future__ import annotations

import json
from collections.abc import Callable

from pilot_attachments import Document, ExtractOptions
from pilot_attachments._extract import _extract_in_process
from tests.pilot_attachments import builders as b

MARK = "FICTION-MARK"  # どの資料にも入れる、見分けるための語（架空）


def in_process(name: str, data: bytes, options: ExtractOptions) -> Document:
    """子プロセスを通さない読み方（速い）。子プロセスを通す試験は、既定の読み方（pilot_attachments.extract）を使う。"""
    return _extract_in_process(name, data, options)


def _docx() -> bytes:
    return b.docx(b.para(f"{MARK} docx body") + b.para("Second paragraph"), headers=("Header",), footers=("Footer",))


def _xlsx() -> bytes:
    rows = b.row(1, b.cell("A1", 0, kind="s") + b.cell("B1", 1, kind="s")) + b.row(2, b.cell("A2", 2, kind="s") + b.cell("B2", 42))
    return b.xlsx({"Inventory": rows}, shared=["Host", MARK, "sw1"])


def _pptx() -> bytes:
    return b.pptx([b.pptx_shape(2, "Title", f"{MARK} overview") + b.pptx_shape(3, "Box", "Core switch")])


def _vsdx() -> bytes:
    page = "<Shapes>" + b.vsdx_shape(1, "Server", f"{MARK} web01", {"IP": "203.0.113.5"}) + "</Shapes><Connects></Connects>"
    return b.vsdx({"Layer 3": page})


def samples() -> dict[str, bytes]:
    """20 拡張子それぞれの、架空の資料（名前 → 中身）。画像は文字を持たない（画像として読まれる）。"""
    def text(name: str) -> bytes:  # 同じ中身は2つ足せないので、名前を入れて変える
        return f"{MARK} line one of {name}\nline two\n".encode()

    return {
        "a.png": b.png(),
        "a.jpg": b.jpeg(),
        "a.jpeg": b.jpeg(width=32, height=24),
        "a.webp": b.webp(),
        "a.pdf": b.pdf([f"{MARK} pdf page one", "page two"]),
        "a.docx": _docx(),
        "a.xlsx": _xlsx(),
        "a.pptx": _pptx(),
        "a.vsdx": _vsdx(),
        "a.csv": f"host,note\nsw1,{MARK}\n".encode(),
        "a.tsv": f"host\tnote\nsw1\t{MARK}\n".encode(),
        "a.txt": text("a.txt"),
        "a.md": text("a.md"),
        "a.log": text("a.log"),
        "a.cfg": text("a.cfg"),
        "a.conf": text("a.conf"),
        "a.json": json.dumps({"devices": [{"name": "sw1", "note": MARK}]}).encode(),
        "a.yaml": f"hosts:\n  - name: sw1\n    note: {MARK}\n".encode(),
        "a.yml": f"hosts:\n  - name: sw2\n    note: {MARK}\n".encode(),
        "a.xml": f'<?xml version="1.0"?>\n<config>\n  <host name="sw1">{MARK}</host>\n</config>\n'.encode(),
    }


IMAGE_NAMES = ("a.png", "a.jpg", "a.jpeg", "a.webp")

Extractor = Callable[[str, bytes, ExtractOptions], Document]
