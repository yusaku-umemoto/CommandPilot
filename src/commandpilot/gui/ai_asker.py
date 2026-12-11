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
- **1 秒は、画面が描き終えた合図（``drawn``。ブリッジの ``ai_drawn``）を受けた時刻から数える**（決定者 2026-12-09。描くのが遅いと、人が中身を見る前に押せたため）。
  合図が来ていない問いの答えは ``not_drawn`` で断る（問いは同じ ID のまま残す）。画面は信用しない：合図の時刻は、ここが受けた時刻（画面から時刻は受けない）で、
  数え始めは「知らせを出した時刻」と「合図を受けた時刻」の遅いほう（知らせから 1 秒は下限のまま）。合図は問いごと（ID ごと）に最初の1回だけ効き、2回目は時刻を動かさない。
  知らない ID・古い ID の合図は捨てる。出し直した問い（新しい ID）は、新しい合図を待つ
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
from collections.abc import Callable, Sequence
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
CODE_NOT_DRAWN: Final = "not_drawn"  # 2026-12-09：画面が描き終えた合図が、まだ来ていない
CODE_NOT_SAVED: Final = "standing_not_saved"  # REQ-63：「常に承認」の保存が済んでいない

# 問いを画面へ出してから、答えを受けるまでの待ち（秒）。この秒数に届かない答えは断る（ちょうど届いたら受ける）
ANSWER_DELAY_SECONDS: Final = 1.0


def failure(code: str, message: str, **extra: Any) -> dict[str, Any]:
    return {"ok": False, "code": code, "message": message, **extra}


@dataclass(frozen=True)
class RegisterAnswer:
    """一括登録の問い（REQ-97）への、確かめ済みの人の答え。action は send（LLM へ送る）・cancel（やめる）・undo（元に戻す）・register（行を選んで登録）・
    platform（行の機種を選ぶ）・platform_all（機種が空の行に、まとめて機種を入れる。REQ-103）・folder（行のフォルダを選ぶ）・folder_all（フォルダが決まらない行に、
    まとめてフォルダを入れる。REQ-106）・revise（直してもらう）・columns（送る列の選び直し。REQ-102）。rows は register で選んだ行の番号（表のファイルの行の番号。昇順）。
    excluded は columns で外した列の（シート, 列）の組（昇順。空は全部送る）。"""

    action: str
    rows: tuple[int, ...] = ()
    row: int = 0
    platform: str = ""
    text: str = ""
    excluded: tuple[tuple[int, int], ...] = ()
    folder: str = ""  # REQ-106：選んだフォルダ（「東京/本社」の形。前後の / と空白は除く）


MAX_FOLDER_CHARS: Final = 300  # REQ-106：画面で選ぶ・書くフォルダの道の長さ（名前の確かめは、取り込みの計画づくりが今と同じ決まりで行う）


def _folder_answer(value: object, *, allow_empty: bool) -> str | None:
    """フォルダの答えを確かめる（文字で、制御文字が無く、長すぎない）。空は ``allow_empty`` のときだけ（行ごとの取り消し）。"""
    if not isinstance(value, str):
        return None
    folder = value.strip().strip("/").strip()
    if not folder:
        return "" if allow_empty else None
    if len(folder) > MAX_FOLDER_CHARS or has_control(folder):
        return None
    return folder


