"""部品「ログのファイル名の規則」（版 1）：利用者の希望の文から、端末ログのファイル名の規則（strftime の書式＋{device}・{host}・{kind}）を作る（2026-11-20）。

入力は、**利用者の希望の文だけ**（機器の名前・出力・設定は渡さない）。返すものは、規則（rule）と短い説明（explanation）。

- 規則は、形（空でない・200 文字まで・/ \\ なし・strftime が読める）を確かめて受け付ける（細かい確かめは呼ぶ側）。通らなければ型の不一致として関所が1回だけ直させ、
  それでも合わなければ「失敗」で止まる
- 希望の文は、信用しないデータとして区切りに入れて渡す（指示文は版で固定するため）

端末・作業記録・伏せ字は知らない（伏せ字は関所が当てる）。
"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, field_validator

from commandpilot.llm.gateway import DataBlock
from commandpilot.parts.runtime import LlmPort

BLOCK_WISH = "希望"
MAX_WISH_CHARS = 500
MAX_EXPLANATION_CHARS = 200
MAX_RULE_CHARS = 200


class LogNameRuleInput(BaseModel):
    wish: str  # 利用者の希望の文

    @field_validator("wish")
    @classmethod
    def _wish_ok(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("希望の文が空です")
        if len(value) > MAX_WISH_CHARS:
            raise ValueError(f"希望の文は {MAX_WISH_CHARS} 文字までにしてください")
        return value


class LogNameRuleReply(BaseModel):
    """LLM の答えの型。規則はソフトの確かめに通ること。"""

    rule: str
    explanation: str

    @field_validator("rule")
    @classmethod
    def _rule_ok(cls, value: str) -> str:
        # 部品は端末の部品を import しない決まり（import の決まり）。形だけここで見て、細かい確かめは呼ぶ側（flows/log_name_suggest.py）がする
        text = value.strip()
        if not text or len(text) > MAX_RULE_CHARS or "/" in text or "\\" in text:
            raise ValueError("規則は空でなく、200 文字までで、/ と \\ を使わないでください")
        try:
            datetime(2026, 1, 2, 3, 4, 5).strftime(text)
        except (ValueError, TypeError):
            raise ValueError("規則の strftime の書式が読めません") from None
        return text


class LogNameRuleResult(BaseModel):
    rule: str
    explanation: str


def run(llm: LlmPort, value: LogNameRuleInput) -> LogNameRuleResult:
    reply = llm.ask(LogNameRuleReply, data=(DataBlock(BLOCK_WISH, value.wish.strip()),))
    explanation = " ".join(reply.explanation.split())
    if len(explanation) > MAX_EXPLANATION_CHARS:
        explanation = explanation[:MAX_EXPLANATION_CHARS] + "…"
    return LogNameRuleResult(rule=reply.rule, explanation=explanation)
