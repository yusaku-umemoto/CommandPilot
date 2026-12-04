"""画面の静的ファイルの検査（REQ-62）：設定の窓の「AI」タブの「上限」の区切り・押せない縛り方と理由・口が1つ（llm_limits_save）・
状態の帯の今月の使用量。窓は開かない（動きは dom_scenarios/ai_profiles.js、窓を開く確かめは印 ui のテスト）。"""

from __future__ import annotations

import re

from commandpilot.gui.bridge import PUBLIC_NAMES, Api
from tests.gui.test_static import STATIC, js_source, part_of

IDS = (
    "llm-limits-box", "llm-limits-title", "llm-limits-note", "llm-limits-body", "llm-limits-tokens", "llm-limits-price-text",
    "llm-limits-kinds", "llm-limits-value", "llm-limits-value-label", "llm-limits-context", "llm-limits-context-state",
    "llm-limits-price-in", "llm-limits-price-out", "llm-limits-price-note", "llm-limits-fx", "llm-limits-fx-note",
    "llm-limits-usage", "llm-limits-pc-usage",
)


def html() -> str:
    return (STATIC / "index.html").read_text("utf-8")


def test_the_one_new_door_is_public_and_called_from_one_place():
    assert "llm_limits_save" in PUBLIC_NAMES and callable(getattr(Api, "llm_limits_save"))
    assert js_source().count("api().llm_limits_save(") == 1  # 上限・単価・為替を、1つの口で受ける


def test_the_limits_box_is_in_the_ai_tab_between_the_check_row_and_the_use_button():
    text = html()
    for name in IDS:
        assert text.count(f'id="{name}"') == 1, name
    assert text.index('id="llm-check"') < text.index('id="llm-limits-box"') < text.index('id="llm-use"')
    box = part_of(text, '<fieldset id="llm-limits-box"', "</fieldset>")
    assert 'id="llm-limits-save"' not in text and 'id="llm-limits-fx"' in box  # REQ-81 件23：「上限を保存」のボタンは、下の［保存］に統合した
    assert "100万トークン" in box  # 単価は円／100万トークン


def test_the_javascript_disables_a_kind_that_cannot_be_chosen_and_shows_the_reason_beside_it():
    source = js_source()
    assert "input.disabled = !item.available;" in source
    assert "（選べません：${item.reason}）" in source
    assert "const noPrice = p.local_llm;" in source and "$('llm-limits-price-in').disabled = noPrice;" in source  # 手元の LLM は単価を入れられない
    assert "$('llm-limits-body').hidden = !limits.editable;" in source and "if (!llmUsable() || !llm.view.limits.editable) return { ok: true };" in source  # まだ保存していないプロファイルの上限は、保存の対象にしない
    assert "limits.note" in source  # 理由の文


def test_the_javascript_sends_the_kind_and_the_values_as_typed_and_decides_nothing_itself():
    source = js_source()
    start = source.index("const llmLimitsSnapshot")
    request = source[start:start + 600]
    for field in ("limit_kind", "limit_value", "context_tokens", "price_input", "price_output", "yen_per_usd"):
        assert field in request
    assert "kind_names" not in request  # 縛り方の可否は Python（core）が決める


def test_every_text_of_the_box_goes_in_with_textcontent_and_not_innerhtml():
    source = js_source()
    start = source.index("const llmRenderLimits = limits => {")
    end = source.index("const llmRender = (view, keepEdits")
    body = source[start:end]
    assert "innerHTML" not in body and "insertAdjacentHTML" not in body
    assert body.count("textContent") >= 10


def test_the_check_result_rereads_the_limits_box_for_the_checked_profile_only():
    source = js_source()
    start = source.index("const llmCheckDone = event => {")
    body = source[start:start + 900]
    assert "llm_profiles_view" in body and "event.profile_id === llm.currentId" in body


def test_the_usage_line_is_in_the_detailed_report_status_when_there_is_one_and_not_in_the_status_row():
    # REQ-86：状況の行は3つだけ（呼び出し N 回（今月 M／上限）・プロファイル・承認モード）。使用量の文は、詳しいレポートの先頭の状況に出す（今月の使用量は状況の行の1つ目に入る）
    source = js_source()
    assert "if (state.usage_text) rows.push({ label: '使用量', text: state.usage_text });" in source
    assert "cp-ai-usage" not in (STATIC / "terminal.js").read_text("utf-8")
