"""REQ-98：AI の欄から頼める、機器・フォルダの変更の8つの操作の型（``parts/app_ops.py``）。要る欄・要らない欄・値の型・制御文字・新しい値が無い編集。"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from commandpilot.parts import app_ops
from commandpilot.parts.app_ops import AppAction

NEW_OPS = (
    app_ops.EDIT_DEVICE, app_ops.DUPLICATE_DEVICE, app_ops.MOVE_DEVICES, app_ops.DELETE_DEVICES,
    app_ops.ADD_FOLDER, app_ops.RENAME_FOLDER, app_ops.MOVE_FOLDER, app_ops.DELETE_FOLDER,
)


def good(op: str, **values):
    return AppAction(op=op, **values)


def bad(op: str, **values) -> str:
    with pytest.raises(ValidationError) as caught:
        AppAction(op=op, **values)
    return str(caught.value)


def test_the_eight_new_operations_are_category_c_and_the_undo_keeps_its_name():
    for op in NEW_OPS:
        assert app_ops.category_of(op) == app_ops.CATEGORY_C
        assert op in app_ops.LIST_CHANGE_OPS
    assert app_ops.UNDO_REGISTRATION in app_ops.LIST_CHANGE_OPS and app_ops.REGISTER_DEVICES in app_ops.LIST_CHANGE_OPS
    assert "変更" in app_ops.OPS[app_ops.UNDO_REGISTRATION].meaning
    assert not set(NEW_OPS) & {app_ops.CONNECT, app_ops.SWITCH_TAB}


def test_there_is_no_field_for_passwords_or_keys_or_folder_permissions():
    fields = {field for op in NEW_OPS for field in app_ops.OPS[op].fields}
    assert not {"password", "passphrase", "key", "private_key", "llm_profiles", "must_approve", "memo"} & fields
    for extra in ("password", "memo", "llm_profiles"):
        with pytest.raises(ValidationError):
            AppAction.model_validate({"op": app_ops.EDIT_DEVICE, "devices": [1], "count": "one", "host": "192.0.2.1", extra: "x"})


# ---------------------------------------------------------------- 編集


def test_edit_device_needs_devices_and_count_and_at_least_one_new_value():
    action = good(app_ops.EDIT_DEVICE, devices=[1], count="one", host="192.0.2.21")
    assert action.host == "192.0.2.21"
    assert app_ops.MSG_MISSING_FIELD in bad(app_ops.EDIT_DEVICE, count="one", host="192.0.2.21")
    assert app_ops.MSG_MISSING_FIELD in bad(app_ops.EDIT_DEVICE, devices=[1], host="192.0.2.21")
    assert app_ops.MSG_NO_NEW_VALUE in bad(app_ops.EDIT_DEVICE, devices=[1], count="one")


@pytest.mark.parametrize("field,value", [("new_name", "sw2"), ("host", "198.51.100.5"), ("port", 2222), ("kind", "telnet"), ("platform", "linux"), ("username", "ops"),
                                          ("credential", "lab-cred")])
def test_each_editable_field_alone_is_enough(field, value):
    assert getattr(good(app_ops.EDIT_DEVICE, devices=[1], count="one", **{field: value}), field) == value


def test_port_must_be_a_real_integer_and_kind_and_platform_only_known_values():
    for wrong in ("22", 22.0, True, "二十二"):
        with pytest.raises(ValidationError):
            AppAction.model_validate({"op": app_ops.EDIT_DEVICE, "devices": [1], "count": "one", "port": wrong})
    for wrong in ("rlogin", "SSH", ""):
        with pytest.raises(ValidationError):
            AppAction.model_validate({"op": app_ops.EDIT_DEVICE, "devices": [1], "count": "one", "kind": wrong})
    for wrong in ("junos", "Linux", "cisco"):
        with pytest.raises(ValidationError):
            AppAction.model_validate({"op": app_ops.EDIT_DEVICE, "devices": [1], "count": "one", "platform": wrong})
    for value in app_ops.KIND_VALUES:
        assert good(app_ops.EDIT_DEVICE, devices=[1], count="one", kind=value).kind == value
    for value in app_ops.PLATFORM_VALUES:
        assert good(app_ops.EDIT_DEVICE, devices=[1], count="one", platform=value).platform == value


def test_edit_does_not_take_folder_fields_move_is_the_way_to_change_the_folder():
    assert app_ops.MSG_UNKNOWN_FIELD in bad(app_ops.EDIT_DEVICE, devices=[1], count="one", host="192.0.2.1", folder=2)
    assert app_ops.MSG_UNKNOWN_FIELD in bad(app_ops.EDIT_DEVICE, devices=[1], count="one", host="192.0.2.1", folder_name="東京")


@pytest.mark.parametrize("field", ["new_name", "host", "username", "credential"])
@pytest.mark.parametrize("text", ["a\nb", "a\tb", "a\x00b", "a​b", "a b", "x" * 201, "   ", ""])
def test_text_values_reject_control_characters_blank_and_too_long(field, text):
    assert app_ops.MSG_BAD_TEXT in bad(app_ops.EDIT_DEVICE, devices=[1], count="one", **{field: text})


def test_numbers_must_be_positive_integers():
    assert app_ops.MSG_BAD_NUMBER in bad(app_ops.EDIT_DEVICE, devices=[0], count="one", host="192.0.2.1")
    with pytest.raises(ValidationError):
        AppAction.model_validate({"op": app_ops.EDIT_DEVICE, "devices": ["1"], "count": "one", "host": "192.0.2.1"})
    with pytest.raises(ValidationError):
        AppAction.model_validate({"op": app_ops.MOVE_DEVICES, "devices": [1], "count": "one", "folder": "2"})
    assert app_ops.MSG_BAD_NUMBER in bad(app_ops.MOVE_DEVICES, devices=[1], count="one", folder=0)
    assert app_ops.MSG_BAD_NUMBER in bad(app_ops.MOVE_FOLDER, folder=1, to_folder=-1)


# ---------------------------------------------------------------- 複製


def test_duplicate_needs_one_device_and_a_new_name_and_host_is_optional():
    assert good(app_ops.DUPLICATE_DEVICE, devices=[1], new_name="web02").host is None
    assert good(app_ops.DUPLICATE_DEVICE, devices=[1], new_name="web02", host="198.51.100.22").host == "198.51.100.22"
    assert app_ops.MSG_MISSING_FIELD in bad(app_ops.DUPLICATE_DEVICE, devices=[1])
    assert app_ops.MSG_MISSING_FIELD in bad(app_ops.DUPLICATE_DEVICE, new_name="web02")
    assert app_ops.MSG_ONE_DEVICE in bad(app_ops.DUPLICATE_DEVICE, devices=[1, 2], new_name="web02")
    assert app_ops.MSG_UNKNOWN_FIELD in bad(app_ops.DUPLICATE_DEVICE, devices=[1], new_name="web02", port=22)
    assert app_ops.MSG_UNKNOWN_FIELD in bad(app_ops.DUPLICATE_DEVICE, devices=[1], new_name="web02", count="one")


# ---------------------------------------------------------------- 移動・削除


def test_move_devices_takes_exactly_one_of_folder_number_or_name():
    assert good(app_ops.MOVE_DEVICES, devices=[1, 2], count="many", folder=3).folder == 3
    assert good(app_ops.MOVE_DEVICES, devices=[1], count="one", folder_name="検証").folder_name == "検証"
    assert app_ops.MSG_FOLDER_CHOICE in bad(app_ops.MOVE_DEVICES, devices=[1], count="one")
    assert app_ops.MSG_FOLDER_CHOICE in bad(app_ops.MOVE_DEVICES, devices=[1], count="one", folder=3, folder_name="検証")
    assert app_ops.MSG_MISSING_FIELD in bad(app_ops.MOVE_DEVICES, count="one", folder=3)
    assert app_ops.MSG_UNKNOWN_FIELD in bad(app_ops.MOVE_DEVICES, devices=[1], count="one", folder=3, host="192.0.2.1")


def test_delete_devices_needs_devices_and_count_only():
    assert good(app_ops.DELETE_DEVICES, devices=[2], count="one").devices == [2]
    assert app_ops.MSG_MISSING_FIELD in bad(app_ops.DELETE_DEVICES, devices=[2])
    assert app_ops.MSG_MISSING_FIELD in bad(app_ops.DELETE_DEVICES, count="one")
    assert app_ops.MSG_UNKNOWN_FIELD in bad(app_ops.DELETE_DEVICES, devices=[2], count="one", folder=1)


# ---------------------------------------------------------------- フォルダ


def test_add_folder_needs_a_new_name_and_the_parent_may_be_omitted_or_chosen_once():
    assert good(app_ops.ADD_FOLDER, new_name="予備").folder is None  # 最上位
    assert good(app_ops.ADD_FOLDER, new_name="予備", folder=2).folder == 2
    assert good(app_ops.ADD_FOLDER, new_name="予備", folder_name="東京").folder_name == "東京"
    assert app_ops.MSG_MISSING_FIELD in bad(app_ops.ADD_FOLDER, folder=2)
    assert app_ops.MSG_FOLDER_CHOICE in bad(app_ops.ADD_FOLDER, new_name="予備", folder=2, folder_name="東京")
    assert app_ops.MSG_UNKNOWN_FIELD in bad(app_ops.ADD_FOLDER, new_name="予備", to_folder=1)


def test_rename_folder_needs_a_target_and_a_new_name():
    assert good(app_ops.RENAME_FOLDER, folder=2, new_name="関東").new_name == "関東"
    assert good(app_ops.RENAME_FOLDER, folder_name="東京", new_name="関東").folder_name == "東京"
    assert app_ops.MSG_FOLDER_CHOICE in bad(app_ops.RENAME_FOLDER, new_name="関東")
    assert app_ops.MSG_FOLDER_CHOICE in bad(app_ops.RENAME_FOLDER, folder=2, folder_name="東京", new_name="関東")
    assert app_ops.MSG_MISSING_FIELD in bad(app_ops.RENAME_FOLDER, folder=2)
    assert app_ops.MSG_BAD_TEXT in bad(app_ops.RENAME_FOLDER, folder=2, new_name="関\n東")


def test_move_folder_needs_a_target_and_the_destination_may_be_omitted():
    assert good(app_ops.MOVE_FOLDER, folder=3).to_folder is None  # 最上位へ
    assert good(app_ops.MOVE_FOLDER, folder=3, to_folder=1).to_folder == 1
    assert good(app_ops.MOVE_FOLDER, folder_name="支社", to_folder_name="大阪").to_folder_name == "大阪"
    assert app_ops.MSG_FOLDER_CHOICE in bad(app_ops.MOVE_FOLDER)
    assert app_ops.MSG_FOLDER_CHOICE in bad(app_ops.MOVE_FOLDER, folder=3, to_folder=1, to_folder_name="大阪")
    assert app_ops.MSG_UNKNOWN_FIELD in bad(app_ops.MOVE_FOLDER, folder=3, new_name="x")


def test_delete_folder_needs_a_target_only():
    assert good(app_ops.DELETE_FOLDER, folder=4).folder == 4
    assert good(app_ops.DELETE_FOLDER, folder_name="旧拠点").folder_name == "旧拠点"
    assert app_ops.MSG_FOLDER_CHOICE in bad(app_ops.DELETE_FOLDER)
    assert app_ops.MSG_FOLDER_CHOICE in bad(app_ops.DELETE_FOLDER, folder=4, folder_name="旧拠点")
    assert app_ops.MSG_UNKNOWN_FIELD in bad(app_ops.DELETE_FOLDER, folder=4, devices=[1])


def test_folder_name_may_be_a_path_and_control_characters_are_refused():
    assert good(app_ops.DELETE_FOLDER, folder_name="東京/本社").folder_name == "東京/本社"
    assert app_ops.MSG_BAD_TEXT in bad(app_ops.DELETE_FOLDER, folder_name="東京\n本社")
    assert app_ops.MSG_BAD_TEXT in bad(app_ops.MOVE_FOLDER, folder=1, to_folder_name="a​b")


# ---------------------------------------------------------------- 文・対象

def test_lines_and_targets_never_contain_names_or_values():
    assert app_ops.line_of(app_ops.DELETE_DEVICES, count="3") == "3 台を削除しました"
    assert app_ops.line_of(app_ops.DELETE_FOLDER) == "フォルダを削除しました"
    action = good(app_ops.MOVE_DEVICES, devices=[1, 2], count="many", folder=3)
    assert app_ops.target_text(action) == "devices=1,2 count=many folder=3"
    assert app_ops.target_text(good(app_ops.MOVE_FOLDER, folder=3, to_folder=1)) == "folder=3 to_folder=1"
    named = good(app_ops.RENAME_FOLDER, folder_name="秘密の名前", new_name="別の名前")
    assert "秘密" not in app_ops.target_text(named) and "別の" not in app_ops.target_text(named)
    host = good(app_ops.EDIT_DEVICE, devices=[1], count="one", host="203.0.113.9", username="ops")
    assert "203.0.113.9" not in app_ops.target_text(host) and "ops" not in app_ops.target_text(host)
