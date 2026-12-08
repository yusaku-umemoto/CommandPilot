"""AI の欄から頼むアプリの操作の、見分けと解決（REQ-96。``flows/app_action.py``）：操作らしい言葉の確かめ・AI に渡す一覧（許可・上限・並べ方）・
手元の照合・近い名前・番号の解決と行う直前の確かめ・接続の決め方・作業記録の終わり。画面は開かない。値はすべて架空（アドレスは 192.0.2.0/24・198.51.100.0/24）。
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from commandpilot.flows import app_action as flow
from commandpilot.parts.app_ops import MAX_ACTIONS, AppAction
from commandpilot.tasks.record import TaskRecord
from tests.safety.gate.support import make_device

TESTS_DIR = Path(__file__).resolve().parent.parent


def device(name: str, folder: tuple[str, ...], host: str = "192.0.2.10", platform: str = "linux", **more):
    return make_device(name, folder, host=host, platform=platform, **more)


DEVICES = [
    device("core-sw02", ("東京", "本社"), "192.0.2.12", "cisco-ios"),
    device("core-sw01", ("東京", "本社"), "192.0.2.11", "cisco-ios"),
    device("ap-tokyo-01", ("東京", "支社"), "192.0.2.21"),
    device("fw-osaka-01", ("大阪",), "198.51.100.31"),
    device("lab-sw01", ("検証",), "192.0.2.91", "cisco-ios"),
]
ALLOWED_FOLDERS = {("東京", "本社"), ("東京", "支社"), ("大阪",)}


def allowed(item) -> bool:
    return tuple(item.folder) in ALLOWED_FOLDERS


# --- 操作らしい言葉 ---


@pytest.mark.parametrize("text", [
    "コアスイッチに接続して", "コアスイッチにつないで", "core-sw01 に繋いで", "ｃｏｒｅ－ｓｗ０１ に接続して",  # 全角でも
    "つなぎ直して", "再接続して", "もう１つ開いて", "もう1つ別のタブで", "タブを切り替えて", "機器一覧を絞り込んで", "機器一覧を ap で絞って", "SW1 と SW2 に接続",
    "ログを切り替えて", "ログを一時停止して", "ログを再開して", "ログを表示して", "ログを見せて", "ログフォルダを開いて", "記録を止めて", "端末ログを切替えて",
])
def test_requests_with_words_about_the_app_operations_are_looked_at(text: str):
    assert flow.looks_like_app_request(text) is True


@pytest.mark.parametrize("text", [
    "ログを調べて", "ログの残り容量を調べて", "記録を調べて", "web01 の nginx が 502 を返す原因を調べてください", "disk の空きを教えて", "インターフェースの状態を見て",
    "メモリ使用量を確認して", "",
])
def test_investigation_requests_have_no_such_words_so_the_llm_is_not_called(text: str):
    assert flow.looks_like_app_request(text) is False


def test_the_sentences_the_current_tests_ask_do_not_hit_the_words():
    """今の試験が頼んでいる文（tests/ の中の ``ASK`` などの文字の定数）は、どれも当たらない。新しい部品の呼び出しが、今の試験の期待値を動かさない。"""
    found: list[str] = []
    for path in TESTS_DIR.rglob("*.py"):
        if path.name in {"test_app_action.py", "test_ai_app_req96.py", "test_bridge_ai_app_req96.py", "test_ai_asker_req96.py"}:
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
    assert [text for text in found if flow.looks_like_app_request(text)] == []


# --- AI に渡す一覧 ---


def lists_for(request: str = "コアスイッチにつないで", tabs=(), current=None, **more):
    return flow.build_lists(request, DEVICES, tabs, current, allowed, **more)


def test_only_devices_in_folders_that_allow_the_profile_are_listed_in_folder_order_then_name_order():
    lists = lists_for()
    assert [item.name for item in lists.devices] == ["fw-osaka-01", "ap-tokyo-01", "core-sw01", "core-sw02"] or [item.name for item in lists.devices] == [
        "ap-tokyo-01", "core-sw01", "core-sw02", "fw-osaka-01"]
    assert [item.name for item in lists.devices] == sorted([item.name for item in lists.devices], key=lambda n: (
        next("/".join(d.folder) for d in DEVICES if d.name == n).casefold(), n))
    assert "lab-sw01" not in [item.name for item in lists.devices]  # 許可していないフォルダの機器は入れない
    assert lists.omitted == 0


def test_tabs_are_listed_only_for_listed_devices_and_connected_and_the_current_tab_gets_its_number():
    tabs = [flow.TabInfo(7, "core-sw01", "recording", True), flow.TabInfo(3, "lab-sw01", "recording", True), flow.TabInfo(5, "", "", False),
            flow.TabInfo(9, "core-sw02", "", False), flow.TabInfo(4, "ap-tokyo-01", "paused", True)]
    lists = lists_for(tabs=tabs, current=7)
    assert [(tab.gen, tab.device) for tab in lists.tabs] == [(4, "ap-tokyo-01"), (7, "core-sw01")]  # 許可していない機器・つながっていない・機器一覧に無い接続は入れない
    assert lists.current_number == 2
    assert lists_for(tabs=tabs, current=3).current_number is None  # 今のタブが一覧に無ければ、番号は無い


def test_over_the_limit_the_devices_matching_the_request_stay_first_and_the_omitted_count_is_told():
    many = [device(f"sw{number:03d}", ("東京",)) for number in range(1, 301)] + [device("special-gw", ("大阪",), "198.51.100.77")]
    lists = flow.build_lists("special-gw につないで", many, [], None, lambda item: True)
    assert len(lists.devices) == 200 and lists.omitted == 101
    assert "special-gw" in [item.name for item in lists.devices]
    smaller = flow.build_lists("つないで", many, [], None, lambda item: True, max_devices=5)
    assert len(smaller.devices) == 5 and smaller.omitted == 296


def test_devices_in_a_folder_that_does_not_allow_the_profile_are_found_by_the_name_or_the_folder_in_the_request():
    found = flow.local_candidates("lab-sw01 につないで", DEVICES, allowed)
    assert [item.name for item in found] == ["lab-sw01"]
    assert [item.name for item in flow.local_candidates("検証の機器につないで", DEVICES, allowed)] == ["lab-sw01"]
    assert flow.local_candidates("コアスイッチにつないで", DEVICES, allowed) == ()  # 許している機器は、AI の一覧にある（手元では足さない）
    assert [item.name for item in flow.local_candidates("ＬＡＢ－ＳＷ０１ に接続", DEVICES, allowed)] == ["lab-sw01"]  # 全角・大文字でも


def test_the_nearest_names_are_found_with_difflib_for_the_screen_only():
    assert "core-sw01" in flow.nearest_names("core-sw1 につないで", DEVICES)
    assert flow.nearest_names("zzzz-qqq につないで", DEVICES) == ()
    assert len(flow.nearest_names("core-sw につないで", DEVICES)) <= flow.MAX_NEAREST


# --- 解決 ---


def tabs_now_from(tabs):
    index = {tab.gen: tab for tab in tabs}
    return index.get


def resolved_for(actions, *, tabs=(), current=None, local=()):
    lists = lists_for(tabs=tabs, current=current)
    return lists, flow.resolve(actions, lists, current_gen=current, tabs_now=tabs_now_from(tabs), local=local)


def test_the_numbers_are_turned_into_tab_numbers_and_device_names_with_folders():
    tabs = [flow.TabInfo(7, "core-sw01", "recording", True)]
    lists, found = resolved_for(
        [AppAction(op="switch_tab", tab=1), AppAction(op="log_pause"), AppAction(op="connect", devices=[3, 4], count="many")], tabs=tabs, current=7)
    assert not isinstance(found, flow.Refused)
    assert [(item.action.op, item.gen, item.tab_device) for item in found[:2]] == [("switch_tab", 7, "core-sw01"), ("log_pause", 7, "core-sw01")]
    assert [key.name for key in found[2].candidates] == [lists.devices[2].name, lists.devices[3].name]
    assert found[2].candidates[0].folder == tuple(lists.devices[2].folder)


def test_a_number_outside_the_list_or_six_or_more_actions_are_refused_without_doing_anything():
    tabs = [flow.TabInfo(7, "core-sw01", "recording", True)]
    for bad in (AppAction(op="switch_tab", tab=2), AppAction(op="connect", devices=[9], count="one")):
        _lists, found = resolved_for([bad], tabs=tabs, current=7)
        assert isinstance(found, flow.Refused) and "何も行っていません" in found.text
    _lists, found = resolved_for([AppAction(op="log_pause")] * (MAX_ACTIONS + 1), tabs=tabs, current=7)
    assert isinstance(found, flow.Refused)
    _lists, found = resolved_for([], tabs=tabs, current=7)
    assert isinstance(found, flow.Refused)


def test_an_omitted_tab_needs_a_current_tab():
    _lists, found = resolved_for([AppAction(op="log_pause")], tabs=[], current=None)
    assert isinstance(found, flow.Refused)


@pytest.mark.parametrize("ask", ["sw10 につないで", "core-sw1 につないで", "sw1-backup につないで", "SW1.example につないで"])
def test_a_local_device_is_not_found_by_a_longer_name(ask):
    """別の機器の名前の一部に当てて、違う機器へつながない。"""
    assert flow.local_candidates(ask, [device("sw1", ("検証",))], lambda _device: False) == ()


@pytest.mark.parametrize(("ask", "name", "kind"), [
    ("sw1につないで", "sw1", flow.PLAN_AUTO),
    ("sw1に接続", "sw1", flow.PLAN_AUTO),
    ("本社ルーターにつないで", "本社ルーター", flow.PLAN_AUTO),
    ("本社ルーターにつないで", "本社", flow.PLAN_PICK),  # 長い言葉の一部
    ("検証のルーターにつないで", "sw1", flow.PLAN_PICK),  # フォルダ名だけで当たった
])
def test_one_local_candidate_connects_at_once_only_when_its_name_is_written(ask, name, kind):
    found = flow.local_candidates(ask, [device(name, ("検証",))], lambda _device: False)
    assert [item.name for item in found] == [name]
    plan = flow.connect_plan([flow.DeviceKey(item.name, item.folder) for item in found], "one", request=ask, local=[name])
    assert plan.kind == kind
    assert plan.preselected == ()


def test_the_local_candidates_come_after_the_listed_ones_without_duplicates():
    lists = lists_for()
    local = flow.local_candidates("lab-sw01 と core-sw01 につないで", DEVICES, allowed)
    found = flow.resolve([AppAction(op="connect", devices=[1], count="many")], lists, current_gen=None, tabs_now=lambda gen: None, local=local)
    assert not isinstance(found, flow.Refused)
    assert [key.name for key in found[0].candidates][-1] == "lab-sw01" and found[0].local == ("lab-sw01",)
    assert len({key.name for key in found[0].candidates}) == len(found[0].candidates)


def test_just_before_doing_it_the_tab_and_the_device_are_checked_again():
    tabs = [flow.TabInfo(7, "core-sw01", "recording", True)]
    _lists, found = resolved_for([AppAction(op="switch_tab", tab=1), AppAction(op="connect", devices=[1], count="one")], tabs=tabs, current=7)
    assert not isinstance(found, flow.Refused)
    assert flow.recheck_tab(found[0], tabs_now_from(tabs)) is None
    assert "閉じられました" in flow.recheck_tab(found[0], tabs_now_from([]))
    assert "変わりました" in flow.recheck_tab(found[0], tabs_now_from([flow.TabInfo(7, "core-sw09", "recording", True)]))
    key = found[1].candidates[0]
    assert flow.recheck_device(key, DEVICES) is not None
    assert flow.recheck_device(key, [d for d in DEVICES if d.name != key.name]) is None  # 消えた
    renamed = [device("renamed", tuple(d.folder)) if d.name == key.name else d for d in DEVICES]
    assert flow.recheck_device(key, renamed) is None  # 名前が変わった
    moved = [device(key.name, ("名古屋",)) if d.name == key.name else d for d in DEVICES]
    assert flow.recheck_device(key, moved) is None  # フォルダが変わった


# --- 接続の決め方 ---


def keys(*names):
    return tuple(flow.DeviceKey(name, ("東京",)) for name in names)


def test_one_requested_and_one_candidate_connects_without_asking():
    plan = flow.connect_plan(keys("core-sw01"), "one")
    assert plan.kind == flow.PLAN_AUTO and [k.name for k in plan.candidates] == ["core-sw01"]


def test_one_requested_and_many_candidates_shows_the_list_with_nothing_selected():
    plan = flow.connect_plan(keys("core-sw01", "core-sw02"), "one")
    assert plan.kind == flow.PLAN_PICK and plan.preselected == () and len(plan.candidates) == 2


def test_many_requested_shows_the_list_with_everything_selected_even_for_one_found():
    plan = flow.connect_plan(keys("core-sw01", "core-sw02", "ap-tokyo-01"), "many")
    assert plan.kind == flow.PLAN_PICK and plan.preselected == (0, 1, 2)
    assert flow.connect_plan(keys("core-sw01"), "many").kind == flow.PLAN_PICK


def test_no_candidate_does_not_connect_and_gives_the_nearest_names():
    plan = flow.connect_plan((), "one", request="core-sw1 につないで", devices_now=DEVICES)
    assert plan.kind == flow.PLAN_NONE and "core-sw01" in plan.nearest and plan.candidates == ()


# --- 作業記録 ---


def test_the_journal_writes_the_masked_request_the_decision_the_choice_and_always_the_end(tmp_path: Path):
    task = TaskRecord(tmp_path / "data", "T20261205-090000-ab12")
    journal = flow.Journal(task, secrets=("s3cr3t-value-xyz",))
    journal.request("core-sw01 につないで s3cr3t-value-xyz", connected=False, device="")
    journal.decided("actions", [AppAction(op="connect", devices=[1], count="one")])
    journal.chosen(["core-sw01"])
    journal.result("connect", True, "core-sw01 に接続しました")
    journal.finish("app_action_done")
    journal.finish("app_action_done")  # 何度呼んでも、終わりは1回
    rows = task.read()
    assert [row["type"] for row in rows] == ["app_action_requested", "app_action_decided", "app_action_chosen", "app_action_result", "task_finished"]
    assert "s3cr3t-value-xyz" not in str(rows)
    assert rows[1]["actions"][0] == {"op": "connect", "category": "B", "target": "devices=1 count=one"}
    assert rows[-1]["stop_reason"] == "app_action_done"
    assert all(row["type"] != "request_received" for row in rows)  # 調査の作業の印は書かない（会話・再起動後の読み直しの対象にならない）
