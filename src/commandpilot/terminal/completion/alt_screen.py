"""代替画面（vi・top・less などの全画面のアプリが使う画面）に入っているかを、受け取った文字から数える（REQ-35）。

``ESC[?47`` ・ ``?1047`` ・ ``?1049`` の ``h`` が入る、``l`` が出る。番号の並び（``?1049;25h`` など）や、塊の境目で
切れた形も扱う。番号は画面の部品（terminal/screen/model.py）と同じにそろえるが、画面の部品は読み込まない
（見えない端末の画面を作らずに、受け取った文字だけで数えるため）。
"""

from __future__ import annotations

import re
from typing import Final

ALT_SCREEN_MODES: Final = frozenset({47, 1047, 1049})  # ?1048（カーソルの保存だけ）は数えない
_PRIVATE_MODE: Final = re.compile(r"\x1b\[\?([0-9;]+)([hl])")
_TRAILING_PARTIAL: Final = re.compile(r"\x1b(?:\[(?:\?[0-9;]*)?)?\Z")


class AltScreenTracker:
    """受け取った文字を順に読み、代替画面の中かどうかを覚える。"""

    def __init__(self, inside: bool = False) -> None:
        self._inside = inside
        self._carry = ""

    @property
    def inside(self) -> bool:
        return self._inside

    def feed(self, chunk: str) -> bool:
        data = self._carry + chunk
        self._carry = ""
        partial = _TRAILING_PARTIAL.search(data)
        if partial is not None:  # 書きかけの合図は、次の塊と合わせて読む
            self._carry = data[partial.start() :]
            data = data[: partial.start()]
        for match in _PRIVATE_MODE.finditer(data):
            for number in match.group(1).split(";"):
                if number.isdigit() and int(number) in ALT_SCREEN_MODES:
                    self._inside = match.group(2) == "h"
        return self._inside
