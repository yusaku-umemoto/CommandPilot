"""端末の送信の口と、知らせの事件（ADR-0010 決定4・5、ADR-0008 決定2、ADR-0013 決定1）。

機器へ書くのはこの部品だけ。書くのは専用の「送りのスレッド」で、次の2つの列を持つ。

- ふだんの列：人の打鍵・貼り付け・登録コマンド・AI の送信。順番に送る。項目ごとに行ごと・文字ごとの待ち時間を付けられる。
- 優先の口：中止と Ctrl+C。ふだんの列を待たず、読みのスレッドの水位の待ちとも関係なく先に送る。送るときは
  ふだんの列の残りを捨てる。

AI が打っている間（AI の番）と、送信を止めている間は、止める対象の入力を送らずに捨てる。ためて後で送ることはしない。
捨てたときは事件で知らせる。事件の説明の文に、送ろうとした文字そのものは入れない（人の打鍵にパスワードが入りうる）。

画面・端末ログなど、受け手を呼ぶことはしない。事件は `emit`（待たない関数。この部品を呼び返さない）へ渡す。
"""

from __future__ import annotations

import re
import secrets
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from typing import Final

from commandpilot.terminal.decode import DEFAULT_ENCODING, encode_for_send
from commandpilot.terminal.errors import ChannelClosed, NotSupported

# ---- 事件 ----

KIND_CLOSED: Final = "closed"  # 切断した。理由は disconnected（相手が切った）か user（こちらが閉じた）
KIND_RECEIVER_FAILED: Final = "receiver_failed"  # 受け手が失敗した。理由は受け手の種類の名前
KIND_INPUT_DROPPED: Final = "input_dropped"  # 入力を捨てた。理由は DROP_*
KIND_PAUSED: Final = "paused"  # 水位で読みを止めた
KIND_RESUMED: Final = "resumed"  # 水位で止めた読みを再開した
KIND_AI_TURN: Final = "ai_turn"  # AI の番。理由は begin・end・manual
KIND_HOLD: Final = "hold"  # 送信の止め。理由は on・off
KIND_TERMINAL_LOG: Final = "terminal_log"  # 端末ログの知らせ（REQ-15）。理由は LOG_*
KIND_BREAK: Final = "break"  # 人が Break を送った（理由は BREAK_SENT）。SSH では送れない（BREAK_NOT_SUPPORTED。REQ-18）
KIND_SIGNAL: Final = "signal"  # 人が DTR・RTS を切り替えた。理由は SIGNAL_*（REQ-18）
KIND_AUTOLOGIN: Final = "autologin"  # 自動ログインの知らせ（REQ-23）。理由は AUTOLOGIN_*。文に秘密は入れない
KIND_PRIVILEGED: Final = "privileged"  # 特権のパスワードを送るかの確認（REQ-23）。理由は ask（ref が確認の番号）・close
KIND_REGISTERED: Final = "registered"  # 登録コマンドを送る流れの知らせ（REQ-26）。理由は registered_run.py の REASON_*。文に機器の出力は入れない
KIND_HOP: Final = "hop"  # AI が別の機器へ乗り込んだ・戻った・失敗した（REQ-65）。理由は hop_enter・hop_leave・hop_failed。文に秘密・機器の出力は入れない
EVENT_KINDS: Final = (KIND_CLOSED, KIND_RECEIVER_FAILED, KIND_INPUT_DROPPED, KIND_PAUSED, KIND_RESUMED,
                      KIND_AI_TURN, KIND_HOLD, KIND_TERMINAL_LOG, KIND_BREAK, KIND_SIGNAL, KIND_AUTOLOGIN,
                      KIND_PRIVILEGED, KIND_REGISTERED, KIND_HOP)

PRIVILEGED_ASK: Final = "ask"
PRIVILEGED_CLOSE: Final = "close"

BREAK_SENT: Final = "sent"
BREAK_NOT_SUPPORTED: Final = "not_supported"
SIGNAL_DTR_ON: Final = "dtr_on"
SIGNAL_DTR_OFF: Final = "dtr_off"
SIGNAL_RTS_ON: Final = "rts_on"
SIGNAL_RTS_OFF: Final = "rts_off"

LOG_WRITE_FAILED: Final = "write_failed"  # 端末ログに書けなくなった（AI・貼り付け・登録コマンドを止めた）
LOG_RECOVERED: Final = "recovered"  # 書けるようになった（止めを外した）
LOG_LOW_SPACE: Final = "low_space"  # 置き場所の空きが少ない
LOG_PAGER_KEPT: Final = "pager_kept"  # ページャの表示を①から除けなかった（末尾になかった）
LOG_USER_PAUSED: Final = "user_paused"  # 人が端末ログを一時停止した（REQ-31。AI の送信だけを止めた）
LOG_USER_RESUMED: Final = "user_resumed"  # 人が端末ログを再開した
LOG_SWITCHED: Final = "switched"  # 人がログのファイルを切り替えた

DROP_AI_TURN: Final = "ai_turn"  # 「AI が打っています」
DROP_HELD: Final = "held"  # 送信を止めている
DROP_PRIORITY: Final = "priority"  # 優先の口でふだんの列の残りを捨てた
DROP_ENCODE: Final = "encode"  # 接続の文字コードにできない
DROP_TOKEN: Final = "token"  # AI の番の合言葉が違う（AI の番でないときも）
DROP_CLOSED: Final = "closed"  # 閉じた後・切れた後
DROP_LOG_PAUSED: Final = "log_paused"  # 人が端末ログを一時停止している（AI の送信だけを断る。REQ-31）
DROP_WITHDRAWN: Final = "withdrawn"  # 結果を待つ側が諦めて、まだ書き始めていない項目を取り下げた（ログインの口。REQ-23）
DROP_STALE: Final = "stale"  # ログインの口：書く直前の確かめ（頼んだ側の guard）が通らなかった（人が打った。2026-12-09）
DROP_PASTE_LINE: Final = "paste_line"  # 貼り付けの送りかけの行が入力行に残っている（AI の送信を断る。2026-12-09 決定者）

# AI の番が貼り付けの行の途中で始まったとき、その行を改行まで書き終えるのを待つ上限（秒。2026-12-09 決定者）。
# 過ぎたら貼り付けをそこで止め、行が入力行に残っているとして AI の送信を断る（半端な行の上に AI のコマンドを送らない）
PASTE_LINE_WAIT_SECONDS: Final = 2.0
PASTE_LINE_LEFT_MESSAGE: Final = (
    "貼り付けの行の途中で AI が操作を始めたため、行を最後まで送れませんでした。入力行に送りかけの行が残っているため、"
    "AI の送信を停止しました。［手動で操作］で行を消すか Enter を押してから、やり直してください")

