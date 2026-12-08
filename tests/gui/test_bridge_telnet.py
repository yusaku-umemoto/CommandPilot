"""画面と Python のつなぎ：偽の Telnet サーバー（127.0.0.1）へつなぐ（REQ-19）。画面は開かず、偽の「画面への知らせ」で集める。"""

from __future__ import annotations

from pathlib import Path

import pytest

from commandpilot.gui.bridge import PUBLIC_NAMES, Api
from commandpilot.gui.notifier import ScreenNotifier
from commandpilot.terminal.open_terminal import LogSettings
from tests.gui.helpers import Rig, telnet_params, wait_for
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
def rig(tmp_path: Path, telnet_server):  # telnet_server に依存させ、窓の側を先に閉じる（偽のサーバーの後始末が待たない）
    made: list[Rig] = []

    def make(**options) -> Rig:
        r = Rig(tmp_path, **options)
        made.append(r)
        return r

    yield make
    for r in made:
        r.close()


def test_connect_creates_two_log_files_and_returns_their_names(rig, telnet_server):
    r = rig()
    server = telnet_server(b"login: ")
    result = r.api.connect(telnet_params(server.port))
    assert result["ok"] is True and result["kind"] == "telnet" and result["generation"] >= 1
    assert result["label"] == f"127.0.0.1:{server.port}"
    created = sorted(p.name for p in r.log_directory.iterdir())
    assert len(created) == 2
    assert result["raw_log"] in created and result["events_log"] in created
    assert result["raw_log"].endswith(".log") and result["events_log"].endswith(".events.jsonl")


def test_typed_text_reaches_the_server(rig, telnet_server):
    r = rig()
    server = telnet_server()
    assert r.api.connect(telnet_params(server.port))["ok"]
    assert r.api.send_input(r.gen, "show version\r") == {"ok": True}
    assert wait_for(lambda: bytes(server.received) == b"show version\r")


def test_enter_and_encoding_choices_are_used(rig, telnet_server):
    r = rig()
    server = telnet_server()
    assert r.api.connect(telnet_params(server.port, encoding="shift_jis", enter="CRLF"))["ok"]
    r.api.send_input(r.gen, "確認\r")
    assert wait_for(lambda: bytes(server.received) == "確認".encode("cp932") + b"\r\n")


def test_received_text_arrives_as_one_joined_notice_with_count_and_generation(rig, telnet_server):
    r = rig()
    server = telnet_server("こんにちは\r\nswitch01# 😀".encode(), hold_greeting=True)
    result = r.api.connect(telnet_params(server.port))
    server.release()
    text = "こんにちは\r\nswitch01# 😀"
    assert wait_for(lambda: r.screen.output_text() == text), r.screen.output_text()
    outputs = r.screen.of("output")
    assert all(e["gen"] == result["generation"] for e in outputs)
    assert sum(e["chars"] for e in outputs) == len(text)  # Python の文字の数（絵文字は1）


def test_display_done_lowers_the_undrawn_count(rig, telnet_server):
    r = rig()
    server = telnet_server(b"x" * 1000, hold_greeting=True)
    result = r.api.connect(telnet_params(server.port))
    server.release()
    assert wait_for(lambda: r.session.undrawn == 1000)
    assert r.api.display_done(400, result["generation"]) == {"ok": True}
    assert r.session.undrawn == 600
    r.api.display_done(600, result["generation"])
    assert r.session.undrawn == 0


def test_a_count_with_an_old_generation_is_ignored(rig, telnet_server):
    r = rig()
    server = telnet_server(b"y" * 100, hold_greeting=True)
    result = r.api.connect(telnet_params(server.port))
    server.release()
    assert wait_for(lambda: r.session.undrawn == 100)
    r.api.display_done(100, result["generation"] - 1)
    r.api.display_done(100, result["generation"] + 1)
    assert r.session.undrawn == 100  # 古い・先の通し番号の数は混ざらない


def test_display_done_validates_its_arguments(rig):
    r = rig()
    assert r.api.display_done("5", 1)["ok"] is False  # type: ignore[arg-type]
    assert r.api.display_done(5, 1) == {"ok": True}  # 接続していなくても失敗にしない


