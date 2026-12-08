"""AI の欄から頼む機器・フォルダの編集の、画面を知らない流れ（REQ-98。``flows/device_edit.py``）：新しい値の確かめ・変更の案・行ごとの確かめ（画面と同じ理由）・削除の順番・
戻すための記録と戻す計算。ファイルにも監査ログにも書かない計算だけ。値はすべて架空（アドレスは 192.0.2.0/24・198.51.100.0/24・203.0.113.0/24）。
"""

from __future__ import annotations

import copy

import pytest

from commandpilot.flows import app_action as flow
from commandpilot.flows import device_edit as de
from commandpilot.parts import app_ops
from commandpilot.parts.app_ops import AppAction
from commandpilot.settings.devices import editing
from commandpilot.settings.devices.model import LIST_MODE, DeviceList, Folder, LlmPermission
from tests.protected_support import make_device

TOKYO = ("東京",)
HQ = ("東京", "本社")
BRANCH = ("東京", "支社")
OSAKA = ("大阪",)


def world() -> DeviceList:
    return DeviceList(
        roots=[Folder("東京", children=[Folder("本社"), Folder("支社")]), Folder("大阪"), Folder("検証")],
        devices=[
            make_device("sw1", HQ, host="192.0.2.21"),
            make_device("sw10", HQ, host="192.0.2.210"),
            make_device("core2", HQ, host="192.0.2.22", jump_hosts=("sw1",)),
            make_device("ap1", BRANCH, host="192.0.2.31", port=2222),
            make_device("web01", OSAKA, host="198.51.100.21"),
        ],
    )


def key(devices: DeviceList, name: str) -> flow.DeviceKey:
    found = devices.find_device(name)
    assert found is not None
    return flow.DeviceKey(found.name, tuple(found.folder))


def edit(**values) -> AppAction:
    return AppAction(op=app_ops.EDIT_DEVICE, devices=[1], count="one", **values)


def resolved(action: AppAction, *names: str, devices: DeviceList | None = None, **more) -> flow.Resolved:
    base = devices if devices is not None else world()
    return flow.Resolved(action, candidates=tuple(key(base, name) for name in names), **more)


def allow_all(_path) -> bool:
    return True


def plan_of(item: flow.Resolved, request: str, devices: DeviceList | None = None, **more) -> de.Plan:
    result = de.build_plan(item, request, devices if devices is not None else world(), known_credentials=more.pop("known", ("ops-cred",)),
                           folder_allowed=more.pop("folder_allowed", allow_all))
    assert isinstance(result, de.Plan), result
    return result


def screen_reason(call) -> str:
    """画面と同じ処理（editing.*）に同じ変更を当てたときの、断りの文。"""
    with pytest.raises(editing.EditError) as info:
        call()
    return de.error_text(info.value)


# ---------------------------------------------------------------- 新しい値は、依頼の文に書かれた文字そのまま


def test_a_host_must_be_written_in_the_request_as_a_whole_word():
    ok = de.check_new_values("sw1 のホストを 192.0.2.21 に変えて", edit(host="192.0.2.21"), ())
    assert isinstance(ok, de.NewValues) and ok.updates == (("host", "192.0.2.21"),)
    assert ok.host == "192.0.2.21"
    longer = de.check_new_values("sw1 のホストを 192.0.2.210 に変えて", edit(host="192.0.2.21"), ())
    assert longer == de.TEXT_NOT_IN_REQUEST.format(value="192.0.2.21")  # 192.0.2.210 の中の 192.0.2.21 には当たらない
    sentence_end = de.check_new_values("sw1 のホストを 192.0.2.21。", edit(host="192.0.2.21"), ())
    assert isinstance(sentence_end, de.NewValues)  # 文の終わりの句点は認める
    absent = de.check_new_values("sw1 のホストを変えて", edit(host="203.0.113.9"), ())
    assert absent == de.TEXT_NOT_IN_REQUEST.format(value="203.0.113.9")


def test_a_new_name_is_matched_as_a_whole_word_and_case_sensitively():
    assert isinstance(de.check_new_values("sw1 を sw2 に名前変更して", edit(new_name="sw2"), ()), de.NewValues)
    assert isinstance(de.check_new_values("名前を sw10 にして", edit(new_name="sw1"), ()), str)  # sw10 の中の sw1 には当たらない
    assert isinstance(de.check_new_values("名前を SW2 にして", edit(new_name="sw2"), ()), str)  # 大文字と小文字は、書かれたとおり
    assert isinstance(de.check_new_values("名前を sw2 にして", edit(new_name="SW2"), ()), str)
    assert de.in_request("web01 を複製して web02 にして", "web02") and not de.in_request("web01 を複製して web020 にして", "web02")


