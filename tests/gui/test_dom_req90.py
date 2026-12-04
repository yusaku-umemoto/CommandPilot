"""REQ-90 の画面の動きを、窓を開かずに確かめる。本物の terminal.js・index.html を node の簡易の DOM で動かす（tests/gui/dom_harness.js）。

設定の「更新」タブの［更新する］（出す条件・進み具合・［やめる］・確認の画面の数と答え・止まった理由）と、入れ替えた後の初めての起動の結果は、dom_scenarios/update_req90.js。
見張りの確かめ：大事な行を壊した terminal.js では、シナリオの確かめで落ちる。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.gui.test_dom_behavior import NODE, STATIC, assert_scenario_check_fails, run_scenario

pytestmark = pytest.mark.skipif(NODE is None, reason="node が無いので、画面の JavaScript の動きは確かめられない")

NAME = "update_req90"


def test_the_start_button_the_progress_the_confirm_screen_and_the_launch_notice_work_as_decided():
    result = run_scenario(NAME)
    assert result == {"notice": True, "shown": True, "progress": True, "cancelled": True, "confirm": True, "no": True, "refused": True,
                      "failed": True, "source": True}


def test_the_update_result_stays_when_the_startup_check_finds_a_newer_version_later():
    """入れ替えの結果の知らせが出た起動で、起動時の確認が「新しい版がある」を後から返しても、結果の知らせは上書きされない（依頼書 §4・§5）。"""
    assert run_scenario("update_req90_launch") == {"plain": True, "failedKept": True}


def test_overwriting_the_update_result_with_the_newer_notice_is_noticed(tmp_path: Path):
    assert_scenario_check_fails("update_req90_launch", tmp_path, "    if (updateNoticeShown) return;", "    if (false) return;")


def test_the_update_screen_code_never_builds_html_and_sends_nothing_but_the_answer():
    source = (STATIC / "terminal.js").read_text("utf-8")
    start = source.index("// ［更新する］（REQ-90）")
    end = source.index("window.commandpilot = { receive(event)")
    block = source[start:end]
    for word in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write"):
        assert word not in block, word
    assert "api().update_start()" in block and "api().update_cancel()" in block and "api().update_answer(yes)" in block
    assert "api().update_launch_notice()" in block
    for word in ("http://", "https://", "plan.json", "staging"):
        assert word not in block, word  # 画面から URL・パス・版は渡さない


# ---- 見張りの確かめ ----


def test_showing_the_start_button_for_a_source_run_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "$('update-start').hidden = updateIsSource;", "$('update-start').hidden = false;")


def test_calling_start_for_a_source_run_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "if (updateWorking || updateIsSource) return;", "if (updateWorking) return;")


def test_not_blocking_the_start_button_while_preparing_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "$('update-start').disabled = working;", "$('update-start').disabled = false;")


def test_not_showing_the_progress_text_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "if (typeof event.text === 'string') updateSay(event.text);", "")


def test_not_showing_the_lines_of_the_confirm_screen_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "item.textContent = String(line);", "item.textContent = '';")


def test_the_yes_button_that_answers_no_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "addEventListener('click', () => updateAnswer(true));", "addEventListener('click', () => updateAnswer(false));")


def test_escape_that_installs_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "    event.preventDefault();\n    updateAnswer(false);\n  });", "    event.preventDefault();\n    updateAnswer(true);\n  });")


def test_not_going_back_after_a_stopped_update_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(
        NAME, tmp_path,
        "'更新を始められませんでした', true);\n      updateSetWorking(false);\n      return;\n    }\n    if (event.type === 'update_cancelled')",
        "'更新を始められませんでした', true);\n      return;\n    }\n    if (event.type === 'update_cancelled')",
    )


def test_offering_the_open_button_for_the_launch_result_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "    $('update-banner-open').hidden = true;\n", "")


def test_not_asking_for_the_launch_result_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "    runUpdateLaunchNotice().then(runStartupUpdateCheck);", "    runStartupUpdateCheck();")
