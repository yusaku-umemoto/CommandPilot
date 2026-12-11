"""端末のセッション：接続を開き、受け取った文字を受け手へ渡し、打った文字を送信の口から送る（REQ-13）。

画面のことは知らない。受け手は種類の名前を付けて登録する（`add_receiver`）。

- ``screen``：画面。渡したがまだ描かれていない文字の数を数え、水位を超えたら読みを止める（ADR-0010 決定2）
- ``log``：端末ログ。読んだ時点で渡すので、画面が遅れても欠けない
- ``screen_model``：見えない画面（機器の画面の写し）
- ``watch``：ログインの見張り（REQ-23。自動ログインと特権のパスワードの確認）
- ``copy``：写し

どの受け手にも同じ文字の塊を、この順で渡す。1つの受け手が例外を出しても、他の受け手と読みは止めない。

スレッドは3つ（どれも daemon）。読み（`read_bytes` → 文字 → 受け手）・送り（`SendPort`）・知らせ（事件を受け口へ渡す）。
受け手と事件の受け口は、読み・知らせのスレッドから呼ばれる。開いてから `start` までの間に受け手をつなぐと、
最初の出力を取りこぼさない。
"""

from __future__ import annotations

import queue
import re
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from commandpilot.terminal.decode import DEFAULT_ENCODING, LfToCrLf, StreamDecoder, codec_name
from commandpilot.terminal.errors import ChannelClosed, Unreachable
from commandpilot.terminal.connect_text import describe_connect_error, is_not_reached, screen_text
from commandpilot.terminal.link.hostkey import CONNECT_TIMEOUT
from commandpilot.terminal.link.telnet import SEND_TIMEOUT as TELNET_SEND_TIMEOUT
from commandpilot.terminal.link import (
    LinkChannel,
    SerialLink,
    SerialSettings,
    TelnetLink,
    TelnetNegotiation,
    classify_serial_open_error,
    resolve_serial_device,
    usb_device_present,
)
from commandpilot.terminal.sendport import (
    DEFAULT_BACKSPACE,
    DEFAULT_ENTER,
    KIND_CLOSED,
    KIND_PAUSED,
    KIND_RECEIVER_FAILED,
    KIND_RESUMED,
    SendPort,
    SentHandler,
    SendTicket,
    TerminalEvent,
    check_backspace,
    check_enter,
)
from commandpilot.terminal.ssh_open import SshPrompts, SshTarget, check_ssh_chain, open_ssh_link

POLL_SECONDS: Final = 0.02  # 何も届いていないときに読み直すまでの時間
HIGH_WATER: Final = 4 * 1024 * 1024  # 画面へ渡したがまだ描かれていない文字の数の上限（これを超えたら読みを止める）
LOW_WATER: Final = 1 * 1024 * 1024  # ここまで減ったら読みを再開する
DEFAULT_SIZE: Final = (80, 24)
SSH_TERM: Final = "xterm-256color"
JOIN_SECONDS: Final = 2.0

# 受け手の種類。渡す順もこの順
RECEIVER_SCREEN: Final = "screen"
RECEIVER_LOG: Final = "log"
RECEIVER_SCREEN_MODEL: Final = "screen_model"
RECEIVER_WATCH: Final = "watch"  # ログインの見張り（REQ-23）。見えない画面の次。届いた文字に改行があるかを覚えて、見張りのスレッドを起こすだけ
RECEIVER_AI: Final = "ai"  # 送信ゲートの受け取り（REQ-42。safety/gate/link.py だけが登録する）。見えない画面とログインの見張りの次。受け取った文字をためて、ゲートの判定へ渡すだけ
RECEIVER_COPY: Final = "copy"
RECEIVER_KINDS: Final = (RECEIVER_SCREEN, RECEIVER_LOG, RECEIVER_SCREEN_MODEL, RECEIVER_WATCH, RECEIVER_AI, RECEIVER_COPY)

CLOSED_DISCONNECTED: Final = "disconnected"  # 相手が切った
CLOSED_USER: Final = "user"  # こちらが閉じた

_NEWLINE = re.compile(r"\r\n|\r|\n")

Receiver = Callable[[str], None]
EventHandler = Callable[[TerminalEvent], None]
ResizeHandler = Callable[[int, int], None]


def make_channel(kind: str, link, encoding: str = DEFAULT_ENCODING) -> LinkChannel:
    """リンクを、接続の文字コードに合わせたチャネルに包む（送るときの文字コードがセッションと同じになる）。"""
    return LinkChannel(kind, link, codec_name(encoding))


