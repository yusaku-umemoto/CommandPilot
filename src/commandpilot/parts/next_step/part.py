"""部品「次の一手」（版 12）：目的・完了の条件・調査メモから、次に打つ読み取りのコマンド（最大 N 個）か、「十分」と当たる完了の条件を返す（ADR-0020 決定6、ADR-0021 決定4）。

版 2（REQ-48）：入力に機種（os_kind。linux・cisco-ios。既定 linux）を足し、「機種」の区切りで渡す。指示文は機種に合ったコマンドを出させる。

版 3（決定者の決定 2026-11-18）：入力に利用者の依頼の文（ask）を足し、「依頼の文」の区切りで渡す。依頼の整理が目的と完了の条件だけを作り、
機器についての前提（「systemd は使っていない」「ログは /opt に出る」など）を落とすため。空なら区切りを付けない。

版 5（REQ-65）：機器一覧にある別の機器へ1段だけ乗り込む・戻る選択肢を足す。入力に「乗り込み」の区切りの本文（hop。**コードが作った文**。乗り込める・乗り込み中の
どちらか。空なら区切りを付けない）を足し、答えに leave（真なら「戻る」。既定は偽。古い形の答えも読める。API に渡す形では必須の欄）を足す。
leave が真のときはコマンドを捨てる（流れが戻る）。「十分」が真のときは十分を先にし、leave は偽にする（報告へ進み、戻りは作業の終わりで行う）。

版 7（REQ-73。ADR-0038）：機器の出力を見て、利用者の意図で次の手が分かれるときに限り、コマンドの案の代わりに「利用者に聞くこと」
（questions。``parts/ask_user.py``）を返せる。入力に、利用者の答え（user_answers。「利用者の答え」の区切りで渡す。既定は空）と、聞けるか
（can_ask。既定は真）を足した。聞けないとき（偽）は、「聞くこと」の欄が無い今の形（``NextStepReply``）を API に渡す。聞けるときの形
（``NextStepAskReply``）は、問いと一緒にコマンドの案・十分・戻るのどれかを返したら型の不一致（関所が1回だけ直させる）。問いの確かめ・整えはコードがし、
1つも残らなければ ``questions_discarded`` を立てる。出力には、整えた問い（questions）を足す。

版 8（REQ-75。ADR-0039）：機器の設定値・設計の値・手順など資料にありそうなことを確かめる必要があり、渡された資料に無いときに限り、コマンドの案の代わりに「検索」
（search。検索の言葉1〜5個と何を探すか。``parts/rag_search.py``）を返せる。入力に、参考の資料（references。「参考の資料（RAG）：<案件>／<出典>」の区切りで渡す。
既定は空）と、検索できるか（can_search。既定は偽）を足した。検索できないとき（偽）は、「検索」の欄が無い形を API に渡す。検索は、コマンドの案・十分・戻る・聞くことと
同時に返せない（返したら型の不一致。関所が1回だけ直させる）。検索の確かめ・整えはコードがし、外れたら捨てて ``search_discarded`` を立てる（流れが検索の口を見せずにやり直す）。

版 9（REQ-79）：AI が、機器一覧にどんな機器があるかを知らないと、「Ubuntu へ SSH して調べて」と頼まれても依頼の機器へ乗り込めない。そこで入力に、乗り込める機器の一覧
（hop_devices。名前・機種・ホスト。parts/hop_list.py）・上限で載せなかった台数（hop_devices_omitted）・依頼の機器の名前（target_device。流れが、依頼の整理の答えと一覧を
突き合わせて決めたもの。今の機器のことなら空）を足した（どれも既定は空）。「乗り込み」の区切りの中で、今までの1行の後ろに、依頼の機器の名前（あれば）・一覧の行・
「ほかに N 台」を続ける（名前とホストは値として渡すので、関所が1つずつ伏せ字にかける。一覧も依頼の機器も無ければ、区切りは今までと同じ文）。

版 11（REQ-83）：指示文だけの変更（入力・出力の型は変えない）。(1) 完了の条件が「〜を変更できるかを確かめ、手順を示す」の形（変更の依頼）のときは、
条件に要ること（今入っているか・入れられる見込み・要る権限）が調査メモで分かったらすぐ「十分」にし、依頼に関係の薄いこと（ミラー・ロック・ほかのサービス・ポート）へ広げさせない
（変更の依頼で18ラウンド回って終わらなかったため）。(2) 「前の案への知らせ」に「前に打ったので省きました」とあるコマンドは、結果が調査メモの事実にあるので、同じコマンドを
挙げず、その結果を使わせる。変更の依頼かどうかは、目的と完了の条件の文で分かる（入力に欄は足さない）。

版 12（REQ-86。ADR-0042）：指示文だけの変更（入力・出力の型は変えない）。調査メモの事実の根拠のコマンドの先頭の「［前の依頼］」（同じ会話の前の依頼から引き継いだ事実）・
「［人が打った］」（人の番の間に人が打ったコマンドの結果）の意味を説明し、どちらも根拠に使ってよいこと、人が打ったコマンドは打ち直す必要があるときだけ挙げることを書いた。

入力は、目的（purpose）・完了の条件（conditions。ID と文。1件以上）・調査メモ（memo）・N（max_commands。一度に出させる数。profiles の値）・
機種（os_kind）・前の案への知らせ（notice。ゲートが断った理由など、**コードが作る**短い文。無ければ空）。メモが 8,000文字を超えていれば、入力の時点で断る（送らない）。

LLM には、目的・完了の条件（1. 2. … の番号付き）・調査メモ（書き出した形。事実は番号付き）・出す数の上限・機種・知らせを、信用しないデータの区切りに入れて渡す。
LLM は「十分」のとき、完了の条件の番号で答え、コードが ID に直す（ADR-0020 決定3）。

返すもの：十分か（sufficient）・当たる完了の条件の ID（condition_ids）・コマンドの並び（commands。文と理由）・続けて送るか（send_together）・
上限 N を超えて落とした数（dropped）・案から外した理由（rejected。改行を含むコマンドなど。コードが作る文で、次の呼び出しの知らせに使える）。

コードの処理：
- 十分なら、番号を ID に直す。番号が無い・一覧に無い・重なるときは「番号が一覧に無い」で止まる。このときコマンドは捨てる
- コマンドが N を超えた分は落とし、落とした数を ``dropped`` に残す。空のコマンドは飛ばす
- 改行・制御文字を含むコマンドは、案から外し、``rejected`` に理由を書く（機器へは、ゲートが1行ずつ判定して送る。複数行を1つの案にさせない）
- 「続けて送る」は、案が2つ以上のときだけ意味がある（1つなら偽にする）

端末・作業記録・伏せ字は知らない（伏せ字は関所が当てる）。
"""

