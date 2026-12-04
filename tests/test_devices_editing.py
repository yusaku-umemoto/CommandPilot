"""機器一覧を画面で直す処理（REQ-28。settings/devices/editing.py）：欄の確かめ・機器の足す／直す／消す／複製・フォルダの操作。値はすべて架空。

計算だけの部品なので、ファイルは使わない（渡した機器一覧を直さず、直した写しと「何が起きたか」を返すことも確かめる）。
"""

from __future__ import annotations

import copy

import pytest

from commandpilot.settings.devices import editing, model
from commandpilot.settings.devices.model import INHERIT, DeviceList, LoginPrompts
from tests.protected_support import make_device, sample_devices


def raw(**changes) -> dict:
    base = {"name": "new1", "host": "192.0.2.50", "kind": "ssh", "port": "22", "username": "admin", "encoding": "utf-8",
            "hostname": "", "folder": "東京/本社"}
    base.update(changes)
    return base


def fails(devices: DeviceList, fields: dict, **kw) -> dict[str, str]:
    with pytest.raises(editing.EditError) as info:
        editing.parse_device(fields, devices, **kw)
    assert info.value.code == "invalid_input"
    return info.value.errors


# ---- 欄の確かめ ----


def test_every_wrong_field_is_returned_at_once_with_its_own_reason():
    errors = fails(sample_devices(), raw(name="", host="", port="70000", encoding="latin-1", folder="どこか"))
    assert set(errors) == {"name", "host", "port", "encoding", "folder"}
    assert errors["name"] == "機器名は空にできません" and errors["host"] == "ホストは空にできません"
    assert errors["port"] == "ポートは 1〜65535 にしてください" and "どれかにしてください" in errors["encoding"]
    assert errors["folder"] == "そのフォルダは機器一覧にありません"


def test_text_inputs_are_read_like_the_table_import_and_native_values_are_accepted_too():
    device = editing.parse_device(raw(port="2222", keepalive="45", jump_hosts="hq1, core1", legacy_ssh="はい",
                                      key_file=" ~/.ssh/id_ed25519 ", hostname=" sw.example.test "), sample_devices())
    assert (device.port, device.keepalive, device.jump_hosts, device.legacy_ssh) == (2222, 45, ("hq1", "core1"), True)
    assert device.key_file == "~/.ssh/id_ed25519" and device.hostname == "sw.example.test"
    native = editing.parse_device(raw(port=2200, keepalive=0, jump_hosts=["hq1"], legacy_ssh=False), sample_devices())
    assert (native.port, native.keepalive, native.jump_hosts, native.legacy_ssh) == (2200, 0, ("hq1",), False)
    assert fails(sample_devices(), raw(port="22a"))["port"] == "ポートは整数にしてください"
    assert "整数" in fails(sample_devices(), raw(port=True))["port"]
    assert "踏み台" in fails(sample_devices(), raw(jump_hosts="a,,b"))["jump_hosts"]


def test_fields_that_do_not_fit_the_kind_go_back_to_the_default_so_the_kind_can_be_switched():
    serial = editing.parse_device(raw(kind="serial", host="COM3", port="115200", key_file="~/k", jump_hosts="hq1",
                                      legacy_ssh=True, parity="even", flow_control="rtscts"), sample_devices())
    assert (serial.key_file, serial.jump_hosts, serial.legacy_ssh) == (None, (), False)
    assert (serial.parity, serial.flow_control, serial.port) == ("even", "rtscts", 115200)
    ssh = editing.parse_device(raw(parity="odd", data_bits="7", stop_bits="2", flow_control="xonxoff", dtr=False, rts=False),
                               sample_devices())
    assert (ssh.data_bits, ssh.parity, ssh.stop_bits, ssh.flow_control, ssh.dtr, ssh.rts) == (8, "none", 1, "none", True, True)


def test_the_kind_that_cannot_be_read_gives_only_the_kind_error():
    assert list(fails(sample_devices(), raw(kind="ftp", port="x", host=""))) == ["kind"]  # 方式に頼る欄（ホスト・ポート）は確かめない


def test_serial_fields_are_checked_like_the_file_reader():
    errors = fails(sample_devices(), raw(kind="serial", host="COM3", port="9600", data_bits="9", parity="x", stop_bits="3",
                                         flow_control="rtscts", rts="オフ"))
    assert set(errors) == {"data_bits", "parity", "stop_bits", "rts"}
    assert "RTS/CTS" in errors["rts"]


