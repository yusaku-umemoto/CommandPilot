"""部品「報告の作成」（版 7）：目的・完了の条件・調査メモから、調査の報告を書く（ADR-0020 決定6）。

入力は、目的（purpose）・完了の条件（conditions。ID と文。1件以上）・調査メモ（memo）・利用者の答え（user_answers。版 3。REQ-73。
これまでに AI が聞いた問いへの利用者の答え。「利用者の答え」の区切りで渡す。既定は空）。メモが 8,000文字を超えていれば、
入力の時点で断る（送らない）。報告は聞かない（答えの型は変えない。分からない点は「わからなかったこと」に書く）。

LLM には、目的・完了の条件（1. 2. … の番号付き）・調査メモ（書き出した形。事実は番号付きで、ID は見せない）を、
信用しないデータの区切りに入れて渡す。LLM は番号で答え、コードが ID に直す（ADR-0020 決定3）。

返すものは、結論（conclusion）・根拠の事実の ID（fact_ids）・完了の条件ごとの ID と満たしたか（condition_results。
入力の完了の条件の順）・わからなかったこと（unknowns）・次に人がすること（next_steps。5件まで。コマンドは提案だけ）。

- 根拠の番号の確かめは、この部品が自分でする。事実の番号が調査メモに無い（0・範囲の外）、完了の条件の番号が一覧に無い・
  重なる・足りないときは、「番号が一覧に無い」で止まる（part eval では不合格）。採点の枠は変えない
- 根拠の欄の名前は evidence にしない（採点の枠は、evidence という名前の欄を「入力の文の引用」として確かめるため）
- 次に人がすることの上限は、依頼の整理と同じやり方（型の定義には書かず、受け取った後に確かめて、合わなければ関所が1回直させる）

版 4（REQ-75。ADR-0039）：資料にありそうなことを確かめる必要があり、渡された資料に無いときに限り、報告の本文の代わりに「検索」（search。検索の言葉1〜5個と
何を探すか。``parts/rag_search.py``）を返せる。入力に、参考の資料（references。「参考の資料（RAG）：<案件>／<出典>」の区切りで渡す。既定は空）と、
検索できるか（can_search。既定は偽）を足した。検索できないとき（偽）は、「検索」の欄が無い今の形を API に渡す。検索するときは、結論を空・根拠の番号・
完了の条件の答え・わからなかったこと・次に人がすることを空にする（ほかの答えとは同時に返せない。返したら型の不一致）。このときは、完了の条件の番号を確かめない。
検索の確かめ・整えはコードがし、外れたら捨てて ``search_discarded`` を立てる（流れが検索の口を見せずにやり直す）。

版 5（REQ-77）：報告を読みやすくするため、完了の条件の答え1件ごとに「根拠にした事実の番号」（fact_numbers）と「分かった値の要点」（value。IP・版などの値だけ。
無ければ空）を足した。番号は、結論の根拠と同じく、部品のコードが調査メモと突き合わせて ID に直す（無い番号は「番号が一覧に無い」で止まる）。値の要点は、コードが
120 文字で切る（直させない。呼び出しを増やさないため）。わからなかったことも 5 件までにした（次に人がすることと同じ確かめ方）。古い形の答え（この 2 つが無い）も、
既定値（空）で受ける（API へ渡す型では全欄が必須になる）。出力の完了の条件の結果に、事実の ID の並び（fact_ids）と値の要点（value）を既定値つきで足した
（logs investigate は ID と満たしたかだけを読むので、そのまま動く）。

版 6（REQ-83）：指示文だけの変更（入力・出力の型は変えない）。(1) 結論・わからなかったこと・次に人がすることの文に、この仕組みの中の言葉（調査メモ・事実の番号・
メモ上・未実施・完了の条件・この流れ）を使わせない（機器で確かめたこととして書かせる）。(2) 変更の依頼（完了の条件が「〜を変更できるかを確かめ、手順を示す」の形）のときは、
結論に確かめた結果（今の状態・入れられる見込み・要る権限）、次に人がすることに変更するコマンドと要る権限を書かせる（実行した・変更したとは書かせない）。(3) コマンドは
バッククォート3つの囲みに、1つの囲みに1行だけで書かせる（画面の［端末に入れる］ボタンの元になる。取り出しはコードがする）。

版 7（REQ-86。ADR-0042）：指示文だけの変更（入力・出力の型は変えない）。調査メモの事実の根拠のコマンドの先頭の「［前の依頼］」（同じ会話の前の依頼から引き継いだ事実）・
「［人が打った］」（人の番の間に人が打ったコマンドの結果）の意味を説明し、どちらも根拠に使ってよいこと、前の依頼の事実は前の時点のものと書くこと、人が打ったコマンドは
打ち直す必要があるときだけ「次に人がすること」に挙げることを書いた。

端末・作業記録・伏せ字は知らない（伏せ字は関所が当てる）。
"""

