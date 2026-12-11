"""キーの判断と表示とキーの保存の口（REQ-27）：`input_action`・`comfort_save`・起動の情報と設定の窓の中身。偽の Telnet サーバー（127.0.0.1）。

画面は押されたキーと「文字を選んでいるか」を渡し、返ってきた動き（copy・paste・sent・none）のとおりに動くだけ。送る動きは Python が送る
（選ばずに Ctrl+C・`ctrl_v = send` の Ctrl+V）。窓を開くテストは ``ui`` の印（tests/gui/test_window_ui.py）。
"""

from __future__ import annotations

import time
from dataclasses import replace
from pathlib import Path

import pytest

from commandpilot.gui.bridge import PUBLIC_NAMES
from commandpilot.safety.audit import verify_audit_log
from commandpilot.settings.config import (
    ApprovalStage,
    ColorScheme,
    Comfort,
    Config,
    CtrlV,
    Safety,
    load_config,
    save_config,
)
from tests.gui.helpers import Rig, telnet_params, wait_for
from tests.protected_support import World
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
def rig(tmp_path: Path, telnet_server):  # telnet_server に依るのは、窓（セッション）を先に閉じてから偽のサーバーを閉じるため
    made: list[Rig] = []

    def make(comfort: Comfort | None = None, **options) -> Rig:
        r = Rig(tmp_path, comfort=comfort, **options)
        made.append(r)
        return r

    yield make
    for r in made:
        r.close()


def connected(r: Rig, telnet_server):
    server = telnet_server()
    result = r.api.connect(telnet_params(server.port))
    assert result["ok"] is True
    return server, result["generation"]


def nothing_arrives(server: FakeTelnetServer, wait: float = 0.3) -> bool:
    time.sleep(wait)
    return bytes(server.received) == b""


def comfort_with(**changes) -> Comfort:
    return replace(Comfort(), **changes)


# ---- Ctrl+C ----


def test_ctrl_c_with_a_selection_is_a_copy_and_nothing_reaches_the_device(rig, telnet_server):
    r = rig()
    server, gen = connected(r, telnet_server)
    assert r.api.input_action(gen, "ctrl_c", True) == {"ok": True, "action": "copy"}
    assert nothing_arrives(server)


def test_ctrl_c_without_a_selection_sends_ctrl_c_to_the_device(rig, telnet_server):
    r = rig()
    server, gen = connected(r, telnet_server)
    assert r.api.input_action(gen, "ctrl_c", False) == {"ok": True, "action": "sent"}
    assert wait_for(lambda: bytes(server.received) == b"\x03"), bytes(server.received)


def test_ctrl_c_goes_through_the_priority_path_ahead_of_typed_keys(rig, telnet_server):
    """送る口は send_input と同じ（ちょうど Ctrl+C の1文字は、優先の口へ回る）。止まっている列の前に出る。"""
    r = rig()
    server, gen = connected(r, telnet_server)
    session = r.session_of(gen)
    calls: list[str] = []
    original = session.send_keys

    def spy(text: str) -> None:
        calls.append(text)
        original(text)

    session.send_keys = spy  # type: ignore[method-assign]
    assert r.api.input_action(gen, "ctrl_c", False)["action"] == "sent"
    assert calls == ["\x03"]  # 送信の口の send_keys に、ちょうど Ctrl+C の1文字を渡す（優先の口へ回すのは送信の口）
    assert wait_for(lambda: bytes(server.received) == b"\x03")


def test_ctrl_c_is_the_same_whatever_ctrl_v_is_set_to(rig, telnet_server):
    r = rig(comfort_with(ctrl_v=CtrlV.SEND, copy_on_select=False, right_click_paste=False))
    server, gen = connected(r, telnet_server)
    assert r.api.input_action(gen, "ctrl_c", True)["action"] == "copy"
    assert nothing_arrives(server)
    assert r.api.input_action(gen, "ctrl_c", False)["action"] == "sent"
    assert wait_for(lambda: bytes(server.received) == b"\x03")


# ---- Ctrl+V ----


