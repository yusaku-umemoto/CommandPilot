"""画面と Python のつなぎ：登録コマンド（REQ-26）。使える一覧・場所ごとの一覧・保存と消す・送る前の確認・送る・中止。

偽のサーバー（127.0.0.1）へつなぎ、本物の送信の口・見えない画面・端末ログで動かす。値はすべて架空。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from commandpilot.gui.device_request import PARAM_DEVICE_NAME
from commandpilot.settings.devices import model
from commandpilot.settings.devices.model import Device, DeviceList, Folder
from commandpilot.settings.devices.store import load_devices, save_devices
from commandpilot.settings.registered.model import UNCHECKED_WARNING, RegisteredCommand
from commandpilot.settings.registered.store import load_commands, save_commands
from tests.gui.helpers import Rig, telnet_params, wait_for
from tests.terminal.fake_login_server import FakeLoginServer
from tests.terminal.logs.helpers import read_events

OK = "結果\r\nR1# ".encode()
RUN = {"quiet_seconds": 0.1, "poll_seconds": 0.01}


def c(name: str, body: str = "show version", **kw) -> RegisteredCommand:
    return RegisteredCommand(name=name, body=body, **kw)


@pytest.fixture
def servers():
    made: list[FakeLoginServer] = []

    def make(replies=(), greeting: bytes = b"R1# ") -> FakeLoginServer:
        server = FakeLoginServer(greeting, replies)
        made.append(server)
        return server

    yield make
    for server in made:
        server.close()


@pytest.fixture
def rig(tmp_path: Path, servers):
    made: list[Rig] = []

    def build(**options) -> Rig:
        options.setdefault("run_options", RUN)
        options.setdefault("commands_file", tmp_path / "settings" / "commands.toml")
        r = Rig(tmp_path, **options)
        made.append(r)
        return r

    yield build
    for r in made:
        r.close()


def write_devices(tmp_path: Path, port: int) -> Path:
    path = tmp_path / "settings" / "devices.json"
    core = Folder("コア", commands=(c("共通", "show core"), c("コアだけ", "show {{device}} {{host}}")))
    hq = Folder("本社", commands=(c("共通", "show hq"),), children=[core])
    tokyo = Folder("東京", children=[hq], llm_profiles=model.PERMISSION_NONE)
    save_devices(path, DeviceList(
        roots=[tokyo, Folder("大阪", commands=(c("大阪だけ"),))],
        devices=[Device("core1", "127.0.0.1", "telnet", port, None, "utf-8", None, ("東京", "本社", "コア")),
                 Device("osaka1", "127.0.0.1", "telnet", port, None, "utf-8", None, ("大阪",))]))
    return path


def connect_device(r: Rig, name: str = "core1") -> int:
    result = r.api.connect({PARAM_DEVICE_NAME: name, "columns": 80, "rows": 24})
    assert result["ok"] is True, result
    gen = result["generation"]
    assert wait_for(lambda: _prompt_ready(r, gen))
    return gen


def _prompt_ready(r: Rig, gen: int) -> bool:
    opened = r.api._opened.get(gen)
    snapshot = opened.screen.snapshot(1.0) if opened is not None and opened.screen is not None else None
    return snapshot is not None and getattr(snapshot, "cursor_left_text", "") == "R1# "


def global_file(tmp_path: Path, *items: RegisteredCommand) -> Path:
    path = tmp_path / "settings" / "commands.toml"
    save_commands(path, items)
    return path


def events_of(r: Rig, gen: int) -> list[dict]:
    opened = r.api._opened[gen]
    assert opened.log.wait_idle()
    return read_events(opened.log.events_path)


# ---- 使える一覧 ----


def test_available_commands_have_their_origin_and_the_nearest_folder_wins(rig, servers, tmp_path):
    server = servers()
    global_file(tmp_path, c("全体だけ"), c("共通", "show global"))
    r = rig(devices_file=write_devices(tmp_path, server.port))
    gen = connect_device(r)
    result = r.api.commands_available(gen)
    assert result["ok"] is True and result["device"] == "core1" and result["has_device"] is True
    shown = {(i["name"], i["origin"]) for i in result["commands"]}
    assert shown == {("全体だけ", "全体"), ("共通", "東京/本社/コア"), ("コアだけ", "東京/本社/コア")}
    assert next(i for i in result["commands"] if i["name"] == "共通")["body"] == "show core"
    hidden = {(i["origin"], i["hidden_by"]) for i in result["hidden"]}
    assert hidden == {("全体", "東京/本社/コア"), ("東京/本社", "東京/本社/コア")}
    assert all(i["is_global"] for i in result["commands"] if i["origin"] == "全体")


def test_a_sibling_folder_does_not_leak_into_the_list(rig, servers, tmp_path):
    server = servers()
    global_file(tmp_path)
    r = rig(devices_file=write_devices(tmp_path, server.port))
    gen = connect_device(r, "osaka1")
    names = {i["name"] for i in r.api.commands_available(gen)["commands"]}
    assert names == {"大阪だけ"}


def test_an_adhoc_connection_and_a_missing_session_see_only_the_global_list(rig, servers, tmp_path):
    server = servers()
    global_file(tmp_path, c("全体だけ"))
    r = rig(devices_file=write_devices(tmp_path, server.port))
    assert r.api.connect(telnet_params(server.port))["ok"]
    result = r.api.commands_available(r.gen)
    assert result["ok"] and result["has_device"] is False and [i["name"] for i in result["commands"]] == ["全体だけ"]
    assert [i["name"] for i in r.api.commands_available(0)["commands"]] == ["全体だけ"]
    assert r.api.commands_available("x")["ok"] is False


def test_an_unreadable_file_comes_back_as_a_message_not_an_exception(rig, tmp_path):
    path = tmp_path / "settings" / "commands.toml"
    path.parent.mkdir(parents=True)
    path.write_text('schema_version = "1"\n[[command]]\nname = "a"\n', encoding="utf-8")
    r = rig()
    for result in (r.api.commands_available(0), r.api.commands_places()):
        assert result["ok"] is False and result["code"] == "commands_error" and "command[0].body" in result["message"]
    r2 = rig(commands_file=None)
    assert r2.api.commands_available(0)["ok"] is False and r2.api.commands_places()["ok"] is False


# ---- 場所ごとの一覧・足す・直す・消す ----


def test_places_list_the_global_list_and_every_folder(rig, servers, tmp_path):
    server = servers()
    global_file(tmp_path, c("全体だけ"))
    r = rig(devices_file=write_devices(tmp_path, server.port))
    result = r.api.commands_places()
    assert result["ok"] is True
    places = {p["place"]: [x["name"] for x in p["commands"]] for p in result["places"]}
    assert places == {"": ["全体だけ"], "東京": [], "東京/本社": ["共通"], "東京/本社/コア": ["共通", "コアだけ"], "大阪": ["大阪だけ"]}
    assert result["places"][0]["label"] == "全体"


def test_add_update_and_remove_in_the_global_list(rig, tmp_path):
    r = rig()
    added = r.api.commands_save("", None, {"name": "版を見る", "body": "show version\nshow clock", "mode": "prompt"})
    assert added["ok"] is True and added["name"] == "版を見る"
    path = tmp_path / "settings" / "commands.toml"
    assert [x.name for x in load_commands(path)] == ["版を見る"]
    # 直す（名前も変えられる）
    assert r.api.commands_save("", "版を見る", {"name": "版", "body": "show version", "mode": "wait", "wait_seconds": 2})["ok"]
    loaded = load_commands(path)
    assert [(x.name, x.mode, x.wait_seconds) for x in loaded] == [("版", "wait", 2)]
    # 足す側の重なり・直す元の無いもの・誤りは書かない
    before = path.read_bytes()
    assert r.api.commands_save("", None, {"name": "版", "body": "x"})["code"] == "invalid_input"
    assert r.api.commands_save("", "無い", {"name": "z", "body": "x"})["ok"] is False
    assert r.api.commands_save("", None, {"name": "z", "body": "x", "mode": "wait"})["ok"] is False  # N が無い
    assert r.api.commands_save("", None, {"name": "z", "body": "  "})["ok"] is False
    assert r.api.commands_save("", None, {"name": "z", "body": "x", "foo": 1})["ok"] is False
    assert path.read_bytes() == before
    # 消す
    assert r.api.commands_remove("", "版")["ok"] is True and load_commands(path) == ()
    assert r.api.commands_remove("", "版")["ok"] is False


def test_null_fields_from_the_screen_are_ignored(rig, tmp_path):
    r = rig()
    result = r.api.commands_save("", None, {"name": "a", "body": "x", "description": "", "mode": "prompt",
                                            "prompt_timeout_seconds": None, "wait_seconds": None, "line_interval_ms": None})
    assert result["ok"] is True
    assert load_commands(tmp_path / "settings" / "commands.toml")[0].prompt_timeout_seconds is None


def test_a_folder_list_is_saved_into_devices_json_and_the_other_fields_stay(rig, servers, tmp_path):
    server = servers()
    path = write_devices(tmp_path, server.port)
    before = load_devices(path)
    r = rig(devices_file=path)
    added = r.api.commands_save("東京/本社", None, {"name": "足した", "body": "show ip route", "mode": "continuous", "line_interval_ms": 100})
    assert added["ok"] is True and added["place"] == "東京/本社"
    after = load_devices(path)
    hq = after.folder(("東京", "本社"))
    assert [x.name for x in hq.commands] == ["共通", "足した"] and hq.commands[1].line_interval_ms == 100
    # ほかのフォルダ・機器・保護された値はそのまま
    expected = before
    expected.folder(("東京", "本社")).commands = hq.commands
    assert after == expected
    assert after.roots[0].llm_profiles == model.PERMISSION_NONE
    assert json.loads(path.read_text("utf-8"))["schema_version"] == "1"
    # 直す・消す
    assert r.api.commands_save("東京/本社", "足した", {"name": "足した2", "body": "x"})["ok"]
    assert r.api.commands_remove("東京/本社", "足した2")["ok"]
    assert [x.name for x in load_devices(path).folder(("東京", "本社")).commands] == ["共通"]
    # 無いフォルダ・重なり・誤り
    assert r.api.commands_save("東京/無い", None, {"name": "a", "body": "x"})["code"] == "not_found"
    assert r.api.commands_save("東京/本社", None, {"name": "共通", "body": "x"})["ok"] is False
    assert r.api.commands_save("東京//本社", None, {"name": "a", "body": "x"})["code"] == "invalid_input"
    assert [x.name for x in load_devices(path).folder(("東京", "本社")).commands] == ["共通"]


def test_the_same_name_may_exist_in_the_global_list_and_a_folder(rig, servers, tmp_path):
    server = servers()
    r = rig(devices_file=write_devices(tmp_path, server.port))
    assert r.api.commands_save("", None, {"name": "共通", "body": "show global"})["ok"]  # フォルダにも同じ名前がある


def test_the_edit_doors_return_messages_for_bad_input(rig):
    r = rig()
    assert r.api.commands_save(1, None, {})["ok"] is False
    assert r.api.commands_save("", 5, {"name": "a", "body": "x"})["ok"] is False
    assert r.api.commands_save("", None, "x")["ok"] is False
    assert r.api.commands_remove("", 3)["ok"] is False
    assert r.api.command_prepare("x", "", "a")["ok"] is False
    assert r.api.command_send("x", "t")["ok"] is False
    assert r.api.command_stop("x", False)["ok"] is False
    assert r.api.command_prepare(99, "", "a")["code"] == "not_connected"
    assert r.api.command_send(99, "t")["code"] == "not_connected"
    assert r.api.command_stop(99, True)["code"] == "not_connected"


@pytest.mark.parametrize("data, field, message", [
    ({"name": "", "body": "show version"}, "name", "名前を入力してください"),
    ({"name": "a", "body": ""}, "body", "コマンドを入力してください"),
])
def test_an_empty_field_is_told_in_the_words_of_the_screen(rig, data, field, message):
    """欄の中の名前（command.name など）は出さない。どの欄かも返す（REQ-94 と一緒に直した W6）。"""
    got = rig().api.commands_save("", None, data)
    assert (got["ok"], got["field"], got["message"]) == (False, field, message)


# ---- 送る前の確認 ----


def test_prepare_shows_the_target_the_mode_and_the_whole_text_with_variables_replaced(rig, servers, tmp_path):
    server = servers()
    global_file(tmp_path, c("版を見る", "show version\nshow clock"))
    r = rig(devices_file=write_devices(tmp_path, server.port))
    gen = connect_device(r)
    result = r.api.command_prepare(gen, "全体", "版を見る")
    assert result["ok"] is True and result["token"]
    assert result["target"] == "core1" and "core1" in result["tab"]
    assert result["mode"] == "prompt" and result["mode_label"] == "1行ずつ送信（プロンプトの表示を待つ）" and result["lines"] == 2
    assert result["text"] == "show version\nshow clock" and result["warning"] == ""
    assert result["prompt_timeout_seconds"] == 30 and result["origin"] == "全体"
    # 変数
    replaced = r.api.command_prepare(gen, "東京/本社/コア", "コアだけ")
    assert replaced["text"] == f"show core1 127.0.0.1"
    assert server.received_lines() == []  # 確認するだけでは送らない


@pytest.mark.parametrize("mode, extra, warns", [("prompt", {}, False), ("wait", {"wait_seconds": 1}, True),
                                                 ("continuous", {"line_interval_ms": 10}, True)])
def test_only_modes_two_and_three_show_the_warning_text(rig, servers, tmp_path, mode, extra, warns):
    server = servers()
    global_file(tmp_path, c("a", "x\ny", mode=mode, **extra))
    r = rig(devices_file=write_devices(tmp_path, server.port))
    gen = connect_device(r)
    result = r.api.command_prepare(gen, "全体", "a")
    assert (result["warning"] == UNCHECKED_WARNING) is warns
    assert UNCHECKED_WARNING == "プロンプトを確認せずに送信します（確認を求めるコマンドが含まれると、次の行がその応答として入力されます）"


def test_an_unknown_variable_gives_no_token_and_nothing_is_sent(rig, servers, tmp_path):
    server = servers([OK])
    global_file(tmp_path, c("悪い", "show {{hostname}}"), c("機器名", "show {{device}}"))
    r = rig(devices_file=write_devices(tmp_path, server.port))
    gen = connect_device(r)
    bad = r.api.command_prepare(gen, "全体", "悪い")
    assert bad["ok"] is False and bad["code"] == "command_invalid" and "{{hostname}}" in bad["message"] and "token" not in bad
    assert r.api.command_send(gen, "anything")["ok"] is False
    assert r.api.command_prepare(gen, "全体", "機器名")["ok"] is True  # 機器一覧の接続なら機器名がある
    assert server.received_lines() == []


def test_the_device_variable_is_an_error_for_an_adhoc_connection_but_host_works(rig, servers, tmp_path):
    server = servers()
    global_file(tmp_path, c("機器名", "show {{device}}"), c("ホスト", "ping {{host}}"))
    r = rig()
    assert r.api.connect(telnet_params(server.port))["ok"]
    gen = r.gen
    assert r.api.command_prepare(gen, "全体", "機器名")["code"] == "command_invalid"
    assert r.api.command_prepare(gen, "全体", "ホスト")["text"] == "ping 127.0.0.1"


def test_a_command_hidden_by_a_nearer_one_cannot_be_prepared_and_a_missing_one_neither(rig, servers, tmp_path):
    server = servers()
    global_file(tmp_path, c("共通", "show global"))
    r = rig(devices_file=write_devices(tmp_path, server.port))
    gen = connect_device(r)
    hidden = r.api.command_prepare(gen, "全体", "共通")
    assert hidden["ok"] is False and hidden["code"] == "command_hidden" and "東京/本社/コア" in hidden["message"]
    assert r.api.command_prepare(gen, "東京/本社/コア", "共通")["text"] == "show core"
    assert r.api.command_prepare(gen, "全体", "無い")["code"] == "command_not_found"


# ---- 送る ----


def prepare_send(r: Rig, gen: int, origin: str, name: str) -> dict:
    prepared = r.api.command_prepare(gen, origin, name)
    assert prepared["ok"] is True, prepared
    return r.api.command_send(gen, prepared["token"])


def test_send_sends_the_shown_text_over_the_real_port_and_the_log_has_the_name(rig, servers, tmp_path):
    server = servers([OK, OK])
    global_file(tmp_path, c("版を見る", "show version\nshow clock"))
    r = rig(devices_file=write_devices(tmp_path, server.port))
    gen = connect_device(r)
    sent = prepare_send(r, gen, "全体", "版を見る")
    assert sent["ok"] is True and sent["started"] is True and sent["lines"] == 2
    assert wait_for(lambda: server.received_lines() == [b"show version", b"show clock"], 8)
    live = r.api._live[gen]
    assert wait_for(lambda: live.run is not None and live.run.finished, 8)
    assert live.run.outcome.ok
    sends = [x for x in events_of(r, gen) if x["kind"] == "send"]
    assert [(s["by"], s["text"], s["name"]) for s in sends] == [
        ("registered", "show version\r", "版を見る"), ("registered", "show clock\r", "版を見る")]
    assert wait_for(lambda: len(r.screen.of("registered")) >= 2, 8)
    assert [e["reason"] for e in r.screen.of("registered")][:2] == ["start", "done"]


def test_what_was_shown_is_what_is_sent_even_if_the_file_changes_after_the_confirmation(rig, servers, tmp_path):
    server = servers([OK])
    path = global_file(tmp_path, c("版", "show version"))
    r = rig(devices_file=write_devices(tmp_path, server.port))
    gen = connect_device(r)
    prepared = r.api.command_prepare(gen, "全体", "版")
    save_commands(path, [c("版", "reload")])  # 確認のあとで、ファイルが書き換わった
    assert r.api.command_send(gen, prepared["token"])["ok"] is True
    assert wait_for(lambda: server.received_lines() == [b"show version"], 8)
    assert b"reload" not in server.received_bytes()


def test_send_needs_the_token_and_the_token_works_once(rig, servers, tmp_path):
    server = servers([OK, OK])
    global_file(tmp_path, c("版", "show version", mode="continuous"))
    r = rig(devices_file=write_devices(tmp_path, server.port))
    gen = connect_device(r)
    token = r.api.command_prepare(gen, "全体", "版")["token"]
    assert r.api.command_send(gen, "違う札")["code"] == "command_invalid_token"
    assert server.received_lines() == []
    assert r.api.command_send(gen, token)["ok"] is True
    assert r.api.command_send(gen, token)["code"] == "command_invalid_token"  # 1回だけ
    assert wait_for(lambda: server.received_lines() == [b"show version"], 8)
    assert wait_for(lambda: not r.api._live_of(gen).running, 8)  # 送りが終わるまで待つ（終わる前の確認は断られる。並列で流すと競合した）
    # 新しい確認が、前の確認待ちを置き換える
    first = r.api.command_prepare(gen, "全体", "版")["token"]
    second = r.api.command_prepare(gen, "全体", "版")["token"]
    assert r.api.command_send(gen, first)["code"] == "command_invalid_token"
    assert r.api.command_send(gen, second)["ok"] is True


def test_nothing_is_sent_during_an_ai_turn_and_prepare_refuses(rig, servers, tmp_path):
    server = servers([OK])
    global_file(tmp_path, c("版", "show version", mode="continuous"))
    r = rig(devices_file=write_devices(tmp_path, server.port))
    gen = connect_device(r)
    token = r.api.command_prepare(gen, "全体", "版")["token"]
    session = r.session_of(gen)
    session.begin_ai_turn()  # 確認のあとで AI の番になった
    refused = r.api.command_send(gen, token)
    assert refused["ok"] is False and refused["code"] == "ai_turn"
    assert r.api.command_prepare(gen, "全体", "版")["code"] == "ai_turn"
    session.switch_to_manual()
    assert server.received_lines() == []


def test_nothing_is_sent_while_the_send_is_held(rig, servers, tmp_path):
    server = servers([OK])
    global_file(tmp_path, c("版", "show version", mode="continuous"))
    r = rig(devices_file=write_devices(tmp_path, server.port))
    gen = connect_device(r)
    token = r.api.command_prepare(gen, "全体", "版")["token"]
    hold = r.session_of(gen).hold("端末ログに書けない")
    assert r.api.command_send(gen, token)["code"] == "send_held"
    assert r.api.command_prepare(gen, "全体", "版")["code"] == "send_held"
    r.session_of(gen).release(hold)
    assert server.received_lines() == []


def test_a_second_command_is_refused_while_one_is_running_and_stop_ends_it(rig, servers, tmp_path):
    server = servers([OK, b""])  # 2行目には echo だけでプロンプトは戻さない
    global_file(tmp_path, c("遅い", "a\nb\nc", prompt_timeout_seconds=60), c("別", "x"))
    r = rig(devices_file=write_devices(tmp_path, server.port))
    gen = connect_device(r)
    assert prepare_send(r, gen, "全体", "遅い")["ok"]
    assert wait_for(lambda: len(server.received_lines()) == 2, 8)
    busy = r.api.command_prepare(gen, "全体", "別")
    assert busy["ok"] is False and busy["code"] == "command_running"
    assert r.api.command_stop(gen, False) == {"ok": True}  # 「次を送らない」
    live = r.api._live[gen]
    assert wait_for(lambda: live.run.finished, 8)
    assert live.run.outcome.status == "aborted" and server.received_lines() == [b"a", b"b"]
    assert r.api.command_prepare(gen, "全体", "別")["ok"] is True  # 終わったので、また送れる
    assert not server.received_bytes().endswith(b"\x03")  # Ctrl+C は送っていない


def test_stop_with_ctrl_c_sends_ctrl_c_too(rig, servers, tmp_path):
    server = servers([OK, b""])
    global_file(tmp_path, c("遅い", "a\nb\nc", prompt_timeout_seconds=60))
    r = rig(devices_file=write_devices(tmp_path, server.port))
    gen = connect_device(r)
    assert prepare_send(r, gen, "全体", "遅い")["ok"]
    assert wait_for(lambda: len(server.received_lines()) == 2, 8)
    assert r.api.command_stop(gen, True) == {"ok": True}
    assert wait_for(lambda: server.received_bytes().endswith(b"\x03"), 8)
    live = r.api._live[gen]
    assert wait_for(lambda: live.run.finished, 8) and live.run.outcome.status == "aborted"


def test_the_run_is_announced_to_the_screen_with_start_and_a_final_notice(rig, servers, tmp_path):
    server = servers([OK])
    global_file(tmp_path, c("版", "show version", mode="wait", wait_seconds=0.05))
    r = rig(devices_file=write_devices(tmp_path, server.port))
    gen = connect_device(r)
    assert prepare_send(r, gen, "全体", "版")["ok"]
    assert wait_for(lambda: len(r.screen.of("registered")) >= 2, 8)
    start, done = r.screen.of("registered")[:2]
    assert (start["reason"], start["running"], start["gen"]) == ("start", True, gen) and "版" in start["message"]
    assert (done["reason"], done["running"], done["level"]) == ("done", False, "info")


def test_a_failed_run_is_announced_as_a_warning(rig, servers, tmp_path):
    server = servers(["プロンプトは戻らない\r\n".encode()])
    global_file(tmp_path, c("版", "a\nb", prompt_timeout_seconds=1))
    r = rig(devices_file=write_devices(tmp_path, server.port))
    gen = connect_device(r)
    assert prepare_send(r, gen, "全体", "版")["ok"]
    assert wait_for(lambda: any(e["reason"] == "prompt_timeout" for e in r.screen.of("registered")), 8)
    last = next(e for e in r.screen.of("registered") if e["reason"] == "prompt_timeout")
    assert last["running"] is False and last["level"] == "warning" and "1行ずつ送信（指定秒数待つ）" in last["message"]
    assert server.received_lines() == [b"a"]


@pytest.mark.parametrize("fields, word", [
    ({"mode": "prompt", "prompt_timeout_seconds": "２００abc"}, "整数"),
    ({"mode": "continuous", "line_interval_ms": "２００ミリ"}, "整数"),
    ({"mode": "wait", "wait_seconds": "二秒"}, "数"),
    ({"mode": "continuous", "line_interval_ms": "1.5"}, "整数"),
])
def test_an_unreadable_number_is_refused_with_its_place_and_nothing_is_saved(rig, tmp_path, fields, word):
    """画面が数として読めない文字をそのまま渡したとき、「書かなかった」扱いで保存せず、場所つきの誤りで断る。"""
    r = rig()
    result = r.api.commands_save("", None, {"name": "a", "body": "x\ny", **fields})
    assert result["ok"] is False and result["code"] == "invalid_input"
    assert word in result["message"] and "command." not in result["message"] and "「" in result["message"]  # 画面の言葉で出す（REQ-94 W6）
    assert not (tmp_path / "settings" / "commands.toml").exists()


def test_a_number_sent_as_a_normal_number_is_saved_and_an_empty_one_means_not_written(rig, tmp_path):
    r = rig()
    assert r.api.commands_save("", None, {"name": "a", "body": "x", "mode": "continuous", "line_interval_ms": 200})["ok"]
    assert r.api.commands_save("", None, {"name": "b", "body": "x", "mode": "continuous", "line_interval_ms": None})["ok"]
    items = {x.name: x for x in load_commands(tmp_path / "settings" / "commands.toml")}
    assert items["a"].line_interval_ms == 200 and items["b"].line_interval_ms is None


@pytest.mark.parametrize("mode, extra, expected", [
    ("wait", {"wait_seconds": 2}, (2, 0, 30)),
    ("continuous", {"line_interval_ms": 200}, (None, 200, 30)),
    ("prompt", {"prompt_timeout_seconds": 90}, (None, 0, 90)),
])
def test_prepare_returns_the_numbers_the_confirm_window_shows(rig, servers, tmp_path, mode, extra, expected):
    server = servers()
    global_file(tmp_path, c("a", "x\ny", mode=mode, **extra))
    r = rig(devices_file=write_devices(tmp_path, server.port))
    gen = connect_device(r)
    result = r.api.command_prepare(gen, "全体", "a")
    assert result["mode"] == mode
    assert (result["wait_seconds"], result["line_interval_ms"], result["prompt_timeout_seconds"]) == expected
