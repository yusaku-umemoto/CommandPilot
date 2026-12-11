"""端末の使い勝手（REQ-31）の窓の口：貼り付けの確認の設定と直し・Python 側のクリップボード・切断でタブを閉じる印・
ログの一時停止／再開／切り替え・窓の大きさの知らせの設定。偽の Telnet サーバー（127.0.0.1）。値はすべて架空。"""

from __future__ import annotations

import json
import socket
import time
from pathlib import Path

import pytest

from commandpilot.settings.config import Comfort
from commandpilot.terminal.open_terminal import open_terminal
from tests.gui.helpers import Rig, telnet_params, wait_for
from tests.gui.test_bridge_autologin import ScriptServer
from tests.gui.test_bridge_devices import device, params, write_list
from tests.terminal.telnet_wait import assert_only_later_text, wait_negotiated
from tests.terminal.test_session_open import OFFERS, FakeTelnetServer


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
def rig(tmp_path: Path, telnet_server):
    made: list[Rig] = []

    def make(**options) -> Rig:
        r = Rig(tmp_path, **options)
        made.append(r)
        return r

    yield make
    for r in made:
        r.close()


def connected(r: Rig, telnet_server, **extra):
    server = telnet_server()
    result = r.api.connect(telnet_params(server.port, **extra))
    assert result["ok"] is True
    return server, result["generation"], result


def events_of(r: Rig, result: dict) -> list[dict]:
    path = r.log_directory / result["events_log"]
    return [json.loads(line) for line in path.read_text("utf-8").splitlines() if line]


def sends(records: list[dict]) -> list[tuple[str, str]]:
    return [(r["by"], r["text"]) for r in records if r["kind"] == "send"]


# ---- 貼り付けの確認は設定（既定オフ） ----


def test_by_default_a_multi_line_paste_is_sent_at_once_without_asking(rig, telnet_server):
    r = rig()
    server, gen, result = connected(r, telnet_server)
    assert Comfort().paste_confirm is False
    reply = r.api.paste(gen, "show version\nshow clock\nshow ip route")
    assert reply == {"ok": True, "confirm": False}  # 確認の札は返らない
    assert wait_for(lambda: bytes(server.received) == b"show version\rshow clock\rshow ip route")
    r.api.disconnect(gen)
    assert sends(events_of(r, result)) == [("paste", "show version\r"), ("paste", "show clock\r"), ("paste", "show ip route")]


def test_without_confirmation_the_line_and_character_delays_still_apply(rig, telnet_server):
    r = rig(paste_delays=(150, 0))
    server, gen, _ = connected(r, telnet_server)
    started = time.monotonic()
    assert r.api.paste(gen, "a\nb")["confirm"] is False
    assert wait_for(lambda: bytes(server.received) == b"a\rb")
    assert time.monotonic() - started >= 0.12  # 行ごとの待ち時間は、確認なしでも効く


def test_with_paste_confirm_on_a_multi_line_paste_asks_and_a_single_line_does_not(rig, telnet_server):
    r = rig(comfort=Comfort(paste_confirm=True))
    server, gen, _ = connected(r, telnet_server)
    one = r.api.paste(gen, "show version")
    assert one == {"ok": True, "confirm": False}
    asked = r.api.paste(gen, "a\nb\nc")
    assert asked["confirm"] is True and asked["lines"] == 3 and asked["text"] == "a\nb\nc" and asked["token"]
    time.sleep(0.1)
    assert bytes(server.received) == b"show version"  # 答えるまで、複数行は届かない


def test_the_setting_takes_effect_as_soon_as_it_is_saved_on_the_screen(rig, telnet_server):
    r = rig()
    server, gen, _ = connected(r, telnet_server)
    assert r.api.comfort_save({"paste_confirm": True})["ok"] is True
    assert r.api.paste(gen, "a\nb")["confirm"] is True  # つなぎ直さずに効く
    assert r.api.comfort_save({"paste_confirm": False})["display"]["paste_confirm"] is False
    assert r.api.paste(gen, "c\nd")["confirm"] is False