def test_the_name_must_not_repeat_ignoring_case_except_for_the_device_being_edited():
    devices = sample_devices()
    assert "同じ名前" in fails(devices, raw(name="CORE1"))["name"]
    editing.parse_device(raw(name="CORE1", host="192.0.2.11"), devices, original="core1")  # 自分自身の名前の大文字小文字は直せる
    assert "同じ名前" in fails(devices, raw(name="hq1"), original="core1")["name"]


def test_the_credential_is_checked_for_its_shape_only_and_blank_means_none():
    devices = sample_devices()
    assert editing.parse_device(raw(credential="  "), devices).credential is None
    assert editing.parse_device(raw(credential="lab-admin"), devices).credential == "lab-admin"
    assert "credential" in fails(devices, raw(credential="bad name!"))


def test_login_prompts_come_one_per_line_and_are_checked_like_the_file_reader():
    devices = sample_devices()
    device = editing.parse_device(raw(login_username="Login:\r\n\n  \nUser name:", login_password=["Password:"]), devices)
    assert device.login_prompts == LoginPrompts(("Login:", "User name:"), ("Password:",))
    errors = fails(devices, raw(login_username="(", login_password=".*"))
    assert set(errors) == {"login_username", "login_password"}
    assert "正規表現" in errors["login_username"] and "どの行にも当たる" in errors["login_password"]
    many = "\n".join(f"p{i}:" for i in range(model.MAX_LOGIN_PATTERNS + 1))
    assert "個まで" in fails(devices, raw(login_username=many))["login_username"]


def test_an_unknown_field_is_an_error_and_missing_fields_keep_the_edited_devices_values():
    devices = sample_devices()
    assert "login" in fails(devices, raw(login="x"))
    result = editing.update_device(devices, "core1", {"host": "192.0.2.99"})
    assert result.devices.find_device("core1").host == "192.0.2.99"
    assert result.devices.find_device("core1").username == "admin" and result.devices.find_device("core1").folder == ("東京", "本社", "コア")


# ---- 機器の足す・直す・消す ----


def test_adding_a_device_returns_a_copy_and_leaves_the_original_alone():
    devices = sample_devices()
    snapshot = copy.deepcopy(devices)
    result = editing.add_device(devices, raw())
    assert devices == snapshot and result.devices is not devices
    assert [d.name for d in result.devices.devices] == ["core1", "hq1", "osaka1", "new1"]
    assert result.change.added == ("new1",) and result.change.removed == ()
    assert result.devices.find_device("new1").folder == ("東京", "本社")


def test_editing_a_device_changes_only_that_device_and_records_nothing_when_nothing_changed():
    devices = sample_devices()
    result = editing.update_device(devices, "hq1", {"host": "192.0.2.77", "port": "2222"})
    assert result.devices.find_device("hq1").host == "192.0.2.77" and result.devices.find_device("hq1").port == 2222
    assert result.devices.find_device("core1") == devices.find_device("core1")
    assert result.change.edited == (("hq1", "hq1"),) and result.change.moved == () and result.change.renamed == ()
    same = editing.update_device(devices, "hq1", editing.device_to_raw(devices.find_device("hq1")))
    assert same.change.empty and same.devices == devices


def test_editing_an_unknown_device_is_refused():
    with pytest.raises(editing.EditError) as info:
        editing.update_device(sample_devices(), "nope", {"host": "192.0.2.1"})
    assert info.value.code == "not_found"


def test_moving_a_device_is_described_with_the_old_and_the_new_folder():
    result = editing.update_device(sample_devices(), "core1", {"folder": "大阪"})
    assert result.change.moved == (("core1", ("東京", "本社", "コア"), ("大阪",)),)
    assert result.devices.find_device("core1").folder == ("大阪",)


def test_renaming_a_device_rewrites_the_jump_references_in_the_other_devices():
    devices = sample_devices()
    devices.devices.append(make_device("edge1", ("大阪",), jump_hosts=("core1", "hq1")))
    result = editing.update_device(devices, "core1", {"name": "core-main"})
    assert result.change.renamed == (("core1", "core-main"),) and result.change.jump_rewritten == ("edge1",)
    assert result.devices.find_device("edge1").jump_hosts == ("core-main", "hq1")
    assert result.devices.find_device("core1") is None and result.devices.find_device("core-main") is not None


