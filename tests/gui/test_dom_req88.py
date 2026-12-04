"""REQ-88 の画面の動きを、窓を開かずに確かめる。本物の terminal.js・index.html を node の簡易の DOM で動かす（tests/gui/dom_harness.js）。

- 自分で打った依頼の文の全角の空白は、会話の吹き出し（今の依頼・積んだ前の依頼・前の会話を開いたとき）にそのまま出る（dom_scenarios/chat_req88.js）
- 設定の画面の直し（件37〜41）は、dom_scenarios/settings_req88.js

見張りの確かめ：吹き出しの文字を書き換える・押せなくする条件を外す、などをした terminal.js では、シナリオの確かめで落ちる。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.gui.test_dom_behavior import NODE, assert_scenario_check_fails, run_scenario

pytestmark = pytest.mark.skipif(NODE is None, reason="node が無いので、画面の JavaScript の動きは確かめられない")


def test_the_full_width_space_in_the_users_own_ask_shows_as_it_is_in_every_bubble():
    result = run_scenario("chat_req88")
    assert result == {"bubble": True, "stacked": True, "escaped": True, "hopReplaced": True, "previous": True}


def test_the_maximize_buttons_are_icons_with_a_name_and_the_ai_button_name_and_the_storage_mode_button_follow_the_decision():
    result = run_scenario("settings_req88")
    assert result == {"icons": True, "logButton": True, "storageMode": True}


# ---- 見張りの確かめ：次の行を壊した terminal.js では、シナリオの確かめで落ちる（道具が何も見ていない、ではない） ----


def test_not_disabling_the_mode_button_while_the_current_mode_is_chosen_is_noticed(tmp_path: Path):
    assert_scenario_check_fails("settings_req88", tmp_path, "    $('storage-mode-open').disabled = storageModeIsCurrent();", "    $('storage-mode-open').disabled = false;")


def test_pressing_the_mode_button_with_the_current_mode_asking_for_a_plan_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(
        "settings_req88", tmp_path, "    if (storageModeIsCurrent()) return;   // 今のモードのままでは、何もしない（ボタンも押せない）\n", "",
    )


def test_writing_text_into_the_maximize_button_instead_of_the_names_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(
        "settings_req88", tmp_path, "      button.setAttribute('aria-label', label);", "      button.textContent = label;\n      button.setAttribute('aria-label', label);",
    )


def test_taking_the_press_on_the_icon_as_a_drag_start_is_noticed(tmp_path: Path):
    assert_scenario_check_fails("settings_req88", tmp_path, "if (state.maximized || button.contains(event.target) || (typeof event.button", "if (state.maximized || event.target === button || (typeof event.button")


def test_not_showing_the_replacement_line_in_the_approval_is_noticed(tmp_path: Path):
    assert_scenario_check_fails("chat_req88", tmp_path, "        if (a.hop.host_replaced) nodes.push(", "        if (false) nodes.push(")


def test_re_escaping_the_users_own_ask_in_the_bubble_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(
        "chat_req88", tmp_path, "$('ai-user-bubble').textContent = ai.userText;", "$('ai-user-bubble').textContent = ai.userText.replace(/\\u3000/g, ' ');",
    )
