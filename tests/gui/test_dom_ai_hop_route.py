"""AI の欄の「ほかの機器へは、今の機器から乗り込む」のチェック（REQ-79）の画面の動きを、窓を開かずに確かめる。
本物の terminal.js・index.html を node の簡易の DOM で動かす（tests/gui/dom_harness.js）。

見張りの確かめ：チェックの値を開始の口へ渡す行・タブごとに持つ状態を消した terminal.js では、シナリオの確かめで落ちる。
"""

from __future__ import annotations

from pathlib import Path

from tests.gui.test_dom_behavior import assert_scenario_check_fails, run_scenario

NAME = "ai_hop_route"


def test_the_check_is_off_by_default_kept_per_tab_locked_while_running_and_passed_to_the_start():
    assert run_scenario(NAME) == {"default": True, "perTab": True, "passed": True, "locked": True, "off": True}


def test_not_passing_the_check_to_the_start_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "ai.rag === true, ai.hopInSession === true, ...aiPlatformArgs(tab));", "ai.rag === true, false, ...aiPlatformArgs(tab));")


def test_sharing_the_check_between_tabs_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "    hopInSession: false,   //", "    hopInSession: true,   //")


def test_allowing_the_check_to_change_while_running_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "$('ai-hop-route-use').disabled = ai.running || ai.busy;", "$('ai-hop-route-use').disabled = false;")
