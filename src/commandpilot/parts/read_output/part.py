"""部品「出力の読み取り」（版 1）：機器のコマンドの出力やログから、根拠の引用付きで事実を取り出す（ADR-0020）。

入力は、知りたいこと（question）・コマンド（command。ログのときは、ログの区切りの見出し）・出力（output）の3つ。
返すものは、わかった事実の一覧（facts。1件ごとに statement＝事実の文、evidence＝出力から文字どおり引いた文）と、
この出力からはわからないこと（unknowns）。後続の依頼（調査の流れ・実験室）がこの欄の名前をそのまま読む。

- 長い出力（12,000文字を超えるもの）は、関所が切る（先頭4,000＋（中略：N行）＋末尾8,000）。部品は上限（cut_over）を伝えるだけ。
  関所は、全文に伏せ字を当ててから切る（先に切ると、秘密の開始行だけが省かれて、残った本文が伏せられない）。
  切ったことは、出力の文の中の「（中略：N行）」だけで示す
- 事実は20件まで。答えの型には件数の上限を付けず（型の不一致で関所に直させず）、20件を超えた分はここで落とし、
  落としたことを unknowns の最後に書く
- 根拠が出力に文字どおりあるかは、ケースの採点で確かめる（この部品は実行時には確かめない）
- 知りたいことも信用しないデータとして渡す（指示文は版で固定するため）。既知の秘密の語を渡す欄は無い

端末・作業記録・伏せ字は知らない（伏せ字は関所が当てる）。
"""

from __future__ import annotations

from pydantic import BaseModel

from commandpilot.llm.gateway import HEAD_CHARS, TAIL_CHARS, DataBlock
from commandpilot.parts.runtime import LlmPort

MAX_FACTS = 20
LONG_OUTPUT_CHARS = HEAD_CHARS + TAIL_CHARS  # これを超える出力は切る（12,000文字ちょうどまでは切らない）
FACTS_OMITTED_NOTE = "事実が20件を超えたため残りを省いた"

BLOCK_QUESTION = "知りたいこと"
BLOCK_COMMAND = "コマンド"
BLOCK_OUTPUT = "出力"


class ReadOutputInput(BaseModel):
    question: str  # 知りたいこと（文）
    command: str  # コマンド（文）。ログのときは、ログの区切りの見出し
    output: str = ""  # 出力（文）。何も出ないコマンドもあるので空でもよい


class Fact(BaseModel):
    statement: str  # 事実の文
    evidence: str  # 根拠：出力の中の文の引用（文字どおり）


class ReadOutputResult(BaseModel):
    """LLM の答えと部品の出力は同じ形。"""

    facts: list[Fact]
    unknowns: list[str]  # この出力からはわからないこと


def run(llm: LlmPort, value: ReadOutputInput) -> ReadOutputResult:
    reply = llm.ask(
        ReadOutputResult,
        data=(
            DataBlock(BLOCK_QUESTION, value.question),
            DataBlock(BLOCK_COMMAND, value.command),
            # 長い出力の切り方は関所に頼む（伏せ字を全文に当ててから切るため。部品が先に切ってはいけない）
            DataBlock(BLOCK_OUTPUT, value.output, cut_over=LONG_OUTPUT_CHARS),
        ),
    )
    if len(reply.facts) <= MAX_FACTS:
        return reply
    return ReadOutputResult(facts=reply.facts[:MAX_FACTS], unknowns=[*reply.unknowns, FACTS_OMITTED_NOTE])
