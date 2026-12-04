"""画面の静的ファイルの検査（REQ-33）：覚え方の欄・伏せた合言葉の欄・窓・帯・口の呼び出し・書き方の縛り（HTML に style 属性やインラインのスクリプトが無い、
HTML 文字列を作らない、文字は textContent・value だけ）。"""

from __future__ import annotations

import re

from commandpilot.gui.bridge import PUBLIC_NAMES
from tests.gui.test_static import STATIC, block_after, js_source, part_of, violations

STORAGE_NAMES = ("storage_view", "storage_unlock", "storage_start_empty", "storage_create_file", "storage_mode_plan", "storage_mode_apply",
                 "storage_retry", "storage_open_folder", "storage_close")


def html() -> str:
    return (STATIC / "index.html").read_text("utf-8")


def storage_panel() -> str:
    return part_of(html(), '<section id="settings-panel-storage"', "</section>")


def test_the_nine_storage_doors_are_public_and_the_javascript_calls_each_of_them():
    source = js_source()
    for name in STORAGE_NAMES:
        assert name in PUBLIC_NAMES and f"api().{name}(" in source, name
    assert len(PUBLIC_NAMES) == 132


def test_the_storage_tab_has_the_mode_section_at_the_top_with_the_three_modes():
    panel = storage_panel()
    assert panel.index("設定の保存モード") < panel.index("設定のエクスポート")  # 保存のタブの一番上
    select = part_of(panel, '<select id="storage-mode-target"', "</select>")
    assert re.findall(r'<option value="(\w+)"', select) == ["persistent", "file", "memory"]
    for text in ("ローカルに保存", "指定したファイルに保存", "保存しない"):
        assert text in panel, text
    assert "①" not in panel and "②" not in panel and "③" not in panel  # REQ-81 件16：番号つきの段落をやめ、選んだモードの説明を1行だけ出す
    assert 'id="storage-mode-now"' not in panel and "現在のモード" not in panel  # REQ-88 件41：「現在のモード」の行をやめた（プルダウンが今のモードを選んだ状態で出る）
    for element_id in ("storage-mode-desc", "storage-mode-file", "storage-mode-hint", "storage-mode-open", "storage-mode-message"):
        assert f'id="{element_id}"' in panel, element_id
    assert re.search(r'id="storage-mode-file"[^>]*\shidden', panel)


def test_every_passphrase_field_of_the_storage_windows_is_masked_and_read_only_by_takesecret():
    page = html()
    for field in ("storage-start-passphrase", "switch-passphrase", "switch-passphrase-again"):
        assert re.search(rf'<input id="{field}"[^>]*type="password"', page), field
    source = js_source()
    for field in ("storage-start-passphrase", "switch-passphrase", "switch-passphrase-again"):
        assert not re.search(rf"\$\('{field}'\)\.value(?!\s*=(?!=))", source), field  # 欄の値を直に読まない（空にする代入だけ）
    assert "takeSecret('storage-start-passphrase')" in source
    assert "takeSecret('switch-passphrase')" in source and "takeSecret('switch-passphrase-again')" in source
    assert source.count("takeSecret(id)") == 1 and source.count("const value = input.value;") == 1  # 読むのは1か所だけ


def test_the_switch_window_defaults_are_the_safe_ones():
    page = html()
    switch = part_of(page, '<dialog id="storage-switch-dialog"', "</dialog>")
    for kind in ("devices", "credentials", "host_keys", "commands"):
        assert re.search(rf'<input id="switch-kind-[\w-]+"[^>]*data-switch-kind="{kind}"[^>]*\schecked', switch), kind  # 既定：パスワード以外
    assert re.search(r'<input id="switch-kind-passwords"[^>]*data-switch-kind="passwords"(?![^>]*\schecked)[^>]*>', switch)
    assert re.search(r'<input id="switch-encrypt"[^>]*type="checkbox"[^>]*\schecked', switch)  # 暗号化は既定で有効
    assert re.search(r'id="switch-plain-box"[^>]*\shidden', switch) and "内容が平文で保存されます" in switch and 'id="switch-plain-confirm"' in switch
    assert "パスフレーズを忘れると、このファイルは復号できません" in switch
    # 手元を消すかは「残す」が既定。消すはチェックを先に入れない
    assert re.search(r'<input id="storage-switch-keep"[^>]*type="radio"[^>]*\schecked', switch)
    assert re.search(r'<input id="storage-switch-delete"[^>]*type="radio"(?![^>]*\schecked)[^>]*>', switch)
    assert "元に戻せません" in switch and 'id="storage-switch-export-first"' in switch
    assert re.search(r'id="storage-switch-forget-box"[^>]*\shidden', switch) and re.search(r'<input id="storage-switch-forget"[^>]*type="checkbox"(?![^>]*\schecked)', switch)
    for hidden_id in ("storage-switch-remove-box", "storage-switch-file-box", "switch-overwrite-box", "storage-switch-inventory"):
        assert re.search(rf'id="{hidden_id}"[^>]*\shidden', switch), hidden_id
    # 「やめる」が目立つ側（既定の入力の位置）。危ない側のボタンは primary にしない
    assert re.search(r'id="storage-switch-cancel"[^>]*pilot-button--primary', switch)
    assert not re.search(r'id="storage-switch-apply"[^>]*pilot-button--primary', switch)