def test_an_edited_text_is_what_is_sent_and_the_annotated_log_keeps_the_edited_text_as_a_paste(rig, telnet_server):
    r = rig(comfort=Comfort(paste_confirm=True))
    server, gen, result = connected(r, telnet_server)
    asked = r.api.paste(gen, "show version\nshow clock")
    answer = r.api.paste_answer(gen, asked["token"], True, "show interfaces\nshow clock")
    assert answer == {"ok": True}
    assert wait_for(lambda: bytes(server.received) == b"show interfaces\rshow clock")  # 直した中身が送られる。元の中身は送られない
    r.api.disconnect(gen)
    pasted = [text for by, text in sends(events_of(r, result)) if by == "paste"]
    assert "".join(pasted) == "show interfaces\rshow clock"  # 注釈付きログにも、直した中身が「貼り付け」として残る
    assert all(by == "paste" for by, _ in sends(events_of(r, result)))  # 人の貼り付けとして、今までどおり


def test_an_empty_edited_text_is_refused_and_the_confirmation_stays_open(rig, telnet_server):
    r = rig(comfort=Comfort(paste_confirm=True))
    server, gen, _ = connected(r, telnet_server)
    asked = r.api.paste(gen, "a\nb")
    refused = r.api.paste_answer(gen, asked["token"], True, "")
    assert refused["ok"] is False and refused["code"] == "paste_empty"
    time.sleep(0.1)
    assert bytes(server.received) == b""  # 何も送られていない
    assert r.api.paste_answer(gen, asked["token"], True, "fixed\ntext")["ok"] is True  # 札は残っていて、もう一度答えられる
    assert wait_for(lambda: bytes(server.received) == b"fixed\rtext")


def test_an_answer_without_text_sends_the_original_and_cancel_ignores_the_text(rig, telnet_server):
    r = rig(comfort=Comfort(paste_confirm=True))
    server, gen, _ = connected(r, telnet_server)
    first = r.api.paste(gen, "x\ny")
    assert r.api.paste_answer(gen, first["token"], True)["ok"] is True  # 今までの呼び方：元の中身を送る
    assert wait_for(lambda: bytes(server.received) == b"x\ry")
    second = r.api.paste(gen, "p\nq")
    assert r.api.paste_answer(gen, second["token"], False, "edited")["ok"] is True  # やめる：送らない
    time.sleep(0.1)
    assert bytes(server.received) == b"x\ry"
    assert r.api.paste_answer(gen, second["token"], True, "again")["code"] == "paste_invalid"  # 札は1回だけ
    assert r.api.paste_answer(gen, "t", True, 5)["code"] == "invalid_input"  # type: ignore[arg-type]


# ---- Python の側のクリップボード（右クリックの貼り付け） ----


def test_the_clipboard_door_reads_in_python_and_hands_the_text_to_the_paste_flow(rig, telnet_server):
    reads: list[int] = []
    r = rig(clipboard_reader=lambda: reads.append(1) or "show version\nshow clock\n")
    server, gen, _ = connected(r, telnet_server)
    reply = r.api.paste_clipboard(gen)
    assert reply == {"ok": True, "confirm": False} and reads == [1]  # 複数行の文字が、貼り付けの流れ（確認オフ）に渡る
    assert wait_for(lambda: bytes(server.received) == b"show version\rshow clock\r")


def test_the_clipboard_text_goes_through_the_confirmation_when_it_is_on(rig, telnet_server):
    r = rig(comfort=Comfort(paste_confirm=True), clipboard_reader=lambda: "a\nb")
    server, gen, _ = connected(r, telnet_server)
    reply = r.api.paste_clipboard(gen)
    assert reply["ok"] is True and reply["confirm"] is True and reply["lines"] == 2 and reply["text"] == "a\nb"
    time.sleep(0.1)
    assert bytes(server.received) == b""


@pytest.mark.parametrize("value", [None, "", 5])
def test_an_unreadable_clipboard_is_reported_and_nothing_is_sent(rig, telnet_server, value):
    r = rig(clipboard_reader=lambda: value)
    server, gen, _ = connected(r, telnet_server)
    reply = r.api.paste_clipboard(gen)
    assert reply["ok"] is False and reply["code"] == "clipboard_unreadable" and "クリップボードを読み取れませんでした" in reply["message"]
    time.sleep(0.1)
    assert bytes(server.received) == b""


