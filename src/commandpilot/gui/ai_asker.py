"""画面の「AI に頼む欄」で人に聞く口（ADR-0021 決定3、ADR-0029 決定3、ADR-0015。REQ-45）。タブ1つにつき1つ。

送信ゲートの5つの問い（承認・送れたか不明・接続先が合わない・長い停止・操作を渡す）と、流れの2つの問い（上限・続けるか）を、画面の知らせにして出し、
**人が画面で答えるまで待つ**（時間切れは無い。答えるまで AI は進まない。人の答えを待つ時間は上限に数えない。ADR-0019 決定3）。口の型は REQ-37・42 のまま
（``safety/gate/port.py``・``flows/human.py``）。

承認を受ける口は、この中の ``answer`` だけ（画面の人の操作 → ブリッジの ``ai_answer`` → ここ）。**JavaScript から承認を差し込む口は作らない**：

- 問いを出すたびに、推測できない ID（``secrets.token_urlsafe``）を作る。答えは、**今待っている問いの ID と一致するときだけ**受ける（違う ID・古い ID は断る）
- 承認の答えは、さらに**画面に出した中身の照合値（``binding_hash``。ゲートが作る）が、問いの照合値と一致するときだけ**受ける。違えば、その答えは断って、
  同じ問いを**新しい ID で出し直す**（前の画面は使えなくなる）。照合値の無い承認の問いは、人に見せず「承認待ち」で止める
- 選べない答え（その問いの選択肢に無いもの。待てない上限での「続ける」など）は断る
- **問いを画面へ出してから 1 秒は、答えにならない**（REQ-46。ダブルクリックの2回目・キーの押しっぱなしが、続けて出た次の問いに入らないように）。
  出した時刻は、問いを出すたびに（承認に答えた直後の次の問い・照合値が合わずに出し直した問いも）取り直す。1 秒未満の答えは ``too_soon`` で断り、問いは同じ ID のまま残す
  （出し直さない。1 秒たってからもう一度押せば答えになる）。ちょうど 1.0 秒は答えになる。時計は、戻されても狂わない時計（``time.monotonic``）。
  この判定は、ID と答えの中身を確かめたあと、照合値を確かめる前に行う
- 取り消し（中止・手動に切り替え・切断・タブを閉じる・アプリを閉じる）のときは、承認と5つの問いは「答えなし」で止め、「続けるか」と上限は「やめる」にする。
  承認や「送られた」を、この口が勝手に作ることはしない。取り消したあとの問いは、聞かずに同じ止め方にする
- 「人に操作を渡す」は、知らせを出すだけで待たない

AI の質問（REQ-73。ADR-0038）：AI が作った選択肢つきの問い（``ask_ai_questions``）も、同じ仕組みで出す（推測できない ID・出してから1秒は受けない・中止なら答えなし）。
答えを受ける口は、今の ``answer`` の1つのまま。AI の質問のときだけ、答えとして**選んだものの並び**（問いごとに `{"choice": 番号}` か `{"other": 文}`）を受け、
承認などほかの問いに並びの答えを渡したら断る（AI の質問に文字の答えを渡しても断る）。確かめは全部ここ（Python 側）でする：ID・1秒・数が問いと合う・番号は
真偽値でない整数で範囲の中・「その他」の文は空でなく500文字以内で制御文字が無い。承認の答えの道は変えない。

機器・LLM から来た文字は、画面へ出す前に ``ai_view`` が見えない文字を直し、長ければ切る。
"""

from __future__ import annotations

import secrets
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Final

from commandpilot.flows.human import AiAnswer, AiQuestionSet, ContinueQuestion, LimitQuestion
from commandpilot.gui import ai_view
from commandpilot.parts.ask_user import MAX_OTHER_CHARS, has_control
from commandpilot.safety.gate.port import (
    ApprovalChoice,
    ApprovalQuestion,
    HandoverAck,
    HandoverQuestion,
    LongStallQuestion,
    NoAnswer,
    SendUnknownChoice,
    SendUnknownQuestion,
    StallChoice,
    StandingOffer,
    StopKind,
    TargetChoice,
    TargetMismatchQuestion,
)

Notify = Callable[[dict[str, Any]], None]

CODE_NO_QUESTION: Final = "no_question"
CODE_STALE: Final = "stale_question"
CODE_BAD_ANSWER: Final = "bad_answer"
CODE_CHANGED: Final = "changed"
CODE_TOO_SOON: Final = "too_soon"
CODE_NOT_SAVED: Final = "standing_not_saved"  # REQ-63：「常に承認」の保存が済んでいない

# 問いを画面へ出してから、答えを受けるまでの待ち（秒）。この秒数に届かない答えは断る（ちょうど届いたら受ける）
ANSWER_DELAY_SECONDS: Final = 1.0


