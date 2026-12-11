"""つながった後の「最初のプロンプト」を待つ共通の処理（REQ-67。CLI の ``tools/open_device.py`` と画面の ``gui/ai_tabs.py`` が使う）。

出力が ``quiet`` 秒止まり、画面の最後の行がプロンプトとして覚えられたら ``READY``。何も送らない。接続が閉じたら ``CLOSED``、``timeout`` 秒で出なければ
``TIMEOUT``、中止の印が立てば ``CANCELLED``。結果をどう扱うか（失敗の文・終了コード）は、呼ぶ側が決める。
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, Final

from commandpilot.safety.gate.link import GateLink
from commandpilot.safety.gate.screen import check_screen

READY: Final = "ready"
CLOSED: Final = "closed"
TIMEOUT: Final = "timeout"
CANCELLED: Final = "cancelled"


def wait_for_first_prompt(
    link: GateLink,
    session: Any,
    *,
    timeout: float,
    quiet: float,
    poll: float,
    clock: Callable[[], float],
    sleep: Callable[[float], None],
    should_cancel: Callable[[], bool] | None = None,
) -> str:
    """最初のプロンプトを待つ。``READY``・``CLOSED``・``TIMEOUT``・``CANCELLED`` のどれかを返す。"""
    started = clock()
    last_chars = session.received_chars
    last_change = clock()
    while True:
        now = clock()
        chars = session.received_chars
        if chars != last_chars:
            last_chars = chars
            last_change = now
        elif now - last_change >= quiet and chars > 0:
            state = link.screen_state()  # 覚えていなければ、カーソルの行から覚える
            if state is not None and check_screen(state).ok:
                return READY
        if getattr(session, "is_closed", False):
            return CLOSED
        if should_cancel is not None and _truthy(should_cancel):
            return CANCELLED
        if now - started >= timeout:
            return TIMEOUT
        sleep(poll)


def _truthy(call: Callable[[], bool]) -> bool:
    try:
        return bool(call())
    except Exception:  # noqa: BLE001 - 印を読めないときは、中止の印が立ったとみなす（安全側：AI の作業へ進めない。接続は壊さない）
        return True


__all__ = ["CANCELLED", "CLOSED", "READY", "TIMEOUT", "wait_for_first_prompt"]
