"""接続中の表示と失敗の帯に、実際に使った接続方式が出ることを、窓を開かずに確かめる（左上の接続欄の選択とは別。2026-12-03）。"""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.gui.test_dom_behavior import NODE, STATIC, assert_scenario_check_fails, run_scenario

pytestmark = pytest.mark.skipif(NODE is None, reason="node が無いので、画面の JavaScript の動きは確かめられない")


def test_the_real_method_is_shown_even_when_the_toolbar_says_telnet():
    assert run_scenario("connect_kind") == {"failed": True, "connected": True}


def test_dropping_the_method_from_the_failure_band_is_noticed(tmp_path: Path):
    assert_scenario_check_fails("connect_kind", tmp_path, "[...tried, result.message]", "[result.message]")


def test_the_toolbar_says_it_is_for_a_direct_connection():
    html = (STATIC / "index.html").read_text("utf-8")
    assert '>直接接続</span>\n      <select id="kind"' in html
