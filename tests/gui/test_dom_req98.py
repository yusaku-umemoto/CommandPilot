"""REQ-98（ADR-0046）の画面の動きを、窓を開かずに確かめる。本物の terminal.js・index.html を node の簡易の DOM（tests/gui/dom_harness.js）で動かす。
偽の api・偽の画面の知らせだけで動かし、機器にも LLM にもつながない。

確かめること：確かめの表（edit_table）の 1 秒・人が実際に押したときだけ・文字が HTML にならない・チェックを外すと select・0 件は押せない・フォルダの候補は1つだけ・移す先の選び直しで dest・
戻すカードの変更の行・変更したことの知らせの［元に戻す］は1回だけ・保護された設定の確認の窓にフォルダの設定の行。

見張りの確かめ：どれかを壊した terminal.js では、シナリオの確かめで落ちる（文字を HTML として入れる形に壊したときは、画面の部品が断って落ちる）。
"""

from __future__ import annotations

from pathlib import Path

from tests.gui.test_dom_behavior import STATIC, assert_scenario_check_fails, run_node, run_scenario

NAME = "ai_edit_req98"
SOURCE = (STATIC / "terminal.js").read_text("utf-8")


def test_the_edit_table_the_undo_card_the_changed_notice_and_the_folder_settings_window_behave_as_decided():
    result = run_scenario(NAME)
    for key in ("tableBasics", "zeroDisabled", "problemBlocks", "exclusive", "undoLines", "changedUndoOnce", "protectFolderSettings"):
        assert result[key] is True, key
    assert result["runAnswer"] == [70, "e1", {"action": "run", "rows": [0, 1, 2], "dest": None}, None]
    assert result["selectOnUncheck"] == [70, "e3", {"action": "select", "rows": [0, 2], "dest": None}, None]  # 外した行（1）は入らない
    assert result["destSelect"] == [70, "e6", {"action": "select", "rows": [0, 1, 2], "dest": 1}, None]


# ---- 表の守り

def test_letting_the_table_be_answered_within_one_second_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "const registerLocked = a => a.stale === true || a.sending === true || aiDelayLeft(a) > 0;",
                                "const registerLocked = a => a.stale === true || a.sending === true;")


def test_accepting_the_table_check_boxes_from_a_made_event_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "if (event.isTrusted !== true || registerLocked(a) || a.selectable[index] !== true) {",
                                "if (registerLocked(a) || a.selectable[index] !== true) {")


def test_accepting_the_destination_select_from_a_made_event_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "if (event.isTrusted !== true || registerLocked(a)) {\n          select.value = a.dest === null ? '' : String(a.dest);",
                                "if (registerLocked(a)) {\n          select.value = a.dest === null ? '' : String(a.dest);")


def test_accepting_the_run_button_from_a_made_click_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "if (event.isTrusted !== true || button.disabled) return;   // 人が実際に押したときだけ", "if (button.disabled) return;")


def test_letting_the_run_button_be_pressed_with_no_row_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "a.runButton.disabled = locked || count === 0 || registerText(a.problem) !== '';",
                                "a.runButton.disabled = locked || registerText(a.problem) !== '';")


def test_letting_the_run_button_be_pressed_with_a_problem_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "a.runButton.disabled = locked || count === 0 || registerText(a.problem) !== '';",
                                "a.runButton.disabled = locked || count === 0;")


def test_letting_a_row_that_cannot_be_done_be_checked_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "box.disabled = locked || a.selectable[index] !== true;", "box.disabled = locked;")


def test_putting_the_unchecked_rows_in_the_run_answer_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "      if (on) chosen.push(rows[index].index);\n    });\n    return chosen;", "      chosen.push(rows[index].index);\n    });\n    return chosen;")


def test_not_sending_the_select_when_a_check_box_changes_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "        editTableRefresh(a);\n        sendSelect();", "        editTableRefresh(a);")