def test_a_device_used_as_a_jump_host_cannot_be_removed_and_the_users_are_named():
    devices = sample_devices()
    devices.devices.append(make_device("edge1", ("大阪",), jump_hosts=("hq1",)))
    with pytest.raises(editing.EditError) as info:
        editing.remove_device(devices, "HQ1")
    assert info.value.code == "in_use" and info.value.extra["used_by"] == ["edge1"] and "edge1" in info.value.message
    result = editing.remove_device(devices, "edge1")
    assert result.change.removed == ("edge1",) and result.devices.find_device("edge1") is None
    assert editing.jump_users(devices, "hq1") == ("edge1",)


def test_removing_a_device_reports_the_login_prompts_that_go_away():
    devices = sample_devices()
    devices.devices[0] = make_device("core1", ("東京", "本社", "コア"), login_prompts=LoginPrompts(("Login:",), ()))
    result = editing.remove_device(devices, "core1")
    [item] = result.change.prompts
    assert (item.device, item.before.username, item.after) == ("core1", ("Login:",), LoginPrompts())


def test_a_switch_from_ssh_to_serial_can_be_saved_and_drops_the_ssh_only_fields():
    devices = sample_devices()
    devices.devices[1] = make_device("hq1", ("東京", "本社"), key_file="~/k", jump_hosts=("osaka1",), legacy_ssh=True)
    result = editing.update_device(devices, "hq1", {"kind": "serial", "host": "COM4", "port": "9600"})
    hq = result.devices.find_device("hq1")
    assert (hq.kind, hq.key_file, hq.jump_hosts, hq.legacy_ssh) == ("serial", None, (), False)


# ---- 複製 ----


def test_a_duplicate_has_every_field_of_the_original_except_the_name_and_goes_into_the_same_folder():
    devices = sample_devices()
    devices.devices[0] = make_device("core1", ("東京", "本社", "コア"), host="192.0.2.11", key_file="~/k", jump_hosts=("hq1",),
                                     keepalive=10, credential="lab-admin", enter="CRLF", backspace="BS",
                                     login_prompts=LoginPrompts(("Login:",), ("Password:",)))
    result = editing.duplicate_device(devices, "core1", "core1-copy")
    original, copy_ = devices.devices[0], result.devices.find_device("core1-copy")
    assert copy_ is not None and copy_.name == "core1-copy"
    assert copy_.__class__(**{**copy_.__dict__, "name": "core1"}) == original
    assert copy_.folder == original.folder and result.change.added == ("core1-copy",)
    assert [item.after for item in result.change.prompts] == [original.login_prompts]  # 新しい機器の聞く形は「足す」扱い


def test_a_duplicate_needs_a_new_name_that_is_not_taken_and_a_known_original():
    devices = sample_devices()
    with pytest.raises(editing.EditError) as info:
        editing.duplicate_device(devices, "core1", "HQ1")
    assert info.value.code == "invalid_input" and "name" in info.value.errors
    with pytest.raises(editing.EditError) as info:
        editing.duplicate_device(devices, "core1", "  ")
    assert "name" in info.value.errors
    with pytest.raises(editing.EditError) as info:
        editing.duplicate_device(devices, "nope", "x")
    assert info.value.code == "not_found"


# ---- フォルダ ----


def test_a_new_folder_inherits_every_protected_setting():
    result = editing.add_folder(sample_devices(), ("東京",), "名古屋")
    folder = result.devices.folder(("東京", "名古屋"))
    assert folder is not None and result.change.folders_added == (("東京", "名古屋"),)
    assert folder.llm_profiles == model.PERMISSION_INHERIT and folder.must_approve == dict.fromkeys(model.MUST_APPROVE_ITEMS, INHERIT)
    assert folder.host_key_auto_accept == INHERIT and folder.login_prompts is None and folder.commands == ()
    top = editing.add_folder(sample_devices(), (), "福岡")
    assert [f.name for f in top.devices.roots] == ["東京", "大阪", "福岡"]


@pytest.mark.parametrize("parent, name, code", [(("東京",), "本社", "duplicate"), ((), "東京", "duplicate"),
                                                (("東京",), "", "invalid_input"), (("東京",), "a/b", "invalid_input"),
                                                (("北海道",), "札幌", "not_found")])
def test_a_folder_cannot_be_added_with_a_taken_or_wrong_name_or_a_missing_parent(parent, name, code):
    with pytest.raises(editing.EditError) as info:
        editing.add_folder(sample_devices(), parent, name)
    assert info.value.code == code
    if code != "not_found":
        assert "name" in info.value.errors


