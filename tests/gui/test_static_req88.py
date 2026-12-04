"""REQ-88：設定の画面の直し（件37〜41）の、画面（index.html・terminal.js・app.css）の形と文言。ページの中身を文字として読んで確かめる
（動きは test_dom_req88.py と dom_scenarios/settings_req88.js が見る）。値は架空。
"""

from __future__ import annotations

import re
from pathlib import Path

STATIC = Path(__file__).resolve().parents[2] / "src" / "commandpilot" / "gui" / "static"
HTML = (STATIC / "index.html").read_text("utf-8")
JS = (STATIC / "terminal.js").read_text("utf-8")
CSS = (STATIC / "app.css").read_text("utf-8")


def text_of(html: str) -> str:
    """見える文字（タグと HTML のコメントを除く）。"""
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", re.sub(r"<!--.*?-->", "", html, flags=re.DOTALL))).strip()


def panel(name: str) -> str:
    start = HTML.index(f'<section id="settings-panel-{name}"')
    return HTML[start: HTML.index("</section>", start)]


def css_rule(selector: str) -> str:
    """app.css の、セレクタがちょうど ``selector`` の規則の中身（無ければ空）。"""
    found = re.search(rf"(?:^|\n|,\s*){re.escape(selector)}\s*(?:,[^{{]*)?\{{([^}}]*)\}}", CSS)
    return found.group(1) if found else ""


# ---- 件37：最大化のアイコン ----


def button_of(button_id: str) -> str:
    return re.search(rf'<button id="{button_id}"[^>]*>.*?</button>', HTML, re.DOTALL).group(0)


def test_both_maximize_buttons_are_icons_with_two_inline_svgs_and_a_name():
    for button_id in ("settings-maximize", "ai-report-maximize"):
        button = button_of(button_id)
        assert text_of(re.sub(r"<svg.*?</svg>", "", button, flags=re.DOTALL)) == "", button_id  # 文字は書かない
        assert button.count("<svg") == 2 and button.count("</svg>") == 2, button_id  # 最大化（四角1つ）と元に戻す（重なった四角2つ）
        assert 'aria-label="最大化"' in button and 'title="最大化"' in button and 'aria-pressed="false"' in button, button_id
        assert "cp-dialog-maximize" in button and 'aria-hidden="true"' in button
        maximize, restore = re.findall(r"<svg.*?</svg>", button, re.DOTALL)
        assert "cp-icon--maximize" in maximize and maximize.count("<rect") == 1 and "<path" not in maximize  # 四角1つ
        assert "cp-icon--restore" in restore and restore.count("<rect") == 1 and restore.count("<path") == 1  # 重なった四角2つ
        assert "href=" not in button and "src=" not in button and "<use" not in button and "<image" not in button  # 同梱（外から読まない）


def test_the_icon_css_shows_one_icon_by_aria_pressed_and_the_svg_takes_no_pointer():
    assert re.search(r"\.cp-dialog-maximize\s*>\s*\.cp-icon\s*\{[^}]*pointer-events:\s*none", CSS)
    assert re.search(r"\.cp-dialog-maximize\s*>\s*\.cp-icon--restore\s*\{[^}]*display:\s*none", CSS)
    assert re.search(r'\.cp-dialog-maximize\[aria-pressed="true"\]\s*>\s*\.cp-icon--maximize\s*\{[^}]*display:\s*none', CSS)
    assert re.search(r'\.cp-dialog-maximize\[aria-pressed="true"\]\s*>\s*\.cp-icon--restore\s*\{[^}]*display:\s*block', CSS)


def test_the_script_switches_the_name_and_does_not_write_text_into_the_button():
    movable = JS[JS.index("const makeDialogMovable"):JS.index("makeDialogMovable(settingsDialog")]
    assert "button.setAttribute('aria-label', label)" in movable and "button.setAttribute('title', label)" in movable
    assert "'元に戻す' : '最大化'" in movable and "button.textContent" not in movable
    assert movable.count("button.contains(event.target)") == 2 and "event.target === button" not in movable  # アイコンの上でも、ボタンの押下