AI_TYPING_MESSAGE: Final = "AI がコマンドを実行中です"
LOG_PAUSED_MESSAGE: Final = "端末ログを一時停止しているため、AI の送信を停止しました。再開すると送信できます"
# 人の Break・DTR・RTS は、AI の番の間は捨てる（決定者の回答。中止と Ctrl+C だけが AI の番の間も効く）
AI_TYPING_BREAK_MESSAGE: Final = (
    "AI がコマンドを実行中です。Break を送信するには先に［手動で操作］か［中止］を押してください")
AI_TYPING_SIGNAL_MESSAGE: Final = (
    "AI がコマンドを実行中です。DTR・RTS を切り替えるには先に［手動で操作］か［中止］を押してください")

# 人の操作（ふだんの列に入れる、文字を送らない項目）
CONTROL: Final = "control"
ACTION_BREAK: Final = "break"
ACTION_DTR: Final = "dtr"
ACTION_RTS: Final = "rts"


@dataclass(frozen=True)
class TerminalEvent:
    """知らせの事件。種類・理由・説明の文だけを持つ（送ろうとした文字は入れない）。"""

    kind: str
    reason: str = ""
    message: str = ""
    ref: int = 0  # 番号つきの知らせ（特権のパスワードの確認）の番号。ふつうは 0


Emit = Callable[[TerminalEvent], None]
# 機器へ実際に書けた文字の受け口。(出どころ（KEYS・PASTE・REGISTERED・AI）, 書けた文字) を渡す。送りのスレッドから呼ばれる。
# 登録コマンドの1行のときだけ、3つ目の引数に登録コマンドの名前が付く（名前の無いときは2つだけで呼ぶ。REQ-26）
SentHandler = Callable[..., None]

# ---- 送った結果の札 ----

SENT: Final = "sent"  # 送れた
DROPPED: Final = "dropped"  # 1バイトも送っていない
UNKNOWN: Final = "unknown"  # 書きかけで失敗した・書いた後の切断で確かめられない。成功として扱わず、送り直さない（ADR-0013）


class SendTicket:
    """`send_ai` が返す、送った結果の札。送信ゲートが結果を待つ。"""

    def __init__(self) -> None:
        self._done = threading.Event()
        self._result: str | None = None
        self._reason = ""

    @property
    def result(self) -> str | None:
        """`SENT`・`DROPPED`・`UNKNOWN`。まだ決まっていなければ None。"""
        return self._result

    @property
    def reason(self) -> str:
        return self._reason

    def wait(self, timeout: float | None = None) -> str | None:
        """結果が決まるまで待つ。期限が来て決まっていなければ None。"""
        self._done.wait(timeout)
        return self._result

    def _resolve(self, result: str, reason: str = "") -> None:
        if self._done.is_set():
            return
        self._result = result
        self._reason = reason
        self._done.set()


# ---- 改行 ----

ENTERS: Final = {"CR": "\r", "LF": "\n", "CRLF": "\r\n"}
DEFAULT_ENTER: Final = "CR"
CTRL_C: Final = "\x03"

# Backspace キーで送る文字（接続ごとに選ぶ。SSH・Telnet・シリアルで同じ設定）。画面（xterm.js）は 0x7F を送ってくる
BACKSPACES: Final = {"DEL": "\x7f", "BS": "\x08"}
DEFAULT_BACKSPACE: Final = "DEL"
CHUNK_CHARS: Final = 1024  # 待ち時間なしのとき、1回に書く文字数のおよその上限（優先の口がすぐ割り込めるように）

_LINE_BREAK = re.compile(r"\r\n|\r|\n")
_KEY_BREAK = re.compile(r"\r\n?")

# 入力の出どころ
KEYS: Final = "keys"
PASTE: Final = "paste"
REGISTERED: Final = "registered"
AI: Final = "ai"
LOGIN: Final = "login"  # 自動ログインと特権のパスワード（REQ-23）。送ったかを知らせるときは、文字そのものではなく WHAT_* の名前だけを渡す
_SOURCE_LABEL = {KEYS: "キー入力", PASTE: "貼り付け", REGISTERED: "登録コマンド", AI: "AI の送信", LOGIN: "自動ログインの送信"}
_HELD_SOURCES = (PASTE, REGISTERED, AI, LOGIN)
# AI の番に人の入力を捨てたときの知らせの主語（REQ-83）
_AI_TURN_SUBJECT = {KEYS: "キー入力は", PASTE: "貼り付けは", REGISTERED: "登録コマンドは", LOGIN: "自動ログインの送信は"}

# ログインの口で何を送ったか（送った知らせと端末ログの注釈に渡す名前。秘密の文字は渡さない）
WHAT_USERNAME: Final = "username"
WHAT_PASSWORD: Final = "password"
WHAT_ENABLE: Final = "enable"
LOGIN_WHATS: Final = (WHAT_USERNAME, WHAT_PASSWORD, WHAT_ENABLE)


def _pieces(text: str, size: int) -> list[str]:
    """1回に書く分に切る。CR LF は切れ目で割らない（Telnet で単独の CR を CR NUL にするので、割ると CR NUL LF になる。2026-12-09）。"""
    pieces: list[str] = []
    start = 0
    while start < len(text):
        end = min(start + size, len(text))
        if end < len(text) and text[end - 1] == "\r" and text[end] == "\n":
            end += 1
        pieces.append(text[start:end])
        start = end
    return pieces


def _guard_ok(guard: Callable[[], bool]) -> bool:
    """書く直前の確かめを呼ぶ。例外は「通らない」とみなす（送らない向き）。"""
    try:
        return guard() is True
    except Exception:
        return False


def check_enter(enter: str) -> str:
    if enter not in ENTERS:
        raise ValueError(f"Enter の改行が違う: {enter!r}（CR・LF・CRLF のどれか）")
    return enter


def check_backspace(backspace: str) -> str:
    if backspace not in BACKSPACES:
        raise ValueError(f"Backspace の文字が違う: {backspace!r}（DEL・BS のどちらか）")
    return backspace


@dataclass
class _Item:
    source: str
    text: str  # 改行を直した後の文字
    eol: str
    line_delay_ms: int = 0
    char_delay_ms: int = 0
    ticket: SendTicket | None = None
    written: int = 0
    abandoned: bool = False
    action: str | None = None  # 人の操作（Break・DTR・RTS）。文字は送らない
    on: bool = False  # DTR・RTS をオンにするか
    what: str = ""  # ログインの口（LOGIN）で何を送るか（WHAT_*）
    started: bool = False  # ログインの口：書き始めた（もう取り下げられない）
    name: str | None = None  # 登録コマンドの1行の口：登録コマンドの名前（送った文字の受け口へ渡す）
    whole: bool = False  # 登録コマンドの1行の口：書き始めたら、中止が来ても最後まで書く
    abort_mark: int | None = None  # 登録コマンドの1行の口：頼んだときの中止の回数（変わっていたら書かずに捨てる）
    via_ai: bool = False  # ログインの口：AI の番の合言葉が合ったうえで頼まれた（乗り込み先へのログイン。REQ-65）。AI の番が終わったら捨てる
    guard: Callable[[], bool] | None = None  # ログインの口：書く直前に呼ぶ確かめ（偽なら書かずに捨てる。2026-12-09）
    stop_after_line: bool = False  # 貼り付け：AI の番が行の途中で始まった。今の行を改行まで書いたら、残りの行は捨てる（2026-12-09）
    line_expired: bool = False  # 貼り付け：今の行を書き終えるのを待つ上限を過ぎた。次の部分から書かない（2026-12-09）


