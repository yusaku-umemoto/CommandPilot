"""REQ-96（ADR-0046）の画面の動きを、窓を開かずに確かめる。本物の terminal.js・index.html を node の簡易の DOM（tests/gui/dom_harness.js）で動かす。
偽の api・偽の画面の知らせだけで動かし、機器にも LLM にもつながない。

確かめること：接続していないタブで入力欄と［送信］が使える（案内・送り先が送る前から出る）／依頼は欄の番号で頼む／行った操作が1行ずつ会話に出て、機器名は文字のまま／
接続の一覧のカード（初めの選び方・［すべて選ぶ］・0台は押せない・1 秒は押せない・人が実際に押したときだけ・答えは番号の並びか「やめる」）／中止は欄の番号で／
空のタブに1台つないでも会話が消えない／調査の文は入力欄に入るだけ／接続の呼び出しに頼みの印が付く。

見張りの確かめ：欄の番号で頼む・人が実際に押したときだけ受ける・textContent で入れる、のどれかを壊した terminal.js では、シナリオの確かめで落ちる。
"""

from __future__ import annotations

from pathlib import Path

from tests.gui.test_dom_behavior import STATIC, assert_scenario_check_fails, run_node, run_scenario

NAME = "ai_app_req96"


def test_the_unconnected_tab_can_ask_for_app_operations_and_the_connect_list_card_behaves_as_decided():
    result = run_scenario(NAME)
    assert result["unconnectedUsable"] is True and result["asked"] is True and result["lines"] == 3
    assert result["pickInitial"] is True and result["pickAnswer"] == [{"device": 1}, {"device": 3}] and result["cancel"] is True
    assert result["forgot"] is True and result["connected"] is True and result["operations"] is True


def test_not_calling_the_app_start_door_with_the_pane_number_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "result = await api().ai_app_start(pane, sent, ai.profileId === '' ? null : ai.profileId);",
                                "result = { ok: true, app: true };")


def test_accepting_the_connect_button_from_a_made_click_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "      if (event.isTrusted !== true || connect.disabled) return;\n      const chosen",
                                "      if (connect.disabled) return;\n      const chosen")


def test_accepting_the_check_boxes_from_a_made_event_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "if (event.isTrusted !== true || a.stale === true || a.sending === true || aiDelayLeft(a) > 0) {\n          box.checked = a.checked[index];",
                                "if (a.stale === true || a.sending === true) {\n          box.checked = a.checked[index];")


def test_letting_the_list_be_answered_within_one_second_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "const locked = a.stale === true || a.sending === true || aiDelayLeft(a) > 0;\n    const count",
                                "const locked = a.stale === true || a.sending === true;\n    const count")


def test_starting_with_everything_selected_when_nothing_was_preselected_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "a.checked = a.items.map((_item, index) => a.preselected.includes(index));",
                                "a.checked = a.items.map(() => true);")


def test_putting_the_machine_names_in_as_html_is_noticed(tmp_path: Path):
    """機器名を HTML として入れる形に壊すと、画面の部品（harness）が innerHTML を断って、シナリオが落ちる。"""
    source = (STATIC / "terminal.js").read_text("utf-8")
    old = "row.append(box, aiEl('span', 'cp-ai-pick-name', item.name),"
    assert old in source
    broken = tmp_path / "terminal-broken-html.js"
    broken.write_text(source.replace(old, "const named = aiEl('span', 'cp-ai-pick-name'); named.innerHTML = item.name; row.append(box, named,"), encoding="utf-8")
    done = run_node(NAME, broken)
    assert done.returncode != 0 and "innerHTML は使わない" in done.stderr


def test_the_new_screen_code_never_uses_innerHTML_or_eval():
    source = (STATIC / "terminal.js").read_text("utf-8")
    start = source.index("// ---- 接続する機器のチェックの一覧のカード（REQ-96")
    block = source[start : source.index("const renderAiAsk = tab =>", start)]
    appdo = source[source.index("const appDo = event =>") : source.index("// ---------------------------------------------------------------- Python→画面")]
    for text in (block, appdo):
        assert "innerHTML" not in text and "eval(" not in text and "insertAdjacentHTML" not in text


def test_not_putting_the_pane_number_on_the_answer_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "result = await api().ai_answer(askGen, ask.id,", "result = await api().ai_answer(tab.gen, ask.id,")


def test_losing_the_conversation_when_the_empty_tab_gets_connected_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "      if (tab.ai.appRunning !== true) {\n        forgetAppPane(tab);",
                                "      if (true) {\n        forgetAppPane(tab);")


def test_not_adding_the_request_mark_to_the_connect_call_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "      params.app_request = tab.appRequest;\n", "")
