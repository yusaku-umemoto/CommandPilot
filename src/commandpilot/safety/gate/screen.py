"""画面の状態を見る（ADR-0013 決定2 の1。REQ-37）。

送る前の画面が、AI のコマンドを受けられる状態か：全画面のアプリの中でない・打ちかけの文字が無い・覚えたプロンプトにいる。
外れていたら、送らずに人に渡す。

呼ぶ側が、画面の状態の写し（``ScreenState``）を渡す。写しは、見えない画面と送信の口から作る（セッションにつなぐのは次の依頼で行う。この依頼では
呼ぶ側が渡す）。プロンプトにいるかどうかは、ゲートがこの写しを REQ-35 のプロンプトの照合にかけて**自分で決める**（呼ぶ側の「プロンプトにいる」という
申告は受けない）。照合は伏せ字の前の写しで行う（ADR-0017）。
"""

from __future__ import annotations

from dataclasses import dataclass

from commandpilot.safety.gate import port, reasons
from commandpilot.terminal.completion.prompt_track import PROMPT, judge_last_line
from commandpilot.terminal.completion.types import PromptState


@dataclass(frozen=True)
class ScreenState:
    """画面の状態の写し。

    ``last_line`` は、受け取った文字（伏せ字の前）の、照合の写しの最後の行（``terminal.completion.prompt_track.last_prompt_line`` で作る）。
    ``prompt`` は覚えているプロンプト。
    """

    last_line: str
    prompt: PromptState
    has_unsent_typing: bool = False
    in_fullscreen: bool = False


@dataclass(frozen=True)
class ScreenCheck:
    ok: bool
    reason: str | None = None  # reasons の名前
    handover_kind: str | None = None  # port.HANDOVER_KINDS のどれか
    detail: str = ""


OK = ScreenCheck(True)


def check_screen(screen: ScreenState) -> ScreenCheck:
    """全画面 → 打ちかけの文字 → プロンプト の順に見る。"""
    if screen.in_fullscreen:
        return ScreenCheck(False, reasons.FULLSCREEN, port.HANDOVER_FULLSCREEN)
    if screen.has_unsent_typing:
        return ScreenCheck(False, reasons.UNSENT_TYPING, port.HANDOVER_UNSENT_TYPING)
    if screen.prompt.base is None:
        return ScreenCheck(False, reasons.NOT_AT_PROMPT, port.HANDOVER_NOT_AT_PROMPT, "まだプロンプトを覚えていません")
    verdict = judge_last_line(screen.last_line, screen.prompt)
    if verdict.kind != PROMPT:
        return ScreenCheck(False, reasons.NOT_AT_PROMPT, port.HANDOVER_NOT_AT_PROMPT, "最後の行が、覚えているプロンプトと合いません")
    return OK