def test_a_folder_name_may_be_followed_by_the_word_folder():
    rename = AppAction(op=app_ops.RENAME_FOLDER, folder=1, new_name="関東")
    assert isinstance(de.check_new_values("東京フォルダの名前を関東に", rename, ()), de.NewValues)
    assert isinstance(de.check_new_values("東京フォルダの名前を関東フォルダにして", rename, ()), de.NewValues)
    assert isinstance(de.check_new_values("東京フォルダの名前を変えて", rename, ()), str)
    delete = AppAction(op=app_ops.DELETE_FOLDER, folder_name="旧拠点")
    assert isinstance(de.check_new_values("旧拠点フォルダを消して", delete, ()), de.NewValues)
    assert isinstance(de.check_new_values("別のフォルダを消して", delete, ()), str)  # フォルダの名前も、依頼の文に書かれていること
    move = AppAction(op=app_ops.MOVE_FOLDER, folder=1, to_folder_name="関東")
    assert isinstance(de.check_new_values("東京フォルダを関東フォルダに移して", move, ()), de.NewValues)


def test_port_and_username_must_be_in_the_request_too():
    assert isinstance(de.check_new_values("sw1 のポートを 2222 にして", edit(port=2222), ()), de.NewValues)
    assert isinstance(de.check_new_values("sw1 のポートを 2222 にして", edit(port=22), ()), str)  # 2222 の中の 22 には当たらない
    assert isinstance(de.check_new_values("ユーザー名を ops-user にして", edit(username="ops-user"), ()), de.NewValues)
    assert isinstance(de.check_new_values("ユーザー名を変えて", edit(username="ops-user"), ()), str)


def test_a_credential_name_must_be_in_the_request_and_registered():
    ask = "sw1 の認証情報を ops-cred にして"
    ok = de.check_new_values(ask, edit(credential="ops-cred"), ("ops-cred", "other"))
    assert isinstance(ok, de.NewValues) and ok.updates == (("credential", "ops-cred"),)
    assert de.check_new_values(ask, edit(credential="ops-cred"), ("other",)) == de.TEXT_CREDENTIAL_UNKNOWN.format(value="ops-cred")
    assert de.check_new_values(ask, edit(credential="ops-cred"), None) == de.TEXT_CREDENTIAL_UNREADABLE
    assert de.check_new_values("sw1 の認証情報を変えて", edit(credential="ops-cred"), ("ops-cred",)) == de.TEXT_NOT_IN_REQUEST.format(value="ops-cred")


def test_kind_and_platform_are_used_only_when_the_request_has_a_matching_word():
    assert isinstance(de.check_new_values("sw1 を telnet にして", edit(kind="telnet"), ()), de.NewValues)
    assert isinstance(de.check_new_values("sw1 をテルネットにして", edit(kind="telnet"), ()), de.NewValues)
    assert de.check_new_values("sw1 の接続方式を変えて", edit(kind="telnet"), ()) == de.TEXT_NOT_IN_REQUEST.format(value="telnet")
    assert isinstance(de.check_new_values("sw1 をシリアルにして", edit(kind="serial"), ()), de.NewValues)
    assert isinstance(de.check_new_values("5台の機種を Cisco IOS にして", edit(platform="cisco-ios"), ()), de.NewValues)
    assert isinstance(de.check_new_values("機種をシスコにして", edit(platform="cisco-ios"), ()), de.NewValues)
    assert de.check_new_values("機種を Linux にして", edit(platform="cisco-ios"), ()) == de.TEXT_NOT_IN_REQUEST.format(value="cisco-ios")
    assert isinstance(de.check_new_values("機種を Linux にして", edit(platform="linux"), ()), de.NewValues)
    assert isinstance(de.check_new_values("機種を変えて", edit(platform="linux"), ()), str)


def test_an_edit_without_any_new_value_is_refused():
    assert isinstance(de.check_new_values("sw1 を直して", edit(host=None, port=None, new_name=None, username="x"), ()), str)


# ---------------------------------------------------------------- 変更の案


def test_a_plan_for_one_device_edit_has_one_row_chosen_from_the_start():
    plan = plan_of(resolved(edit(host="192.0.2.77"), "sw1"), "sw1 のホストを 192.0.2.77 に変えて")
    assert plan.op == app_ops.EDIT_DEVICE and [(row.device, row.device_folder) for row in plan.rows] == [("sw1", HQ)]
    assert plan.preselected == (0,) and plan.updates == (("host", "192.0.2.77"),) and not plan.exclusive


