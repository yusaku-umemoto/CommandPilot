"""端末を開く処理：ホスト鍵の確かめ → セッションを開く → 端末ログを自動で始める（REQ-19）。偽の Telnet・SSH サーバー（127.0.0.1）。"""

from __future__ import annotations

from pathlib import Path

import pytest

from commandpilot.terminal.logs import RAW_SUFFIX
from commandpilot.terminal.open_terminal import LogSettings, OpenedTerminal, open_terminal
from commandpilot.terminal.session import SshTarget, TelnetTarget
from commandpilot.terminal.ssh_errors import UnknownHostKey
from tests.terminal.fake_ssh_hosts import PASSWORD, USERNAME, FakeSshHost
from tests.terminal.fakes import Collector, wait_until
from tests.terminal.test_session_open import FakeTelnetServer


@pytest.fixture
def telnet_server():
    servers: list[FakeTelnetServer] = []

    def make(greeting: bytes = b"", hold_greeting: bool = False) -> FakeTelnetServer:
        server = FakeTelnetServer(greeting, hold_greeting)
        servers.append(server)
        return server

    yield make
    for server in servers:
        server.close()


@pytest.fixture
def logs(tmp_path: Path) -> LogSettings:
    return LogSettings(tmp_path / "logs")


def files(directory: Path) -> list[Path]:
    return sorted(directory.iterdir()) if directory.exists() else []


def test_telnet_opens_two_log_files_and_the_receiver_attached_before_start_gets_the_first_output(telnet_server, logs):
    server = telnet_server("こんにちは\r\nswitch01# ".encode())
    got = Collector()
    opened = open_terminal(TelnetTarget("127.0.0.1", server.port), log_settings=logs, device_name="sw01",
                           attach=lambda session: session.add_receiver("screen", got))
    try:
        assert isinstance(opened, OpenedTerminal)
        assert wait_until(lambda: got.text == "こんにちは\r\nswitch01# "), got.text  # 最初の出力を取りこぼさない
        names = [p.name for p in files(logs.directory)]
        assert len(names) == 2 and any(n.endswith(RAW_SUFFIX) for n in names) and any(n.endswith(".events.jsonl") for n in names)
        assert all("sw01" in n and "telnet" in n for n in names)
        assert opened.raw_log_path is not None and opened.events_log_path is not None
        assert opened.raw_log_path.parent == logs.directory
        opened.session.send_keys("show version\r")
        assert wait_until(lambda: bytes(server.received) == b"show version\r")
    finally:
        opened.close()
    assert server.eof.wait(5)
    opened.close()  # 何度呼んでもよい


def test_the_received_text_reaches_the_raw_log(telnet_server, logs):
    server = telnet_server(b"hello\r\n")
    opened = open_terminal(TelnetTarget("127.0.0.1", server.port), log_settings=logs)
    try:
        assert wait_until(lambda: opened.raw_log_path is not None and b"hello" in opened.raw_log_path.read_bytes())
    finally:
        opened.close()


def test_unreachable_target_creates_no_log_files(logs, tmp_path):
    from commandpilot.terminal.errors import Unreachable
    from tests.terminal.test_session_open import free_port

    with pytest.raises(Unreachable):
        open_terminal(TelnetTarget("127.0.0.1", free_port()), log_settings=logs)
    assert files(logs.directory) == []


def test_a_failure_while_attaching_closes_what_was_opened(telnet_server, logs):
    server = telnet_server()  # 文字を送らない（読み残しがあると、閉じたときに FIN でなく RST になる）

    def attach(session):
        raise RuntimeError("受け手をつなげない")

    with pytest.raises(RuntimeError):
        open_terminal(TelnetTarget("127.0.0.1", server.port), log_settings=logs, attach=attach)
    assert server.eof.wait(5)  # セッションは閉じられ、サーバーは接続の終わりを受ける
    assert len(files(logs.directory)) == 2  # 端末ログは作ってあったが、閉じてある（開いたままのスレッドを残さない）
    import threading

    assert wait_until(lambda: not any(t.name == "terminal-log" and t.is_alive() for t in threading.enumerate()))


def test_unknown_ssh_key_is_returned_to_the_caller_and_no_log_file_is_made(logs, tmp_path):
    host = FakeSshHost()
    try:
        known = tmp_path / "data" / "known_hosts.json"
        target = SshTarget("127.0.0.1", USERNAME, port=host.port, name="core1")
        with pytest.raises(UnknownHostKey) as caught:
            open_terminal(target, log_settings=logs, known_hosts=known, password=PASSWORD)
        assert caught.value.fingerprint.startswith("SHA256:")
        assert files(logs.directory) == []
        assert not known.exists()  # 受け入れはしない（人が受け入れる口は画面だけが使う）
        assert host.auth_log == []
    finally:
        host.close()


