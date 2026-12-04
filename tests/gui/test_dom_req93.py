"""REQ-93 件4・件12：接続が終わったときの片付け。本物の terminal.js を node の簡易の DOM で動かす（窓・機器・LLM は使わない）。

AI の実行中・承認待ち・質問待ち・人の番・始める途中に、手動の切断・再接続・機器からの切断・タブを閉じる、のどれをしても、実行中の表示が残らず、
同じタブでまた AI を使え、終わりの知らせと報告にたどり着ける。古い番号の知らせは、新しい接続の欄に入らない。確認の画面は、そのタブの分だけ閉じる。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.gui.test_dom_behavior import assert_scenario_check_fails, run_scenario

NAME = "disconnect_req93"


def test_every_way_a_connection_ends_clears_the_ai_marks_and_only_that_tabs_dialogs():
    assert run_scenario(NAME) == {"phases": 4, "closed": 20}


@pytest.mark.parametrize("old, new", [
    ("if (tab.gen && !tab.closed && aiWorking(tab)) aiTails.set(tab.gen, { tab, ai: tab.ai });", ""),  # 終わりの知らせを受けない
    ("receiveAi(tab, event, ai);", "receiveAi(tab, event);"),  # 新しい接続の欄に書く
    ("if (pasteAsk !== null && pasteAsk.tab === tab) {", "if (pasteAsk !== null) {"),  # 別のタブの確認も閉じる
    ("  const settleTab = tab => {\n    tab.connected = false;", "  const settleTab = tab => {\n    tab.connected = false;\n    return;"),
    ("if (tab.ai !== ai || tab.closed) return result;", ""),  # 断りの文が、新しい接続の欄に出る
    ("if (tab.closed || !tab.connected || tab.gen !== gen) return false;", "if (tab.closed) return false;"),  # 切れた後に、確認の画面が開く
])
def test_breaking_the_cleanup_is_noticed(tmp_path: Path, old: str, new: str):
    assert_scenario_check_fails(NAME, tmp_path, old, new)