from __future__ import annotations

from pydantic import BaseModel, Field, StrictInt, field_validator, model_validator

from commandpilot.llm.gateway import DataBlock
from commandpilot.parts.ask_user import UserAnswer, answers_block, check_answers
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

MAX_NEXT_STEPS = 5  # Claude の判断（決定者に未確認）：次に人がすることは最大 5 件
MAX_UNKNOWNS = 5  # Claude の判断（REQ-77。決定者に未確認）：わからなかったことは最大 5 件（本当に分からない点だけを短く）
VALUE_LIMIT = 120  # 完了の条件ごとの「分かった値の要点」の長さ（コードが切る）

BLOCK_PURPOSE = "目的"
BLOCK_CONDITIONS = "完了の条件"
BLOCK_MEMO = "調査メモ"

MSG_NEXT_STEPS_COUNT = f"次に人がすることは {MAX_NEXT_STEPS} 件までで書いてください"
MSG_NEXT_STEP_EMPTY = "空の「次に人がすること」があります"
MSG_UNKNOWNS_COUNT = f"わからなかったことは {MAX_UNKNOWNS} 件までで、本当に分からない点だけを短く書いてください"


class ConditionInput(BaseModel):
    id: str  # C1・C2…（依頼の整理が付けた ID）
    text: str


class ReportInput(BaseModel):
    purpose: str
    conditions: list[ConditionInput] = Field(min_length=1)
    memo: InvestigationMemo
    user_answers: list[UserAnswer] = Field(default_factory=list)  # 利用者の答え（これまでに AI が聞いた分。版 3）
    references: list[RagReference] = Field(default_factory=list)  # 参考の資料（RAG）。流れが検索で見つけた箇所（版 4）
    can_search: bool = False  # まだ検索できるか（偽なら、検索の欄が無い形で呼ぶ。版 4）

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
    def _memo_within_limit(self) -> ReportInput:
        chars = render_memo(self.memo).chars
        if chars > MEMO_LIMIT:
            raise ValueError(f"調査メモが上限を超えています（{chars:,}文字。上限 {MEMO_LIMIT:,}文字）")
        return self


class ConditionAnswer(BaseModel):
    number: StrictInt  # 「完了の条件」の区切りの番号。true は 1 に変換されないよう、整数だけを受ける
    satisfied: bool  # 満たした（はい）か、満たしていない（いいえ）か
    fact_numbers: list[StrictInt] = Field(default_factory=list)  # この条件の根拠にした、調査メモの事実の番号（版 5。無ければ空）
    value: str = ""  # 分かった値の要点（IP・版などの値だけ。無ければ空。版 5。コードが 120 文字で切る）


class ReportReply(BaseModel):
    """LLM の答えの型。番号で答える。次に人がすることの件数は、型の定義でなく、この確かめで見る。"""

    conclusion: str
    fact_numbers: list[StrictInt]  # 結論の根拠にした、調査メモの事実の番号。true は 1 に変換されないよう、整数だけを受ける
    condition_results: list[ConditionAnswer]
    unknowns: list[str]
    next_steps: list[str]

    @field_validator("unknowns")
    @classmethod
    def _unknowns_in_range(cls, value: list[str]) -> list[str]:
        if len(value) > MAX_UNKNOWNS:
            raise ValueError(MSG_UNKNOWNS_COUNT)
        return value

    @field_validator("next_steps")
    @classmethod
    def _next_steps_in_range(cls, value: list[str]) -> list[str]:
        if len(value) > MAX_NEXT_STEPS:
            raise ValueError(MSG_NEXT_STEPS_COUNT)
        if any(not item.strip() for item in value):
            raise ValueError(MSG_NEXT_STEP_EMPTY)
        return value