def test_typing_during_the_ai_turn_is_dropped_and_the_band_says_so(rig, telnet_server):
    r = rig()
    server = telnet_server()
    assert r.api.connect(telnet_params(server.port))["ok"]
    r.session.begin_ai_turn()
    r.api.send_input(r.gen, "ls\r")
    assert wait_for(lambda: r.screen.of("notice"))
    notice = r.screen.of("notice")[0]
    assert notice["code"] == "input_dropped" and "AI が操作中なので、キー入力は送っていません" in notice["message"]
    assert notice["level"] == "warning"
    assert bytes(server.received) == b""


def test_characters_the_encoding_cannot_hold_are_reported(rig, telnet_server):
    r = rig()
    server = telnet_server()
    assert r.api.connect(telnet_params(server.port, encoding="shift_jis"))["ok"]
    r.api.send_input(r.gen, "😀")
    assert wait_for(lambda: any(n["code"] == "input_dropped" for n in r.screen.of("notice")))


def test_the_server_closing_sends_closed_after_the_last_output_and_resets_the_state(rig, telnet_server):
    r = rig()
    server = telnet_server(b"bye", hold_greeting=True)
    assert r.api.connect(telnet_params(server.port))["ok"]
    server.release()
    assert wait_for(lambda: r.screen.output_text() == "bye")
    server.drop()
    assert wait_for(lambda: r.screen.of("closed"))
    closed = r.screen.of("closed")[0]
    assert closed["reason"] == "disconnected" and closed["message"]
    types = [e["type"] for e in r.screen.events]
    assert types.index("output") < types.index("closed")
    assert wait_for(lambda: not r.api._opened)  # 状態が戻る
    assert r.api.send_input(1, "x")["code"] == "not_connected"


def test_disconnect_closes_and_the_server_sees_the_end(rig, telnet_server):
    r = rig()
    server = telnet_server()
    result = r.api.connect(telnet_params(server.port))
    assert result["ok"]
    gen = result["generation"]
    assert r.api.disconnect(gen) == {"ok": True, "close_tab": True}
    assert server.eof.wait(5)
    assert wait_for(lambda: any(e["reason"] == "user" and e["gen"] == gen for e in r.screen.of("closed")))
    assert r.api.disconnect(gen) == {"ok": True, "close_tab": True}  # 何度でも
    assert r.api.disconnect(gen + 100) == {"ok": True, "close_tab": True}  # 開いていない番号でも失敗にしない


def test_a_second_connection_is_a_separate_session_with_a_new_number(rig, telnet_server):
    """REQ-20：接続は同時に何本でも開ける（REQ-19 の「すでに接続しています」の断りはやめた）。2本目は別の番号になる。"""
    r = rig()
    first, second = telnet_server(), telnet_server()
    one = r.api.connect(telnet_params(first.port))
    two = r.api.connect(telnet_params(second.port))
    assert one["ok"] and two["ok"] and two["generation"] > one["generation"]
    assert sorted(r.api._opened) == [one["generation"], two["generation"]]
    r.api.disconnect(one["generation"])
    assert list(r.api._opened) == [two["generation"]]
    three = r.api.connect(telnet_params(first.port))
    assert three["ok"] and three["generation"] > two["generation"]  # 通し番号は増える


def test_resize_is_passed_to_the_session(rig, telnet_server):
    r = rig()
    server = telnet_server()
    assert r.api.connect(telnet_params(server.port))["ok"]
    assert r.api.resize(r.gen, 132, 43) == {"ok": True}
    assert r.session.size == (132, 43)
    assert r.api.resize(r.gen, 0, 5)["code"] == "invalid_input"
    assert r.api.disconnect(r.gen)["ok"]
    assert r.api.resize(1, 10, 10) == {"ok": True}  # つないでいなくても失敗にしない


def test_the_window_size_given_at_connect_is_used_for_the_session(rig, telnet_server):
    r = rig()
    server = telnet_server()
    assert r.api.connect(telnet_params(server.port, columns=100, rows=30))["ok"]
    assert r.session.size == (100, 30)


def test_invalid_input_and_failures_come_back_as_messages(rig):
    r = rig()
    result = r.api.connect({"kind": "telnet"})
    assert result["ok"] is False and result["code"] == "invalid_input" and "ホスト" in result["message"]
    from tests.terminal.test_session_open import free_port

    result = r.api.connect(telnet_params(free_port()))
    assert result["ok"] is False and result["code"] == "unreachable" and result["message"]
    assert not r.log_directory.exists() or list(r.log_directory.iterdir()) == []
    assert r.api.connect(telnet_params(free_port()))["code"] == "unreachable"  # 失敗の後でもまたつなげる


