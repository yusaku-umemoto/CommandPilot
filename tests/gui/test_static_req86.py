"""REQ-86（ADR-0042）：AI の欄をチャットの形にした、画面の HTML・CSS の形。

入力の所が欄のいちばん最後で、その枠の中にマイクと送信がある／詳しいレポートの窓がある／承認モードの選択が入力欄のそばにあり、設定の画面には無い／
進捗の番号の列が中身の幅で、左を切る形が無い／新しい文字は textContent で入れる。
"""

from __future__ import annotations

import re
from pathlib import Path

STATIC = Path(__file__).resolve().parents[2] / "src" / "commandpilot" / "gui" / "static"
HTML = (STATIC / "index.html").read_text("utf-8")
CSS = (STATIC / "app.css").read_text("utf-8")
JS = (STATIC / "terminal.js").read_text("utf-8")
PANE = HTML[HTML.index('<aside id="ai-pane"') : HTML.index("</aside>", HTML.index('<aside id="ai-pane"'))]


def rule(selector: str) -> str:
    """app.css の中の、selector で始まる規則の本文（最初の1つ。「.a, .b {」のような並びの中の最後の名前は、その名前で探す）。"""
    found = re.search(r"(?:^|\n)" + re.escape(selector) + r"\s*(?:,[^{]*)?\{([^}]*)\}", CSS)
    assert found, selector
    return found.group(1)


def test_the_composer_is_the_last_part_of_the_pane_and_the_chat_is_above_it():
    assert PANE.index('id="ai-chat"') < PANE.index('id="ai-request"')
    assert PANE.rstrip().endswith("</section>") and PANE.rindex('<section id="ai-request"') > PANE.rindex('id="ai-asks"')
    chat = PANE[PANE.index('id="ai-chat"') : PANE.index('<section id="ai-request"')]
    for element_id in ("ai-turns", "ai-user-bubble", "ai-progress", "ai-answer", "ai-notes", "ai-asks", "ai-ask-box"):
        assert f'id="{element_id}"' in chat, element_id  # 依頼・進み具合・答え・知らせ・承認と質問は、上の会話の欄
    request = PANE[PANE.index('<section id="ai-request"') :]
    for element_id in ("ai-state", "ai-stage", "ai-options", "ai-stop", "ai-manual", "ai-resume", "ai-ask", "ai-voice", "ai-start"):
        assert f'id="{element_id}"' in request, element_id  # 状況の行・承認モード・ボタン・入力欄は、下の入力の所
    assert chat.index('id="ai-progress"') < chat.index('id="ai-answer"') < chat.index('id="ai-asks"')  # 依頼 → 進み具合 → 答え → 承認と質問


def test_the_mic_and_the_send_button_are_inside_the_frame_of_the_input_field():
    frame = HTML[HTML.index('<div class="pilot-chat-input cp-ai-ask-row">') :]
    frame = frame[: frame.index('<div id="ai-voice-status"')]
    assert frame.index('id="ai-ask"') < frame.index('id="ai-voice"') < frame.index('id="ai-start"')
    buttons = frame[frame.index('<div class="pilot-chat-input-buttons">') :]
    assert 'id="ai-voice"' in buttons and 'id="ai-start"' in buttons  # 枠の中の右下のボタンの塊に、2つとも入っている
    assert 'aria-label="送信"' in buttons and "調査を開始" not in PANE  # ［調査を開始］は［送信］になった
    assert "手動で操作" in PANE and "AI に戻す" in PANE and "手動操作に切り替える" not in HTML


def test_the_pane_scrolls_in_the_chat_only_and_keeps_the_composer_fixed_at_the_bottom():
    assert "overflow: hidden" in rule(".cp-ai")  # 欄の全体は動かさない
    chat = rule(".cp-ai-chat")
    assert "overflow-y: auto" in chat and "flex: 1 1 auto" in chat and "min-height: 0" in chat
    composer = rule(".cp-ai-composer")
    assert "flex: none" in composer and "max-height" in composer  # 入力の所は縮まない・長くなりすぎたらその中だけ送る


def test_the_detailed_report_window_has_the_status_the_report_the_steps_and_the_copy_and_save_buttons():
    dialog = HTML[HTML.index('<dialog id="ai-report-dialog"') : HTML.index("</dialog>", HTML.index('<dialog id="ai-report-dialog"'))]
    for element_id in ("ai-report-titlebar", "ai-report-maximize", "ai-report-status", "ai-report-body", "ai-report-steps", "ai-report-copy", "ai-report-export", "ai-report-close"):
        assert f'id="{element_id}"' in dialog, element_id
    assert dialog.index('id="ai-report-status"') < dialog.index('id="ai-report-body"') < dialog.index('id="ai-report-steps"')  # 状況 → レポート → 進捗の全部の行
    assert "makeDialogMovable(aiReportDialog, $('ai-report-titlebar'), $('ai-report-maximize'))" in JS  # 設定の窓と同じ部品で、動かせて最大化できる
    assert 'id="ai-answer"' in PANE and 'id="ai-report-open"' in PANE and "詳しいレポート" in PANE


