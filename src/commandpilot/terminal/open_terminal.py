"""端末を開く処理：ホスト鍵の確かめ → セッションを開く → 端末ログを自動で始める、を1つにまとめる（REQ-19）。

画面（`gui/`）からも、後の CLI からも使う。順番は次のとおり。

1. セッションを開く（`open_session`）。SSH はここでホスト鍵を確かめ（REQ-17）、Telnet は交渉の設定（REQ-14）を付けて開く
2. 端末ログをつなぐ（`open_terminal_log`。①生ログ・②注釈付きログを作る。REQ-15）
3. 見えない画面（`terminal/screen/`）を、セッションの今の大きさで作ってつなぐ（③の受け手と、大きさの変更の受け口。REQ-21）
4. 自動ログインの指定（`login`）があれば、ログインの見張り（login_watch.py。REQ-23）をつなぐ。Telnet・シリアルは自動ログインと
   特権のパスワードの確認、SSH は特権のパスワードの確認だけ（SSH の認証は接続の手続きの中で済む）
5. 呼び出し元の受け手をつなぐ（`attach`。画面の受け手・事件の受け口など）
6. セッションを始める（`start`）

2〜6 は始める前に行うので、最初の出力を取りこぼさない。

**ホスト鍵は受け入れない。** 記録に無い鍵は `UnknownHostKey`、記録と違う鍵は `ChangedHostKey` のまま呼び出し元へ返す。
人が指紋を確かめて受け入れる口（`host_key_accept`）は画面だけが使える（`tests/test_host_key_accept_rules.py`）。
受け入れたら、呼び出し元が同じ引数でもう一度この関数を呼ぶ。

失敗したら、開いた分（セッション・見えない画面・端末ログ）を閉じてから例外を返す。設定ファイルは読まない（値は引数で受け取る。ADR-0004 決定2）。
パスワードは開く処理へ渡したら持たない。
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from commandpilot.terminal.decode import DEFAULT_ENCODING
from commandpilot.terminal.link.hostkey import CONNECT_TIMEOUT
from commandpilot.terminal.logs import ConnectionInfo, TerminalLogger, connection_info, open_terminal_log
from commandpilot.terminal.login_watch import LoginSpec, LoginWatch
from commandpilot.terminal.screen import ScreenModel
from commandpilot.terminal.sendport import DEFAULT_BACKSPACE, DEFAULT_ENTER
from commandpilot.terminal.session import (
    DEFAULT_SIZE,
    HIGH_WATER,
    LOW_WATER,
    POLL_SECONDS,
    RECEIVER_SCREEN_MODEL,
    Target,
    TerminalSession,
    open_session,
)
from commandpilot.terminal.ssh_open import SshPrompts


@dataclass(frozen=True)
class LogSettings:
    """端末ログの設定（置き場所・時刻を付けるか・ページャを除くか・パスワードのプロンプトの形）。値は呼ぶ側が決めて渡す。"""

    directory: Path
    timestamps: bool = True
    omit_pager: bool = False
    password_prompts: tuple[str, ...] = ()
    name_format: str = "%Y%m%d-%H%M%S_{device}_{kind}"  # ファイル名の規則（naming.DEFAULT_NAME_FORMAT と同じ）
    plain: bool = True  # プレーンテキスト（制御文字を除き、見えたとおりの行にする。Tera Term と同じく既定はオン）


class OpenedTerminal:
    """開いて始めた端末1本。セッション・見えない画面・端末ログを持ち、`close` で順に閉じる。"""

    def __init__(self, session: TerminalSession, log: TerminalLogger, info: ConnectionInfo,
                 screen: ScreenModel | None = None, login_watch: LoginWatch | None = None) -> None:
        self.session = session
        self.log = log
        self.info = info
        self.screen = screen  # 見えない画面。画面の写しは `screen.snapshot(待つ秒数)` で読む
        self.login_watch = login_watch  # ログインの見張り（自動ログインの指定があるときだけ。REQ-23）
        self._lock = threading.Lock()
        self._closed = False

    @property
    def raw_log_path(self) -> Path | None:
        """①生ログのファイルの場所（作れていなければ None）。"""
        return self.log.raw_path

    @property
    def events_log_path(self) -> Path | None:
        """②注釈付きログのファイルの場所（作れていなければ None）。"""
        return self.log.events_path

    def close(self) -> None:
        """ログインの見張り → セッション → 見えない画面 → 端末ログの順に閉じる。何度呼んでもよい。"""
        with self._lock:
            if self._closed:
                return
            self._closed = True
        if self.login_watch is not None:
            self.login_watch.close()
        try:
            self.session.close()
        finally:
            try:
                if self.screen is not None:
                    self.screen.close()
            finally:
                self.log.close()


def open_terminal(target: Target, *, log_settings: LogSettings, known_hosts: Path | None = None,
                  device_name: str = "", password: str = "", prompts: SshPrompts | None = None,
                  encoding: str = DEFAULT_ENCODING, enter: str = DEFAULT_ENTER, backspace: str = DEFAULT_BACKSPACE,
                  serial_crlf: bool | None = None, size: tuple[int, int] = DEFAULT_SIZE,
                  high_water: int = HIGH_WATER, low_water: int = LOW_WATER, poll_seconds: float = POLL_SECONDS,
                  attach: Callable[[TerminalSession], None] | None = None, login: LoginSpec | None = None,
                  login_options: dict | None = None, notify_resize: bool = True,
                  connect_timeout: float = CONNECT_TIMEOUT) -> OpenedTerminal:
    """接続先を開き、端末ログを始めて、セッションを `start` した端末を返す。

    見えない画面は、端末ログのあと・`attach` の前に自動でつなぐ（③の受け手の種類は呼び出し元が使えない）。
    `login` はログインの見張りへの指定（資格情報があるときに、呼び出し元が作って渡す。無ければ見張りは作らない）。`login_options` は
    見張りの時間などの差し替え（テスト用。wait_seconds・repeat_seconds・poll_seconds・clock など）。
    `notify_resize` が偽（REQ-31）なら、接続した後に窓の大きさを変えても、機器へは知らせない（最初の大きさは送る。見えない画面の大きさは変える）。
    `attach` は見えない画面をつないだあと・`start` の前に呼ぶ関数で、画面の受け手などをセッションへつなぐ（最初の出力を取りこぼさない）。
    失敗は `open_session` と同じ（`Unreachable`・`LoginFailed`・`UnknownHostKey`・`ChangedHostKey`・`KnownHostsError`・
    正しくない引数の `ValueError`）。`attach` や端末ログの途中で失敗したときは、開いた分を閉じてから例外を返す。
    """
    # 待ちを省いたとき（人が押す接続）は、今までと同じ呼び方にする
    timeout_options = {} if connect_timeout == CONNECT_TIMEOUT else {"connect_timeout": connect_timeout}
    session = open_session(target, encoding=encoding, enter=enter, backspace=backspace, serial_crlf=serial_crlf,
                           size=size, high_water=high_water, low_water=low_water, password=password,
                           known_hosts=known_hosts, prompts=prompts, poll_seconds=poll_seconds,
                           notify_resize=notify_resize, **timeout_options)
    del password  # 開く処理へ渡したら持たない
    log: TerminalLogger | None = None
    screen: ScreenModel | None = None
    watch: LoginWatch | None = None
    try:
        info = connection_info(target, device_name=device_name, encoding=encoding)
        log = open_terminal_log(session, info, log_settings.directory, timestamps=log_settings.timestamps,
                                omit_pager=log_settings.omit_pager, password_prompts=log_settings.password_prompts,
                                name_format=log_settings.name_format, plain=log_settings.plain)
        screen = ScreenModel(*session.size)  # 見えない画面は、画面と同じ大きさで始める
        session.add_receiver(RECEIVER_SCREEN_MODEL, screen.feed)
        session.add_resize_handler(screen.resize)
        if login is not None:
            watch = LoginWatch(session, screen, login, **(login_options or {}))
            watch.attach()
        if attach is not None:
            attach(session)
        session.start()
        if watch is not None:
            watch.start()
    except BaseException:
        if watch is not None:
            watch.close()
        try:
            session.close()
        finally:
            try:
                if screen is not None:
                    screen.close()
            finally:
                if log is not None:
                    log.close()
        raise
    return OpenedTerminal(session, log, info, screen, watch)