def test_a_failing_clipboard_reader_is_reported_the_same_way(rig, telnet_server):
    def broken():
        raise RuntimeError("no pasteboard")

    r = rig(clipboard_reader=broken)
    _server, gen, _ = connected(r, telnet_server)
    assert r.api.paste_clipboard(gen)["code"] == "clipboard_unreadable"


def test_the_clipboard_door_refuses_a_closed_or_bad_session(rig):
    r = rig(clipboard_reader=lambda: "x")
    assert r.api.paste_clipboard(99)["code"] == "not_connected"
    assert r.api.paste_clipboard("1")["code"] == "invalid_input"  # type: ignore[arg-type]


# ---- 切断でタブを閉じる ----


def test_the_close_tab_setting_defaults_to_on_and_is_returned_by_disconnect(rig, telnet_server):
    r = rig()
    _server, gen, _ = connected(r, telnet_server)
    assert r.api.disconnect(gen) == {"ok": True, "close_tab": True}


def test_with_the_setting_off_a_human_disconnect_does_not_close_the_tab(rig, telnet_server):
    r = rig(comfort=Comfort(close_tab_on_disconnect=False))
    _server, gen, _ = connected(r, telnet_server)
    assert r.api.disconnect(gen)["close_tab"] is False


def test_a_human_disconnect_in_the_middle_of_an_ai_turn_does_not_close_the_tab(rig, telnet_server):
    r = rig()
    _server, gen, _ = connected(r, telnet_server)
    r.session_of(gen).begin_ai_turn()
    assert wait_for(lambda: r.api._live_of(gen).ai_turn)
    assert r.api.disconnect(gen)["close_tab"] is False


def test_a_human_disconnect_closes_the_terminal_log_and_keeps_the_files(rig, telnet_server):
    r = rig()
    _server, gen, result = connected(r, telnet_server)
    assert r.api.disconnect(gen)["close_tab"] is True
    records = events_of(r, result)
    assert records[-1]["kind"] == "disconnect" and records[-1]["reason"] == "user"  # 端末ログはいつもどおり閉じて残る


def closed_events(r: Rig) -> list[dict]:
    return r.screen.of("closed")


def test_a_disconnect_from_the_machine_side_marks_the_tab_to_close_after_something_was_sent(rig, telnet_server):
    r = rig()
    server, gen, result = connected(r, telnet_server)
    r.api.send_input(gen, "exit\r")
    assert wait_for(lambda: bytes(server.received) == b"exit\r")
    server.drop()
    assert wait_for(lambda: closed_events(r))
    event = closed_events(r)[0]
    assert event["reason"] == "disconnected" and event["close_tab"] is True  # 機器の側から切られた（exit など）：閉じる印
    assert wait_for(lambda: gen not in r.api._opened)
    records = events_of(r, result)  # 端末ログは閉じて残る
    assert records[-1]["kind"] == "disconnect" and records[-1]["reason"] == "disconnected"


def test_the_tab_is_kept_when_the_machine_hangs_up_before_anything_was_sent(rig, telnet_server):
    r = rig()
    server, gen, _ = connected(r, telnet_server)  # つないだ直後に機器が断った：理由を読めるように残す
    server.drop()
    assert wait_for(lambda: closed_events(r))
    assert closed_events(r)[0]["close_tab"] is False


def test_the_tab_is_kept_when_the_setting_is_off(rig, telnet_server):
    r = rig(comfort=Comfort(close_tab_on_disconnect=False))
    server, gen, _ = connected(r, telnet_server)
    r.api.send_input(gen, "exit\r")
    assert wait_for(lambda: bytes(server.received) == b"exit\r")
    server.drop()
    assert wait_for(lambda: closed_events(r))
    assert closed_events(r)[0]["close_tab"] is False


def test_the_tab_is_kept_when_the_machine_hangs_up_in_the_middle_of_an_ai_turn(rig, telnet_server):
    r = rig()
    server, gen, _ = connected(r, telnet_server)
    r.api.send_input(gen, "x")
    assert wait_for(lambda: bytes(server.received) == b"x")
    r.session_of(gen).begin_ai_turn()
    assert wait_for(lambda: r.api._live_of(gen).ai_turn)
    server.drop()
    assert wait_for(lambda: closed_events(r))
    assert closed_events(r)[0]["close_tab"] is False  # 作業の結果と理由を見せるため
    assert r.screen.of("title")[-1]["ai_turn"] is False  # 題からは、AI の印が外れる（今までどおり）