def test_the_first_selection_leaves_out_rows_that_cannot_run_so_the_run_button_works_at_once():
    devices = world()  # sw1 はもともとポート 22、ap1 は 2222
    many = AppAction(op=app_ops.EDIT_DEVICE, devices=[1, 2], count="many", port=22)
    plan = plan_of(resolved(many, "sw1", "ap1", devices=devices), "sw1 と ap1 のポートを 22 にして", devices)
    assert plan.preselected == (0, 1)  # 案は、候補を全部選んだ状態
    shown = de.evaluate(plan, devices, plan.preselected, None)
    assert shown.rows[0].error == de.TEXT_UNCHANGED and shown.problem != "" and not shown.can_run  # そのままでは、［実行］が押せない
    chosen = de.initial_selection(plan, devices, None)
    assert chosen == (1,)
    ok = de.evaluate(plan, devices, chosen, None)
    assert ok.can_run and ok.problem == "" and ok.selected == (1,) and de.execute_label(plan, ok, devices) == "1 台のポートを変更"
    # 全部行えるときは、選び方を変えない。全部行えないときは、何も選ばない
    both = AppAction(op=app_ops.EDIT_DEVICE, devices=[1, 2], count="many", port=2223)
    all_ok = plan_of(resolved(both, "sw1", "ap1", devices=devices), "sw1 と ap1 のポートを 2223 にして", devices)
    assert de.initial_selection(all_ok, devices, None) == (0, 1)
    same = AppAction(op=app_ops.EDIT_DEVICE, devices=[1], count="many", port=22)
    none_ok = plan_of(resolved(same, "sw1", devices=devices), "sw1 のポートを 22 にして", devices)
    assert de.initial_selection(none_ok, devices, None) == ()


def test_the_first_selection_of_a_move_leaves_out_a_device_that_is_already_in_the_destination():
    devices = world()
    move = AppAction(op=app_ops.MOVE_DEVICES, devices=[1, 2], count="many", folder_name="大阪")
    plan = plan_of(resolved(move, "sw1", "web01", devices=devices, folder_name="大阪"), "sw1 と web01 を大阪に移して", devices)
    first = de.initial_selection(plan, devices, plan.dest_chosen)
    assert first == (0,)  # web01 はもう大阪にいる：外す。sw1 だけが残る
    assert de.evaluate(plan, devices, first, plan.dest_chosen).can_run


def test_a_plan_with_many_candidates_for_one_device_asks_the_human_to_pick():
    devices = world()
    action = edit(host="192.0.2.77")
    plan = plan_of(resolved(action, "sw1", "sw10", devices=devices), "sw1 のホストを 192.0.2.77 に変えて")
    assert [row.device for row in plan.rows] == ["sw1", "sw10"] and plan.preselected == ()


def test_the_plan_refuses_a_name_or_host_for_many_devices_and_no_target_and_unknown_folders():
    many = AppAction(op=app_ops.EDIT_DEVICE, devices=[1, 2], count="many", host="192.0.2.77")
    assert de.build_plan(resolved(many, "sw1", "sw10"), "全部のホストを 192.0.2.77 に", world(), known_credentials=(), folder_allowed=allow_all) == de.TEXT_ONE_BY_ONE
    none = de.build_plan(flow.Resolved(AppAction(op=app_ops.DELETE_DEVICES, devices=[], count="one")), "ghost を消して", world(), known_credentials=(), folder_allowed=allow_all)
    assert isinstance(none, str) and de.TEXT_NO_TARGET in none
    missing = flow.Resolved(AppAction(op=app_ops.DELETE_FOLDER, folder_name="旧拠点"), folder_name="旧拠点")
    assert de.build_plan(missing, "旧拠点フォルダを消して", world(), known_credentials=(), folder_allowed=allow_all) == de.TEXT_NO_FOLDER.format(name="旧拠点")


def test_a_move_plan_takes_the_destination_from_the_number_or_the_name_in_the_request():
    move = AppAction(op=app_ops.MOVE_DEVICES, devices=[1], count="one", folder=3)
    plan = plan_of(resolved(move, "web01", folder=("検証",)), "web01 を検証に移して")
    assert plan.dest_candidates == (("検証",),) and plan.dest_chosen == 0 and plan.dest_label == "移す先のフォルダ"
    by_name = AppAction(op=app_ops.MOVE_DEVICES, devices=[1], count="one", folder_name="検証")
    named = plan_of(flow.Resolved(by_name, candidates=(key(world(), "web01"),), folder_name="検証"), "web01 を検証に移して")
    assert named.dest_candidates == (("検証",),) and named.dest_chosen == 0
    unclear = plan_of(flow.Resolved(by_name, candidates=(key(world(), "web01"),), folder_name="検証"), "web01 を移して。検証でも検証でもよい")
    assert unclear.dest_chosen == 0  # 候補が1つで、依頼の文がその名前を書いている