def failure(code: str, message: str, **extra: Any) -> dict[str, Any]:
    return {"ok": False, "code": code, "message": message, **extra}


@dataclass
class _Pending:
    kind: str
    view: dict[str, Any]
    allowed: frozenset[str]
    question_id: str
    binding: str = ""  # 承認の問いの照合値（ゲートが作った値）。承認以外は空
    offer: StandingOffer | None = None  # 承認の問いの「常に承認」の申し出（REQ-63。ゲートが作ったもの。画面から受けた語は使わない）
    standing_saved: bool = False  # この問いについて、覚えの保存（確認の画面・監査ログ・機器一覧）が済んだ
    shown_at: float = 0.0  # 画面へ出した時刻（出すたびに取り直す）
    event: threading.Event = field(default_factory=threading.Event)
    answer: str | None = None
    ai_choices: tuple[int, ...] = ()  # AI の質問のとき：問いごとの選択肢の数（答えの確かめに使う）
    ai_answers: tuple[AiAnswer, ...] | None = None  # AI の質問のとき：受けた答え（人の答え。取り消しなら None）


class AiAsker:
    """タブ1つぶんの人に聞く口（``flows.human.HumanPort`` の形）。``gen`` は接続の通し番号（画面の知らせの宛先）。"""

    interactive = True

    def __init__(self, notify: Notify, gen: int, clock: Callable[[], float] = time.monotonic) -> None:
        self._notify_fn = notify
        self._gen = gen
        self._clock = clock  # 問いを出した時刻を取る時計（テストで差し替える。ふだんは戻されても狂わない時計）
        self._lock = threading.Lock()
        self._pending: _Pending | None = None
        self._cancelled = False

    # ---------------------------------------------------------------- 状態

    @property
    def pending_kind(self) -> str:
        """今待っている問いの種類（無ければ空）。"""
        with self._lock:
            return self._pending.kind if self._pending is not None else ""

    @property
    def pending_id(self) -> str:
        with self._lock:
            return self._pending.question_id if self._pending is not None else ""

    @property
    def cancelled(self) -> bool:
        return self._cancelled

    # ---------------------------------------------------------------- 画面の人の答え

    def answer(self, question_id: object, answer: object, binding_hash: object = None) -> dict[str, Any]:
        """画面の人の答えを受ける。条件は全部：今待っている問いがある・ID が合う・答えがその問いの選択肢にある・承認なら照合値が合う。"""
        reissue: _Pending | None = None
        old_id = ""
        with self._lock:
            pending = self._pending
            if pending is None or self._cancelled:
                return failure(CODE_NO_QUESTION, "現在、回答を待っている確認はありません")
            if not isinstance(question_id, str) or not secrets.compare_digest(question_id.encode(), pending.question_id.encode()):
                return failure(CODE_STALE, "古い確認への回答です。現在表示されている確認を確認してください")
            ai_answers: tuple[AiAnswer, ...] | None = None
            if pending.kind == ai_view.KIND_AI_QUESTION:  # AI の質問：選んだものの並びだけを受ける（文字の答えは断る）
                ai_answers = _parse_ai_answers(answer, pending.ai_choices)
                if ai_answers is None:
                    return failure(CODE_BAD_ANSWER, "その回答は、この質問では選択できません")
            elif not isinstance(answer, str) or answer not in pending.allowed:  # ほかの問いは今までどおり（並びの答えは断る）
                return failure(CODE_BAD_ANSWER, "その回答は、この確認では選択できません")
            if self._clock() - pending.shown_at < ANSWER_DELAY_SECONDS:  # 出してから1秒は答えにしない。問いは残す（出し直さない）
                return failure(CODE_TOO_SOON, "ダイアログ表示から1秒間は操作できません。もう一度押してください")
            if answer == ai_view.CHOICE_ALWAYS and not pending.standing_saved:  # 保存が済んでいない「常に承認」は受けない（問いは残す）
                return failure(CODE_NOT_SAVED, "［今後も許可］の保存が完了していません。確認ダイアログで［変更する］を押してから回答してください")
            if pending.kind == ai_view.KIND_APPROVAL and not (
                isinstance(binding_hash, str) and pending.binding and secrets.compare_digest(binding_hash.encode(), pending.binding.encode())
            ):
                old_id = pending.question_id
                pending.question_id = secrets.token_urlsafe(12)  # 前の画面は使えなくなる
                pending.shown_at = self._clock()  # 出し直した窓も、1秒は押せない
                pending.standing_saved = False  # 中身が変わった問いでは、前の保存を答えに使わない
                reissue = pending
            elif ai_answers is not None:
                pending.ai_answers = ai_answers
                pending.event.set()
            else:
                pending.answer = answer  # type: ignore[assignment]  # 上の確かめで、文字の答えだと分かっている
                pending.event.set()
        if reissue is not None:
            self._close(old_id, "changed")
            self._send_question(reissue)
            return failure(CODE_CHANGED, "承認の内容が変更されたため、再表示しました。もう一度、内容を確認してください", id=reissue.question_id)
        return {"ok": True}

    def standing_offer_of(self, question_id: object) -> StandingOffer | None:
        """今待っている承認の問いの「常に承認」の申し出（ID が合うときだけ。違う・無いときは None）。ブリッジが、覚えるものを作るのに使う。"""
        with self._lock:
            pending = self._pending
            if (pending is None or self._cancelled or pending.kind != ai_view.KIND_APPROVAL or pending.offer is None
                    or not isinstance(question_id, str) or not secrets.compare_digest(question_id.encode(), pending.question_id.encode())):
                return None
            return pending.offer

    def mark_standing_saved(self, question_id: object) -> bool:
        """その問いについて「常に承認」の保存が済んだと知らされた（ブリッジが、確認の画面で人が「変更する」を押して書けた後に呼ぶ）。
        ID が合う承認の問い（申し出つき）のときだけ受ける。この後の「常に承認」の答えを受けるようになる。"""
        with self._lock:
            pending = self._pending
            if (pending is None or self._cancelled or pending.kind != ai_view.KIND_APPROVAL or pending.offer is None
                    or not isinstance(question_id, str) or not secrets.compare_digest(question_id.encode(), pending.question_id.encode())):
                return False
            pending.standing_saved = True
            return True

    def cancel(self, reason: str = "cancelled") -> None:
        """待っている問いを取り消す（答えなしで起こす）。以後の問いは、聞かずに止める。"""
        with self._lock:
            self._cancelled = True
            pending = self._pending
            if pending is not None:
                pending.answer = None
                pending.ai_answers = None
                pending.event.set()
        if pending is not None:
            self._close(pending.question_id, reason)

    def reopen(self) -> None:
        """［手動で操作］で取り消した後、［AI に戻す］で同じ作業を続けるとき、また問いを出せる状態に戻す（REQ-86）。
        取り消した問いは戻らない（承認を使い回さない）。次に流れが出す問いが、新しい問いとして画面に出る。中止・閉じる（``cancel`` の後に作業が終わる場合）では呼ばない。"""
        with self._lock:
            self._cancelled = False

    # ---------------------------------------------------------------- 内部

    def _send(self, event: dict[str, Any]) -> None:
        try:
            self._notify_fn({**event, "gen": self._gen})
        except Exception:  # noqa: BLE001 - 画面への知らせの失敗で、聞く側を壊さない
            pass

    def _close(self, question_id: str, reason: str) -> None:
        self._send({"type": "ai_ask_close", "id": question_id, "reason": reason})

    def _send_question(self, pending: _Pending) -> None:
        self._send({"type": "ai_ask", "id": pending.question_id, **pending.view})

    def _ask(self, kind: str, view: dict[str, Any], allowed: set[str], *, binding: str = "", offer: StandingOffer | None = None) -> str | None:
        """問いを出して、人の答えを待つ（時間切れは無い）。取り消されたら None。"""
        pending = _Pending(kind, view, frozenset(allowed), secrets.token_urlsafe(12), binding, offer)
        return self._wait(pending).answer

    def _wait(self, pending: _Pending) -> _Pending:
        """問いを出して、答え（か取り消し）を待つ。人の答えを待つ時間は上限に数えない（時計を見ない）。"""
        with self._lock:
            if self._cancelled:
                return pending
            pending.shown_at = self._clock()
            self._pending = pending
        self._send_question(pending)
        pending.event.wait()
        with self._lock:
            if self._pending is pending:
                self._pending = None
            final_id = pending.question_id
        if pending.answer is not None or pending.ai_answers is not None:
            self._close(final_id, "answered")
        return pending

    # ---------------------------------------------------------------- 送信ゲートの5つの問い

    def ask_approval(self, question: ApprovalQuestion) -> ApprovalChoice | NoAnswer:
        if not question.binding_hash:  # 照合できない承認は、人に見せずに承認待ちで止める（承認を作らない）
            return NoAnswer(StopKind.AWAITING_APPROVAL)
        allowed = {"approve", "decline"} | ({ai_view.CHOICE_ALWAYS} if question.standing_offer is not None else set())
        answer = self._ask(ai_view.KIND_APPROVAL, ai_view.approval_view(question), allowed, binding=question.binding_hash,
                           offer=question.standing_offer)
        if answer == ai_view.CHOICE_ALWAYS:  # 保存が済んでいるときだけ、答えとして受けている（answer が見る）
            return ApprovalChoice.APPROVE_ALWAYS
        if answer == "approve":
            return ApprovalChoice.APPROVE
        if answer == "decline":
            return ApprovalChoice.DECLINE
        return NoAnswer(StopKind.AWAITING_APPROVAL)

    def ask_send_unknown(self, question: SendUnknownQuestion) -> SendUnknownChoice | NoAnswer:
        answer = self._ask(ai_view.KIND_SEND_UNKNOWN, ai_view.send_unknown_view(question), {"sent", "not_sent", "unsure"})
        try:
            return SendUnknownChoice(answer) if answer is not None else NoAnswer(StopKind.SEND_UNKNOWN)
        except ValueError:
            return NoAnswer(StopKind.SEND_UNKNOWN)

    def ask_target_mismatch(self, question: TargetMismatchQuestion) -> TargetChoice | NoAnswer:
        answer = self._ask(ai_view.KIND_TARGET, ai_view.target_mismatch_view(question), {"continue", "stop"})
        try:
            return TargetChoice(answer) if answer is not None else NoAnswer(StopKind.NEEDS_HUMAN)
        except ValueError:
            return NoAnswer(StopKind.NEEDS_HUMAN)

    def ask_long_stall(self, question: LongStallQuestion) -> StallChoice | NoAnswer:
        answer = self._ask(ai_view.KIND_STALL, ai_view.long_stall_view(question), {"wait", "human_operates", "abort"})
        try:
            return StallChoice(answer) if answer is not None else NoAnswer(StopKind.NEEDS_HUMAN)
        except ValueError:
            return NoAnswer(StopKind.NEEDS_HUMAN)

    def hand_over(self, question: HandoverQuestion) -> HandoverAck | NoAnswer:
        """知らせを出すだけで、待たない。"""
        self._send({"type": "ai_handover", **ai_view.handover_view(question)})
        return HandoverAck.SHOWN

    # ---------------------------------------------------------------- AI の質問（REQ-73）

    def ask_ai_questions(self, question: AiQuestionSet) -> tuple[AiAnswer, ...] | None:
        """AI が作った問い（選択肢つき）を出し、人の答え（問いごとの、選んだ番号か「その他」の文）を待つ。取り消し（中止など）なら答えなし。"""
        pending = _Pending(
            ai_view.KIND_AI_QUESTION, ai_view.ai_question_view(question), frozenset(), secrets.token_urlsafe(12),
            ai_choices=tuple(len(item.choices) for item in question.questions),
        )
        return self._wait(pending).ai_answers

    # ---------------------------------------------------------------- 流れの問い

    def ask_limit(self, question: LimitQuestion) -> bool:
        """「待って続ける」なら真。待てない上限（1作業あたり・月の上限額）では、「やめて報告する」しか選べない。"""
        allowed = {"continue", "stop"} if question.can_wait else {"stop"}
        return self._ask(ai_view.KIND_LIMIT, ai_view.limit_view(question), allowed) == "continue" and bool(question.can_wait)

    def ask_continue(self, question: ContinueQuestion) -> bool:
        return self._ask(ai_view.KIND_CONTINUE, ai_view.continue_view(question), {"continue", "stop"}) == "continue"

    def wait_notice(self, remaining_seconds: int) -> None:
        self._send({"type": "ai_wait", "remaining": int(remaining_seconds)})

    def wait_done(self) -> None:
        self._send({"type": "ai_wait_done"})