def check_water(high_water: int, low_water: int) -> None:
    for value in (high_water, low_water):
        if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
            raise ValueError(f"水位は 1 以上の整数: {value!r}")
    if low_water >= high_water:
        raise ValueError(f"下の水位は上の水位より小さくする: 下 {low_water}・上 {high_water}")


def _check_size(columns: int, rows: int) -> None:
    for value in (columns, rows):
        if isinstance(value, bool) or not isinstance(value, int) or value < 1:
            raise ValueError(f"桁・行は 1 以上の整数: {columns!r}×{rows!r}")


class TerminalSession:
    """開いたチャネル1本ぶんの対話。`start` で3つのスレッドを始め、`close` で閉じる。"""

    def __init__(self, channel: LinkChannel, *, encoding: str = DEFAULT_ENCODING, enter: str = DEFAULT_ENTER,
                 backspace: str = DEFAULT_BACKSPACE, serial_crlf: bool | None = None,
                 size: tuple[int, int] = DEFAULT_SIZE, high_water: int = HIGH_WATER,
                 low_water: int = LOW_WATER, poll_seconds: float = POLL_SECONDS,
                 serial_device: str | None = None, serial_port: str | None = None,
                 serial_settings: SerialSettings | None = None, notify_resize: bool = True) -> None:
        """`channel` は `make_channel` で `encoding` に合わせて作ったもの。

        `serial_crlf` はシリアルだけの設定（受け取った LF の前に CR が無ければ CR を足す）。指定なしはシリアルでオン。
        SSH・Telnet で指定すると `ValueError`。

        `serial_device`・`serial_port`・`serial_settings` はシリアルだけ（`open_session` が渡す）。機器一覧の指定（`usb:…` など）・
        今引いたポート名・開くときの設定で、DTR・RTS の操作の確かめと、USB の変換器が抜けたときの知らせに使う。
        """
        codec_name(encoding)
        check_enter(enter)
        check_backspace(backspace)
        check_water(high_water, low_water)
        _check_size(*size)
        if serial_crlf is not None and channel.kind != "serial":
            raise ValueError("受信の改行の補い（serial_crlf）はシリアルだけの設定")
        if channel.kind != "serial" and (serial_device is not None or serial_port is not None
                                         or serial_settings is not None):
            raise ValueError("serial_device・serial_port・serial_settings はシリアルだけの設定")
        self._serial_device = serial_device
        self._serial_port = serial_port
        self._serial_settings = serial_settings
        self._channel = channel
        self._encoding = encoding
        self._poll_seconds = poll_seconds
        self._high = high_water
        self._low = low_water
        self._size = size
        self._serial_crlf = (serial_crlf is None or serial_crlf) if channel.kind == "serial" else False
        # REQ-31：接続した後の窓の大きさの変更を機器へ知らせるか（偽なら SSH の窓の変更・Telnet の NAWS を送らない）
        self._notify_resize = bool(notify_resize)

        self._stop = threading.Event()
        self._lock = threading.Lock()  # 受け手・事件の受け口・状態を守る
        self._receivers: dict[str, Receiver] = {}
        self._failing: set[str] = set()
        self._handlers: list[EventHandler] = []
        self._sent_handlers: list[SentHandler] = []
        self._resize_handlers: list[ResizeHandler] = []
        self._events: queue.SimpleQueue[TerminalEvent | None] = queue.SimpleQueue()
        self._events_ended = False
        self._closed_reported = False
        self._started = False
        self._close_lock = threading.Lock()

        self._wm = threading.Condition()
        self._undrawn = 0
        self._received_chars = 0  # 受け手へ渡し終えた文字の数と改行の数（REQ-26）
        self._received_newlines = 0

        self._reader: threading.Thread | None = None
        self._notifier: threading.Thread | None = None
        self._sendport = SendPort(channel, self._emit, encoding=encoding, enter=enter, backspace=backspace,
                                  on_broken=self._on_write_broken, on_sent=self._dispatch_sent)

    # ---------------------------------------------------------------- 状態

    @property
    def kind(self) -> str:
        return self._channel.kind

    @property
    def encoding(self) -> str:
        return self._encoding

    @property
    def size(self) -> tuple[int, int]:
        with self._lock:
            return self._size

    @property
    def serial_crlf(self) -> bool:
        """受け取った LF の前に CR を足しているか（シリアルだけ。SSH・Telnet は常に偽）。"""
        return self._serial_crlf

    @property
    def serial_device(self) -> str | None:
        """機器一覧の指定（`usb:…`・`port:…`・ポート名）。シリアル以外は None。"""
        return self._serial_device

    @property
    def serial_port(self) -> str | None:
        """開くたびに引いた今のポート名（COM5 など）。シリアル以外は None。"""
        return self._serial_port

    @property
    def dtr(self) -> bool | None:
        """今の DTR（シリアル以外は None）。"""
        return self._line_state("dtr")

    @property
    def rts(self) -> bool | None:
        """今の RTS（シリアル以外は None）。"""
        return self._line_state("rts")

    def _line_state(self, name: str) -> bool | None:
        if self.kind != "serial":
            return None
        port = getattr(self._channel.link, "port", None)
        value = getattr(port, name, None)
        if isinstance(value, bool):
            return value
        settings = self._serial_settings
        return getattr(settings, name) if settings is not None else None

    @property
    def undrawn(self) -> int:
        """画面へ渡したがまだ描かれていない文字の数。"""
        with self._wm:
            return self._undrawn

    def is_alive(self) -> bool:
        return self._channel.is_alive()

    @property
    def received_chars(self) -> int:
        """今まで受け手へ渡し終えた文字の数（受け手へ渡したあとに数える）。"""
        with self._lock:
            return self._received_chars

    @property
    def received_newlines(self) -> int:
        """今まで受け手へ渡し終えた文字に含まれる改行（CRLF・CR・LF。1つの改行は1つ）の数。"""
        with self._lock:
            return self._received_newlines

    @property
    def is_held(self) -> bool:
        """AI・貼り付け・登録コマンドの送信を止めているか。"""
        return self._sendport.is_held

    @property
    def is_closed(self) -> bool:
        """送信の口が閉じているか（閉じた後・切れた後）。"""
        return self._sendport.is_closed

    @property
    def abort_count(self) -> int:
        """中止を受けた回数（人の Ctrl+C を含む）。"""
        return self._sendport.abort_count

    @property
    def has_unsent_typing(self) -> bool:
        """人が打ちかけの文字（Enter・Ctrl+C のあとにまだ送っていない文字）を打っているか。"""
        return self._sendport.has_unsent_typing

    # ---------------------------------------------------------------- 受け手・事件の受け口

    def add_receiver(self, kind: str, receiver: Receiver) -> None:
        """種類の名前を付けて、文字を受ける関数を登録する。種類ごとに1つだけ。"""
        if kind not in RECEIVER_KINDS:
            raise ValueError(f"受け手の種類が違う: {kind!r}（{', '.join(RECEIVER_KINDS)} のどれか）")
        if not callable(receiver):
            raise TypeError("受け手は呼べるものを渡す")
        with self._lock:
            if kind in self._receivers:
                raise ValueError(f"受け手がもう登録されている: {kind}")
            self._receivers[kind] = receiver

    def remove_receiver(self, kind: str) -> None:
        """受け手を外す（登録がなければ何もしない）。画面の受け手を外すと、未描画の数を0に戻して読みを再開する。"""
        with self._lock:
            self._receivers.pop(kind, None)
            self._failing.discard(kind)
        if kind == RECEIVER_SCREEN:
            with self._wm:
                self._undrawn = 0
                self._wm.notify_all()

    def add_event_handler(self, handler: EventHandler) -> None:
        with self._lock:
            self._handlers.append(handler)

    def remove_event_handler(self, handler: EventHandler) -> None:
        with self._lock:
            if handler in self._handlers:
                self._handlers.remove(handler)

    def add_resize_handler(self, handler: ResizeHandler) -> None:
        """大きさが変わったときの受け口（見えない画面が使う）。(桁, 行) を `resize` を呼んだスレッドから渡す。待たずに返ること。"""
        if not callable(handler):
            raise TypeError("受け口は呼べるものを渡す")
        with self._lock:
            self._resize_handlers.append(handler)

    def remove_resize_handler(self, handler: ResizeHandler) -> None:
        with self._lock:
            if handler in self._resize_handlers:
                self._resize_handlers.remove(handler)

    def add_sent_handler(self, handler: SentHandler) -> None:
        """機器へ実際に書けた文字の受け口（端末ログが使う）。(出どころ, 書けた文字) を送りのスレッドから渡す。待たずに返すこと。"""
        if not callable(handler):
            raise TypeError("受け口は呼べるものを渡す")
        with self._lock:
            self._sent_handlers.append(handler)

    def remove_sent_handler(self, handler: SentHandler) -> None:
        with self._lock:
            if handler in self._sent_handlers:
                self._sent_handlers.remove(handler)

    def emit_event(self, event: TerminalEvent) -> None:
        """知らせの事件を出す（端末ログが使う）。今の事件の列と同じスレッドから届くので、画面は1つの口で受けられる。"""
        self._emit(event)

    def display_done(self, count: int) -> None:
        """画面の側が、描き終えた文字の数を知らせる（どのスレッドからでもよい）。"""
        if count <= 0:
            return
        with self._wm:
            self._undrawn = max(self._undrawn - count, 0)
            self._wm.notify_all()

    # ---------------------------------------------------------------- 開始・終了

    def start(self) -> None:
        with self._lock:
            if self._started:
                raise RuntimeError("もう始めている")
            self._started = True
        self._notifier = threading.Thread(target=self._notify_loop, name=f"terminal-notify-{self.kind}", daemon=True)
        self._reader = threading.Thread(target=self._read_loop, name=f"terminal-reader-{self.kind}", daemon=True)
        self._notifier.start()
        self._sendport.start()
        self._reader.start()

    def close(self) -> None:
        """閉じる。何度呼んでもよく、機器へ何も書かない。"""
        self._stop.set()
        with self._wm:
            self._wm.notify_all()
        self._sendport.close()
        self._channel.close()
        self._report_closed(CLOSED_USER, "こちらから閉じた")
        self._end_events()
        me = threading.current_thread()
        for thread in (self._reader, self._notifier):
            if thread is not None and thread is not me:
                thread.join(JOIN_SECONDS)
        self._sendport.join(JOIN_SECONDS)

    # ---------------------------------------------------------------- 送信の口（SendPort へ渡す）

    def send_keys(self, text: str) -> None:
        self._sendport.send_keys(text)

    def send_paste(self, text: str, line_delay_ms: int = 0, char_delay_ms: int = 0) -> None:
        self._sendport.send_paste(text, line_delay_ms, char_delay_ms)

    def send_registered(self, text: str, line_delay_ms: int = 0, char_delay_ms: int = 0) -> None:
        self._sendport.send_registered(text, line_delay_ms, char_delay_ms)

    def send_registered_line(self, name: str, line: str, abort_mark: int) -> SendTicket:
        """登録コマンドの1行を送る口（REQ-26。`registered_run` だけが呼ぶ）。結果は札で返す。`abort_mark` は頼む側が見た中止の回数
        （`abort_count`）で、頼んでから書き始めるまでに中止があれば書かずに捨てる。"""
        return self._sendport.send_registered_line(name, line, abort_mark)

    def withdraw_registered(self, ticket: SendTicket) -> bool:
        """`send_registered_line` の札の行を、まだ書き始めていなければ取り下げる。"""
        return self._sendport.withdraw_registered(ticket)

    def send_login(self, text: str, what: str, guard: Callable[[], bool] | None = None) -> SendTicket:
        """自動ログインのユーザー名・パスワードと、人が選んだ特権のパスワードを送る口（REQ-23。ログインの見張りだけが呼ぶ）。
        結果は札で返す。送った知らせ・端末ログには `what` の名前だけが渡り、文字は渡らない。`guard` は書く直前の確かめ（偽なら送らない）。"""
        return self._sendport.send_login(text, what, guard)

    def send_login_ai(self, token: str, text: str, what: str) -> SendTicket:
        """AI の番の合言葉が合うときだけ、乗り込み先へのユーザー名・パスワードを送る口（REQ-65。乗り込みの部品だけが呼ぶ）。"""
        return self._sendport.send_login_ai(token, text, what)

    def withdraw_login(self, ticket: SendTicket) -> bool:
        """`send_login` の札の項目を、まだ書き始めていなければ取り下げる（待ちを諦めた後に、秘密があとから書かれないようにする）。"""
        return self._sendport.withdraw_login(ticket)

    @property
    def is_ai_turn(self) -> bool:
        """AI の番か（特権のパスワードは AI の番の間は聞かない）。"""
        return self._sendport.is_ai_turn

    def send_ctrl_c(self) -> None:
        self._sendport.send_ctrl_c()

    def send_break(self) -> None:
        """人が Break を送る口（引数なし。AI の口 `send_ai` からは送れない）。AI の番の間は捨てて知らせる。
        SSH では「送れない」を知らせる。"""
        self._sendport.send_break()

    def set_dtr(self, on: bool) -> None:
        """人が DTR をオン・オフする（シリアルだけ。それ以外は `ValueError`）。AI の番の間は捨てて知らせる。"""
        self._check_serial_line("DTR")
        self._sendport.set_dtr(on)

    def set_rts(self, on: bool) -> None:
        """人が RTS をオン・オフする（シリアルだけ。フロー制御が RTS/CTS のときは `ValueError`）。"""
        self._check_serial_line("RTS")
        settings = self._serial_settings
        if settings is not None and settings.flow_control == "rtscts":
            raise ValueError("フロー制御が RTS/CTS のとき、RTS は切り替えられない（機器との間で自動で切り替わる）")
        self._sendport.set_rts(on)

    def _check_serial_line(self, name: str) -> None:
        if self.kind != "serial":
            raise ValueError(f"{name} はシリアルだけの操作")

    def abort(self, send_ctrl_c: bool) -> None:
        self._sendport.abort(send_ctrl_c)

    def begin_ai_turn(self) -> str:
        return self._sendport.begin_ai_turn()

    def end_ai_turn(self, token: str) -> bool:
        return self._sendport.end_ai_turn(token)

    def switch_to_manual(self) -> bool:
        return self._sendport.switch_to_manual()

    def send_ai(self, token: str, text: str) -> SendTicket:
        return self._sendport.send_ai(token, text)

    def hold(self, reason: str) -> int:
        return self._sendport.hold(reason)

    def release(self, token: int) -> bool:
        return self._sendport.release(token)

    def hold_ai(self, reason: str) -> int:
        """AI の送信だけを止める（REQ-31：端末ログの一時停止）。人の打鍵・貼り付け・登録コマンドは止めない。外すための印を返す。"""
        return self._sendport.hold_ai(reason)

    def release_ai(self, token: int) -> bool:
        return self._sendport.release_ai(token)

    @property
    def is_ai_held(self) -> bool:
        """AI の送信だけの止めがあるか（端末ログの一時停止中）。"""
        return self._sendport.is_ai_held

    @property
    def notify_resize(self) -> bool:
        """接続した後の窓の大きさの変更を機器へ知らせるか。"""
        return self._notify_resize

    def set_notify_resize(self, enabled: bool) -> None:
        """接続した後の窓の大きさの変更を機器へ知らせるかを切り替える（次の大きさの変更から。設定の画面で全体の設定を保存したとき）。"""
        self._notify_resize = bool(enabled)

    @property
    def enter(self) -> str:
        return self._sendport.enter

    def set_enter(self, enter: str) -> None:
        self._sendport.set_enter(enter)

    @property
    def backspace(self) -> str:
        return self._sendport.backspace

    def set_backspace(self, backspace: str) -> None:
        """Backspace キーで送る文字を切り替える（`DEL`・`BS`。SSH・Telnet・シリアルのどれでも同じ）。"""
        self._sendport.set_backspace(backspace)

    def set_serial_crlf(self, enabled: bool) -> None:
        """受信の改行の補いを切り替える（シリアルだけ。SSH・Telnet では `ValueError`）。"""
        if self.kind != "serial":
            raise ValueError("受信の改行の補い（serial_crlf）はシリアルだけの設定")
        self._serial_crlf = bool(enabled)

    def resize(self, columns: int, rows: int) -> None:
        """端末の大きさを受け取る。値を確かめて覚え、大きさの受け口（見えない画面）へ知らせてから、
        SSH と Telnet は接続の部品へ伝える（Telnet は NAWS が成り立っていれば機器へ送る）。

        シリアルは覚えて受け口へ知らせるだけ。知らせない設定（notify_resize が偽。REQ-31）のときは、SSH の窓の変更は送らず、
        Telnet は覚えるだけにする（見えない画面の大きさは、設定に関係なく変える）。
        """
        _check_size(columns, rows)
        with self._lock:
            self._size = (columns, rows)
            resize_handlers = list(self._resize_handlers)
        for handler in resize_handlers:  # 見えない画面など。待たずに返る受け口（失敗しても接続の部品への伝達は止めない）
            try:
                handler(columns, rows)
            except Exception:
                pass
        if self.kind == "ssh":
            resize = getattr(self._channel.link, "resize", None)
            if callable(resize) and self._notify_resize:
                resize(columns, rows)
        elif self.kind == "telnet":
            resize = getattr(self._channel.link, "resize", None)
            if callable(resize):
                if self._notify_resize:
                    resize(columns, rows)
                else:
                    resize(columns, rows, notify=False)

    # ---------------------------------------------------------------- 事件

    def _emit(self, event: TerminalEvent) -> None:
        with self._lock:  # 終わりの印（None）の後に事件を積まない（_end_events と同じ鍵で見る）
            if not self._events_ended:
                self._events.put(event)

    def _end_events(self) -> None:
        with self._lock:
            if self._events_ended:
                return
            self._events_ended = True
            self._events.put(None)

    def _notify_loop(self) -> None:
        while True:
            event = self._events.get()
            if event is None:
                return
            with self._lock:
                handlers = list(self._handlers)
            for handler in handlers:
                try:
                    handler(event)
                except Exception:
                    pass  # 受け口の失敗で事件を出すと輪になる

    def _report_closed(self, reason: str, message: str) -> None:
        with self._lock:
            if self._closed_reported:
                return
            self._closed_reported = True
        self._emit(TerminalEvent(KIND_CLOSED, reason, message))

    def _dispatch_sent(self, source: str, text: str, name: str | None = None) -> None:
        with self._lock:
            handlers = list(self._sent_handlers)
        args = (source, text) if name is None else (source, text, name)  # 名前は登録コマンドの1行のときだけ
        for handler in handlers:
            try:
                handler(*args)
            except Exception:
                pass  # 受け口の失敗で送信を止めない

    def _on_write_broken(self) -> None:
        # 書けなかった：チャネルも閉じる（読みのスレッドも ChannelClosed で止まる。fd・踏み台の接続・COM ポートを開いたままにしない）
        self._channel.close()
        self._report_closed(CLOSED_DISCONNECTED, self._disconnect_message("送信できず、接続が切れていることが分かりました"))

    def _disconnect_message(self, base: str) -> str:
        """切れたときの知らせの文。機器一覧の指定が `usb:` のときは、変換器が抜けたか（今の一覧から探す）と、
        つなぎ直すと引き直すこと（自動のつなぎ直しはしない。人がつなぎ直す）を添える。"""
        device = self._serial_device
        if self.kind != "serial" or device is None or not device.startswith("usb:"):
            return base
        try:
            gone = usb_device_present(device) is False
        except Exception:  # 切断の知らせを止めない（どんな失敗も「分からない」として、ふつうの文にする）
            gone = False
        if gone:
            return (f"USB の変換器が抜けました（{device}・{self._serial_port}）。"
                    "再接続すると、現在接続されている変換器からポートを探し直して開きます")
        return f"{base}。再接続すると、現在接続されている変換器からポートを探し直して開きます"

    # ---------------------------------------------------------------- 読みのスレッド

    def _read_loop(self) -> None:
        decoder = StreamDecoder(self._encoding)
        converter = LfToCrLf()
        try:
            while not self._stop.is_set():
                try:
                    data = self._channel.read_bytes()
                except ChannelClosed:
                    if self._stop.is_set():
                        return
                    self._dispatch(self._convert(converter, decoder.finish()))
                    self._disconnected("接続が切れました")
                    return
                if not data:
                    self._stop.wait(self._poll_seconds)
                    continue
                self._dispatch(self._convert(converter, decoder.decode(data)))
                self._wait_for_display()
        except Exception:  # 想定外の失敗（リンクの知らない例外・復号の失敗など）も切断として扱う。黙って読みを止めない（2026-12-09）
            if not self._stop.is_set():
                self._disconnected("受信の処理が想定外のエラーで止まったので、接続を閉じました")

    def _disconnected(self, base: str) -> None:
        """切断を見た：送信の口とチャネルを閉じ（二度閉じても安全）、切断を知らせる。"""
        self._sendport.close()
        self._channel.close()
        self._report_closed(CLOSED_DISCONNECTED, self._disconnect_message(base))

    def _convert(self, converter: LfToCrLf, text: str) -> str:
        if self._serial_crlf:
            return converter.convert(text)
        converter.reset()
        return text

    def _dispatch(self, text: str) -> None:
        if not text:
            return
        with self._lock:
            receivers = [(kind, self._receivers[kind]) for kind in RECEIVER_KINDS if kind in self._receivers]
        for kind, receiver in receivers:
            try:
                receiver(text)
            except Exception as exc:
                self._receiver_failed(kind, exc)
                continue
            with self._lock:
                self._failing.discard(kind)
            if kind == RECEIVER_SCREEN:
                with self._wm:
                    if RECEIVER_SCREEN in self._receivers:
                        self._undrawn += len(text)
        with self._lock:  # 受け手へ渡したあとに数える（登録コマンドの流れが、見えない画面の写しと突き合わせる。REQ-26）
            self._received_chars += len(text)
            self._received_newlines += len(_NEWLINE.findall(text))

    def _receiver_failed(self, kind: str, exc: Exception) -> None:
        with self._lock:
            if kind in self._failing:
                return  # 失敗が続く間は1回だけ知らせる
            self._failing.add(kind)
        # 例外の文には機器の出力が入りうるので、型の名前だけを書く
        self._emit(TerminalEvent(KIND_RECEIVER_FAILED, kind, f"受け手（{kind}）が失敗しました（{type(exc).__name__}）"))

    def _wait_for_display(self) -> None:
        """未描画の文字が上の水位を超えていたら、下の水位まで減るまで接続から読まずに待つ。"""
        with self._wm:
            if self._stop.is_set() or self._undrawn <= self._high:
                return
            self._emit(TerminalEvent(KIND_PAUSED, "watermark",
                                     f"画面の表示が追いつかないので、受信を止めました（未描画 {self._undrawn} 文字）"))
            self._wm.wait_for(lambda: self._stop.is_set() or self._undrawn <= self._low)
            if self._stop.is_set():
                return
            self._emit(TerminalEvent(KIND_RESUMED, "watermark",
                                     f"受信を再開しました（未描画 {self._undrawn} 文字）"))