# ---- 件38：欄とボタンの間隔 ----


def test_a_gap_is_put_above_the_buttons_that_follow_an_input_and_not_doubled_where_a_gap_exists():
    assert re.search(r"\.cp-prompt-field\s*\+\s*\.cp-ai-buttons\s*\{[^}]*margin-top:\s*var\(--pilot-space-2\)", CSS)
    reset = re.search(r"((?:[^{}]*\+\s*\.cp-ai-buttons\s*,\s*)+[^{},]*\+\s*\.cp-ai-buttons)\s*\{\s*margin-top:\s*0\s*;?\s*\}", CSS)
    assert reset is not None
    for parent in (".cp-prompt-fields", ".cp-dev-form", "details.cp-dev-group[open]", ".pilot-dialog--wide .pilot-dialog-body"):
        assert f"{parent} > .cp-prompt-field + .cp-ai-buttons" in reset.group(1), parent


def test_the_file_name_question_has_the_buttons_right_after_the_input_and_hidden_is_not_broken():
    ask = HTML[HTML.index('<div id="log-name-ask"'):]
    ask = ask[:ask.index("</div>\n          </div>") + 6]
    assert re.search(r'</label>\s*<div class="cp-ai-buttons">\s*<button id="log-name-suggest"', ask)  # 入力欄（label）の直後にボタンの並び
    assert 'id="log-name-wish"' in ask and 'id="log-name-cancel"' in ask
    assert re.search(r'id="log-name-ask"[^>]*\shidden', HTML)
    assert not re.search(r"#log-name-ask\s*\{[^}]*display", CSS)  # hidden を壊さない


def test_every_input_followed_by_a_button_row_is_known_and_has_the_gap_or_a_parent_gap():
    """欄（label）の直後（datalist をはさんでもよい）にボタンの並びが続く所の洗い出し。増えたら、間隔の決まりを見直す。"""
    found = re.findall(
        r'<label class="cp-prompt-field"[^>]*>(?:(?!</label>).)*</label>\s*(?:<datalist.*?</datalist>\s*)?<div class="cp-ai-buttons"[^>]*>\s*<button id="([\w-]+)"',
        HTML, re.DOTALL,
    )
    assert sorted(found) == ["dev-new-folder-create", "dev-speed-probe", "log-name-suggest", "rules-apply", "rules-search"]


# ---- 件39：ボタンの名前 ----


def test_the_log_name_button_is_named_for_what_it_does_and_the_ai_assistant_heading_stays():
    assert re.search(r'<button id="log-name-assist"[^>]*>ログファイル名AI生成</button>', panel("log"))
    assert 'id="ai-title" class="cp-section-title">AI アシスタント<' in HTML  # AI の欄の見出しは変えない
    assert "既定の LLM プロファイルに、入力した文だけを送ります" in text_of(panel("log"))


# ---- 件40：長いチェックの文 ----


def test_the_voice_llm_check_has_a_short_name_and_the_sent_content_and_destination_are_in_the_note_below():
    voice = panel("voice")
    label = re.search(r'<label class="([^"]*)"><input id="voice-llm-correct"[^>]*>(.*?)</label>', voice, re.DOTALL)
    assert label is not None and text_of(label.group(2)) == "LLM で文脈に合わせて補正する"
    note = re.search(r'<p id="voice-llm-correct-note" class="cp-prompt-line cp-setting-note">(.*?)</p>', voice, re.DOTALL)
    assert note is not None
    text = text_of(note.group(1))
    assert "音声の内容と直近のやり取り" in text and "AI アシスタントの欄で選んだ LLM プロファイル" in text and "機器のフォルダが許可している場合だけ" in text
    assert "マスキング・上限・作業記録は通常どおり適用されます" in text
    assert len([part for part in text.split("。") if part.strip()]) <= 2  # 1〜2文
    assert "AI パネル" not in voice and "AI アシスタントの欄の依頼入力欄" in voice  # 音声入力のタブは、今の画面の言い方にそろえる