from __future__ import annotations

import unicodedata
from typing import Literal

from pydantic import BaseModel, Field, StrictBool, StrictInt, field_validator, model_validator

from commandpilot.llm.gateway import DataBlock, Value
from commandpilot.parts.ask_user import AiQuestion, UserAnswer, answers_block, check_answers, clean_questions
from commandpilot.parts.hop_list import HOP_DEVICES_LEAD, HopDeviceItem, device_lines
from commandpilot.parts.memo import MEMO_LIMIT, InvestigationMemo, render_memo
from commandpilot.parts.numbering import ids_from_numbers, numbered_block
from commandpilot.parts.rag_search import (
    MSG_SEARCH_AND_OTHER,
    RagReference,
    SearchRequest,
    check_references,
    clean_search,
    reference_blocks,
)
from commandpilot.parts.runtime import STOP_BAD_NUMBER, LlmPort, PartStopped

MAX_COMMANDS_LIMIT = 10  # N の上限（profiles の値の確かめ。部品の入力でも断る）

BLOCK_ASK = "依頼の文"
BLOCK_PURPOSE = "目的"
BLOCK_CONDITIONS = "完了の条件"
BLOCK_MEMO = "調査メモ"
BLOCK_LIMIT = "出す数の上限"
BLOCK_OS = "機種"
BLOCK_HOP = "乗り込み"
BLOCK_NOTICE = "前の案への知らせ"

