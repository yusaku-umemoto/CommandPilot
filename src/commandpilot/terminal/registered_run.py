"""登録コマンドを、送り方①②③で1行ずつ送る流れ（REQ-26。ADR-0027 決定3）。

画面ごとに1本ずつ、専用のスレッド（daemon）で動く。機器へ送るのは、送信の口の「登録コマンドの1行の口」
（`TerminalSession.send_registered_line`）だけ。送る前の確認（中身を人に見せて「送る」を押してもらう）は呼び出す側（画面のつなぎ）の仕事で、
ここは確認済みの中身（`RunSpec`）を受け取って送るだけ。AI の番・送信の止め（端末ログに書けないときを含む）は送信の口が断る。

- ① 1行ずつ送信（プロンプトの表示を待つ）：始める前に見えない画面の写しを確認、カーソルの行を「覚えたプロンプト」にする。1行送るごとに、
  「送ったあとに改行が届いた」「カーソルの行が覚えたプロンプトと同じで、右に文字が無い」「受け取った文字が 0.5 秒増えていない」の
  3つがそろったら「戻った」として次を送る。決めた時間（既定 30 秒）で戻らなければ、残りを送らずに止めて通知する。
  覚えられないとき（写しが読めない・遅れている／全画面のアプリの中／カーソルの行が空／カーソルより右に文字がある／
  パスワードを聞く形／人の打ちかけの文字がある）は、1行も送らず理由を通知する
- ② 1行ずつ送信（指定秒数待つ）：1行送り、N 秒待って次の行を送る（最後の行のあとは待たない）
- ③ 連続して送信：行の間でプロンプトを待たず、決めた間隔（ミリ秒）だけあける

止まり方：待っている間も中止の回数（`abort_count`。人の Ctrl+C を含む）を見る。変わっていたら、①②③とも次の行を送らずに止まる。
②③の今の行は送信の口が最後まで書く（今の行の後で止まる）。捨てられた（AI の番・送信の止め・閉じた）・結果不明・見えない画面が壊れたときも、
残りを送らずに止めて通知する。結果不明は成功として扱わず、送り直さない（ADR-0013）。

始まり・終わり・止まりは、通知の種類 `KIND_REGISTERED`（理由は `REASON_*`）で出す。文に機器の出力は入れない。
時計と待ち方は差し替えられる（テストで偽の時計を使う）。見えない画面の中身は機器が送ってきた信用しないデータなので、
文字の形を比べるだけで、中の文を指示として読まない。
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Final

from commandpilot.terminal.autologin import BUILTIN_PASSWORD_PATTERNS, compile_cues, is_cue
from commandpilot.terminal.screen import UNAVAILABLE_BROKEN, ScreenSnapshot, ScreenUnavailable
from commandpilot.terminal.sendport import (
    DROP_AI_TURN,
    DROP_CLOSED,
    DROP_HELD,
    DROP_PRIORITY,
    KIND_REGISTERED,
    SENT,
    UNKNOWN,
    TerminalEvent,
)

# 送り方（settings/registered/model.py の MODE_* と同じ文字。テストで確認する）
MODE_PROMPT: Final = "prompt"
MODE_WAIT: Final = "wait"
MODE_CONTINUOUS: Final = "continuous"

# 通知の理由・結果の名前
REASON_START: Final = "start"
REASON_DONE: Final = "done"
REASON_ABORTED: Final = "aborted"
REASON_PROMPT_TIMEOUT: Final = "prompt_timeout"
REASON_DROPPED: Final = "dropped"
REASON_UNKNOWN: Final = "unknown"
REASON_REFUSED: Final = "refused"
REASON_SCREEN_BROKEN: Final = "screen_broken"
REASON_CLOSED: Final = "closed"
REASON_FAILED: Final = "failed"

QUIET_SECONDS: Final = 0.5  # 受け取った文字がこれだけ増えなければ「出力が止まった」（ConvoyPilot の、プロンプトを覚えるときの静けさと同じ）
POLL_SECONDS: Final = 0.05
SNAPSHOT_WAIT_SECONDS: Final = 1.0
SEND_WAIT_SECONDS: Final = 10.0  # 送信の口が1行の結果を返すのを待つ最大の時間

MESSAGE_UNKNOWN: Final = "届いたか分かりません。自動では再送信しません"
HINT_PROMPT_CHANGES: Final = "プロンプトの形が変わるコマンドには「1行ずつ送信（指定秒数待つ）」か「連続して送信」を使ってください"

Clock = Callable[[], float]
Sleeper = Callable[[float], None]


@dataclass(frozen=True)
class RunSpec:
    """確認の画面で人に見せた中身（変数を置き換えたあと）と、送り方。行には Enter を付けない（送信の口が付ける）。"""

    name: str
    lines: tuple[str, ...]
    mode: str = MODE_PROMPT
    wait_seconds: float | None = None  # ②の N 秒
    line_interval_ms: int = 0  # ③の行の間隔
    prompt_timeout_seconds: int = 30  # ①でプロンプトが戻るのを待つ時間

    def __post_init__(self) -> None:
        if self.mode not in (MODE_PROMPT, MODE_WAIT, MODE_CONTINUOUS):
            raise ValueError(f"送信方法が違う:{self.mode!r}")
        if not self.lines:
            raise ValueError("送信する行がありません")
        if self.mode == MODE_WAIT and (self.wait_seconds is None or self.wait_seconds <= 0):
            raise ValueError("1行ずつ送信（指定秒数待つ）では N が要ります")
        if self.line_interval_ms < 0 or self.prompt_timeout_seconds < 1:
            raise ValueError("間隔・待つ時間の値が正しくありません")


@dataclass(frozen=True)
class RunOutcome:
    status: str  # REASON_DONE・REASON_ABORTED・REASON_PROMPT_TIMEOUT・REASON_DROPPED・REASON_UNKNOWN・REASON_REFUSED・REASON_SCREEN_BROKEN・REASON_CLOSED・REASON_FAILED
    sent: int  # 最後まで送れた行の数
    total: int
    message: str

    @property
    def ok(self) -> bool:
        return self.status == REASON_DONE


class _Stop(Exception):
    """流れを止める（結果を持つ）。"""

    def __init__(self, status: str, message: str) -> None:
        self.status = status
        self.message = message
        super().__init__(status)


class RegisteredRun:
    """登録コマンド1回ぶんの流れ。`start` で専用のスレッドを始める（`run` は同じスレッドで動かす。テスト用）。"""

    def __init__(self, session, screen, spec: RunSpec, *, clock: Clock = time.monotonic, sleep: Sleeper = time.sleep,
                 quiet_seconds: float = QUIET_SECONDS, poll_seconds: float = POLL_SECONDS,
                 snapshot_wait: float = SNAPSHOT_WAIT_SECONDS, send_wait_seconds: float = SEND_WAIT_SECONDS) -> None:
        self._session = session
        self._screen = screen
        self._spec = spec
        self._clock = clock
        self._sleep = sleep
        self._quiet = quiet_seconds
        self._poll = poll_seconds
        self._snapshot_wait = snapshot_wait
        self._send_wait = send_wait_seconds
        self._password_cues = compile_cues(BUILTIN_PASSWORD_PATTERNS, ())
        self._mark = 0
        self._sent = 0
        self._outcome: RunOutcome | None = None
        self._done = threading.Event()
        self._thread: threading.Thread | None = None

    # ---------------------------------------------------------------- 状態

    @property
    def spec(self) -> RunSpec:
        return self._spec

    @property
    def finished(self) -> bool:
        return self._done.is_set()

    @property
    def outcome(self) -> RunOutcome | None:
        return self._outcome

    def start(self) -> None:
        if self._thread is not None:
            raise RuntimeError("もう始めている")
        # 中止の回数は、始める前（呼んだスレッド）で取る（始めたあと・スレッドが動き出す前の中止も見逃さない）
        self._mark = self._session.abort_count
        self._thread = threading.Thread(target=self._thread_main, name="terminal-registered-run", daemon=True)
        self._thread.start()

    def join(self, timeout: float | None = None) -> None:
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout)

    def wait(self, timeout: float | None = None) -> bool:
        return self._done.wait(timeout)

    def _thread_main(self) -> None:
        self._execute()

    def run(self) -> RunOutcome:
        """同じスレッドで最後まで流す（テスト用）。"""
        self._mark = self._session.abort_count
        return self._execute()

    # ---------------------------------------------------------------- 流れ

    def _execute(self) -> RunOutcome:
        spec = self._spec
        total = len(spec.lines)
        try:
            self._guard()
            prompt = self._learn_prompt() if spec.mode == MODE_PROMPT else None
            self._notify(REASON_START, f"登録コマンド「{spec.name}」の送信を開始しました（{total}行・{_mode_label(spec.mode)}）")
            for index, line in enumerate(spec.lines):
                self._check_continue()
                self._send_one(line)
                self._sent += 1
                if spec.mode == MODE_PROMPT:
                    assert prompt is not None
                    self._wait_prompt(prompt)
                if index == total - 1:
                    break
                if spec.mode == MODE_WAIT:
                    assert spec.wait_seconds is not None
                    self._pause(spec.wait_seconds)
                elif spec.mode == MODE_CONTINUOUS and spec.line_interval_ms:
                    self._pause(spec.line_interval_ms / 1000)
            outcome = RunOutcome(REASON_DONE, self._sent, total, f"登録コマンド「{spec.name}」の送信を完了しました（{total}行）")
        except _Stop as stop:
            outcome = RunOutcome(stop.status, self._sent, total, stop.message)
        except Exception as exc:  # noqa: BLE001 - 流れの想定外の失敗。文には例外の中身を入れない
            outcome = RunOutcome(REASON_FAILED, self._sent, total,
                                 f"登録コマンド「{spec.name}」の途中で想定外のエラーが発生したため、残りを送信せずに停止しました（{type(exc).__name__}）")
        self._outcome = outcome
        self._notify(outcome.status, outcome.message)
        self._done.set()
        return outcome

    def _guard(self) -> None:
        session = self._session
        if session.is_closed:
            raise _Stop(REASON_REFUSED, self._refused("接続が閉じています"))
        if session.is_ai_turn:
            raise _Stop(REASON_REFUSED, self._refused("AI がコマンドを実行中です"))
        if session.is_held:
            raise _Stop(REASON_REFUSED, self._refused("送信を止めています"))

    def _refused(self, reason: str) -> str:
        return f"登録コマンド「{self._spec.name}」は、{reason}ので1行も送信しませんでした"

    def _remaining(self) -> int:
        return len(self._spec.lines) - self._sent

    def _check_continue(self) -> None:
        if self._session.abort_count != self._mark:
            raise _Stop(REASON_ABORTED, f"中止されたので、登録コマンド「{self._spec.name}」の残り{self._remaining()}行を送信せずに停止しました")
        if self._session.is_closed:
            raise _Stop(REASON_CLOSED, f"接続が閉じたので、登録コマンド「{self._spec.name}」の残り{self._remaining()}行を送信せずに停止しました")

    # ---------------------------------------------------------------- ① プロンプトを覚える・見る

    def _learn_prompt(self) -> str:
        """送る前の確認。当たったら、1行も送らずに理由を通知して止める。当たらなければ、カーソルの行を覚えたプロンプトとして返す。"""
        snapshot = self._snapshot()
        if isinstance(snapshot, ScreenUnavailable):
            if snapshot.reason == UNAVAILABLE_BROKEN:
                raise _Stop(REASON_SCREEN_BROKEN, self._refused("内部の画面バッファが壊れていて、プロンプトを確認できない"))
            raise _Stop(REASON_REFUSED, self._refused("内部の画面バッファが遅れていて、プロンプトを確認できない"))
        if snapshot.in_alternate_screen:
            raise _Stop(REASON_REFUSED, self._refused("フルスクリーンアプリケーションの実行中でプロンプトを確認できない"))
        left = snapshot.cursor_left_text
        if not left.strip():
            raise _Stop(REASON_REFUSED, self._refused("カーソルの行が空でプロンプトを確認できない"))
        if _text_right_of_cursor(snapshot):
            raise _Stop(REASON_REFUSED, self._refused("カーソルより右に文字があってプロンプトを確認できない"))
        if is_cue(left, self._password_cues):
            raise _Stop(REASON_REFUSED, self._refused("パスワードの入力を求められているため、プロンプトとして記録できない"))
        if self._session.has_unsent_typing:
            raise _Stop(REASON_REFUSED, self._refused("入力途中の文字列があるため、プロンプトを記録できない"))
        return left

    def _snapshot(self) -> ScreenSnapshot | ScreenUnavailable:
        if self._screen is None:
            return ScreenUnavailable(UNAVAILABLE_BROKEN, 0)
        return self._screen.snapshot(self._snapshot_wait)

    def _wait_prompt(self, prompt: str) -> None:
        """今の行を送ったあと、プロンプトが戻るのを待つ。決めた時間で戻らなければ止める。"""
        spec = self._spec
        session = self._session
        newlines_before = self._newlines_before
        deadline = self._clock() + spec.prompt_timeout_seconds
        last_chars = session.received_chars
        last_change = self._clock()
        while True:
            self._check_continue()
            now = self._clock()
            chars = session.received_chars
            if chars != last_chars:
                last_chars, last_change = chars, now
            snapshot = self._snapshot()
            if isinstance(snapshot, ScreenUnavailable):
                if snapshot.reason == UNAVAILABLE_BROKEN:
                    raise _Stop(REASON_SCREEN_BROKEN, f"内部の画面バッファが壊れたため、登録コマンド「{spec.name}」の残り{self._remaining()}行を送信せずに停止しました")
            elif (session.received_newlines > newlines_before and not snapshot.in_alternate_screen
                  and _same_prompt(snapshot.cursor_left_text, prompt) and not _text_right_of_cursor(snapshot)
                  and session.received_chars == last_chars and now - last_change >= self._quiet):
                return
            if now >= deadline:
                raise _Stop(REASON_PROMPT_TIMEOUT, self._timeout_message())
            self._sleep(self._poll)

    def _timeout_message(self) -> str:
        spec = self._spec
        remaining = self._remaining()
        if remaining:
            return (f"プロンプトが{spec.prompt_timeout_seconds}秒以内に戻らなかったため、残り{remaining}行を送信せずに停止しました。"
                    f"{HINT_PROMPT_CHANGES}")
        return (f"プロンプトが{spec.prompt_timeout_seconds}秒以内に戻りませんでした（全部の行は送信済みです）。"
                f"{HINT_PROMPT_CHANGES}")

    # ---------------------------------------------------------------- 1行を送る

    _newlines_before = 0

    def _send_one(self, line: str) -> None:
        spec = self._spec
        session = self._session
        self._newlines_before = session.received_newlines
        ticket = session.send_registered_line(spec.name, line, self._mark)
        deadline = self._clock() + self._send_wait
        result = ticket.wait(self._poll)
        while result is None and self._clock() < deadline:
            result = ticket.wait(self._poll)
        if result is None:
            # 待ちを諦める。まだ書き始めていなければ取り下げる。書き始めていたときは、札の結果を見直す（結果不明を送れなかったとは扱わない）
            if session.withdraw_registered(ticket):
                raise _Stop(REASON_DROPPED, f"送信処理が応答しなかったため、登録コマンド「{spec.name}」の残り{self._remaining()}行を送信せずに停止しました")
            result = ticket.wait(self._send_wait)
        if result == SENT:
            return
        if result is None or result == UNKNOWN:
            raise _Stop(REASON_UNKNOWN, f"登録コマンド「{spec.name}」の{self._sent + 1}行目は、{MESSAGE_UNKNOWN}。残り{self._remaining() - 1}行は送信せずに停止しました")
        raise _Stop(*self._dropped(ticket.reason))

    def _dropped(self, reason: str) -> tuple[str, str]:
        name = self._spec.name
        remaining = self._remaining()
        if reason == DROP_PRIORITY:
            return REASON_ABORTED, f"中止されたので、登録コマンド「{name}」の残り{remaining}行を送信せずに停止しました"
        if reason == DROP_CLOSED:
            return REASON_CLOSED, f"接続が閉じたので、登録コマンド「{name}」の残り{remaining}行を送信せずに停止しました"
        why = {DROP_AI_TURN: "AI がコマンドを実行中のため", DROP_HELD: "送信が停止中のため（端末ログへの書き込みエラーを含みます）"}.get(
            reason, "送信できなかったので")
        return REASON_DROPPED, f"{why}、登録コマンド「{name}」の残り{remaining}行を送信せずに停止しました"

    # ---------------------------------------------------------------- ②③ 行の間の待ち

    def _pause(self, seconds: float) -> None:
        """行の間で待つ。中止・閉じたときは、次の行を送らずに止める。"""
        deadline = self._clock() + seconds
        while True:
            self._check_continue()
            remaining = deadline - self._clock()
            if remaining <= 0:
                return
            self._sleep(min(remaining, self._poll))

    # ---------------------------------------------------------------- 通知

    def _notify(self, reason: str, message: str) -> None:
        try:
            self._session.emit_event(TerminalEvent(KIND_REGISTERED, reason, message))
        except Exception:  # noqa: BLE001 - 通知の失敗で流れを壊さない
            pass


def _mode_label(mode: str) -> str:
    return {MODE_PROMPT: "1行ずつ送信（プロンプトの表示を待つ）", MODE_WAIT: "1行ずつ送信（指定秒数待つ）", MODE_CONTINUOUS: "連続して送信"}[mode]


def _same_prompt(line: str, prompt: str) -> bool:
    return line.rstrip() == prompt.rstrip()


def _text_right_of_cursor(snapshot: ScreenSnapshot) -> bool:
    """カーソルの行に、カーソルより右の文字があるか（写しの行は右の空白を除いてある）。"""
    if not 0 <= snapshot.cursor_row < len(snapshot.lines):
        return False
    return len(snapshot.lines[snapshot.cursor_row]) > len(snapshot.cursor_left_text.rstrip())
