"""AI が利用者に聞くことの、共通の型と確かめ（ADR-0038 決定1・2・3。REQ-73）。

依頼の整理（intake）と次の一手（next_step）が、目的・コマンドの案の代わりに「利用者に聞くこと」を返せる。この部品の層の共通の道具は次の3つ。

- AI が返す問いの型（``AiQuestion``）：問いの文・選択肢（文の並び）・おすすめ（選択肢の番号。1から。無ければ null）
- コードが問いを確かめて整える処理（``clean_questions``）。AI の文なので、決まりに外れたものはコードが落とす
- 利用者の答え（``UserAnswer``）と、それを「利用者の答え」の区切りのデータにする処理（``answers_block``）

決まり（長さの上限は Claude の判断で、決定者には未確認）：

- 問いは3つまで（4つ目から落とす）。選択肢は2〜5個（前後の空白を除き、空の選択肢と同じ文の重なりは落とす。6つ目から落とす）
- 問いを1つ丸ごと捨てる：問いの文が空・200文字を超える・制御文字を含む、選択肢のどれかが100文字を超える・制御文字を含む、残った選択肢が2つ未満
- 制御文字は、Unicode の分類 Cc（改行・タブを含む）・Cf（見えない書式の文字）・Zl・Zp（行・段落の区切り）
- おすすめは、落とした選択肢に合わせて付け直す。範囲の外か、指した選択肢を落としたときは無しにする
- 1つも残らなければ「問い全体を捨てた」（``discarded``）の印を立てる。流れは、聞かずに進ませる
- 「その他（自由に書く）」は AI の答えには入れない。表示する側（画面・端末）が必ず付ける（``OTHER_LABEL``）
- 利用者が「その他」に書く文は500文字まで

端末・作業記録・伏せ字は知らない（伏せ字は関所が当てる。部品の層なので safety は import しない）。
"""

from __future__ import annotations

import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass

from pydantic import BaseModel, StrictInt, field_validator

from commandpilot.llm.gateway import DataBlock, Value

MAX_QUESTIONS = 3  # 1回に聞く問いの数（決定2）
MIN_CHOICES = 2  # 1つの問いの選択肢の数（決定2）
MAX_CHOICES = 5
MAX_QUESTION_CHARS = 200  # Claude の判断（決定者に未確認）：問いの文の長さ
MAX_CHOICE_CHARS = 100  # Claude の判断（決定者に未確認）：選択肢1つの長さ
MAX_OTHER_CHARS = 500  # Claude の判断（決定者に未確認）：利用者が「その他」に書く文の長さ
MAX_USER_ANSWERS = 9  # 3問 × 3回（1つの作業で聞く回数の上限と合わせる）

OTHER_LABEL = "その他（自由に書く）"  # どの問いにも、表示する側が付ける（AI の答えには入れない）
RECOMMENDED_MARK = "（おすすめ）"

BLOCK_USER_ANSWERS = "利用者の答え"

_CONTROL_CATEGORIES = frozenset({"Cc", "Cf", "Zl", "Zp"})


def has_control(text: str) -> bool:
    """制御文字（Cc・Cf・Zl・Zp。改行・タブ・見えない書式の文字・行と段落の区切りを含む）を含むか。"""
    return any(unicodedata.category(char) in _CONTROL_CATEGORIES for char in text)


class AiQuestion(BaseModel):
    """問い1つ。AI が返す形と、コードが整えた後の形で同じ。recommended は選択肢の番号（1から）か None（整えた後は範囲の中だけ）。"""

    text: str
    choices: list[str]
    recommended: StrictInt | None = None


@dataclass(frozen=True)
class CleanedQuestions:
    """整えた問い。discarded は、AI が問いを返したのに1つも残らなかった（決まりに外れて、全部捨てた）印。"""

    questions: tuple[AiQuestion, ...]
    discarded: bool


