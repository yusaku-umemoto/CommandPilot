"""AI の入力欄の操作を、窓を開かずに確かめる（決定者 2026-12-08。tests/gui/dom_scenarios/ai_input_keys.js）。

Enter で送信・Shift+Enter と変換中の Enter は送らない・動いている間は送信ボタンが中止ボタン・質問の選択肢のダブルクリックで答える。
"""

from __future__ import annotations

import pytest

from tests.gui.test_dom_behavior import NODE, assert_scenario_check_fails, run_scenario

pytestmark = pytest.mark.skipif(NODE is None, reason="node が無いので、画面の JavaScript の動きは確かめられない")


def test_enter_sends_and_shift_enter_or_an_ime_enter_does_not():
    assert run_scenario("ai_input_keys")["enter"] is True


def test_the_send_button_is_a_stop_button_while_the_ai_runs():
    assert run_scenario("ai_input_keys")["stop"] is True


def test_a_double_click_on_a_choice_answers_only_when_every_question_is_answered():
    result = run_scenario("ai_input_keys")
    assert result["doubleClick"] is True and result["twoQuestions"] is True


def test_the_harness_notices_when_the_rules_break(tmp_path):
    assert_scenario_check_fails("ai_input_keys", tmp_path, "if (event.key !== 'Enter' || event.shiftKey || event.isComposing === true", "if (event.key !== 'Enter'")
    assert_scenario_check_fails("ai_input_keys", tmp_path, "    if (current.ai.running) {   // 動いている間は中止ボタン", "    if (false) {")
    assert_scenario_check_fails("ai_input_keys", tmp_path, "        button.addEventListener('dblclick', event => {\n          if (event.isTrusted !== true) return;", "        button.addEventListener('dblclick', event => {")
    assert_scenario_check_fails("ai_input_keys", tmp_path, "          if (!a.submit.disabled) answerAi(tab, a, aiQuestionAnswerValue(a));", "")
