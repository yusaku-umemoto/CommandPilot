"""キーの判断（REQ-27。ADR-0007 決定1・ADR-0010）：Ctrl+C・Ctrl+V・右クリック・文字を選んだとき、何をするかを決める。

判断だけをする小さな関数で、設定の型には頼らない（値を引数でもらう。terminal は settings を import しない）。画面は押されたキーと
「文字を選んでいるか」を渡し、返ってきた動きのとおりに動くだけ。機器へ送る動き（``ACTION_SEND``）のときは、呼んだ側が人の打鍵として送る
（Ctrl+C は送信の口が優先の口へ回す。ADR-0010）。

| 押したもの           | 動き                                                                       |
|----------------------|----------------------------------------------------------------------------|
| Ctrl+C               | 文字を選んでいればコピー。選んでいなければ機器へ送る                         |
| Ctrl+V               | ``ctrl_v`` が ``paste`` なら貼り付け。``send`` なら機器へ送る                 |
| 右クリック           | ``right_click_paste`` がオンなら貼り付け。オフなら何もしない                 |
| 文字を選んだとき     | ``copy_on_select`` がオンで、文字を選んでいればコピー。そうでなければ何もしない |
"""

from __future__ import annotations

from typing import Final

KEY_CTRL_C: Final = "ctrl_c"
KEY_CTRL_V: Final = "ctrl_v"
KEY_RIGHT_CLICK: Final = "right_click"
KEY_SELECTION: Final = "selection"
KEYS: Final = (KEY_CTRL_C, KEY_CTRL_V, KEY_RIGHT_CLICK, KEY_SELECTION)

ACTION_COPY: Final = "copy"
ACTION_PASTE: Final = "paste"
ACTION_SEND: Final = "send"
ACTION_NONE: Final = "none"

CTRL_V_PASTE: Final = "paste"
CTRL_V_SEND: Final = "send"

# 機器へ送る1文字（Ctrl+C は 0x03、Ctrl+V は 0x16）
CTRL_C_CHAR: Final = "\x03"
CTRL_V_CHAR: Final = "\x16"


def decide(key: str, *, selected: bool, ctrl_v: str = CTRL_V_PASTE, copy_on_select: bool = True,
           right_click_paste: bool = True) -> str:
    """押したもの（``KEYS`` のどれか）と、文字を選んでいるかから、動き（``ACTION_*``）を返す。知らない種類・値は ``ValueError``。"""
    if ctrl_v not in (CTRL_V_PASTE, CTRL_V_SEND):
        raise ValueError(f"ctrl_v は {CTRL_V_PASTE} か {CTRL_V_SEND} です")
    if key == KEY_CTRL_C:
        return ACTION_COPY if selected else ACTION_SEND
    if key == KEY_CTRL_V:
        return ACTION_PASTE if ctrl_v == CTRL_V_PASTE else ACTION_SEND
    if key == KEY_RIGHT_CLICK:
        return ACTION_PASTE if right_click_paste else ACTION_NONE
    if key == KEY_SELECTION:
        return ACTION_COPY if copy_on_select and selected else ACTION_NONE
    raise ValueError(f"知らないキーです：{key!r}")