@dataclass(frozen=True)
class EditAnswer:
    """機器一覧の編集の確かめの表（REQ-98）への、確かめ済みの人の答え。action は cancel（やめる）・select（チェック・移す先の選び直し。本体が表を作り直して出し直す）・
    run（［実行］）。rows は選んだ行の番号（0から。昇順）、dest は選んだ移す先（親）の候補の番号（0から。選んでいなければ None）。"""

    action: str
    rows: tuple[int, ...] = ()
    dest: int | None = None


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
    drawn_at: float | None = None  # 画面が描き終えた合図を受けた時刻（最初の1回だけ。出し直したら消す。2026-12-09）
    event: threading.Event = field(default_factory=threading.Event)
    answer: str | None = None
    ai_choices: tuple[int, ...] = ()  # AI の質問のとき：問いごとの選択肢の数（答えの確かめに使う）
    ai_answers: tuple[AiAnswer, ...] | None = None  # AI の質問のとき：受けた答え（人の答え。取り消しなら None）
    pick_count: int = 0  # 接続の一覧のとき：行の数（答えの確かめに使う。REQ-96）
    pick: tuple[int, ...] | None = None  # 接続の一覧のとき：受けた答え（選んだ行の番号。0から。「やめる」は空。取り消しなら None）
    reg_check: Callable[[object, object], RegisterAnswer | None] | None = None  # 一括登録の3つの問い（REQ-97）：答え（と照合値）を確かめる関数。合わなければ None
    reg_answer: RegisterAnswer | None = None  # 一括登録の問いのとき：受けた答え（取り消しなら None）
    edit_check: Callable[[object, object], EditAnswer | None] | None = None  # 機器一覧の編集の表の問い（REQ-98）：答えを確かめる関数。合わなければ None
    edit_answer: EditAnswer | None = None  # 機器一覧の編集の表の問いのとき：受けた答え（取り消しなら None）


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
            picked: tuple[int, ...] | None = None
            registered: RegisterAnswer | None = None
            edited: EditAnswer | None = None
            if pending.edit_check is not None:  # 機器一覧の編集の表（REQ-98）：決まった答えだけ。承認の答え・承認の照合値は使えない（この問いの答えも、承認には使えない）
                edited = pending.edit_check(answer, binding_hash)
                if edited is None:
                    return failure(CODE_BAD_ANSWER, "その回答は、この確認では選択できません")
            elif pending.reg_check is not None:  # 一括登録の問い（REQ-97）：決まった答えだけ。承認の答え・承認の照合値は使えない（この問いの答えも、承認には使えない）
                registered = pending.reg_check(answer, binding_hash)
                if registered is None:
                    return failure(CODE_BAD_ANSWER, "その回答は、この確認では選択できません")
            elif pending.kind == ai_view.KIND_AI_QUESTION:  # AI の質問：選んだものの並びだけを受ける（文字の答えは断る）
                ai_answers = _parse_ai_answers(answer, pending.ai_choices)
                if ai_answers is None:
                    return failure(CODE_BAD_ANSWER, "その回答は、この質問では選択できません")
            elif pending.kind == ai_view.KIND_CONNECT_PICK:  # 接続の一覧（REQ-96）：選んだ機器の番号の並びか「やめる」だけ。承認の答え・照合値は使えない
                picked = _parse_connect_pick(answer, pending.pick_count)
                if picked is None:
                    return failure(CODE_BAD_ANSWER, "その回答は、この確認では選択できません")
            elif not isinstance(answer, str) or answer not in pending.allowed:  # ほかの問いは今までどおり（並びの答えは断る）
                return failure(CODE_BAD_ANSWER, "その回答は、この確認では選択できません")
            if pending.drawn_at is None:  # 描き終えた合図が来ていない：答えにしない。問いは残す（出し直さない）
                return failure(CODE_NOT_DRAWN, "確認の表示が終わっていないため、受け付けませんでした。表示されてから、もう一度押してください")
            if self._clock() - max(pending.shown_at, pending.drawn_at) < ANSWER_DELAY_SECONDS:  # 描き終えてから（出してから）1秒は答えにしない。問いは残す（出し直さない）
                return failure(CODE_TOO_SOON, "ダイアログ表示から1秒間は操作できません。もう一度押してください")
            if answer == ai_view.CHOICE_ALWAYS and not pending.standing_saved:  # 保存が済んでいない「常に承認」は受けない（問いは残す）
                return failure(CODE_NOT_SAVED, "［今後も許可］の保存が完了していません。確認ダイアログで［変更する］を押してから回答してください")
            if pending.kind == ai_view.KIND_APPROVAL and not (
                isinstance(binding_hash, str) and pending.binding and secrets.compare_digest(binding_hash.encode(), pending.binding.encode())
            ):
                old_id = pending.question_id
                pending.question_id = secrets.token_urlsafe(12)  # 前の画面は使えなくなる
                pending.shown_at = self._clock()  # 出し直した窓も、1秒は押せない
                pending.drawn_at = None  # 出し直した窓は、描き終えた合図を待ち直す（古い ID の合図は使わない）
                pending.standing_saved = False  # 中身が変わった問いでは、前の保存を答えに使わない
                reissue = pending
            elif ai_answers is not None:
                pending.ai_answers = ai_answers
                pending.event.set()
            elif picked is not None:
                pending.pick = picked
                pending.event.set()
            elif registered is not None:
                pending.reg_answer = registered
                pending.event.set()
            elif edited is not None:
                pending.edit_answer = edited
                pending.event.set()
            else:
                pending.answer = answer  # type: ignore[assignment]  # 上の確かめで、文字の答えだと分かっている
                pending.event.set()
        if reissue is not None:
            self._close(old_id, "changed")
            self._send_question(reissue)
            return failure(CODE_CHANGED, "承認の内容が変更されたため、再表示しました。もう一度、内容を確認してください", id=reissue.question_id)
        return {"ok": True}

    def drawn(self, question_id: object) -> dict[str, Any]:
        """画面が問いを描き終えたという合図を受ける（2026-12-09）。今待っている問いの ID と合うときだけ、受けた時刻を覚える（最初の1回だけ。
        2回目からは受けるが、時刻は動かさない）。違う ID・古い ID・問いが無いときは捨てる（断りを返す）。画面から時刻は受けない。"""
        with self._lock:
            pending = self._pending
            if pending is None or self._cancelled:
                return failure(CODE_NO_QUESTION, "現在、回答を待っている確認はありません")
            if not isinstance(question_id, str) or not secrets.compare_digest(question_id.encode(), pending.question_id.encode()):
                return failure(CODE_STALE, "古い確認への合図です")
            if pending.drawn_at is None:
                pending.drawn_at = self._clock()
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
                pending.pick = None
                pending.reg_answer = None
                pending.edit_answer = None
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
        if (pending.answer is not None or pending.ai_answers is not None or pending.pick is not None or pending.reg_answer is not None
                or pending.edit_answer is not None):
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

    def ask_ai_questions(self, question: AiQuestionSet, *, app: bool = False) -> tuple[AiAnswer, ...] | None:
        """AI が作った問い（選択肢つき）を出し、人の答え（問いごとの、選んだ番号か「その他」の文）を待つ。取り消し（中止など）なら答えなし。
        app は、アプリの操作についての問い（REQ-96。画面が「調べる前の質問」の文を出さない）。"""
        pending = _Pending(
            ai_view.KIND_AI_QUESTION, ai_view.ai_question_view(question, app=app), frozenset(), secrets.token_urlsafe(12),
            ai_choices=tuple(len(item.choices) for item in question.questions),
        )
        return self._wait(pending).ai_answers

    # ---------------------------------------------------------------- 接続する機器の一覧（REQ-96）

    def ask_connect_pick(self, rows: Sequence[dict[str, str]], preselected: Sequence[int], *, many: bool) -> tuple[int, ...] | None:
        """接続する機器のチェックの一覧を出し、人が［N 台に接続］（選んだ番号の並び）か［やめる］を押すのを待つ。選んだ行の番号（0から。昇順）を返す。
        「やめる」は空の並び。取り消し（中止など）は None。承認の問いではない：承認の答え・照合値は使えず、この問いの答えは承認に使えない。
        問いごとの推測できない ID・出してから1秒は受けない・タブの一致は、ほかの問いと同じ守り（``answer``）。"""
        pending = _Pending(
            ai_view.KIND_CONNECT_PICK, ai_view.connect_pick_view(rows, preselected, many=many), frozenset(), secrets.token_urlsafe(12), pick_count=len(rows),
        )
        return self._wait(pending).pick

    # ---------------------------------------------------------------- 機器の一覧の一括登録（REQ-97）

    def ask_register_send(self, view: dict[str, Any], binding: str, columns: Sequence[tuple[int, int]] = ()) -> RegisterAnswer | None:
        """LLM へ送る文と送り先の確認を出し、人が［送る］か［やめる］を押すのを待つ。［送る］は、見せた内容の照合値（``binding``）が答えに付いているときだけ受ける
        （``binding`` が空なら、［送る］は受けない。送る列が1つも無いときなど）。
        REQ-102：表のとき、``columns``（カードに出した列の（シート, 列）の組）があれば、送る列の選び直し `{"action": "columns", "excluded": [[シート, 列], ...]}` も受ける。
        断るのは、カードに出していない番号・重なり・真偽の値・整数でない値・並びでないもの・余計な欄。答えは外す列の並び（昇順）を持つ。選び直しは何も送らない（本体が作り直したカードを出し直す）。
        取り消し（中止など）は None。承認の問いではない（承認の答えは使えず、この問いの答えは承認に使えない）。"""
        send, cancel = str(view.get("send_value", "")), str(view.get("cancel_value", ""))
        valid = frozenset(columns)

        def check(answer: object, binding_hash: object) -> RegisterAnswer | None:
            if answer == cancel and isinstance(answer, str):
                return RegisterAnswer("cancel")
            if isinstance(answer, dict):
                return _parse_columns(answer, valid)
            if answer == send and isinstance(answer, str) and isinstance(binding_hash, str) and binding and secrets.compare_digest(binding_hash.encode(), binding.encode()):
                return RegisterAnswer("send")
            return None

        return self._ask_register(ai_view.KIND_REGISTER_SEND, view, check)

    def ask_register_table(self, view: dict[str, Any], rows: Sequence[int], pickable: Sequence[int], revisions_left: int, blank_rows: Sequence[int] = (), *,
                           folder_rows: Sequence[int] = (), blank_folder_rows: Sequence[int] = ()) -> RegisterAnswer | None:
        """読んだ表の確認を出し、人の答え（行を選んで登録・機種を選ぶ・直してもらう・やめる）を待つ。rows は選べる行の番号、pickable は機種を選べる行の番号。
        答えの確かめ：登録は選べる行の番号の（空でない・重ならない）並び／機種は選べる行と linux・cisco-ios・空／直してもらうは残りの回数があり、文が空でなく500文字以内で制御文字が無い。"""
        valid, picks, has_blank = frozenset(rows), frozenset(pickable), bool(blank_rows)
        folders_ok, has_blank_folder = frozenset(folder_rows), bool(blank_folder_rows)

        def check(answer: object, _binding: object) -> RegisterAnswer | None:
            if answer == "cancel" and isinstance(answer, str):
                return RegisterAnswer("cancel")
            if not isinstance(answer, dict):
                return None
            action = answer.get("action")
            if action == "register" and set(answer) == {"action", "rows"}:
                chosen = answer["rows"]
                if not isinstance(chosen, list | tuple) or not 1 <= len(chosen) <= len(valid):
                    return None
                numbers: list[int] = []
                for number in chosen:
                    if isinstance(number, bool) or not isinstance(number, int) or number not in valid or number in numbers:
                        return None
                    numbers.append(number)
                return RegisterAnswer("register", rows=tuple(sorted(numbers)))
            if action == "platform" and set(answer) == {"action", "row", "platform"}:
                row, platform = answer["row"], answer["platform"]
                if isinstance(row, bool) or not isinstance(row, int) or row not in picks or not isinstance(platform, str) or platform not in ("", "linux", "cisco-ios"):
                    return None
                return RegisterAnswer("platform", row=row, platform=platform)
            if action == "platform_all" and set(answer) == {"action", "platform"}:  # REQ-103：機種が空の行に、まとめて同じ機種を入れる（当てる行は本体が決める。画面から行の番号は受けない）
                platform = answer["platform"]
                if not has_blank or not isinstance(platform, str) or platform not in ("linux", "cisco-ios"):
                    return None
                return RegisterAnswer("platform_all", platform=platform)
            if action == "folder" and set(answer) == {"action", "row", "folder"}:  # REQ-106：行ごとにフォルダを選ぶ（空は取り消し）
                row = answer["row"]
                folder = _folder_answer(answer["folder"], allow_empty=True)
                if isinstance(row, bool) or not isinstance(row, int) or row not in folders_ok or folder is None:
                    return None
                return RegisterAnswer("folder", row=row, folder=folder)
            if action == "folder_all" and set(answer) == {"action", "folder"}:  # REQ-106：当てる行は本体が決める（画面から行の番号は受けない）
                folder = _folder_answer(answer["folder"], allow_empty=False)
                if not has_blank_folder or folder is None:
                    return None
                return RegisterAnswer("folder_all", folder=folder)
            if action == "revise" and set(answer) == {"action", "text"}:
                text = answer["text"]
                if revisions_left < 1 or not isinstance(text, str) or not text.strip() or len(text.strip()) > ai_view.MAX_REVISE_CHARS or has_control(text.strip()):
                    return None
                return RegisterAnswer("revise", text=text.strip())
            return None

        return self._ask_register(ai_view.KIND_REGISTER_TABLE, view, check)

    def ask_undo_confirm(self, view: dict[str, Any]) -> RegisterAnswer | None:
        """登録を元に戻す確認を出し、人が［元に戻す］か［やめる］を押すのを待つ。取り消し（中止など）は None。"""
        undo, cancel = str(view.get("undo_value", "")), str(view.get("cancel_value", ""))

        def check(answer: object, _binding: object) -> RegisterAnswer | None:
            if isinstance(answer, str) and answer == cancel:
                return RegisterAnswer("cancel")
            if isinstance(answer, str) and answer == undo:
                return RegisterAnswer("undo")
            return None

        return self._ask_register(ai_view.KIND_UNDO_CONFIRM, view, check)

    # ---------------------------------------------------------------- 機器一覧の編集の確かめの表（REQ-98）

    def ask_edit_table(self, view: dict[str, Any], row_count: int, dest_count: int, *, exclusive: bool) -> EditAnswer | None:
        """機器一覧の編集の確かめの表を出し、人の答え（［実行］・［やめる］・チェックや移す先の選び直し）を待つ。取り消し（中止など）は None。
        答えの確かめ：``cancel`` の文字か、`{"action": "select"|"run", "rows": [行の番号（0 から行の数の手前まで・重ならない）], "dest": 番号か null}` だけ（余計な欄・真偽の値・
        整数でない値は断る）。``run`` は行が1つ以上（``exclusive`` なら1つだけ）。``dest`` は 0 から移す先の候補の数の手前まで（候補が無ければ null だけ）。
        承認の問いではない：承認の答え・照合値は使えず、この問いの答えは承認に使えない。出してから1秒は受けない・推測できない ID・タブの一致は、ほかの問いと同じ守り（``answer``）。"""
        cancel = str(view.get("cancel_value", ""))

        def check(answer: object, _binding: object) -> EditAnswer | None:
            if isinstance(answer, str):
                return EditAnswer("cancel") if answer == cancel else None
            if not isinstance(answer, dict) or set(answer) != {"action", "rows", "dest"} or answer["action"] not in ("select", "run"):
                return None
            rows, dest = answer["rows"], answer["dest"]
            if not isinstance(rows, list | tuple) or len(rows) > row_count:
                return None
            numbers: list[int] = []
            for number in rows:
                if isinstance(number, bool) or not isinstance(number, int) or not 0 <= number < row_count or number in numbers:
                    return None
                numbers.append(number)
            if dest is not None and (isinstance(dest, bool) or not isinstance(dest, int) or not 0 <= dest < dest_count):
                return None
            if answer["action"] == "run" and (not numbers or (exclusive and len(numbers) != 1)):
                return None
            return EditAnswer(str(answer["action"]), tuple(sorted(numbers)), dest)

        pending = _Pending(ai_view.KIND_EDIT_TABLE, view, frozenset(), secrets.token_urlsafe(12), edit_check=check)
        return self._wait(pending).edit_answer

    def _ask_register(self, kind: str, view: dict[str, Any], check: Callable[[object, object], RegisterAnswer | None]) -> RegisterAnswer | None:
        pending = _Pending(kind, view, frozenset(), secrets.token_urlsafe(12), reg_check=check)
        return self._wait(pending).reg_answer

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


