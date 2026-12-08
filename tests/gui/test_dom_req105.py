"""REQ-105 の画面の動きを、窓を開かずに確かめる。本物の terminal.js・index.html・app.css を node の簡易の DOM（tests/gui/dom_harness.js）で動かす。偽の api・偽の画面の知らせだけで動かす。

確かめること：貼り付けた一覧があるとき、吹き出しには入力欄に書いた文が全部そのまま出る（「貼り付けた一覧：N 行」に置き換えない。改行・タブ・全角の空白は残り、
見えない文字だけ \\uNNNN になる。HTML にならない）／次の依頼の後も、前の依頼の吹き出しに全文が残る／行の数が無い知らせ・送った文が残っていない知らせでは本体の文が出る／
接続中のタブの送り方でも同じ／利用者の側の吹き出しは、長いとき中でスクロールできる。

見張りの確かめ：守りの行を壊した terminal.js では、シナリオの確かめで落ちる（送った文を使わず本体の文に戻したとき・見えない文字の置き換えを外したとき ほか）。
"""

from __future__ import annotations

from pathlib import Path

from tests.gui.test_dom_behavior import STATIC, assert_scenario_check_fails, run_scenario

NAME = "ai_register_req105"
SOURCE = (STATIC / "terminal.js").read_text("utf-8")
CSS = (STATIC / "app.css").read_text("utf-8")
USE_SENT = "return lines > 0 && typeof ai.sentText === 'string' && ai.sentText !== '' ? ownText(ai.sentText) : ask;"


def test_the_bubble_shows_the_whole_sent_text_for_a_pasted_list_on_both_kinds_of_tab():
    result = run_scenario(NAME)
    for key in ("whole", "keepsLayout", "stacked", "noSentText", "failedStart", "connected"):
        assert result[key] is True, key


def test_the_user_bubble_scrolls_inside_when_long_and_never_cuts_the_text():
    line = next(item for item in CSS.splitlines() if ".cp-ai-bubble.pilot-bubble--me" in item)
    assert "max-height: 40vh" in line and "overflow-y: auto" in line
    assert "overflow-wrap: anywhere" in CSS and "white-space: pre-wrap" in CSS  # 折り返しは今もある
    assert "貼り付けた一覧：${" not in SOURCE  #「貼り付けた一覧：N 行」への置き換えは無い


# ---- 守りの行

def test_going_back_to_the_text_from_the_body_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, USE_SENT, "return ask;")


def test_leaving_the_invisible_characters_as_they_are_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, USE_SENT, "return lines > 0 && typeof ai.sentText === 'string' && ai.sentText !== '' ? ai.sentText : ask;")


def test_showing_the_sent_text_without_a_pasted_list_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, USE_SENT, "return typeof ai.sentText === 'string' && ai.sentText !== '' ? ownText(ai.sentText) : ask;")


def test_not_remembering_the_sent_text_on_the_unconnected_tab_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "ai.sentText = sent;   // 吹き出しに出す、送った文（REQ-105。メモリの中だけ）\n", "")


def test_not_remembering_the_sent_text_on_the_connected_tab_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "    ai.sentText = sent;   // 吹き出しに出す、送った文（REQ-105。メモリの中だけ。アプリの操作の依頼が始まった知らせで使い、使ったら空に戻す）\n", "")


def test_keeping_the_sent_text_after_a_failed_start_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "    ai.busy = false;\n    if (!result.ok) ai.sentText = '';\n    if (tab.closed) return result;", "    ai.busy = false;\n    if (tab.closed) return result;")


def test_keeping_the_sent_text_after_it_was_used_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "userText: appUserText(event, ai), sentText: '',", "userText: appUserText(event, ai),")
