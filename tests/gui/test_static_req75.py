"""REQ-75：画面（index.html・terminal.js・app.css）の新しい要素と文言。AI の欄の「PartsPilot-RAG」・依頼の欄へのドラッグと貼り付け・フォルダの設定の「RAG で検索する案件」・
「機密情報を送付可能な LLM」の名前。「資料を添付…」「案件資料を検索…」のボタンと窓は無い。

文は textContent で入れる（HTML の文字列として組み立てない）。値はすべて架空。
"""

from __future__ import annotations

import re
from pathlib import Path

from commandpilot.gui import llm_settings
from commandpilot.gui.bridge import PUBLIC_NAMES
from pilot_attachments import SUPPORTED_EXTENSIONS, Limits
from pilot_attachments.names import MAX_NAME_LENGTH

STATIC = Path(__file__).resolve().parents[2] / "src" / "commandpilot" / "gui" / "static"
HTML = (STATIC / "index.html").read_text("utf-8")
JS = (STATIC / "terminal.js").read_text("utf-8")
CSS = (STATIC / "app.css").read_text("utf-8")

AI_IDS = ("ai-rag", "ai-rag-use", "ai-rag-note", "ai-attach-hint", "ai-attach-count", "ai-attach-list")
FOLDER_IDS = ("folder-rag-mode", "folder-rag-list", "folder-rag-status", "folder-rag-warning", "folder-rag-note")
GONE_IDS = (
    "ai-attach", "ai-project", "ai-project-list", "ai-project-dialog", "ai-project-cases", "ai-project-index", "ai-project-terms",
    "ai-project-search", "ai-project-use", "ai-project-close", "ai-project-choose-cli", "ai-project-hits",
)


def block(start: str, end: str) -> str:
    return JS[JS.index(start): JS.index(end)]


DROP = block("// ---- 依頼の欄へのドラッグと貼り付け（REQ-75", "// 送る前の確認の窓。選択")
RAG_FOLDER = block("// ---- RAG で検索する案件（REQ-75", "const renderFolder = result")
AI_RAG = block("// 「PartsPilot-RAG」のチェックと", "const renderAiCarry")


def test_the_new_elements_exist_once_each_and_the_old_buttons_and_the_dialog_are_gone():
    for element_id in (*AI_IDS, *FOLDER_IDS):
        assert len(re.findall(rf'id="{element_id}"', HTML)) == 1, element_id
    for element_id in GONE_IDS:
        assert f'id="{element_id}"' not in HTML, element_id
        assert f"$('{element_id}')" not in JS, element_id
    assert "資料を添付…" not in HTML and "案件資料を検索…" not in HTML and "資料を添付…" not in JS and "案件資料を検索…" not in JS
    assert len(re.findall(r"<dialog\b", HTML)) == 26  # REQ-86 で詳しいレポートの窓（ai-report-dialog）が1つ増えた  # REQ-84 でコマンドの分類ルールの窓（rules-dialog）が1つ増えた  # REQ-82 でポートを変えて再接続の画面（port-change-dialog）が1つ増えた  # 案件資料の検索の窓（ai-project-dialog）が1つ減った  # REQ-78 で機器一覧を取り込む窓（import-dialog）が1つ増えた  # REQ-81 で設定を閉じるときの知らせの窓（settings-unsaved-dialog）と、プロファイルの新規作成の窓（llm-new-dialog）が2つ増えた  # REQ-90 で更新の確認の画面（update-confirm-dialog）が1つ増えた


def test_the_rag_check_starts_on_and_the_note_tells_where_to_choose_a_case():
    assert re.search(r'<input id="ai-rag-use" type="checkbox" checked>', HTML)  # 既定でオン
    assert "PartsPilot-RAG" in HTML
    assert "フォルダの設定で案件を選んでください" in AI_RAG and "検索する案件：${shown}" in AI_RAG
    assert "$('ai-rag-use').disabled = ai.running || ai.busy || none;" in AI_RAG  # 案件が無いときは押せない
    assert "rag: true, ragCases: []" in JS  # タブごとの状態（新しい接続は、また既定でオン）


def test_the_start_passes_the_check_and_the_check_cannot_add_a_case():
    assert "token === undefined ? null : token, carryActive(ai), ai.rag === true, ai.hopInSession === true, ...aiPlatformArgs(tab));" in JS
    assert "tab.ai.ragCases = Array.isArray(result.rag_cases) ? result.rag_cases : [];" in JS  # 案件の名前は ai_options の戻りから
    assert JS.count("api().ai_start(") == 1


def test_the_attach_hint_lists_the_ways_to_attach_and_the_formats():
    hint = re.search(r'<p id="ai-attach-hint"[^>]*>([^<]+)</p>', HTML)
    assert hint is not None
    text = hint.group(1)
    assert "ドラッグ" in text and "コピー＆ペースト" in text
    for kind in ("PDF", "Word", "Excel", "PowerPoint", "Visio", "CSV", "TSV", "テキスト", "JSON", "YAML", "XML", "画像"):
        assert kind in text, kind


def test_the_screen_checks_use_the_same_formats_size_and_name_length_as_python():
    found = re.search(r"const ATTACH_EXTENSIONS = \[(.*?)\];", JS, re.DOTALL)
    assert found is not None
    assert set(re.findall(r"'(\.[a-z0-9]+)'", found.group(1))) == set(SUPPORTED_EXTENSIONS)
    assert f"const ATTACH_MAX_BYTES = {Limits().max_file_bytes // (1024 * 1024)} * 1024 * 1024;" in JS
    assert f"const ATTACH_NAME_MAX = {MAX_NAME_LENGTH};" in JS
    assert "'image/png': 'pasted-image.png'" in JS and "'image/jpeg'" in JS and "'image/webp'" in JS and "image/gif" not in JS  # 名前の無い画像は png・jpeg・webp だけ