def _parse_columns(answer: dict[Any, Any], valid: frozenset[tuple[int, int]]) -> RegisterAnswer | None:
    """送る前の確認の、送る列の選び直し（REQ-102）の答えを確かめる。欄は action（columns）と excluded（外す列の [シート, 列] の並び。空でもよい＝全部送る）だけ。
    1つずつ、整数2つ（真偽の値は不可）・カードに出した列・重ならない、でなければ None。"""
    if answer.get("action") != ai_view.REGISTER_COLUMNS_ACTION or set(answer) != {"action", "excluded"}:
        return None
    excluded = answer["excluded"]
    if not isinstance(excluded, list | tuple) or len(excluded) > len(valid):
        return None
    found: list[tuple[int, int]] = []
    for item in excluded:
        if not isinstance(item, list | tuple) or len(item) != 2:
            return None
        sheet, column = item
        if any(isinstance(number, bool) or not isinstance(number, int) for number in (sheet, column)) or (sheet, column) not in valid or (sheet, column) in found:
            return None
        found.append((sheet, column))
    return RegisterAnswer("columns", excluded=tuple(sorted(found)))


def _parse_connect_pick(answer: object, count: int) -> tuple[int, ...] | None:
    """接続の一覧の答え（選んだ機器の `{"device": 番号}`（1から行の数まで・重ならない・1つ以上）の並び、か、文字 ``cancel``）を確かめる。
    合わなければ None。返すのは、選んだ行の番号（0から。昇順）。「やめる」は空の並び。"""
    if answer == ai_view.CONNECT_PICK_CANCEL and isinstance(answer, str):
        return ()
    if not isinstance(answer, list | tuple) or not 1 <= len(answer) <= count:
        return None
    seen: set[int] = set()
    for item in answer:
        if not isinstance(item, dict) or set(item) != {"device"}:
            return None
        number = item["device"]
        if isinstance(number, bool) or not isinstance(number, int) or not 1 <= number <= count or number in seen:
            return None
        seen.add(number)
    return tuple(sorted(number - 1 for number in seen))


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
    "CODE_NOT_DRAWN",
    "CODE_NO_QUESTION",
    "CODE_STALE",
    "CODE_TOO_SOON",
    "AiAsker",
    "EditAnswer",
    "RegisterAnswer",
    "failure",
]
