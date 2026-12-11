"""1手の中身（ADR-0021 決定2、ADR-0027 決定4。REQ-37）。

持つのは、機器名・コマンドの並び・送り方だけ。**承認に関わる欄（承認済み・確認済み・人が確かめた印など）は持たない**。承認は、ゲートが
「人に聞く口」から受けた答えだけで決まる（ADR-0015）。

送り方は3つ：プロンプトを見る（ふつう）・N 秒待って次へ・続けて送る（AI が選んだまとまり。各行を分類し、いちばん重い行で承認を決める）。
``reply`` は、機器が確認の質問（``[confirm]``・``[y/N]`` など）を出したときに、呼ぶ側が前もって渡しておく答えの文字（REQ-42）。
1行だけで、制御文字・改行は断る（``ValueError``）。空の文字は「Enter だけ」の意味。答えは1回だけ使い、使うときも元のコマンドの分類で承認にかける。
伏せ字の記号が入っていたら、ゲートが止める。名前は、承認に見える語（承認・確認済みなど）を避けている。

``adhoc`` は、機器一覧に無い（その場で打つ）接続に対する1手であることを表す。機器が一覧にあれば無視され、一覧が優先される。
真にすると、必ず承認がすべてオン・出力は LLM に渡さない、の厳しい側で扱う（緩める向きには使えない）。
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass
from enum import Enum


class SendMode(Enum):
    PROMPT = "prompt"  # プロンプトが返るのを見て次へ（ふつう）
    WAIT = "wait"  # N 秒待って次へ
    BATCH = "batch"  # 続けて送る（まとまり）


@dataclass(frozen=True)
class Step:
    device: str
    commands: tuple[str, ...]
    mode: SendMode = SendMode.PROMPT
    wait_seconds: float | None = None
    adhoc: bool = False
    reply: str | None = None

    def __post_init__(self) -> None:
        if self.reply is not None:
            if not isinstance(self.reply, str):
                raise TypeError("reply は文字（か None）にします")
            # タブも断る（機器の補完で、承認した答えと違う文字が入るおそれがある）
            if "\n" in self.reply or "\r" in self.reply or any(unicodedata.category(char) == "Cc" for char in self.reply):
                raise ValueError("reply は1行だけで、制御文字を含められません")
        if not isinstance(self.commands, tuple) or not all(isinstance(command, str) for command in self.commands):
            raise TypeError("commands は文字の組（tuple）にします")
        if self.mode is not SendMode.BATCH and len(self.commands) > 1:
            raise ValueError("続けて送る形（BATCH）以外では、コマンドは1つだけです")
        if self.mode is SendMode.WAIT and (self.wait_seconds is None or self.wait_seconds <= 0):
            raise ValueError("N 秒待って次へ（WAIT）には、0 より大きい秒数が要ります")

    @classmethod
    def single(cls, device: str, command: str, *, adhoc: bool = False) -> Step:
        return cls(device, (command,), adhoc=adhoc)

    @property
    def batch(self) -> bool:
        return self.mode is SendMode.BATCH