REJECTED_MULTILINE = "改行を含むコマンドの案を外しました。コマンドは1行にしてください"
REJECTED_LEAVE_WITH_COMMANDS = "戻る（leave）を選んだので、同じ答えのコマンドは送りません。コマンドを打つときは leave を false にしてください"
REJECTED_CONTROL = "制御文字を含むコマンドの案を外しました"
MSG_ASK_WITH_ACTION = "聞くときは、コマンドの案・十分・戻るを返さないでください（聞くことと、コマンドの案・十分・戻るは、どれか1つだけ返します）"


class ConditionInput(BaseModel):
    id: str  # C1・C2…（依頼の整理が付けた ID）
    text: str


class NextStepInput(BaseModel):
    purpose: str
    conditions: list[ConditionInput] = Field(min_length=1)
    memo: InvestigationMemo
    max_commands: int = Field(ge=1, le=MAX_COMMANDS_LIMIT)  # N
    os_kind: Literal["linux", "cisco-ios"] = "linux"  # 機種（指示文が機種に合ったコマンドを出させる。判定役と同じ項目名）
    notice: str = ""  # 前の案への知らせ（コードが作る）
    ask: str = ""  # 利用者の依頼の文（そのまま。前提を落とさないため。版 3）
    hop: str = ""  # 「乗り込み」の区切りの本文（コードが作る文。空なら区切りを付けない。版 5）
    user_answers: list[UserAnswer] = Field(default_factory=list)  # 利用者の答え（これまでに聞いた分。版 7）
    can_ask: bool = True  # まだ聞けるか（偽なら、聞くことの欄が無い形で呼ぶ。版 7）
    references: list[RagReference] = Field(default_factory=list)  # 参考の資料（RAG）。流れが検索で見つけた箇所（版 8）
    can_search: bool = False  # まだ検索できるか（偽なら、検索の欄が無い形で呼ぶ。版 8）
    hop_devices: list[HopDeviceItem] = Field(default_factory=list)  # 乗り込める機器の一覧（流れがコードで作る。版 9）
    hop_devices_omitted: int = Field(default=0, ge=0)  # 上限で一覧に載せなかった台数（版 9）
    target_device: str = ""  # 依頼の機器の名前（一覧の名前。今の機器のことなら空。版 9）

    @field_validator("references")
    @classmethod
    def _references_in_range(cls, value: list[RagReference]) -> list[RagReference]:
        return check_references(value)

    @field_validator("conditions")
    @classmethod
    def _ids_are_unique(cls, value: list[ConditionInput]) -> list[ConditionInput]:
        if len({item.id for item in value}) != len(value):
            raise ValueError("完了の条件の ID が重なっています")
        return value

    @field_validator("user_answers")
    @classmethod
    def _answers_in_range(cls, value: list[UserAnswer]) -> list[UserAnswer]:
        return check_answers(value)

    @model_validator(mode="after")
    def _memo_within_limit(self) -> NextStepInput:
        chars = render_memo(self.memo).chars
        if chars > MEMO_LIMIT:
            raise ValueError(f"調査メモが上限を超えています（{chars:,}文字。上限 {MEMO_LIMIT:,}文字）")
        return self


class CommandProposal(BaseModel):
    command: str
    reason: str


class NextStepReply(BaseModel):
    """LLM の答えの型。件数の上限は型の定義には書かず、コードが N を超えた分を落とす。"""

    sufficient: StrictBool  # "yes" のような文字は真として受けない（完了の条件の番号を StrictInt にしているのと同じ決まり）
    condition_numbers: list[StrictInt]  # 十分のとき、当たる完了の条件の番号。true は 1 に変換されないよう、整数だけを受ける
    commands: list[CommandProposal]
    send_together: StrictBool
    leave: StrictBool = False  # 乗り込み先から戻る（版 5。無い答えは偽。API に渡す形では必須の欄になる）


