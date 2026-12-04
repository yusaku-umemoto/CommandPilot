"""部品「依頼の整理」（版 8）：利用者の文を、目的（1文）・完了の条件の一覧・種類（調査／変更）に分ける（ADR-0020 決定6）。

入力は、利用者の文（user_text）・対象の種類（target_kind。device＝機器、log＝ログ）・対象の名前の一覧（targets。機器名か
ログのファイル名）。返すものは、目的（purpose）・完了の条件（conditions。ID は C1・C2… をコードが順に付ける）・
種類（kind。investigate＝調査、change＝変更）。

- 完了の条件は1〜5件（``MAX_CONDITIONS``）。この上限は、LLM に渡す型の定義（JSON Schema）には書かない
  （Anthropic の API の型を渡す機能は件数の上限 maxItems を受け付けず、400 のエラーになるため）。
  答えを受け取った後の型の確かめ（pydantic の検証）で見る。合わなければ関所が1回だけ直させ、それでも合わなければ「失敗」で止まる。
  誤りの文は決まった文だけで、入力の値は入れない
- 対象がログのとき、答えの型の種類は investigate だけに絞る（``LogIntakeReply``）。API の型の定義でも調査しか選べず、
  それでも change が返れば型の不一致として1回の直しの後に止まる（部品の枠に新しい止まり方を足さない）
- 利用者の文と対象は、信用しないデータとして区切りに入れて渡す（指示文は版で固定するため）

版 3（REQ-73。ADR-0038）：依頼だけでは完了の条件を決められない・範囲が分からないときに限り、目的と完了の条件の代わりに「利用者に聞くこと」
（questions。問いの文・選択肢・おすすめ。``parts/ask_user.py``）を返せる。入力に、利用者の答え（user_answers。「利用者の答え」の区切りで渡す。
既定は空）と、聞けるか（can_ask。既定は真）を足した。

- どちらか一方だけ：聞くときは、目的を空・完了の条件を空にする。聞かないときは今までどおり（目的1文・条件1〜5件）。両方返した・どちらも無いときは、
  型の不一致（関所が1回だけ直させ、それでも合わなければ「失敗」）
- 聞けないとき（can_ask が偽）は、「聞くこと」の欄が無い今の形を API に渡す（型の決まりの上で、AI はもう聞けない）。機器向け・ログ向けのそれぞれに、
  聞ける形（``IntakeAskReply``・``LogIntakeAskReply``）と聞けない形（``IntakeReply``・``LogIntakeReply``）がある
- 問いの確かめ・整え（3つまで・選択肢2〜5個・長さ・制御文字）はコードがする。1つも残らなければ ``questions_discarded`` を立てる
  （流れが、聞けない形でやり直す）
- 欄の無い今の答えも読める（questions の既定は空）

版 4（REQ-75。ADR-0039）：機器の設定値・設計の値・手順など資料にありそうなことを確かめる必要があり、渡された資料に無いときだけ、目的と完了の条件の代わりに
「検索」（search。検索の言葉1〜5個と何を探すか。``parts/rag_search.py``）を返せる。入力に、参考の資料（references。「参考の資料（RAG）：<案件>／<出典>」の
区切りで渡す。既定は空）と、検索できるか（can_search。既定は偽）を足した。

- 検索するときは、目的・完了の条件・聞くことを空にする（ほかの答えとは同時に返せない。返したら型の不一致で、関所が1回だけ直させる）
- 検索できないとき（can_search が偽）は、「検索」の欄が無い形を API に渡す。対象がログのときは、検索の欄の無い形だけ（ログの調査は検索しない）
- 検索の確かめ・整え（数・長さ・制御文字・重なり）はコードがする。外れたら捨てて ``search_discarded`` を立てる（流れが、検索の口を見せずにやり直す）

版 5（REQ-79）：「Ubuntu へ SSH して調べて」のように、依頼が機器一覧の別の機器を調べることのとき、目的と完了の条件をその機器のこととして書かせ、その機器の名前を
「調べる機器の名前」（target_device）で返せる。入力に、乗り込める機器の一覧（hop_devices。名前・機種・ホスト。parts/hop_list.py）と、上限で載せなかった台数
（hop_devices_omitted）を足した（どちらも既定は空。一覧があるときだけ区切り「乗り込める機器」を付ける。名前とホストは値として渡すので、関所が1つずつ伏せ字にかける）。

- 「調べる機器の名前」は機器向けの4つの答えの型にだけある（ログ向けには無い）。今の機器のこと（か、一覧に無い）なら空。欄の無い今の答えも読める（既定は空）
- コードが整える：前後の空白を除き、制御文字を含む・200文字を超える値は空にする。一覧の名前と合うかの確かめは流れがする（ここは一覧の中身を見ない）

版 7（REQ-83）：種類が change（変更）のとき、この AI は調べるだけで機器を変えないので、目的を「〜を変更できるかを確かめ、手順を示す」の形に、完了の条件を
「読み取りのコマンドだけで確かめられること」（今入っているか・入れられる見込み・要る権限・手順を示せるか）にさせる。変えた後でしか満たせない条件を書かせない（変更の依頼で
調査が終わらなかったため）。変更の見分け方の言い回し（入れて・消して・再起動して…）を足した。答えの型・入力の型は変えない（指示文だけの変更）。

版 8（REQ-86。ADR-0042）：同じ会話の続けての質問のため、入力に「前の依頼」（previous_request）を足した。中身は、前の依頼の文・目的・完了の条件（満たしたか）・調べた機器
（**コードが作る**。前の作業の記録と報告から）。「前の依頼」の区切りで渡す（既定は無し＝区切りを付けない今と同じ形。依頼・目的・完了の条件・機器の名前は値として渡すので、
関所が1つずつ伏せ字にかける）。指示文は、続けての質問のとき新しい質問に答えるための目的と完了の条件を作らせ、前の完了の条件は参考にしてよいが、前の事実で分かることは
条件に入れ直さないようにさせる。答えの型は変えない。

端末・作業記録・伏せ字は知らない（伏せ字は関所が当てる）。
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from commandpilot.llm.gateway import DataBlock, Value
from commandpilot.parts.ask_user import AiQuestion, UserAnswer, answers_block, check_answers, clean_questions, has_control
from commandpilot.parts.hop_list import BLOCK_HOP_DEVICES, HOP_DEVICES_LEAD, HopDeviceItem, device_lines
from commandpilot.parts.rag_search import (
    MSG_SEARCH_AND_OTHER,
    RagReference,
    SearchRequest,
    check_references,
    clean_search,
    reference_blocks,
)
from commandpilot.parts.runtime import LlmPort

MAX_CONDITIONS = 5  # Claude の判断（決定者に未確認）：完了の条件は最大 5 件
MAX_TARGET_DEVICE_CHARS = 200  # Claude の判断：「調べる機器の名前」の長さ（これを超える・制御文字を含む値は空にする）

TARGET_DEVICE = "device"
TARGET_LOG = "log"
KIND_INVESTIGATE = "investigate"
KIND_CHANGE = "change"

BLOCK_USER_TEXT = "利用者の文"
BLOCK_TARGET = "対象"
_TARGET_LABEL = {TARGET_DEVICE: "機器", TARGET_LOG: "ログ"}

MSG_PURPOSE_EMPTY = "目的が空です。1文で書いてください"
MSG_CONDITIONS_COUNT = f"完了の条件は1〜{MAX_CONDITIONS}件で書いてください"
MSG_CONDITION_EMPTY = "空の完了の条件があります"
MSG_ASK_AND_ANSWER = "聞くときは、目的と完了の条件を空にしてください（目的・完了の条件と、聞くことは、どちらか一方だけ返します）"


class PreviousCondition(BaseModel):
    """前の依頼の完了の条件1件（文と、満たしたか）。"""

    id: str
    text: str
    satisfied: bool = False


class PreviousRequest(BaseModel):
    """同じ会話の前の依頼の要点（版 8。コードが作る）。"""

    ask: str  # 前の依頼の文
    purpose: str = ""  # 前の依頼の目的
    conditions: list[PreviousCondition] = Field(default_factory=list)  # 前の完了の条件と、満たしたか
    devices: list[str] = Field(default_factory=list)  # 調べた機器（依頼の機器と、乗り込んだ機器）


BLOCK_PREVIOUS = "前の依頼"


def previous_pieces(previous: PreviousRequest) -> list[str | Value]:
    """「前の依頼」の区切りの本文を、整形の文と値（依頼・目的・条件の文・機器の名前）に分けた並びで作る。"""
    pieces: list[str | Value] = ["依頼：", Value(previous.ask)]
    if previous.purpose.strip():
        pieces.extend(("\n目的：", Value(previous.purpose)))
    if previous.conditions:
        pieces.append("\n完了の条件：")
        for item in previous.conditions:
            pieces.extend((f"\n- {item.id}（{'満たした' if item.satisfied else '満たしていない'}）：", Value(item.text)))
    if previous.devices:
        pieces.append("\n調べた機器：")
        for name in previous.devices:
            pieces.extend(("\n- ", Value(name)))
    return pieces


class IntakeInput(BaseModel):
    user_text: str  # 利用者の文
    target_kind: Literal["device", "log"]  # 対象の種類。機器か、ログのファイルか
    targets: list[str] = Field(min_length=1)  # 機器名またはログのファイル名の一覧
    user_answers: list[UserAnswer] = Field(default_factory=list)  # 利用者の答え（これまでに聞いた分。版 3）
    can_ask: bool = True  # まだ聞けるか（偽なら、聞くことの欄が無い形で呼ぶ。版 3）
    references: list[RagReference] = Field(default_factory=list)  # 参考の資料（RAG）。流れが検索で見つけた箇所（版 4）
    can_search: bool = False  # まだ検索できるか（偽なら、検索の欄が無い形で呼ぶ。版 4）
    hop_devices: list[HopDeviceItem] = Field(default_factory=list)  # 乗り込める機器の一覧（流れがコードで作る。空なら区切りを付けない。版 5）
    hop_devices_omitted: int = Field(default=0, ge=0)  # 上限で一覧に載せなかった台数（版 5）
    previous_request: PreviousRequest | None = None  # 同じ会話の前の依頼の要点（流れがコードで作る。None なら区切りを付けない。版 8）

    @field_validator("references")
    @classmethod
    def _references_in_range(cls, value: list[RagReference]) -> list[RagReference]:
        return check_references(value)

    @field_validator("user_text")
    @classmethod
    def _user_text_not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("利用者の文が空です")
        return value

    @field_validator("targets")
    @classmethod
    def _targets_not_blank(cls, value: list[str]) -> list[str]:
        if any(not item.strip() for item in value):
            raise ValueError("空の対象の名前があります")
        return value

    @field_validator("user_answers")
    @classmethod
    def _answers_in_range(cls, value: list[UserAnswer]) -> list[UserAnswer]:
        return check_answers(value)


def _check_purpose(value: str) -> str:
    if not value.strip():
        raise ValueError(MSG_PURPOSE_EMPTY)
    return value


def _check_conditions(value: list[str]) -> list[str]:
    if not 1 <= len(value) <= MAX_CONDITIONS:
        raise ValueError(MSG_CONDITIONS_COUNT)
    if any(not item.strip() for item in value):
        raise ValueError(MSG_CONDITION_EMPTY)
    return value


class _ReplyCore(BaseModel):
    """聞けないときの答えの型の共通部分（機器向け・ログ向け）。完了の条件の件数は、型の定義でなく、この確かめで見る（型の不一致になり、関所が1回直させる）。"""

    purpose: str
    conditions: list[str]
    kind: Literal["investigate", "change"]

    @field_validator("purpose")
    @classmethod
    def _purpose_not_blank(cls, value: str) -> str:
        return _check_purpose(value)

    @field_validator("conditions")
    @classmethod
    def _conditions_in_range(cls, value: list[str]) -> list[str]:
        return _check_conditions(value)


class IntakeReply(_ReplyCore):
    """LLM の答えの型（機器向け。聞けないとき。聞くことの欄が無い）。"""

    target_device: str = ""  # 調べる機器の名前（一覧の名前。今の機器のことなら空。版 5。欄の無い答えは空として読む）


class LogIntakeReply(_ReplyCore):
    """対象がログのときの答えの型（聞けないとき）。種類は調査だけ。「調べる機器の名前」の欄は無い。"""

    kind: Literal["investigate"]  # type: ignore[assignment]  # 型を狭める（API の型の定義でも調査しか選べなくする）


class _AskCore(BaseModel):
    """聞けるときの答えの型の共通部分（機器向け・ログ向け。版 3）。目的・完了の条件と、聞くことは、どちらか一方だけ返す。

    聞くとき（questions が空でない）は、目的を空・完了の条件を空にする。聞かないときは今までどおり。両方・どちらも無いは型の不一致。
    欄の無い今の答えも読める（questions の既定は空。API に渡す形では必須の欄になる）。
    """

    purpose: str
    conditions: list[str]
    kind: Literal["investigate", "change"]
    questions: list[AiQuestion] = Field(default_factory=list)

    @model_validator(mode="after")
    def _one_of(self) -> _AskCore:
        if self.questions:
            if self.purpose.strip() or self.conditions:
                raise ValueError(MSG_ASK_AND_ANSWER)
        else:
            _check_purpose(self.purpose)
            _check_conditions(self.conditions)
        return self


class IntakeAskReply(_AskCore):
    """LLM の答えの型（機器向け。聞けるとき。版 3）。"""

    target_device: str = ""  # 調べる機器の名前（版 5）


class LogIntakeAskReply(_AskCore):
    """対象がログのときの答えの型（聞けるとき）。種類は調査だけ。"""

    kind: Literal["investigate"]  # type: ignore[assignment]


class IntakeSearchReply(BaseModel):
    """LLM の答えの型（機器向け。聞けない・検索できるとき。版 4）。検索を返すときは、目的・完了の条件を空にする（返したら型の不一致）。"""

    purpose: str
    conditions: list[str]
    kind: Literal["investigate", "change"]
    search: SearchRequest | None = None
    target_device: str = ""  # 調べる機器の名前（版 5）

    @model_validator(mode="after")
    def _one_of(self) -> IntakeSearchReply:
        if self.search is not None:
            if self.purpose.strip() or self.conditions:
                raise ValueError(MSG_SEARCH_AND_OTHER)
        else:
            _check_purpose(self.purpose)
            _check_conditions(self.conditions)
        return self


class IntakeAskSearchReply(BaseModel):
    """LLM の答えの型（機器向け。聞ける・検索できるとき。版 4）。目的・完了の条件・聞くこと・検索は、どれか1つだけ。"""

    purpose: str
    conditions: list[str]
    kind: Literal["investigate", "change"]
    questions: list[AiQuestion] = Field(default_factory=list)
    search: SearchRequest | None = None
    target_device: str = ""  # 調べる機器の名前（版 5）

    @model_validator(mode="after")
    def _one_of(self) -> IntakeAskSearchReply:
        if self.questions and self.search is not None:
            raise ValueError(MSG_SEARCH_AND_OTHER)
        if self.questions:
            if self.purpose.strip() or self.conditions:
                raise ValueError(MSG_ASK_AND_ANSWER)
        elif self.search is not None:
            if self.purpose.strip() or self.conditions:
                raise ValueError(MSG_SEARCH_AND_OTHER)
        else:
            _check_purpose(self.purpose)
            _check_conditions(self.conditions)
        return self


class Condition(BaseModel):
    id: str  # C1・C2…。コードが付ける
    text: str


class IntakeOutput(BaseModel):
    purpose: str  # 聞くとき（questions が空でない）・検索するときは空
    conditions: list[Condition]  # 聞くとき・検索するときは空
    kind: Literal["investigate", "change"]
    questions: list[AiQuestion] = Field(default_factory=list)  # 整えた「利用者に聞くこと」（版 3。聞かないときは空）
    questions_discarded: bool = False  # AI が問いを返したが、決まり（数・長さ・文字）に外れて全部捨てた（流れが、聞けない形でやり直す）
    search: SearchRequest | None = None  # 整えた「検索」（版 4。検索しないときは None）
    search_discarded: bool = False  # AI が検索を返したが、決まりに外れて捨てた（流れが、検索の口を見せずにやり直す）
    target_device: str = ""  # 整えた「調べる機器の名前」（版 5。今の機器のこと・ログ向け・聞く・検索するときは空。一覧の名前と合うかは流れが確かめる）


def clean_target_device(value: object) -> str:
    """AI の「調べる機器の名前」を整える：前後の空白を除き、制御文字を含む・200文字を超える値は空にする。"""
    if not isinstance(value, str):
        return ""
    text = value.strip()
    if not text or len(text) > MAX_TARGET_DEVICE_CHARS or has_control(text):
        return ""
    return text


def _reply_model(value: IntakeInput) -> type[BaseModel]:
    if value.target_kind == TARGET_LOG:  # ログの調査は検索しない
        return LogIntakeAskReply if value.can_ask else LogIntakeReply
    if value.can_ask:
        return IntakeAskSearchReply if value.can_search else IntakeAskReply
    return IntakeSearchReply if value.can_search else IntakeReply


def run(llm: LlmPort, value: IntakeInput) -> IntakeOutput:
    target_pieces: list[str | Value] = [f"種類：{_TARGET_LABEL[value.target_kind]}"]
    for name in value.targets:  # 名前は関所が、「- 」を付ける前に伏せ字にかける
        target_pieces.extend(("\n- ", Value(name)))
    blocks = [DataBlock(BLOCK_USER_TEXT, value.user_text), DataBlock.of_pieces(BLOCK_TARGET, target_pieces)]
    answers = answers_block(value.user_answers)
    if answers is not None:
        blocks.append(answers)  # 利用者がこれまでの問いに答えた文（信用しないデータ。関所が伏せ字を当てる）
    if value.hop_devices:  # 乗り込める機器の一覧（版 5。コードが作った一覧。名前とホストは値として、関所が1つずつ伏せ字にかける）
        blocks.append(DataBlock.of_pieces(BLOCK_HOP_DEVICES, [HOP_DEVICES_LEAD, *device_lines(value.hop_devices, value.hop_devices_omitted)]))
    if value.previous_request is not None:  # 続けての質問（版 8）：前の依頼の要点（コードが作った文。値は関所が1つずつ伏せ字にかける）
        blocks.append(DataBlock.of_pieces(BLOCK_PREVIOUS, previous_pieces(value.previous_request)))
    blocks.extend(reference_blocks(value.references))  # 検索で見つけた案件資料の箇所（版 4。資料の印つきの区切り）
    reply = llm.ask(_reply_model(value), data=tuple(blocks))
    searched = clean_search(getattr(reply, "search", None))
    if getattr(reply, "search", None) is not None:  # 検索を返した：目的・完了の条件・聞くことは無い（型の確かめで見ている）
        return IntakeOutput(purpose="", conditions=[], kind=reply.kind, search=searched.search, search_discarded=searched.discarded)
    asked = list(getattr(reply, "questions", []))
    if asked:  # 聞くことを返した：目的・完了の条件は無い（型の確かめで、空であることを見ている）
        cleaned = clean_questions(asked)
        return IntakeOutput(
            purpose="", conditions=[], kind=reply.kind, questions=list(cleaned.questions), questions_discarded=cleaned.discarded
        )
    return IntakeOutput(
        purpose=reply.purpose,
        conditions=[Condition(id=f"C{number}", text=text) for number, text in enumerate(reply.conditions, start=1)],
        kind=reply.kind,
        target_device=clean_target_device(getattr(reply, "target_device", "")),
    )