def test_the_stage_choice_is_next_to_the_input_and_gone_from_the_settings_window():
    assert 'id="ai-stage"' in PANE and PANE.index('id="ai-state"') < PANE.index('id="ai-stage"') < PANE.index('id="ai-ask"')
    assert 'id="settings-stage"' not in HTML and 'id="settings-stage-desc"' not in HTML and 'id="settings-note-stage"' not in HTML
    safety = HTML[HTML.index('id="settings-panel-safety"') : HTML.index("</section>", HTML.index('id="settings-panel-safety"'))]
    assert "承認モードは AI パネルの入力欄の横で切り替えます" in safety
    assert "settings-stage" not in JS.replace("settings-stage-moved", "")  # 画面のコードも、設定の画面の承認モードの欄を使わない
    assert "safety.approval_stage" in JS  # 入力欄のそばの切り替えが、今の保護された設定の口に頼む


def test_the_stage_change_goes_only_through_the_protected_settings_doors():
    block = re.sub(r"//[^\n]*", "", JS[JS.index("// ---- 承認モード（REQ-86 決定3") : JS.index("// ---- 前の会話（REQ-86 決定1")])
    assert "submitProtected(" in block and "protected_plan" not in block.replace("protected_plan →", "")  # 計画は共通の submitProtected が頼む（確認の窓もそこ）
    for forbidden in ("protected_apply", "ai_answer", "innerHTML"):
        assert forbidden not in block, forbidden  # 確認を飛ばして書く口・承認の口・HTML 文字列は使わない


def test_the_status_row_has_the_three_items_only():
    state = HTML[HTML.index('<div id="ai-state"') : HTML.index('<ul id="ai-attach-list"')]
    items = re.findall(r'class="cp-ai-status-item[^"]*"', state)
    assert len(items) == 4  # 呼び出し・プロファイルの名前・プロファイルの選択（複数あるときだけ出る）・承認モード
    for gone in ("承認単位", "承認必須", "送信先", "接続先", "ラウンド", "推定料金"):
        assert gone not in state, gone
    assert "cp-ai-usage" not in HTML + JS


def test_the_number_column_of_the_steps_fits_its_content_and_nothing_cuts_the_left_edge():
    number = rule(".cp-ai-step-no")
    assert "flex: none" in number and "white-space: nowrap" in number  # 中身の幅（2桁・3桁でも切れない）
    for bad in (r"\bwidth\s*:", r"min-width\s*:", r"max-width\s*:", r"overflow\s*:", r"text-overflow", r"margin-left\s*:\s*-", r"left\s*:\s*-", r"text-indent", r"transform"):
        assert not re.search(bad, number), bad  # 固定の幅・隠す・左へ出す形を使わない
    steps = rule(".cp-ai-steps")
    assert "padding-left: 0" in steps and "list-style: none" in steps  # 番号を左の余白（0）の外に出す形ではない
    head = rule(".cp-ai-step-head")
    assert "display: flex" in head and "min-width: 0" in head
    command = rule(".cp-ai-step-command")
    assert "text-overflow: ellipsis" in command and "flex: 1 1 0" in command  # 省くのはコマンドの末尾だけ
    jump = rule(".cp-ai-step-jump")
    assert "underline" in jump and "background: none" in jump  # 小さなリンクの見た目


def test_the_options_are_folded_and_keep_their_parts_and_the_old_ids_stay():
    options = PANE[PANE.index('<details id="ai-options"') : PANE.index("</details>", PANE.index('<details id="ai-options"'))]
    for element_id in ("ai-attach-hint", "ai-rag-use", "ai-hop-route-use", "ai-carry", "ai-platform"):
        assert f'id="{element_id}"' in options, element_id
    assert 'id="ai-options" open' not in PANE and '<details id="ai-options" class="cp-ai-options" open' not in PANE  # 最初は畳んでいる
    for element_id in ("ai-ask", "ai-voice", "ai-start", "ai-stop", "ai-manual", "ai-steps", "ai-ask-box"):
        assert PANE.count(f'id="{element_id}"') == 1, element_id  # 今の部品の id は1つずつ残る


def test_the_new_screen_code_puts_text_in_through_text_content_only():
    start = JS.index("// ---- 状況の行（REQ-86 決定2）")
    end = JS.index("// 端末ログのその位置へ")
    block = JS[start:end]
    start = JS.index("// ---- 進捗の一覧（REQ-86 決定2）")
    end = JS.index("// ---- 承認・質問")
    block += JS[start:end]
    start = JS.index("// ---- 答えの吹き出し（REQ-86 決定2）")
    end = JS.index("// ---- 再起動の後の記録")
    block += JS[start:end]
    start = JS.index("// ---- 前の会話（REQ-86 決定1")
    end = JS.index("const renderAi = () => {")
    block += JS[start:end]
    for word in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "createContextualFragment", "DOMParser"):
        assert word not in block, word
