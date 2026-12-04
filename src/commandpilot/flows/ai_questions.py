"""AI が利用者に聞くときの、聞いてやり直すまでの手順（ADR-0038 決定1・2・3・4・5。REQ-73）。

機器の調査（``investigate.py``）とログだけの調査（``logs_investigate.py``）の両方が、依頼の整理（調べる前）と次の一手（調べる途中）を呼ぶときに、
この中で呼ぶ。部品は聞くことを返せる（``parts/ask_user.py``）。この手順がするのは、次のこと。

① 聞けるか（もう聞かない印が無いこと）と、これまでの答えを入力に入れて部品を呼ぶ
② 問いが無ければ、そのまま進む
③ 問いが全部捨てられたとき（数・長さ・文字の決まりに外れた）：「聞けなかった点」を残し、「聞けない」で同じ部品をもう1回呼ぶ（聞いた回数に数えない）
④ 3回聞いたあとの4回目の問いが来たとき：問いの文を「聞けなかった点」として残し、もう聞かない印を立て、「聞けない」で同じ部品をもう1回呼ぶ。
   印を立てた後の呼び出しは、全部「聞けない」で呼ぶ（欄の無い答えの型を渡すので、AI はもう聞けない）
⑤ それ以外は人に聞く。答えを受けたら、回数を1つ増やし、答えを一覧に足してもう一度呼ぶ（部品を呼び直すだけで、周の数は増やさない）。
   答えの一覧は、その後に呼ぶ依頼の整理・次の一手・報告の全部に渡す（流れが ``answers`` を使う）

答えを得られなかったとき（人がいない・中止・読めない答え）は ``Unanswered`` を返す。流れが「人の判断が要る」で止める（問いの中身を結果に入れる）。
中止（``check_stop`` が例外を出す）のときは、ここでは何も送らずに外へ出す（答えの後に LLM へは何も送らない）。

人の答えを待つ時間は、どの上限にも数えない（時計を見ない。ADR-0019 決定3）。作業記録の文は、書く口（``record``）が伏せ字を当てる。
問いと選択肢は、人に見せる前にも伏せ字を当てる（``mask``）。
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Final, Protocol

from commandpilot.flows import progress as pg
from commandpilot.flows.human import (
    ASK_KIND,
    AiAnswer,
    AiQuestionSet,
    AskedQuestion,
    HumanPort,
)
from commandpilot.parts.ask_user import MAX_OTHER_CHARS, AiQuestion, UserAnswer, has_control
from commandpilot.parts.runtime import PartDone, PartHalted

MAX_ASKS: Final = 3  # 1つの作業で人に聞く回数（調べる前と途中を合わせて。ADR-0038 決定2）

SKIPPED_INVALID: Final = "invalid"  # 作業記録 ai_question_skipped の reason：問いが決まりに外れて全部捨てた
SKIPPED_LIMIT: Final = "limit"  # 同：回数の上限で聞かなかった

UNASKED_PREFIX: Final = "聞けなかった点："
UNASKED_INVALID: Final = UNASKED_PREFIX + "AI の問いが決まり（数・長さ・文字）に合わず、聞けませんでした"
UNASKED_LIMIT_TEMPLATE: Final = UNASKED_PREFIX + "聞ける回数（{limit}回）を超えたため、聞けませんでした。AI の問い：{text}"
UNANSWERED_BEFORE: Final = "AI が依頼について質問しましたが、答えを得られなかったため調べていません"
UNANSWERED_DURING: Final = "AI が調べる途中で質問しましたが、答えを得られなかったため、そこで止まりました"
STOPPED_NO_ANSWER_TEXT: Final = "AI の質問に答えられる人がいないため停止しました"


class _Output(Protocol):
    questions: list[AiQuestion]
    questions_discarded: bool


Call = Callable[[list[UserAnswer], bool], PartDone | PartHalted]


@dataclass(frozen=True)
class Unanswered:
    """答えを得られなかった。questions は、答えを待っていた問い（伏せ字の後。結果に入れる）。"""

    phase: str
    number: int
    questions: tuple[AskedQuestion, ...]


@dataclass
class AiQuestioner:
    """1つの作業の、AI の質問の帳面と手順。流れが作業1つにつき1つ持つ。"""

    human: HumanPort
    mask: Callable[[str], str]
    record: Callable[..., None]  # (event, **fields)。流れの作業記録の書き口（伏せ字を当てて書く）
    notify: Callable[[pg.Progress], None]
    check_stop: Callable[[], None]
    human_turn: Callable[[], bool] | None = None  # REQ-86：［手動で操作］が押されていたら、人の番に入って待ち、戻ったら真（中止・閉じたなら例外で止める）。渡さなければ見ない
    asked: int = 0  # 人に聞いた回数
    closed: bool = False  # もう聞かない印
    answers: list[UserAnswer] = field(default_factory=list)  # これまでの利用者の答え
    unasked: list[str] = field(default_factory=list)  # 聞けなかった点（報告に入れる文。頭に「聞けなかった点：」が付いている）
    waiting: Unanswered | None = None  # 答えを得られなかった問い（結果に入れる）

    @property
    def can_ask(self) -> bool:
        return not self.closed

    def run(self, phase: str, call: Call) -> PartDone | PartHalted | Unanswered:
        """部品を呼び、聞かれたら人に聞いてやり直す。部品の結果か、答えを得られなかった印を返す。"""
        while True:
            result = call(list(self.answers), self.can_ask)
            if isinstance(result, PartHalted):
                return result
            output: _Output = result.output  # type: ignore[assignment]
            if not output.questions and not output.questions_discarded:
                return result  # 聞かずに進む
            if output.questions_discarded:  # ③ 決まりに外れて全部捨てた。この回は数えず、聞けない形でやり直す（欄の無い型なので、また聞くことは無い）
                self.record("ai_question_skipped", phase=phase, reason=SKIPPED_INVALID)
                self.unasked.append(UNASKED_INVALID)
                return call(list(self.answers), False)
            if self.asked >= MAX_ASKS:  # ④ 4回目の問い。問いの文を「聞けなかった点」として残し、以後は聞けない形で呼ぶ
                text = " / ".join(item.text for item in output.questions)
                self.record("ai_question_skipped", phase=phase, reason=SKIPPED_LIMIT, text=text, limit=MAX_ASKS)
                self.unasked.append(UNASKED_LIMIT_TEMPLATE.format(limit=MAX_ASKS, text=self.mask(text)))
                self.closed = True
                return call(list(self.answers), False)
            outcome = self._ask_human(phase, tuple(output.questions))
            if isinstance(outcome, Unanswered):
                self.waiting = outcome
                return outcome
            # 答えを受けた：回数を数え、答えを足して、同じ部品をやり直す

    # ---- 人に聞く ----

    def _ask_human(self, phase: str, questions: tuple[AiQuestion, ...]) -> Unanswered | None:
        number = self.asked + 1
        shown = tuple(
            AskedQuestion(self.mask(item.text), tuple(self.mask(choice) for choice in item.choices), item.recommended) for item in questions
        )
        asking = AiQuestionSet(phase, number, shown)
        self.record(
            "human_asked", question=ASK_KIND, phase=phase, number=number,
            questions=[{"text": item.text, "choices": list(item.choices), "recommended": item.recommended} for item in shown],
        )
        self.notify(pg.AiQuestionProgress(pg.AI_QUESTION_ASKED, phase, number, tuple(item.text for item in shown)))
        while True:
            try:
                given = self.human.ask_ai_questions(asking)
            except Exception:  # noqa: BLE001 - 口の誤りは「答えなし」（答えを作らない）
                given = None
            self.check_stop()  # 中止で問いが取り消されたなら、「答えなし」ではなく中断で終える（答えの後に LLM へは何も送らない）
            if given is None and self.human_turn is not None and self.human_turn():
                continue  # 問いの最中に［手動で操作］が押された：人の番から戻ったら、同じ問いをもう一度出す
            break
        accepted = check_answers(questions, given) if given is not None else None
        if accepted is None:
            self.record("human_answered", question=ASK_KIND, phase=phase, number=number, answer="none", answers=[])
            self.notify(pg.AiQuestionProgress(pg.AI_QUESTION_UNANSWERED, phase, number, tuple(item.text for item in shown)))
            return Unanswered(phase, number, shown)
        assert given is not None
        self.record(
            "human_answered", question=ASK_KIND, phase=phase, number=number, answer="answered",
            answers=[{"choice": item.choice} if item.choice is not None else {"other": item.other} for item in given],
        )
        self.notify(
            pg.AiQuestionProgress(
                pg.AI_QUESTION_ANSWERED, phase, number, tuple(item.text for item in shown), tuple(self.mask(answer_text(shown_item, item)) for shown_item, item in zip(shown, given, strict=True))
            )
        )
        self.asked = number
        self.answers.extend(accepted)
        return None


def check_answers(questions: Sequence[AiQuestion], given: Sequence[AiAnswer]) -> list[UserAnswer] | None:
    """人の答えを確かめて、部品へ渡す形（``UserAnswer``）にする。合わなければ None（「答えなし」と同じに扱う）。

    数が問いと同じ・選んだ番号が範囲の中（真偽値でない整数）・「その他」の文が空でなく500文字以内で制御文字が無いこと。
    """
    if len(given) != len(questions):
        return None
    answers: list[UserAnswer] = []
    for question, item in zip(questions, given, strict=True):
        if not isinstance(item, AiAnswer):
            return None
        if item.choice is not None:
            if isinstance(item.choice, bool) or not isinstance(item.choice, int) or not 1 <= item.choice <= len(question.choices):
                return None
            answers.append(UserAnswer(question=question.text, answer=question.choices[item.choice - 1], other=False))
        else:
            text = item.other
            if not isinstance(text, str) or not text.strip() or len(text) > MAX_OTHER_CHARS or has_control(text):
                return None
            answers.append(UserAnswer(question=question.text, answer=text.strip(), other=True))
    return answers


def answer_text(question: AskedQuestion, answer: AiAnswer) -> str:
    """進み具合に出す答えの文（伏せ字を当てた問いから作る。「その他」はそう分かるようにする）。"""
    if answer.choice is not None:
        return question.choices[answer.choice - 1]
    return f"（その他）{answer.other or ''}"


__all__ = [
    "MAX_ASKS",
    "SKIPPED_INVALID",
    "SKIPPED_LIMIT",
    "STOPPED_NO_ANSWER_TEXT",
    "UNANSWERED_BEFORE",
    "UNANSWERED_DURING",
    "UNASKED_INVALID",
    "UNASKED_PREFIX",
    "AiQuestioner",
    "Unanswered",
    "answer_text",
    "check_answers",
]