class NextStepAskReply(NextStepReply):
    """聞けるときの答えの型（版 7）。問いを返すときは、十分・戻る・コマンドの案は返さない（返したら型の不一致。関所が1回だけ直させる）。

    欄の無い今の答えも読める（questions の既定は空。API に渡す形では必須の欄になる）。
    """

    questions: list[AiQuestion] = Field(default_factory=list)

    @model_validator(mode="after")
    def _questions_alone(self) -> NextStepAskReply:
        if self.questions and (self.sufficient or self.leave or any(item.command.strip() for item in self.commands)):
            raise ValueError(MSG_ASK_WITH_ACTION)
        return self


def _acts(reply: NextStepReply) -> bool:
    """十分・戻る・コマンドの案のどれかを返しているか。"""
    return bool(reply.sufficient or reply.leave or any(item.command.strip() for item in reply.commands))


class NextStepSearchReply(NextStepReply):
    """聞けない・検索できるときの答えの型（版 8）。検索を返すときは、十分・戻る・コマンドの案は返さない（返したら型の不一致）。"""

    search: SearchRequest | None = None

    @model_validator(mode="after")
    def _search_alone(self) -> NextStepSearchReply:
        if self.search is not None and _acts(self):
            raise ValueError(MSG_SEARCH_AND_OTHER)
        return self


class NextStepAskSearchReply(NextStepAskReply):
    """聞ける・検索できるときの答えの型（版 8）。聞くこと・検索・コマンドの案（十分・戻る）は、どれか1つだけ。"""

    search: SearchRequest | None = None

    @model_validator(mode="after")
    def _search_alone(self) -> NextStepAskSearchReply:
        if self.search is not None and (self.questions or _acts(self)):
            raise ValueError(MSG_SEARCH_AND_OTHER)
        return self


class ProposedCommand(BaseModel):
    command: str  # 前後の空白を除いた、1行のコマンド
    reason: str


class NextStepOutput(BaseModel):
    sufficient: bool
    condition_ids: list[str]  # 十分のとき、当たる完了の条件の ID（C1 など）
    commands: list[ProposedCommand]  # 十分でないとき。最大 N 個
    send_together: bool
    dropped: int = 0  # N を超えたので落としたコマンドの数
    rejected: list[str] = []  # 案から外した理由（コードが作る文）
    leave: bool = False  # 乗り込み先から戻る（真のときコマンドは空。十分が真のときは偽。版 5）
    questions: list[AiQuestion] = Field(default_factory=list)  # 整えた「利用者に聞くこと」（版 7。あるときは、十分・戻る・コマンドは無い）
    questions_discarded: bool = False  # AI が問いを返したが、決まり（数・長さ・文字）に外れて全部捨てた（流れが、聞けない形でやり直す）
    search: SearchRequest | None = None  # 整えた「検索」（版 8。あるときは、十分・戻る・コマンドは無い）
    search_discarded: bool = False  # AI が検索を返したが、決まりに外れて捨てた（流れが、検索の口を見せずにやり直す）


def _reply_model(value: NextStepInput) -> type[NextStepReply]:
    if value.can_ask:
        return NextStepAskSearchReply if value.can_search else NextStepAskReply
    return NextStepSearchReply if value.can_search else NextStepReply


def _has_control(text: str) -> bool:
    return any(unicodedata.category(char) == "Cc" and char != "\t" for char in text)


def _hop_block(value: NextStepInput) -> DataBlock:
    """「乗り込み」の区切り。今までの1行（コードが作った文）の後ろに、依頼の機器の名前（あれば）・乗り込める機器の一覧・「ほかに N 台」を続ける（版 9）。
    どれも無いときは、今までと同じ文。名前とホストは値として渡す（関所が1つずつ伏せ字にかける）。"""
    target = value.target_device.strip()
    if not target and not value.hop_devices and value.hop_devices_omitted <= 0:
        return DataBlock(BLOCK_HOP, value.hop)  # コードが作った文（機器の文字・LLM の文は入らない）
    pieces: list[str | Value] = [value.hop]
    if target:
        pieces.extend(("\n依頼の機器：", Value(target)))
    if value.hop_devices or value.hop_devices_omitted > 0:
        pieces.append(f"\n乗り込める機器：{HOP_DEVICES_LEAD}")
        pieces.extend(device_lines(value.hop_devices, value.hop_devices_omitted))
    return DataBlock.of_pieces(BLOCK_HOP, pieces)


