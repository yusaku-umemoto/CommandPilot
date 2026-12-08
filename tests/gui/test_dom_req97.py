"""REQ-97（ADR-0047）の画面の動きを、窓を開かずに確かめる。本物の terminal.js・index.html を node の簡易の DOM（tests/gui/dom_harness.js）で動かす。
偽の api・偽の画面の知らせだけで動かし、機器にも LLM にもつながない。

確かめること：接続していないタブで資料を添えられる（欄の番号で預ける・範囲の指定は出さない）／送るときは確認の窓を開かず ai_app_start／attachments_cleared で添付が空になる／
吹き出しには送った文（REQ-105。見張りの確かめは test_dom_req105.py）／3つのカード（LLM に送る内容の確認・読んだ表の確認・元に戻す確認）の 1 秒・人が押したときだけ・照合値（［送る］だけ）・答えの形／
表：0台は押せない・外した行は答えに入らない・注意の行は初めチェックなし・直す・機種・直せる回数が0／登録したことの知らせと［元に戻す］（二度押し不可）／
保護された設定の確認は今の窓／接続中のタブの decide_first と reopen_confirm。

見張りの確かめ：どれかを壊した terminal.js では、シナリオの確かめで落ちる（文字を HTML として入れる形に壊したときは、画面の部品が断って落ちる）。
"""

from __future__ import annotations

from pathlib import Path

from tests.gui.test_dom_behavior import STATIC, assert_scenario_check_fails, run_node, run_scenario

NAME = "ai_register_req97"
SOURCE = (STATIC / "terminal.js").read_text("utf-8")


def test_the_register_cards_the_attachment_on_the_unconnected_tab_and_the_decide_first_branches_behave_as_decided():
    result = run_scenario(NAME)
    for key in ("attachedOnPane", "removed", "startedWithoutConfirm", "pasted", "registerSend", "tableRevise", "tablePlatform", "tableNoRevisions", "undoConfirm",
                "undoOnce", "protectedConfirm", "afterNext", "decideFirst", "reopened"):
        assert result[key] is True, key
    assert result["tableRegister"] == [60, "t1", {"action": "register", "rows": [2, 3]}, None]  # 外した行（1）は入らない・照合値は付けない


# ---- 接続していないタブの添付と送り方

def test_not_calling_the_attach_door_with_the_pane_number_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "api().ai_attach_file(attachGen(tab), checked.name, data)", "api().ai_attach_file(tab.gen, checked.name, data)")


def test_not_removing_with_the_pane_number_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "api().ai_attach_remove(attachGen(tab), item.id)", "api().ai_attach_remove(tab.gen, item.id)")


def test_showing_the_range_button_on_the_unconnected_tab_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "if (!aiAppOnly(tab) && (item.kind === 'pdf'", "if (true && (item.kind === 'pdf'")


def test_opening_the_confirm_window_on_the_unconnected_tab_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "if (aiAppOnly(tab)) {   // 接続していないタブ（REQ-97）：資料を添えていても", "if (false) {   // 接続していないタブ（REQ-97）：資料を添えていても")


def test_keeping_the_attachments_after_they_were_taken_over_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "if (result.attachments_cleared === true) ai.attachments = [];", "")


# ---- 3つのカードの守り

def test_sending_the_binding_with_the_cancel_answer_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "if (ask.kind === 'register_send' && value === ask.send_value && typeof ask.binding === 'string') return ask.binding;",
                                "if (ask.kind === 'register_send' && typeof ask.binding === 'string') return ask.binding;")


def test_not_sending_the_binding_with_the_send_answer_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "if (ask.kind === 'register_send' && value === ask.send_value && typeof ask.binding === 'string') return ask.binding;", "")


def test_letting_the_cards_be_answered_within_one_second_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "const registerLocked = a => a.stale === true || a.sending === true || aiDelayLeft(a) > 0;",
                                "const registerLocked = a => a.stale === true || a.sending === true;")


def test_accepting_the_buttons_from_a_made_click_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "if (event.isTrusted !== true || button.disabled) return;   // 人が実際に押したときだけ", "if (button.disabled) return;")


def test_accepting_the_check_boxes_from_a_made_event_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "if (event.isTrusted !== true || registerLocked(a)) {\n          box.checked = a.checked[index];",
                                "if (registerLocked(a)) {\n          box.checked = a.checked[index];")


def test_accepting_the_platform_select_from_a_made_event_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "if (event.isTrusted !== true || registerLocked(a)) {\n              select.value = chosen;",
                                "if (registerLocked(a)) {\n              select.value = chosen;")


def test_accepting_the_revise_text_from_a_made_event_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "if (event.isTrusted !== true) {\n        input.value = a.reviseText;", "if (false) {\n        input.value = a.reviseText;")


def test_starting_with_the_flagged_row_checked_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "a.checked = rows.map(row => row.checked === true && row.flagged !== true);", "a.checked = rows.map(row => row.checked === true);")


def test_letting_the_register_button_be_pressed_with_no_row_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "a.registerButton.disabled = locked || count === 0;", "a.registerButton.disabled = locked;")


def test_putting_the_unchecked_rows_in_the_answer_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "if (on) chosen.push(rows[index].index);", "chosen.push(rows[index].index);")


