"""承認の画面の見え方と、コマンドの分類ルールの窓（REQ-84）を、窓を開かずに確かめる。本物の terminal.js・index.html を node の簡易の DOM で動かす（tests/gui/dom_harness.js）。

確かめること：送る文字がコマンドと同じなら1つだけ出る・違うときだけ印が付く・終了マーカーは「詳細」に畳まれる・各コマンドに「判定・決めたもの」のラベルが付く・
「パターン」で窓がその行を開く・弱める変更で確認の窓が出る・人が押していないクリックは受けない。

見張りの確かめ：主な行を壊した terminal.js では、シナリオの確かめで落ちる。
"""

from __future__ import annotations

from pathlib import Path

from tests.gui.test_dom_behavior import STATIC, assert_scenario_check_fails, run_scenario

NAME = "approval_req84"


def test_the_approval_shows_one_text_marks_only_differences_folds_the_marker_and_opens_the_pattern():
    result = run_scenario(NAME)
    assert result["same"] == {"commands": 1, "diff": 0, "folded": True, "label": True}
    assert result["opened"] is True and result["confirmed"] is True and result["diff"] is True and result["missing"] is True


def test_showing_the_marker_outside_the_details_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "box.append(aiEl('summary', '',", "box.append(aiEl('span', '',")


def test_showing_the_send_text_even_when_it_is_the_same_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "      if (view.differs) {", "      if (true) {")


def test_taking_a_click_that_was_not_pressed_by_a_person_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(
        NAME, tmp_path,
        "    button.addEventListener('click', event => {\n      if (event.isTrusted !== true) return;\n      openRulesDialog(",
        "    button.addEventListener('click', event => {\n      openRulesDialog(")


def test_not_confirming_a_weakening_change_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "    openProtect(result, (text, isError) => rulesSay(text, isError === true), finish);", "    finish();")


def test_the_screen_code_never_uses_html_strings_for_the_new_parts():
    source = (STATIC / "terminal.js").read_text("utf-8")
    start = source.index("// ---- コマンドの分類ルールの窓（REQ-84）")
    end = source.index("// 手で書き換えられた設定の一覧（画面で確かめるまで")
    block = source[start:end]
    start2 = source.index("// ---- 承認の画面のコマンド欄（REQ-84）")
    end2 = source.index("const askBody = (a, tab)")
    for part in (block, source[start2:end2]):
        for word in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "style="):
            assert word not in part, word


def test_the_reason_comes_first_the_host_name_stays_and_the_line_that_needs_the_approval_is_marked():
    assert run_scenario("approval_req84")["layout"] is True