def test_ctrl_v_pastes_by_default_and_sends_nothing(rig, telnet_server):
    r = rig()
    server, gen = connected(r, telnet_server)
    assert r.api.input_action(gen, "ctrl_v", False) == {"ok": True, "action": "paste"}
    assert r.api.input_action(gen, "ctrl_v", True) == {"ok": True, "action": "paste"}  # 選んでいても貼り付け
    assert nothing_arrives(server)


def test_ctrl_v_send_sends_ctrl_v_to_the_device(rig, telnet_server):
    r = rig(comfort_with(ctrl_v=CtrlV.SEND))
    server, gen = connected(r, telnet_server)
    assert r.api.input_action(gen, "ctrl_v", False) == {"ok": True, "action": "sent"}
    assert wait_for(lambda: bytes(server.received) == b"\x16"), bytes(server.received)


def test_ctrl_v_send_is_a_human_keystroke_in_the_order_of_the_typed_keys(rig, telnet_server):
    r = rig(comfort_with(ctrl_v=CtrlV.SEND))
    server, gen = connected(r, telnet_server)
    r.api.send_input(gen, "ab")
    assert r.api.input_action(gen, "ctrl_v", False)["action"] == "sent"
    r.api.send_input(gen, "cd")
    assert wait_for(lambda: bytes(server.received) == b"ab\x16cd"), bytes(server.received)


# ---- 選んだらコピー・右クリックで貼り付け ----


def test_selecting_copies_and_a_right_click_pastes_by_default(rig, telnet_server):
    r = rig()
    _, gen = connected(r, telnet_server)
    assert r.api.input_action(gen, "selection", True) == {"ok": True, "action": "copy"}
    assert r.api.input_action(gen, "selection", False) == {"ok": True, "action": "none"}  # 選んでいなければ何もしない
    assert r.api.input_action(gen, "right_click", False) == {"ok": True, "action": "paste"}
    assert r.api.input_action(gen, "right_click", True) == {"ok": True, "action": "paste"}


def test_copy_on_select_off_does_nothing_when_selecting(rig, telnet_server):
    r = rig(comfort_with(copy_on_select=False))
    server, gen = connected(r, telnet_server)
    assert r.api.input_action(gen, "selection", True) == {"ok": True, "action": "none"}
    assert r.api.input_action(gen, "right_click", False)["action"] == "paste"  # 右クリックのほうは変わらない
    assert r.api.input_action(gen, "ctrl_c", True)["action"] == "copy"  # Ctrl+C のコピーは、選んだらコピーとは別
    assert nothing_arrives(server)


def test_right_click_paste_off_does_nothing_on_a_right_click(rig, telnet_server):
    r = rig(comfort_with(right_click_paste=False))
    server, gen = connected(r, telnet_server)
    assert r.api.input_action(gen, "right_click", False) == {"ok": True, "action": "none"}
    assert r.api.input_action(gen, "right_click", True) == {"ok": True, "action": "none"}
    assert r.api.input_action(gen, "selection", True)["action"] == "copy"  # 選んだらコピーのほうは変わらない
    assert r.api.input_action(gen, "ctrl_v", False)["action"] == "paste"  # Ctrl+V の貼り付けも変わらない
    assert nothing_arrives(server)


# ---- 接続していない番号・誤った入力 ----


def test_nothing_is_sent_or_pasted_for_a_session_that_is_not_connected(rig):
    r = rig(comfort_with(ctrl_v=CtrlV.SEND))
    assert r.api.input_action(999, "ctrl_c", False) == {"ok": True, "action": "none"}
    assert r.api.input_action(999, "ctrl_v", False) == {"ok": True, "action": "none"}
    assert r.api.input_action(0, "right_click", False) == {"ok": True, "action": "none"}
    assert r.api.input_action(0, "ctrl_c", True) == {"ok": True, "action": "copy"}  # 端末に残った文字のコピーはできる


def test_a_closed_session_gets_nothing(rig, telnet_server):
    r = rig()
    server, gen = connected(r, telnet_server)
    r.api.disconnect(gen)
    assert r.api.input_action(gen, "ctrl_c", False) == {"ok": True, "action": "none"}
    assert nothing_arrives(server)