def test_the_open_function_does_not_import_the_accept_module():
    """端末を開く処理（terminal/）は、ホスト鍵を受け入れる口を読まない。"""
    import ast

    path = Path(__file__).resolve().parents[2] / "src" / "commandpilot" / "terminal" / "open_terminal.py"
    tree = ast.parse(path.read_text("utf-8"))
    imported = {node.module or "" for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
    imported |= {alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
    assert not any("host_key_accept" in name for name in imported)
    names = {alias.name for node in ast.walk(tree) if isinstance(node, ast.ImportFrom) for alias in node.names}
    assert "accept_host_key" not in names


# ---------------------------------------------------------------- 見えない画面（REQ-21）


def _model_threads() -> set:
    import threading

    return {t for t in threading.enumerate() if t.name == "terminal-screen-model" and t.is_alive()}


def test_the_invisible_screen_is_attached_automatically_in_the_size_of_the_screen(telnet_server, logs):
    from commandpilot.terminal.screen import ScreenSnapshot

    server = telnet_server("switch01# show version\r\nversion 1.0\r\nswitch01# ".encode())
    opened = open_terminal(TelnetTarget("127.0.0.1", server.port), log_settings=logs, size=(100, 30))
    try:
        assert opened.screen is not None

        def written() -> bool:
            got = opened.screen.snapshot(2.0)
            return isinstance(got, ScreenSnapshot) and got.lines[2] == "switch01#"

        assert wait_until(written)
        got = opened.screen.snapshot(2.0)
        assert isinstance(got, ScreenSnapshot)
        assert (got.columns, got.rows) == (100, 30) == opened.session.size
        assert got.lines[:3] == ("switch01# show version", "version 1.0", "switch01#")  # 機器が送った文字が写しに出る
        assert (got.cursor_row, got.cursor_column) == (2, 10) and got.in_alternate_screen is False
    finally:
        opened.close()


def test_a_session_resize_after_opening_reaches_the_invisible_screen(telnet_server, logs):
    from commandpilot.terminal.screen import ScreenSnapshot

    server = telnet_server()
    opened = open_terminal(TelnetTarget("127.0.0.1", server.port), log_settings=logs)
    try:
        assert opened.session.size == (80, 24)
        opened.session.resize(120, 40)
        got = opened.screen.snapshot(2.0)
        assert isinstance(got, ScreenSnapshot) and (got.columns, got.rows) == (120, 40)
    finally:
        opened.close()


def test_the_invisible_screen_receiver_cannot_be_registered_again_by_the_caller(telnet_server, logs):
    server = telnet_server()
    errors: list[Exception] = []

    def attach(session):
        try:
            session.add_receiver("screen_model", lambda text: None)
        except ValueError as exc:
            errors.append(exc)

    opened = open_terminal(TelnetTarget("127.0.0.1", server.port), log_settings=logs, attach=attach)
    opened.close()
    assert len(errors) == 1  # 開くときに自動でつないであるので、呼び出し元はもう一度つなげない


def test_closing_ends_the_invisible_screen_thread_and_the_last_screen_can_be_read(telnet_server, logs):
    from commandpilot.terminal.screen import ScreenSnapshot

    before = _model_threads()
    server = telnet_server(b"bye\r\n")
    opened = open_terminal(TelnetTarget("127.0.0.1", server.port), log_settings=logs)
    screen = opened.screen
    assert wait_until(lambda: isinstance(screen.snapshot(1.0), ScreenSnapshot) and screen.snapshot(1.0).lines[0] == "bye")
    assert _model_threads() - before  # 動いている
    opened.close()
    assert not screen.thread_alive
    assert not (_model_threads() - before)
    got = screen.snapshot(0)
    assert isinstance(got, ScreenSnapshot) and got.lines[0] == "bye"  # 閉じた後も最後の画面は読める
    opened.close()  # 何度呼んでもよい


def test_a_failure_while_attaching_also_closes_the_invisible_screen(telnet_server, logs):
    before = _model_threads()
    server = telnet_server()

    def attach(session):
        raise RuntimeError("受け手をつなげない")

    with pytest.raises(RuntimeError):
        open_terminal(TelnetTarget("127.0.0.1", server.port), log_settings=logs, attach=attach)
    assert wait_until(lambda: not (_model_threads() - before))
