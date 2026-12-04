"""終わりを待つときの待ち方の設定（ADR-0011 決定5。REQ-42）。

判定の間隔・長く止まったと見なす秒数・時計・眠る関数を、1か所にまとめる。試験は短い値と偽の時計に差し替える。
**時間で打ち切らない**：長く止まったと見なす秒数は「人に聞く」ための秒数で、コマンドを打ち切る秒数ではない。
人が「待つ」と答えたあと、さらにこの秒数のあいだ出力が無ければ、また聞く（決定者の回答）。
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Final

from commandpilot.terminal.completion.defaults import LONG_STALL_SECONDS

DEFAULT_POLL_SECONDS: Final = 0.05
DEFAULT_SNAPSHOT_SECONDS: Final = 1.0  # 見えない画面が追いつくのを待つ秒数


@dataclass(frozen=True)
class WaitSettings:
    poll_seconds: float = DEFAULT_POLL_SECONDS
    long_stall_seconds: float = LONG_STALL_SECONDS
    snapshot_seconds: float = DEFAULT_SNAPSHOT_SECONDS
    clock: Callable[[], float] = time.monotonic
    sleep: Callable[[float], None] = time.sleep

    def __post_init__(self) -> None:
        for name in ("poll_seconds", "long_stall_seconds", "snapshot_seconds"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
                raise ValueError(f"{name} は 0 より大きい数にします: {value!r}")
