"""セッションに端末ログをつなぐ（ADR-0008 決定1・2）。

つなぐ呼び出し（`open_terminal_log`）は、REQ-19 の「端末を開く処理」が、セッションを `start` する前に行う。
利用者が始める操作は要らない。始める前につなげば、最初の出力を取りこぼさない。

書くのは端末ログ専用のスレッド（daemon）が1つ。セッションの受信・送信・知らせのスレッドは、列に入れるだけで待たない。
そのため、ディスクが固まっても画面と人の打鍵は止まらない。列にたまった受信が多すぎる（1,600万文字を超えた）ときは、
ためずに捨てて、書けないときと同じ扱いにする。

REQ-31：人が画面から端末ログを一時停止・再開し、止めている間にログのファイルを切り替える口（`pause`・`resume`・`switch_files`）を持つ。
どれも書き手のスレッドへ順番に頼み、終わるまで待つ（上限あり）。一時停止は、先に AI の送信だけを止めてから書き手を止める。
再開・切り替えは、書けてから AI の止めを外す（人の打鍵・貼り付け・登録コマンドは止めない）。
"""

from __future__ import annotations

import queue
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from commandpilot.terminal.decode import DEFAULT_ENCODING
from commandpilot.terminal.logs.writer import (
    STATE_FAILED,
    STATE_PAUSED,
    STATE_RECORDING,
    ConnectionInfo,
    LogSwitchError,
    TerminalLogWriter,
)
from commandpilot.terminal.sendport import (
    KIND_CLOSED,
    KIND_TERMINAL_LOG,
    LOG_SWITCHED,
    LOG_USER_PAUSED,
    LOG_USER_RESUMED,
    TerminalEvent,
)
from commandpilot.terminal.session import (
    RECEIVER_LOG,
    SerialTarget,
    SshTarget,
    Target,
    TelnetTarget,
    TerminalSession,
)

MAX_QUEUED_CHARS: Final = 16_000_000  # 書き手の列にためてよい、受け取った文字の数の上限
TICK_SECONDS: Final = 0.25  # 列が空のとき、時間の確認をする間隔
JOIN_SECONDS: Final = 2.0
CALL_SECONDS: Final = 10.0  # 一時停止・再開・切り替えを書き手に頼んでから、終わるまで待つ上限
PAUSE_HOLD_REASON: Final = "端末ログを一時停止している"

_RECV = "recv"
_SENT = "sent"
_EVENT = "event"
_PAGER = "pager"
_OVERFLOW = "overflow"
_CLOSE = "close"
_CALL = "call"


@dataclass(frozen=True)
class LogFilesInfo:
    """端末ログの2つのファイル（①生ログ・②操作記録）の、ある時点の場所・大きさ・状態（REQ-86。人の番の間に足された分だけを後で読むための目印）。

    大きさはバイト数。ファイルが無い（まだ作れていない・ログを取っていない）ときは、場所が None・大きさが 0。"""

    raw_path: Path | None
    events_path: Path | None
    raw_size: int
    events_size: int
    state: str  # recording・paused・failed
    received_chars: int


def _size_of(path: Path | None) -> int:
    if path is None:
        return 0
    try:
        return path.stat().st_size
    except OSError:
        return 0


def connection_info(target: Target, *, device_name: str = "", encoding: str = DEFAULT_ENCODING) -> ConnectionInfo:
    """接続先から、②の最初の行に書く接続の情報を作る。機器名が無ければ空（ファイル名はホストを使う）。"""
    match target:
        case SshTarget(host=host, port=port):
            return ConnectionInfo(device_name, "ssh", host, port, encoding)
        case TelnetTarget(host=host, port=port):
            return ConnectionInfo(device_name, "telnet", host, port, encoding)
        case SerialTarget(device=device):
            return ConnectionInfo(device_name, "serial", device, None, encoding)
    raise TypeError(f"知らない接続先: {target!r}")


class _SessionControl:
    """書き手が、送信の止めと知らせの事件を出すための口（セッション経由）。"""

    def __init__(self, session: TerminalSession) -> None:
        self._session = session

    def hold(self, reason: str) -> int:
        return self._session.hold(reason)

    def release(self, token: int) -> bool:
        return self._session.release(token)

    def emit(self, event: TerminalEvent) -> None:
        self._session.emit_event(event)


