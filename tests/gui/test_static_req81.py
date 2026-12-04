"""REQ-81：設定の画面の直し（2回目）の、画面（index.html・terminal.js・app.css）の形と文言。ページの中身を文字として読んで確かめる
（動きは test_dom_req81.py と dom_scenarios/*_req81.js が、本物の窓での動き・最大化・ドラッグは test_window_ui_req81.py が見る）。値は架空。

件 10・13・14・15・16・19・20・23・24・32 のうち、文言と部品の有無で確かめられるもの。
"""

from __future__ import annotations

import re
from pathlib import Path

from commandpilot.gui.bridge import PUBLIC_NAMES

STATIC = Path(__file__).resolve().parents[2] / "src" / "commandpilot" / "gui" / "static"
HTML = (STATIC / "index.html").read_text("utf-8")
JS = (STATIC / "terminal.js").read_text("utf-8")
CSS = (STATIC / "app.css").read_text("utf-8")


def text_of(html: str) -> str:
    """見える文字（タグと HTML のコメントを除く）。"""
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", re.sub(r"<!--.*?-->", "", html, flags=re.DOTALL)))


def panel(name: str) -> str:
    start = HTML.index(f'<section id="settings-panel-{name}"')
    return HTML[start: HTML.index("</section>", start)]


def intro_sentences(name: str) -> int:
    """タブの先頭の説明（cp-prompt-line の段落）の文の数（「。」で終わる文を数える）。"""
    body = panel(name)
    first = re.search(r'<p class="cp-prompt-line[^"]*"[^>]*>(.*?)</p>', body, re.DOTALL)
    assert first is not None, name
    return len([part for part in re.split(r"。", re.sub(r"<[^>]+>", "", first.group(1)).strip()) if part.strip()])


def test_the_ping_example_is_gone_from_the_outbound_hint_and_ping_and_traceroute_are_said_to_be_reads():
    """件10：承認必須「外部への送信」の説明の例から ping を外し、宛先つきの ping・traceroute は参照系として扱うと書く。"""
    start = JS.index("outbound: '")
    hint = JS[start: JS.index("\n", start)]
    assert "curl・wget・scp" in hint and "宛先を指定した ping・traceroute は参照系として扱います" in hint
    assert "（ping・curl" not in hint and "ping・curl" not in hint
    assert "読み取り" not in hint


def test_the_log_name_assistant_is_shown_without_folding_and_asks_what_file_name_is_wanted():
    """件13：「AI でファイル名の形式を作成」を畳まずに出し、［AI アシスタント］を押すと「どんなファイル名にしたいか」を聞く。"""
    body = panel("log")
    assert "<details" not in body and "<summary" not in body  # 畳みの中に無い
    assert re.search(r'<button id="log-name-assist"[^>]*>ログファイル名AI生成</button>', body)  # REQ-88 件39：ボタンの名前（押した後の動きは同じ）
    assert "既定の LLM プロファイルに、入力した文だけを送ります" in text_of(body)
    ask = body[body.index('id="log-name-ask"'):]
    assert re.search(r'id="log-name-ask"[^>]*\shidden', body)  # 初めは隠れていて、押すと開く
    assert "どんなファイル名にしたいですか？" in ask and 'id="log-name-wish"' in ask
    assert re.search(r'<button id="log-name-suggest"[^>]*>作成</button>', ask) and re.search(r'<button id="log-name-cancel"[^>]*>キャンセル</button>', ask)
    opener = JS[JS.index("$('log-name-assist').addEventListener('click'"):]
    opener = opener[:opener.index("});")]
    assert "$('log-name-ask').hidden = false" in opener and "$('log-name-wish').focus()" in opener
    assert "api().log_name_suggest(wish)" in JS  # 送るのは入力した文だけ（口は今のまま）