class SendPort:
    """機器への送信の口。`channel` は `write(text)` を持つ `LinkChannel`（文字コードは `encoding` と同じにしておく）。"""

    def __init__(self, channel, emit: Emit, *, encoding: str = DEFAULT_ENCODING, enter: str = DEFAULT_ENTER,
                 chunk_chars: int = CHUNK_CHARS, backspace: str = DEFAULT_BACKSPACE, on_broken: Callable[[], None] | None = None,
                 on_sent: SentHandler | None = None) -> None:
        if chunk_chars < 1:
            raise ValueError("chunk_chars は 1 以上")
        encode_for_send("", encoding)  # 文字コードの名前を確かめる
        self._channel = channel
        self._emit = emit
        self._encoding = encoding
        self._enter = check_enter(enter)
        self._backspace = check_backspace(backspace)
        self._chunk = chunk_chars
        self._on_broken = on_broken
        self._on_sent = on_sent
        self._cv = threading.Condition()
        self._queue: deque[_Item] = deque()
        self._priority: deque[str] = deque()
        self._current: _Item | None = None
        self._ai_token: str | None = None
        self._holds: dict[int, str] = {}
        self._ai_holds: dict[int, str] = {}  # AI の送信だけの止め（端末ログの一時停止。REQ-31）
        self._next_hold = 1
        self._closed = False
        self._thread: threading.Thread | None = None
        self._abort_count = 0  # 中止（優先の口）を受けた回数（REQ-26。登録コマンドの流れが「中止されたか」を見る）
        self._typed = 0  # 人が Enter・Ctrl+C のあとに打った、まだ送っていない（打ちかけの）文字の数
        self._typed_signal = False  # 矢印などの合図を打った（次の Enter まで「打ちかけあり」とする）
        # 貼り付けの行の書きかけ（送りのスレッドが鍵の中で決める）：None＝書きかけの行なし、
        # "eol"＝改行で終わる行を書いている途中、"tail"＝改行の無い最後の行を書いている（書き終えても改行は来ない）
        self._paste_line: str | None = None
        self._paste_left = False  # 貼り付けの送りかけの行が入力行に残った（人が Enter・Ctrl+C・Ctrl+U を打つまで「打ちかけあり」）

    # ---------------------------------------------------------------- 設定・状態

    @property
    def abort_count(self) -> int:
        """中止（`abort`・Ctrl+C。人の Ctrl+C を含む）を受けた回数。"""
        with self._cv:
            return self._abort_count

    @property
    def has_unsent_typing(self) -> bool:
        """人が Enter・Ctrl+C のあとに、まだ送っていない文字（打ちかけ）を打っているか。矢印などの合図は次の Enter まで「あり」。
        貼り付けを行の途中で止めた（送りかけの行が入力行に残った）ときも、次の Enter・Ctrl+C・Ctrl+U まで「あり」。"""
        with self._cv:
            return self._typed > 0 or self._typed_signal or self._paste_left

    def _track_typing_locked(self, text: str) -> None:
        for char in text:
            if char in "\r\n\x03\x15":  # Enter・Ctrl+C・Ctrl+U（行を消す）
                self._typed = 0
                self._typed_signal = False
                self._paste_left = False
            elif char in "\x7f\x08":
                self._typed = max(self._typed - 1, 0)
            elif char == "\x1b" or ord(char) < 0x20:  # 矢印などの合図・Tab・そのほかの制御文字：何が起きたか分からない
                self._typed_signal = True
            else:
                self._typed += 1

    @property
    def enter(self) -> str:
        return self._enter

    def set_enter(self, enter: str) -> None:
        check_enter(enter)
        with self._cv:
            self._enter = enter

    @property
    def backspace(self) -> str:
        return self._backspace

    def set_backspace(self, backspace: str) -> None:
        """Backspace キーで送る文字を切り替える（`DEL`＝0x7F・`BS`＝0x08）。人の打鍵だけに効く。"""
        check_backspace(backspace)
        with self._cv:
            self._backspace = backspace

    @property
    def is_ai_turn(self) -> bool:
        return self._ai_token is not None

    @property
    def is_held(self) -> bool:
        return bool(self._holds)

    @property
    def is_ai_held(self) -> bool:
        """AI の送信だけの止め（端末ログの一時停止）があるか。"""
        return bool(self._ai_holds)

    @property
    def is_closed(self) -> bool:
        return self._closed

    # ---------------------------------------------------------------- スレッド

    def start(self) -> None:
        if self._thread is not None:
            raise RuntimeError("もう始めている")
        self._thread = threading.Thread(target=self._run, name="terminal-sender", daemon=True)
        self._thread.start()

    def join(self, timeout: float | None = None) -> None:
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout)

    def close(self) -> None:
        """送りを終える。ふだんの列の残りは送らずに捨てる。機器へ何も書かない。何度呼んでもよい。"""
        with self._cv:
            if self._closed:
                return
            self._closed = True
            self._discard_queue_locked(DROPPED, DROP_CLOSED)
            self._priority.clear()
            self._ai_token = None
            self._cv.notify_all()

    # ---------------------------------------------------------------- ふだんの列

    def send_keys(self, text: str) -> None:
        """人の打鍵。ちょうど Ctrl+C の1文字なら優先の口へ回す。打鍵の CR は Enter の改行に、0x7F は Backspace の文字に直す。"""
        if text == CTRL_C:
            self.send_ctrl_c()
            return
        self._enqueue(KEYS, text, 0, 0)

    def send_paste(self, text: str, line_delay_ms: int = 0, char_delay_ms: int = 0) -> None:
        """貼り付け。行の区切りは Enter の改行に直す。"""
        self._enqueue(PASTE, text, line_delay_ms, char_delay_ms)

    def send_registered(self, text: str, line_delay_ms: int = 0, char_delay_ms: int = 0) -> None:
        """登録コマンド。行の区切りは Enter の改行に直す。"""
        self._enqueue(REGISTERED, text, line_delay_ms, char_delay_ms)

    def _normalize(self, source: str, text: str) -> tuple[str, str]:
        eol = ENTERS[self._enter]
        if source == KEYS:
            # 打鍵の 0x7F は Backspace キー。選んだ文字に直す（Ctrl+H の 0x08 はそのまま。貼り付け・登録・AI は直さない）
            text = text.replace("\x7f", BACKSPACES[self._backspace])
            # 打鍵の CR と CRLF は Enter の改行に直す（CRLF の設定で \r\n を \r\n\n にしない。2026-12-09）。単独の LF（Ctrl+J）はそのまま
            return _KEY_BREAK.sub(lambda _m: eol, text), eol
        return _LINE_BREAK.sub(lambda _m: eol, text), eol

    def _enqueue(self, source: str, text: str, line_delay_ms: int, char_delay_ms: int) -> None:
        if line_delay_ms < 0 or char_delay_ms < 0:
            raise ValueError("待ち時間は 0 以上（ミリ秒）")
        if not text:
            return
        normalized, eol = self._normalize(source, text)
        try:
            encode_for_send(normalized, self._encoding)
        except UnicodeEncodeError:
            self._drop(source, DROP_ENCODE, len(text), "接続の文字コードにできない文字がある")
            return
        with self._cv:
            reason = self._block_reason_locked(source)
            if reason is None:
                self._queue.append(_Item(source, normalized, eol, line_delay_ms, char_delay_ms))
                if source == KEYS:
                    self._track_typing_locked(text)
                self._cv.notify_all()
                return
        self._drop(source, reason, len(text))

    def _block_reason_locked(self, source: str) -> str | None:
        if self._closed:
            return DROP_CLOSED
        if source != AI and self._ai_token is not None:
            return DROP_AI_TURN
        if self._holds and source in _HELD_SOURCES:
            return DROP_HELD
        return None

    def _drop(self, source: str, reason: str, chars: int, note: str = "") -> None:
        label = _SOURCE_LABEL.get(source, source)
        if reason == DROP_AI_TURN:  # REQ-83：何をしたかと、送っていないことを言う（文字の数は出さない）
            subject = _AI_TURN_SUBJECT.get(source, f"{label}は")
            self._emit(TerminalEvent(KIND_INPUT_DROPPED, reason, f"AI が操作中なので、{subject}送っていません"))
            return
        head = {
            DROP_AI_TURN: AI_TYPING_MESSAGE,
            DROP_HELD: "送信を停止しています",
            DROP_LOG_PAUSED: LOG_PAUSED_MESSAGE,
            DROP_CLOSED: "接続が閉じています",
            DROP_TOKEN: "AI の操作権のトークンが一致しません",
            DROP_PASTE_LINE: "入力行に貼り付けの送りかけの行が残っているため、AI の送信を停止しました",
        }.get(reason, note or reason)
        # ログインの口は、パスワードの長さが分かるので文字数を書かない
        tail = f"{label}は送っていません" if source == LOGIN else f"{label} {chars} 文字は送っていません"
        self._emit(TerminalEvent(KIND_INPUT_DROPPED, reason, f"{head}（{tail}）"))

    # ---------------------------------------------------------------- ログインの口（REQ-23）

    def send_login(self, text: str, what: str, guard: Callable[[], bool] | None = None) -> SendTicket:
        """自動ログインのユーザー名・パスワードと、人が「送る」を選んだ特権のパスワードを送る口（これが唯一）。
        text に Enter の改行を付けて1回で書く。結果は札で返す。AI の番の間・送信を止めている間・閉じた後・文字コードにできない
        ときは送らない（破棄した知らせの文に文字は入れない）。送れたら、送った知らせへ渡すのは what の名前だけ（文字は渡さない）。
        `guard` を渡すと、送りのスレッドが書く直前に呼び、偽（か例外）なら書かずに捨てる（札の理由は `DROP_STALE`。合図を見てから
        書くまでの間に、前に並んでいた人の打鍵が書かれた、など）。"""
        if what not in LOGIN_WHATS:
            raise ValueError(f"送るものの名前が違う: {what!r}")
        ticket = SendTicket()
        if not text and what != WHAT_PASSWORD:  # ログインのパスワードの空は「パスワードなし」で、Enter だけ送る（決定者 2026-12-09）
            ticket._resolve(DROPPED, "empty")
            return ticket
        normalized = text + ENTERS[self._enter]
        try:
            encode_for_send(normalized, self._encoding)
            encodable = True
        except UnicodeEncodeError:
            encodable = False
        with self._cv:
            reason = self._block_reason_locked(LOGIN)
            if reason is None and not encodable:
                reason = DROP_ENCODE
            if reason is None:
                self._queue.append(_Item(LOGIN, normalized, ENTERS[self._enter], ticket=ticket, what=what, guard=guard))
                self._cv.notify_all()
        del normalized
        if reason is not None:
            ticket._resolve(DROPPED, reason)
            self._drop(LOGIN, reason, 0, "接続の文字コードにできない文字がある" if reason == DROP_ENCODE else "")
        return ticket

    def send_login_ai(self, token: str, text: str, what: str) -> SendTicket:
        """AI が別の機器へ乗り込むときの、ユーザー名・パスワードを送る口（REQ-65）。AI の番の合言葉が合うときだけ受ける。
        ほかは ``send_login`` と同じ（1回で書く・知らせと端末ログへ渡すのは ``what`` の名前だけ）。呼ぶのは乗り込みの部品（``safety/gate/hop.py``）だけ。"""
        if what not in (WHAT_USERNAME, WHAT_PASSWORD):
            raise ValueError(f"送るものの名前が違う: {what!r}")
        ticket = SendTicket()
        if not text:
            ticket._resolve(DROPPED, "empty")
            return ticket
        normalized = text + ENTERS[self._enter]
        try:
            encode_for_send(normalized, self._encoding)
            encodable = True
        except UnicodeEncodeError:
            encodable = False
        with self._cv:
            current = self._ai_token
            if self._closed:
                reason: str | None = DROP_CLOSED
            elif current is None or not isinstance(token, str) or not secrets.compare_digest(
                    token.encode("utf-8", "replace"), current.encode("utf-8")):
                reason = DROP_TOKEN
            elif self._holds:
                reason = DROP_HELD
            elif self._ai_holds:
                reason = DROP_LOG_PAUSED
            elif self._paste_left:  # 貼り付けの送りかけの行の続きにつなげない（2026-12-09）
                reason = DROP_PASTE_LINE
            elif not encodable:
                reason = DROP_ENCODE
            else:
                reason = None
                self._queue.append(_Item(LOGIN, normalized, ENTERS[self._enter], ticket=ticket, what=what, via_ai=True))
                self._cv.notify_all()
        del normalized
        if reason is not None:
            ticket._resolve(DROPPED, reason)
            self._drop(LOGIN, reason, 0, "接続の文字コードにできない文字がある" if reason == DROP_ENCODE else "")
        return ticket

    def withdraw_login(self, ticket: SendTicket) -> bool:
        """ログインの口で頼んだ項目を、まだ書き始めていなければ取り下げる（結果は「捨てた」に決まる）。取り下げたら真。
        書き始めていた・書き終えていた・札が知らないものなら偽（書かれたかどうかは、札の結果で見る）。
        結果を待つ側が待ちを諦めたあとに、秘密があとから機器へ書かれないようにするための口。"""
        with self._cv:
            for item in self._queue:
                if item.ticket is ticket and item.source == LOGIN:
                    self._queue.remove(item)
                    break
            else:
                current = self._current
                if current is None or current.ticket is not ticket or current.source != LOGIN or current.started:
                    return False
                current.abandoned = True  # 取り出されたが、まだ書き始めていない
                return True
        ticket._resolve(DROPPED, DROP_WITHDRAWN)
        return True

    # ---------------------------------------------------------------- 登録コマンドの1行の口（REQ-26）

    def send_registered_line(self, name: str, line: str, abort_mark: int) -> SendTicket:
        """登録コマンドの1行を送る口。行に Enter の改行を付けて1件として頼み、結果は札で返す（`registered_run` だけが使う）。

        `abort_mark` は頼む側が見た中止の回数（`abort_count`）。頼んでから書き始めるまでに中止があれば、書かずに捨てる
        （中止と次の行の受け付けが同時でも、行があとから送られない）。書き始めた行は、中止が来ても最後まで書く。
        AI の番・送信の止め（端末ログに書けないときを含む）・閉じた後・文字コードにできないときは、捨てた札を返す。
        途中で止まった行の札は書けた量で決まる（1文字も書いていなければ捨てた、一部でも書いていれば結果不明）。
        結果不明を成功として扱わない・送り直さない（ADR-0013）。名前は、書けた文字を渡す受け口へ渡る（端末ログの注釈になる）。
        """
        ticket = SendTicket()
        eol = ENTERS[self._enter]
        text = _LINE_BREAK.sub("", line) + eol
        try:
            encode_for_send(text, self._encoding)
            encodable = True
        except UnicodeEncodeError:
            encodable = False
        with self._cv:
            reason = self._block_reason_locked(REGISTERED)
            if reason is None and abort_mark != self._abort_count:
                reason = DROP_PRIORITY
            if reason is None and not encodable:
                reason = DROP_ENCODE
            if reason is None:
                self._queue.append(_Item(REGISTERED, text, eol, ticket=ticket, name=name, whole=True, abort_mark=abort_mark))
                self._cv.notify_all()
        if reason is not None:
            ticket._resolve(DROPPED, reason)
            if reason != DROP_PRIORITY:  # 中止は、中止の側が知らせている
                self._drop(REGISTERED, reason, len(line), "接続の文字コードにできない文字がある" if reason == DROP_ENCODE else "")
        return ticket

    def withdraw_registered(self, ticket: SendTicket) -> bool:
        """`send_registered_line` で頼んだ行を、まだ書き始めていなければ取り下げる（結果は「捨てた」に決まる）。取り下げたら真。
        書き始めていた・書き終えていた・札が知らないものなら偽（書かれたかどうかは、札の結果で見る）。"""
        with self._cv:
            for item in self._queue:
                if item.ticket is ticket and item.source == REGISTERED:
                    self._queue.remove(item)
                    break
            else:
                current = self._current
                if current is None or current.ticket is not ticket or current.source != REGISTERED or current.started:
                    return False
                current.abandoned = True  # 取り出されたが、まだ書き始めていない
                return True
        ticket._resolve(DROPPED, DROP_WITHDRAWN)
        return True

    # ---------------------------------------------------------------- 人の操作：Break・DTR・RTS（REQ-18）

    def send_break(self) -> None:
        """人が Break を送る口。引数は無い（AI の番の合言葉も受けない。AI の口 `send_ai` からは Break を送れない）。

        ふだんの列に入れ、打鍵と同じ順に送る。AI の番の間・閉じた後は送らずに捨てて知らせる。
        """
        self._enqueue_control(ACTION_BREAK, False)

    def set_dtr(self, on: bool) -> None:
        """人が DTR をオン・オフする口（シリアルだけ）。Break と同じ扱い。"""
        self._enqueue_control(ACTION_DTR, bool(on))

    def set_rts(self, on: bool) -> None:
        """人が RTS をオン・オフする口（シリアルだけ）。Break と同じ扱い。"""
        self._enqueue_control(ACTION_RTS, bool(on))

    def _enqueue_control(self, action: str, on: bool) -> None:
        item = _Item(CONTROL, "", "", action=action, on=on)
        with self._cv:
            reason = self._block_reason_locked(CONTROL)
            if reason is None:
                self._queue.append(item)
                self._cv.notify_all()
                return
        self._drop_control(item, reason)

    def _drop_control(self, item: _Item, reason: str) -> None:
        if item.action == ACTION_BREAK:
            tail, ai_message = "Break は送っていません", AI_TYPING_BREAK_MESSAGE
        else:
            name = "DTR" if item.action == ACTION_DTR else "RTS"
            tail = f"{name} の{'オン' if item.on else 'オフ'}の操作はしていません"
            ai_message = AI_TYPING_SIGNAL_MESSAGE
        head = {DROP_AI_TURN: ai_message, DROP_CLOSED: "接続が閉じています"}.get(reason, reason)
        self._emit(TerminalEvent(KIND_INPUT_DROPPED, reason, f"{head}（{tail}）"))

    def _send_control(self, item: _Item) -> None:
        """人の操作を機器へ届け、結果を事件で知らせる。書けなければ `ChannelClosed`（切断として扱う）。"""
        if item.action == ACTION_BREAK:
            try:
                self._channel.send_break()
            except NotSupported as exc:
                self._emit(TerminalEvent(KIND_BREAK, BREAK_NOT_SUPPORTED, str(exc)))
                return
            self._emit(TerminalEvent(KIND_BREAK, BREAK_SENT, "Break を送信しました"))
            return
        name = "DTR" if item.action == ACTION_DTR else "RTS"
        try:
            (self._channel.set_dtr if item.action == ACTION_DTR else self._channel.set_rts)(item.on)
        except NotSupported as exc:
            self._emit(TerminalEvent(KIND_SIGNAL, BREAK_NOT_SUPPORTED, str(exc)))
            return
        reason = {(ACTION_DTR, True): SIGNAL_DTR_ON, (ACTION_DTR, False): SIGNAL_DTR_OFF,
                  (ACTION_RTS, True): SIGNAL_RTS_ON, (ACTION_RTS, False): SIGNAL_RTS_OFF}[(item.action, item.on)]
        self._emit(TerminalEvent(KIND_SIGNAL, reason, f"{name} を{'オン' if item.on else 'オフ'}にしました"))

    # ---------------------------------------------------------------- 優先の口

    def send_ctrl_c(self) -> None:
        """Ctrl+C を、ふだんの列を待たずに先に送る。ふだんの列の残りは捨てる。AI の番・送信を止めている間も効く。"""
        self.abort(True)

    def abort(self, send_ctrl_c: bool) -> None:
        """中止。ふだんの列の残りを捨てる。`send_ctrl_c` が真なら Ctrl+C も先に送る（ADR-0010 決定4）。"""
        with self._cv:
            self._abort_count += 1
            if self._closed:
                return
            items, chars = self._discard_for_priority_locked()
            if send_ctrl_c:
                self._priority.append(CTRL_C)
                self._typed = 0  # Ctrl+C で、打ちかけの文字は消える
                self._typed_signal = False
                self._paste_left = False
            elif self._paste_line is not None:  # 「次を送らない」で貼り付けを行の途中で止めた：送りかけの行が入力行に残る
                self._paste_left = True
            self._cv.notify_all()
        if items:
            self._emit(TerminalEvent(KIND_INPUT_DROPPED, DROP_PRIORITY,
                                     f"中止・Ctrl+C のため、送っていない入力 {items} 件（{chars} 文字）を取り消しました"))

    def _discard_for_priority_locked(self) -> tuple[int, int]:
        items, chars = self._discard_queue_locked(DROPPED, DROP_PRIORITY)
        current = self._current
        # AI の項目は1つのコマンドなので、書き始めたら最後まで書く（半端なコマンドを機器に残さない）
        # 人の操作（Break・DTR・RTS）も、機器へ届け始めたら止めない。登録コマンドの1行（whole）も、書き始めたら最後まで書く（REQ-26）
        if (current is not None and current.source not in (AI, LOGIN) and current.action is None and not current.whole
                and not current.abandoned):
            current.abandoned = True
            items += 1
            chars += max(len(current.text) - current.written, 0)
        return items, chars

    def _discard_queue_locked(self, result: str, reason: str) -> tuple[int, int]:
        items = chars = 0
        for item in self._queue:
            items += 1
            chars += len(item.text)
            if item.ticket is not None:
                item.ticket._resolve(result, reason)
        self._queue.clear()
        return items, chars

    # ---------------------------------------------------------------- AI の番

    def begin_ai_turn(self) -> str:
        """AI の番を始め、合言葉を返す。合言葉は始めた側だけが持つ。もう AI の番なら `RuntimeError`。

        貼り付けの行の途中なら、その行を改行まで書き終えるまで待ってから返す（2026-12-09 決定者。残りの行は今までどおり捨てる）。
        待つのは `PASTE_LINE_WAIT_SECONDS` まで。過ぎたとき・改行の無い最後の行の途中だったときは、貼り付けをそこで止め、
        送りかけの行が入力行に残ったとして「打ちかけあり」にする（AI の送信は `DROP_PASTE_LINE` で断る）。番は取れたまま返す。
        """
        left = False
        with self._cv:
            if self._ai_token is not None:
                raise RuntimeError("すでに AI の操作権がある")
            if self._closed:
                raise RuntimeError("閉じている")
            token = secrets.token_hex(16)
            self._ai_token = token
            self._cv.notify_all()
            current = self._current
            if current is not None and current.source == PASTE and self._paste_line is not None and not current.abandoned:
                current.stop_after_line = True  # 番が途中で手動に戻っても、残りの行は送らない
                if self._paste_line == "tail":  # 改行は来ない：待たずに止める
                    self._paste_left = left = True
                else:
                    deadline = time.monotonic() + PASTE_LINE_WAIT_SECONDS
                    while (self._paste_line == "eol" and self._current is current and not current.abandoned
                           and not self._closed):
                        remaining = deadline - time.monotonic()
                        if remaining <= 0:
                            current.line_expired = True
                            self._paste_left = left = True
                            self._cv.notify_all()
                            break
                        self._cv.wait(remaining)
        self._emit(TerminalEvent(KIND_AI_TURN, "begin", AI_TYPING_MESSAGE))
        if left:
            self._emit(TerminalEvent(KIND_INPUT_DROPPED, DROP_PASTE_LINE, PASTE_LINE_LEFT_MESSAGE))
        return token

    def end_ai_turn(self, token: str) -> bool:
        """合言葉が合えば AI の番を終える。合わなければ何もせず偽を返す。"""
        with self._cv:
            current = self._ai_token
            if current is None or not isinstance(token, str) or not secrets.compare_digest(
                    token.encode("utf-8", "replace"), current.encode("utf-8")):
                return False
            self._end_turn_locked()
        self._emit(TerminalEvent(KIND_AI_TURN, "end", "AI の操作が終わりました"))
        return True

    def switch_to_manual(self) -> bool:
        """人がいつでも AI の番を終わらせる口（合言葉は要らない）。AI の番だったときは真。"""
        with self._cv:
            if self._ai_token is None:
                return False
            self._end_turn_locked()
        self._emit(TerminalEvent(KIND_AI_TURN, "manual", "手動に切り替えました"))
        return True

    def _end_turn_locked(self) -> None:
        self._ai_token = None
        kept: deque[_Item] = deque()
        for item in self._queue:
            if item.source == AI or item.via_ai:
                if item.ticket is not None:
                    item.ticket._resolve(DROPPED, "ai_turn_ended")
            else:
                kept.append(item)
        self._queue = kept
        self._cv.notify_all()

    def send_ai(self, token: str, text: str) -> SendTicket:
        """AI の送信の口（送信ゲートから呼ぶ。口はこの1つだけ）。結果は札で返す。

        合言葉が合わない・AI の番でない・送信を止めている・閉じている・文字コードにできない、のどれかなら送らない。
        """
        ticket = SendTicket()
        if not text:  # 空でも、合言葉・閉じている・止めているを先に確かめる（合わなければ送れたとは返さない。2026-12-09）
            with self._cv:
                current = self._ai_token
                if self._closed:
                    reason: str | None = DROP_CLOSED
                elif current is None or not isinstance(token, str) or not secrets.compare_digest(
                        token.encode("utf-8", "replace"), current.encode("utf-8")):
                    reason = DROP_TOKEN
                elif self._holds:
                    reason = DROP_HELD
                elif self._ai_holds:
                    reason = DROP_LOG_PAUSED
                else:
                    reason = None
            if reason is None:
                ticket._resolve(SENT, "empty")
            else:
                ticket._resolve(DROPPED, reason)
                self._drop(AI, reason, 0)
            return ticket
        normalized, eol = self._normalize(AI, text)
        try:
            encode_for_send(normalized, self._encoding)
            encodable = True
        except UnicodeEncodeError:
            encodable = False
        with self._cv:
            current = self._ai_token
            if self._closed:
                reason = DROP_CLOSED
            elif current is None or not isinstance(token, str) or not secrets.compare_digest(
                    token.encode("utf-8", "replace"), current.encode("utf-8")):
                reason = DROP_TOKEN
            elif self._holds:
                reason = DROP_HELD
            elif self._ai_holds:
                reason = DROP_LOG_PAUSED
            elif self._paste_left:  # 貼り付けの送りかけの行の続きにつなげない（2026-12-09）
                reason = DROP_PASTE_LINE
            elif not encodable:
                reason = DROP_ENCODE
            else:
                reason = None
                self._queue.append(_Item(AI, normalized, eol, ticket=ticket))
                self._cv.notify_all()
        if reason is not None:
            ticket._resolve(DROPPED, reason)
            self._drop(AI, reason, len(text),
                       "接続の文字コードにできない文字がある" if reason == DROP_ENCODE else "")
        return ticket

    # ---------------------------------------------------------------- 送信を止める口

    def hold(self, reason: str) -> int:
        """AI・貼り付け・登録コマンドの送信を、理由を付けて止める。外すための印を返す。人の打鍵と中止・Ctrl+C は送る。"""
        with self._cv:
            token = self._next_hold
            self._next_hold += 1
            self._holds[token] = reason
        self._emit(TerminalEvent(KIND_HOLD, "on", f"AI・貼り付け・登録コマンドの送信を停止しました（{reason}）"))
        return token

    def release(self, token: int) -> bool:
        """`hold` の印で止めを外す。全部外れるまで止まったまま。知らない印は偽。"""
        with self._cv:
            reason = self._holds.pop(token, None)
            if reason is None:
                return False
            remaining = len(self._holds)
            self._cv.notify_all()
        note = "送信を再開できます" if remaining == 0 else f"まだ {remaining} 件の停止が残っています"
        self._emit(TerminalEvent(KIND_HOLD, "off", f"停止を解除しました（{reason}）。{note}"))
        return True

    def hold_ai(self, reason: str) -> int:
        """AI の送信だけを、理由を付けて止める（REQ-31：人が端末ログを一時停止したとき）。外すための印を返す。
        止めている間の send_ai は DROP_LOG_PAUSED で断る。列に入っていた AI の分は、書き始める前に捨てる
        （書き始めていた1件は最後まで書く）。人の打鍵・貼り付け・登録コマンド・自動ログインの送信は止めない。"""
        with self._cv:
            token = self._next_hold
            self._next_hold += 1
            self._ai_holds[token] = reason
            self._cv.notify_all()
        self._emit(TerminalEvent(KIND_HOLD, "on", f"AI の送信だけを停止しました（{reason}）"))
        return token

    def release_ai(self, token: int) -> bool:
        """`hold_ai` の印で、AI の送信の止めを外す。全部外れるまで止まったまま。知らない印は偽。"""
        with self._cv:
            reason = self._ai_holds.pop(token, None)
            if reason is None:
                return False
            remaining = len(self._ai_holds)
            self._cv.notify_all()
        note = "AI の送信を再開できます" if remaining == 0 else f"まだ {remaining} 件の AI の停止が残っています"
        self._emit(TerminalEvent(KIND_HOLD, "off", f"AI の送信の停止を解除しました（{reason}）。{note}"))
        return True

    # ---------------------------------------------------------------- 送りのスレッド

    def _run(self) -> None:
        while True:
            with self._cv:
                while not self._closed and not self._priority and not self._queue:
                    self._cv.wait()
                if self._closed:
                    return
                if self._priority:
                    data, item = self._priority.popleft(), None
                else:
                    item = self._queue.popleft()
                    reason = self._block_reason_for_start_locked(item)
                    if reason is not None:
                        self._finish_dropped(item, reason, len(item.text))
                        continue
                    self._current = item
            try:
                if item is None:
                    self._channel.write(data)
                    self._notify_sent(KEYS, data)  # 中止の Ctrl+C は人のボタン（ADR-0010 決定4）。人の操作として記録する
                else:
                    self._send_item(item)
            except ChannelClosed:
                self._broken(item)
                return
            finally:
                with self._cv:
                    self._current = None
                    self._paste_line = None
                    self._cv.notify_all()  # 貼り付けの行の終わりを待つ AI の番の始まりを起こす

    def _block_reason_for_start_locked(self, item: _Item) -> str | None:
        if item.source == AI:
            if self._ai_token is None:
                return DROP_TOKEN
            if self._holds:
                return DROP_HELD
            if self._ai_holds:
                return DROP_LOG_PAUSED
            return DROP_PASTE_LINE if self._paste_left else None
        if item.source == LOGIN and item.via_ai:  # 乗り込み先へのログイン：AI の番の間に送る（番が終わっていたら送らない）
            if self._closed:
                return DROP_CLOSED
            if self._ai_token is None:
                return DROP_TOKEN
            if self._holds:
                return DROP_HELD
            if self._ai_holds:
                return DROP_LOG_PAUSED
            return DROP_PASTE_LINE if self._paste_left else None
        reason = self._block_reason_locked(item.source)
        if reason is None and item.abort_mark is not None and item.abort_mark != self._abort_count:
            return DROP_PRIORITY  # 登録コマンドの1行：頼んでから書き始めるまでに中止があった
        return reason

    def _finish_dropped(self, item: _Item, reason: str, chars: int) -> None:
        if item.action is not None:
            self._drop_control(item, reason)
            return
        if item.ticket is not None:
            item.ticket._resolve(UNKNOWN if item.written else DROPPED, reason)
        if reason == DROP_PRIORITY:
            return  # 中止は、中止の側が知らせている
        self._drop(item.source, reason, chars)

    def _notify_sent(self, source: str, text: str, name: str | None = None) -> None:
        """実際に機器へ書けた文字を、送った文字の受け口へ渡す（書けなかったもの・結果不明のものは渡さない）。
        登録コマンドの1行のときだけ、名前を3つ目の引数で渡す。受け口が失敗しても送信は続ける。"""
        if not text or self._on_sent is None:
            return
        try:
            if name is None:
                self._on_sent(source, text)
            else:
                self._on_sent(source, text, name)
        except Exception:
            pass

    def _send_item(self, item: _Item) -> None:
        if item.action is not None:
            self._send_control(item)
            return
        if item.source == AI:
            self._channel.write(item.text)
            item.written = len(item.text)
            if item.ticket is not None:
                item.ticket._resolve(SENT)
            self._notify_sent(AI, item.text)
            return
        if item.source == LOGIN:  # 1回で書く（途中で止めない）。知らせへ渡すのは何を送ったかの名前だけ
            with self._cv:
                if item.abandoned:  # 取り出したあとで、結果を待つ側が取り下げた：書かない
                    if item.ticket is not None:
                        item.ticket._resolve(DROPPED, DROP_WITHDRAWN)
                    return
            if item.guard is not None and not _guard_ok(item.guard):  # 書く直前の確かめ（鍵の外で呼ぶ。頼んだ側の鍵を取るため）
                if item.ticket is not None:
                    item.ticket._resolve(DROPPED, DROP_STALE)
                return
            with self._cv:
                late = (DROP_WITHDRAWN if item.abandoned else DROP_CLOSED if self._closed
                        else DROP_AI_TURN if not item.via_ai and self._ai_token is not None else None)
                if late is not None:  # 取り出したあとで、取り下げ・閉じる・AI の番の始まりがあった：書かない
                    if item.ticket is not None:
                        item.ticket._resolve(DROPPED, late)
                    return
                item.started = True  # ここから先は取り下げられない
            self._channel.write(item.text)
            item.written = len(item.text)
            if item.ticket is not None:
                item.ticket._resolve(SENT)
            self._notify_sent(LOGIN, item.what)
            return
        if item.source == REGISTERED and item.whole:
            self._send_registered_item(item)
            return
        parts = item.text.split(item.eol)
        segments = [(part + (item.eol if i < len(parts) - 1 else ""), i < len(parts) - 1)
                    for i, part in enumerate(parts)]
        segments = [segment for segment in segments if segment[0]]
        char_wait = item.char_delay_ms / 1000
        line_wait = item.line_delay_ms / 1000
        for s_index, (segment, has_eol) in enumerate(segments):
            pieces = _pieces(segment, 1 if char_wait else self._chunk)
            last_segment = s_index == len(segments) - 1
            # 打鍵は書いた分ごとに、貼り付け・登録コマンドは1行を書き終えたときに（途中で止めたときは書けた分を）渡す
            line_done: list[str] = []
            for p_index, piece in enumerate(pieces):
                with self._cv:
                    reason = self._interrupt_reason_locked(item, new_line=p_index == 0 and s_index > 0, mid_line=p_index > 0)
                    if reason is None and item.source == PASTE:  # 書く前に、鍵の中で「行の途中」を立てる（AI の番の始まりが見る）
                        self._paste_line = "eol" if has_eol else "tail"
                if reason is not None:
                    self._notify_sent(item.source, "".join(line_done))
                    self._abandon_rest(item, reason)
                    return
                try:
                    self._channel.write(piece)
                except ChannelClosed:
                    self._notify_sent(item.source, "".join(line_done))  # 前の部分は書けている。この部分は結果不明なので渡さない
                    raise
                item.written += len(piece)
                if item.source == PASTE and has_eol and p_index == len(pieces) - 1:
                    with self._cv:  # 行を改行まで書き終えた
                        self._paste_line = None
                        self._cv.notify_all()
                if item.source == KEYS:
                    self._notify_sent(KEYS, piece)
                else:
                    line_done.append(piece)
                if char_wait and not (last_segment and p_index == len(pieces) - 1):
                    self._sleep(item, char_wait)
            self._notify_sent(item.source, "".join(line_done))
            if line_wait and has_eol and not last_segment:
                self._sleep(item, line_wait)

    def _send_registered_item(self, item: _Item) -> None:
        """登録コマンドの1行を書く。書き始めたら中止が来ても最後まで書く。AI の番・閉じる処理で途中で止まったときは、書けた量で札を決める
        （一部でも書いていれば結果不明）。端末ログへ渡すのは、書けた文字と名前（結果不明の部分は渡さない）。"""
        ticket = item.ticket
        with self._cv:
            if item.abandoned:  # 取り出したあとで、結果を待つ側が取り下げた：書かない
                if ticket is not None:
                    ticket._resolve(DROPPED, DROP_WITHDRAWN)
                return
            item.started = True  # ここから先は取り下げられない
        pieces = _pieces(item.text, self._chunk)
        done: list[str] = []
        for index, piece in enumerate(pieces):
            if index > 0:
                with self._cv:
                    reason = self._interrupt_reason_locked(item, new_line=False)
                if reason is not None:
                    self._notify_sent(REGISTERED, "".join(done), item.name)
                    if ticket is not None:
                        ticket._resolve(UNKNOWN, reason)
                    self._abandon_rest(item, reason)
                    return
            try:
                self._channel.write(piece)
            except ChannelClosed:
                self._notify_sent(REGISTERED, "".join(done), item.name)
                raise
            item.written += len(piece)
            done.append(piece)
        self._notify_sent(REGISTERED, item.text, item.name)
        if ticket is not None:
            ticket._resolve(SENT)

    def _interrupt_reason_locked(self, item: _Item, *, new_line: bool, mid_line: bool = False) -> str | None:
        """次を書く前に、この項目を続けてよいか。続けないなら理由（`DROP_PRIORITY`・`DROP_CLOSED` は事件を出さない）。"""
        if self._closed:
            return DROP_CLOSED
        if item.abandoned:
            return DROP_PRIORITY
        if self._ai_token is not None or item.stop_after_line:
            if mid_line and self._finishing_line_locked(item):
                return None  # 貼り付けの行の途中：改行まで書き終えてから AI の番に渡す（2026-12-09 決定者）
            return DROP_AI_TURN
        # 送信を止める対象は貼り付け・登録コマンドだけ。人の打鍵は、改行のあとに続きがあっても最後まで送る
        if new_line and self._holds and item.source in _HELD_SOURCES:
            return DROP_HELD
        return None

    def _finishing_line_locked(self, item: _Item) -> bool:
        """AI の番が始まった後も、貼り付けの今の行を改行まで書き続けるか（改行で終わる行の途中で、待つ上限を過ぎていない）。"""
        return item.source == PASTE and item.stop_after_line and not item.line_expired and self._paste_line == "eol"

    def _abandon_rest(self, item: _Item, reason: str) -> None:
        if reason in (DROP_AI_TURN, DROP_HELD):
            self._drop(item.source, reason, max(len(item.text) - item.written, 0))

    def _sleep(self, item: _Item, seconds: float) -> None:
        """待つ。優先の口・AI の番・閉じる処理・この項目を捨てる合図ですぐ起きる。
        貼り付けの行を改行まで書き終えている途中は、AI の番では起きない（文字ごとの待ちを守る）。待つ上限を過ぎたら起きる。"""
        deadline = time.monotonic() + seconds
        with self._cv:
            while not (self._closed or item.abandoned or self._priority
                       or ((self._ai_token is not None or item.stop_after_line) and not self._finishing_line_locked(item))):
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return
                self._cv.wait(remaining)

    def _broken(self, item: _Item | None) -> None:
        """書けなかった（切断）。送っていた項目は結果不明。ふだんの列の残りは捨てる。"""
        with self._cv:
            closed_by_us = self._closed  # こちらから閉じる処理がもう始まっていた
            self._closed = True
            self._discard_queue_locked(DROPPED, DROP_CLOSED)
            self._priority.clear()
            self._ai_token = None
            self._cv.notify_all()
        if item is not None and item.ticket is not None:
            item.ticket._resolve(UNKNOWN, "write_failed")
        if closed_by_us:
            return  # こちらが閉じた結果の失敗を、「相手が切った」とは知らせない
        if item is not None and item.action is not None:
            self._drop_control(item, DROP_CLOSED)
        elif item is not None:
            self._drop(item.source, DROP_CLOSED, max(len(item.text) - item.written, 0))
        if self._on_broken is not None:
            self._on_broken()
