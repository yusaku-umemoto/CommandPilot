"""画面の整理（REQ-30）の、つなぎの口：「接続」「端末ログ」のタブと機器一覧の幅の保存（``comfort_extra_save``）、
フォルダを別のフォルダの中へ移す口（``folder_move``）。

画面の操作は口の関数を直接呼んで確かめる（窓を開くテストは ``ui`` の印。tests/gui/test_window_ui.py）。偽のサーバーは 127.0.0.1。値はすべて架空。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from commandpilot.gui.bridge import DEVICE_EDITED_NOTICE, Api
from commandpilot.gui.notifier import ScreenNotifier
from commandpilot.safety.protected import change
from commandpilot.settings.config import ApprovalStage, Comfort, Config, Safety, load_config, save_config
from commandpilot.settings.devices.model import Device, DeviceList, Folder
from commandpilot.settings.devices.store import load_devices, save_devices
from commandpilot.terminal.open_terminal import LogSettings
from tests.gui.helpers import Rig, audit_file_of, confirm_file_values, telnet_params, wait_for
from tests.terminal.test_session_open import FakeTelnetServer


def make(name: str, folder: tuple[str, ...] = ("検証",), host: str = "192.0.2.10", port: int = 22, **kw) -> Device:
    base = dict(username="admin", encoding="utf-8", hostname=None, kind="ssh")
    base.update(kw)
    return Device(name=name, host=host, port=port, folder=folder, **base)


@pytest.fixture
def servers():
    made: list[FakeTelnetServer] = []

    def build() -> FakeTelnetServer:
        server = FakeTelnetServer(b"", False)
        made.append(server)
        return server

    yield build
    for server in made:
        server.close()


@pytest.fixture
def rig(tmp_path: Path, servers):  # servers に依存させ、窓の側を先に閉じる
    made: list[Rig] = []

    def build(devices: list[Device] | None = None, **options) -> Rig:
        folders = [Folder("検証", children=[Folder("下")]), Folder("別")]
        path = tmp_path / "settings" / "devices.json"
        save_devices(path, DeviceList(roots=folders, devices=devices if devices is not None
                                      else [make("sw-a", host="192.0.2.11"), make("sw-b", ("別",), host="192.0.2.12"),
                                            make("sw-c", ("検証", "下"), host="192.0.2.13")]))
        confirm_file_values(tmp_path, devices_file=path)  # 画面で確かめた記録（手での書き換えにならない）
        r = Rig(tmp_path, devices_file=path, **options)
        made.append(r)
        return r

    yield build
    for r in made:
        r.close()


def audit_kinds(tmp_path: Path) -> list[str]:
    return [json.loads(line)["kind"] for line in audit_file_of(tmp_path).read_text("utf-8").splitlines()]


def audit_payloads(tmp_path: Path, kind: str) -> list[dict]:
    return [json.loads(line)["payload"] for line in audit_file_of(tmp_path).read_text("utf-8").splitlines()
            if json.loads(line)["kind"] == kind]


def devices_of(r: Rig) -> DeviceList:
    return load_devices(r.api._devices_file)


def files(tmp_path: Path) -> tuple[bytes, bytes, bytes]:
    config = tmp_path / "settings" / "config.toml"
    return (config.read_bytes() if config.exists() else b"", (tmp_path / "settings" / "devices.json").read_bytes(),
            audit_file_of(tmp_path).read_bytes())


# ---- 接続の既定値・機器一覧の幅・端末ログの保存 ----


def test_the_connect_defaults_and_the_pane_width_are_saved_to_config_toml_and_shown_by_app_info(rig, tmp_path):
    r = rig()
    first = r.api.app_info()["comfort_extra"]
    assert (first["default_legacy_ssh"], first["default_encoding"], first["default_enter"], first["default_backspace"],
            first["devices_pane_width"]) == (False, "utf-8", "CR", "DEL", 0)
    assert first["choices"] == {"encodings": ["utf-8", "shift_jis", "euc-jp"], "enters": ["CR", "LF", "CRLF"],
                                "backspaces": ["DEL", "BS"]}
    assert (first["pane_width_min"], first["pane_width_max"]) == (160, 2000)
    result = r.api.comfort_extra_save({"default_legacy_ssh": True, "default_encoding": "shift_jis", "default_enter": "CRLF",
                                       "default_backspace": "BS"})
    assert result["ok"] is True and result["comfort_extra"]["default_encoding"] == "shift_jis"
    saved = load_config(r.config_file).comfort
    assert (saved.default_legacy_ssh, saved.default_encoding, saved.default_enter, saved.default_backspace) == (True, "shift_jis", "CRLF", "BS")
    assert saved.devices_pane_width == 0  # 渡さなかった欄は変わらない
    shown = r.api.app_info()["comfort_extra"]
    assert (shown["default_legacy_ssh"], shown["default_enter"], shown["default_backspace"]) == (True, "CRLF", "BS")
    view = r.api.settings_view()  # 設定の窓の中身にも、保存した値が出る
    assert view["ok"] is True and view["comfort_extra"] == shown


def test_the_saved_pane_width_is_what_the_next_start_gets_and_a_rebuilt_api_shows_the_same_width(rig, tmp_path):
    r = rig()
    assert r.api.comfort_extra_save({"devices_pane_width": 420})["comfort_extra"]["devices_pane_width"] == 420
    assert load_config(r.config_file).comfort.devices_pane_width == 420
    # 次の起動と同じ：設定ファイルを読み直した値で、つなぎの部品を作り直す（launch.prepare が comfort を渡す）
    again = Api(known_hosts=r.known_hosts, log_settings=LogSettings(r.log_directory), notifier=ScreenNotifier(lambda s: None),
                config_file=r.config_file, devices_file=r.api._devices_file, audit_file=r.audit_file,
                comfort=load_config(r.config_file).comfort)
    assert again.app_info()["comfort_extra"]["devices_pane_width"] == 420
    assert r.api.comfort_extra_save({"devices_pane_width": 0})["comfort_extra"]["devices_pane_width"] == 0  # 0 で既定に戻す


@pytest.mark.parametrize("values", [
    {"devices_pane_width": 159}, {"devices_pane_width": 2001}, {"devices_pane_width": "300"}, {"devices_pane_width": True},
    {"default_encoding": "latin-1"}, {"default_enter": "XX"}, {"default_backspace": "ESC"}, {"default_legacy_ssh": "true"},
    {"terminal_log_dir": "relative/dir"}, {"terminal_log_timestamp": "yes"},
    {"devices_pane_width": 300, "default_encoding": "latin-1"},  # 1つでも誤りなら、どれも書かない
    {"font_size": 12}, {"ctrl_v": "send"},  # 表示とキーは、この口では書けない
    {"approval_stage": "auto"}, {"host_key_auto_accept": True}, {"no_such": 1}, {},
])
def test_a_wrong_or_foreign_value_is_refused_and_nothing_is_written(rig, tmp_path, values):
    r = rig()
    r.api.comfort_extra_save({"devices_pane_width": 250})  # ファイルを作っておく
    before = files(tmp_path)
    result = r.api.comfort_extra_save(values)
    assert result["ok"] is False and result["code"] == "invalid_input" and result["message"]
    assert files(tmp_path) == before
    assert r.api.app_info()["comfort_extra"]["devices_pane_width"] == 250


def test_a_wrong_kind_of_input_a_missing_place_and_a_broken_file_are_refused_without_writing(rig, tmp_path):
    r = rig()
    nowhere = rig(config_file=None)
    assert nowhere.api.comfort_extra_save({"devices_pane_width": 300})["code"] == "settings_error"
    assert r.api.comfort_extra_save("x")["code"] == "invalid_input"  # type: ignore[arg-type]
    assert r.api.comfort_extra_save(None)["code"] == "invalid_input"  # type: ignore[arg-type]
    broken = r.config_file
    broken.parent.mkdir(parents=True, exist_ok=True)
    broken.write_text("this is = = not toml\n", "utf-8")
    result = r.api.comfort_extra_save({"devices_pane_width": 300})
    assert result["ok"] is False and result["code"] == "config_error" and broken.read_text("utf-8") == "this is = = not toml\n"
    assert r.api.app_info()["comfort_extra"]["devices_pane_width"] == 0  # 手元の設定も変えない


def test_saving_the_new_fields_does_not_touch_the_safety_fields_the_display_fields_or_the_audit_log(rig, tmp_path):
    r = rig()
    r.config_file.parent.mkdir(parents=True, exist_ok=True)
    save_config(Config(safety=Safety(approval_stage=ApprovalStage.AUTO, target_check_mode=True, host_key_auto_accept=True),
                       comfort=Comfort(font_size=20, password_prompts=("Token:",), paste_line_delay_ms=40)), r.config_file)
    audit_before = audit_file_of(tmp_path).read_bytes()
    result = r.api.comfort_extra_save({"default_encoding": "euc-jp", "devices_pane_width": 300, "terminal_log_omit_pager": True})
    assert result["ok"] is True
    after = load_config(r.config_file)
    assert after.safety == Safety(approval_stage=ApprovalStage.AUTO, target_check_mode=True, host_key_auto_accept=True)
    assert (after.comfort.font_size, after.comfort.password_prompts, after.comfort.paste_line_delay_ms) == (20, ("Token:",), 40)
    assert audit_file_of(tmp_path).read_bytes() == audit_before  # 保護された設定ではないので、監査ログには書かない


def test_the_save_is_not_a_door_for_the_protected_settings_so_no_plan_is_made_for_it(rig, tmp_path):
    r = rig()
    r.api.comfort_extra_save({"devices_pane_width": 300})
    assert r.api._plans == {} and "protected_setting_changed" not in audit_kinds(tmp_path)


def test_the_terminal_log_settings_are_saved_shown_with_the_next_place_and_used_from_the_next_connection(rig, tmp_path, servers):
    r = rig()
    server = servers()
    first = r.api.connect(telnet_params(server.port))
    assert first["ok"] is True and sorted(p.name for p in r.log_directory.iterdir()) == sorted([first["raw_log"], first["events_log"]])
    new_dir = tmp_path / "other-logs"
    result = r.api.comfort_extra_save({"terminal_log_dir": str(new_dir), "terminal_log_timestamp": False,
                                       "terminal_log_omit_pager": True})
    assert result["ok"] is True
    extra = result["comfort_extra"]
    assert extra["terminal_log_dir"] == str(new_dir) and extra["log_directory"] == str(new_dir)
    assert (extra["terminal_log_timestamp"], extra["terminal_log_omit_pager"]) == (False, True)
    saved = load_config(r.config_file).comfort
    assert (saved.terminal_log_dir, saved.terminal_log_timestamp, saved.terminal_log_omit_pager) == (str(new_dir), False, True)
    assert not new_dir.exists()  # 今の接続のログは、そのまま古い所（新しい所は、次の接続まで作らない）
    assert r.api.app_info()["log_directory"] == str(new_dir)
    second_server = servers()
    second = r.api.connect(telnet_params(second_server.port))
    assert second["ok"] is True and second["log_directory"] == str(new_dir)
    assert sorted(p.name for p in new_dir.iterdir()) == sorted([second["raw_log"], second["events_log"]])  # 次の接続のログが新しい所にできる
    assert sorted(p.name for p in r.log_directory.iterdir()) == sorted([first["raw_log"], first["events_log"]])  # 古い所は増えない
    assert r.api._log_settings.timestamps is False and r.api._log_settings.omit_pager is True
    assert r.api._log_settings.password_prompts == ()  # 保存した欄のほかは、そのまま
    r.api.disconnect(first["generation"])
    r.api.disconnect(second["generation"])


def test_clearing_the_log_place_goes_back_to_the_default_place_decided_at_the_start(rig, tmp_path):
    default = tmp_path / "default-logs"
    r = rig(log_directory=lambda configured: Path(configured) if configured else default)
    r.api.comfort_extra_save({"terminal_log_dir": str(tmp_path / "x-logs")})
    assert r.api.app_info()["log_directory"] == str(tmp_path / "x-logs")
    result = r.api.comfort_extra_save({"terminal_log_dir": ""})
    assert result["comfort_extra"]["terminal_log_dir"] == "" and result["comfort_extra"]["log_directory"] == str(default)
    assert load_config(r.config_file).comfort.terminal_log_dir == ""


def test_clearing_the_log_place_goes_back_to_the_start_place_even_without_a_resolver(rig, tmp_path):
    r = rig()  # 置き場所を決める関数を渡さない（起動の処理はいつも渡すので、つなぎの部品を直に作るテストだけの道筋）
    start = r.api.app_info()["log_directory"]
    assert r.api.comfort_extra_save({"terminal_log_dir": str(tmp_path / "x-logs")})["comfort_extra"]["log_directory"] == str(tmp_path / "x-logs")
    result = r.api.comfort_extra_save({"terminal_log_dir": ""})
    assert result["comfort_extra"]["log_directory"] == start == str(r.log_directory)  # 今の場所のままではなく、始めの既定へ戻る
    # 起動のとき置き場所が書いてあった（既定が分からない）なら、空にしても今の場所のまま
    path = tmp_path / "other" / "config.toml"
    again = Api(known_hosts=r.known_hosts, log_settings=LogSettings(tmp_path / "set-logs"), notifier=ScreenNotifier(lambda s: None),
                config_file=path, comfort=Comfort(terminal_log_dir=str(tmp_path / "set-logs")))
    assert again.comfort_extra_save({"terminal_log_dir": ""})["comfort_extra"]["log_directory"] == str(tmp_path / "set-logs")


def test_the_pane_width_alone_does_not_change_the_log_settings(rig, tmp_path):
    r = rig()
    before = r.api._log_settings
    r.api.comfort_extra_save({"devices_pane_width": 300, "default_enter": "LF"})
    assert r.api._log_settings == before


def test_the_new_door_is_public_and_the_old_display_save_still_works_beside_it(rig):
    from commandpilot.gui.bridge import PUBLIC_NAMES

    assert "comfort_extra_save" in PUBLIC_NAMES and "folder_move" in PUBLIC_NAMES
    r = rig()
    assert r.api.comfort_save({"font_size": 18})["ok"] is True
    assert r.api.comfort_extra_save({"devices_pane_width": 200})["ok"] is True
    saved = load_config(r.config_file).comfort
    assert (saved.font_size, saved.devices_pane_width) == (18, 200)  # 2つの保存の口は、互いの欄を消さない


# ---- フォルダを別のフォルダの中へ移す口 ----


def test_moving_a_folder_returns_the_confirm_and_writes_only_when_the_confirm_is_applied(rig, tmp_path):
    r = rig()
    before = files(tmp_path)
    result = r.api.folder_move("検証", "別")
    assert result["ok"] is True and result["applied"] is False and result["confirm"] is True and result["token"]
    assert result["folder_moves"] == [{"from": "検証", "to": "別/検証", "device_count": 2}]
    assert {m["device"] for m in result["moves"]} == {"sw-a", "sw-c"}
    assert {(m["from"], m["to"]) for m in result["moves"]} == {("検証", "別/検証"), ("検証/下", "別/検証/下")}
    assert all({"before_text", "after_text", "changed", "lowered"} <= row.keys() for m in result["moves"] for row in m["rows"])
    assert result["move_note"] and result["prompts"] == [] and result["lowerings"] == []
    assert files(tmp_path) == before and devices_of(r).folder(("検証",)) is not None  # 確認の窓で押すまで、何も書かない
    applied = r.api.protected_apply(result["token"])
    assert applied["ok"] is True and applied["applied"] is True
    assert applied["folders_moved"] == [["検証", "別/検証"], ["検証/下", "別/検証/下"]]
    assert {item["device"] for item in applied["moved"]} == {"sw-a", "sw-c"}
    devices = devices_of(r)
    assert devices.folder(("検証",)) is None and devices.folder(("別", "検証", "下")) is not None
    assert devices.find_device("sw-a").folder == ("別", "検証") and devices.find_device("sw-c").folder == ("別", "検証", "下")
    assert devices.find_device("sw-b").folder == ("別",)
    assert audit_payloads(tmp_path, "folder_moved") == [{"old_path": "検証", "new_path": "別/検証"}]
    again = r.api.protected_apply(result["token"])  # 札は1回だけ使える
    assert again["ok"] is False and again["code"] == "plan_invalid"


def test_the_audit_log_gets_the_folder_line_first_and_then_one_move_line_per_device(rig, tmp_path):
    r = rig()
    kinds_before = audit_kinds(tmp_path)
    plan = r.api.folder_move("検証", "別")
    r.api.protected_apply(plan["token"])
    new_lines = [json.loads(line) for line in audit_file_of(tmp_path).read_text("utf-8").splitlines()][len(kinds_before):]
    assert new_lines[0]["kind"] == "folder_moved" and new_lines[0]["payload"] == {"old_path": "検証", "new_path": "別/検証"}
    moves = [line["payload"] for line in new_lines[1:] if line["payload"].get("setting") == "folder"]
    assert sorted((m["place"], m["before"], m["after"]) for m in moves) == [
        ("device:sw-a", "検証", "別/検証"), ("device:sw-c", "検証/下", "別/検証/下")]  # 機器の置き場所の記録は1台につき1件
    assert [line["kind"] for line in new_lines if line["kind"] != "protected_setting_changed"] == ["folder_moved"]


def test_cancelling_the_confirm_writes_nothing_and_the_plan_stays_unused_until_applied(rig, tmp_path):
    r = rig()
    before = files(tmp_path)
    result = r.api.folder_move("検証/下", "別")
    assert result["confirm"] is True
    # 「やめる」は、画面が protected_apply を呼ばないこと。何も書かれず、機器一覧も監査ログも変わらない
    assert files(tmp_path) == before and devices_of(r).folder(("検証", "下")) is not None


def test_a_folder_dropped_on_empty_space_moves_to_the_top_level(rig, tmp_path):
    r = rig()
    result = r.api.folder_move("検証/下", "")
    assert result["confirm"] is True and result["folder_moves"] == [{"from": "検証/下", "to": "下", "device_count": 1}]
    r.api.protected_apply(result["token"])
    devices = devices_of(r)
    assert [f.name for f in devices.roots] == ["検証", "別", "下"] and devices.find_device("sw-c").folder == ("下",)


def test_a_folder_cannot_be_dropped_into_itself_or_below_itself_and_a_same_name_is_refused(rig, tmp_path):
    r = rig()
    before = files(tmp_path)
    for path, parent in (("検証", "検証"), ("検証", "検証/下")):
        result = r.api.folder_move(path, parent)
        assert result["ok"] is False and result["code"] == "invalid_input" and "自分" in result["message"]
    assert files(tmp_path) == before
    devices = devices_of(r)
    devices.folder(("別",)).children.append(Folder("下"))
    save_devices(r.api._devices_file, devices)
    confirm_file_values(tmp_path, devices_file=r.api._devices_file)
    before = files(tmp_path)
    duplicate = r.api.folder_move("検証/下", "別")
    assert duplicate["ok"] is False and duplicate["code"] == "duplicate" and files(tmp_path) == before


def test_dropping_a_folder_on_its_current_parent_does_nothing(rig, tmp_path):
    r = rig()
    before = files(tmp_path)
    result = r.api.folder_move("検証/下", "検証")
    assert result == {"ok": True, "applied": True, "changed": False, "items": 0}
    assert r.api.folder_move("検証", "")["changed"] is False and files(tmp_path) == before


def test_moving_a_missing_folder_or_with_wrong_input_is_refused(rig, tmp_path):
    r = rig()
    before = files(tmp_path)
    assert r.api.folder_move("北海道", "別")["code"] == "not_found"
    assert r.api.folder_move("検証", "北海道")["code"] == "not_found"
    assert r.api.folder_move("a//b", "別")["code"] == "invalid_input" and r.api.folder_move("検証", "a//b")["code"] == "invalid_input"
    assert r.api.folder_move(1, "別")["code"] == "invalid_input" and r.api.folder_move("検証", None)["code"] == "invalid_input"  # type: ignore[arg-type]
    assert files(tmp_path) == before


def test_a_folder_move_is_refused_when_there_is_no_audit_log_place_and_writes_nothing(rig, tmp_path):
    r = rig(audit_file=None)
    before = (tmp_path / "settings" / "devices.json").read_bytes()
    result = r.api.folder_move("検証", "別")
    assert result["ok"] is False and result["code"] == "audit_unavailable"
    assert (tmp_path / "settings" / "devices.json").read_bytes() == before


def test_a_move_that_lowers_safety_shows_the_lowering_and_the_marked_rows_in_the_same_confirm(rig, tmp_path):
    r = rig()
    path = r.api._devices_file
    devices = load_devices(path)
    devices.folder(("別",)).must_approve = {**devices.folder(("別",)).must_approve, "dangerous": False}  # type: ignore[union-attr]
    save_devices(path, devices)
    confirm_file_values(tmp_path, devices_file=path)
    result = r.api.folder_move("検証", "別")
    assert result["confirm"] is True and result["folder_moves"]
    [lowering] = result["lowerings"]
    assert lowering["warning"] and "sw-a" in lowering["devices"]
    rows = [row for move in result["moves"] for row in move["rows"] if row["label"] == "承認必須「危険」"]
    assert rows and all(row["lowered"] for row in rows)


def test_a_folder_move_of_an_empty_folder_is_still_confirmed(rig, tmp_path):
    r = rig()
    r.api.folder_add("", "空")
    confirm_file_values(tmp_path, devices_file=r.api._devices_file)
    result = r.api.folder_move("空", "別")
    assert result["confirm"] is True and result["folder_moves"] == [{"from": "空", "to": "別/空", "device_count": 0}]
    assert result["moves"] == [] and result["lowerings"] == []  # 効く設定は何も変わらなくても、確認は出す
    assert r.api.protected_apply(result["token"])["folders_moved"] == [["空", "別/空"]]


def test_dragging_a_device_calls_the_device_door_with_only_the_folder_and_is_confirmed_like_a_move(rig, tmp_path):
    r = rig()
    result = r.api.device_save("sw-a", {"folder": "別"})
    assert result["confirm"] is True and result["folder_moves"] == [] and [m["device"] for m in result["moves"]] == ["sw-a"]
    r.api.protected_apply(result["token"])
    assert devices_of(r).find_device("sw-a").folder == ("別",)
    assert "folder_moved" not in audit_kinds(tmp_path)  # 機器の移動では、フォルダの移動の記録は書かない
    assert audit_payloads(tmp_path, "protected_setting_changed")[-1] == {
        "place": "device:sw-a", "setting": "folder", "before": "検証", "after": "別"}
    same = r.api.device_save("sw-b", {"folder": "別"})  # 今のフォルダへ落としたときは、何もしない
    assert same["applied"] is True and same["changed"] is False


def test_an_open_tab_of_a_device_inside_a_moved_folder_is_told_and_stays_open(rig, tmp_path, servers):
    server = servers()
    r = rig([make("sw-a", host="127.0.0.1", port=server.port, kind="telnet"), make("sw-b", ("別",), host="192.0.2.12")])
    opened = r.api.connect({"device_name": "sw-a", "columns": 80, "rows": 24})
    assert opened["ok"] is True
    gen = opened["generation"]
    result = r.api.folder_move("検証", "別")
    applied = r.api.protected_apply(result["token"])
    assert applied["ok"] is True and applied["notified"] == 1
    assert wait_for(lambda: [e for e in r.screen.of("notice") if e["code"] == "device_edited"])
    [event] = [e for e in r.screen.of("notice") if e["code"] == "device_edited"]
    assert event["gen"] == gen and event["message"] == DEVICE_EDITED_NOTICE and "renamed_to" not in event
    assert gen in r.api._opened  # つないだままの接続は変えない
    r.api.disconnect(gen)


def test_the_folder_move_reaches_devices_json_only_through_the_confirmed_plan(rig, tmp_path):
    r = rig()
    r.api.folder_move("検証", "別")  # 計画だけ（札を使わない）
    assert len(r.api._plans) == 1
    assert devices_of(r).folder(("検証",)) is not None
    token = next(iter(r.api._plans))
    assert isinstance(r.api._plans[token], change.ChangePlan) and r.api._plans[token].folder_moves


def test_a_stale_plan_is_refused_when_the_file_changed_after_the_confirm_was_shown(rig, tmp_path):
    r = rig()
    result = r.api.folder_move("検証", "別")
    devices = devices_of(r)
    devices.devices.append(make("late1", ("別",), host="192.0.2.99"))
    save_devices(r.api._devices_file, devices)
    after = files(tmp_path)
    applied = r.api.protected_apply(result["token"])
    assert applied["ok"] is False and applied["code"] == "stale" and files(tmp_path) == after
