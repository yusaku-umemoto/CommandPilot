"""画面の静的ファイルの検査（REQ-60）：設定の言葉と見出しが、メインの窓・設定の窓・機器の窓・フォルダの設定で同じ。層が分かる見出し・注記・
安全タブの説明・フォルダの設定の入口の名前。窓は開かない。"""

from __future__ import annotations

import re

from tests.gui.test_static import STATIC, js_source, part_of

LEGACY = "レガシー SSH（旧式の暗号方式を許可。接続できない場合のみ）"
AUTO_ACCEPT = "SSH ホストキーが登録済みのものと異なる場合のみ、自動で受け入れる（初めて接続するホストは自動では受け入れません）"
ENTRANCE = "フォルダの設定（AI・承認）"


def html() -> str:
    return re.sub(r"<!--.*?-->", "", (STATIC / "index.html").read_text("utf-8"), flags=re.DOTALL)


def connect_form() -> str:
    return part_of(html(), '<form id="connect-form"', "</form>")


def connect_panel() -> str:
    return part_of(html(), '<section id="settings-panel-connect"', "</section>")


def safety_panel() -> str:
    return part_of(html(), '<section id="settings-panel-safety"', "</section>")


def device_dialog() -> str:
    return part_of(html(), '<dialog id="device-dialog"', "</dialog>")


def folder_dialog() -> str:
    return part_of(html(), '<dialog id="folder-dialog"', "</dialog>")


# ---- 見出しに層を書く ----
def test_the_main_window_says_this_connection_only_and_that_nothing_is_saved():
    form = connect_form()
    assert "<summary>今回の接続設定</summary>" in form
    assert "<summary>詳細設定</summary>" not in form
    note = part_of(form, 'id="connect-advanced-note"', "</p>")
    assert "この接続にだけ適用し、保存しません" in note and "「新しい接続の既定」" in note


def test_the_connect_tab_is_headed_new_connection_defaults_with_the_note():
    panel = connect_panel()
    assert '<h3 class="cp-section-title">新しい接続の既定</h3>' in panel
    assert "メインウィンドウの接続欄と、新規登録する機器の初期値です。登録済みの機器には、機器ごとの設定が使われます。" in panel.replace("<br>", "")  # 説明の文は「。」ごとに改行している（決定者 2026-11-28）
    # 既定でない設定は、別の見出しの下
    assert panel.index("新しい接続の既定") < panel.index('id="connect-default-backspace"') < panel.index("すべての接続に適用される設定")
    for element_id in ("connect-close-tab", "connect-resize-notice", "connect-paste-line-delay", "connect-paste-char-delay"):
        assert panel.index("すべての接続に適用される設定") < panel.index(f'id="{element_id}"'), element_id
    assert "機器の編集ダイアログの「この機器の詳細設定」" in panel and "機器の編集ダイアログの「詳細設定」" not in panel


def test_the_device_window_groups_start_with_this_device():
    dialog = device_dialog()
    for summary in ("この機器の詳細設定（", "この機器の SSH の詳細設定（", "この機器のシリアルの詳細（"):
        assert f"<summary>{summary}" in dialog, summary
    assert not re.search(r"<summary>(詳細設定|SSH の詳細設定|シリアルの詳細)", dialog)


# ---- 同じ設定のラベルを1つにそろえる ----
def test_legacy_ssh_has_one_label_in_the_three_places():
    page = html()
    assert f'<input id="legacy" class="pilot-check" type="checkbox"> {LEGACY}</label>' in connect_form()
    assert f'<input id="connect-default-legacy" class="pilot-check" type="checkbox"> {LEGACY}</label>' in connect_panel()
    assert f'<input id="dev-legacy-ssh" class="pilot-check" type="checkbox"> {LEGACY}</label>' in device_dialog()
    assert page.count(LEGACY) == 3
    assert not re.search(r"古いSSH", page)


def test_host_key_auto_accept_has_one_label_in_the_safety_tab_the_folder_window_and_the_device_view():
    assert f'type="checkbox"> {AUTO_ACCEPT}</label>' in safety_panel()
    assert f"<span>{AUTO_ACCEPT}</span>" in folder_dialog()
    assert "SSH ホストキーの自動受け入れ（登録済みのものと異なる場合のみ）：" in js_source()  # 機器の窓の表示だけの行
    assert "ホスト鍵が記録と違っても" not in html() and "ホスト鍵の自動許可：" not in js_source()
    # 説明は、ラベルから外して、下の注記の行へ
    assert "なりすまし機器に接続しても検知できません" in safety_panel() and "なりすまし機器に接続しても検知できません" in folder_dialog()
    assert "全体の既定値です（フォルダごとに上書きできます）" in safety_panel()