def test_the_tab_is_kept_when_the_auto_login_has_not_finished(rig, tmp_path):
    from commandpilot.settings.credentials.book import CredentialBook

    script = ScriptServer(b"login: ")
    try:
        devices_file = write_list(tmp_path, [device("sw-login", "telnet", "127.0.0.1", script.port, credential="lab")])
        credentials_file = tmp_path / "settings" / "credentials.toml"
        CredentialBook(credentials_file, devices_file).add("lab", "admin", "password", "Fake-Pass-1")

        def slow(target, **kwargs):  # 自動ログインの見張りを、時間切れまで長くかける
            return open_terminal(target, login_options={"wait_seconds": 30, "repeat_seconds": 30, "poll_seconds": 0.05}, **kwargs)

        r = rig(devices_file=devices_file, credentials_file=credentials_file, opener=slow)
        result = r.api.connect(params("sw-login"))
        assert result["ok"] is True
        gen = result["generation"]
        r.api.send_input(gen, "\r")  # 人が何か打った（「何も送っていない」の条件には当たらない）。Enter だけなので、自動ログインは人に引き取られず続いている
        assert wait_for(lambda: b"\r" in bytes(script.received))
        script._conn.shutdown(socket.SHUT_RDWR)  # パスワードを聞かれる前に切られた：ログインがまだ終わっていない
        assert wait_for(lambda: closed_events(r))
        assert closed_events(r)[0]["close_tab"] is False
    finally:
        script.close()


# ---- 端末ログの一時停止・再開・切り替え ----


def log_states(r: Rig) -> list[str]:
    return [e["state"] for e in r.screen.of("log_state")]


def test_the_connect_result_carries_the_log_state_and_the_names(rig, telnet_server):
    r = rig()
    _server, _gen, result = connected(r, telnet_server)
    assert result["log_state"] == "recording" and result["raw_log"].endswith(".log")


def test_pause_resume_report_the_state_and_announce_it(rig, telnet_server):
    r = rig()
    server, gen, result = connected(r, telnet_server)
    paused = r.api.log_pause(gen)
    assert paused["ok"] is True and paused["log"]["state"] == "paused"
    assert paused["log"]["directory"] == str(r.log_directory)
    assert wait_for(lambda: "paused" in log_states(r))  # 画面へ「ログの状態」の知らせ
    resumed = r.api.log_resume(gen)
    assert resumed["log"]["state"] == "recording"
    assert wait_for(lambda: log_states(r)[-1] == "recording")
    r.api.disconnect(gen)
    kinds = [rec["kind"] for rec in events_of(r, result)]
    assert "log_paused" in kinds  # 止めていた時間が注釈付きログに残る


def test_the_ai_is_stopped_while_paused_but_a_human_still_types(rig, telnet_server):
    r = rig()
    server, gen, _ = connected(r, telnet_server)
    r.api.log_pause(gen)
    session = r.session_of(gen)
    assert session.is_ai_held is True
    r.api.send_input(gen, "ls\r")
    r.api.paste(gen, "pwd")
    assert wait_for(lambda: bytes(server.received) == b"ls\rpwd")  # 人のキー入力・貼り付けは送られる
    r.api.log_resume(gen)
    assert session.is_ai_held is False


def test_the_switch_defaults_are_a_time_device_method_name_and_the_current_place_only_while_paused(rig, telnet_server):
    r = rig()
    _server, gen, _ = connected(r, telnet_server)
    refused = r.api.log_switch_defaults(gen)
    assert refused["ok"] is False and refused["code"] == "log_not_paused"
    r.api.log_pause(gen)
    defaults = r.api.log_switch_defaults(gen)
    import re

    assert re.fullmatch(r"\d{8}-\d{6}_127\.0\.0\.1_telnet", defaults["name"]), defaults["name"]
    assert defaults["directory"] == str(r.log_directory) and "secret_notice" not in defaults  # REQ-85 件22


