"""変更の依頼の報告の［端末に入れる］と、変更の依頼の知らせの行（REQ-83）を、窓を開かずに確かめる。本物の terminal.js・index.html を node の簡易の DOM で動かす
（tests/gui/dom_harness.js）。

確かめること：一覧にあるコードの囲みだけに［端末に入れる］が出る・AI の操作中と承認や質問の待ちの間は押せない・押すと入れる口が文字だけで呼ばれ打鍵の口には何も
送られない（Enter が送られない）・見出しが並びの値から出る・変更の依頼の知らせの行が出る。

見張りの確かめ：主な行を壊した terminal.js では、シナリオの確かめで落ちる。
"""

from __future__ import annotations

from pathlib import Path

from tests.gui.test_dom_behavior import STATIC, assert_scenario_check_fails, run_scenario

NAME = "ai_insert_command"


def test_the_insert_button_follows_the_decided_rules_and_never_sends_enter():
    result = run_scenario(NAME)
    assert result["notice"] == "この AI は調べるだけで、変更はしません。確かめた結果と手順を示します"
    assert result["heads"] == ["結論", "確かめた項目", "未解明の点", "次にできること"] and result["headFromLayout"] is True
    assert result["blockedInAiTurn"] is True and result["blockedInAsk"] is True
    assert result["inserted"] == 1 and result["refused"] is True and result["disconnected"] is True


def test_not_blocking_the_button_during_the_ai_turn_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "const aiInsertBlocked = tab => tab.aiTurn === true ||", "const aiInsertBlocked = tab => false ||")


def test_not_blocking_the_button_while_a_question_waits_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "|| tab.ai.ask !== null || tab.connected !== true;", "|| tab.connected !== true;")


def test_not_redrawing_the_buttons_when_the_state_changes_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "    refreshInsertButtons();\n  };\n  const openAiReport", "  };\n  const openAiReport")


def test_sending_the_command_through_the_typing_door_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "result = await api().ai_insert_command(tab.gen, text);", "result = await api().send_input(tab.gen, text + '\\r');")


def test_putting_the_button_on_every_code_box_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "insertable.commands.includes(body) ? insertable.tab : null", "insertable.tab")


def test_taking_the_heading_from_the_code_instead_of_the_layout_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "aiEl('h4', 'cp-ai-report-head', heads.next)", "aiEl('h4', 'cp-ai-report-head', '次にできること')")


def test_not_showing_the_request_notice_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "if (ai.requestNotice !== '') items.push(['cp-ai-request-notice', ai.requestNotice]);", "")


def test_the_screen_code_for_the_insert_button_never_uses_html_strings_and_has_no_enter():
    source = (STATIC / "terminal.js").read_text("utf-8")
    start = source.index("// insertTab を渡すと")
    end = source.index("const AI_INLINE")
    block = source[start:end]
    for word in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write"):
        assert word not in block, word
    assert "\\r" not in block and "send_input" not in block and "terminal.paste" not in block  # Enter を送る・打鍵の口を呼ぶ書き方は無い
    assert "ai_insert_command" in block