def test_a_folder_not_allowed_for_the_profile_is_found_by_the_name_in_the_request_only():
    rename = AppAction(op=app_ops.RENAME_FOLDER, folder_name="検証", new_name="試験")
    item = flow.Resolved(rename, folder_name="検証")
    plan = plan_of(item, "検証フォルダの名前を試験にして", folder_allowed=lambda path: path != ("検証",))
    assert [row.path for row in plan.rows] == [("検証",)] and plan.exclusive and plan.preselected == (0,)
    unnamed = flow.Resolved(AppAction(op=app_ops.RENAME_FOLDER, folder_name="試験室", new_name="試験"), folder_name="試験室")
    refused = de.build_plan(unnamed, "試験室フォルダの名前を試験にして", world(), known_credentials=(), folder_allowed=lambda path: path != ("検証",))
    assert refused == de.TEXT_NO_FOLDER.format(name="試験室")


# ---------------------------------------------------------------- 行ごとの確かめ：今 → 新・画面と同じ理由


def test_evaluate_shows_now_and_new_for_each_changed_field_and_builds_one_operation():
    devices = world()
    plan = plan_of(resolved(edit(host="192.0.2.77", port=2200), "sw1"), "sw1 のホストを 192.0.2.77、ポートを 2200 にして")
    ev = de.evaluate(plan, devices, (0,), None)
    assert ev.can_run and ev.problem == "" and ev.selected == (0,)
    assert ev.rows[0].lines == (("ホスト", "192.0.2.21", "192.0.2.77"), ("ポート", "22", "2200"))
    assert ev.rows[0].names == ("sw1",) and ev.rows[0].error == ""
    result = ev.operate(devices)
    assert result.devices.find_device("sw1").host == "192.0.2.77" and result.devices.find_device("sw1").port == 2200
    assert devices.find_device("sw1").host == "192.0.2.21"  # 渡した写しは直さない
    assert de.execute_label(plan, ev, devices) == "1 台を編集"


def test_a_value_that_is_already_the_same_is_a_row_that_cannot_run():
    plan = plan_of(resolved(edit(host="192.0.2.21"), "sw1"), "sw1 のホストを 192.0.2.21 にして")
    ev = de.evaluate(plan, world(), (0,), None)
    assert ev.rows[0].error == de.TEXT_UNCHANGED and not ev.can_run and ev.operate is None and ev.problem == "行えない行が選ばれています"


def test_a_row_the_screen_would_refuse_gets_the_same_reason():
    devices = world()
    same_name = plan_of(resolved(edit(new_name="sw10"), "sw1"), "sw1 の名前を sw10 にして")
    ev = de.evaluate(same_name, devices, (0,), None)
    assert ev.rows[0].error == screen_reason(lambda: editing.update_device(devices, "sw1", {"name": "sw10"})) and not ev.can_run
    assert ev.rows[0].lines == (("名前", "sw1", "sw10"),)  # 行えない行も、変えようとした値を見せる
    bad_host = plan_of(resolved(edit(host="a b"), "sw1"), "sw1 のホストを a b にして", devices)
    assert bad_host.updates == (("host", "a b"),)
    ev = de.evaluate(bad_host, devices, (0,), None)
    assert ev.rows[0].error == screen_reason(lambda: editing.update_device(devices, "sw1", {"host": "a b"}))


def test_duplicate_shows_the_source_and_the_new_device_and_uses_the_screen_reason_for_a_clash():
    devices = world()
    action = AppAction(op=app_ops.DUPLICATE_DEVICE, devices=[1], new_name="web02", host="198.51.100.22")
    plan = plan_of(resolved(action, "web01"), "web01 を複製して web02 にして。ホストは 198.51.100.22")
    ev = de.evaluate(plan, devices, (0,), None)
    assert ev.can_run and ev.rows[0].lines == (("新しい機器", "", "web02（198.51.100.22）"),) and ev.rows[0].names == ("web02",)
    after = ev.operate(devices).devices
    copy_of = after.find_device("web02")
    assert copy_of is not None and copy_of.host == "198.51.100.22" and tuple(copy_of.folder) == OSAKA
    clash = AppAction(op=app_ops.DUPLICATE_DEVICE, devices=[1], new_name="sw10")
    ev = de.evaluate(plan_of(resolved(clash, "web01"), "web01 を複製して sw10 にして"), devices, (0,), None)
    assert ev.rows[0].error == screen_reason(lambda: editing.duplicate_device(devices, "web01", "sw10"))