def test_letting_the_text_be_revised_with_no_revisions_left_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "a.reviseButton.disabled = locked || left === 0 || a.reviseText.trim() === '';", "a.reviseButton.disabled = locked || a.reviseText.trim() === '';")


def test_letting_an_empty_text_be_revised_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "a.reviseButton.disabled = locked || left === 0 || a.reviseText.trim() === '';", "a.reviseButton.disabled = locked || left === 0;")


def test_putting_the_model_text_in_as_html_is_noticed(tmp_path: Path):
    """LLM に送る文を HTML として入れる形に壊すと、画面の部品（harness）が innerHTML を断って、シナリオが落ちる。"""
    old = "aiEl('pre', 'cp-ai-register-text', registerText(a.text))"
    assert old in SOURCE
    broken = tmp_path / "terminal-broken-html.js"
    broken.write_text(SOURCE.replace(old, "(() => { const pre = aiEl('pre', 'cp-ai-register-text'); pre.innerHTML = registerText(a.text); return pre; })()"), encoding="utf-8")
    done = run_node(NAME, broken)
    assert done.returncode != 0 and "innerHTML は使わない" in done.stderr


def test_putting_the_machine_names_in_the_table_in_as_html_is_noticed(tmp_path: Path):
    old = "line.append(aiEl('td', '', registerText(text)));"
    assert old in SOURCE
    broken = tmp_path / "terminal-broken-html-table.js"
    broken.write_text(SOURCE.replace(old, "{ const cell = aiEl('td', ''); cell.innerHTML = registerText(text); line.append(cell); }"), encoding="utf-8")
    done = run_node(NAME, broken)
    assert done.returncode != 0 and "innerHTML は使わない" in done.stderr


# ---- 登録したことの知らせ・保護された設定の確認

def test_letting_the_undo_button_be_pressed_twice_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "if (event.isTrusted !== true || entry.used === true) return;", "if (event.isTrusted !== true) return;")


def test_calling_the_undo_door_from_a_made_click_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "if (event.isTrusted !== true || entry.used === true) return;", "if (entry.used === true) return;")


def test_losing_the_registered_notice_when_the_request_moves_up_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "has_report: false, registered: ai.appRegistered", "has_report: false, registered: []")


def test_not_opening_the_protected_confirm_window_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "openProtect(event.result, (text, isError) => aiSay(tab, text, isError), result => afterEdit(result));", "")


# ---- 接続中のタブ：先に決める・確認の窓の開き直し

def test_not_starting_without_the_token_when_the_decision_comes_first_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "closeAttachConfirm();\n        startAi(tab, null);\n        return;", "closeAttachConfirm();\n        return;")


def test_leaving_the_confirm_window_open_when_the_decision_comes_first_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "closeAttachConfirm();\n        startAi(tab, null);\n        return;", "startAi(tab, null);\n        return;")


def test_not_reopening_the_confirm_window_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "openAttachConfirm(tab, true, result.message || '');", "")


# ---- 静的な確かめ

def test_the_new_screen_code_never_uses_innerhtml_eval_or_focus():
    start = SOURCE.index("// ---- 機器の一覧を渡して一括登録するときの3つのカード（REQ-97")
    cards = SOURCE[start : SOURCE.index("// ---- 接続する機器のチェックの一覧のカード（REQ-96", start)]
    registered_start = SOURCE.index("const registeredCard = (tab, entry) =>")
    registered = SOURCE[registered_start : SOURCE.index("const renderAiTurns = tab =>", registered_start)]
    for text in (cards, registered):
        for forbidden in ("innerHTML", "outerHTML", "insertAdjacentHTML", "eval(", "new Function"):
            assert forbidden not in text, forbidden
    for forbidden in (".focus(", "autofocus"):
        assert forbidden not in cards and forbidden not in registered, forbidden


def test_the_confirm_window_opened_again_does_not_start_the_decision_again():
    """開き直した確認の窓が、また「先に決める」を受けて繰り返さない（壊すと、非同期の呼び出しが終わらず、シナリオが止まるので、ここでは形だけを見る。動きはシナリオが見る）。"""
    assert "if (state.reopened !== true) {" in SOURCE
    assert "attachConfirm = { tab, token: '', shownAt: null, busy: true, data: null, sending: false, reopened };" in SOURCE


def test_the_answer_goes_through_the_one_answer_function_and_never_sends_the_binding_for_other_kinds():
    assert SOURCE.count("api().ai_answer(") == 1  # 答えを送る口は1か所だけ（3つのカードも answerAi を通る）
    start = SOURCE.index("const aiAnswerBinding = (ask, value) =>")
    block = SOURCE[start : SOURCE.index("const answerAi = async", start)]
    assert "if (ask.kind === 'approval') return ask.binding_hash;" in block
    assert "if (ask.kind === 'register_send' && value === ask.send_value && typeof ask.binding === 'string') return ask.binding;" in block
    assert block.count("return ") == 3 and block.rstrip().endswith("};") and "return null;" in block  # 照合値を返すのは、承認と［送る］だけ。そのほかは付けない
    cards = SOURCE[SOURCE.index("// ---- 機器の一覧を渡して一括登録するときの3つのカード（REQ-97") : SOURCE.index("// ---- 接続する機器のチェックの一覧のカード（REQ-96")]
    assert "ai_answer" not in cards and "binding_hash" not in cards   # カードは答えを自分では送らない・承認の照合値に触れない（answerAi が付ける）
