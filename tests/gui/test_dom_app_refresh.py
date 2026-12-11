"""AI が機器一覧を変えたら機器一覧を描き直す・断られた欄の番号を振り直す（2026-12-08、決定者に頼まれて画面で試して見つけた）。窓は開かない。"""

from __future__ import annotations

from pathlib import Path

from tests.gui.test_dom_behavior import assert_scenario_check_fails, run_scenario

NAME = "ai_app_refresh"


def test_the_tree_is_reloaded_and_a_refused_pane_number_is_replaced():
    result = run_scenario(NAME)
    assert result["reload"] is True and result["repane"] is True


def test_not_reloading_the_tree_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "event.type === 'ai_app_finished') loadDevices();", "event.type === 'ai_app_finished') {}")


def test_keeping_a_refused_pane_number_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "if (!retried && tab.appPane === null) await loadAppOptions(tab, true);", "")