def test_renaming_a_folder_renames_the_folders_below_and_the_folder_fields_of_the_devices_inside():
    devices = sample_devices()
    result = editing.rename_folder(devices, ("東京",), "関東")
    assert [f.name for f in result.devices.roots] == ["関東", "大阪"]
    assert result.devices.find_device("core1").folder == ("関東", "本社", "コア")
    assert result.devices.find_device("hq1").folder == ("関東", "本社") and result.devices.find_device("osaka1").folder == ("大阪",)
    assert result.change.folders_renamed == ((("東京",), ("関東",)), (("東京", "本社"), ("関東", "本社")),
                                             (("東京", "本社", "コア"), ("関東", "本社", "コア")),
                                             (("東京", "支社"), ("関東", "支社")))
    assert devices.find_device("core1").folder == ("東京", "本社", "コア")  # 元は直さない


def test_a_folder_cannot_be_renamed_to_a_sibling_name_and_the_same_name_changes_nothing():
    with pytest.raises(editing.EditError) as info:
        editing.rename_folder(sample_devices(), ("東京", "支社"), "本社")
    assert info.value.code == "duplicate"
    with pytest.raises(editing.EditError) as info:
        editing.rename_folder(sample_devices(), ("東京", "支社"), "a/b")
    assert info.value.code == "invalid_input"
    assert editing.rename_folder(sample_devices(), ("東京", "支社"), "支社").change.empty


# ---- フォルダを別のフォルダの中へ移す（REQ-30）----


def test_moving_a_folder_moves_the_folders_and_devices_inside_and_fixes_the_folder_fields():
    devices = sample_devices()
    result = editing.move_folder(devices, ("東京", "本社"), ("大阪",))
    assert [f.name for f in result.devices.roots] == ["東京", "大阪"]
    assert [f.name for f in result.devices.folder(("東京",)).children] == ["支社"]
    assert [f.name for f in result.devices.folder(("大阪", "本社")).children] == ["コア"]  # 子のフォルダごと移る
    assert result.devices.find_device("core1").folder == ("大阪", "本社", "コア")
    assert result.devices.find_device("hq1").folder == ("大阪", "本社") and result.devices.find_device("osaka1").folder == ("大阪",)
    assert result.change.folders_moved == ((("東京", "本社"), ("大阪", "本社")),
                                           (("東京", "本社", "コア"), ("大阪", "本社", "コア")))  # 先頭が移したフォルダ自身
    assert result.change.moved == (("core1", ("東京", "本社", "コア"), ("大阪", "本社", "コア")),
                                   ("hq1", ("東京", "本社"), ("大阪", "本社")))
    assert result.change.edited == (("core1", "core1"), ("hq1", "hq1"))  # つないでいるタブに知らせる対象
    assert devices.find_device("core1").folder == ("東京", "本社", "コア") and devices.folder(("東京", "本社")) is not None  # 元は直さない


def test_a_folder_can_move_to_the_top_level_and_into_a_deeper_folder():
    top = editing.move_folder(sample_devices(), ("東京", "本社", "コア"), ())
    assert [f.name for f in top.devices.roots] == ["東京", "大阪", "コア"] and top.devices.find_device("core1").folder == ("コア",)
    assert top.devices.folder(("東京", "本社")).children == []
    deep = editing.move_folder(sample_devices(), ("大阪",), ("東京", "本社", "コア"))
    assert deep.devices.find_device("osaka1").folder == ("東京", "本社", "コア", "大阪")
    assert [f.name for f in deep.devices.roots] == ["東京"]


def test_the_registered_commands_and_the_saved_settings_of_a_folder_move_with_it():
    from commandpilot.settings.registered.model import RegisteredCommand

    devices = sample_devices()
    folder = devices.folder(("東京", "本社"))
    folder.commands = (RegisteredCommand(name="show-ver", body="show version"),)
    folder.must_approve = {**folder.must_approve, "dangerous": False}
    folder.host_key_auto_accept = True
    result = editing.move_folder(devices, ("東京", "本社"), ("大阪",))
    moved = result.devices.folder(("大阪", "本社"))
    assert [c.name for c in moved.commands] == ["show-ver"] and moved.must_approve["dangerous"] is False
    assert moved.host_key_auto_accept is True and [c.name for c in moved.children] == ["コア"]