def test_the_switch_window_suggests_the_log_folder_saved_after_connecting(rig, telnet_server, tmp_path):
    """接続した後に設定で保存先を変えたら、切り替えの窓の初めの置き場所は、変えた先（2026-12-08：接続したときの置き場所のままだった）。"""
    r = rig()
    _server, gen, _ = connected(r, telnet_server)
    moved = tmp_path / "moved-logs"
    assert r.api.comfort_extra_save({"terminal_log_dir": str(moved)})["ok"] is True
    r.api.log_pause(gen)
    assert r.api.log_switch_defaults(gen)["directory"] == str(moved)


def test_switching_while_recording_is_refused(rig, telnet_server):
    r = rig()
    _server, gen, _ = connected(r, telnet_server)
    refused = r.api.log_switch(gen, "x", str(r.log_directory))
    assert refused["ok"] is False and "一時停止" in refused["message"]


def test_switching_continues_in_new_files_in_the_chosen_place(rig, telnet_server, tmp_path):
    other = tmp_path / "elsewhere"
    r = rig(folder_chooser=lambda start: str(other))
    server, gen, result = connected(r, telnet_server)
    r.api.send_input(gen, "one\r")
    assert wait_for(lambda: bytes(server.received) == b"one\r")
    r.api.log_pause(gen)
    assert r.api.log_choose_folder(gen)["directory"] == str(other)  # 保存先は［参照］で選んだ場所だけ受ける
    switched = r.api.log_switch(gen, "after switch", str(other))
    assert switched["ok"] is True
    assert switched["log"]["state"] == "recording" and switched["log"]["raw_log"] == "after_switch.log"
    assert switched["log"]["events_log"] == "after_switch.events.jsonl" and switched["log"]["directory"] == str(other)
    r.api.send_input(gen, "two\r")
    assert wait_for(lambda: bytes(server.received) == b"one\rtwo\r")
    assert wait_for(lambda: log_states(r) and log_states(r)[-1] == "recording")  # 切り替えた知らせ（ファイル名つき）
    assert r.screen.of("log_state")[-1]["raw_log"] == "after_switch.log"
    r.api.disconnect(gen)
    old = events_of(r, result)  # 古いファイルは閉じて残り、最後の行が切り替えの印
    assert [rec["kind"] for rec in old][-2:] == ["send", "log_switched"] and old[-1]["raw_log"] == "after_switch.log"
    new = [json.loads(line) for line in (other / "after_switch.events.jsonl").read_text("utf-8").splitlines()]
    assert new[0]["kind"] == "connect" and new[0]["continued_from"] == result["raw_log"]
    assert ("human", "two\r") in sends(new) and ("human", "one\r") not in sends(new)
    assert new[-1]["kind"] == "disconnect"


@pytest.mark.parametrize(("start", "now"), [(True, False), (False, True)])
def test_a_switched_file_uses_the_timestamp_setting_saved_after_connecting(rig, telnet_server, tmp_path, start, now):
    """接続した後に設定の「行の頭に時刻を付ける」を変えて保存し、ログファイルを切り替えると、新しいファイルは今の設定で書く（2026-12-08）。"""
    place = tmp_path / "switched"
    r = rig(folder_chooser=lambda start: str(place))
    assert r.api.comfort_extra_save({"terminal_log_timestamp": start})["ok"] is True
    server = telnet_server(b"hello-after-switch\r\n", hold_greeting=True)
    result = r.api.connect(telnet_params(server.port))
    assert result["ok"] is True
    gen = result["generation"]
    assert r.api.comfort_extra_save({"terminal_log_timestamp": now})["ok"] is True
    r.api.log_pause(gen)
    r.api.log_choose_folder(gen)
    assert r.api.log_switch(gen, "now", str(place))["ok"] is True
    server.release()
    raw = place / "now.log"
    assert wait_for(lambda: raw.exists() and b"hello-after-switch" in raw.read_bytes())
    line = next(item for item in raw.read_bytes().splitlines() if b"hello-after-switch" in item)
    assert line.startswith(b"[") is now


