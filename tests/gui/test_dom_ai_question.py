"""AI の質問のカードの画面の動きを、窓を開かずに確かめる（REQ-73。ADR-0038。tests/gui/dom_scenarios/ai_question.js）。

本物の ``terminal.js`` と ``index.html`` を node の簡易の DOM で動かす（見ない：ブラウザの本物の描き方・フォーカス。それは ui のテストと手での確認が見る）。
最後の確かめは見張り：押したときだけ受ける・1 秒・全部に答えるまで押せない、の行を壊した terminal.js では、シナリオが落ちる。
"""

from __future__ import annotations

import pytest

from tests.gui.test_dom_behavior import NODE, assert_scenario_check_fails, run_scenario

pytestmark = pytest.mark.skipif(NODE is None, reason="node が無いので、画面の JavaScript の動きは確かめられない")


def test_html_in_the_question_and_the_choices_is_shown_as_plain_text():
    assert run_scenario("ai_question")["htmlAsText"] is True


def test_the_recommended_mark_is_shown_and_nothing_is_selected_by_default():
    assert run_scenario("ai_question")["recommended"] is True


def test_the_answer_button_is_held_until_every_question_is_answered_and_the_other_text_is_typed_by_a_person():
    assert run_scenario("ai_question")["gated"] is True


def test_nothing_can_be_pressed_for_one_second_and_no_focus_is_set():
    assert run_scenario("ai_question")["delay"] is True


def test_the_choices_and_the_typed_text_survive_a_redraw_and_a_collapse():
    result = run_scenario("ai_question")
    assert result["keeps"] is True and result["attention"] is True


def test_the_answer_goes_back_with_the_id_and_the_chosen_items_and_the_progress_lines_are_kept():
    result = run_scenario("ai_question")
    assert result["answered"] is True and result["progress"] is True and result["closed"] is True


def test_the_pane_and_the_tab_show_the_mark_while_a_question_waits_even_when_the_pane_is_folded():
    assert run_scenario("ai_question")["attention"] is True


def test_the_harness_notices_when_the_question_card_code_breaks(tmp_path):
    """見張りの確かめ：カードの主な1行を壊した terminal.js では、シナリオの確かめで落ちる（道具が何も見ていない、ではない）。"""
    # 人が押したときだけ［答える］を送る
    assert_scenario_check_fails("ai_question", tmp_path, "      if (event.isTrusted !== true) return;\n      if (a.submit.disabled) return;", "      if (a.submit.disabled) return;")
    # 人が打った文字だけを受ける
    assert_scenario_check_fails("ai_question", tmp_path, "        if (event.isTrusted !== true) {\n          otherInput.value = a.others[index];", "        if (false) {\n          otherInput.value = a.others[index];")
    # 出てから 1 秒は押せない形・押しても選ばれない
    assert_scenario_check_fails("ai_question", tmp_path, "const locked = a.stale === true || a.sending === true || aiDelayLeft(a) > 0;", "const locked = a.stale === true || a.sending === true;")
    assert_scenario_check_fails("ai_question", tmp_path, "          if (a.stale === true || a.sending === true || aiDelayLeft(a) > 0) return;\n          a.picks[index] = { choice: i + 1 };",
                                "          a.picks[index] = { choice: i + 1 };")
    # 全部に答えるまで［答える］は押せない
    assert_scenario_check_fails("ai_question", tmp_path, "a.submit.disabled = locked || !complete;", "a.submit.disabled = locked;")
    # 選んだものは問いごとに持ち、描き直しても部品を使い回す
    assert_scenario_check_fails("ai_question", tmp_path, "    if (a.card !== undefined) return a.card;\n", "")
    # 「その他」を選んだときだけ書く欄を出す
    assert_scenario_check_fails("ai_question", tmp_path, "      part.otherInput.hidden = !otherOn;", "      part.otherInput.hidden = false;")
    # 答えの形：選んだ番号か、その他の文
    assert_scenario_check_fails("ai_question", tmp_path, "return pick.other === true ? { other: a.others[index].trim() } : { choice: pick.choice };", "return { choice: pick.choice };")
    # 欄の端・タブの印は、今の「質問」の印のまま出る
    assert_scenario_check_fails("ai_question", tmp_path, "if (ai.ask !== null) return ai.ask.kind === 'approval' ? 'approval' : 'question';", "if (ai.ask !== null) return '';")