class ReportSearchReply(ReportReply):
    """検索できるときの答えの型（版 4）。検索を返すときは、結論を空・ほかの欄を空の一覧にする（返したら型の不一致。関所が1回だけ直させる）。"""

    search: SearchRequest | None = None

    @model_validator(mode="after")
    def _search_alone(self) -> ReportSearchReply:
        if self.search is not None and (
            self.conclusion.strip() or self.fact_numbers or self.condition_results or self.unknowns or self.next_steps
        ):
            raise ValueError(MSG_SEARCH_AND_OTHER)
        return self


class ConditionResult(BaseModel):
    id: str  # 完了の条件の ID（C1…）
    satisfied: bool
    fact_ids: list[str] = Field(default_factory=list)  # この条件の根拠にした事実の ID（調査メモの ID。版 5）
    value: str = ""  # 分かった値の要点（120 文字まで。版 5）


class ReportOutput(BaseModel):
    conclusion: str
    fact_ids: list[str]  # 根拠にした事実の ID（F3 など。調査メモの事実の ID）
    condition_results: list[ConditionResult]  # 入力の完了の条件の順
    unknowns: list[str]
    next_steps: list[str]  # コマンドは提案だけ。この部品も流れも、ここから実行しない
    search: SearchRequest | None = None  # 整えた「検索」（版 4。あるときは、ほかの欄は空）
    search_discarded: bool = False  # AI が検索を返したが、決まりに外れて捨てた（流れが、検索の口を見せずにやり直す）


def run(llm: LlmPort, value: ReportInput) -> ReportOutput:
    rendered = render_memo(value.memo)
    condition_items = [(item.id, item.text) for item in value.conditions]
    blocks = [
        DataBlock(BLOCK_PURPOSE, value.purpose),
        numbered_block(BLOCK_CONDITIONS, condition_items),
        DataBlock.of_pieces(BLOCK_MEMO, rendered.pieces),  # 値は関所が、番号や根拠を付ける前に1つずつ伏せ字にかける
    ]
    answers = answers_block(value.user_answers)
    if answers is not None:
        blocks.append(answers)  # 利用者がこれまでの問いに答えた文（信用しないデータ。関所が伏せ字を当てる）
    blocks.extend(reference_blocks(value.references))  # 検索で見つけた案件資料の箇所（版 4。資料の印つきの区切り）
    reply = llm.ask(ReportSearchReply if value.can_search else ReportReply, data=tuple(blocks))
    if getattr(reply, "search", None) is not None:  # 検索を返した：報告の本文は無い（型の確かめで見ている）。完了の条件の番号は確かめない
        searched = clean_search(reply.search)  # type: ignore[attr-defined]
        return ReportOutput(
            conclusion="", fact_ids=[], condition_results=[], unknowns=[], next_steps=[],
            search=searched.search, search_discarded=searched.discarded,
        )
    fact_ids = ids_from_numbers(reply.fact_numbers, [(item, "") for item in rendered.fact_ids])
    answered = _condition_answers(reply.condition_results, condition_items)
    fact_items = [(item, "") for item in rendered.fact_ids]
    condition_facts = {item_id: ids_from_numbers(answer.fact_numbers, fact_items) for item_id, answer in answered.items()}  # 一覧に無い番号は止まる
    return ReportOutput(
        conclusion=reply.conclusion,
        fact_ids=fact_ids,
        condition_results=[
            ConditionResult(id=item, satisfied=answered[item].satisfied, fact_ids=condition_facts[item], value=_short_value(answered[item].value))
            for item, _text in condition_items
        ],
        unknowns=reply.unknowns,
        next_steps=reply.next_steps,
    )


def _short_value(value: str) -> str:
    text = value.strip()
    return text if len(text) <= VALUE_LIMIT else text[: VALUE_LIMIT - 1] + "…"


def _condition_answers(results: list[ConditionAnswer], items: list[tuple[str, str]]) -> dict[str, ConditionAnswer]:
    """完了の条件の番号を ID に直す。一覧に無い・重なる・足りないときは ``PartStopped``（番号が一覧に無い）。"""
    numbers = [result.number for result in results]
    ids = ids_from_numbers(numbers, items)  # 一覧に無い番号はここで止まる
    if len(ids) != len(numbers):
        raise PartStopped(STOP_BAD_NUMBER, detail="完了の条件の番号が重なっています")
    if len(ids) != len(items):
        raise PartStopped(STOP_BAD_NUMBER, detail="完了の条件の番号が足りません（全部の条件について答える必要があります）")
    return dict(zip(ids, results, strict=True))