def test_the_same_name_is_numbered_and_a_bad_name_or_a_relative_place_is_refused(rig, telnet_server, tmp_path):
    place = tmp_path / "p"
    r = rig(folder_chooser=lambda start: str(place))
    _server, gen, _ = connected(r, telnet_server)
    r.api.log_pause(gen)
    r.api.log_choose_folder(gen)
    assert r.api.log_switch(gen, "dup", str(place))["log"]["raw_log"] == "dup.log"
    r.api.log_pause(gen)
    assert r.api.log_switch(gen, "dup", str(place))["log"]["raw_log"] == "dup_2.log"
    r.api.log_pause(gen)
    bad = r.api.log_switch(gen, "CON", str(place))
    assert bad["ok"] is False and bad["code"] == "log_switch_failed"
    assert r.api.log_switch(gen, "ok", "relative/place")["code"] == "invalid_input"  # 置き場所は絶対パスだけ
    assert r.api.log_switch(gen, 5, str(place))["code"] == "invalid_input"  # type: ignore[arg-type]
    assert r.api.log_pause(gen)["log"]["state"] == "paused"  # 断られても、止めたまま
    assert r.api.log_switch(gen, "fine", "")["log"]["directory"] == str(place)  # 置き場所を空にすると、今の置き場所


def test_the_log_doors_refuse_an_unknown_session(rig):
    r = rig()
    for call in (lambda: r.api.log_pause(7), lambda: r.api.log_resume(7), lambda: r.api.log_switch_defaults(7),
                 lambda: r.api.log_switch(7, "x", "/tmp"), lambda: r.api.log_choose_folder(7)):
        assert call()["code"] == "not_connected"
    assert r.api.log_pause("1")["code"] == "invalid_input"  # type: ignore[arg-type]


def test_choose_folder_uses_the_window_dialog_function_passed_from_launch(rig, telnet_server):
    asked: list[str] = []
    r = rig(folder_chooser=lambda start: asked.append(start) or "/chosen/place")
    _server, gen, _ = connected(r, telnet_server)
    assert r.api.log_choose_folder(gen) == {"ok": True, "directory": "/chosen/place"}
    assert asked == [str(r.log_directory)]  # 今の置き場所から始める
    cancelled = rig(folder_chooser=lambda start: None)
    _s, gen2, _ = connected(cancelled, telnet_server)
    assert cancelled.api.log_choose_folder(gen2) == {"ok": True, "directory": None}
    without = rig()
    _s, gen3, _ = connected(without, telnet_server)
    assert without.api.log_choose_folder(gen3)["code"] == "not_supported"


def test_open_log_folder_opens_the_folder_of_that_tab_after_a_switch(rig, telnet_server, tmp_path):
    r = rig(folder_chooser=lambda start: str(tmp_path / "moved"))
    _server, gen, _ = connected(r, telnet_server)
    assert r.api.open_log_folder(gen)["ok"] is True and r.opened_folders[-1] == r.log_directory
    r.api.log_pause(gen)
    r.api.log_choose_folder(gen)
    r.api.log_switch(gen, "moved", str(tmp_path / "moved"))
    assert r.api.open_log_folder(gen)["ok"] is True and r.opened_folders[-1] == tmp_path / "moved"  # 切り替えた後は新しい置き場所
    assert r.api.open_log_folder()["ok"] is True and r.opened_folders[-1] == r.log_directory  # 引数なしは、今までどおり設定の置き場所


def test_a_write_failure_and_recovery_are_announced_as_log_states(rig, telnet_server):
    from commandpilot.terminal.sendport import KIND_TERMINAL_LOG, LOG_RECOVERED, LOG_WRITE_FAILED, TerminalEvent

    r = rig()
    _server, gen, _ = connected(r, telnet_server)
    r.session_of(gen).emit_event(TerminalEvent(KIND_TERMINAL_LOG, LOG_WRITE_FAILED, "書けない"))
    assert wait_for(lambda: r.screen.of("log_state"))
    assert wait_for(lambda: r.screen.of("log_state")[-1]["gen"] == gen)
    r.session_of(gen).emit_event(TerminalEvent(KIND_TERMINAL_LOG, LOG_RECOVERED, "書ける"))
    assert wait_for(lambda: len(r.screen.of("log_state")) == 2)


# ---- 窓の大きさを知らせない設定 ----


def spying_opener(seen: list):
    def opener(target, **kwargs):
        seen.append(kwargs.get("notify_resize"))
        return open_terminal(target, **kwargs)

    return opener


