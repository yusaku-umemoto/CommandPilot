"""AI の欄の「PartsPilot-RAG」・依頼の欄へのドラッグと貼り付け・フォルダの設定の「RAG で検索する案件」の画面の動き（REQ-75）を、窓を開かずに確かめる。
本物の terminal.js・index.html を node の簡易の DOM で動かす（tests/gui/dom_harness.js）。

見張りの確かめ：人が実際にした操作（isTrusted）の確かめ・文字だけの貼り付けを触らない確かめ・窓の外のドロップを止める確かめ・形式と大きさと名前の確かめを消した terminal.js では、
シナリオの確かめで落ちる。
"""

from __future__ import annotations

from pathlib import Path

from tests.gui.test_dom_behavior import STATIC, assert_scenario_check_fails, run_scenario

SOURCE = (STATIC / "terminal.js").read_text("utf-8")
NAME = "ai_rag"


def test_the_rag_check_the_drop_and_paste_the_search_line_and_the_folder_cases_behave_as_decided():
    result = run_scenario(NAME)
    assert result == {
        "ragOn": True, "ragOff": True, "progress": 2, "dropped": 1, "pasted": 5, "outside": True, "saved": True, "late": True, "ids": True,
    }


def test_removing_the_trusted_check_of_the_drop_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "if (event.isTrusted !== true) return;   // 人が実際に落としたときだけ（JavaScript から作ったドロップでは添えない）", "")


def test_removing_the_trusted_check_of_the_paste_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "if (event.isTrusted !== true) return;   // 人が実際に貼り付けたときだけ", "")


def test_touching_a_text_only_paste_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "if (files.length === 0) return;   // 文字だけの貼り付けは、今までどおり文字として貼る", "")


def test_pasting_the_image_that_comes_with_copied_text_as_a_file_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "if (text !== '' && files.every(", "if (false && files.every(")


def test_not_stopping_the_default_of_a_drop_outside_the_ask_box_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "if (dragHasFiles(event)) event.preventDefault();", "")


def test_not_checking_the_format_on_the_screen_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "if (!ATTACH_EXTENSIONS.includes(extension)) {", "if (false) {")


def test_not_checking_the_size_on_the_screen_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "file.size > ATTACH_MAX_BYTES", "false")


def test_not_cutting_the_name_to_its_last_part_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, ".replace(/\\\\/g, '/').split('/').pop()", ".replace(/\\\\/g, '/')")


def test_not_passing_the_check_to_the_start_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "carryActive(ai), ai.rag === true, ai.hopInSession === true, ...aiPlatformArgs(tab));", "carryActive(ai), true, ai.hopInSession === true, ...aiPlatformArgs(tab));")


def test_letting_the_check_be_pressed_without_a_case_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "$('ai-rag-use').disabled = ai.running || ai.busy || none;", "$('ai-rag-use').disabled = ai.running || ai.busy;")


def test_adding_cases_while_the_list_cannot_be_read_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(
        NAME, tmp_path, "entries.push({ key: value, row: undefined, missing: loaded });",
        "entries.push({ key: value, row: undefined, missing: true });")


def test_letting_a_case_that_cannot_be_bound_be_chosen_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(
        NAME, tmp_path, "if (blocked && !box.checked) box.disabled = true;", "if (false) box.disabled = true;")


def test_showing_the_raw_case_id_in_the_ai_note_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(
        NAME, tmp_path, "const names = ai.ragCases.map(ragNameOf);", "const names = ai.ragCases.map(value => value);")


def test_rewriting_a_saved_case_name_into_an_id_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(
        NAME, tmp_path, "&& picked.has(row.name) && saved.includes(row.name)) key = row.name;", "&& false) key = row.name;")


def test_keeping_an_old_answer_after_the_window_closed_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "if (seq !== folderRagSeq || !folderDialog.open) return;\n    applyRagCases(result);", "applyRagCases(result);")


def test_the_screen_code_for_the_drop_and_the_folder_cases_has_no_innerhtml_and_never_sends_a_path():
    start = SOURCE.index("// ---- 依頼の欄へのドラッグと貼り付け（REQ-75")
    end = SOURCE.index("// 送る前の確認の窓。選択")
    block = SOURCE[start:end]
    folder = SOURCE[SOURCE.index("// ---- RAG で検索する案件（REQ-75"): SOURCE.index("const renderFolder = result")]
    for part in (block, folder):
        assert "innerHTML" not in part and "outerHTML" not in part and "insertAdjacentHTML" not in part
    assert "api().ai_attach_file(attachGen(tab), checked.name, data)" in block and "path" not in block.replace("pathname", "")
