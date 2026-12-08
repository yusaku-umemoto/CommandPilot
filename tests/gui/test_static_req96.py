"""REQ-96（ADR-0046）の画面とブリッジの作りを、ファイルの中身で確かめる：新しい口は3つだけで、画面が全部使う／接続の一覧への答えも承認と同じ ``ai_answer`` の1か所／
一覧のカードは人が実際に押したときだけ受ける／頼みの印は接続の設定に渡らない／画面は HTML を作らない。
"""

from __future__ import annotations

import re
from pathlib import Path

from commandpilot.gui.bridge import PUBLIC_NAMES

SRC = Path(__file__).resolve().parents[2] / "src" / "commandpilot"
STATIC = SRC / "gui" / "static"
JS = (STATIC / "terminal.js").read_text("utf-8")
HTML = (STATIC / "index.html").read_text("utf-8")
CSS = (STATIC / "app.css").read_text("utf-8")


def block(source: str, start: str, end: str) -> str:
    begin = source.index(start)
    return source[begin : source.index(end, begin)]


def test_the_screen_calls_each_of_the_three_new_doors_and_only_those_that_exist():
    for name in ("ai_app_options", "ai_app_start", "ai_app_forget"):
        assert name in PUBLIC_NAMES and f"api().{name}(" in JS, name
    called = set(re.findall(r"api\(\)\.([a-z_0-9]+)\(", JS))
    assert called <= set(PUBLIC_NAMES)


def test_the_answer_to_the_connect_list_goes_through_the_one_answer_function_that_the_approval_uses():
    assert JS.count("api().ai_answer(") == 1  # 承認も AI の質問も接続の一覧も、同じ1か所（承認を差し込む別の道は作らない）
    pick = block(JS, "const connectPickCard = (tab, a) =>", "const renderAiAsk = tab =>")
    assert pick.count("answerAi(tab, a,") == 2  # ［N 台に接続］と［やめる］
    assert "ai_answer" not in pick and "binding_hash" not in pick  # 照合値は付けない（承認の答えではない）
    assert "approve" not in pick


def test_every_handler_of_the_connect_list_requires_a_real_human_action_and_does_not_move_the_focus():
    pick = block(JS, "const connectPickCard = (tab, a) =>", "const renderAiAsk = tab =>")
    assert len(re.findall(r"addEventListener\('(?:click|change)'", pick)) == 4  # チェック・［すべて選ぶ］・［N 台に接続］・［やめる］
    assert pick.count("event.isTrusted !== true") == 4
    assert ".focus()" not in pick and "autofocus" not in pick


def test_the_connect_list_is_shown_only_through_the_ask_card_with_the_one_second_rule():
    ask = block(JS, "const renderAiAsk = tab =>", "// ---- 報告（REQ-77）")
    assert "a.kind === 'connect_pick'" in ask and "aiDelayLeft(a)" in ask
    refresh = block(JS, "const connectPickRefresh = a =>", "const connectPickCard = (tab, a) =>")
    assert "aiDelayLeft(a) > 0" in refresh and "count === 0" in refresh  # 出てから 1 秒は押せない・0台は押せない


def test_the_request_mark_is_attached_to_the_connect_call_only_and_is_used_once():
    connect = block(JS, "const connectTab = async (tab, request, accept", "tab.heldPassword = '';")
    assert "params.app_request = tab.appRequest;" in connect and "tab.appRequest = null;" in connect
    for source in ("gui/form.py", "gui/device_request.py"):
        assert "app_request" not in (SRC / source).read_text("utf-8")  # 接続の設定を作る側は、印を読まない（渡らない）
    bridge = (SRC / "gui" / "bridge.py").read_text("utf-8")
    assert bridge.count('params.get("app_request")') == 1


def test_the_new_screen_parts_exist_and_the_text_is_put_in_without_html():
    for element in ('id="ai-app-lines"', 'id="ai-status-dest"'):
        assert element in HTML, element
    assert ".cp-ai-app-line--error" in CSS and ".cp-ai-pick-row" in CSS
    lines = block(JS, "const renderAiApp = tab =>", "// 前の依頼を会話の上に積む")
    assert "textContent" in block(JS, "const aiEl = (tag, cls, text) =>", "// 注意の印") and "innerHTML" not in lines
    assert "'「コアスイッチに接続して」のように頼めます。機器の調査は、接続してから頼めます'" in JS


def test_the_status_row_still_has_only_its_four_items_and_the_destination_is_a_note():
    state = HTML[HTML.index('<div id="ai-state"') : HTML.index('<ul id="ai-attach-list"')]
    assert len(re.findall(r'class="cp-ai-status-item[^"]*"', state)) == 4
    assert re.search(r'<p id="ai-status-dest" class="cp-prompt-line cp-setting-note"', state)


def test_the_app_events_are_routed_by_the_pane_number_too_and_the_tail_of_a_cut_request_is_kept():
    receive = block(JS, "const receive = event =>", "// 修飾キーの書き分け")
    assert "event.type === 'ai_app_do'" in receive and "const tab = tabByGen.get(event.gen);" in receive
    for kind in ("ai_app_started", "ai_app_line", "ai_app_draft", "ai_app_finished"):
        assert f"case '{kind}':" in receive, kind
    assert "'ai_app_finished'" in block(JS, "const AI_TAIL_TYPES", "const aiWorking")


def test_an_unconnected_tab_sends_through_the_app_door_and_never_through_the_investigation_door():
    start = block(JS, "const startAppAi = async tab =>", "// 資料を添えてあるときは")
    assert "api().ai_app_start(" in start and "ai_start(" not in start
    assert "if (aiAppOnly(tab)) return startAppAi(tab);" in JS