def test_a_drop_and_a_paste_are_taken_only_from_a_real_action_and_only_the_name_and_the_content_go_to_python():
    assert "aiAskBox.addEventListener('drop'" in DROP and "aiAskBox.addEventListener('paste'" in DROP
    assert DROP.count("if (event.isTrusted !== true) return;") == 2  # 落とす・貼り付ける、のどちらも
    assert "api().ai_attach_file(attachGen(tab), checked.name, data)" in DROP
    assert "path" not in DROP.replace("pathname", "")  # パスは持たない・渡さない
    assert "data.getData('text')" in DROP and "text/plain" not in DROP  # 文字だけの貼り付けは触らない（文字として貼る）
    assert "if (files.length === 0) return;" in DROP  # ファイルが無ければ何もしない
    assert "innerHTML" not in DROP and "outerHTML" not in DROP and "insertAdjacentHTML" not in DROP and "document.write" not in DROP


def test_a_drop_outside_the_ask_box_does_not_move_the_screen():
    assert "window.addEventListener('dragover'" in DROP and "window.addEventListener('drop'" in DROP
    over = DROP[DROP.index("window.addEventListener('dragover'"):]
    assert "event.dataTransfer.dropEffect = 'none';" in over  # 依頼の欄の外は「落とせない」形
    assert "if (dragHasFiles(event)) event.preventDefault();" in over  # 既定の動き（ファイルを開いて画面が移る）を止める


def test_the_folder_dialog_has_the_decided_choices_and_marks_and_saves_through_the_same_path():
    mode = re.search(r'<select id="folder-rag-mode".*?</select>', HTML, re.DOTALL)
    assert mode is not None
    for word in ("親フォルダから継承", "なし", "選択した案件のみ"):
        assert word in mode.group(0), word
    for word in ("案件の一覧を読み込み中…", "（見つかりません）", "索引を更新", "未索引", "索引が古い", "読めない資料あり"):
        assert word in RAG_FOLDER, word
    assert "api().rag_cases()" in RAG_FOLDER and "api().rag_index(name)" in RAG_FOLDER
    assert "innerHTML" not in RAG_FOLDER and "outerHTML" not in RAG_FOLDER and "insertAdjacentHTML" not in RAG_FOLDER
    save = JS[JS.index("$('folder-save').addEventListener"):][:3500]
    assert "setting: rag.setting, value: ragValue" in save and "submitProtected({ mode: 'set', changes }" in save  # 確認の窓を通る道
    assert "folder-ai-rc" in save  # ほかの項目と同じ保存の中にある


def test_the_cases_cannot_be_added_while_the_list_cannot_be_read():
    assert "const cases = loaded ? folderRagLoad.cases : [];" in RAG_FOLDER and "missing: loaded" in RAG_FOLDER  # 読めない間は、一覧の案件を出さない・「見つかりません」も付けない
    assert "案件を足すことはできません。外す・継承・なしは選べます" in RAG_FOLDER


def test_the_list_is_read_in_the_background_when_the_window_opens_and_an_old_answer_is_dropped():
    opening = JS[JS.index("const openFolderSettings = async"):][:1500]
    assert "folderRagLoad = { state: 'loading', cases: [], message: '' };" in opening and "loadFolderRag();" in opening
    assert "if (seq !== folderRagSeq || !folderDialog.open) return;" in RAG_FOLDER  # 閉じた・開き直したあとに届いた答えは捨てる


def test_the_doors_of_the_folder_dialog_are_public_and_called_from_the_screen():
    for name in ("rag_cases", "rag_index", "ai_attach_file"):
        assert name in PUBLIC_NAMES and f"api().{name}(" in JS, name
    assert len(PUBLIC_NAMES) == 137


def test_the_progress_line_of_a_search_goes_to_the_notice_list_as_text():
    assert JS.count("step.kind === 'rag'") == 1 and JS.count("event.kind === 'rag'") == 1
    steps = JS[JS.index("const aiStepRows"):][:900]
    assert "aiEl('div', 'cp-ai-step-meta', step.text)" in steps  # textContent で出す（aiEl は textContent を使う）


def test_the_css_has_the_new_classes():
    assert ".cp-ai-rag" in CSS and ".cp-rag-item" in CSS


def test_the_local_mark_has_the_new_name_and_a_short_two_sentence_help_and_the_old_name_is_gone_from_the_screen():
    assert llm_settings.LOCAL_LABEL == "機密情報を送付可能な LLM"
    assert 'id="llm-local-label">機密情報を送付可能な LLM</span>' in HTML
    assert llm_settings.LOCAL_NOTE == (
        "付けたプロファイルだけが送り先のとき、資料（添付・案件資料の検索）を伏せずに送ります。安全を下げる設定なので、変えるときは確認の画面が出ます。")
    assert llm_settings.LOCAL_NOTE.count("。") == 2
    for text in (HTML, JS, llm_settings.LOCAL_LABEL, llm_settings.LOCAL_NOTE, llm_settings.LOCAL_PENDING):
        assert "PC の中の LLM" not in text and "（PC 内）" not in text
    assert "row.local ? '機密情報を送付可能な LLM' : '外部'" in JS  # 確認の窓の送り先の行