def test_move_devices_need_a_destination_and_show_the_folders():
    devices = world()
    move = AppAction(op=app_ops.MOVE_DEVICES, devices=[1], count="one", folder_name="検証")
    item = flow.Resolved(move, candidates=(key(devices, "web01"),), folder_name="検証")
    plan = plan_of(item, "web01 を検証に移して")
    without = de.evaluate(plan, devices, (0,), None)
    assert without.problem == de.TEXT_PICK_DEST and not without.can_run
    chosen = de.evaluate(plan, devices, (0,), 0)
    assert chosen.can_run and chosen.rows[0].lines == (("フォルダ", "大阪", "検証"),) and chosen.dest == ("検証",)
    assert chosen.operate(devices).devices.find_device("web01").folder == ("検証",)
    assert de.execute_label(plan, chosen, devices) == "1 台を移動"


def test_selected_rows_decide_what_runs_and_nothing_selected_cannot_run():
    devices = world()
    action = AppAction(op=app_ops.DELETE_DEVICES, devices=[1, 2], count="many")
    plan = plan_of(resolved(action, "web01", "ap1"), "web01 と ap1 を消して")
    assert plan.preselected == (0, 1)
    ev = de.evaluate(plan, devices, (1,), None)
    assert ev.selected == (1,) and ev.operate(devices).devices.find_device("ap1") is None and ev.operate(devices).devices.find_device("web01") is not None
    none = de.evaluate(plan, devices, (), None)
    assert none.problem == de.TEXT_PICK_ROW and none.operate is None
    assert de.evaluate(plan, devices, (7, 1, 1), None).selected == (1,)  # 範囲外・重なりは数えない


# ---------------------------------------------------------------- 削除の順番（踏み台）


def test_deleting_a_jump_host_alone_is_refused_with_the_screen_reason():
    devices = world()
    action = AppAction(op=app_ops.DELETE_DEVICES, devices=[1], count="one")
    plan = plan_of(resolved(action, "sw1"), "sw1 を消して")
    ev = de.evaluate(plan, devices, (0,), None)
    assert ev.rows[0].error == screen_reason(lambda: editing.remove_device(devices, "sw1")) and not ev.can_run


def test_deleting_a_jump_host_together_with_its_users_removes_the_users_first():
    devices = world()
    action = AppAction(op=app_ops.DELETE_DEVICES, devices=[1, 2], count="many")
    plan = plan_of(resolved(action, "sw1", "core2"), "sw1 と core2 を消して")  # 踏み台（sw1）が先に並んでいても、使う側（core2）から消す
    ev = de.evaluate(plan, devices, (0, 1), None)
    assert ev.problem == "" and ev.can_run, ev.rows
    result = ev.operate(devices)
    assert result.devices.find_device("sw1") is None and result.devices.find_device("core2") is None
    assert result.change.removed == ("core2", "sw1")


# ---------------------------------------------------------------- フォルダの操作

def test_folder_operations_show_the_paths_and_the_number_of_devices_inside():
    devices = world()
    rename = AppAction(op=app_ops.RENAME_FOLDER, folder=1, new_name="関東")
    plan = plan_of(flow.Resolved(rename, folder=TOKYO), "東京フォルダの名前を関東に")
    ev = de.evaluate(plan, devices, (0,), None)
    assert ev.rows[0].lines == (("フォルダの道", "東京", "関東"), ("中の機器", "4 台", "")) and ev.rows[0].names == ("sw1", "sw10", "core2", "ap1")
    assert ev.operate(devices).devices.find_device("sw1").folder == ("関東", "本社")
    move = AppAction(op=app_ops.MOVE_FOLDER, folder=1, to_folder=2)
    plan = plan_of(flow.Resolved(move, folder=BRANCH, to_folder=OSAKA), "東京/支社フォルダを大阪に移して")
    ev = de.evaluate(plan, devices, (0,), 0)
    assert ev.rows[0].lines[0] == ("フォルダの道", "東京/支社", "大阪/支社") and ev.can_run
    add = AppAction(op=app_ops.ADD_FOLDER, folder=1, new_name="別館")
    plan = plan_of(flow.Resolved(add, folder=TOKYO), "東京の下に別館フォルダを作って")
    ev = de.evaluate(plan, devices, (0,), 0)
    assert ev.rows[0].lines == (("新しいフォルダ", "", "東京/別館"), ("親のフォルダ", "", "東京")) and ev.operate(devices).devices.folder(("東京", "別館")) is not None


