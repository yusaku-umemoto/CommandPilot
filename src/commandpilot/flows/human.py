"""流れが「人に聞く」ための差し込み口（ADR-0021 決定3）。

流れ（flows）は、画面か CLI かを知らない。上限に来たときに「続ける／やめて報告する」を聞くことと、待っている間の知らせを、
この口（``HumanPort``）に頼む。どの中身が差し込まれたかを、流れは見ない。

- ``NoHuman``：人がいないときの中身（TTY でない実行・pilot-call など）。聞かずに「やめて報告する」と答える
- CLI の中身は ``cli/ask_tty.py``（端末のキーボードで答えを受け、知らせは標準エラーに出す）

送信ゲートの5つの問い（承認・送れたか不明・接続先が合わない・長い停止・操作を渡す。REQ-37）の型は ``safety/gate/port.py``（ゲートが流れを import しないため、
型はゲートの側に置く）。この口はその型を引き継ぐ。``NoHuman`` は5つの問いに「答えなし」を返し、聞かずに止める：承認は承認待ち（終了コード5）、
送れたか不明は送れたか不明（終了コード1）、それ以外は人の判断が要る（終了コード3）。
REQ-42 で、同じ5つの問いに場面が増えた（確認の質問・ページャを人に渡す、確認の質問への答えの承認、送った後に切れた「送れたか不明」）。問いの数と口の形は変わらない。
実際に送る処理は ``safety/gate/gate.py`` の ``run``、呼ぶ道具は ``tools/run_step.py``。流れは、事前確認をやり直したことを ``SendGate.precheck_redone`` で知らせる
（時計を戻すだけで、承認はできない。作業記録には、ゲートが作業の ID・機器・時刻を書く）。

REQ-73（ADR-0038）で、AI が作った問い（選択肢つき）を人に聞く働き（``ask_ai_questions``）が増えた。問いのまとまり（``AiQuestionSet``）を渡すと、
答えの並び（``AiAnswer``）か「答えなし」（None）が返る。``NoHuman`` は聞かずに答えなしを返し、流れは「人の判断が要る」で止める。

人の答えを待つ時間は、どの上限にも数えない（ADR-0019 決定3）。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final, Protocol

from commandpilot.safety.gate.port import (
    ApprovalChoice,
    ApprovalQuestion,
    GatePort,
    HandoverAck,
    HandoverQuestion,
    LongStallQuestion,
    NoAnswer,
    SendUnknownChoice,
    SendUnknownQuestion,
    StallChoice,
    StopKind,
    TargetChoice,
    TargetMismatchQuestion,
)


@dataclass(frozen=True)
class LimitQuestion:
    """上限に来たときの問い。limit は上限の種類の名前（reasons.LIMIT_*）、value は上限の値、current は今の数。

    can_wait が真のときは、枠が空くまで待って続けられる（1分・1時間・1日の上限）。偽のとき（1作業ごと・月額・型の直しの途中）は
    待っても空かないので、「やめて報告する」しか選べない。max_wait_seconds は、待つ最長の秒数（その上限の窓の長さ）。
    """

    limit: str
    value: float
    current: float
    can_wait: bool
    max_wait_seconds: int | None = None


# 「続けるか」を聞く理由の種類（調査の流れの止める条件。ADR-0021 決定4。REQ-38）。上限（LimitQuestion）とは別の問い
CONTINUE_NO_NEW_FACTS: Final = "no_new_facts"  # 2周続けて新しい事実が出ない
CONTINUE_ALL_DUPLICATE: Final = "all_duplicate"  # その周の案が全部、すでに打ったコマンドと同じ
CONTINUE_ROUND_LIMIT: Final = "round_limit"  # 回数の上限（profiles の max_rounds）
CONTINUE_REPLAN_AGAIN: Final = "replan_again"  # 同じ理由での計画のやり直しの2回目
CONTINUE_KINDS: Final = (CONTINUE_NO_NEW_FACTS, CONTINUE_ALL_DUPLICATE, CONTINUE_ROUND_LIMIT, CONTINUE_REPLAN_AGAIN)


@dataclass(frozen=True)
class ContinueQuestion:
    """「続ける／やめて報告する」の問い（上限以外の止める条件）。kind は CONTINUE_KINDS のどれか、rounds は今までの周の数、text は短い説明（日本語）。

    答えは「続けるなら真」。人がいない・答えが読めないときは、聞かずに「やめて報告する」（偽。終了コード3）。
    """

    kind: str
    rounds: int
    text: str

    def __post_init__(self) -> None:
        if self.kind not in CONTINUE_KINDS:
            raise ValueError(f"続けるかの問いの種類は {'・'.join(CONTINUE_KINDS)} のどれかです: {self.kind!r}")


# AI の質問（REQ-73。ADR-0038）の問いの時期
ASK_BEFORE: Final = "before"  # 調べる前（依頼の整理が聞く）
ASK_DURING: Final = "during"  # 調べる途中（次の一手が聞く）
ASK_PHASES: Final = (ASK_BEFORE, ASK_DURING)
ASK_KIND: Final = "ai_question"  # 作業記録の human_asked・human_answered の種類


@dataclass(frozen=True)
class AskedQuestion:
    """AI が作った問い1つ（伏せ字を当てた後。画面・端末に出す）。choices は選択肢（「その他」は含まない。表示する側が付ける）、
    recommended は選択肢の番号（1から。おすすめが無ければ None）。"""

    text: str
    choices: tuple[str, ...]
    recommended: int | None = None


@dataclass(frozen=True)
class AiQuestionSet:
    """AI の質問のまとまり（1回に聞く問い。3つまで）。phase は ``ASK_BEFORE`` か ``ASK_DURING``、number は「この作業で何回目の質問か」（1から）。"""

    phase: str
    number: int
    questions: tuple[AskedQuestion, ...]

    def __post_init__(self) -> None:
        if self.phase not in ASK_PHASES:
            raise ValueError(f"AI の質問の時期は {'・'.join(ASK_PHASES)} のどれかです: {self.phase!r}")


@dataclass(frozen=True)
class AiAnswer:
    """1つの問いへの答え。選んだ選択肢の番号（choice。1から）か、「その他」に書いた文（other）の、どちらか一方。"""

    choice: int | None = None
    other: str | None = None

    def __post_init__(self) -> None:
        if (self.choice is None) == (self.other is None):
            raise ValueError("答えは、選んだ番号か、その他の文の、どちらか一方だけです")


class HumanPort(GatePort, Protocol):
    @property
    def interactive(self) -> bool:
        """人に聞けるか。偽なら、流れは聞かずに「やめて報告する」にする。"""
        ...

    def ask_limit(self, question: LimitQuestion) -> bool:
        """「続ける」なら真、「やめて報告する」なら偽。can_wait が偽の問いでは、必ず偽を返す。"""
        ...

    def ask_continue(self, question: ContinueQuestion) -> bool:
        """「続ける」なら真、「やめて報告する」なら偽（上限以外の止める条件。REQ-38）。"""
        ...

    def ask_ai_questions(self, question: AiQuestionSet) -> tuple[AiAnswer, ...] | None:
        """AI の質問（REQ-73）を出し、人の答えを待つ。問いと同じ数の答え（並びも同じ）か、答えなし（None）を返す。
        答えなしは、人がいない・中止・読めない答え。流れは「人の判断が要る」で止める（答えを作らない）。"""
        ...

    def wait_notice(self, remaining_seconds: int) -> None:
        """枠が空くのを待っている間の知らせ（1秒ごと）。remaining_seconds は「最長であと何秒」。"""
        ...

    def wait_done(self) -> None:
        """待ち終わった（知らせの表示を片付ける）。"""
        ...


class NoHuman:
    """人がいないときの中身。聞かずに「やめて報告する」。"""

    interactive = False

    def ask_limit(self, question: LimitQuestion) -> bool:
        return False

    def ask_continue(self, question: ContinueQuestion) -> bool:
        return False

    def ask_ai_questions(self, question: AiQuestionSet) -> tuple[AiAnswer, ...] | None:
        return None  # 聞かずに「人の判断が要る」で止める（問いの中身は結果に入れる）

    def wait_notice(self, remaining_seconds: int) -> None:
        return None

    def wait_done(self) -> None:
        return None

    # ---- 送信ゲートの5つの問い（聞かずに止める） ----

    def ask_approval(self, question: ApprovalQuestion) -> ApprovalChoice | NoAnswer:
        return NoAnswer(StopKind.AWAITING_APPROVAL)

    def ask_send_unknown(self, question: SendUnknownQuestion) -> SendUnknownChoice | NoAnswer:
        return NoAnswer(StopKind.SEND_UNKNOWN)

    def ask_target_mismatch(self, question: TargetMismatchQuestion) -> TargetChoice | NoAnswer:
        return NoAnswer(StopKind.NEEDS_HUMAN)

    def ask_long_stall(self, question: LongStallQuestion) -> StallChoice | NoAnswer:
        return NoAnswer(StopKind.NEEDS_HUMAN)

    def hand_over(self, question: HandoverQuestion) -> HandoverAck | NoAnswer:
        return NoAnswer(StopKind.NEEDS_HUMAN)
