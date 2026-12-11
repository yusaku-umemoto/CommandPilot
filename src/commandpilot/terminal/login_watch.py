"""ログインの見張り：Telnet・シリアルの自動ログインと、特権のパスワードを送るかの確認（REQ-23。ADR-0027 決定1・2）。

見張りのスレッドが1本。届いた文字を受ける口（セッションの受け手 ``watch``）は、改行の数を数えて、このスレッドを起こすだけ（重い処理はしない）。
スレッドは、起こされたときと短い間隔のときに、見えない画面の写し（最大 `snapshot_wait` 秒待つ）からカーソルの行を取り、判断の部品
（autologin.py）に渡す。送るのは、送信の口の「ログインの口」（`TerminalSession.send_login`）だけ。秘密は送るときに読む関数から取り、
送ったら捨てる（覚えない）。知らせ・端末ログの文に秘密は入れない。

- **自動ログイン**（Telnet・シリアル）：ユーザー名・パスワードを、聞く形が見えたときに1回ずつ送る（ルールは autologin.py）。
  送信を止めている間（hold）と AI の番の間は送らず、自動ログインをやめて知らせる
- **特権のパスワード**（SSH・Telnet・シリアル。資格情報が特権のパスワードを持つときだけ）：人が打った Enter のあと、10秒のうちに
  カーソルの行がパスワードの形になったら、その Enter につき1回だけ画面に聞く（番号つき）。自動では送らない。AI の番の間は聞かない。
  人がほかのキーを打ったら、聞いている窓を取り消す。「送る」の答えが来たら、番号・人の打鍵・AI の番・新しい写しの形をもう一度確かめて、
  全部通ったときだけ送る
- 見えない画面が壊れたときは、見張りをやめて知らせる
"""

from __future__ import annotations

import re
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Final

from commandpilot.terminal.autologin import (
    BUILTIN_PASSWORD_PATTERNS,
    MESSAGE_BLOCKED,
    MESSAGE_NO_PASSWORD,
    MESSAGE_SCREEN_BROKEN,
    NOTICE_BLOCKED,
    NOTICE_NO_PASSWORD,
    NOTICE_SCREEN_BROKEN,
    NOTICE_SECRET_UNAVAILABLE,
    NOTICE_SEND_TIMEOUT,
    NOTICE_SEND_UNKNOWN,
    MESSAGE_CUE_GONE,
    MESSAGE_SEND_TIMEOUT,
    MESSAGE_SEND_UNKNOWN,
    NOTICE_CUE_GONE,
    SEND_PASSWORD,
    AutoLogin,
    LoginAction,
    classify_line,
    compile_cues,
    is_cue,
)
from commandpilot.terminal.screen import ScreenModel, ScreenSnapshot, ScreenUnavailable
from commandpilot.terminal.sendport import (
    DROP_AI_TURN,
    DROP_CLOSED,
    DROP_HELD,
    DROP_STALE,
    KEYS,
    KIND_AI_TURN,
    KIND_AUTOLOGIN,
    KIND_CLOSED,
    KIND_PRIVILEGED,
    LOGIN,
    PRIVILEGED_ASK,
    PRIVILEGED_CLOSE,
    SENT,
    UNKNOWN,
    WHAT_ENABLE,
    WHAT_USERNAME,
    TerminalEvent,
)

SNAPSHOT_WAIT_SECONDS: Final = 1.0  # 見えない画面の写しを待つ最大の時間
POLL_SECONDS: Final = 0.2  # 起こされなくても見に行く間隔（時間切れを見るため）
SEND_WAIT_SECONDS: Final = 5.0  # 送信の口が結果を返すのを待つ最大の時間
ENABLE_WATCH_SECONDS: Final = 10.0  # 人が Enter を打ってから、パスワードの形を見張る時間（Claude の判断）

PRIVILEGED_QUESTION: Final = "enable パスワードを送信しますか？"

# 特権のパスワードの確認が閉じた理由（privileged の知らせの close の message に入る）
CLOSE_DECLINED: Final = "declined"
CLOSE_TYPED: Final = "typed"
CLOSE_AI_TURN: Final = "ai_turn"
CLOSE_STALE: Final = "stale"
CLOSE_SENT: Final = "sent"
CLOSE_FAILED: Final = "failed"