def test_the_cli_path_has_a_check_button_next_to_browse_and_neither_wraps_its_text():
    """件14：［参照…］の横に［確認］と結果の行。2つのボタンの文字は折り返さない。"""
    assert 'id="llm-cli-check"' in HTML and 'id="llm-cli-check-result"' in HTML
    row = HTML[HTML.index('id="llm-cli-path"'):]
    row = row[:row.index("</span>")]
    assert row.index('id="llm-choose-cli"') < row.index('id="llm-cli-check"')
    for button in ("llm-choose-cli", "llm-cli-check"):
        assert re.search(rf'<button id="{button}"[^>]*class="[^"]*cp-nowrap', HTML), button
    assert re.search(r"\.cp-nowrap\s*\{[^}]*white-space:\s*nowrap", CSS)
    assert "llm_cli_check" in PUBLIC_NAMES and "api().llm_cli_check($('llm-api-format').value, $('llm-cli-path').value)" in JS


def test_the_settings_dialog_has_a_title_bar_with_the_maximize_button_and_the_css_for_moved_and_maximized():
    """件15：見出しの帯（ドラッグで動かす）・［最大化］ボタン・動かした状態と最大化した状態の見た目。pilot.css は直さない。"""
    dialog = HTML[HTML.index('<dialog id="settings-dialog"'):HTML.index('<dialog id="folder-dialog"')]
    bar = dialog[dialog.index('id="settings-titlebar"'):]
    bar = bar[:bar.index("</div>")]
    assert 'id="settings-title"' in bar and re.search(r'<button id="settings-maximize"[^>]*aria-label="最大化"[^>]*>', bar)  # REQ-88 件37：アイコンのボタン（名前は aria-label）
    assert re.search(r"dialog\.pilot-dialog\.cp-dialog-moved\s*\{[^}]*margin:\s*0", CSS)
    assert re.search(r"dialog\.pilot-dialog\.cp-dialog-maximized\s*\{[^}]*width:[^}]*height:[^}]*max-width:\s*none", CSS)
    drag = JS[JS.index("const makeDialogMovable"):JS.index("makeDialogMovable(settingsDialog")]
    for expected in ("'pointerdown'", "'pointermove'", "'pointerup'", "'dblclick'", "window.addEventListener('resize'", "Math.min(Math.max(0, x), maxX)",
                     "元に戻す", "if (state.maximized"):
        assert expected in drag, expected


def test_each_tab_has_a_short_description_of_two_sentences_or_less():
    """件16：各タブの説明を1〜2文に縮める（AI・保存モードのタブを含む）。"""
    for name in ("display", "connect", "credentials", "commands", "log", "safety", "ai", "voice"):
        count = intro_sentences(name)
        assert 1 <= count <= 2, (name, count)
    storage = text_of(panel("storage"))
    assert "①" not in storage and "②" not in storage and "③" not in storage
    assert 'id="storage-mode-desc"' in panel("storage") and 'id="places-profile-note"' not in HTML
    for heading in ("設定のエクスポート", "設定のインポート"):
        after = panel("storage")[panel("storage").index(heading):]
        line = re.search(r'<p class="cp-prompt-line">(.*?)</p>', after, re.DOTALL)
        assert line is not None and len([s for s in re.sub(r"<[^>]+>", "", line.group(1)).split("。") if s.strip()]) == 1, heading


def test_the_storage_mode_options_have_no_numbers_and_the_chosen_mode_gets_one_line_of_description():
    options = re.findall(r'<option value="(\w+)">([^<]*)</option>', HTML[HTML.index('id="storage-mode-target"'):HTML.index('id="storage-mode-open"')])
    assert options == [("persistent", "ローカルに保存（通常）"), ("file", "指定したファイルに保存"), ("memory", "保存しない（終了時に破棄）")]
    assert "const MODE_DESC" in JS and "$('storage-mode-target').addEventListener('change', () => {" in JS
    change = JS[JS.index("$('storage-mode-target').addEventListener('change', () => {"):]
    assert "showStorageModeDescription();" in change[:change.index('});')]  # 選び直すと、説明の1行が選んだモードのものになる（REQ-88 件41 でボタンの押せる・押せないも同じ所で直す）


def test_the_new_profile_asks_for_its_kind_in_a_small_dialog_and_the_kind_field_under_the_list_is_gone():
    """件19：一覧の下の「種類」をやめ、［新規作成］を押すと種類を選ぶ。"""
    assert 'id="llm-template"' not in HTML
    dialog = HTML[HTML.index('<dialog id="llm-new-dialog"'):]
    dialog = dialog[:dialog.index("</dialog>")]
    assert 'id="llm-new-template"' in dialog and re.search(r'<button id="llm-new-create"[^>]*>作成</button>', dialog) and 'id="llm-new-cancel"' in dialog
    handler = JS[JS.index("$('llm-add').addEventListener('click'"):]
    handler = handler[:handler.index("$('llm-new-cancel')")]
    assert "llmNewDialog.showModal()" in handler
    assert "api().llm_profile_add(llm.currentId, llmTyped(), template)" in JS