def test_send_input_rejects_non_text(rig, telnet_server):
    r = rig()
    server = telnet_server()
    assert r.api.connect(telnet_params(server.port))["ok"]
    assert r.api.send_input(r.gen, 123)["code"] == "invalid_input"  # type: ignore[arg-type]


def test_a_lone_ctrl_c_reaches_the_server_through_the_priority_path(rig, telnet_server):
    # ふだんの列の残りを捨てる動きは、送信の口のテスト（tests/terminal/test_sendport.py）で確かめている
    r = rig()
    server = telnet_server()
    assert r.api.connect(telnet_params(server.port))["ok"]
    r.api.send_input(r.gen, "\x03")
    assert wait_for(lambda: bytes(server.received) == b"\x03")


def test_app_info_has_the_log_directory_and_no_secret_notice(rig):
    r = rig()
    info = r.api.app_info()
    assert info["ok"] and "secret_notice" not in info and info["can_connect"] is True  # REQ-85 件22：秘密の注意の文は渡さない
    assert info["log_directory"] == str(r.log_directory) and info["config_error"] == ""


def test_a_broken_config_blocks_connecting_but_the_info_still_works(rig):
    r = rig(config_error="/x/config.toml: TOML として読めません")
    info = r.api.app_info()
    assert info["can_connect"] is False and "config.toml" in info["config_error"]
    result = r.api.connect({"kind": "telnet", "host": "127.0.0.1"})
    assert result["ok"] is False and result["code"] == "config_error" and "config.toml" in result["message"]


def test_open_log_folder_uses_the_folder_opener_and_reports_failure(rig):
    r = rig()
    assert r.api.open_log_folder() == {"ok": True}
    assert r.opened_folders == [r.log_directory]

    def broken(path: Path) -> None:
        raise OSError(2, "No such file")

    r2 = rig(folder_opener=broken)
    result = r2.api.open_log_folder()
    assert result["ok"] is False and result["code"] == "open_folder_failed" and str(r2.log_directory) in result["message"]


def test_only_the_decided_names_are_public():
    """pywebview は `_` で始まらない名前を画面に出す。公開は決めた49だけ（REQ-31 でクリップボードの貼り付けとログの一時停止・再開・切り替えの6つを足した。REQ-30 でフォルダを移す口と使い勝手の保存の2つを足した。REQ-28 で機器一覧の編集の7つを足した。REQ-27 でキーの判断と表示とキーの保存の2つを足した。REQ-26 で登録コマンドの7つを足した。REQ-23 で資格情報の5つと特権のパスワードの答えを足し、REQ-25 で受け入れ直し・設定の窓・フォルダの設定・変更の計画と実行の5つを足した）。"""
    public = sorted(name for name in dir(Api) if not name.startswith("_"))
    assert public == sorted(PUBLIC_NAMES) and len(PUBLIC_NAMES) == 137
    api = Api(known_hosts=Path("k"), log_settings=LogSettings(Path("l")), notifier=ScreenNotifier(lambda s: None))
    assert [name for name in vars(api) if not name.startswith("_")] == []  # 中の値も `_` で始まる


def test_a_log_write_failure_is_shown_with_the_reason_and_recovery_clears_it(rig, telnet_server, tmp_path):
    """端末ログに書けない知らせは書き手が作った文のまま帯へ。書けるようになったら名前が差し替わる。"""
    r = rig()
    server = telnet_server()
    assert r.api.connect(telnet_params(server.port))["ok"]
    from commandpilot.terminal.sendport import LOG_RECOVERED, LOG_WRITE_FAILED, KIND_TERMINAL_LOG, TerminalEvent

    r.session.emit_event(TerminalEvent(KIND_TERMINAL_LOG, LOG_WRITE_FAILED, "端末ログに書けません（ディスクが満杯）。空きを作ってください"))
    assert wait_for(lambda: any(n["code"] == "log_write_failed" for n in r.screen.of("notice")))
    failed = [n for n in r.screen.of("notice") if n["code"] == "log_write_failed"][0]
    assert failed["level"] == "error" and "ディスクが満杯" in failed["message"] and "空きを作って" in failed["message"]
    r.session.emit_event(TerminalEvent(KIND_TERMINAL_LOG, LOG_RECOVERED, "書けるようになった"))
    assert wait_for(lambda: r.screen.of("log_recovered"))
    recovered = r.screen.of("log_recovered")[0]
    assert recovered["raw_log"].endswith(".log") and recovered["events_log"].endswith(".events.jsonl")