def test_the_start_window_cannot_be_closed_without_a_choice_and_has_only_the_choices_as_buttons():
    start = part_of(html(), '<dialog id="storage-start-dialog"', "</dialog>")
    assert re.findall(r'<button id="(storage-start-[\w-]+)"', start) == ["storage-start-open", "storage-start-create", "storage-start-empty"]
    assert re.search(r'id="storage-start-create"[^>]*\shidden', start)
    assert "初期状態で始める" in start and 'id="storage-start-pass-box"' in start
    source = js_source()
    assert "startDialog.addEventListener('cancel', event => event.preventDefault());" in source  # Esc でも閉じない
    assert "api().storage_unlock(passphrase)" in source and "api().storage_start_empty()" in source


def test_the_close_notice_window_and_the_banner_are_in_the_page():
    page = html()
    close = part_of(page, '<dialog id="storage-close-dialog"', "</dialog>")
    for element_id in ("storage-close-text", "storage-close-folder", "storage-close-retry", "storage-close-continue", "storage-close-exit"):
        assert f'id="{element_id}"' in close, element_id
    assert "場所を開く" in close and "再試行" in close
    banner = part_of(page, '<div id="storage-banner"', '<div id="workspace"')
    assert 'role="alert"' in banner and re.search(r'id="storage-banner-retry"[^>]*\shidden', banner) and 'id="storage-banner-create"' in banner
    css = (STATIC / "app.css").read_text("utf-8")
    assert ".cp-storage-banner" in css and not re.search(r"^\s*\.pilot-[\w-]+\s*\{", css, re.MULTILINE)
    source = js_source()
    receive = block_after(source, "const receive = event", 1200)
    assert "event.type === 'storage_state'" in receive and "event.type === 'storage_closing'" in receive
    assert "window.close" not in source  # 窓を閉じるのは Python の側（storage_close）


def test_the_restore_is_confirmed_only_by_the_confirm_window_and_the_token_is_sent_as_restore_token():
    source = js_source()
    assert source.count("api().storage_mode_apply(") == 3  # 切り替え・戻す中身を見たあとの「戻す」・確認の窓で押した「戻す」
    assert "api().storage_mode_apply({ restore_token: now.token, confirmed: false })" in source
    assert "api().storage_mode_apply({ restore_token: confirmedToken, confirmed: true })" in source
    submit = block_after(source, "const submitSwitch", 4200)
    assert "if (result.restore_preview)" in submit and submit.index("if (result.restore_preview)") < submit.index("if (result.confirm)")
    assert "if (result.confirm)" in submit and "openProtect(result" in submit
    assert "config_import_cancel" in block_after(source, "const closeSwitch", 400)  # やめたら、見せた中身を捨てる
    assert "confirmed: true" not in submit.replace("restore_token: confirmedToken, confirmed: true", "")  # 確かめた印は、確認の窓の関数の中だけ


def test_the_storage_texts_go_in_through_textcontent_or_value_only():
    source = (STATIC / "terminal.js").read_text("utf-8")
    assert violations(source) == [] and ".innerHTML" not in source and "insertAdjacentHTML" not in source
    block = block_after(js_source(), "const MODE_TEXT", 14000)
    assert "textContent" in block and "lineOf('cp-protect-item', text)" in block and "innerHTML" not in block


def test_the_page_has_three_more_dialogs_than_before_and_each_has_a_title():
    page = html()
    assert len(re.findall(r"<dialog\b", page)) == 26  # REQ-86 で詳しいレポートの窓（ai-report-dialog）が1つ増えた  # REQ-84 でコマンドの分類ルールの窓（rules-dialog）が1つ増えた  # REQ-82 でポートを変えて再接続の画面（port-change-dialog）が1つ増えた  # 2026-11-21：REQ-57 で LLM のプロファイルの確かめの窓（llm-confirm-dialog）が1つ増えた。以前の注記：2026-11-20：資格情報・登録コマンドの一覧の直しを設定の窓のタブへ移し、2つ減った  # REQ-78 で機器一覧を取り込む窓（import-dialog）が1つ増えた  # REQ-81 で設定を閉じるときの知らせの窓（settings-unsaved-dialog）と、プロファイルの新規作成の窓（llm-new-dialog）が2つ増えた  # REQ-90 で更新の確認の画面（update-confirm-dialog）が1つ増えた
    for dialog_id in ("storage-start-dialog", "storage-switch-dialog", "storage-close-dialog"):
        block = part_of(page, f'<dialog id="{dialog_id}"', "</dialog>")
        assert 'aria-labelledby="' in block and 'class="pilot-dialog-title"' in block, dialog_id
