"""REQ-79：画面（index.html・terminal.js）の新しい要素と文言。AI の欄の「ほかの機器へは、今の機器から乗り込む」のチェック・承認の画面の文・レポートの「乗り込みの記録」・
乗り込める機器の知らせの行。文は textContent で入れる（HTML の文字列として組み立てない）。値はすべて架空。
"""

from __future__ import annotations

import re
from pathlib import Path

from commandpilot.gui.bridge import PUBLIC_NAMES
from commandpilot.safety.gate import hop_route as gate_route

STATIC = Path(__file__).resolve().parents[2] / "src" / "commandpilot" / "gui" / "static"
HTML = (STATIC / "index.html").read_text("utf-8")
JS = (STATIC / "terminal.js").read_text("utf-8")

CHECK_TEXT = "ほかの機器へは、今の機器から乗り込む"


def block(start: str, end: str) -> str:
    return JS[JS.index(start): JS.index(end)]


HOP_ROUTE_CHECK = block("// 「ほかの機器へは、今の機器から乗り込む」のチェック（REQ-79）", "const renderAiCarry")


def test_the_check_exists_once_in_the_ai_pane_with_its_text_and_is_off_by_default():
    for element_id in ("ai-hop-route", "ai-hop-route-use"):
        assert len(re.findall(rf'id="{element_id}"', HTML)) == 1, element_id
    row = HTML[HTML.index('id="ai-hop-route"'):]
    row = row[: row.index("</div>")]
    assert CHECK_TEXT in row and 'type="checkbox"' in row and "checked" not in row.replace("type=\"checkbox\"", "")  # 既定はオフ
    assert HTML.index('id="ai-rag"') < HTML.index('id="ai-hop-route"') < HTML.index('id="ai-carry"')  # AI の欄の、PartsPilot-RAG のチェックの次


def test_the_check_is_kept_per_tab_and_defaults_to_off_in_the_tab_state():
    assert re.search(r"hopInSession: false", JS)
    assert "current.ai.hopInSession = $('ai-hop-route-use').checked;" in HOP_ROUTE_CHECK


def test_the_check_is_locked_while_running_and_hidden_with_the_other_ai_controls():
    assert "$('ai-hop-route-use').disabled = ai.running || ai.busy;" in HOP_ROUTE_CHECK
    assert "$('ai-hop-route').hidden = problem !== '';" in HOP_ROUTE_CHECK
    assert "renderAiHopRoute(tab, problem);" in JS


def test_the_start_passes_the_check_as_the_last_argument_and_only_true_means_on():
    assert "carryActive(ai), ai.rag === true, ai.hopInSession === true, ...aiPlatformArgs(tab));" in JS


def test_the_approval_screen_skips_the_empty_hostkey_sentence_and_still_shows_the_order_text():
    approval = block("if (a.hop.route_order) {", "if (a.hop.added.length > 0)")
    assert "aiEl('p', 'cp-ai-hop-note', a.hop.route_order)" in approval and "登録の経路：${a.hop.route_a}" in approval
    assert "if (a.hop.hostkey_note) nodes.push(" in approval  # 人が経路 B を選んだときは、選ぶ順の文に含まれるので空


def test_the_decided_texts_for_the_human_choice_are_exact():
    assert gate_route.ROUTE_ORDER_HUMAN_TEXT == "今の機器から乗り込みます（ホストキーは CommandPilot では確かめられません）"
    assert gate_route.ROUTE_A_HUMAN_TEXT == "使わない（人が『今の機器から乗り込む』を選んだため）"
    assert gate_route.SKIP_HUMAN == "human_chose" and gate_route.CHOSEN_BY_HUMAN == "human"


def test_the_report_shows_the_hop_record_only_when_there_is_one():
    assert "if (layout.hops.length > 0) {" in JS and "aiEl('h4', 'cp-ai-report-head', heads.hops)" in JS  # REQ-77：レポートの並びの中（次の対応の後・詳しい根拠の前）


def test_the_new_check_is_not_a_new_door_and_the_text_goes_in_by_textcontent():
    assert len(PUBLIC_NAMES) == 132  # 承認を通す口も、道を選ぶ口も増やさない
    assert "innerHTML" not in HOP_ROUTE_CHECK and "insertAdjacentHTML" not in HOP_ROUTE_CHECK