def run(llm: LlmPort, value: NextStepInput) -> NextStepOutput:
    rendered = render_memo(value.memo)
    condition_items = [(item.id, item.text) for item in value.conditions]
    blocks = [DataBlock.of_pieces(BLOCK_ASK, [Value(value.ask)])] if value.ask.strip() else []
    answers = answers_block(value.user_answers)
    if answers is not None:
        blocks.append(answers)  # 利用者がこれまでの問いに答えた文（信用しないデータ。関所が伏せ字を当てる）
    blocks += [
        DataBlock(BLOCK_PURPOSE, value.purpose),
        numbered_block(BLOCK_CONDITIONS, condition_items),
        DataBlock.of_pieces(BLOCK_MEMO, rendered.pieces),  # 値は関所が、番号や根拠を付ける前に1つずつ伏せ字にかける
        DataBlock(BLOCK_LIMIT, str(value.max_commands)),
        DataBlock(BLOCK_OS, value.os_kind),
    ]
    if value.hop.strip():
        blocks.append(_hop_block(value))
    if value.notice.strip():
        blocks.append(DataBlock.of_pieces(BLOCK_NOTICE, [Value(value.notice)]))
    blocks.extend(reference_blocks(value.references))  # 検索で見つけた案件資料の箇所（版 8。資料の印つきの区切り）
    reply = llm.ask(_reply_model(value), data=tuple(blocks))

    if getattr(reply, "search", None) is not None:  # 検索を返した：コマンド・十分・戻る・聞くことは無い（型の確かめで見ている）
        searched = clean_search(reply.search)  # type: ignore[attr-defined]
        return NextStepOutput(
            sufficient=False, condition_ids=[], commands=[], send_together=False,
            search=searched.search, search_discarded=searched.discarded,
        )

    asked = list(reply.questions) if isinstance(reply, NextStepAskReply) else []
    if asked:  # 聞くことを返した：コマンド・十分・戻るは無い（型の確かめで見ている）
        cleaned = clean_questions(asked)
        return NextStepOutput(
            sufficient=False, condition_ids=[], commands=[], send_together=False,
            questions=list(cleaned.questions), questions_discarded=cleaned.discarded,
        )

    if reply.sufficient:
        if not reply.condition_numbers:
            raise PartStopped(STOP_BAD_NUMBER, detail="「十分」と答えましたが、当たる完了の条件の番号がありません")
        ids = ids_from_numbers(reply.condition_numbers, condition_items)  # 一覧に無い番号はここで止まる
        return NextStepOutput(sufficient=True, condition_ids=ids, commands=[], send_together=False)

    if reply.leave:  # 戻るときはコマンドを捨てる（流れが戻る）。コマンドも挙げていたら、捨てたことをコードの文で知らせる
        said = [REJECTED_LEAVE_WITH_COMMANDS] if any(item.command.strip() for item in reply.commands) else []
        return NextStepOutput(sufficient=False, condition_ids=[], commands=[], send_together=False, rejected=said, leave=True)

    proposed: list[ProposedCommand] = []
    rejected: list[str] = []
    for item in reply.commands:
        text = item.command.strip()
        if not text:
            continue
        if "\n" in text or "\r" in text:
            if REJECTED_MULTILINE not in rejected:
                rejected.append(REJECTED_MULTILINE)
            continue
        if _has_control(text):
            if REJECTED_CONTROL not in rejected:
                rejected.append(REJECTED_CONTROL)
            continue
        proposed.append(ProposedCommand(command=text, reason=" ".join(item.reason.split())))
    dropped = max(0, len(proposed) - value.max_commands)
    proposed = proposed[: value.max_commands]
    return NextStepOutput(
        sufficient=False,
        condition_ids=[],
        commands=proposed,
        send_together=bool(reply.send_together) and len(proposed) > 1,
        dropped=dropped,
        rejected=rejected,
    )
