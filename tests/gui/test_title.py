"""タイトルの形と承認必須を無効の表示（REQ-20）：`<名前> - <方式>`・AI の番の間だけ ` [AI 実行中]`・承認必須を無効の項目。値はすべて架空。"""

from __future__ import annotations

from pathlib import Path

import pytest

from commandpilot.gui import title
from commandpilot.gui.title import APP_TITLE, make_title, window_title
from commandpilot.settings.devices.model import Device, DeviceList, Folder
from commandpilot.settings.devices.store import save_devices
from commandpilot.terminal.sendport import KIND_AI_TURN, TerminalEvent
from tests.gui.helpers import Rig, confirm_file_values, telnet_params, wait_for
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
def rig(tmp_path: Path, telnet_server):
    made: list[Rig] = []

    def make(**options) -> Rig:
        r = Rig(tmp_path, **options)
        made.append(r)
        return r

    yield make
    for r in made:
        r.close()


# ---- 題の文 ----


@pytest.mark.parametrize("name, kind, expected", [
    ("core-sw1", "ssh", "core-sw1 - SSH"),
    ("old-sw", "telnet", "old-sw - Telnet"),
    ("console1", "serial", "console1 - シリアル"),
    ("COM3", "serial", "シリアル"),  # その場で打ったシリアルの接続は「シリアル」だけ（2026-11-20）
    ("usb:0403:6001:A50285BI", "serial", "シリアル"),
    ("/dev/cu.usbserial-1110", "serial", "シリアル"),
    ("192.0.2.10", "ssh", "192.0.2.10 - SSH"),
    ("コア SW 1", "ssh", "コア SW 1 - SSH"),
])
def test_the_title_is_name_dash_method(name, kind, expected):
    assert make_title(name, kind) == expected


def test_the_ai_mark_is_added_only_while_it_is_the_ai_turn():
    assert make_title("web01", "ssh", ai_turn=True) == "web01 - SSH [AI 実行中]"
    assert make_title("web01", "ssh", ai_turn=False) == "web01 - SSH"
    assert title.AI_MARK == " [AI 実行中]"


def test_the_must_approve_off_items_are_added_after_the_ai_mark():
    assert make_title("web01", "ssh", approve_off=("危険",)) == "web01 - SSH [承認必須を無効：危険]"
    assert make_title("web01", "telnet", approve_off=("外への送信", "危険")) == "web01 - Telnet [承認必須を無効：外への送信・危険]"
    assert make_title("web01", "ssh", ai_turn=True, approve_off=("危険",)) == "web01 - SSH [AI 実行中] [承認必須を無効：危険]"
    assert title.approve_off_text(()) == "" and title.approve_off_text(("危険",)) == "承認必須を無効：危険"


def test_the_lowered_setting_marks_follow_the_fixed_order_and_each_has_its_own_brackets():
    """REQ-25：承認モード：自動・承認必須を無効：…・ホストキー自動受け入れ：オン・ホストキーを自動で受け入れ済み の順に、それぞれ [ ] で足す。LLM の許可と接続先確認モードのオフは出さない。"""
    marks = title.lowered_marks(stage_auto=True, approve_off=("危険",), auto_accept=True, auto_accepted=True)
    assert marks == ("承認モード：自動", "承認必須を無効：危険", "ホストキー自動受け入れ：オン", "ホストキーを自動で受け入れ済み")
    assert make_title("web01", "ssh", marks=marks) == (
        "web01 - SSH [承認モード：自動] [承認必須を無効：危険] [ホストキー自動受け入れ：オン] [ホストキーを自動で受け入れ済み]")
    assert make_title("web01", "ssh", ai_turn=True, marks=("ホストキー自動受け入れ：オン",)) == "web01 - SSH [AI 実行中] [ホストキー自動受け入れ：オン]"
    assert title.lowered_marks() == () and make_title("web01", "ssh", marks=()) == "web01 - SSH"
    assert title.lowered_text(marks) == "承認モード：自動　承認必須を無効：危険　ホストキー自動受け入れ：オン　ホストキーを自動で受け入れ済み" and title.lowered_text(()) == ""
    assert title.lowered_marks(auto_accepted=True) == ("ホストキーを自動で受け入れ済み",)
    assert title.AUTO_ACCEPT_MARK == "ホストキー自動受け入れ：オン" and title.AUTO_ACCEPTED_MARK == "ホストキーを自動で受け入れ済み" and title.STAGE_AUTO_MARK == "承認モード：自動"