def _parse_ai_answers(answer: object, choices: tuple[int, ...]) -> tuple[AiAnswer, ...] | None:
    """画面の答え（問いごとの `{"choice": 番号}` か `{"other": 文}` の並び）を確かめる。合わなければ None。

    数が問いと同じ・番号は真偽値でない整数で 1〜選択肢の数・「その他」の文は文字で、空でなく500文字以内で制御文字が無い。
    """
    if not isinstance(answer, list | tuple) or len(answer) != len(choices):
        return None
    parsed: list[AiAnswer] = []
    for item, count in zip(answer, choices, strict=True):
        if not isinstance(item, dict) or len(item) != 1:
            return None
        if "choice" in item:
            number = item["choice"]
            if isinstance(number, bool) or not isinstance(number, int) or not 1 <= number <= count:
                return None
            parsed.append(AiAnswer(choice=number))
        elif "other" in item:
            text = item["other"]
            if not isinstance(text, str) or not text.strip() or len(text) > MAX_OTHER_CHARS or has_control(text):
                return None
            parsed.append(AiAnswer(other=text.strip()))
        else:
            return None
    return tuple(parsed)


__all__ = [
    "ANSWER_DELAY_SECONDS",
    "CODE_BAD_ANSWER",
    "CODE_CHANGED",
    "CODE_NOT_SAVED",
    "CODE_NO_QUESTION",
    "CODE_STALE",
    "CODE_TOO_SOON",
    "AiAsker",
    "failure",
]
