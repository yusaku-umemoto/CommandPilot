"""承認の画面に出す「送る文字」の表示用のまとまりを作る（REQ-84。計算だけ。機器へは何も送らない）。

素のコマンドと、実際に送る1行から、次を作る：
- 送る文字のうち、コマンドの部分（終わりの目印などコードが足した部分を除いたもの）
- 本当に違うか（前後の空白だけの違いは同じとみなす）と、違う所の区切り（同じ・変わった・消えた）
- コードが足した部分そのものと、その短い説明（終了マーカーなど）
- 送る文字の全文

**承認の照合（札）の材料は変えない**：ここで作る値は、承認の問いに載せる表示用の値で、``binding_hash`` には入らない。
"""

from __future__ import annotations

import difflib
from dataclasses import dataclass
from typing import Final

SEGMENT_SAME: Final = "same"
SEGMENT_CHANGED: Final = "changed"  # 送る文字にあって、素のコマンドに無い（置き換わった・足された）
SEGMENT_REMOVED: Final = "removed"  # 素のコマンドにあって、送る文字から消えた
MARKER_NOTE: Final = "終了マーカー（コマンドが終わったことと終了コードを知るための printf）"
MAX_DIFF_CHARS: Final = 4000  # これより長いときは、細かい比べをせず、全体を「変わった」にする（計算が重くならないように）


@dataclass(frozen=True)
class SendSegment:
    """送る文字のコマンドの部分を、同じ・変わった・消えた、で区切った1片。"""

    kind: str
    text: str


@dataclass(frozen=True)
class SendView:
    """承認の問いの1コマンド分の、送る文字の表示用のまとまり。"""

    command: str  # 素のコマンド（そのまま）
    sent_command: str  # 送る文字のうち、コマンドの部分
    differs: bool  # 素のコマンドと、送る文字のコマンドの部分が、空白だけの違いを除いて違うか
    segments: tuple[SendSegment, ...]  # 違う所の区切り（differs が偽のときは、全体が1つの「同じ」）
    added: str = ""  # コードが足した部分そのもの（無ければ空）
    added_note: str = ""  # 足した部分の短い説明
    full: str = ""  # 送る文字の全文


def _normalized(text: str) -> str:
    return text.strip()  # 前後の空白だけの違いは同じとみなす（中の空白の違いは、違いとして見せる）


def split_added(sent: str, marker_id: str | None) -> tuple[str, str, str]:
    """送る文字を（コマンドの部分, 足した部分, 足した部分の説明）に分ける。終わりの目印を付けていない（番号が無い・末尾が合わない）ときは、足した部分が空。"""
    if marker_id:
        from commandpilot.terminal.completion.marker import marker_suffix  # 重い部品は、使うときだけ読む

        suffix = marker_suffix(marker_id)
        if sent.endswith(suffix):
            return sent[: -len(suffix)], suffix, MARKER_NOTE
    return sent, "", ""


def diff_segments(original: str, sent: str) -> tuple[SendSegment, ...]:
    """素のコマンドと、送る文字のコマンドの部分を比べて、同じ・変わった・消えた、に区切る。同じなら全体が1つの「同じ」。"""
    if original == sent:
        return (SendSegment(SEGMENT_SAME, sent),) if sent else ()
    if len(original) > MAX_DIFF_CHARS or len(sent) > MAX_DIFF_CHARS:
        return (SendSegment(SEGMENT_CHANGED, sent),)
    pieces: list[SendSegment] = []
    for tag, a1, a2, b1, b2 in difflib.SequenceMatcher(None, original, sent, autojunk=False).get_opcodes():
        if tag == "equal":
            pieces.append(SendSegment(SEGMENT_SAME, sent[b1:b2]))
            continue
        if a2 > a1 and b2 == b1:
            pieces.append(SendSegment(SEGMENT_REMOVED, original[a1:a2]))
            continue
        if a2 > a1:  # 置き換わった：消えた文字と、入った文字の両方を残す
            pieces.append(SendSegment(SEGMENT_REMOVED, original[a1:a2]))
        pieces.append(SendSegment(SEGMENT_CHANGED, sent[b1:b2]))
    return tuple(pieces)


def build_send_view(command: str, sent: str, marker_id: str | None) -> SendView:
    """素のコマンドと、実際に送る1行（終わりの目印つきのことがある）から、表示用のまとまりを作る。"""
    body, added, note = split_added(sent, marker_id)
    differs = _normalized(command) != _normalized(body)
    segments = diff_segments(command, body) if differs else ((SendSegment(SEGMENT_SAME, body),) if body else ())
    return SendView(command=command, sent_command=body, differs=differs, segments=segments, added=added, added_note=note, full=sent)