# 答えの結果（`answer` の返り値）
ANSWER_SENT: Final = "sent"
ANSWER_DECLINED: Final = "declined"
ANSWER_STALE: Final = "stale"
ANSWER_UNKNOWN: Final = "unknown"  # その番号の確認が無い（取り消し済み・古い番号）
ANSWER_FAILED: Final = "failed"  # 送れなかった（読めない・送信を止めている）

_NEWLINE = re.compile(r"\r\n|\r|\n")

SecretReader = Callable[[], "str | None"]


@dataclass(frozen=True)
class LoginSpec:
    """見張りへの指定。秘密そのものは持たず、読む関数だけを持つ（送るときにだけ読む）。

    - `username`：ユーザー名（機器一覧の欄が先、無ければ資格情報のもの。決めるのは gui/credential_use.py）
    - `read_password`：ログインのパスワードを読む関数（無い・保管庫にない・読めないときは None を返すか、例外を出す）
    - `read_enable`：特権のパスワードを読む関数（資格情報が特権のパスワードを持たなければ None）
    - `username_patterns`・`password_patterns`：機器ごと・フォルダごとに足した聞く形（最初から持つ形に足される）
    - `credential`：資格情報の名前（知らせの文に入れる。秘密ではない）
    - `auto`：自動ログインをするか（Telnet・シリアルは真。SSH は接続の手続きの中で認証するので偽）
    """

    credential: str = ""
    username: str | None = None
    read_password: SecretReader | None = None
    read_enable: SecretReader | None = None
    username_patterns: tuple[str, ...] = ()
    password_patterns: tuple[str, ...] = ()
    auto: bool = True


@dataclass
class _Ask:
    ask_id: int
    keys: int  # 聞いたときの、人の打鍵の数