def test_the_wrap_class_is_in_the_css_and_the_long_checks_have_it_and_short_ones_do_not_need_it():
    rule = css_rule(".cp-check--wrap")
    assert "display: flex" in rule and "white-space: normal" in rule and "align-items: flex-start" in rule
    assert re.search(r"\.cp-check--wrap\s*>\s*input\s*\{[^}]*flex:\s*none", CSS)  # チェックの箱は縮めない
    assert "white-space: nowrap" in css_rule(".cp-check")  # 短い文は今までどおり折り返さない（縦に1文字ずつ折れるのを避ける）
    long_ones = 0
    for match in re.finditer(r"<label ([^>]*)>(.*?)</label>", HTML, re.DOTALL):
        attrs, inner = match.groups()
        classes = re.search(r'class="([^"]*)"', attrs)
        if classes is None or "cp-check" not in classes.group(1).split():
            continue
        visible = text_of(re.sub(r"<select.*?</select>", "", inner, flags=re.DOTALL))
        if len(visible) > 30:
            long_ones += 1
            assert "cp-check--wrap" in classes.group(1).split(), visible
        else:
            assert "cp-check--wrap" not in classes.group(1).split(), visible
    assert long_ones >= 10


def test_the_automatic_limit_kind_row_is_wrapped_by_the_script():
    block = JS[JS.index("const kindText ="):]
    block = block[:block.index("llmLimitRadios.push(input)")]
    assert "kindText.length > 30 ? 'cp-check cp-check--wrap' : 'cp-check'" in block
    assert "label.append(input, ` ${kindText}`)" in JS


def test_the_other_ai_panel_wordings_are_left_outside_this_request():
    """件40の範囲は音声入力のタブだけ。ほかのタブの「AI パネル」の言い方は、この依頼では変えない（完了報告に場所を挙げた）。"""
    assert "承認モードは AI パネルの入力欄の横で切り替えます" in panel("safety")
    assert "AI パネルで選択したプロファイルを使います" in HTML


# ---- 件41：保存モード ----


def test_the_current_mode_line_is_gone_and_the_pull_down_is_named_save_mode():
    storage = panel("storage")
    assert 'id="storage-mode-now"' not in storage and "現在のモード" not in text_of(storage) and "storage-mode-now" not in JS
    assert re.search(r'<label class="cp-prompt-field"><span>保存モード</span>\s*<select id="storage-mode-target"', storage)
    assert "変更後のモード" not in storage and "現在のモード" not in JS
    assert 'id="storage-mode-desc"' in storage and 'id="storage-mode-open"' in storage and ">モードを変更<" in storage


def test_the_change_button_is_held_while_the_chosen_mode_is_the_current_mode_and_the_confirm_window_still_shows_the_change():
    assert "const storageModeIsCurrent = () => $('storage-mode-target').value === storageState.mode;" in JS
    assert "$('storage-mode-open').disabled = storageModeIsCurrent();" in JS
    change = JS[JS.index("$('storage-mode-target').addEventListener('change', () => {"):]
    change = change[:change.index("});")]
    assert "showStorageModeDescription();" in change and "syncStorageModeButton();" in change  # 選び直すたびに直す
    render = JS[JS.index("const renderStorage = (state, fromTab = false) => {"):]
    render = render[:render.index("renderStorageStart(state);")]
    assert "$('storage-mode-target').value = choosing;" in render and "syncStorageModeButton();" in render  # 描き直すたびに直す
    click = JS[JS.index("$('storage-mode-open').addEventListener('click'"):]
    click = click[:click.index("});")]
    assert "if (storageModeIsCurrent()) return;" in click and "openSwitchPlan(" in click  # 押したときの処理でも、同じなら何もしない
    assert "`保存モードを変更：${MODE_TEXT[plan.before]} → ${MODE_TEXT[plan.after]}`" in JS  # 確かめの画面の題に「今 → 変更後」