def test_control_characters_are_removed_from_the_marks():
    assert make_title("web01", "ssh", marks=("鍵\x1b[2Jの\n自動許可",)) == "web01 - SSH [鍵[2Jの自動許可]"
    assert title.lowered_text(("a\nb", "c\x07")) == "ab　c"


def test_control_characters_are_removed_from_the_name_and_the_window_title():
    assert make_title("a\nb\x1b[31mc", "ssh") == "ab[31mc - SSH"
    assert window_title("web01 - SSH\r\n[AI 実行中]\x07") == "web01 - SSH[AI 実行中]"
    assert window_title("a b c\x85") == "a bc"


@pytest.mark.parametrize("value", [None, "", "  ", "\n\x1b", 5, ["x"]])
def test_the_window_title_falls_back_to_the_app_name(value):
    assert window_title(value) == APP_TITLE == "CommandPilot"


# ---- 接続の返り値と知らせ ----


def test_the_connect_result_has_the_host_as_the_name_for_an_ad_hoc_connection(rig, telnet_server):
    r = rig()
    server = telnet_server()
    result = r.api.connect(telnet_params(server.port))
    assert result["title"] == "127.0.0.1 - Telnet" and result["approve_off"] == ""


def test_the_ai_mark_follows_the_ai_turn_events_and_only_changes_are_sent(rig, telnet_server):
    r = rig()
    server = telnet_server()
    result = r.api.connect(telnet_params(server.port))
    gen = result["generation"]
    session = r.session_of(gen)
    token = session.begin_ai_turn()
    assert wait_for(lambda: r.screen.of("title"))
    first = r.screen.of("title")[0]
    assert first == {"type": "title", "gen": gen, "title": "127.0.0.1 - Telnet [AI 実行中]", "ai_turn": True}
    session.emit_event(TerminalEvent(KIND_AI_TURN, "begin", "again"))  # すでに AI の番：知らせない
    assert session.end_ai_turn(token)
    assert wait_for(lambda: len(r.screen.of("title")) == 2)
    assert r.screen.of("title")[1]["title"] == "127.0.0.1 - Telnet" and r.screen.of("title")[1]["ai_turn"] is False
    session.begin_ai_turn()
    assert wait_for(lambda: len(r.screen.of("title")) == 3)
    assert session.switch_to_manual()  # 手動に切り替えても外れる
    assert wait_for(lambda: len(r.screen.of("title")) == 4)
    assert r.screen.of("title")[3]["title"] == "127.0.0.1 - Telnet"
    assert len(r.screen.of("title")) == 4  # 余計な知らせは無い


def test_the_mark_is_per_session(rig, telnet_server):
    r = rig()
    one, two = telnet_server(), telnet_server()
    a = r.api.connect(telnet_params(one.port))["generation"]
    b = r.api.connect(telnet_params(two.port))["generation"]
    r.session_of(a).begin_ai_turn()
    assert wait_for(lambda: r.screen.of("title"))
    assert [e["gen"] for e in r.screen.of("title")] == [a]  # もう一方のタブの題は変わらない
    assert b not in {e["gen"] for e in r.screen.of("title")}