@pytest.mark.parametrize("args", [
    ("1", "ctrl_c", True), (True, "ctrl_c", True), (None, "ctrl_c", True), (1.0, "ctrl_c", True),
    (1, "ctrl_x", True), (1, "", True), (1, None, True), (1, 3, True), (1, "CTRL_C", True), (1, "copy", True),
    (1, "ctrl_c", 1), (1, "ctrl_c", "true"), (1, "ctrl_c", None),
])
def test_a_wrong_kind_or_value_is_an_invalid_input_and_sends_nothing(rig, telnet_server, args):
    r = rig()
    server, _ = connected(r, telnet_server)
    result = r.api.input_action(*args)
    assert result["ok"] is False and result["code"] == "invalid_input" and result["message"]
    assert nothing_arrives(server)


# ---- 設定を保存すると、開いているセッションにすぐ効く ----


def test_saving_the_settings_takes_effect_on_the_open_session_without_reconnecting(rig, telnet_server):
    r = rig()
    server, gen = connected(r, telnet_server)
    assert r.api.input_action(gen, "ctrl_v", False)["action"] == "paste"
    saved = r.api.comfort_save({"ctrl_v": "send", "right_click_paste": False, "copy_on_select": False})
    assert saved["ok"] is True and saved["display"]["ctrl_v"] == "send"
    assert r.gen == gen and r.session is not None  # つなぎ直していない（同じ番号のセッションのまま）
    assert r.api.input_action(gen, "ctrl_v", False)["action"] == "sent"
    assert wait_for(lambda: bytes(server.received) == b"\x16")
    assert r.api.input_action(gen, "right_click", False)["action"] == "none"
    assert r.api.input_action(gen, "selection", True)["action"] == "none"
    # 元に戻すこともできる
    assert r.api.comfort_save({"ctrl_v": "paste", "right_click_paste": True, "copy_on_select": True})["ok"] is True
    assert r.api.input_action(gen, "ctrl_v", False)["action"] == "paste"
    assert r.api.input_action(gen, "right_click", False)["action"] == "paste"


def test_the_settings_take_effect_on_every_open_session(rig, telnet_server):
    r = rig()
    first, gen1 = connected(r, telnet_server)
    second, gen2 = connected(r, telnet_server)
    assert gen1 != gen2
    assert r.api.comfort_save({"ctrl_v": "send"})["ok"] is True
    assert r.api.input_action(gen1, "ctrl_v", False)["action"] == "sent"
    assert r.api.input_action(gen2, "ctrl_v", False)["action"] == "sent"
    assert wait_for(lambda: bytes(first.received) == b"\x16" and bytes(second.received) == b"\x16")


# ---- 保存：config.toml の6つの欄だけ ----


def test_saving_rewrites_the_six_keys_and_keeps_a_hand_lowered_safety_value_and_the_audit_log(rig, tmp_path):
    r = rig()
    save_config(Config(safety=Safety(approval_stage=ApprovalStage.AUTO, target_check_mode=True),
                       comfort=comfort_with(paste_line_delay_ms=25)), r.config_file)  # 手で下げた安全の値（画面では確かめていない）
    lines_before = r.audit_file.read_text("utf-8") if r.audit_file.exists() else ""
    result = r.api.comfort_save({"font_family": "Fira Code", "font_size": 18, "color_scheme": "light", "ctrl_v": "send",
                                 "copy_on_select": False, "right_click_paste": False})
    assert result["ok"] is True
    saved = load_config(r.config_file)
    assert (saved.comfort.font_family, saved.comfort.font_size) == ("Fira Code", 18)
    assert (saved.comfort.color_scheme, saved.comfort.ctrl_v) == (ColorScheme.LIGHT, CtrlV.SEND)
    assert (saved.comfort.copy_on_select, saved.comfort.right_click_paste) == (False, False)
    assert saved.safety == Safety(approval_stage=ApprovalStage.AUTO, target_check_mode=True)  # 安全の値は、ファイルにある値のまま
    assert saved.comfort.paste_line_delay_ms == 25
    after = r.audit_file.read_text("utf-8") if r.audit_file.exists() else ""
    assert after == lines_before  # 監査ログの行は増えない（保護された設定ではない）
    if r.audit_file.exists():
        assert verify_audit_log(r.audit_file).ok
    # 手で下げた値は、保存のあとも「画面で確かめるまで効かない」まま
    view = r.api.settings_view()
    stage = next(row for row in view["safety"] if row["setting"] == "safety.approval_stage")
    assert stage["file"] == "auto" and stage["value"] == "semi_auto" and stage["pending"] is True


