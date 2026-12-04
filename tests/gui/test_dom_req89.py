"""REQ-89 の画面の動きを、窓を開かずに確かめる。本物の terminal.js・index.html を node の簡易の DOM で動かす（tests/gui/dom_harness.js）。

設定の「更新」タブ（確認・結果・変更の内容・Releases のページ・ソースからの案内・まとめた［保存］）と、起動時の新しい版の帯は、dom_scenarios/update_req89.js。
見張りの確かめ：大事な行を壊した terminal.js では、シナリオの確かめで落ちる。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.gui.test_dom_behavior import NODE, assert_scenario_check_fails, run_scenario

pytestmark = pytest.mark.skipif(NODE is None, reason="node が無いので、画面の JavaScript の動きは確かめられない")


def test_the_update_tab_and_the_startup_banner_work_as_decided():
    result = run_scenario("update_req89")
    assert result == {"banner": True, "tab": True, "newer": True, "results": True, "save": True, "source": True}


# ---- 見張りの確かめ ----


def test_rewriting_the_notes_instead_of_putting_them_in_as_they_are_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(
        "update_req89", tmp_path, "          $('update-notes').textContent = result.notes;", "          $('update-notes').textContent = result.notes.replace(/</g, '＜');",
    )


def test_showing_the_banner_for_every_answer_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(
        "update_req89", tmp_path, "result.state !== 'newer' || typeof result.latest !== 'string' || result.latest === '') return;", "result.state === 'off') return;",
    )


def test_not_disabling_the_check_button_while_checking_is_noticed(tmp_path: Path):
    assert_scenario_check_fails("update_req89", tmp_path, "    $('update-check').disabled = true;\n", "")


def test_showing_the_releases_button_for_the_latest_version_too_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(
        "update_req89", tmp_path, "    $('update-open-releases').hidden = true;\n    updateSay('確認しています…');", "    updateSay('確認しています…');",
    )


def test_leaving_the_update_check_out_of_the_save_order_is_noticed(tmp_path: Path):
    assert_scenario_check_fails("update_req89", tmp_path, "'llm_roles', 'voice', 'update'];", "'llm_roles', 'voice'];")