def test_a_disconnect_in_the_middle_of_the_ai_turn_sends_the_title_without_the_mark_before_closed(rig, telnet_server):
    r = rig()
    server = telnet_server()
    gen = r.api.connect(telnet_params(server.port))["generation"]
    r.session_of(gen).begin_ai_turn()
    assert wait_for(lambda: r.screen.of("title"))
    server.drop()
    assert wait_for(lambda: r.screen.of("closed"))
    kinds = [e["type"] for e in r.screen.events if e["type"] in ("title", "closed")]
    assert kinds == ["title", "title", "closed"]  # 付けた題、外した題、切断の順
    removed = r.screen.of("title")[1]
    assert removed["title"] == "127.0.0.1 - Telnet" and removed["ai_turn"] is False


def test_closing_by_the_user_in_the_middle_of_the_ai_turn_also_removes_the_mark_first(rig, telnet_server):
    r = rig()
    server = telnet_server()
    gen = r.api.connect(telnet_params(server.port))["generation"]
    r.session_of(gen).begin_ai_turn()
    assert wait_for(lambda: r.screen.of("title"))
    r.api.disconnect(gen)
    assert wait_for(lambda: r.screen.of("closed"))
    kinds = [e["type"] for e in r.screen.events if e["type"] in ("title", "closed")]
    assert kinds == ["title", "title", "closed"]


# ---- 機器一覧の機器：名前・方式・承認必須を無効 ----


def devices_file(tmp_path: Path, port: int, *, dangerous=None, outbound=None) -> Path:
    approve = {"unknown": "inherit", "outbound": "inherit", "disconnect_risk": "inherit", "dangerous": "inherit", "hop": "inherit"}
    if dangerous is not None:
        approve["dangerous"] = dangerous
    if outbound is not None:
        approve["outbound"] = outbound
    safe = Folder("安全")
    risky = Folder("検証用", must_approve=dict(approve))
    devices = DeviceList(roots=[safe, risky], devices=[
        Device("sw-safe", "127.0.0.1", "telnet", port, None, "utf-8", None, ("安全",)),
        Device("sw-lab", "127.0.0.1", "telnet", port, None, "utf-8", None, ("検証用",)),
    ])
    path = tmp_path / "settings" / "devices.json"
    save_devices(path, devices)
    confirm_file_values(tmp_path, path)  # 画面で確かめた記録（記録が無いと、緩い値は効かず初期値で動く。REQ-25）
    return path


def test_a_device_from_the_list_shows_the_device_name_and_no_approve_off_when_all_are_on(rig, telnet_server, tmp_path):
    server = telnet_server()
    r = rig(devices_file=devices_file(tmp_path, server.port, dangerous=False))
    result = r.api.connect({"device_name": "sw-safe", "columns": 80, "rows": 24})
    assert result["ok"] is True
    assert result["title"] == "sw-safe - Telnet" and result["approve_off"] == ""


def test_a_device_in_a_folder_with_dangerous_off_shows_the_notice_in_the_result_and_the_title(rig, telnet_server, tmp_path):
    server = telnet_server()
    r = rig(devices_file=devices_file(tmp_path, server.port, dangerous=False))
    result = r.api.connect({"device_name": "sw-lab", "columns": 80, "rows": 24})
    assert result["ok"] is True
    assert result["approve_off"] == "承認必須を無効：危険"
    assert result["title"] == "sw-lab - Telnet [承認必須を無効：危険]"
    gen = result["generation"]
    r.session_of(gen).begin_ai_turn()  # AI の番の間も、承認必須を無効の表示は残る
    assert wait_for(lambda: r.screen.of("title"))
    assert r.screen.of("title")[0]["title"] == "sw-lab - Telnet [AI 実行中] [承認必須を無効：危険]"


def test_several_off_items_are_listed_in_the_fixed_order(rig, telnet_server, tmp_path):
    server = telnet_server()
    r = rig(devices_file=devices_file(tmp_path, server.port, dangerous=False, outbound=False))
    result = r.api.connect({"device_name": "sw-lab", "columns": 80, "rows": 24})
    assert result["approve_off"] == "承認必須を無効：外部への送信・危険"


