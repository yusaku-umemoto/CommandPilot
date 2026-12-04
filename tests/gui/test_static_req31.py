"""画面の静的ファイルの検査（REQ-31）：新しい要素・口の呼び出し・書き方の縛り（HTML に style 属性やインラインのスクリプトが無い、
HTML 文字列を作らない、文字は textContent・value だけ）。"""

from __future__ import annotations

import re

from tests.gui.test_static import STATIC, block_after, js_source, part_of, violations
from commandpilot.gui.bridge import PUBLIC_NAMES

NEW_PUBLIC_NAMES = ("paste_clipboard", "log_pause", "log_resume", "log_switch_defaults", "log_switch", "log_choose_folder")


def html() -> str:
    return (STATIC / "index.html").read_text("utf-8")


def test_the_six_new_doors_are_public_and_the_javascript_calls_each_of_them():
    source = js_source()
    for name in NEW_PUBLIC_NAMES:
        assert name in PUBLIC_NAMES and f"api().{name}(" in source, name
    assert "api().paste_answer(ask.gen, ask.token, true, edited)" in source  # 直した中身を渡す


def test_the_new_elements_are_in_the_page():
    text = html()
    for element_id in ("band-close", "log-state", "log-badge", "log-menu", "log-menu-pause", "log-menu-resume", "log-menu-switch",
                       "log-menu-view", "log-menu-folder", "log-switch-dialog", "log-switch-name", "log-switch-dir", "log-switch-choose",
                       "log-switch-message", "log-switch-ok", "log-switch-cancel",
                       "display-paste-confirm", "connect-close-tab", "connect-resize-notice", "dev-no-resize-notice"):
        assert f'id="{element_id}"' in text, element_id
    assert 'id="paste-body"' in text and re.search(r'<textarea id="paste-body"', text)  # 貼り付けの確認の中身は直せる欄
    assert "<pre" not in part_of(text, '<dialog id="paste-dialog"', "</dialog>")


def test_the_band_has_the_close_button_and_the_lowered_banner_does_not():
    text = html()
    band = part_of(text, '<div id="band"', '<div id="lowered-banner"')
    assert 'id="band-close"' in band and ">×<" in band
    lowered = text[text.index('<div id="lowered-banner"'):]
    lowered = lowered[: lowered.index("</div>") + 6]
    assert "<button" not in lowered  # 下げた安全の設定の表示は閉じられない（ADR-0005 決定4）
    assert "lowered-banner" not in js_source().split("bandClose.addEventListener")[1].split("});")[0]  # ×の処理は、この表示を触らない


def test_the_log_menu_has_the_decided_items_and_is_a_small_frame_not_a_dialog():
    text = html()
    menu = part_of(text, '<div id="log-menu"', "</div>")
    assert 'role="menu"' in menu
    items = re.findall(r'<button id="([\w-]+)"[^>]*role="menuitem"[^>]*>([^<]*)</button>', menu)
    assert items == [("log-menu-pause", "一時停止"), ("log-menu-rename", "ファイル名を変更して記録を続ける"), ("log-menu-resume", "再開"),
                     ("log-menu-switch", "ログファイルを切り替え"), ("log-menu-view", "ログを表示"),
                     ("log-menu-folder", "ログフォルダを開く")]  # REQ-85 件18：「ログを表示」を足す


def test_the_log_state_texts_and_the_paused_frame_text_are_the_decided_words():
    source = js_source()
    assert "'● ログ記録中'" in source and "'ログ一時停止中'" in source and "'ログ書き込みエラー'" in source  # 2026-11-20：タブの列に出すので「ログ」を付けた
    assert "ログ停止中" in source and "ログ記録中" in source  # REQ-85 件24：右上の印の文は画面のスクリプトが入れる（記録中は「ログ記録中」）


def test_the_tab_drag_uses_its_own_type_and_only_moves_the_array():
    source = js_source()
    assert "application/x-commandpilot-tab" in source and "'text/plain'" not in source
    move = block_after(source, "const moveTab", 500)
    assert "tabs.splice(" in move and "api()" not in move  # 画面の並びだけを動かす。Python は呼ばない
    assert "localStorage" not in source and "sessionStorage" not in source  # 並びは覚えない


def test_the_close_tab_decision_is_python_s_and_the_screen_only_follows_the_mark():
    source = js_source()
    assert "event.close_tab === true" in source and "result.close_tab === true" in source
    assert "closeTab(tab)" in block_after(source, "if (event.close_tab === true", 300)


def test_the_new_code_keeps_the_writing_rules():
    source = js_source()
    assert violations(source) == []
    assert ".innerHTML" not in source and "insertAdjacentHTML" not in source
    text = html()
    assert not re.search(r"<[^>]+\sstyle=", text)  # style 属性を置かない
    assert not re.search(r"<script(?![^>]*\ssrc=)[^>]*>", text)  # インラインのスクリプトを置かない
    assert not re.search(r"\son(click|input|change|drop|dragstart)=", text)


def test_the_css_has_the_new_classes():
    css = (STATIC / "app.css").read_text("utf-8")
    for name in (".cp-band-close", ".cp-log-state", ".cp-log-state--recording", ".cp-log-state--paused", ".cp-log-state--failed",
                 ".cp-log-badge", ".cp-log-badge--recording", ".cp-log-badge--paused", ".cp-terminal--log-paused", ".cp-tab-item--drop-before", ".cp-tab-item--drop-after"):
        assert name in css, name


def test_the_log_name_can_be_edited_on_the_main_screen_even_while_recording():
    """2026-11-20：タブの列のファイル名を押すと入力欄になり、Enter で変える。記録中なら止めてから切り替える（切り替えると再開する）。"""
    text = html()
    assert 'id="log-chip-name"' in text and 'id="log-chip-input"' in text
    source = js_source()
    rename = block_after(source, "const renameLog", 600)
    assert "api().log_pause(tab.gen)" in rename and "api().log_switch(tab.gen, name, '')" in rename
    assert "tab.logState !== 'paused'" in rename


def test_the_log_name_box_is_always_shown_while_connected():
    """2026-11-20：ログ名は、接続中はいつも入力欄で見せる（押して開く形にしない）。打っている途中は上書きしない。"""
    source = js_source()
    render = block_after(source, "const renderLogState", 1200)
    assert "$('log-chip-input').hidden = !editable" in render and "document.activeElement !== $('log-chip-input')" in render