def test_leaving_out_the_destination_from_the_answer_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "await answerAi(tab, a, { action: 'select', rows: editChosenRows(a, rows), dest: a.dest });",
                                "await answerAi(tab, a, { action: 'select', rows: editChosenRows(a, rows), dest: null });")


def test_letting_two_folder_candidates_be_checked_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "if (exclusive) a.checked = a.checked.map((_on, other) => other === index && box.checked);\n        else a.checked[index] = box.checked;",
                                "a.checked[index] = box.checked;")


def test_starting_with_the_candidates_checked_by_the_screen_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "a.checked = rows.map(row => row.checked === true && row.selectable !== false);", "a.checked = rows.map(() => true);")


def test_hiding_the_delete_the_whole_folder_warning_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "if (a.whole_delete === true) card.append(", "if (false) card.append(")


def test_hiding_the_changes_in_the_undo_card_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "if (changes.length > 0) card.append(registerSection(", "if (false) card.append(registerSection(")


# ---- 文字は HTML にならない

def test_putting_the_row_title_in_the_table_in_as_html_is_noticed(tmp_path: Path):
    old = "head.append(box, aiEl('span', 'cp-ai-edit-title', registerText(row.title)));"
    assert old in SOURCE
    broken = tmp_path / "terminal-broken-html-title.js"
    broken.write_text(SOURCE.replace(old, "{ const title = aiEl('span', 'cp-ai-edit-title'); title.innerHTML = registerText(row.title); head.append(box, title); }"), encoding="utf-8")
    done = run_node(NAME, broken)
    assert done.returncode != 0 and "innerHTML は使わない" in done.stderr


def test_putting_the_changed_lines_in_the_table_in_as_html_is_noticed(tmp_path: Path):
    old = "    return aiEl('p', 'cp-ai-edit-line', `${registerText(item.label)}：${text}`);"
    assert old in SOURCE
    broken = tmp_path / "terminal-broken-html-line.js"
    broken.write_text(SOURCE.replace(old, "    { const html = aiEl('p', 'cp-ai-edit-line'); html.innerHTML = `${before}${after}`; }\n" + old),
                      encoding="utf-8")
    done = run_node(NAME, broken)
    assert done.returncode != 0 and "innerHTML は使わない" in done.stderr


# ---- 変更したことの知らせ・保護された設定の確認

def test_letting_the_changed_notice_undo_button_be_pressed_twice_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "if (event.isTrusted !== true || entry.used === true) return;", "if (event.isTrusted !== true) return;")


def test_calling_the_undo_door_from_a_made_click_on_the_changed_notice_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "if (event.isTrusted !== true || entry.used === true) return;", "if (entry.used === true) return;")


def test_dropping_the_changed_notice_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "      case 'ai_app_changed':   // 機器・フォルダを編集・複製・移動・削除した（REQ-98）：行った変更・変わった所・［元に戻す］（同じ部品）\n", "")


def test_leaving_the_changed_lines_out_of_the_notice_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "for (const line of entry.lines) box.append(", "for (const line of []) box.append(")


def test_leaving_the_folder_settings_out_of_the_protect_window_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "...(Array.isArray(result.folder_settings) ? result.folder_settings : []).map(", "...[].map(")


# ---- 静的な確かめ

def test_the_edit_table_code_never_uses_innerhtml_eval_or_focus():
    start = SOURCE.index("const editRowLines = row =>")
    end = SOURCE.index("const registerCard = (tab, a) =>", start)
    code = SOURCE[start:end]
    for forbidden in ("innerHTML", "outerHTML", "insertAdjacentHTML", "eval(", "new Function", ".focus(", "autofocus", "ai_answer", "binding_hash"):
        assert forbidden not in code, forbidden
    assert "edit_table" not in SOURCE[SOURCE.index("const aiAnswerBinding = (ask, value) =>") : SOURCE.index("const answerAi = async")]  # 照合値は付けない


def test_an_older_change_notice_cannot_undo_after_a_newer_change():
    assert run_scenario("ai_edit_req98")["supersededUndo"] is True
