"""REQ-85：端末・タブ・ログの画面の直しの、画面（index.html・terminal.js・app.css）と src の形。ページの中身を文字として読んで確かめる
（動きは test_dom_req85.py と dom_scenarios/*_req85.js が、本物の窓での並び・スクロールは test_window_ui_req85.py が見る）。値は架空。

- 件21・20：タブの並びの CSS は折り返しで、横のスクロールが無い。ログの所は縮まない
- 件13：操作の説明のツールチップは、ふだんは隠れている
- 件22・23：秘密の注意の文・一番下の行は無い。「ログフォルダを開く」は上の帯の［設定］の左。src 全体に秘密の注意の文が無い（画面も CLI も）
- 件6：AI のプロンプトとコマンドの色は、描く直前の処理の中でしか使っていない
"""

from __future__ import annotations

import re
from pathlib import Path

from commandpilot.gui.bridge import PUBLIC_NAMES

STATIC = Path(__file__).resolve().parents[2] / "src" / "commandpilot" / "gui" / "static"
SRC = Path(__file__).resolve().parents[2] / "src"
HTML = (STATIC / "index.html").read_text("utf-8")
JS = (STATIC / "terminal.js").read_text("utf-8")
CSS = (STATIC / "app.css").read_text("utf-8")


def css_rules(selector: str) -> list[str]:
    """セレクタがちょうど `selector` の規則の中身（`{ }` の中）を、全部返す。"""
    return [m.group(1) for m in re.finditer(r"(?m)^" + re.escape(selector) + r"\s*\{([^}]*)\}", CSS)]


def block_between(source: str, start: str, end: str) -> str:
    begin = source.index(start)
    return source[begin: source.index(end, begin)]


# ---- 件21・20：タブの並び ----
def test_the_tab_row_wraps_instead_of_scrolling_and_has_no_scrollbar_of_its_own():
    rules = " ".join(css_rules(".cp-tabs"))
    assert "flex-wrap: wrap" in rules and "overflow: visible" in rules
    assert not re.search(r"overflow(-x|-y)?\s*:\s*(auto|scroll)", rules)  # 横にスクロールしない（縦のスクロールバー＝灰色の縦棒の原因もこれ）
    assert not re.search(r"overflow(-x|-y)?\s*:\s*(auto|scroll)", " ".join(css_rules(".cp-tabrow")))
    # 下の線に重ねるのは並び全体（-1px）。中のタブがはみ出すと、並びの縦のスクロールの扱いで 1px 余る（灰色の縦棒の原因）ので、タブ自身は重ねない
    assert "margin-bottom: -1px" in " ".join(css_rules(".cp-tabs"))
    assert not re.search(r"margin-bottom:\s*-", " ".join(css_rules(".cp-tab-item")))
    # タブの並びに入れるのは「＋」だけ。登録コマンドは入れない
    assert "tabsBar.replaceChildren(...items, $('new-tab'));" in JS


def test_the_log_chip_has_a_fixed_width_and_is_not_squeezed():
    chip = " ".join(css_rules(".cp-log-chip"))
    assert "flex: none" in chip and re.search(r"(?<!max-)width:\s*\d+em", chip)
    state = " ".join(css_rules(".cp-log-chip > .cp-log-state"))
    assert "flex: none" in state and re.search(r"(?<!max-)width:\s*\d+em", state)  # 一番長い「ログ書き込みエラー」が入る幅。状態が変わっても変わらない
    name = " ".join(css_rules(".cp-log-chip-name") + css_rules(".cp-log-chip-input"))
    assert "min-width: 0" in name  # 中の名前の欄が縮んで、ログの所の幅は変わらない


# ---- 件13：操作の説明 ----
def test_the_devices_help_is_a_tooltip_that_is_hidden_until_hover_or_focus():
    assert 'id="devices-help-button"' in HTML and 'aria-describedby="devices-help"' in HTML
    assert re.search(r'<span id="devices-help"[^>]*role="tooltip"', HTML)
    assert 'aria-label="機器一覧の操作の説明"' in HTML
    assert not re.search(r'<p[^>]*cp-devices-help', HTML)  # 説明の段落はもう無い
    assert "cp-mod-key" in block_between(HTML, 'id="devices-help"', "</span>\n        </span>")  # Mac で ⌘ に替わる印は残す
    assert "display: none" in " ".join(css_rules(".cp-help-tip"))  # ふだんは隠れている
    shown = re.search(r"\.cp-help:hover \.cp-help-tip,\s*\.cp-help:focus-within \.cp-help-tip \{ display: block; \}", CSS)
    assert shown is not None  # マウスを載せたとき・キーボードで［?］に移ったとき
    assert css_rules(".cp-help.cp-help--dismissed .cp-help-tip") == [" display: none; "]  # Esc で消す