def test_saving_one_key_leaves_the_other_display_keys_as_they_were(rig):
    r = rig()
    assert r.api.comfort_save({"font_size": 20, "color_scheme": "light"})["ok"] is True
    result = r.api.comfort_save({"ctrl_v": "send"})
    assert result["ok"] is True
    display = result["display"]
    assert (display["font_size"], display["color_scheme"], display["ctrl_v"]) == (20, "light", "send")
    comfort = load_config(r.config_file).comfort
    assert (comfort.font_size, comfort.color_scheme, comfort.ctrl_v) == (20, ColorScheme.LIGHT, CtrlV.SEND)


def test_the_saved_display_values_are_returned_with_the_font_stack(rig):
    r = rig()
    display = r.api.comfort_save({"font_family": "Fira Code", "font_size": 16})["display"]
    assert display["font_family"] == "Fira Code" and display["font_size"] == 16
    assert display["font_stack"].startswith('"Fira Code", ') and display["font_stack"].endswith("monospace")
    assert display["default_fonts"] and "Fira Code" not in display["default_fonts"]
    emptied = r.api.comfort_save({"font_family": ""})["display"]  # 空に戻すと、OS の既定
    assert emptied["font_family"] == "" and "Fira" not in emptied["font_stack"]
    assert load_config(r.config_file).comfort.font_family == ""


@pytest.mark.parametrize("values", [
    {"font_size": 7}, {"font_size": 49}, {"font_size": 14.5}, {"font_size": True}, {"font_size": "14"}, {"font_size": None},
    {"color_scheme": "blue"}, {"ctrl_v": "copy"}, {"copy_on_select": "yes"}, {"right_click_paste": 1},
    {"font_family": 'Fira "Code"'}, {"font_family": "Fira;Code"}, {"font_family": "a\nb"}, {"font_family": "   "}, {"font_family": None},
    {"approval_unit": "per_plan"}, {"terminal_log_dir": "/tmp/x"}, {"safety": {"approval_stage": "auto"}},  # 知らない欄・ほかの欄
    {"font_size": 12, "color_scheme": "blue"},  # 1つでも誤りなら、どれも保存しない
    {},
])
def test_a_wrong_value_or_an_unknown_key_is_refused_and_the_file_is_not_written(rig, values):
    r = rig(comfort_with(font_size=20))
    save_config(Config(comfort=comfort_with(font_size=20)), r.config_file)
    before = r.config_file.read_bytes()
    result = r.api.comfort_save(values)
    assert result["ok"] is False and result["code"] == "invalid_input" and result["message"]
    assert r.config_file.read_bytes() == before
    assert r.api.app_info()["display"]["font_size"] == 20  # 手元の設定も変わらない


@pytest.mark.parametrize("values", [None, "font_size", [("font_size", 12)], 12])
def test_a_values_that_is_not_a_dict_is_an_invalid_input(rig, values):
    result = rig().api.comfort_save(values)  # type: ignore[arg-type]
    assert result["ok"] is False and result["code"] == "invalid_input"


def test_a_broken_config_file_refuses_to_save_and_is_left_alone(rig):
    r = rig()
    r.config_file.parent.mkdir(parents=True, exist_ok=True)
    r.config_file.write_text("this is = = not toml\n", "utf-8")
    before = r.config_file.read_bytes()
    result = r.api.comfort_save({"font_size": 12})
    assert result["ok"] is False and result["code"] == "config_error" and str(r.config_file) in result["message"]
    assert r.config_file.read_bytes() == before
    assert r.api.app_info()["display"]["font_size"] == 14


def test_a_config_file_with_an_unknown_key_refuses_to_save(rig):
    r = rig()
    r.config_file.parent.mkdir(parents=True, exist_ok=True)
    r.config_file.write_text('schema_version = "1"\n[comfort]\nno_such_key = 1\n', "utf-8")
    before = r.config_file.read_bytes()
    result = r.api.comfort_save({"font_size": 12})
    assert result["ok"] is False and result["code"] == "config_error"
    assert r.config_file.read_bytes() == before


