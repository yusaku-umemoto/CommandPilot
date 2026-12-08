"""REQ-74：画面（index.html・terminal.js・app.css）の要素と文言のうち、REQ-75 のあとも残る部分。前の依頼の資料の引き継ぎ・確認の画面の出どころ。

（REQ-74 の「案件資料を検索…」のボタンと窓は REQ-75 でやめた。AI が自分で検索する画面は test_static_req75.py が見る。）
文は textContent で入れる（HTML の文字列として組み立てない）。値はすべて架空。
"""

from __future__ import annotations

import re
from pathlib import Path

from commandpilot.gui.bridge import PUBLIC_NAMES

STATIC = Path(__file__).resolve().parents[2] / "src" / "commandpilot" / "gui" / "static"
HTML = (STATIC / "index.html").read_text("utf-8")
JS = (STATIC / "terminal.js").read_text("utf-8")
CSS = (STATIC / "app.css").read_text("utf-8")

IDS = (
    "ai-carry", "ai-carry-use", "ai-carry-label", "ai-carry-list", "ai-carry-note",
    "ai-attach-sources", "ai-attach-secret", "ai-attach-carry-note",
)
BLOCK = JS[JS.index("// ---- 前の依頼の資料の引き継ぎ（REQ-74"): JS.index("// ---- 資料の添付（REQ-72")]


def test_the_elements_exist_once_each():
    for element_id in IDS:
        assert len(re.findall(rf'id="{element_id}"', HTML)) == 1, element_id


def test_the_carry_checkbox_starts_checked_and_the_part_starts_hidden():
    assert re.search(r'<input id="ai-carry-use" type="checkbox" checked>', HTML)  # 最初は入れておく
    assert re.search(r'<div id="ai-carry"[^>]*hidden>', HTML)  # 前の資料が無いときは、欄ごと隠す
    assert "前の資料を使う" in JS and "前の資料を使う（${ai.carry.length} 件）" in BLOCK


def test_the_settings_note_of_the_cli_path_tells_it_is_used_when_the_ai_searches_the_project_documents():
    assert "AI が案件資料を検索するときにも使います" in HTML
    assert "［案件資料を検索…］" not in HTML  # ボタンはやめた


def test_the_dialog_count_is_nineteen():
    assert len(re.findall(r"<dialog\b", HTML)) == 26  # REQ-86 で詳しいレポートの窓（ai-report-dialog）が1つ増えた  # REQ-84 でコマンドの分類ルールの窓（rules-dialog）が1つ増えた  # REQ-82 でポートを変えて再接続の画面（port-change-dialog）が1つ増えた  # REQ-78 で機器一覧を取り込む窓（import-dialog）が1つ増えた  # REQ-81 で設定を閉じるときの知らせの窓（settings-unsaved-dialog）と、プロファイルの新規作成の窓（llm-new-dialog）が2つ増えた  # REQ-90 で更新の確認の画面（update-confirm-dialog）が1つ増えた


def test_the_carry_door_is_public_and_called_from_the_screen_and_the_project_doors_are_gone():
    assert "ai_carry_remove" in PUBLIC_NAMES and "api().ai_carry_remove(" in JS
    for gone in ("ai_project_cases", "ai_project_choose_cli", "ai_project_index", "ai_project_search", "ai_project_use", "ai_project_remove"):
        assert gone not in PUBLIC_NAMES and gone not in JS, gone
    assert len(PUBLIC_NAMES) == 137


def test_the_screen_code_puts_texts_in_with_textcontent_only():
    assert "innerHTML" not in BLOCK and "outerHTML" not in BLOCK and "insertAdjacentHTML" not in BLOCK and "document.write" not in BLOCK
    assert "innerHTML" not in JS[JS.index("const ATTACH_ORIGIN_LABELS"): JS.index("// ---- 状態の帯・進み具合")]


def test_removing_a_carried_material_is_taken_only_from_a_real_press():
    assert BLOCK.count("event.isTrusted !== true") >= 1  # 前の資料の［外す］
    remove = BLOCK[BLOCK.index("remove.addEventListener('click'"):]
    assert remove.lstrip().splitlines()[1].strip().startswith("if (event.isTrusted !== true) return;")


def test_the_start_path_passes_the_carry_choice_and_a_carried_material_alone_opens_the_confirm_screen():
    assert "const carryActive = ai => ai.carryOn === true && ai.carry.length > 0;" in BLOCK
    assert "ai.attachments.length > 0 || carryActive(ai)" in BLOCK
    assert "raw, images, carryActive(tab.ai), ...aiPlatformArgs(tab));" in JS
    assert "token === undefined ? null : token, carryActive(ai), ai.rag === true, ai.hopInSession === true, ...aiPlatformArgs(tab));" in JS
    assert JS.count("api().ai_start(") == 1 and JS.count("api().ai_attach_preview(") == 1


def test_an_unusable_carry_shows_the_reason_unchecks_the_box_and_does_not_open_the_confirm_screen():
    assert "result.code === 'carry_unusable'" in JS
    part = JS[JS.index("result.code === 'carry_unusable'"):][:600]
    assert "tab.ai.carryOn = false;" in part and "closeAttachConfirm();" in part


def test_the_confirm_screen_shows_the_origin_of_each_material_and_the_secret_cell_count():
    for fixed in ("添付", "前の資料", "PartsPilot が秘密として印を付けたセル", "（原文で送ります）", "data.carry_reason"):
        assert fixed in JS, fixed
    assert "data.secret_cells" in JS


def test_the_carry_state_is_per_tab_and_a_new_connection_starts_clean():
    assert "carry: [], carryOn: true, carryReason: ''," in JS
    assert "tab.ai = { ...newAiState(), draft: tab.ai.draft, profileId: tab.ai.profileId, platform: tab.ai.platform };" in JS  # 新しい接続は、前の資料も持ち越さない


def test_the_css_has_the_new_classes():
    assert ".cp-ai-carry" in CSS