def test_a_direct_connection_follows_the_global_setting(rig, telnet_server):
    seen: list = []
    r = rig(opener=spying_opener(seen))
    connected(r, telnet_server)
    off = rig(comfort=Comfort(resize_notice_after_connect=False), opener=spying_opener(seen))
    connected(off, telnet_server)
    assert seen == [True, False]  # その場で打つ接続は、全体の設定


@pytest.mark.parametrize("global_on, column, expected", [
    (True, None, True), (False, None, False),   # 機器の列が空なら、全体の設定に従う
    (True, True, False), (False, True, False),  # 知らせない
    (True, False, True), (False, False, True),  # 知らせる
])
def test_a_device_column_overrides_the_global_setting_only_when_it_is_not_empty(rig, telnet_server, tmp_path, global_on, column, expected):
    server = telnet_server()
    path = write_list(tmp_path, [device("sw", "telnet", "127.0.0.1", server.port, no_resize_notice=column)])
    seen: list = []
    r = rig(devices_file=path, comfort=Comfort(resize_notice_after_connect=global_on), opener=spying_opener(seen))
    assert r.api.connect(params("sw"))["ok"] is True
    assert seen == [expected]


def test_saving_the_global_setting_reaches_open_tabs_that_follow_it_but_not_ones_with_a_device_column(rig, telnet_server, tmp_path):
    """「すべての接続に適用される設定」：保存すると、全体の設定に従う開いているタブにも、次の窓の大きさの変更から効く（2026-12-08：つなぎ直すまで古いままだった）。
    機器の列で決めた接続は、その列のまま。"""
    fixed_server = telnet_server()
    path = write_list(tmp_path, [device("fixed", "telnet", "127.0.0.1", fixed_server.port, no_resize_notice=False)])
    r = rig(devices_file=path, comfort=Comfort(resize_notice_after_connect=True))
    _server, follow, _ = connected(r, telnet_server)  # その場で打つ接続：全体の設定に従う
    fixed = r.api.connect(params("fixed"))["generation"]  # 機器の列：知らせる
    assert r.session_of(follow).notify_resize is True and r.session_of(fixed).notify_resize is True
    assert r.api.comfort_extra_save({"resize_notice_after_connect": False})["ok"] is True
    assert r.session_of(follow).notify_resize is False and r.session_of(fixed).notify_resize is True
    assert r.api.comfort_extra_save({"resize_notice_after_connect": True})["ok"] is True
    assert r.session_of(follow).notify_resize is True


def test_a_device_that_asks_not_to_be_told_gets_the_first_naws_but_not_a_later_one(rig, telnet_server, tmp_path):
    server = telnet_server(OFFERS + b"login: ")
    path = write_list(tmp_path, [device("cisco", "telnet", "127.0.0.1", server.port, no_resize_notice=True)])
    r = rig(devices_file=path)
    gen = r.api.connect(params("cisco"))["generation"]  # 100×30
    before = wait_negotiated(server, 100, 30, wait_for)  # 交渉の返事が全部届いてから（最初の NAWS を含む）
    assert r.api.resize(gen, 132, 43) == {"ok": True}
    r.api.send_input(gen, "x")
    assert_only_later_text(server, before, b"x", wait_for)  # 増えた分に NAWS が無く、最後に送った x が届く
    assert r.session_of(gen).size == (132, 43)  # 見えない画面の大きさは、窓に合わせる
    assert r.api._opened[gen].screen.size == (132, 43)


def test_the_new_settings_are_in_the_views_the_screen_gets(rig):
    r = rig(comfort=Comfort(paste_confirm=True, close_tab_on_disconnect=False, resize_notice_after_connect=False))
    info = r.api.app_info()
    assert info["display"]["paste_confirm"] is True
    assert info["comfort_extra"]["close_tab_on_disconnect"] is False and info["comfort_extra"]["resize_notice_after_connect"] is False
    saved = r.api.comfort_extra_save({"close_tab_on_disconnect": True, "resize_notice_after_connect": True})
    assert saved["comfort_extra"]["close_tab_on_disconnect"] is True and saved["comfort_extra"]["resize_notice_after_connect"] is True
    assert r.api.comfort_extra_save({"paste_confirm": True})["ok"] is False  # 接続の保存の口では、表示とキーの欄は書けない
