"""REQ-45：画面の「AI に頼む欄」の静的な決まり（HTML・JavaScript・CSS を読んで確かめる。窓は開かない）。

置き場所（機器一覧｜端末｜境目｜AI の欄）・最初は畳んでいる・既定の幅 360px・承認のボタンに autofocus も focus() も使わない・人が押したときだけ答える・
公開する口 71 と、画面が8つの新しい口を呼んでいること・窓の数 19。
"""

from __future__ import annotations

import re
from pathlib import Path

from commandpilot.gui.bridge import PUBLIC_NAMES
from tests.gui.test_static import STATIC, strip_js_comments

AI_NAMES = ("ai_options", "ai_start", "ai_stop", "ai_manual", "ai_answer", "ai_unfinished", "ai_record_close", "ai_report_export")


def html() -> str:
    return (STATIC / "index.html").read_text("utf-8")


def html_code() -> str:
    """コメントを除いた HTML。"""
    return re.sub(r"<!--.*?-->", "", html(), flags=re.DOTALL)


def js() -> str:
    return strip_js_comments((STATIC / "terminal.js").read_text("utf-8"))


def pane_code() -> str:
    """AI の欄の部分の JavaScript（コメントを除く）。"""
    raw = (STATIC / "terminal.js").read_text("utf-8")
    start = raw.index("// ---------------------------------------------------------------- AI に頼む欄")
    end = raw.index("// ---------------------------------------------------------------- Python→画面")
    return strip_js_comments(raw[start:end])


def ask_area_code() -> str:
    raw = (STATIC / "terminal.js").read_text("utf-8")
    return strip_js_comments(raw[raw.index("// ---- 承認・質問"):raw.index("// ---- 報告")])


def function_body(source: str, header: str) -> str:
    """``const <header> = ... => {`` から、同じ深さの閉じ括弧までの本文。"""
    start = source.index(header)
    depth = 0
    for index in range(source.index("{", start), len(source)):
        if source[index] == "{":
            depth += 1
        elif source[index] == "}":
            depth -= 1
            if depth == 0:
                return source[start:index + 1]
    raise AssertionError(header)


def test_there_are_71_public_names_and_the_javascript_calls_each_new_one():
    assert len(PUBLIC_NAMES) == 137 and len(set(PUBLIC_NAMES)) == 137
    source = js()
    for name in AI_NAMES:
        assert name in PUBLIC_NAMES
        assert re.search(rf"\bapi\(\)\.{name}\(", source), name


def test_the_page_has_19_windows_and_the_recovery_window_with_its_two_buttons_only():
    page = html()
    assert len(re.findall(r"<dialog\b", page)) == 26  # REQ-86 で詳しいレポートの窓（ai-report-dialog）が1つ増えた  # REQ-84 でコマンドの分類ルールの窓（rules-dialog）が1つ増えた  # REQ-82 でポートを変えて再接続の画面（port-change-dialog）が1つ増えた  # 2026-11-21：REQ-57 で LLM のプロファイルの確かめの窓（llm-confirm-dialog）が1つ増えた。以前の注記：2026-11-20：資格情報・登録コマンドの一覧の直しを設定の窓のタブへ移し、2つ減った  # REQ-78 で機器一覧を取り込む窓（import-dialog）が1つ増えた  # REQ-81 で設定を閉じるときの知らせの窓（settings-unsaved-dialog）と、プロファイルの新規作成の窓（llm-new-dialog）が2つ増えた  # REQ-90 で更新の確認の画面（update-confirm-dialog）が1つ増えた
    dialog = page[page.index('<dialog id="ai-recovery-dialog"'):page.index("</dialog>", page.index('<dialog id="ai-recovery-dialog"'))]
    for element_id in ("ai-recovery-title", "ai-recovery-list", "ai-recovery-message", "ai-recovery-close"):
        assert f'id="{element_id}"' in dialog
    assert dialog.count("<button") == 1  # 窓にあるのは「閉じる」だけ。「記録を閉じる」「新しい調査を開始」は、記録ごとの部品（JavaScript）に出す
    source = js()
    assert source.count("'記録を閉じる'") == 1 and source.count("'新しい調査を開始'") == 1