class LoginWatch:
    """1本の端末の見張り。`attach` でセッションにつなぎ、`start` で始め、`close` で止める。"""

    def __init__(self, session, screen: ScreenModel, spec: LoginSpec, *, clock: Callable[[], float] = time.monotonic,
                 wait_seconds: float | None = None, repeat_seconds: float | None = None,
                 poll_seconds: float = POLL_SECONDS, snapshot_wait: float = SNAPSHOT_WAIT_SECONDS,
                 enable_watch_seconds: float = ENABLE_WATCH_SECONDS,
                 send_wait_seconds: float = SEND_WAIT_SECONDS) -> None:
        self._session = session
        self._screen = screen
        self._spec = spec
        self._clock = clock
        self._poll = poll_seconds
        self._snapshot_wait = snapshot_wait
        self._enable_watch = enable_watch_seconds
        self._send_wait = send_wait_seconds
        self._password_cues = compile_cues(BUILTIN_PASSWORD_PATTERNS, spec.password_patterns)
        self._machine: AutoLogin | None = None
        if spec.auto:
            options: dict[str, float] = {}
            if wait_seconds is not None:
                options["wait_seconds"] = wait_seconds
            if repeat_seconds is not None:
                options["repeat_seconds"] = repeat_seconds
            self._machine = AutoLogin(
                username_patterns=spec.username_patterns, password_patterns=spec.password_patterns,
                can_send_username=bool(spec.username), can_send_password=spec.read_password is not None,
                clock=clock, **options)

        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._newlines = 0  # 機器から届いた改行の数（受け手が数える）
        self._keys = 0  # 人の打鍵の数
        self._pending: _Ask | None = None
        self._ask_serial = 0
        self._enter_serial = 0
        self._asked_enter = 0
        self._enter_mark = 0
        self._priv_until = 0.0
        self._priv_active = False

    # ---------------------------------------------------------------- つなぐ・始める・止める

    def attach(self) -> None:
        """見えない画面の受け手の次・送った文字の受け口・事件の受け口にこの見張りをつなぐ（セッションを始める前に呼ぶ）。"""
        from commandpilot.terminal.session import RECEIVER_WATCH

        self._session.add_receiver(RECEIVER_WATCH, self.feed)
        self._session.add_sent_handler(self.on_sent)
        self._session.add_event_handler(self.on_event)

    def start(self) -> None:
        if self._thread is not None:
            raise RuntimeError("もう始めている")
        self._thread = threading.Thread(target=self._run, name="terminal-login-watch", daemon=True)
        self._thread.start()

    def close(self) -> None:
        """見張りを止める（何度呼んでもよい）。機器へは何も書かない。"""
        self._stop.set()
        self._wake.set()
        with self._lock:
            self._pending = None
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(2.0)
        try:
            self._session.remove_event_handler(self.on_event)
            self._session.remove_sent_handler(self.on_sent)
            from commandpilot.terminal.session import RECEIVER_WATCH

            self._session.remove_receiver(RECEIVER_WATCH)
        except Exception:
            pass

    @property
    def auto_enabled(self) -> bool:
        """自動ログインをする指定か（SSH は偽。REQ-31：切断でタブを閉じるかの判断に使う）。"""
        return self._machine is not None

    @property
    def auto_finished(self) -> bool:
        """自動ログインが終わったか（しない設定のときも真）。"""
        return self._machine is None or self._machine.finished

    @property
    def pending_ask(self) -> int | None:
        """聞いている途中の特権のパスワードの確認の番号（無ければ None）。"""
        with self._lock:
            return self._pending.ask_id if self._pending is not None else None

    # ---------------------------------------------------------------- セッションから（待たない）

    def feed(self, text: str) -> None:
        """セッションの受け手（読みのスレッドから呼ばれる）。改行の数を数えて、見張りのスレッドを起こすだけ。"""
        if text:
            found = len(_NEWLINE.findall(text))
            if found:
                self._newlines += found
            self._wake.set()

    def on_sent(self, source: str, text: str, name: str | None = None) -> None:
        """機器へ書けた文字の受け口。人の打鍵（KEYS）を見る。Enter があれば、見張りを（また）始める。
        人が Enter 以外の文字を打った・貼り付け・登録コマンド・AI が送ったときは、人が引き取ったので自動ログインを終える（2026-12-09）。"""
        if not text or source == LOGIN:
            return
        if source != KEYS:
            if self._machine is not None:
                self._machine.human_typed()
            return
        cancel: _Ask | None = None
        with self._lock:
            self._keys += 1
            cancel, self._pending = self._pending, None
            if "\r" in text or "\n" in text:
                self._enter_serial += 1
                self._enter_mark = self._newlines
                self._priv_until = self._clock() + self._enable_watch
                self._priv_active = self._spec.read_enable is not None
        if self._machine is not None:
            if text.strip("\r\n"):
                self._machine.human_typed()  # Enter 以外の文字：人がユーザー名・コマンドを打っている
            else:
                self._machine.human_enter()
        if cancel is not None:
            self._emit_close(cancel.ask_id, CLOSE_TYPED)
        self._wake.set()

    def on_event(self, event: TerminalEvent) -> None:
        """セッションの事件の受け口。AI の番の始まりで確認を取り消し、切断で見張りを止める。"""
        if event.kind == KIND_AI_TURN and event.reason == "begin":
            with self._lock:
                cancel, self._pending = self._pending, None
            if cancel is not None:
                self._emit_close(cancel.ask_id, CLOSE_AI_TURN)
        elif event.kind == KIND_CLOSED:
            self._stop.set()
            self._wake.set()

    # ---------------------------------------------------------------- 特権のパスワードの答え（画面から）

    def answer(self, ask_id: int, send: bool) -> str:
        """「送る」「送らない」の答え。返り値は ANSWER_*。送るのは、番号が今の確認のもので、その後に人が打っておらず、AI の番でなく、
        新しい写しでもパスワードの形のときだけ。それ以外は送らない。"""
        with self._lock:
            pending = self._pending
            if pending is None or isinstance(ask_id, bool) or pending.ask_id != ask_id:
                return ANSWER_UNKNOWN
            self._pending = None
            typed = self._keys != pending.keys
        if send is not True:
            self._emit_close(pending.ask_id, CLOSE_DECLINED)
            return ANSWER_DECLINED
        if typed or self._stop.is_set() or self._session.is_ai_turn or not self._password_cue_now():
            self._emit_close(pending.ask_id, CLOSE_STALE)
            return ANSWER_STALE
        keys = pending.keys
        result = self._send_secret(self._spec.read_enable, WHAT_ENABLE, guard=lambda: self._keys_unchanged(keys))
        self._emit_close(pending.ask_id, CLOSE_SENT if result == ANSWER_SENT else
                         CLOSE_STALE if result == ANSWER_STALE else CLOSE_FAILED)
        return result

    def _keys_unchanged(self, keys: int) -> bool:
        """人の打鍵の数が、合図を見たときから変わっていないか（送信の口が秘密を書く直前に呼ぶ）。"""
        with self._lock:
            return self._keys == keys

    def _password_cue_now(self) -> bool:
        snapshot = self._screen.snapshot(self._snapshot_wait)
        return (isinstance(snapshot, ScreenSnapshot) and not snapshot.in_alternate_screen
                and is_cue(snapshot.cursor_left_text, self._password_cues))

    # ---------------------------------------------------------------- 見張りのスレッド

    def _run(self) -> None:
        while not self._stop.is_set():
            self._wake.wait(self._poll)
            self._wake.clear()
            if self._stop.is_set():
                return
            try:
                self._step()
            except Exception:  # 見張りの失敗で接続を止めない。文には例外の中身を入れない
                self._machine_stop()
                self._emit_notice(NOTICE_SCREEN_BROKEN, MESSAGE_SCREEN_BROKEN)

    def _machine_stop(self) -> None:
        if self._machine is not None:
            self._machine.stop()

    def _auto_active(self) -> bool:
        return self._machine is not None and not self._machine.finished

    def _priv_watching(self) -> bool:
        with self._lock:
            if not self._priv_active:
                return False
            if self._clock() > self._priv_until:
                self._priv_active = False
                return False
            return self._pending is None and self._asked_enter != self._enter_serial

    def _step(self) -> None:
        auto = self._auto_active()
        priv = self._priv_watching()
        if not auto and not priv:
            return
        with self._lock:
            keys = self._keys  # 写しを取る前の人の打鍵の数（書く直前に、変わっていないかを確かめる）
        snapshot = self._screen.snapshot(self._snapshot_wait)
        if isinstance(snapshot, ScreenUnavailable):
            if snapshot.reason == "broken":
                if auto:
                    self._machine_stop()
                    self._emit_notice(NOTICE_SCREEN_BROKEN, MESSAGE_SCREEN_BROKEN)
                with self._lock:
                    self._priv_active = False
                return
            if auto and self._machine is not None:  # 画面が遅れているだけ。時間だけは進める
                self._handle(self._machine.tick())
            return
        newlines = self._newlines  # 写しを取ったあとで読む（写しより新しい改行を、合図の前の改行と数えない向き）
        line = "" if snapshot.in_alternate_screen else snapshot.cursor_left_text
        if auto and self._machine is not None:
            action = self._machine.observe(line, newlines) if line else None
            self._handle(action if action is not None else self._machine.tick(), keys)  # 合図が無くても時間は進める
        if priv and self._machine_done():
            self._priv_step(line, newlines)

    def _machine_done(self) -> bool:
        return self._machine is None or self._machine.finished

    def _handle(self, action: LoginAction | None, keys: int | None = None) -> None:
        if action is None:
            return
        if action.kind == "notify":
            self._emit_notice(action.code, action.message)
            return
        what = action.what
        guard = (lambda: self._keys_unchanged(keys)) if keys is not None else None
        confirm = lambda: self._cue_still_shown(what)  # noqa: E731 - 秘密を読んだあと、送る直前の確かめ
        if what == SEND_PASSWORD:
            result = self._send_secret(self._spec.read_password, SEND_PASSWORD, guard=guard, confirm=confirm)
        else:
            result = self._send_secret(self._username_reader, WHAT_USERNAME, guard=guard, confirm=confirm)
        if result != ANSWER_SENT:
            self._machine_stop()

    def _cue_still_shown(self, what: str) -> bool:
        """送る直前に、新しい写しでも同じ合図（ユーザー名・パスワードの形）が出ているか（2026-12-09 バグ調査：見てから書くまでの間に
        画面が変わっていたら送らない）。"""
        machine = self._machine
        if machine is None:
            return False
        snapshot = self._screen.snapshot(self._snapshot_wait)
        if not isinstance(snapshot, ScreenSnapshot) or snapshot.in_alternate_screen:
            return False
        return classify_line(snapshot.cursor_left_text, machine.username_cues, machine.password_cues) == what

    def _username_reader(self) -> str | None:
        return self._spec.username

    def _priv_step(self, line: str, newlines: int) -> None:
        """人の Enter のあと、パスワードの形になったら、その Enter につき1回だけ聞く。"""
        if not line or self._session.is_ai_turn or not is_cue(line, self._password_cues):
            return
        with self._lock:
            if (not self._priv_active or self._pending is not None or self._asked_enter == self._enter_serial
                    or newlines <= self._enter_mark):
                return
            self._ask_serial += 1
            self._asked_enter = self._enter_serial
            self._pending = _Ask(self._ask_serial, self._keys)
            ask_id = self._pending.ask_id
        self._session.emit_event(TerminalEvent(KIND_PRIVILEGED, PRIVILEGED_ASK, PRIVILEGED_QUESTION, ref=ask_id))

    # ---------------------------------------------------------------- 送る・知らせる

    def _send_secret(self, reader: SecretReader | None, what: str, *, guard: Callable[[], bool] | None = None,
                     confirm: Callable[[], bool] | None = None) -> str:
        """秘密を読んで、送信の口のログインの口で送る。読んだ文字は送ったら捨てる。返り値は ANSWER_SENT・ANSWER_STALE・ANSWER_FAILED。

        `confirm` は秘密を読んだあと・頼む直前に、`guard` は送信の口が書く直前に呼ぶ確かめ（偽なら送らない。合図が消えた・人が打った）。"""
        if reader is None:
            self._emit_notice(NOTICE_NO_PASSWORD, MESSAGE_NO_PASSWORD)
            return ANSWER_FAILED
        try:
            text = reader()
        except Exception:  # 保管庫が読めない：例外の文は出さない（項目名を知らせるのは資格情報の側）
            self._emit_notice(NOTICE_SECRET_UNAVAILABLE, self._unavailable_message())
            return ANSWER_FAILED
        # ログインのパスワードの空は「パスワードなし」（Enter だけ送る。決定者 2026-12-09）。ユーザー名・特権のパスワードの空は送らない
        if not text and what != SEND_PASSWORD:
            self._emit_notice(NOTICE_NO_PASSWORD, MESSAGE_NO_PASSWORD)
            return ANSWER_FAILED
        if confirm is not None and not confirm():
            del text
            self._emit_notice(NOTICE_CUE_GONE, MESSAGE_CUE_GONE)
            return ANSWER_STALE
        ticket = self._session.send_login(text, what, guard=guard) if guard is not None else self._session.send_login(text, what)
        del text
        outcome = ticket.wait(self._send_wait)
        if outcome is None:
            # 待ちを諦める。まだ書き始めていなければ取り下げて、秘密があとから書かれないようにする。
            # 書き始めていた・書き終えていたときは、札の結果を見直す（結果不明を、送れなかったとは扱わない）
            if self._session.withdraw_login(ticket):
                self._emit_notice(NOTICE_SEND_TIMEOUT, MESSAGE_SEND_TIMEOUT)
                return ANSWER_FAILED
            outcome = ticket.wait(self._send_wait)
        if outcome == SENT:
            return ANSWER_SENT
        if outcome is None or outcome == UNKNOWN:
            self._emit_notice(NOTICE_SEND_UNKNOWN, MESSAGE_SEND_UNKNOWN)  # 送れたかどうか分からない。手で打ち直すようには言わない
        elif ticket.reason == DROP_STALE:
            self._emit_notice(NOTICE_CUE_GONE, MESSAGE_CUE_GONE)
            return ANSWER_STALE
        elif ticket.reason in (DROP_AI_TURN, DROP_HELD):
            self._emit_notice(NOTICE_BLOCKED, MESSAGE_BLOCKED)
        elif ticket.reason != DROP_CLOSED:
            self._emit_notice(NOTICE_BLOCKED, "ログインの送信ができなかったので、自動ログインを中止しました。手動で入力してください")
        return ANSWER_FAILED

    def _unavailable_message(self) -> str:
        name = self._spec.credential
        where = f"認証情報「{name}」" if name else "認証情報"
        return f"{where}のパスワードを読み取れなかったので、自動ログインを中止しました。手動で入力してください"

    def _emit_notice(self, code: str, message: str) -> None:
        self._session.emit_event(TerminalEvent(KIND_AUTOLOGIN, code, message))

    def _emit_close(self, ask_id: int, why: str) -> None:
        self._session.emit_event(TerminalEvent(KIND_PRIVILEGED, PRIVILEGED_CLOSE, why, ref=ask_id))