def test_deleting_a_folder_with_contents_lists_everything_that_vanishes():
    devices = world()
    plan = plan_of(flow.Resolved(AppAction(op=app_ops.DELETE_FOLDER, folder=1), folder=TOKYO), "東京フォルダを消して")
    ev = de.evaluate(plan, devices, (0,), None)
    row = ev.rows[0]
    assert ev.can_run and ev.contents_deleted and row.note == de.TEXT_DELETE_WHOLE
    text = "\n".join(row.details)
    assert "機器 4 台" in text and "sw1" in text and "ap1" in text and "下のフォルダ 2 個" in text and "東京/本社" in text and "登録コマンド 0 件" in text
    assert set(row.names) == {"sw1", "sw10", "core2", "ap1"} and row.settings_lost is False
    assert de.execute_label(plan, ev, devices) == "フォルダ「東京」を中身ごと削除"
    empty = editing.add_folder(devices, TOKYO, "予備").devices
    plan = plan_of(flow.Resolved(AppAction(op=app_ops.DELETE_FOLDER, folder=1), folder=(*TOKYO, "予備")), "予備フォルダを消して", empty)
    ev = de.evaluate(plan, empty, (0,), None)
    assert ev.rows[0].note == "空のフォルダを削除します" and not ev.contents_deleted and de.execute_label(plan, ev, empty) == "フォルダを削除"


def test_deleting_a_folder_with_protected_settings_marks_the_row_and_carries_the_settings():
    devices = world()
    devices.folder(HQ).llm_profiles = LlmPermission(LIST_MODE, ("default",))
    plan = plan_of(flow.Resolved(AppAction(op=app_ops.DELETE_FOLDER, folder=1), folder=HQ), "東京/本社フォルダを消して", devices)
    ev = de.evaluate(plan, devices, (0,), None)
    assert ev.rows[0].settings_lost is True and "保護された設定" in "\n".join(ev.rows[0].details)
    change = ev.operate(devices).change
    assert [item.path for item in change.folder_settings] == [HQ]
    assert de.folder_settings_removed(world(), HQ) == ()  # 設定の無いフォルダは、窓が要らない


def test_the_serial_folder_cannot_be_deleted_renamed_or_moved_and_the_row_says_why():
    devices = DeviceList(roots=[Folder("シリアル"), Folder("大阪")], devices=[])
    plan = plan_of(flow.Resolved(AppAction(op=app_ops.DELETE_FOLDER, folder=1), folder=("シリアル",)), "シリアルフォルダを消して", devices)
    ev = de.evaluate(plan, devices, (0,), None)
    assert ev.rows[0].error == screen_reason(lambda: editing.remove_folder(devices, ("シリアル",))) and not ev.can_run


# ---------------------------------------------------------------- 戻すための記録と戻す計算


def run(plan: de.Plan, devices: DeviceList, dest: int | None = None, selected: tuple[int, ...] = (0,), saved=None):
    ev = de.evaluate(plan, devices, selected, dest)
    assert ev.can_run, ev
    touched = de.capture(plan, ev, devices, saved or (lambda place, setting: None))
    after = ev.operate(devices).devices
    return after, de.ListChange(plan.op, de.complete(touched, after), "task-1")


def test_an_edit_is_undone_to_the_old_value_and_the_card_line_says_so():
    devices = world()
    plan = plan_of(resolved(edit(host="192.0.2.77"), "sw1"), "sw1 のホストを 192.0.2.77 に変えて")
    after, change = run(plan, devices)
    undo = de.plan_list_undo(change, after)
    assert not undo.empty and undo.keep == () and undo.lines == ("sw1 のホスト 192.0.2.77 → 192.0.2.21",)
    restored = de.undo_operate(undo)(after).devices
    assert restored.find_device("sw1") == devices.find_device("sw1")