def clean_questions(raw: Sequence[AiQuestion]) -> CleanedQuestions:
    """AI の問いを確かめて整える（決まりはこのファイルの冒頭）。"""
    kept: list[AiQuestion] = []
    for item in raw:
        cleaned = _clean_one(item)
        if cleaned is not None and len(kept) < MAX_QUESTIONS:
            kept.append(cleaned)
    return CleanedQuestions(tuple(kept), discarded=bool(raw) and not kept)


def _clean_one(item: AiQuestion) -> AiQuestion | None:
    text = item.text.strip()
    if not text or len(text) > MAX_QUESTION_CHARS or has_control(text):
        return None
    texts: list[str] = []
    origins: list[int] = []  # 残した選択肢の、元の番号（0から）
    seen: set[str] = set()
    for index, choice in enumerate(item.choices):
        value = choice.strip()
        if not value:
            continue
        if len(value) > MAX_CHOICE_CHARS or has_control(value):
            return None  # 選択肢のどれかが長すぎる・制御文字を含む：問いごと捨てる
        if value in seen or len(texts) >= MAX_CHOICES:
            continue
        seen.add(value)
        texts.append(value)
        origins.append(index)
    if len(texts) < MIN_CHOICES:
        return None
    recommended: int | None = None
    if item.recommended is not None and 1 <= item.recommended <= len(item.choices):
        picked = item.recommended - 1
        if picked in origins:
            recommended = origins.index(picked) + 1
    return AiQuestion(text=text, choices=texts, recommended=recommended)


class UserAnswer(BaseModel):
    """利用者の答え1つ。question は問いの文、answer は選んだ選択肢の文か「その他」に書いた文、other は「その他」か。"""

    question: str
    answer: str
    other: bool = False

    @field_validator("question")
    @classmethod
    def _question_ok(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("問いの文が空です")
        if len(value) > MAX_QUESTION_CHARS or has_control(value):
            raise ValueError("問いの文が長すぎるか、制御文字を含みます")
        return value

    @field_validator("answer")
    @classmethod
    def _answer_ok(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("答えが空です")
        if len(value) > MAX_OTHER_CHARS or has_control(value):
            raise ValueError("答えが長すぎるか、制御文字を含みます")
        return value


def check_answers(value: list[UserAnswer]) -> list[UserAnswer]:
    """部品の入力の確かめ：件数は9件まで。"""
    if len(value) > MAX_USER_ANSWERS:
        raise ValueError(f"利用者の答えは{MAX_USER_ANSWERS}件までです")
    return value


def answers_block(answers: Sequence[UserAnswer]) -> DataBlock | None:
    """「利用者の答え」の区切り（信用しないデータ）。答えが無ければ None（区切りを付けない）。

    形は「問い1：…／答え：…」（「その他」は「答え（その他）：…」）。問いの文と答えの文は、1つずつ伏せ字にかける値（``Value``）で渡す
    （依頼の文の区切りと同じやり方。関所は整形の前の値に伏せ字をかける）。
    """
    if not answers:
        return None
    pieces: list[str | Value] = []
    for number, item in enumerate(answers, start=1):
        if number > 1:
            pieces.append("\n")
        label = "答え（その他）：" if item.other else "答え："
        pieces.extend((f"問い{number}：", Value(item.question), f"\n{label}", Value(item.answer)))
    return DataBlock.of_pieces(BLOCK_USER_ANSWERS, pieces)


__all__ = [
    "BLOCK_USER_ANSWERS",
    "MAX_CHOICES",
    "MAX_CHOICE_CHARS",
    "MAX_OTHER_CHARS",
    "MAX_QUESTIONS",
    "MAX_QUESTION_CHARS",
    "MAX_USER_ANSWERS",
    "MIN_CHOICES",
    "OTHER_LABEL",
    "RECOMMENDED_MARK",
    "AiQuestion",
    "CleanedQuestions",
    "UserAnswer",
    "answers_block",
    "check_answers",
    "clean_questions",
    "has_control",
]