class _Call:
    """書き手のスレッドへ頼む1件の仕事と、その結果（待つ側が受け取る）。"""

    def __init__(self, func: Callable[[], Any]) -> None:
        self.func = func
        self.done = threading.Event()
        self.result: Any = None
        self.error: BaseException | None = None
        # 待つ側が時間切れで諦めたとき、書き手がまだ始めていなければ取り消す（あとで実行されて、状態だけが変わるのを防ぐ）
        self.lock = threading.Lock()
        self.started = False
        self.cancelled = False


class TerminalLogger:
    """セッションの受け手・送った文字の受け口・知らせの受け口を、書き手のスレッドへつなぐ。"""

    def __init__(self, session: TerminalSession, writer: TerminalLogWriter, *, tick_seconds: float = TICK_SECONDS,
                 max_queued_chars: int = MAX_QUEUED_CHARS) -> None:
        if tick_seconds <= 0 or max_queued_chars < 1:
            raise ValueError("tick_seconds・max_queued_chars は正の数")
        self._session = session
        self._writer = writer
        self._tick = tick_seconds
        self._max_queued = max_queued_chars
        self._queue: queue.Queue[tuple] = queue.Queue()
        self._lock = threading.Lock()
        self._seq = 0  # 受け取った文字の通し番号（次の文字の番号）
        self._queued = 0
        self._overflow_marked = False
        self._closing = False
        self._thread: threading.Thread | None = None
        self._registered = False
        self._control_lock = threading.Lock()  # 一時停止・再開・切り替えを1つずつにする
        self._ai_hold: int | None = None  # 一時停止中の、AI の送信だけの止め

    # ---------------------------------------------------------------- 状態

    @property
    def writer(self) -> TerminalLogWriter:
        return self._writer

    @property
    def raw_path(self) -> Path | None:
        return self._writer.raw_path

    @property
    def events_path(self) -> Path | None:
        return self._writer.events_path

    @property
    def received_chars(self) -> int:
        """今まで受け取った文字の通し番号（次の文字の番号）。ページャの範囲を伝えるときに使う。"""
        with self._lock:
            return self._seq

    @property
    def state(self) -> str:
        """端末ログの状態（``recording``・``paused``・``failed``）。"""
        return self._writer.state

    @property
    def directory(self) -> Path:
        """今の①②の置き場所。"""
        return self._writer.directory

    def files_info(self, wait_seconds: float = 2.0) -> LogFilesInfo:
        """①②の場所・大きさ・状態をまとめて返す（REQ-86）。列に入れた分を書き手が書き終えるのを待ってから測る（待つのは最大 ``wait_seconds`` 秒）。"""
        self.wait_idle(wait_seconds)
        raw, events = self.raw_path, self.events_path
        return LogFilesInfo(raw, events, _size_of(raw), _size_of(events), self.state, self.received_chars)

    def wait_idle(self, timeout: float = 2.0) -> bool:
        """列に入れた分を書き手が処理し終えるまで待つ（テスト用）。"""
        deadline = time.monotonic() + timeout
        while self._queue.unfinished_tasks:
            if time.monotonic() > deadline:
                return False
            time.sleep(0.001)
        return True

    # ---------------------------------------------------------------- 始める・終わる

    def start(self) -> None:
        if self._thread is not None:
            raise RuntimeError("もう始めている")
        self._thread = threading.Thread(target=self._run, name="terminal-log", daemon=True)
        self._thread.start()
        self._session.add_receiver(RECEIVER_LOG, self._on_receive)
        self._session.add_sent_handler(self._on_sent)
        self._session.add_event_handler(self._on_event)
        self._registered = True

    def close(self) -> None:
        """端末ログを閉じる。まとめかけの打鍵と password_input を書き、disconnect を書いて、ファイルを閉じる。
        何度呼んでもよい。"""
        with self._lock:
            already = self._closing
            self._closing = True
        self._release_ai_hold()
        if self._registered:
            self._registered = False
            self._session.remove_receiver(RECEIVER_LOG)
            self._session.remove_sent_handler(self._on_sent)
            self._session.remove_event_handler(self._on_event)
        thread = self._thread
        if thread is None:
            self._writer.disconnect("user", "こちらから閉じた")
            return
        if not already:
            self._queue.put((_CLOSE, "user", "こちらから閉じた"))
        if thread is not threading.current_thread():
            thread.join(JOIN_SECONDS)

    # ---------------------------------------------------------------- 人が止める・再開する・切り替える（REQ-31）

    def _call(self, func: Callable[[], Any]) -> Any:
        """書き手のスレッドに頼んで、終わるまで待つ。書き手が終わっている（閉じた後）なら ``LogSwitchError``、待ちが上限を超えたら ``TimeoutError``。"""
        thread = self._thread
        if self._closing or thread is None or not thread.is_alive():
            raise LogSwitchError("端末ログはもう閉じています")
        if thread is threading.current_thread():
            return func()
        call = _Call(func)
        self._queue.put((_CALL, call))
        if not call.done.wait(CALL_SECONDS):
            with call.lock:
                if not call.started:
                    call.cancelled = True  # 書き手が始める前なら、実行させない（何も変わらなかったことにする）
                    raise TimeoutError("端末ログの書き手が応えませんでした（頼みは取り消しました。何も変わっていません）")
            call.done.wait()  # もう始めている：途中で諦めず、終わりを待つ（状態を、頼んだ側が知っているものと食い違わせない）
        if call.error is not None:
            raise call.error
        return call.result

    def pause(self) -> bool:
        """人が端末ログを一時停止する。先に AI の送信だけを止め、そのあと書き手を止める。止めたら真（もう止めている・閉じているなら偽）。"""
        with self._control_lock:
            if self._writer.paused or self._writer.closed:
                return False
            token = self._session.hold_ai(PAUSE_HOLD_REASON)
            try:
                paused = bool(self._call(self._writer.pause))
            except BaseException:
                self._session.release_ai(token)
                raise
            if not paused:
                self._session.release_ai(token)
                return False
            self._release_ai_hold()  # 前の印が残っていれば外す（上書きして外せなくならないように）
            self._ai_hold = token
        self._session.emit_event(TerminalEvent(
            KIND_TERMINAL_LOG, LOG_USER_PAUSED,
            "端末ログを一時停止しました。AI の送信を停止しています（キー入力・貼り付け・登録コマンドは送信できます）"))
        return True

    def resume(self) -> bool:
        """人が端末ログを再開する。書けてから AI の止めを外す。再開したら真（止めていなければ偽）。"""
        with self._control_lock:
            if not self._writer.paused:
                return False
            resumed = bool(self._call(self._writer.resume))
            if not resumed:
                return False
            self._release_ai_hold()
        self._session.emit_event(TerminalEvent(KIND_TERMINAL_LOG, LOG_USER_RESUMED, "端末ログを再開しました"))
        return True

    def switch_files(self, name: str, directory: Path, *, timestamps: bool | None = None, plain: bool | None = None,
                     omit_pager: bool | None = None) -> Path:
        """止めている間に、新しい①②へ切り替えて再開する。新しい①のパスを返す。記録中・名前が使えない・作れないときは ``LogSwitchError``
        （止めたまま・古いファイルもそのまま）。``timestamps``・``plain``・``omit_pager`` は新しいファイルに使う設定（None は今までのまま）。"""
        with self._control_lock:
            paths = self._call(lambda: self._writer.switch(name, directory, timestamps=timestamps, plain=plain, omit_pager=omit_pager))
            self._release_ai_hold()
        self._session.emit_event(TerminalEvent(
            KIND_TERMINAL_LOG, LOG_SWITCHED, f"ログのファイルを切り替えて再開しました（{paths.raw.name}）"))
        return paths.raw

    def _release_ai_hold(self) -> None:
        token, self._ai_hold = self._ai_hold, None
        if token is not None:
            self._session.release_ai(token)

    def omit_pager_range(self, start: int, end: int) -> None:
        """ページャの判定（後の依頼書）が、「この範囲はページャの表示」と知らせる口。範囲は受け取った文字の通し番号
        （``received_chars`` と同じ数え方。``end`` は含まない）。設定がオフなら何もしない。待たずに返す。"""
        if not self._closing:
            self._queue.put((_PAGER, start, end))

    # ---------------------------------------------------------------- セッションから（待たない）

    def _on_receive(self, text: str) -> None:
        if self._closing or not text:
            return
        with self._lock:
            start = self._seq
            self._seq += len(text)
            if self._queued + len(text) > self._max_queued:
                mark = not self._overflow_marked
                self._overflow_marked = True
            else:
                mark = None
                self._queued += len(text)
        if mark is None:
            self._queue.put((_RECV, start, text))
        elif mark:
            self._queue.put((_OVERFLOW,))

    def _on_sent(self, source: str, text: str, name: str | None = None) -> None:
        if not self._closing:
            self._queue.put((_SENT, source, text, name))

    def _on_event(self, event: TerminalEvent) -> None:
        if event.kind == KIND_TERMINAL_LOG:
            return  # 自分が出した知らせ
        if event.kind == KIND_CLOSED:
            with self._lock:
                already = self._closing
                self._closing = True
            if not already:
                self._queue.put((_CLOSE, event.reason, event.message))
            return
        if not self._closing:
            self._queue.put((_EVENT, event))

    # ---------------------------------------------------------------- 書き手のスレッド

    def _run(self) -> None:
        last_tick = time.monotonic()
        while True:
            try:
                item = self._queue.get(timeout=self._tick)
            except queue.Empty:
                item = None
            stop = False
            try:
                if item is not None:
                    stop = self._handle(item)
                if not stop and (item is None or time.monotonic() - last_tick >= self._tick):
                    last_tick = time.monotonic()
                    self._writer.tick()
            except Exception as exc:  # 書き手の想定外の失敗は、書けないときと同じ扱いにする
                self._writer.unexpected_error(exc)
            finally:
                if item is not None:
                    self._queue.task_done()
            if stop:
                self._fail_pending_calls()
                return

    def _fail_pending_calls(self) -> None:
        """閉じた後に列に残った一時停止・再開・切り替えの頼みを、閉じていると返して終わらせる（待つ側を待たせない）。"""
        while True:
            try:
                item = self._queue.get_nowait()
            except queue.Empty:
                return
            try:
                if item[0] == _CALL:
                    item[1].error = LogSwitchError("端末ログはもう閉じています")
                    item[1].done.set()
            finally:
                self._queue.task_done()

    def _handle(self, item: tuple[Any, ...]) -> bool:
        kind = item[0]
        if kind == _RECV:
            _, start, text = item
            with self._lock:
                self._queued -= len(text)
            self._writer.receive(text, start)
        elif kind == _SENT:
            self._writer.sent(item[1], item[2], item[3])
        elif kind == _EVENT:
            self._writer.event(item[1])
        elif kind == _PAGER:
            self._writer.omit_pager(item[1], item[2])
        elif kind == _OVERFLOW:
            with self._lock:
                self._overflow_marked = False
            self._writer.overflow()
        elif kind == _CALL:
            call = item[1]
            with call.lock:
                run = not call.cancelled
                call.started = run
            if not run:  # 待つ側が諦めて取り消した：実行しない
                call.done.set()
            else:
                try:
                    call.result = call.func()
                except BaseException as exc:  # 仕事の失敗は頼んだ側へ返す（書き手のスレッドは続ける）
                    call.error = exc
                finally:
                    call.done.set()
        elif kind == _CLOSE:
            self._writer.disconnect(item[1], item[2])
            return True
        return False


