"""画面の静的ファイルの検査（REQ-67）：AI が新しいタブを開く口（ai_tab_cancel）・知らせの受け口（後ろでタブを作る・元のタブの表示を奪わない）・
「AI が使用中」の帯の置き場所・題の印・承認の画面の道の選び方・取り消しを呼ぶ場所。窓は開かない。"""

from __future__ import annotations

import re

from commandpilot.gui.bridge import PUBLIC_NAMES
from tests.gui.test_static import STATIC, js_source, part_of, violations


def html() -> str:
    return re.sub(r"<!--.*?-->", "", (STATIC / "index.html").read_text("utf-8"), flags=re.DOTALL)


def function_block(source: str, marker: str, length: int = 900) -> str:
    start = source.index(marker)
    return source[start:start + length]


def test_the_cancel_door_is_public_and_called_from_one_helper_only():
    source = js_source()
    assert "ai_tab_cancel" in PUBLIC_NAMES and len(PUBLIC_NAMES) == 132
    assert source.count("api().ai_tab_cancel(") == 1  # 取り消しは、1つの関数だけが呼ぶ
    helper = function_block(source, "const cancelAiRequest = tab => {", 400)
    assert "api().ai_tab_cancel(id)" in helper and "tab.aiRequest = null" in helper


def test_the_open_tab_notice_is_received_as_a_notice_without_a_tab_and_opens_a_background_tab():
    source = js_source()
    receive = function_block(source, "const receive = event => {", 4000)
    assert receive.index("event.type === 'ai_open_tab'") < receive.index("deadGens.has(event.gen)")  # タブに属さない知らせ
    opener = function_block(source, "const openTabForAi = event => {", 500)
    assert "newTabObject()" in opener and "tabs.push(tab)" in opener and "tab.aiRequest = event.id" in opener
    assert "activate(" not in opener and "addTab(" not in opener  # 元のタブの表示を奪わない（後ろで作る）
    assert "connectTab(tab, { device_name: event.device_name }, null)" in opener


def test_the_connection_call_carries_the_request_number_and_an_empty_tab_is_closed_when_unreachable():
    source = js_source()
    connect = function_block(source, "const connectTab = async", 4200)
    assert "params.ai_request = tab.aiRequest" in connect
    assert "result.ai_close === true" in connect and "closeTab(tab)" in connect
    assert "result.code !== 'host_key_unknown'" in connect  # 知らない鍵の確認のときだけ、頼みを残す


def test_declining_closing_the_band_and_closing_the_tab_all_cancel_the_request():
    source = js_source()
    cancel_key = function_block(source, "const cancelKeyConfirm = async tab => {", 700)
    assert "cancelAiRequest(tab)" in cancel_key  # 断る・帯の×は、ここを通る
    close_tab = function_block(source, "const closeTab = async tab => {", 300)
    assert "cancelAiRequest(tab)" in close_tab


def test_the_borrowed_band_has_its_own_place_and_is_shown_only_for_a_borrowed_tab():
    page = html()
    assert page.count('id="ai-borrowed-band"') == 1
    assert re.search(r'<div id="ai-borrowed-band"[^>]*role="status"[^>]*hidden></div>', page)
    assert page.index('id="lowered-banner"') < page.index('id="ai-borrowed-band"') < page.index('id="storage-banner"')
    source = js_source()
    assert "const borrowedBand = $('ai-borrowed-band')" in source
    render = function_block(source, "const render = () => {", 4200)
    assert "borrowedBand.hidden = !tab.borrowed" in render and "AI が使用中（元のタブ ${tab.borrowedFrom}）" in render
    assert ".cp-ai-borrowed-band" in (STATIC / "app.css").read_text("utf-8")


def test_the_events_for_a_borrowed_tab_are_handled_per_tab():
    source = js_source()
    switch = function_block(source, "case 'ai_borrowed':", 1200)
    assert "tab.borrowed = event.active === true" in switch and "tab.borrowedFrom" in switch
    assert "case 'ai_tab_notice':" in switch and "showBand(tab" in switch
    assert "case 'ai_tab_closed':" in switch and "closeTab(tab)" in switch


def test_a_borrowed_tab_cannot_start_an_ai_work_and_a_waiting_tab_calls_for_attention():
    source = js_source()
    local = function_block(source, "const aiLocalProblem = tab => {", 300)
    assert "if (tab.borrowed) return" in local and "使用中" in local
    attention = function_block(source, "const aiAttention = tab => {", 400)
    assert "tab.aiRequest !== null && tab.keyConfirm !== null" in attention  # 知らない鍵の確認待ちのタブに注意の印


def test_the_fallback_note_stays_until_the_work_leaves_fails_or_loses_the_tab():
    source = js_source()
    block = function_block(source, "if (event.section === 'ai_hop') {", 800)
    assert "event.phase === 'fallback'" in block and "ai.hopNote" in block
    assert "event.phase === 'left'" in block and "event.phase === 'failed'" in block and "event.phase === 'lost'" in block


def test_the_approval_screen_shows_the_route_order_the_host_key_note_and_the_added_and_skipped_items():
    source = js_source()
    block = function_block(source, "if (a.hop.route_order) {", 900)
    assert "a.hop.route_order" in block and "登録の経路：${a.hop.route_a}" in block and "a.hop.hostkey_note" in block
    assert "a.hop.added" in source and "CommandPilot が足したもの：" in source and "付けなかった項目：" in source


def test_the_new_javascript_has_no_forbidden_form_and_no_innerhtml():
    source = js_source()
    for marker in ("const openTabForAi", "const cancelAiRequest"):
        block = function_block(source, marker, 600)
        assert violations(block) == []
        assert "innerHTML" not in block
    assert violations(function_block(source, "case 'ai_borrowed':", 1200)) == []


def test_the_borrowed_band_text_is_put_in_with_textcontent_and_the_page_part_has_no_script():
    part = part_of(html(), '<div id="ai-borrowed-band"', "</div>")
    assert "<script" not in part and "onclick" not in part
