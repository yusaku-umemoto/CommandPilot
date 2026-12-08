"""AI の欄から頼む機器一覧の編集（REQ-98）の、見分けと解決（``flows/app_action.py``）：編集の言葉・フォルダの一覧（許可しているフォルダだけ・上限）・手元のフォルダの候補・
フォルダ番号の解決・初めの選び方。画面は開かない。値はすべて架空（アドレスは 192.0.2.0/24・198.51.100.0/24）。
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from commandpilot.flows import app_action as flow
from commandpilot.parts import app_ops
from commandpilot.parts.app_ops import AppAction
from tests.safety.gate.support import make_device

TESTS_DIR = Path(__file__).resolve().parent.parent


def device(name: str, folder: tuple[str, ...], host: str = "192.0.2.10"):
    return make_device(name, folder, host=host, platform="linux")


FOLDERS = [("東京",), ("東京", "本社"), ("東京", "支社"), ("大阪",), ("検証",), ("旧拠点",)]
OPEN_FOLDERS = {("東京",), ("東京", "本社"), ("東京", "支社"), ("大阪",)}


def folder_allowed(path) -> bool:
    return tuple(path) in OPEN_FOLDERS


DEVICES = [
    device("core-sw01", ("東京", "本社"), "192.0.2.11"),
    device("ap-tokyo-01", ("東京", "支社"), "192.0.2.21"),
    device("fw-osaka-01", ("大阪",), "198.51.100.31"),
    device("lab-sw01", ("検証",), "192.0.2.91"),
]


def allowed_device(item) -> bool:
    return tuple(item.folder) in OPEN_FOLDERS


# ---------------------------------------------------------------- 編集の言葉


@pytest.mark.parametrize("text", [
    "sw1 のホストを 192.0.2.21 に変えて",
    "web01 を複製して web02 にして",
    "大阪の機器を全部 検証 に移して",
    "旧拠点フォルダを消して",
    "東京フォルダの名前を関東に",
    "さっきの変更を戻して", "変更を取り消して", "さっきの削除を戻して", "移動を戻して",
    "機器一覧から web01 を消して", "機器一覧の fw01 を直して", "ap01 を機器一覧から削除して",
    "機器 web01 の名前を変えて", "機器を 検証 へ移動して", "東京の下に 予備 フォルダを作って",
    "ＳＷ１ のホストを 192.0.2.21 に変えて",  # 全角
])
def test_requests_about_editing_the_device_list_are_looked_at(text: str):
    assert flow.looks_like_list_edit_request(text) is True


@pytest.mark.parametrize("text", [
    "インターフェースの名前を変えて", "VLAN 10 を消して", "ユーザー ops を削除して", "ファイルを移して", "ログファイルを移動して",
    "ディスクの空きを調べて", "core-sw01 の状態を教えて", "ルーティングテーブルを見せて", "show ip route を実行して", "web01 の nginx が 502 を返す原因を調べて",
    "", "コアスイッチにつないで", "一時ファイルを削除して",
])
def test_investigation_sentences_and_other_deletions_do_not_hit_the_edit_words(text: str):
    assert flow.looks_like_list_edit_request(text) is False


def test_the_sentences_the_current_tests_ask_do_not_hit_the_edit_words():
    """今の試験が頼んでいる文（``ASK`` で始まる定数）に、編集の言葉は当たらない。新しい言葉が、今の試験の見分けを動かさない。"""
    found: list[str] = []
    for path in TESTS_DIR.rglob("*.py"):
        if path.name.endswith("req98.py") or path.name == "test_app_action.py":
            continue
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id.startswith("ASK") for t in node.targets):
                if isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
                    found.append(node.value.value)
    assert len(found) >= 10
    assert [text for text in found if flow.looks_like_list_edit_request(text)] == []


# ---------------------------------------------------------------- フォルダの一覧


def lists_with_folders(request: str = "旧拠点フォルダを消して", **more):
    return flow.build_lists(request, DEVICES, [], None, allowed_device, folders=FOLDERS, folder_allowed=folder_allowed, **more)


def test_only_folders_that_allow_the_profile_are_listed_in_path_order():
    lists = lists_with_folders()
    assert lists.folders == (("大阪",), ("東京",), ("東京", "支社"), ("東京", "本社"))
    assert ("検証",) not in lists.folders and ("旧拠点",) not in lists.folders  # 許可していないフォルダの名前は渡さない
    assert lists.folders_omitted == 0


def test_the_folder_list_is_empty_when_no_permission_function_is_given_so_the_old_calls_do_not_change():
    lists = flow.build_lists("つないで", DEVICES, [], None, allowed_device)
    assert lists.folders == () and lists.folders_omitted == 0
    assert flow.build_lists("つないで", DEVICES, [], None, allowed_device, folders=FOLDERS).folders == ()


def test_over_the_limit_the_folders_matching_the_request_stay_and_the_omitted_count_is_told():
    many = [(f"拠点{number:03d}",) for number in range(1, 251)] + [("特別拠点",)]
    lists = flow.build_lists("特別拠点を消して", [], [], None, lambda item: True, folders=many, folder_allowed=lambda path: True)
    assert len(lists.folders) == app_ops.MAX_FOLDERS == 200 and lists.folders_omitted == 51
    assert ("特別拠点",) in lists.folders
    assert list(lists.folders) == sorted(lists.folders)
    small = flow.build_lists("消して", [], [], None, lambda item: True, folders=many, folder_allowed=lambda path: True, max_folders=3)
    assert len(small.folders) == 3 and small.folders_omitted == 248


def test_the_folder_list_goes_into_the_input_with_numbers_from_one_and_only_the_allowed_paths():
    from commandpilot.parts.loader import load_part_by_name
    from commandpilot.parts.spec import PartPlaces

    lists = lists_with_folders()
    part = load_part_by_name(PartPlaces(), flow.PART_NAME)
    given = flow.build_input(part, request="旧拠点フォルダを消して", connected=False, lists=lists)
    dumped = given.model_dump() if hasattr(given, "model_dump") else dict(given)
    folders = dumped["folders"]
    assert [(item["number"], item["path"]) for item in folders] == [(1, "大阪"), (2, "東京"), (3, "東京/支社"), (4, "東京/本社")]
    assert "旧拠点" not in str(folders) and "検証" not in str(folders)


# ---------------------------------------------------------------- 手元のフォルダの候補


def test_a_folder_that_does_not_allow_the_profile_is_found_by_its_path_or_its_last_name_in_the_request():
    found = flow.local_folder_candidates("旧拠点フォルダを消して", FOLDERS, folder_allowed)
    assert found == (("旧拠点",),)
    assert flow.local_folder_candidates("検証フォルダの名前を変えて", FOLDERS, folder_allowed) == (("検証",),)
    assert flow.local_folder_candidates("コアを東京/本社 に移して", FOLDERS, folder_allowed) == ()  # 許可しているフォルダは、AI の一覧にある（手元では足さない）
    assert flow.local_folder_candidates("つないで", FOLDERS, folder_allowed) == ()


def test_local_folder_candidates_match_whole_words_for_ascii_names_and_ignore_width_and_case():
    folders = [("Lab",), ("Lab", "Core"), ("lab2",)]
    nothing = lambda path: False  # noqa: E731
    assert flow.local_folder_candidates("lab2 を消して", folders, nothing) == (("lab2",),)  # 「lab」を「lab2」に当てない
    assert flow.local_folder_candidates("ＬＡＢ フォルダを消して", folders, nothing) == (("Lab",),)
    assert ("Lab", "Core") in flow.local_folder_candidates("Lab/Core を消して", folders, nothing)  # 道で書けば、その道のフォルダも候補に入る


def test_local_folder_candidates_stop_at_twenty():
    folders = [(f"拠点{chr(0x4e00 + number)}",) for number in range(40)]
    request = " ".join(path[0] for path in folders)
    found = flow.local_folder_candidates(request, folders, lambda path: False)
    assert len(found) == flow.MAX_LOCAL_FOLDERS == 20


def test_folder_matches_by_path_or_last_name_in_path_order_whatever_the_permission():
    folders = [("東京", "本社"), ("大阪", "本社"), ("大阪",), ("東京",)]
    assert flow.folder_matches("本社", folders) == (("大阪", "本社"), ("東京", "本社"))
    assert flow.folder_matches("東京/本社", folders) == (("東京", "本社"),)
    assert flow.folder_matches("/東京/", folders) == (("東京",),)
    assert flow.folder_matches("ＴＯＫＹＯ", [("tokyo",)]) == (("tokyo",),)
    assert flow.folder_matches("", folders) == () and flow.folder_matches("  ", folders) == ()
    assert flow.folder_matches("名古屋", folders) == ()


@pytest.mark.parametrize(("request_text", "path", "expected"), [
    ("旧拠点フォルダを消して", ("旧拠点",), True),
    ("旧拠点 を消して", ("旧拠点",), True),
    ("旧拠点ルーターを消して", ("旧拠点",), False),  # 長い言葉の一部
    ("東京/本社 フォルダの名前を変えて", ("東京", "本社"), True),
    ("本社フォルダの名前を変えて", ("東京", "本社"), False),  # 道の一部だけでは決めない
    ("lab を消して", ("lab2",), False),
    ("lab2 を消して", ("lab2",), True),
    ("ＬＡＢ２ を消して", ("lab2",), True),
])
def test_a_single_folder_is_decided_only_when_the_request_writes_its_name_as_a_whole(request_text, path, expected):
    assert flow.folder_named_exactly(request_text, path) is expected


# ---------------------------------------------------------------- フォルダ番号の解決・1つの依頼に1つの変更


def resolved_for(actions, **more):
    lists = lists_with_folders()
    return lists, flow.resolve(actions, lists, current_gen=None, tabs_now=lambda gen: None, **more)


def test_folder_numbers_become_paths_and_names_are_kept_for_the_local_search():
    lists, found = resolved_for([AppAction(op="move_folder", folder=3, to_folder=1)])
    assert not isinstance(found, flow.Refused)
    assert found[0].folder == lists.folders[2] == ("東京", "支社") and found[0].to_folder == ("大阪",)
    _lists, named = resolved_for([AppAction(op="delete_folder", folder_name=" 旧拠点 ")])
    assert not isinstance(named, flow.Refused) and named[0].folder is None and named[0].folder_name == "旧拠点"


@pytest.mark.parametrize("action", [
    AppAction(op="delete_folder", folder=5), AppAction(op="delete_folder", folder=99),
    AppAction(op="move_folder", folder=1, to_folder=5), AppAction(op="add_folder", new_name="予備", folder=7),
    AppAction(op="move_devices", devices=[1], count="one", folder=5),
])
def test_a_folder_number_outside_the_list_is_refused_without_doing_anything(action):
    _lists, found = resolved_for([action])
    assert isinstance(found, flow.Refused) and "何も行っていません" in found.text


def test_a_device_number_outside_the_list_is_refused_for_the_new_operations_too():
    _lists, found = resolved_for([AppAction(op="delete_devices", devices=[9], count="one")])
    assert isinstance(found, flow.Refused)


def test_only_one_change_to_the_device_list_is_taken_per_request_but_other_kinds_may_come_with_it():
    _lists, found = resolved_for([AppAction(op="delete_folder", folder=1), AppAction(op="add_folder", new_name="予備")])
    assert isinstance(found, flow.Refused) and found.text == flow.TEXT_ONE_CHANGE
    _lists, found = resolved_for([AppAction(op="register_devices"), AppAction(op="undo_registration")])
    assert isinstance(found, flow.Refused)
    _lists, found = resolved_for([AppAction(op="filter_devices", query="ap"), AppAction(op="delete_folder", folder=1)])
    assert not isinstance(found, flow.Refused) and [item.action.op for item in found] == ["filter_devices", "delete_folder"]


def test_candidates_for_device_operations_come_in_list_order_with_local_devices_added_once():
    lists = lists_with_folders()
    local = flow.local_candidates("lab-sw01 を消して", DEVICES, allowed_device)
    found = flow.resolve([AppAction(op="delete_devices", devices=[3, 1, 1], count="many")], lists, current_gen=None, tabs_now=lambda gen: None, local=local)
    assert not isinstance(found, flow.Refused)
    names = [key.name for key in found[0].candidates]
    assert names == [lists.devices[0].name, lists.devices[2].name, "lab-sw01"] and found[0].local == ("lab-sw01",)
    assert flow.DEVICE_LIST_OPS == {"edit_device", "duplicate_device", "move_devices", "delete_devices"}


# ---------------------------------------------------------------- 初めの選び方（1台・複数・手元の機器）


def keys(*names):
    return tuple(flow.DeviceKey(name, ("東京",)) for name in names)


def test_one_device_asked_and_found_is_selected_at_once_and_many_asked_selects_all():
    one = flow.connect_plan(keys("core-sw01"), "one")
    assert one.kind == flow.PLAN_AUTO and [key.name for key in one.candidates] == ["core-sw01"]
    many = flow.connect_plan(keys("core-sw01", "ap-tokyo-01"), "many")
    assert many.kind == flow.PLAN_PICK and many.preselected == (0, 1)
    pick = flow.connect_plan(keys("core-sw01", "ap-tokyo-01"), "one")
    assert pick.kind == flow.PLAN_PICK and pick.preselected == ()


def test_a_local_device_found_only_by_its_folder_is_never_chosen_without_a_human():
    found = flow.local_candidates("検証の機器を消して", DEVICES, allowed_device)
    assert [item.name for item in found] == ["lab-sw01"]
    keys_found = tuple(flow.DeviceKey(item.name, tuple(item.folder)) for item in found)
    plan = flow.connect_plan(keys_found, "one", request="検証の機器を消して", local=["lab-sw01"])
    assert plan.kind == flow.PLAN_PICK and plan.preselected == ()
    named = flow.connect_plan(keys_found, "one", request="lab-sw01 を消して", local=["lab-sw01"])
    assert named.kind == flow.PLAN_AUTO


def test_no_device_found_gives_the_nearest_names_for_the_screen():
    plan = flow.connect_plan((), "one", request="core-sw1 を消して", devices_now=DEVICES)
    assert plan.kind == flow.PLAN_NONE and "core-sw01" in plan.nearest
