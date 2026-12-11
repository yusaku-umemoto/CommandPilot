"""REQ-72：画面（index.html・terminal.js）の新しい要素と文言。資料の添付・送る前の確認の窓・「機密情報を送付可能な LLM」の設定の欄（REQ-75 で名前を「PC 内の LLM」から変えた）。

（REQ-75 で、「資料を添付…」のボタンはやめ、依頼の欄へのドラッグと貼り付けにした。test_static_req75.py が見る。）

文は textContent で入れる（HTML の文字列として組み立てない）。CSP は変えない（img-src に data: が入っている）。値はすべて架空。
"""

from __future__ import annotations

import re
from pathlib import Path

from commandpilot.gui.bridge import PUBLIC_NAMES

STATIC = Path(__file__).resolve().parents[2] / "src" / "commandpilot" / "gui" / "static"
HTML = (STATIC / "index.html").read_text("utf-8")
JS = (STATIC / "terminal.js").read_text("utf-8")

ATTACH_IDS = (
    "ai-attach-count", "ai-attach-list", "ai-attach-dialog", "ai-attach-title", "ai-attach-intro", "ai-attach-dests",
    "ai-attach-mode-masked", "ai-attach-mode-raw", "ai-attach-raw-warning", "ai-attach-counts", "ai-attach-images", "ai-attach-images-note",
    "ai-attach-image-warning", "ai-attach-thumbs", "ai-attach-prompt", "ai-attach-excerpt", "ai-attach-key-note", "ai-attach-message",
    "ai-attach-wait", "ai-attach-send", "ai-attach-cancel",
)


def test_the_new_elements_exist_once_each():
    for element_id in ATTACH_IDS:
        assert len(re.findall(rf'id="{element_id}"', HTML)) == 1, element_id
    for element_id in ("llm-local", "llm-local-box", "llm-local-label", "llm-local-help", "llm-local-pending", "llm-local-note"):
        assert len(re.findall(rf'id="{element_id}"', HTML)) == 1, element_id


def test_the_confirm_window_has_the_decided_words_and_the_attach_button_is_gone():
    assert 'id="ai-attach"' not in HTML and "資料を添付…" not in HTML  # REQ-75：ボタンはやめた（ドラッグと貼り付け）
    assert re.search(r'<button id="ai-attach-send"[^>]*>送って調査を開始</button>', HTML)
    assert re.search(r'<button id="ai-attach-cancel"[^>]*>キャンセル</button>', HTML)
    assert "機密候補を伏せる" in HTML and "原文を送る" in HTML  # 伏せる／原文の選択
    assert 'id="ai-attach-send" type="button" class="pilot-button pilot-button--secondary" disabled' in HTML  # 初めは押せない（出てから 1 秒）
    assert len(re.findall(r">送って調査を開始</button>", HTML)) == 1
    assert '<dialog id="ai-attach-dialog"' in HTML and 'aria-labelledby="ai-attach-title"' in HTML


def test_the_two_choices_are_radio_buttons_of_one_group_and_the_images_choice_is_a_checkbox_that_starts_unchecked():
    assert len(re.findall(r'name="ai-attach-mode"', HTML)) == 2
    assert re.search(r'<input id="ai-attach-images" type="checkbox">', HTML)  # checked の指定は無い：既定は画像を送らない
    assert 'id="ai-attach-mode-raw" type="radio" name="ai-attach-mode" value="raw"' in HTML
    assert "checked" not in re.search(r'<input id="ai-attach-mode-masked"[^>]*>', HTML).group(0)  # 既定の選択は Python が決める（画面は決めない）


def test_the_texts_come_from_python_and_are_put_in_with_textcontent():
    block = JS[JS.index("// ---- 資料の添付（REQ-72"): JS.index("// ---- 状態の帯・進み具合")]
    assert "innerHTML" not in block and "document.write" not in block and "insertAdjacentHTML" not in block
    for fixed in ("raw_warning", "image_warning", "key_note", "images_reason"):
        assert f"data.{fixed}" in block  # 注意の文は Python が出したものをそのまま使う（画面は書かない）
    assert "isTrusted" in block and "ATTACH_WAIT_MS = 1000" in block
    assert block.count("isTrusted") >= 2  # 送る・選択の切り替えの両方


def test_the_screen_never_builds_the_ticket_or_the_prompt_itself():
    block = JS[JS.index("// ---- 資料の添付（REQ-72"): JS.index("// ---- 状態の帯・進み具合")]
    assert "state.token = result.token" in block  # 札は Python が出したものだけ
    assert "token_urlsafe" not in block and "Math.random" not in block and "crypto" not in block
    assert block.count("api().ai_start(") == 0 and "startAi(tab, state.token)" in block  # 始めるのは startAi の1か所（札つき）


def test_the_start_button_goes_through_the_confirm_window_when_something_is_attached():
    assert "if (aiHasMaterials(current.ai)) openAttachConfirm(current);" in JS
    assert JS.count("api().ai_start(") == 1  # 始める口は startAi の1か所だけ
    # 呼ぶのは、資料なしの開始（札なし）・確認の窓の「送る」（札つき）・「先に決める」（REQ-97：機器の一覧の登録かもしれない依頼を、札なしで AI に決めさせる）の3か所だけ
    assert JS.count("startAi(") == 3
    assert "startAi(tab, state.token)" in JS and "closeAttachConfirm();\n        startAi(tab, null);" in JS


def test_the_api_doors_of_the_attachment_part_are_listed_and_the_csp_still_allows_data_images_only_for_images():
    for name in ("ai_attach_file", "ai_attach_remove", "ai_attach_options", "ai_attach_preview", "ai_attach_cancel"):
        assert name in PUBLIC_NAMES and f"api().{name}(" in JS
    assert len(PUBLIC_NAMES) == 138
    csp = re.search(r'Content-Security-Policy"\s+content="([^"]+)"', HTML)
    assert csp is not None and "img-src" in csp.group(1) and "data:" in csp.group(1)
    assert "unsafe-inline" not in csp.group(1).split("script-src")[1].split(";")[0]  # CSP は変えない


def test_thumbnails_are_only_taken_when_the_url_is_a_data_image():
    assert JS.count("startsWith('data:image/')") == 2  # 一覧の縮小画像・確認の窓の縮小画像（どちらも data: の画像だけ）
