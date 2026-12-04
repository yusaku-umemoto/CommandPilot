"""REQ-91 の画面の動きを、窓を開かずに確かめる。本物の terminal.js・index.html を node の簡易の DOM で動かす（tests/gui/dom_harness.js）。

設定の「AI」タブの［書き出す…］［取り込む…］：ボタンの場所・取り込みの確認の一覧（名前・形式・モデル・接続先・http:// の印・注意書き）・
<b> を含む名前が文字として出て要素は作られない・既定のボタンは［やめる］・［やめる］で cancel が返る・結果の文と一覧の出し直しは、dom_scenarios/llm_bundle_req91.js。
見張りの確かめ：大事な行を壊した terminal.js では、シナリオの確かめで落ちる。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.gui.test_dom_behavior import NODE, STATIC, assert_scenario_check_fails, run_node, run_scenario

pytestmark = pytest.mark.skipif(NODE is None, reason="node が無いので、画面の JavaScript の動きは確かめられない")

NAME = "llm_bundle_req91"


def test_the_buttons_the_confirm_list_the_cancel_default_and_the_result_work_as_decided():
    result = run_scenario(NAME)
    assert result == {"buttons": True, "list": True, "text": True, "cancel": True, "escape": True, "done": True, "changed": True,
                      "refused": True, "export": True, "exportCancel": True, "exportGuard": True,
                      "disabledWhenBroken": True}


def test_the_new_screen_code_never_builds_html_and_hands_no_path_to_python():
    source = (STATIC / "terminal.js").read_text("utf-8")
    start = source.index("// 取り込みの確認の一覧（REQ-91）")
    end = source.index("// 確かめの窓（はい／いいえ・3択・送る／送らない）")
    block = source[start:end]
    for word in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write"):
        assert word not in block, word
    assert block.count("textContent") >= 6
    export_line = next(line for line in source.splitlines() if "api().llm_profiles_export(" in line)
    import_line = next(line for line in source.splitlines() if "api().llm_profiles_import(" in line)
    assert "api().llm_profiles_export(llm.currentId, llmTyped())" in export_line
    assert "api().llm_profiles_import(llm.currentId, llmTyped())" in import_line  # 渡すのは今の ID と入力欄の値だけ


def test_the_html_has_the_buttons_in_a_second_row_under_the_list_and_the_list_and_foot_hidden_by_default():
    html = (STATIC / "index.html").read_text("utf-8")
    assert 'id="llm-export"' in html and 'id="llm-import"' in html
    assert html.index('id="llm-delete"') < html.index('id="llm-export"') < html.index('id="llm-import"') < html.index('class="cp-llm-main"')
    assert '<ul id="llm-confirm-rows" class="cp-llm-confirm-rows" hidden></ul>' in html
    assert 'id="llm-confirm-foot"' in html and "hidden" in html[html.index('id="llm-confirm-foot"'):html.index('id="llm-confirm-foot"') + 120]


# ---- 見張りの確かめ ----


def test_building_the_row_with_html_is_noticed(tmp_path: Path):
    """一覧を HTML で作る terminal.js は、道具（偽の DOM）が、その場で落とす（innerHTML は使えない）。"""
    source = (STATIC / "terminal.js").read_text("utf-8")
    old = "name.textContent = row.name;"
    assert old in source
    broken = tmp_path / "terminal-broken-html.js"
    broken.write_text(source.replace(old, old + " item.innerHTML = row.name;"), encoding="utf-8")
    done = run_node(NAME, broken)
    assert done.returncode != 0 and "innerHTML は使わない" in done.stderr


def test_dropping_the_http_mark_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "if (row.warning) {", "if (false) {")


def test_not_hiding_the_list_for_a_confirm_without_rows_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "rowsEl.hidden = rows.length === 0;", "rowsEl.hidden = false;")


def test_skipping_the_unsaved_limits_question_before_export_is_noticed(tmp_path: Path):
    source = (STATIC / "terminal.js").read_text("utf-8")
    old = "    if (!await llmGuardPerProfileEdits()) return;   // 書き換えた後の一覧の描き直しで"
    assert old in source
    broken = tmp_path / "terminal-broken-export-guard.js"
    broken.write_text(source.replace(old, "    // " + old.strip()), encoding="utf-8")
    done = run_node(NAME, broken)
    assert done.returncode != 0 and "AssertionError" in done.stderr and f"{NAME}.js:" in done.stderr, done.stderr


def test_leaving_the_two_buttons_enabled_when_the_file_cannot_be_read_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "'llm-delete', 'llm-export', 'llm-import', 'llm-key-save'", "'llm-delete', 'llm-key-save'")


def test_not_redrawing_the_list_after_the_import_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "if (result.view !== undefined) llmRender(result.view, result.keep_edits === true);",
                                "if (false) llmRender(result.view, result.keep_edits === true);")
