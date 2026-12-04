"""文字コードの判定と、端末の制御文字（ANSI の並び・BS など）の除去。"""

from __future__ import annotations

import codecs
import re
import unicodedata
from typing import Final

from .errors import AttachmentError

# ANSI の並び：OSC（端末の題など）・DCS 等（ST まで）・CSI（色など）・そのほかの ESC。最後の ESC だけの並びも取り除く
_ANSI: Final = re.compile(
    "\x1b\\][^\x07\x1b]*(?:\x07|\x1b\\\\)?"
    "|\x1b[PX^_][^\x1b]*(?:\x1b\\\\)?"
    "|\x1b\\[[0-?]*[ -/]*[@-~]"
    "|\x9b[0-?]*[ -/]*[@-~]"
    "|\x1b[ -/]*[0-~]?"
)
# 文の中に残さない文字：改行（LF）とタブ以外の C0・DEL・C1、書字方向の制御文字
_BAD: Final = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069]")


def decode_text(data: bytes) -> str:
    """BOM（UTF-8・UTF-16）→ UTF-8 → cp932 の順に判定する。どれでもなければ decode_failed。"""
    try:
        if data.startswith(codecs.BOM_UTF8):
            return data[len(codecs.BOM_UTF8) :].decode("utf-8")
        if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
            return data.decode("utf-16")
        try:
            return data.decode("utf-8")
        except UnicodeDecodeError:
            return data.decode("cp932")
    except UnicodeDecodeError as exc:
        raise AttachmentError("decode_failed") from exc


def normalize_newlines(text: str) -> str:
    """CRLF は LF に、1 つだけの CR・行区切り・段落区切りは改行にする（中身を失わない）。"""
    return text.replace("\r\n", "\n").replace("\r", "\n").replace("\u2028", "\n").replace("\u2029", "\n")


def strip_controls(text: str) -> tuple[str, bool]:
    """改行をそろえ、制御文字と書字方向の制御文字を取り除く。取り除いたら True。"""
    text = normalize_newlines(text)
    cleaned = _BAD.sub("", text)
    return cleaned, cleaned != text


def clean_terminal(text: str) -> tuple[str, bool]:
    """ANSI の並び・BS（1 つ前の字を消す）・制御文字を取り除いて整える。何かを取り除いたら True。拒まない。"""
    changed = False
    stripped = _ANSI.sub("", text)
    if stripped != text:
        changed = True
    text = normalize_newlines(stripped)
    if "\x08" in text:
        changed = True
        out: list[str] = []
        for ch in text:
            if ch == "\x08":
                if out and out[-1] != "\n":
                    out.pop()
            else:
                out.append(ch)
        text = "".join(out)
    text, removed = strip_controls(text)
    return unicodedata.normalize("NFC", text), changed or removed


def split_pieces(text: str, size: int) -> list[str]:
    """``size`` 字までの塊に分ける。なるべく改行で切る。"""
    pieces: list[str] = []
    while len(text) > size:
        cut = text.rfind("\n", 0, size)
        if cut < size // 2:
            pieces.append(text[:size])
            text = text[size:]
        else:
            pieces.append(text[:cut])
            text = text[cut + 1 :]
    pieces.append(text)
    return pieces
