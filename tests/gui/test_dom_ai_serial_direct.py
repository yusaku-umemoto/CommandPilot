"""接続欄から直接接続したシリアルのタブの AI の欄と「シリアル」フォルダ（REQ-80。ADR-0041）の画面の動きを、窓を開かずに確かめる。
本物の terminal.js・index.html を node の簡易の DOM で動かす（tests/gui/dom_harness.js）。

見張りの確かめ：機種の選択を開始の口へ渡す行・選ぶまで押せない条件・フォルダの右クリックを隠す行・引っぱれなくする行を消した terminal.js では、
シナリオの確かめで落ちる。
"""

from __future__ import annotations

from pathlib import Path

from tests.gui.test_dom_behavior import assert_scenario_check_fails, run_scenario

NAME = "ai_serial_direct"


def test_the_serial_tab_can_use_the_pane_the_platform_select_works_and_the_serial_folder_is_fixed():
    assert run_scenario(NAME) == {"serialFolder": True, "firstRun": True, "guessed": True, "blocked": True, "passed": True, "kept": True, "perTab": True, "telnet": True}


def test_not_passing_the_platform_to_the_start_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "ai.hopInSession === true, ...aiPlatformArgs(tab));", "ai.hopInSession === true);")


def test_allowing_the_start_without_a_platform_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "const platformMissing = tab => isDirectSerial(tab) && aiPlatformOf(tab.ai) === '';", "const platformMissing = () => false;")


def test_losing_the_choice_when_reconnecting_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "profileId: tab.ai.profileId, platform: tab.ai.platform };", "profileId: tab.ai.profileId };")


def test_not_putting_the_guess_into_the_default_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "tab.ai.platform = tab.ai.platformGuess;", "tab.ai.platform = '';")


def test_showing_rename_and_remove_for_the_serial_folder_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "$(id).hidden = isSerialFolder(path);", "$(id).hidden = false;")


def test_letting_the_serial_folder_be_dragged_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "summary.draggable = !isSerialFolder(path);", "summary.draggable = true;")


def test_opening_the_pane_for_telnet_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "    if (tab.request === null || typeof tab.request.device_name !== 'string' || tab.request.device_name === '') {\n      if (isDirectSerial(tab)) return '';",
                                "    if (tab.request === null || typeof tab.request.device_name !== 'string' || tab.request.device_name === '') {\n      return '';")