def test_a_device_that_a_person_changed_after_the_ai_change_is_kept_with_the_reason():
    devices = world()
    plan = plan_of(resolved(edit(host="192.0.2.77"), "sw1"), "sw1 のホストを 192.0.2.77 に変えて")
    after, change = run(plan, devices)
    hand = editing.update_device(after, "sw1", {"host": "192.0.2.88"}).devices
    undo = de.plan_list_undo(change, hand)
    assert undo.empty and undo.keep == ("機器「sw1」は、実行の後に直されているため、残します",)
    gone = editing.remove_device(editing.remove_device(after, "core2").devices, "sw1").devices
    assert de.plan_list_undo(change, gone).keep == ("機器「sw1」は、もう機器一覧にありません（戻す物がありません）",)


def test_a_rename_is_undone_by_the_new_name_and_the_jump_host_names_follow():
    devices = world()
    plan = plan_of(resolved(edit(new_name="sw2"), "sw1"), "sw1 の名前を sw2 にして")
    after, change = run(plan, devices)
    assert after.find_device("core2").jump_hosts == ("sw2",)
    restored = de.undo_operate(de.plan_list_undo(change, after))(after).devices
    assert restored.find_device("sw1") is not None and restored.find_device("sw2") is None and restored.find_device("core2").jump_hosts == ("sw1",)


def test_a_duplicate_is_undone_by_removing_the_copy_unless_it_was_changed():
    devices = world()
    action = AppAction(op=app_ops.DUPLICATE_DEVICE, devices=[1], new_name="web02")
    plan = plan_of(resolved(action, "web01"), "web01 を複製して web02 にして")
    after, change = run(plan, devices)
    undo = de.plan_list_undo(change, after)
    assert undo.lines == ("複製した機器 web02 を削除",) and de.undo_operate(undo)(after).devices.find_device("web02") is None
    hand = editing.update_device(after, "web02", {"host": "198.51.100.99"}).devices
    assert de.plan_list_undo(change, hand).keep == ("機器「web02」は、実行の後に直されているため、残します",)


def test_a_deleted_device_comes_back_with_all_its_fields_and_not_over_a_same_named_device():
    devices = world()
    action = AppAction(op=app_ops.DELETE_DEVICES, devices=[1], count="one")
    plan = plan_of(resolved(action, "ap1"), "ap1 を消して")
    after, change = run(plan, devices, saved=lambda place, setting: "東京/支社")
    undo = de.plan_list_undo(change, after)
    assert undo.lines == ("削除した機器 ap1 を戻す（東京/支社）",)
    back = de.undo_operate(undo)(after)
    assert back.devices.find_device("ap1") == devices.find_device("ap1")  # ポートなど全部の欄が元のまま
    assert back.change.added == ("ap1",) and back.change.restored_devices == ()  # 消す前に保存した置き場所が今と同じ：確かめ済みとして戻す
    occupied = editing.add_device(after, {"name": "ap1", "host": "192.0.2.99", "kind": "ssh", "port": "22", "username": "u", "encoding": "utf-8", "folder": "大阪"}).devices
    blocked = de.plan_list_undo(change, occupied)
    assert blocked.empty and blocked.keep == ("機器「ap1」と同じ名前の機器が今あるため、戻しません",)


def test_a_device_that_was_pending_comes_back_pending():
    devices = world()
    action = AppAction(op=app_ops.DELETE_DEVICES, devices=[1], count="one")
    plan = plan_of(resolved(action, "ap1"), "ap1 を消して")
    after, change = run(plan, devices, saved=lambda place, setting: None)  # 消す前に保存した置き場所が無い（確かめ待ち）
    back = de.undo_operate(de.plan_list_undo(change, after))(after)
    assert back.change.added == () and back.change.restored_devices == (("ap1", None),)  # 確かめ済みにはしない


def test_a_folder_rename_and_move_are_undone_and_a_changed_folder_is_kept():
    devices = world()
    rename = AppAction(op=app_ops.RENAME_FOLDER, folder=1, new_name="関東")
    plan = plan_of(flow.Resolved(rename, folder=TOKYO), "東京フォルダの名前を関東に")
    after, change = run(plan, devices)
    undo = de.plan_list_undo(change, after)
    assert undo.lines == ("フォルダ 関東 の名前を 東京 に戻す",)
    restored = de.undo_operate(undo)(after).devices
    assert restored.folder(TOKYO) is not None and restored.find_device("sw1").folder == HQ
    changed = copy.deepcopy(after)
    changed.folder(("関東",)).llm_profiles = LlmPermission(LIST_MODE, ("default",))  # 人がフォルダの設定を直した
    assert de.plan_list_undo(change, changed).keep == ("フォルダ「関東」は、実行の後に直されているため、残します",)
    move = AppAction(op=app_ops.MOVE_FOLDER, folder=1, to_folder=2)
    plan = plan_of(flow.Resolved(move, folder=BRANCH, to_folder=OSAKA), "東京/支社フォルダを大阪に移して")
    moved, change = run(plan, devices, dest=0)
    undo = de.plan_list_undo(change, moved)
    assert undo.lines == ("フォルダ 大阪/支社 を 東京 へ戻す",)
    assert de.undo_operate(undo)(moved).devices.find_device("ap1").folder == BRANCH