def open_terminal_log(session: TerminalSession, info: ConnectionInfo, directory: Path, *, timestamps: bool = True,
                      omit_pager: bool = False, password_prompts: tuple[str, ...] = (), name_format: str | None = None, plain: bool = True,
                      tick_seconds: float = TICK_SECONDS, max_queued_chars: int = MAX_QUEUED_CHARS,
                      **writer_options: Any) -> TerminalLogger:
    """セッションに端末ログをつなぐ（①②を作り、最初の行を書いて、書き手のスレッドを始める）。

    ``session`` はまだ `start` していないものを渡す（最初の出力を取りこぼさない）。置き場所とオン・オフは
    引数で受け取る（設定ファイルは読まない。ADR-0004 決定2）。ファイルを作れなければ、書けないときと同じ扱い
    （送信を止め、5秒ごとに作り直す）で、例外にはしない。``writer_options`` は書き手へ渡す（時計・ファイルの開き方など）。
    """
    writer = TerminalLogWriter(directory, info, _SessionControl(session), timestamps=timestamps,
                               omit_pager=omit_pager, password_prompts=password_prompts,
                               **({"name_format": name_format} if name_format else {}), plain=plain, **writer_options)
    writer.begin()
    logger = TerminalLogger(session, writer, tick_seconds=tick_seconds, max_queued_chars=max_queued_chars)
    logger.start()
    return logger
