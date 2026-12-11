"""画面のバグ調査（2026-12-09）で直した所が、元に戻っていないかを、自分の JavaScript と HTML の文字で確かめる。"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
STATIC = ROOT / "src" / "commandpilot" / "gui" / "static"
JS = (STATIC / "terminal.js").read_text(encoding="utf-8")
HTML = (STATIC / "index.html").read_text(encoding="utf-8")


def block(start: str, length: int = 2500) -> str:
    """start の文字から始まる、length 文字ぶんの JavaScript。"""
    index = JS.index(start)
    return JS[index:index + length]


def test_guard_helper_resets_in_finally() -> None:
    """二度押しの守り：処理の間は同じ処理を無視し、終わったら（例外でも）finally で戻す。"""
    helper = block("const guarded = (key, handler, button = null)", 600)
    assert "busyKeys.has(name)" in helper
    assert "finally" in helper and "busyKeys.delete(name)" in helper


def test_double_click_guards_applied() -> None:
    """二度押しで2回送られていたボタン：守りを通す。"""
    for key in ("'port-change'", "'log-switch'", "'cred-add'", "'folder-save'", "'name'", "'device-folder'", "'device-save'",
                "'storage-import'", "'storage-switch'", "'commands-prepare'", "'command-send'", "'command-save'"):
        assert f"guarded({key}" in JS, key
    assert "guarded(tab => `ai-previous:${tab.token}`" in JS
    assert "guarded(item => `ai-record:${item.task_id}`" in JS
    assert "guarded(`edit:${edit.place}:${edit.setting}`" in JS


def test_log_rename_resumes_when_cancelled() -> None:
    """名前を変えるために自分で止めたログは、やめた・切り替えられなかったら再開する。"""
    close = block("const closeLogSwitch = () => {", 300)
    assert "resumeLogIfOurs(held)" in close
    rename = block("const renameLog = async (tab, name) => {", 900)
    assert "resumeLogIfOurs(held)" in rename
    menu = block("$('log-menu-rename').addEventListener('click'", 700)
    assert "if (!(await openLogSwitch(tab, held))) resumeLogIfOurs(held);" in menu


def test_import_preview_drops_stale_answers() -> None:
    """取り込みの確認：頼みごとの通し番号で、古い答え（欄を変える前の札）を捨てる。"""
    preview = block("const importPreview = async () => {", 900)
    assert "now.previewSeq !== seq" in preview
    drop = block("const dropImportPreview = () => {", 600)
    assert "now.previewSeq = (now.previewSeq || 0) + 1" in drop


def test_app_ai_busy_before_first_await() -> None:
    """接続していないタブの依頼：最初の待ちの前に busy を立てる。選択肢の読み込みは、進行中の約束を使い回す。"""
    start = block("const startAppAi = async tab => {", 500)
    assert start.index("ai.busy = true") < start.index("await refreshAppOptions(tab)")
    refresh = block("const refreshAppOptions = tab => {", 400)
    assert "if (tab.appOptionsLoading) return tab.appOptionsLoading;" in refresh


def test_device_keys_move_only_to_shown_devices() -> None:
    """機器一覧の ↑↓ は見えている機器だけ。Shift の起点が一覧に無いときは範囲にしない。"""
    keys = block("deviceTree.addEventListener('keydown'", 600)
    assert "deviceButtons().filter(deviceShown)" in keys
    focus = block("const focusDevice = (button, extend) => {", 600)
    assert "all.includes(lastClickedDevice)" in focus


def test_turns_compare_array_identity() -> None:
    """前の会話の吹き出し：件数だけでなく、並びそのものが同じかで決める。"""
    turns = block("const renderAiTurns = tab => {", 600)
    assert "turnsShown.turns === ai.turns" in turns


def test_load_commands_checks_tab_after_wait() -> None:
    """登録コマンドの一覧：待ちの後に、開いたタブが変わっていないかを見る。呼び出しは callApi を通す。"""
    load = block("const loadCommands = async () => {", 700)
    assert "cmdTab !== tab" in load and "seq !== cmdLoadSeq" in load
    assert "callApi(() => api().commands_available(gen)" in load
    for call in ("api().command_prepare(", "api().command_send(", "api().commands_save(", "api().commands_remove("):
        assert f"callApi(() => {call}" in JS, call
    assert "if (!cmdConfirmDialog.open) cmdConfirmDialog.showModal();" in JS


def test_answer_protect_always_settles() -> None:
    """確認の窓の答え：例外でも settle に届く。置き換えられた確認も解く。"""
    answer = block("const answerProtect = async apply => {", 1200)
    assert "finally" in answer and "now.settle(outcome)" in answer
    assert "if (protectNow !== null) protectNow.settle('cancelled');" in JS


def test_folder_toggle_skips_programmatic_open() -> None:
    """機器一覧のフォルダ：作ったときに開いた知らせでは、全体を描き直さない。"""
    folder = block("const makeFolder = (folder, prefix = '') => {", 900)
    assert "if (details.open === openShown) return;" in folder


def test_disconnect_does_not_close_new_connection() -> None:
    """切断の答えを待つ間に同じタブで接続を始めたら、タブを閉じない。"""
    disconnect = block("const disconnectCurrent = async () => {", 1500)
    assert "if (isLocked(tab)) return;" in disconnect


def test_input_keeps_generation() -> None:
    """貼り付け・打鍵は、入れたときの接続の番号で送り、変わっていたら捨てる。切れたら打鍵のためを空にする。"""
    assert "if (text && tab.connected && tab.gen === gen) await api().send_input(gen, text);" in JS
    paste = block("const startPaste = (tab, text) => {", 500)
    assert "if (!tab.connected || tab.gen !== gen) return;" in paste
    settle = block("const settleTab = tab => {", 300)
    assert "tab.inputBuffer = '';" in settle


def test_new_conversation_rechecks_after_wait() -> None:
    """［新しい会話］：待ちの後に、依頼が始まっていないか・つなぎ直していないかを見直す。"""
    reset = block("$('ai-new-conversation').addEventListener('click'", 1000)
    assert "ai.running || ai.busy) return;" in reset and "tab.gen !== gen" in reset


def test_ask_box_reused_for_same_question() -> None:
    """承認などの問いの窓：中身が同じあいだは作り直さない。"""
    assert "a.askView.key === askViewKey(a)" in JS
    assert "a.askView = { key: askViewKey(a), box, buttons: answerButtons };" in JS


def test_voice_respects_app_only_and_advances_insert() -> None:
    """音声入力：接続していないタブではマイクを出さず、近道でも始めない。続けて届いた文字は後ろに足す。"""
    render = block("const renderVoice = (tab, problem) => {", 600)
    assert "if (appOnly) voiceButton.hidden = true;" in render and "if (appOnly) voiceButton.disabled = true;" in render
    start = block("const voiceStart = async tab => {", 500)
    assert "aiAppOnly(tab)" in start
    text = block("const voiceText = (tab, event) => {", 700)
    assert "voice.insertAt = at + event.text.length;" in text


def test_misc_small_fixes() -> None:
    """そのほかの小さな直し。"""
    assert "Object.hasOwn(PROMPT_COLORS, display.prompt_color)" in JS
    assert "if (tab.closed || tab.pane.hidden) return;" in JS   # 閉じたタブの端末の大きさを合わせない
    assert "aiSplitter.setPointerCapture(event.pointerId)" in JS
    assert "callApi(() => api().config_import_cancel());   // 失敗しても" in JS
    assert "remover(attachGen(tab), item.key)" in JS
    assert "oses.every((name, index) => select.options[index].value === name)" in JS
    assert "tab.ai.previousAgain = false;   // 読めなかった" in JS
    window_title = block("const setWindowTitle = async () => {", 600)
    assert "titleAgain" in window_title


def test_osc8_links_open_nothing() -> None:
    """機器の出力の OSC 8 のリンクは、押しても何も開かない（xterm.js の既定の confirm と window.open を使わせない）。"""
    terminal = block("const terminal = new Terminal({", 700)
    assert re.search(r"linkHandler:\s*\{\s*activate:\s*\(\)\s*=>\s*\{\s*\}", terminal)


def test_csp_comment_names_the_applied_form() -> None:
    """CSP の説明：いま当てている形（'unsafe-inline' つき）と、'unsafe-eval' を外さない理由を書いておく。"""
    comment = HTML[HTML.index("<!--"):HTML.index("-->")]
    assert "いま当てているのは、下の meta の形" in comment
    assert "evaluate_js" in comment and "'unsafe-eval'" in comment
