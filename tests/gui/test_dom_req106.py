"""REQ-106 の画面の動きを、窓を開かずに確かめる。本物の terminal.js・index.html を node の簡易の DOM（tests/gui/dom_harness.js）で動かす。

確かめること：フォルダが決まらない行の、行ごと・まとめてのフォルダの欄（今あるフォルダ・新しい名前）／答えの形／人が動かしたときだけ・出てから 1 秒は動かせない／
受け付けられなかったら表示を戻す／数字の待ち時間を出さない／文字を HTML として入れない。見張りの確かめ：守りの行を壊した terminal.js では、シナリオの確かめで落ちる。
"""

from __future__ import annotations

from pathlib import Path

from tests.gui.test_dom_behavior import STATIC, assert_scenario_check_fails, run_scenario

NAME = "ai_register_req106"
SOURCE = (STATIC / "terminal.js").read_text("utf-8")


def test_the_folder_choices_are_shown_and_answer_as_decided():
    result = run_scenario(NAME)
    for key in ("shown", "newFolder", "chosen", "heading", "text"):
        assert result[key] is True, key
    assert result["answer"] == [62, "t1", {"action": "folder_all", "folder": "大阪"}, None]


def test_accepting_a_made_event_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "if (event.isTrusted !== true || registerLocked(a)) {\n          select.value = initial;",
                                "if (registerLocked(a)) {\n          select.value = initial;")
    assert_scenario_check_fails(NAME, tmp_path, "if (event.isTrusted !== true || registerLocked(a)) return;\n        const typed",
                                "if (registerLocked(a)) return;\n        const typed")


def test_sending_choose_nothing_for_the_bulk_choice_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "if (folder === '') return false;   // 「選ばない」は何も送らない", "")


def test_sending_choose_nothing_for_a_row_not_picked_yet_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "if (folder === '' && registerText(item.chosen_folder) === '') return false;", "")


def test_not_putting_the_display_back_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "if (!accepted && tab.ai.ask === a) select.value = initial;", "")


def test_showing_the_countdown_number_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "const aiDelayText = () => '';", "const aiDelayText = seconds => `あと ${seconds} 秒で操作できます`;")


def test_the_folder_code_never_uses_innerhtml_eval_or_focus():
    start = SOURCE.index("REQ-106：入れるフォルダを選ぶ欄")
    block = SOURCE[start : SOURCE.index("REQ-103：機種が空の行が1つ以上あるときだけ", start)]
    for forbidden in ("innerHTML", "outerHTML", "insertAdjacentHTML", "eval(", "new Function", ".focus(", "autofocus"):
        assert forbidden not in block, forbidden
    assert "api()" not in block