def test_a_created_folder_is_removed_only_when_still_empty():
    devices = world()
    add = AppAction(op=app_ops.ADD_FOLDER, folder=1, new_name="別館")
    plan = plan_of(flow.Resolved(add, folder=TOKYO), "東京の下に別館フォルダを作って")
    after, change = run(plan, devices, dest=0)
    undo = de.plan_list_undo(change, after)
    assert undo.lines == ("作成したフォルダ 東京/別館 を削除",) and de.undo_operate(undo)(after).devices.folder(("東京", "別館")) is None
    used = editing.add_folder(after, ("東京", "別館"), "奥").devices
    assert de.plan_list_undo(change, used).keep == ("フォルダ「東京/別館」は、中にほかの機器かフォルダがあるため、残します",)


def test_a_deleted_folder_tree_comes_back_with_the_sub_folders_the_devices_and_the_settings_to_restore():
    devices = world()
    devices.folder(HQ).llm_profiles = LlmPermission(LIST_MODE, ("default",))
    plan = plan_of(flow.Resolved(AppAction(op=app_ops.DELETE_FOLDER, folder=1), folder=TOKYO), "東京フォルダを消して", devices)
    saved = {("folder:東京/本社", "llm_profiles"): LlmPermission(LIST_MODE, ("default",))}
    seen: list[tuple[str, str]] = []

    def lookup(place: str, setting: str):
        seen.append((place, setting))
        return saved.get((place, setting))

    after, change = run(plan, devices, saved=lookup)
    assert after.folder(TOKYO) is None and [device.name for device in after.devices] == ["web01"]
    undo = de.plan_list_undo(change, after)
    assert undo.lines == ("削除したフォルダ 東京 を、中の機器 4 台・下のフォルダ 2 個ごと戻す",)
    back = de.undo_operate(undo)(after)
    assert back.devices.folder(HQ).llm_profiles == LlmPermission(LIST_MODE, ("default",))  # 設定ごと戻る
    assert sorted(device.name for device in back.devices.devices) == sorted(device.name for device in devices.devices)
    assert back.devices.find_device("core2").jump_hosts == ("sw1",)
    restored_settings = {item.path: item for item in back.change.folder_settings}
    assert HQ in restored_settings and restored_settings[HQ].restored is True
    assert all(item.restored for item in back.change.folder_settings)
    assert [item.path for item in back.change.folder_settings] == sorted((item.path for item in back.change.folder_settings), key=lambda path: (-len(path), path))  # 深いフォルダが先
    # 同じ道のフォルダが今あれば戻さない
    occupied = editing.add_folder(after, (), "東京").devices
    blocked = de.plan_list_undo(change, occupied)
    assert blocked.empty and blocked.keep == ("フォルダ「東京」と同じ道のフォルダが今あるため、戻しません",)


def test_undo_goes_in_the_reverse_order_of_what_was_touched_and_never_changes_the_arguments():
    devices = world()
    action = AppAction(op=app_ops.DELETE_DEVICES, devices=[1, 2], count="many")
    plan = plan_of(resolved(action, "web01", "ap1"), "web01 と ap1 を消して")
    after, change = run(plan, devices, selected=(0, 1))
    frozen = copy.deepcopy(after)
    undo = de.plan_list_undo(change, after)
    assert undo.lines == ("削除した機器 ap1 を戻す（東京/支社）", "削除した機器 web01 を戻す（大阪）")  # 触った順の逆
    assert after == frozen


@pytest.mark.parametrize(("request_text", "expected"), [
    ("cisco-core1 のホストを 192.0.2.9 に", False),  # 機器名の一部の cisco は、機種の指示ではない（公開前のレビューで見つけた）
    ("bios-sw の機種を変えて", False),  # bios の ios も数えない
    ("sw1 の機種を Cisco IOS にして", True),
    ("sw1 の機種をシスコにして", True),
])
def test_the_platform_word_must_be_a_word_of_its_own(request_text, expected):
    from commandpilot.flows import device_edit as de

    assert de._words_in(request_text, de.PLATFORM_WORDS["cisco-ios"]) is expected