# ---------------------------------------------------------------- 開く処理


@dataclass(frozen=True)
class TelnetTarget:
    host: str
    port: int = 23


@dataclass(frozen=True)
class SerialTarget:
    """シリアルの接続先。`device` は機器一覧のホストの値（`usb:VID:PID:シリアル番号`・`port:COM3`・COM3 など）で、
    開くたびに今のポート名に引き直す（REQ-18）。速度は `baudrate`。残りは `SerialSettings` と同じ（既定も同じ）。
    誤った値は `ValueError`。"""

    device: str  # COM3、/dev/ttyUSB0、usb:0403:6001:EXAMPLE01 など
    baudrate: int = 9600
    data_bits: int = 8
    parity: str = "none"
    stop_bits: int = 1
    flow_control: str = "none"
    dtr: bool = True
    rts: bool = True

    def __post_init__(self) -> None:
        self.settings()

    def settings(self) -> SerialSettings:
        return SerialSettings(self.data_bits, self.parity, self.stop_bits, self.flow_control, self.dtr, self.rts)


Target = SshTarget | TelnetTarget | SerialTarget


RETRY_WAIT_SECONDS: Final = 1.0  # 「機器に届きません」のあと、つなぎ直すまで待つ秒


def _with_one_retry(opener: Callable[[], object], *, sleep: Callable[[float], None] | None = None):  # noqa: ANN202
    """つながる前に「機器に届きません」で止まったときだけ、1秒待って1回だけつなぎ直す（2026-11-20）。

    しばらく通信していない相手への最初の1回は、Mac が相手の LAN の住所をまだ引けておらず、すぐ「届かない」が返ることがある。
    つながる前の段階なので、機器へは何も送っていない（「送れたか不明を送り直さない」には当たらない）。
    踏み台の先の段で届かないとき（踏み台の認証を済ませた後）は、つなぎ直さない（パスワードを聞き直さないため）。"""
    import time as _time

    try:
        return opener()
    except Unreachable as exc:
        stage = getattr(exc, "stage", None)
        if not is_not_reached(exc) or (stage is not None and getattr(stage, "index", 1) != 1):
            raise
    (sleep or _time.sleep)(RETRY_WAIT_SECONDS)
    return opener()


