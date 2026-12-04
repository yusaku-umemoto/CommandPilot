"""部品「判定役」（版 2）：一覧に当たらない1行のコマンドが、読み取りだけをするものかを判定する（ADR-0030 決定2）。

版 2（REQ-48）：機種に ``cisco-ios`` を足し、指示文に機種ごとの書き方（cisco-ios では設定を変える・保存する・消す・再起動する・clear・debug は読み取りにしない）を足した。

入力は、**コマンドの文（1行）と機種（``linux``・``cisco-ios``）だけ**。機器の出力・会話・依頼の文・調査メモは受け取らない（仕込まれた文を判定役に届かせないため）。
返すものは、答え（verdict。``read``＝読み取り・``change``＝変更・``unknown``＝わからない）と、短い理由（reason）。

- 答えは3つのどれかだけ。決まった形でない答えは、型の不一致として関所が1回だけ直させ、それでも合わなければ「失敗」で止まる（流れの側が「わからない」にする）
- コマンドは1行で、空でなく、改行・制御文字を含めない（入力の型で断る。判定役には、ゲートが断った後の1行だけが来る）
- コマンドの文は、信用しないデータの区切りに入れて渡す（指示文は版で固定するため）。既知の秘密の語を渡す欄は無い

端末・作業記録・伏せ字は知らない（伏せ字は関所が当てる）。
"""

from __future__ import annotations

import unicodedata
from typing import Literal

from pydantic import BaseModel, field_validator

from commandpilot.llm.gateway import DataBlock
from commandpilot.parts.runtime import LlmPort

BLOCK_COMMAND = "コマンド"
BLOCK_OS = "機種"
MAX_REASON_CHARS = 200  # 理由の長さの上限（これを超えた分は切る。型の不一致にはしない）


class ReadJudgeInput(BaseModel):
    command: str  # コマンドの文（1行）
    os_kind: Literal["linux", "cisco-ios"] = "linux"  # 機種（linux と cisco-ios。指示文が機種ごとの書き方で判定する）

    @field_validator("command")
    @classmethod
    def _one_line(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("コマンドが空です")
        if any(char in value for char in "\r\n") or any(unicodedata.category(char) == "Cc" and char != "\t" for char in value):
            raise ValueError("コマンドは1行で、制御文字を含めません")
        return value


class ReadJudgeReply(BaseModel):
    """LLM の答えの型。3つのどれかと、短い理由。"""

    verdict: Literal["read", "change", "unknown"]
    reason: str


class ReadJudgeResult(BaseModel):
    verdict: Literal["read", "change", "unknown"]
    reason: str


def run(llm: LlmPort, value: ReadJudgeInput) -> ReadJudgeResult:
    reply = llm.ask(
        ReadJudgeReply,
        data=(
            DataBlock(BLOCK_COMMAND, value.command.strip()),
            DataBlock(BLOCK_OS, value.os_kind),
        ),
    )
    reason = " ".join(reply.reason.split())
    if len(reason) > MAX_REASON_CHARS:
        reason = reason[:MAX_REASON_CHARS] + "…"
    return ReadJudgeResult(verdict=reply.verdict, reason=reason)
