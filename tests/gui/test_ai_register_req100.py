"""AI の欄の機器の一括登録（REQ-100）：確認の前に、一覧を見分けの部品（app_action）にも LLM にも送らない。
登録の言葉が無い言い方（「Register these devices」「これを機器として追加して」）・アドレスだけの一覧・接続中のタブの扱い（決定者 2026-12-06）。
LLM は偽、機器は偽の端末。値はすべて架空（アドレスは 192.0.2.0/24・198.51.100.0/24・203.0.113.0/24）。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from commandpilot.flows.app_action import TabInfo
from tests.gui.ai_support import FakeTarget
from tests.gui.app_support import AppRig, make_app_rig
from tests.gui.register_support import RegWorld

SECRETS = ("Zq-gui-secret-1", "Zq-gui-secret-2")
TAB_LIST = f"Hostname\tIP\tPW\nsw-c1\t203.0.113.41\t{SECRETS[0]}\nsw-c2\t203.0.113.42\t{SECRETS[1]}"
ADDRESS_ONLY = "192.0.2.51\n192.0.2.52\n192.0.2.53"
SHOW_OUTPUT = "Interface              IP-Address      Status\nGigabitEthernet0/0     192.0.2.1       up\nGigabitEthernet0/1     unassigned      down"
PANE = 50


@pytest.fixture
def world(tmp_path):
    made: list[RegWorld] = []

    def make(**options):
        item = RegWorld(tmp_path / f"w{len(made)}", **options)
        made.append(item)
        return item

    yield make
    for item in made:
        item.close()


@pytest.fixture
def make(tmp_path: Path):
    made: list[AppRig] = []

    def factory(**options) -> AppRig:
        rig = make_app_rig(tmp_path / f"r{len(made)}", **options)
        made.append(rig)
        return rig

    yield factory
    for rig in made:
        rig.close()


def nothing_sent_before_the_confirmation(w: RegWorld, gen: int, *, secrets: tuple[str, ...] = SECRETS) -> dict:
    card = w.wait_ask(gen, "register_send")  # 送る前の確認が先に出る
    assert w.brain.calls == []  # 見分けの部品も、一覧を読む部品も、1回も呼ばれない
    others = [e for e in w.rig.screen.events if e["type"] != "ai_ask"]
    for secret in secrets:
        assert secret in card["text"]  # REQ-101：確認の画面には、伏せずに全部出る（送るかどうかは人が決める）
        assert secret not in json.dumps(others, ensure_ascii=False) and secret not in w.task_text()  # 確認の画面以外・作業記録には出ない
    assert w.answer(gen, card, card["cancel_value"])["ok"] is True  # 送らずにやめる
    w.finished(gen)
    assert w.brain.calls == []
    return card


@pytest.mark.parametrize("phrase", ["Register these devices", "これを機器として追加して", "これを追加して"])
def test_an_unconnected_tab_never_sends_a_pasted_list_before_the_confirmation_even_without_the_register_words(world, phrase):
    w = world()
    pane = w.pane()
    before = w.device_names()
    assert w.start(pane, f"{phrase}\n{TAB_LIST}")["ok"] is True
    card = nothing_sent_before_the_confirmation(w, pane)
    assert "sw-c1" in card["text"] and "203.0.113.42" in card["text"] and "PW" in card["warning"]
    assert w.device_names() == before


def test_an_unconnected_tab_with_address_only_rows_and_a_short_request_is_not_sent_before_the_confirmation(world):
    w = world()
    pane = w.pane()
    assert w.start(pane, "これを追加して\n" + ADDRESS_ONLY)["ok"] is True
    card = nothing_sent_before_the_confirmation(w, pane, secrets=())
    assert "192.0.2.51" in card["text"] and "192.0.2.53" in card["text"]  # 送る文を見せる確認に入る


def test_an_unconnected_tab_with_address_only_rows_and_no_words_is_also_not_sent_before_the_confirmation(world):
    w = world()
    pane = w.pane()
    assert w.start(pane, ADDRESS_ONLY)["ok"] is True
    nothing_sent_before_the_confirmation(w, pane, secrets=())


def test_a_markdown_table_with_a_password_column_in_an_unconnected_tab_is_shown_whole_in_the_confirmation_and_does_not_call_the_llm(world):
    w = world()
    pane = w.pane()
    pasted = f"Register these devices\n| Hostname | IP | Password |\n|---|---|---|\n| sw-m1 | 203.0.113.61 | {SECRETS[0]} |\n| sw-m2 | 203.0.113.62 | {SECRETS[1]} |"
    assert w.start(pane, pasted)["ok"] is True
    card = nothing_sent_before_the_confirmation(w, pane)
    assert "sw-m1" in card["text"] and "password" in card["warning"].casefold()


def test_a_space_aligned_table_with_a_password_column_goes_to_the_confirmation_as_it_is_and_does_not_call_the_llm(world):  # REQ-101：断らない。そのままの文で確認に出す
    w = world()
    pane = w.pane()
    pasted = f"Register these devices\nHostname        IP              Password\nsw-s1           203.0.113.71    {SECRETS[0]}\nsw-s2           203.0.113.72    {SECRETS[1]}"
    assert w.start(pane, pasted)["ok"] is True
    card = nothing_sent_before_the_confirmation(w, pane)
    assert "sw-s1" in card["text"] and "203.0.113.72" in card["text"] and "password" in card["warning"].casefold()
    assert not any("CSV・Excel で添付してください" in line for line in w.lines(pane))


@pytest.mark.parametrize("phrase", ["Register these devices", "これを機器として追加して"])
def test_a_connected_tab_with_an_operation_word_and_delimited_rows_goes_to_the_confirmation_before_anything_is_sent(world, phrase):
    w = world()
    gen = w.connect()
    assert w.api.ai_start(gen, f"{phrase}（タブごとに接続先として）\n{TAB_LIST}", "default")["ok"] is True
    nothing_sent_before_the_confirmation(w, gen)


def test_a_connected_tab_with_the_register_words_still_goes_to_the_confirmation_first(world):
    w = world()
    gen = w.connect()
    assert w.api.ai_start(gen, f"登録して\n{TAB_LIST}", "default")["ok"] is True
    nothing_sent_before_the_confirmation(w, gen)


# ---------------------------------------------------------------- 接続中のタブ：操作らしい言葉が無ければ、今までどおり調査

def connected_target(rig: AppRig, gen: int = 1) -> FakeTarget:
    _device, target = rig.ai.new_device(gen=gen)
    target.device_name = "core-sw01"
    rig.host.tab_infos.append(TabInfo(gen, "core-sw01", "recording", True))
    return target


@pytest.mark.parametrize("pasted", [
    SHOW_OUTPUT,
    "show ip interface brief の結果です。見てください\n" + SHOW_OUTPUT,
    "Jan  1 00:00:01 sw1 link up 192.0.2.1\nJan  1 00:00:02 sw1 link down 192.0.2.2\nJan  1 00:00:03 sw1 ping 192.0.2.3 ok\n原因を調べて",
    "hostname sw1\ninterface Gi0/0\n ip address 192.0.2.1 255.255.255.0\n no shutdown\n調べて",
])
def test_a_connected_tab_without_an_operation_word_goes_to_the_investigation_as_before(make, pasted):
    rig = make()
    target = connected_target(rig)
    result = rig.panes.start(target, pasted, "default")
    assert result["ok"] is True and "app" not in result
    rig.events.wait("ai_finished", gen=1)
    assert rig.part_calls() == 0 and "intake" in rig.brain.parts()  # 見分けの部品も呼ばない
    assert [e for e in rig.events.of("ai_ask", 1) if e.get("kind") == "register_send"] == []
    assert rig.events.of("ai_app_started") == []


def test_a_connected_tab_with_the_word_tab_and_fewer_than_two_delimited_rows_goes_on_to_the_normal_decision(make):
    rig = make()  # 部品は「調査の依頼」と答える
    target = connected_target(rig)
    ask = "タブの状態を見て\nInterface Status\nGi0/0 up\nGi0/1 down"
    result = rig.panes.start(target, ask, "default")
    assert result["ok"] is True and "app" not in result
    rig.events.wait("ai_finished", gen=1)
    assert rig.part_calls() == 1 and rig.brain.parts().index("app_action") < rig.brain.parts().index("intake")  # 今の見分け（部品1回）から調査へ
    assert [e for e in rig.events.of("ai_ask", 1) if e.get("kind") == "register_send"] == []


def test_a_connected_tab_with_the_word_tab_and_one_space_aligned_row_goes_on_to_the_normal_decision(make):
    rig = make()
    target = connected_target(rig)
    ask = "タブを調べて\nInterface              Status\nGi0/0 up\nGi0/1 down"
    result = rig.panes.start(target, ask, "default")
    assert result["ok"] is True and "app" not in result
    rig.events.wait("ai_finished", gen=1)
    assert rig.part_calls() == 1