def test_without_a_config_file_place_the_save_is_refused(tmp_path):
    r = Rig(tmp_path, config_file=None)
    r.api._paths = type(r.api._paths)(None, None, None)  # 設定ファイルの場所が決まっていない形
    try:
        result = r.api.comfort_save({"font_size": 12})
        assert result["ok"] is False and result["code"] == "settings_error"
    finally:
        r.close()


def test_a_write_failure_is_reported_and_the_in_memory_settings_stay(rig, monkeypatch):
    r = rig()

    def broken(path, values):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr("commandpilot.settings.comfort_edit.save_display_keys", broken)
    result = r.api.comfort_save({"font_size": 12})
    assert result["ok"] is False and result["code"] == "write_error"
    assert r.api.app_info()["display"]["font_size"] == 14


def test_a_pending_safety_confirmation_is_refused_after_the_display_keys_are_saved(rig, tmp_path):
    """安全の設定の確認を出したあとに表示とキーを保存すると、config.toml が変わるので、確認の「変更する」は今までどおり断られる。"""
    world = World(tmp_path)
    world.write_devices()
    world.write_config(Config())
    world.confirm_everything()
    r = rig(devices_file=world.devices_file)
    plan = r.api.protected_plan({"mode": "set", "changes": [
        {"place": "config.toml", "setting": "safety.approval_stage", "value": "auto"}]})
    assert plan["ok"] is True and plan["confirm"] is True
    assert r.api.comfort_save({"font_size": 12})["ok"] is True
    applied = r.api.protected_apply(plan["token"])
    assert applied["ok"] is False and applied["code"] == "stale"
    assert load_config(r.config_file).safety.approval_stage is ApprovalStage.SEMI_AUTO  # 安全の値は上書きされない


# ---- 起動の情報と設定の窓の中身 ----


def test_app_info_and_settings_view_carry_the_display_and_key_values(rig):
    r = rig(comfort_with(font_family="Fira Code", font_size=16, color_scheme=ColorScheme.LIGHT, ctrl_v=CtrlV.SEND,
                         copy_on_select=False, right_click_paste=False))
    for display in (r.api.app_info()["display"], r.api.settings_view()["display"]):
        assert display["font_family"] == "Fira Code" and display["font_size"] == 16
        assert display["color_scheme"] == "light" and display["ctrl_v"] == "send"
        assert display["copy_on_select"] is False and display["right_click_paste"] is False
        assert display["font_stack"].startswith('"Fira Code", ') and display["default_fonts"]


def test_the_defaults_are_in_app_info(rig):
    display = rig().api.app_info()["display"]
    assert display["font_family"] == "" and display["font_size"] == 14 and display["color_scheme"] == "dark"
    assert display["ctrl_v"] == "paste" and display["copy_on_select"] is True and display["right_click_paste"] is True
    assert display["prompt_color_enabled"] is True and display["prompt_color"] == "cyan"  # REQ-82：既定はオン・シアン
    assert display["font_stack"].endswith("monospace") and display["default_fonts"]
    assert set(display) == {"font_family", "font_stack", "default_fonts", "font_size", "color_scheme", "ctrl_v",
                            "copy_on_select", "right_click_paste", "paste_confirm", "scrollback_lines", "cursor_style",
                            "prompt_color_enabled", "prompt_color",  # REQ-82 件33：プロンプトの色
                            "character", "character_name"}  # REQ-76：キャラクターの設定と名前


def test_the_settings_view_fails_when_the_file_cannot_be_read_so_the_screen_can_disable_the_save(rig):
    r = rig()
    r.config_file.parent.mkdir(parents=True, exist_ok=True)
    r.config_file.write_text("= broken\n", "utf-8")
    result = r.api.settings_view()
    assert result["ok"] is False and result["code"] == "config_error"


def test_the_two_new_doors_are_public():
    assert "input_action" in PUBLIC_NAMES and "comfort_save" in PUBLIC_NAMES
    assert len(PUBLIC_NAMES) == 138