def test_a_folder_cannot_move_into_itself_or_below_itself():
    for target in (("東京",), ("東京", "本社"), ("東京", "本社", "コア")):
        with pytest.raises(editing.EditError) as info:
            editing.move_folder(sample_devices(), ("東京",), target)
        assert info.value.code == "invalid_input"
    with pytest.raises(editing.EditError) as info:
        editing.move_folder(sample_devices(), ("東京", "本社"), ("東京", "本社", "コア"))  # 自分の子の中へも入れない
    assert info.value.code == "invalid_input"


def test_a_folder_move_is_refused_when_the_target_has_a_folder_with_the_same_name():
    devices = sample_devices()
    devices.folder(("大阪",)).children.append(model.Folder("本社"))
    with pytest.raises(editing.EditError) as info:
        editing.move_folder(devices, ("東京", "本社"), ("大阪",))
    assert info.value.code == "duplicate" and "name" in info.value.errors
    top = sample_devices()
    top.roots.append(model.Folder("コア"))
    with pytest.raises(editing.EditError) as info:
        editing.move_folder(top, ("東京", "本社", "コア"), ())  # 最上位にも同じ名前がある
    assert info.value.code == "duplicate"


def test_dropping_a_folder_on_its_current_parent_does_nothing():
    devices = sample_devices()
    for path, parent in ((("東京", "本社"), ("東京",)), (("東京",), ())):
        result = editing.move_folder(devices, path, parent)
        assert result.change.empty and result.devices == devices


def test_moving_a_missing_folder_or_to_a_missing_folder_is_not_found():
    for path, parent in ((("北海道",), ("大阪",)), (("東京", "本社"), ("北海道",))):
        with pytest.raises(editing.EditError) as info:
            editing.move_folder(sample_devices(), path, parent)
        assert info.value.code == "not_found"


def test_a_folder_with_no_devices_moves_with_an_empty_device_list_in_the_change():
    result = editing.move_folder(sample_devices(), ("東京", "支社"), ("大阪",))
    assert result.change.moved == () and result.change.edited == () and result.change.folders_moved == ((("東京", "支社"), ("大阪", "支社")),)
    assert not result.change.empty
    assert result.devices.find_device("hq1").folder == ("東京", "本社") and result.devices.find_device("osaka1").folder == ("大阪",)


def test_a_folder_with_a_device_or_a_folder_inside_cannot_be_removed_and_the_remains_are_counted():
    devices = sample_devices()
    with pytest.raises(editing.EditError) as info:
        editing.remove_folder(devices, ("東京",))
    assert info.value.code == "not_empty" and (info.value.extra["devices"], info.value.extra["folders"]) == (2, 3)
    with pytest.raises(editing.EditError) as info:
        editing.remove_folder(devices, ("東京", "本社", "コア"))
    assert (info.value.extra["devices"], info.value.extra["folders"]) == (1, 0)
    assert editing.folder_contents(devices, ("東京", "支社")) == (0, 0)


def test_the_editing_and_placement_modules_only_calculate_and_never_write_a_file_or_the_audit_log():
    """機器一覧を直す処理と、監査ログに残す中身を決める処理は、計算だけ。書く口は safety/protected/change.py だけ（devices.json を書く口を増やさない）。"""
    import ast
    from pathlib import Path

    root = Path(__file__).resolve().parents[1] / "src" / "commandpilot"
    forbidden = {"save_devices", "save_config", "record", "open", "write_text", "write_bytes", "replace", "mkstemp", "fsync",
                 "update_folder_commands", "unlink", "mkdir", "rename"}
    for relative in ("settings/devices/editing.py", "safety/protected/placement.py"):
        tree = ast.parse((root / relative).read_text("utf-8"))
        called = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                func = node.func
                called.add(func.id if isinstance(func, ast.Name) else func.attr if isinstance(func, ast.Attribute) else "")
            if isinstance(node, ast.ImportFrom):
                called.update(alias.name for alias in node.names if alias.name in {"save_devices", "save_config", "AuditLog"})
        # `dataclasses.replace` は計算（値を入れ替えた写しを作る）。ファイルの置き換え（os.replace）ではない
        assert (called & forbidden) <= {"replace"}, (relative, called & forbidden)
        assert "os" not in {alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}


def test_an_empty_folder_can_be_removed():
    result = editing.remove_folder(sample_devices(), ("東京", "支社"))
    assert result.change.folders_removed == (("東京", "支社"),)
    assert result.devices.folder(("東京", "支社")) is None and result.devices.folder(("東京", "本社")) is not None
    with pytest.raises(editing.EditError) as info:
        editing.remove_folder(sample_devices(), ("北海道",))
    assert info.value.code == "not_found"
