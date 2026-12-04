"""画面の静的ファイルの検査（REQ-59）：依頼の入力欄の横のマイクのボタン・状態の行・「直す前に戻す」・設定の窓の「AI」タブの音声入力の欄・
JavaScript は6つの口だけを呼び、文字は値と textContent だけで入れ、依頼を始める口・端末へ送る口を呼ばない・スタイル。窓は開かない。"""

from __future__ import annotations

import re

from commandpilot.gui.bridge import PUBLIC_NAMES
from tests.gui.test_static import STATIC, js_source, part_of, violations

VOICE_NAMES = ("voice_open", "voice_start", "voice_stop", "voice_cancel", "voice_view", "voice_settings_save")


def html() -> str:
    return re.sub(r"<!--.*?-->", "", (STATIC / "index.html").read_text("utf-8"), flags=re.DOTALL)


def voice_block() -> str:
    source = js_source()
    return source[source.index("const voiceButton = $('ai-voice');"):source.index("$('ai-report-copy').addEventListener")]


def test_the_six_doors_are_public_and_the_javascript_calls_each_from_one_place_or_two():
    source = js_source()
    for name in VOICE_NAMES:
        assert name in PUBLIC_NAMES and f"api().{name}(" in source, name
    assert len(PUBLIC_NAMES) == 132
    assert source.count("api().voice_open(") == 1 and source.count("api().voice_start(") == 1 and source.count("api().voice_stop(") == 1
    assert source.count("api().voice_cancel(") == 1 and source.count("api().voice_settings_save(") == 1


def test_the_mic_button_sits_next_to_the_request_field_in_the_ai_pane_and_not_in_the_terminal():
    page = html()
    row = part_of(page, '<div class="pilot-chat-input cp-ai-ask-row">', "</section>")
    assert row.index('id="ai-ask"') < row.index('id="ai-voice"') < row.index('id="ai-start"')  # 入力欄の枠の中（REQ-86）：マイクと送信が入力欄の後ろに、この順で並ぶ
    frame = part_of(row, '<div class="pilot-chat-input-buttons">', "</div>\n        </div>")
    assert 'id="ai-voice"' in frame and 'id="ai-start"' in frame  # 2つとも、枠の中の右下のボタンの塊に入っている
    assert re.search(r'<button id="ai-voice"[^>]*type="button"[^>]*hidden[^>]*disabled', row)  # 使えるとわかるまで出さない・押せない
    assert 'aria-label="音声入力"' in row and "Ctrl＋Shift＋Space" in row
    terminal = part_of(page, '<main id="terminal"', "</main>")
    assert "voice" not in terminal  # 端末には付けない
    assert page.count('id="ai-voice"') == 1


def test_the_status_row_has_the_dot_the_meter_the_seconds_and_the_small_undo_button():
    page = html()
    status = part_of(page, '<div id="ai-voice-status"', "</section>")
    for part in ("ai-voice-dot", "ai-voice-meter", "ai-voice-meter-bar", "ai-voice-seconds", "ai-voice-text"):
        assert f'id="{part}"' in status, part
    assert re.search(r'<button id="ai-voice-undo"[^>]*hidden[^>]*>補正前に戻す</button>', status)
    assert 'role="status"' in status


def test_the_settings_voice_tab_has_the_four_items_the_status_line_and_the_engine_note():
    """REQ-81 件20：音声入力は AI タブから外し、「音声入力」のタブに移した。"""
    ai = part_of(html(), '<section id="settings-panel-ai"', "</section>")
    assert "音声入力" not in ai and 'id="voice-enabled"' not in ai
    voice = part_of(html(), '<section id="settings-panel-voice"', "</section>")
    assert 'id="voice-enabled"' in voice and 'id="voice-llm-correct"' in voice and 'id="voice-button-mode"' in voice and 'id="voice-cli"' in voice
    assert re.search(r'<option value="toggle">クリックで開始・停止</option>', voice) and re.search(r'<option value="hold">押している間だけ録音</option>', voice)
    assert 'id="voice-status"' in voice and 'id="voice-save"' not in html() and 'id="voice-choose-cli"' in voice
    assert "エンジンとマイクは PartsPilot のウィンドウで選択します" in voice
    assert "自動送信はしません" in voice
    assert "機器のフォルダが許可している場合だけ" in voice  # LLM へ送る注意の文（REQ-88 件40：チェックの名前は短くし、説明を下の段落に移した）
    assert "AI アシスタントの欄で選んだ LLM プロファイル" in voice and "AI パネル" not in voice
    assert 'data-settings-save' not in voice  # 保存は下の［保存］の1つ（REQ-81 件23）


def test_the_javascript_has_no_forbidden_form_and_puts_text_in_through_values_and_textcontent_only():
    block = voice_block()
    assert violations(block) == []
    assert "innerHTML" not in block and "insertAdjacentHTML" not in block and "outerHTML" not in block
    assert "textContent" in block and ".value" in block


def test_the_voice_block_never_starts_an_ai_task_or_sends_to_the_terminal():
    block = voice_block()
    for forbidden in ("ai_start", "send_input", "input_action", "paste(", "command_send", "ai_answer", "startAi", "scheduleFlush"):
        assert forbidden not in block, forbidden
    assert not re.search(r"\.click\(\)", block)  # 「始める」を作ったクリックで押さない


def test_the_shortcut_is_ctrl_shift_space_and_nothing_acts_on_keys_from_inside_the_terminal():
    block = voice_block()
    assert "event.ctrlKey === true && event.shiftKey === true" in block and "event.code === 'Space'" in block
    assert block.count("fromTerminal(event)") >= 1 and "closest('#terminal')" in block
    assert "event.key === 'Escape'" in block and "preventDefault" in block


def test_the_mic_button_is_disabled_while_the_ai_task_runs_and_the_start_button_while_recording():
    source = js_source()
    assert "const canStart = voice.state === 'idle' && !ai.running && !ai.busy && problem === '';" in source
    assert "(voiceActive() && voice.gen === tab.gen)" in source


def test_the_voice_events_are_routed_and_the_state_event_is_handled_before_the_tab_lookup():
    source = js_source()
    receive = source[source.index("const receive = event => {"):]
    assert receive.index("event.type === 'voice_state'") < receive.index("const tab = tabByGen.get(event.gen);")
    for name in ("voice_level", "voice_text", "voice_corrected", "voice_failed", "voice_notice"):
        assert f"case '{name}':" in receive, name


def test_the_styles_exist_for_the_button_the_recording_mark_the_meter_and_the_error_line():
    css = (STATIC / "app.css").read_text("utf-8")
    for selector in (".cp-ai-ask-row", ".cp-ai-voice", ".cp-ai-voice--recording", ".cp-ai-voice-status", ".cp-ai-voice-dot", ".cp-ai-voice-meter",
                     ".cp-ai-voice-meter-bar", ".cp-ai-voice-status--error", ".cp-ai-voice-undo"):
        assert selector in css, selector
    assert re.search(r"\.cp-ai-voice\[hidden\][^{]*\{\s*display:\s*none", css)  # hidden が効く
    assert "var(--pilot-color-danger)" in css[css.index(".cp-ai-voice--recording"):][:200]  # 録音中は赤い印