def open_session(target: Target, *, encoding: str = DEFAULT_ENCODING, enter: str = DEFAULT_ENTER,
                 backspace: str = DEFAULT_BACKSPACE, serial_crlf: bool | None = None,
                 size: tuple[int, int] = DEFAULT_SIZE, high_water: int = HIGH_WATER,
                 low_water: int = LOW_WATER, password: str = "",
                 known_hosts: Path | None = None, prompts: SshPrompts | None = None,
                 poll_seconds: float = POLL_SECONDS, notify_resize: bool = True,
                 connect_timeout: float = CONNECT_TIMEOUT) -> TerminalSession:
    """接続先を開いて、まだ `start` していないセッションを返す。

    SSH はホスト鍵の記録のファイル（`known_hosts`。データのフォルダの known_hosts.json）が要る。記録に無い鍵は
    `UnknownHostKey`（人が受け入れる口を通してから開き直す）、記録と違う鍵は `ChangedHostKey`（断る）。受け入れ済みの鍵を
    直接渡す口は無い。踏み台・公開鍵・keyboard-interactive・キープアライブは `SshTarget` と `prompts`（REQ-17）。
    `password` は SSH の最後の段（機器）のパスワード。踏み台の段のパスワードは `prompts.password` で聞く。
    失敗は `Unreachable`・`LoginFailed`・`HostKeyMismatch`（どれも `TerminalError`。多段では段の情報つきの子）、
    記録のファイルが壊れていれば `KnownHostsError`。パスワードはリンクへ渡したら持たない。
    正しくない引数は、接続を張る前に `ValueError`。
    """
    codec_name(encoding)
    check_enter(enter)
    check_backspace(backspace)
    check_water(high_water, low_water)
    _check_size(*size)
    if serial_crlf is not None and not isinstance(target, SerialTarget):
        raise ValueError("受信の改行の補い（serial_crlf）はシリアルだけの設定")
    if isinstance(target, SshTarget):
        if known_hosts is None:
            raise ValueError("SSH には SSH ホストキーの登録ファイル（known_hosts）が必要")
        check_ssh_chain(target)

    # TCP の接続の待ち（REQ-67）。省いたとき（人が押す接続）は今の CONNECT_TIMEOUT のまま。自動で試す経路 A だけが短くして渡す
    timeout_options = {} if connect_timeout == CONNECT_TIMEOUT else {"connect_timeout": connect_timeout}
    match target:
        case SshTarget():
            assert known_hosts is not None
            link = _with_one_retry(lambda: open_ssh_link(target, known_hosts=known_hosts, password=password, prompts=prompts,
                                                         term=SSH_TERM, width=size[0], height=size[1], **timeout_options))
            kind = "ssh"
        case TelnetTarget(host=host, port=port):
            def open_telnet() -> TelnetLink:
                try:
                    opened = TelnetLink.open(host, port, negotiation=TelnetNegotiation(
                        term=SSH_TERM, columns=size[0], rows=size[1]), **timeout_options)
                except OSError as exc:
                    raise Unreachable("connect_failed", describe_connect_error(exc)) from exc
                try:  # 接続の待ち（10 秒）を送る待ちに残さない（機器の受けが少し詰まっただけで切断にしない。2026-12-09）
                    opened.sock.settimeout(TELNET_SEND_TIMEOUT)
                except OSError:
                    pass
                return opened
            link = _with_one_retry(open_telnet)
            kind = "telnet"
        case SerialTarget(device=device, baudrate=baudrate):
            # 開くたびに今のポート名を引く（覚えない）。見つからない・2つ当たるときは写し元の理由と文の Unreachable
            try:
                serial_port = resolve_serial_device(device)
            except Unreachable as exc:
                raise Unreachable(exc.reason, screen_text(exc.message), offered_kex=exc.offered_kex) from exc
            serial_settings = target.settings()
            try:
                link = SerialLink.open(serial_port, baudrate, settings=serial_settings)
            except Exception as exc:  # pyserial は SerialException・OSError・ValueError を投げる
                reason = classify_serial_open_error(exc)
                raise Unreachable(reason, f"シリアルポートを開けない（{type(exc).__name__}）") from exc
            kind = "serial"
        case _:
            raise TypeError(f"知らない接続先: {target!r}")
    serial_info = ({"serial_device": target.device, "serial_port": serial_port, "serial_settings": serial_settings}
                   if kind == "serial" else {})
    return TerminalSession(make_channel(kind, link, encoding), encoding=encoding, enter=enter,
                           backspace=backspace, serial_crlf=serial_crlf, size=size, high_water=high_water, low_water=low_water,
                           poll_seconds=poll_seconds, notify_resize=notify_resize, **serial_info)