def test_the_pane_sits_to_the_right_of_the_terminal_after_a_splitter_and_starts_closed():
    page = html()
    order = [page.index(f'id="{name}"') for name in ("devices-pane", "devices-splitter", "terminal", "ai-splitter", "ai-pane")]
    assert order == sorted(order)  # 機器一覧｜端末｜境目｜AI の欄
    assert re.search(r'<aside id="ai-pane"[^>]*\shidden', page) and re.search(r'id="ai-splitter"[^>]*\shidden', page)
    assert 'id="ai-toggle"' in page and 'id="ai-edge"' in page and 'aria-expanded="false"' in page[page.index('id="ai-toggle"'):page.index('id="ai-toggle"') + 300]
    assert "const AI_DEFAULT_WIDTH = 360;" in js() and "let aiOpen = false;" in js()
    css = (STATIC / "app.css").read_text("utf-8")
    assert re.search(r"\.cp-ai\s*\{[^}]*width:\s*360px", css)


def test_the_five_parts_of_the_pane_are_there_in_order():
    page = html()
    pane = page[page.index('<aside id="ai-pane"'):page.index("</aside>", page.index('<aside id="ai-pane"'))]
    # REQ-86（ADR-0042 決定2）：チャットの並び。上から会話の欄（進み具合・答え・承認と質問）、いちばん下に入力の所（状況の行・ボタン・入力欄）
    order = [pane.index(f'id="{name}"') for name in ("ai-chat", "ai-progress", "ai-answer", "ai-asks", "ai-request", "ai-state", "ai-ask")]
    assert order == sorted(order)
    assert pane.rstrip().endswith("</section>") and pane.rindex('<section id="ai-request"') > pane.rindex('id="ai-asks"')  # 入力の所が欄のいちばん最後
    for element_id in ("ai-ask", "ai-profile", "ai-start", "ai-stop", "ai-manual", "ai-resume", "ai-report-open", "ai-answer-copy", "ai-steps", "ai-ask-box"):
        assert f'id="{element_id}"' in pane
    assert "中止" in pane and "手動で操作" in pane and "AI に戻す" in pane and "詳しいレポート" in pane and "コピー" in pane
    assert "手動操作に切り替える" not in pane and "調査を開始" not in pane  # ボタンの名前は［手動で操作］・［送信］に変わった
    assert 'id="ai-report-copy"' not in pane and 'id="ai-report-export"' not in pane  # ［コピー］［テキストファイルに保存］は詳しいレポートの窓に移った


def test_no_autofocus_anywhere_and_the_approval_buttons_are_never_focused():
    assert "autofocus" not in html_code().lower()
    source = js()
    assert not re.search(r"autofocus", source, re.IGNORECASE)
    ask_area = ask_area_code()  # 承認・質問の部品を作る・答えるところ
    assert ".focus(" not in ask_area and "autofocus" not in ask_area.lower()  # 問いの部品を作るところで、フォーカスを動かさない
    assert "setAttribute('autofocus'" not in source
    # 欄の中で focus() を呼ぶのは、報告の［端末に入れる］を押したあとの端末（REQ-83。入力の行に移すだけで Enter は送らない）と、「新しく頼む」のあとの依頼の入力欄だけ
    assert re.findall(r"([\w$()'-]+)\.focus\(", pane_code()) == ["terminal", "$('ai-ask')"]


