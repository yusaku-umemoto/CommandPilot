"""見本の部品（テスト専用。製品の流れでは使わない）：本文を要約し、根拠の文を挙げ、満たされている完了の条件を選ぶ。

LLM の答えの型（EchoReply）と、部品の出力の型（EchoOutput）は別。条件は LLM が番号で答え、ID に直すのはコード
（ADR-0020 決定3）。LLM は ``llm.ask`` で1回だけ呼ぶ。端末・作業記録・伏せ字は知らない。値はすべて架空。
"""

from __future__ import annotations

from pydantic import BaseModel

from commandpilot.llm.gateway import DataBlock
from commandpilot.parts.numbering import ids_from_numbers, numbered_block
from commandpilot.parts.runtime import LlmPort


class Condition(BaseModel):
    id: str
    text: str


class EchoInput(BaseModel):
    text: str
    conditions: list[Condition]
    known_secrets: list[str] = []  # 既知の秘密の語（機器のパスワードなど）。関所の伏せ字に使う。LLM には送らない


class EchoReply(BaseModel):
    """LLM の答え：要約・根拠に挙げた文の一覧・満たされている条件の番号。"""

    summary: str
    quotes: list[str]
    condition_numbers: list[int]


class EchoOutput(BaseModel):
    """部品の出力：要約・根拠・満たされている条件の ID（番号をコードが ID に直したもの）。"""

    summary: str
    evidence: list[str]
    matched_condition_ids: list[str]


def run(llm: LlmPort, value: EchoInput) -> EchoOutput:
    items = [(condition.id, condition.text) for condition in value.conditions]
    reply = llm.ask(
        EchoReply,
        data=(DataBlock("本文", value.text), numbered_block("完了の条件", items)),
        known_secrets=value.known_secrets,
    )
    return EchoOutput(
        summary=reply.summary,
        evidence=reply.quotes,
        matched_condition_ids=ids_from_numbers(reply.condition_numbers, items),
    )