def test_encoding_enter_and_backspace_use_the_same_words_in_the_three_places():
    form, panel, dialog = connect_form(), connect_panel(), device_dialog()
    for word in ("文字コード", "Enter キーの送信コード（CR／LF／CRLF）", "BS/DEL"):
        assert f"<span>{word}</span>" in panel, word
        assert f"<span>{word}</span>" in dialog, word
        assert re.search(rf'<label class="cp-check">{re.escape(word)}\s*<select', form), word  # メインの窓にも見える文字
        assert f'aria-label="{word}"' in form  # 読み上げ用の名前も残す


# ---- 向きをそろえる ----
def test_the_resize_notice_choices_read_in_the_same_direction_as_the_global_setting():
    dialog = device_dialog()
    select = part_of(dialog, '<select id="dev-no-resize-notice"', "</select>")
    options = re.findall(r'<option value="([^"]*)">([^<]*)</option>', select)
    assert options == [("", "全体の設定に従う"), ("false", "通知する"), ("true", "通知しない")]  # 保存の値は変えない（true＝通知しない）
    assert "接続後のウィンドウサイズの変更を機器に通知する（Cisco は" in dialog
    assert "通知するか" not in dialog
    assert "接続後のウィンドウサイズの変更を機器に通知する（window-change）</label>" in connect_panel()


# ---- 安全タブ ----
def test_the_safety_tab_explains_the_two_layers_with_the_new_sentence_and_not_the_old_one():
    panel = safety_panel()
    intro = part_of(panel, 'id="settings-safety-intro"', "</p>")
    # 説明は短くした（決定者 2026-11-28「説明文長すぎ」）
    for piece in ("全体の安全設定です", "承認必須の項目・使用を許可する LLM・SSH ホストキーの自動受け入れは、フォルダごとに",
                  "［フォルダの設定を開く…］から変更します", "安全性を下げる変更は［保存］で確認します"):
        assert piece in intro, piece
    assert "この画面からだけ" not in html()


def test_the_safety_tab_and_the_device_window_have_the_open_folder_settings_buttons():
    page = html()
    safety_button = part_of(page, '<button id="settings-open-folder-settings"', "</button>")
    assert 'type="button"' in safety_button and f'title="{ENTRANCE}を開く"' in safety_button and safety_button.endswith("フォルダの設定を開く…")
    assert page.index('id="settings-open-folder-settings"') > page.index('id="settings-panel-safety"')
    device_button = part_of(device_dialog(), '<button id="dev-open-folder-settings"', "</button>")
    assert 'type="button"' in device_button and f'title="{ENTRANCE}を開く"' in device_button and "hidden" in device_button
    assert device_button.endswith("フォルダの設定を開く…")
    source = js_source()
    assert "api().device_tree('')" in source  # 安全タブは、絞り込みなしの機器一覧から、いちばん上のフォルダを選ぶ
    assert "result.folders[0].path" in source


# ---- 機器の窓の安全の表示 ----
def test_the_device_window_safety_view_has_a_heading_and_origin_on_each_line():
    source = js_source()
    assert "この機器に適用されている安全設定（フォルダの設定で決まります。ここでは変更できません）" in source
    assert "（継承元：${label}）" in source
    assert "承認必須：${item.label}" in source  # 1項目1行
    assert "承認必須：${safety.must_approve.map" not in source  # 4つを1行に並べない
    assert "新しい機器です。所属フォルダは記録されます。適用される安全設定は、選択したフォルダで決まります。" in source  # 新しい機器の案内は今のまま


# ---- フォルダの設定の入口の名前 ----
def test_the_folder_settings_entrance_has_one_name_in_the_menu_the_button_and_the_window_title():
    page = html()
    assert f'id="folder-menu-settings" type="button" role="menuitem" class="cp-menu-item">{ENTRANCE}</button>' in page
    button = part_of(page, '<button id="folder-settings-open"', "</button>")
    assert button.endswith(ENTRANCE)
    assert f'<h2 id="folder-title" class="pilot-dialog-title">{ENTRANCE}</h2>' in page
    assert not re.search(r'folder-settings-open"[^>]*>設定</button>', page)
    assert 'id="folder-title" class="pilot-dialog-title">フォルダの設定</h2>' not in page