def test_the_voice_input_has_its_own_tab_after_the_ai_tab_and_the_ai_tab_no_longer_has_it():
    """件20。"""
    tabs = re.findall(r'data-settings-tab="(\w+)"', HTML)
    assert tabs.index("voice") == tabs.index("ai") + 1
    assert "音声入力" not in text_of(panel("ai"))
    for element in ("voice-enabled", "voice-llm-correct", "voice-button-mode", "voice-cli", "voice-status", "voice-engine-note"):
        assert f'id="{element}"' in panel("voice"), element
    assert "settingsTabHooks.voice" in JS and "settingsTabHooks.ai = () => {" in JS


def test_there_is_one_save_button_with_the_registered_savers_the_marks_and_the_unsaved_dialog():
    """件23。"""
    assert 'id="settings-save-all"' in HTML and 'id="settings-unsaved-dialog"' in HTML
    unsaved = HTML[HTML.index('<dialog id="settings-unsaved-dialog"'):]
    unsaved = unsaved[:unsaved.index("</dialog>")]
    assert re.findall(r'<button id="([\w-]+)"[^>]*>([^<]*)</button>', unsaved) == [
        ("settings-unsaved-save", "保存して閉じる"), ("settings-unsaved-discard", "保存せずに閉じる"), ("settings-unsaved-cancel", "キャンセル")]
    assert re.search(r'id="settings-unsaved-cancel"[^>]*pilot-button--primary', unsaved)  # 初めのフォーカスは［キャンセル］
    assert "$('settings-unsaved-cancel').focus()" in JS
    for key in ("display", "connect", "log", "llm_profile", "llm_limits", "llm_roles", "llm_local", "safety", "voice", "update"):
        assert f"key: '{key}'" in JS, key
    assert "●" in JS and "SETTINGS_DIRTY_LABEL = '保存していない変更があります'" in JS  # 印には読み上げ用の名前も付ける
    order = JS[JS.index("const SETTINGS_SAVE_ORDER"):JS.index("let settingsSaving")]
    assert re.findall(r"'(\w+)'", order) == ["display", "connect", "log", "llm_profile", "llm_limits", "llm_roles", "voice", "update"]  # 安全の設定は、最後にまとめて（REQ-89：「更新」のチェックは最後の1つ）
    assert JS.count("api().protected_plan(") == 1  # 安全の設定と「機密情報を送付可能な LLM」は、1つの計画（確認は1回）
    assert "return new Promise(resolve => openProtect(result, say, done, undefined, resolve))" in JS


def test_the_top_visible_folder_says_follow_the_global_default_and_the_wording_top_folder_is_gone():
    """件24：見える最上位のフォルダでは「全体の既定に従う（今：○○）」。見える文に「いちばん上のフォルダ」が無い。"""
    assert "全体の既定に従う（今：${nowText}）" in JS and "result.is_top === true" in JS
    assert "const INHERIT_TEXT = '親フォルダから継承'" in JS
    assert "いちばん上のフォルダ" not in text_of(HTML)
    assert "全体の既定の LLM プロファイル" in panel("safety")
    shown = [line for line in JS.splitlines() if "いちばん上のフォルダ" in line and not line.strip().startswith("//")]
    assert all("//" in line for line in shown)  # 見える文の中には無い（コメントにだけ残る）


def test_the_profile_list_says_default_and_the_button_says_make_default():
    """件32：「使用中」「このプロファイルを使う」を「既定」「既定にする」に。"""
    assert re.search(r'<button id="llm-use"[^>]*>既定にする</button>', HTML)
    assert "'既定です' : '既定にする'" in JS and "このプロファイルを使う" not in HTML + JS
    assert "result.default_id" in JS  # AI の欄は、既定のプロファイルがそのフォルダで使えればそれを最初から選ぶ（空のままにしない）