def test_the_window_title_call_passes_the_title_without_control_characters(rig):
    seen: list[str] = []
    r = rig(title_setter=seen.append)
    assert r.api.set_window_title("web01 - SSH [AI 実行中]\x1b[2J\n") == {"ok": True}
    assert r.api.set_window_title("") == {"ok": True}
    assert r.api.set_window_title(None) == {"ok": True}  # type: ignore[arg-type]
    assert seen == ["web01 - SSH [AI 実行中][2J", "CommandPilot", "CommandPilot"]


def test_the_window_title_call_works_without_a_setter_and_survives_a_failing_one(rig):
    assert rig().api.set_window_title("x") == {"ok": True}

    def broken(text: str) -> None:
        raise RuntimeError("window closed")

    assert rig(title_setter=broken).api.set_window_title("x") == {"ok": True}


# ---- REQ-25：下げた設定の印が、題と枠の文に出る ----


def test_an_ad_hoc_connection_shows_the_stage_mark_only_after_the_screen_confirmed_the_auto_stage(tmp_path, rig, telnet_server):
    from commandpilot.settings.config import ApprovalStage, Config, Safety, save_config

    server = telnet_server()
    r = rig()
    save_config(Config(safety=Safety(approval_stage=ApprovalStage.AUTO)), r.config_file)  # 手で自動にしただけ
    unconfirmed = r.api.connect(telnet_params(server.port))
    assert unconfirmed["title"] == "127.0.0.1 - Telnet" and unconfirmed["marks"] == [] and unconfirmed["lowered"] == ""
    confirm_file_values(tmp_path)  # 画面で確かめた
    confirmed = r.api.connect(telnet_params(server.port))
    assert confirmed["title"] == "127.0.0.1 - Telnet [承認モード：自動]"
    assert confirmed["marks"] == ["承認モード：自動"] and confirmed["lowered"] == "承認モード：自動" and confirmed["approve_off"] == ""


def test_a_stricter_stage_and_the_semi_auto_default_show_no_mark(tmp_path, rig, telnet_server):
    from commandpilot.settings.config import ApprovalStage, Config, Safety, save_config

    server = telnet_server()
    r = rig()
    save_config(Config(safety=Safety(approval_stage=ApprovalStage.MANUAL, target_check_mode=False)), r.config_file)
    assert r.api.connect(telnet_params(server.port))["marks"] == []
    save_config(Config(), r.config_file)
    assert r.api.connect(telnet_params(server.port))["marks"] == []


def test_a_device_shows_the_stage_mark_and_the_must_approve_off_items_in_one_row(tmp_path, rig, telnet_server):
    from commandpilot.settings.config import ApprovalStage, Config, Safety, save_config

    server = telnet_server()
    path = devices_file(tmp_path, server.port, dangerous=False)
    save_config(Config(safety=Safety(approval_stage=ApprovalStage.AUTO)), tmp_path / "settings" / "config.toml")
    confirm_file_values(tmp_path, path)
    r = rig(devices_file=path)
    result = r.api.connect({"device_name": "sw-lab", "columns": 80, "rows": 24})
    assert result["title"] == "sw-lab - Telnet [承認モード：自動] [承認必須を無効：危険]"
    assert result["marks"] == ["承認モード：自動", "承認必須を無効：危険"] and result["lowered"] == "承認モード：自動　承認必須を無効：危険"
    assert result["approve_off"] == "承認必須を無効：危険"  # これまでの形も残す
    safe = r.api.connect({"device_name": "sw-safe", "columns": 80, "rows": 24})
    assert safe["title"] == "sw-safe - Telnet [承認モード：自動]"


def test_the_marks_stay_when_the_ai_turn_starts(tmp_path, rig, telnet_server):
    server = telnet_server()
    path = devices_file(tmp_path, server.port, dangerous=False)
    r = rig(devices_file=path)
    result = r.api.connect({"device_name": "sw-lab", "columns": 80, "rows": 24})
    r.session_of(result["generation"]).begin_ai_turn()
    assert wait_for(lambda: r.screen.of("title"))
    assert r.screen.of("title")[0]["title"] == "sw-lab - Telnet [AI 実行中] [承認必須を無効：危険]"
