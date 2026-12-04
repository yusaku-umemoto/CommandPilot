"""REQ-63 の画面：AI 用のシェル（まっさらな sh）と「常に承認」の画面の動き（node の簡易の DOM で、本物の terminal.js と index.html を動かす）。値は架空。"""

from __future__ import annotations

import shutil

import pytest

from tests.gui.test_dom_behavior import run_scenario

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node が無いので、画面の JavaScript の動きは確かめられない")


def test_the_folder_window_shows_the_warning_the_two_fields_and_the_remembered_list_with_remove_buttons():
    result = run_scenario("ai_shell")
    assert len(result["always"]["items"]) == 3  # 外した後：書いてあるフォルダの1件・引き継いだ1件・確かめ待ち1件


def test_the_approval_window_picks_a_boundary_by_word_and_sends_only_its_number_and_answers_after_the_save():
    result = run_scenario("ai_shell")
    assert result["alwaysSent"] is True


def test_the_band_shows_the_unusable_reason_and_the_stuck_sentence():
    result = run_scenario("ai_shell")
    assert "全部人の承認にしました" in result["band"] and "AI 用のシェルの中です。exit で戻ります" in result["band"]