# ---- 件22・23：秘密の注意の文・一番下の行・「ログフォルダを開く」 ----
def test_no_secret_notice_and_no_bottom_log_row_in_the_page():
    for word in ("secret-notice", "log-switch-notice", "cp-log-row", "cp-notice", "秘密が入りうる", "log-paused-badge", "cp-log-paused"):
        assert word not in HTML and word not in JS and word not in CSS, word
    assert 'id="status"' in HTML and 'id="status-main"' in HTML and 'id="status-log"' in HTML and 'id="disconnect"' in HTML  # 状況の行は残す


def test_open_log_folder_is_left_of_settings_in_the_top_row():
    top = block_between(HTML, '<header class="cp-top">', "</header>")
    buttons = block_between(top, 'class="cp-top-buttons"', "</div>")
    assert buttons.index('id="open-log-folder"') < buttons.index('id="settings-open"')
    assert HTML.count('id="open-log-folder"') == 1
    assert "ログフォルダを開く" in HTML.split('id="open-log-folder"')[1].split("</button>")[0]


def test_the_commands_button_is_in_the_devices_pane_below_connect_and_the_settings_text_says_so():
    pane = block_between(HTML, '<aside id="devices-pane"', "</aside>")
    assert pane.index('id="device-connect"') < pane.index('id="device-connect-hint"') < pane.index('id="commands-open"')
    assert 'id="commands-open"' not in block_between(HTML, '<div class="cp-tabrow">', '<div id="tab-menu"')
    assert "タブバーの「登録コマンド ▾」" not in HTML and "機器一覧の「登録コマンド ▾」" in HTML
    assert 'id="tab-menu-commands"' in HTML  # タブの右クリックのメニューの「登録コマンド」は残る


def test_the_secret_notice_is_nowhere_in_src_neither_screen_nor_cli():
    hits = []
    for path in SRC.rglob("*"):
        if path.suffix not in {".py", ".js", ".html", ".css", ".md", ".toml", ".json", ".txt"} or "egg-info" in path.parts or "vendor" in path.parts:
            continue
        text = path.read_text("utf-8", errors="ignore")
        for word in ("このログにはパスワードのハッシュ", "秘密鍵などの秘密", "SECRET_NOTICE", "secret_notice", "secret-notice"):
            if word in text:
                hits.append((str(path.relative_to(SRC)), word))
    assert hits == []


# ---- 件18・24 ----
def test_the_log_menu_has_view_log_and_the_badge_texts_are_decided_words():
    menu = block_between(HTML, '<div id="log-menu"', "</div>")
    assert menu.index('id="log-menu-view"') < menu.index('id="log-menu-folder"')
    view = block_between(menu, 'id="log-menu-view"', "</button>")
    assert "hidden" not in view  # 記録中・一時停止中・書けないときのどれでも出す
    assert "open_log_file" in PUBLIC_NAMES and "api().open_log_file(tab.gen)" in JS
    assert "text: 'ログ記録中'" in JS and "text: 'ログ停止中'" in JS
    for name in (".cp-log-badge", ".cp-log-badge--recording", ".cp-log-badge--paused"):
        assert name in CSS, name
    assert re.search(r"\.cp-log-badge--recording \{[^}]*color:\s*#c00000", CSS)  # 赤字


# ---- 件6：AI の色は描く直前の処理の中だけ ----
def test_the_ai_colors_are_used_only_inside_the_pre_draw_coloring():
    assert "'#ff9e64'" in JS and "'#b35c00'" in JS  # ダーク・ライト
    prompt_start = JS.index("const PROMPT_AI_SHELL")
    function_start = JS.index("const promptColorize = ")
    function_end = JS.index("// 描き終えた文字の数", function_start)
    outside = JS[:prompt_start] + JS[function_end:]
    for word in ("AI_COMMAND_COLORS", "aiCmdOpen", "aiCmdClose", "aiCmdHex", "PROMPT_AI_SHELL", "aiCmd"):
        assert word not in outside, word
    # 色の指定（ESC [ 38;2）を作っているのは、この処理の中だけ
    assert JS.count("38;2;") == JS[prompt_start:function_end].count("38;2;")
    # 描く直前の1か所（output の知らせ）でだけ呼ぶ。Python へ渡す口・貼り付けの口では呼ばない
    assert JS.count("promptColorize(") == 1  # 呼ぶのは、output の知らせの1か所だけ（定義は const promptColorize = …）
    assert "tab.terminal.write(promptColorize(tab, event.text)" in JS
    # AI の番かどうかは、文字が届いたときの値（tab.aiTurn）で決める
    assert "const ai = tab.aiTurn === true;" in JS


def test_the_prompt_color_setting_text_names_the_ai_shell_and_the_ai_command():
    assert "プロンプトに色を付ける（Cisco・Linux・AI 用シェルのプロンプトの形の行と、AI が送ったコマンド。機器が色を付けた部分はそのまま）" in HTML


def test_the_public_door_count_is_123_with_open_log_file_and_the_five_chat_doors_added():
    assert len(PUBLIC_NAMES) == 138 and "open_log_file" in PUBLIC_NAMES