def test_an_answer_is_sent_only_for_a_trusted_click_with_the_question_id_and_the_hash():
    body = function_body(js(), "const renderAiAsk = tab =>")
    assert "event.isTrusted !== true" in body and body.index("event.isTrusted !== true") < body.index("answerAi(tab, a, choice.value)")
    answer = function_body(js(), "const answerAi = async")
    # REQ-96：答えの宛先は、問いの知らせに付いてきた番号（接続しているタブでは tab.gen と同じ。接続していないタブでは欄の番号）
    assert "const askGen = typeof ask.gen === 'number' ? ask.gen : tab.gen;" in answer
    # REQ-97：照合値は aiAnswerBinding が決める（承認は binding_hash。LLM に送る内容の確認は［送る］のときだけ binding。ほかは付けない）
    assert "api().ai_answer(askGen, ask.id, value, aiAnswerBinding(ask, value))" in answer
    binding = function_body(js(), "const aiAnswerBinding = (ask, value) =>")
    assert "if (ask.kind === 'approval') return ask.binding_hash;" in binding
    assert "if (ask.kind === 'register_send' && value === ask.send_value && typeof ask.binding === 'string') return ask.binding;" in binding
    assert binding.count("return ") == 3 and "return null;" in binding  # 照合値を返すのは、承認と［送る］だけ。そのほかは null
    assert "ask.stale" in answer and "'changed'" in answer  # 中身が変わったら、その画面は使えなくして、出し直しを待つ
    # keydown・keypress では答えない（承認の口は click だけ）
    assert not re.search(r"addEventListener\('key(down|press|up)'", body) and not re.search(r"addEventListener\('key(down|press|up)'", answer)


def test_nothing_in_the_screen_code_can_answer_from_outside_a_click():
    source = js()
    assert source.count("api().ai_answer(") == 1  # 答えを送るのは1か所だけ
    assert "ai_answer" not in source.replace("api().ai_answer(", "").replace("tab.gen, ask.id", "")
    # 知らせ（ai_ask）を受けても、答えは作らない
    receive = function_body(source, "const receiveAi = (tab, event, ai = tab.ai) =>")
    assert "ai_answer" not in receive and "answerAi" not in receive


def test_the_ai_texts_go_in_through_textcontent_only():
    pane_part = pane_code()
    for forbidden in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function"):
        assert forbidden not in pane_part
    assert "textContent" in pane_part


def test_the_terminal_frame_shows_ai_typing_from_the_ai_turn_of_the_title_notice_and_keeps_the_lowered_frame():
    page = html()
    assert 'id="ai-typing-badge"' in page and "AI がコマンドを実行中" in page
    source = js()
    assert "tab.aiTurn = event.ai_turn === true;" in source and "typingBadge.hidden = tab.aiTurn !== true;" in source
    assert "cp-terminal--lowered" in source and "loweredBanner.hidden" in source  # 承認必須を無効にした帯と枠は、今ある仕組みのまま
    css = (STATIC / "app.css").read_text("utf-8")
    assert ".cp-ai-typing" in css and ".cp-terminal--lowered.cp-terminal--ai-turn" in css  # 赤い枠が優先


def test_the_screen_remembers_the_received_character_numbers_for_the_log_position_jump():
    source = js()
    assert "recordLogMark(tab, event.end)" in source and "registerMarker(0)" in source and "scrollToLine(" in source
    assert "端末ログ：" in source  # 表示から消えていれば、端末ログのファイル名と位置を出す


def test_the_width_is_kept_only_while_the_app_runs_and_is_not_saved():
    source = js()
    for name in ("showAiWidth", "clampAi"):
        assert name in source
    assert "comfort_extra_save({ ai" not in source and "ai_pane_width" not in source and "aiWidth" in source
    assert "ai_pane_width" not in (Path(__file__).resolve().parents[2] / "src" / "commandpilot" / "settings" / "config.py").read_text("utf-8")


def test_the_marks_are_on_the_tab_the_toggle_and_the_edge():
    page = html()
    for element_id in ("ai-toggle-mark", "ai-edge-mark"):
        assert f'id="{element_id}"' in page
    source = js()
    assert "cp-tab--ai-attention" in source and "cp-ai-edge--attention" in source
    css = (STATIC / "app.css").read_text("utf-8")
    assert ".cp-tab--ai-attention" in css and ".cp-ai-edge--attention" in css and ".cp-ai-mark" in css
