"""REQ-103 の画面の動きを、窓を開かずに確かめる。本物の terminal.js・index.html を node の簡易の DOM（tests/gui/dom_harness.js）で動かす。偽の api・偽の画面の知らせだけで動かす。

確かめること：確かめの表の「機種が空の行に、まとめて入れる」欄は、カードに bulk_platform があるときだけ「登録しない行」の一番上に出る／見出しの文字・選択肢／
選んだときの答えの形（platform_all と機種だけ。行の番号・照合値は付けない。「選ばない」は何も送らない）／人が動かしたときだけ・出てから 1 秒は動かせない／
受け付けられなかったら表示を戻す／行ごとの選択は今のまま／文字を HTML として入れない。

見張りの確かめ：守りの行を壊した terminal.js では、シナリオの確かめで落ちる。
"""

from __future__ import annotations

from pathlib import Path

from tests.gui.test_dom_behavior import STATIC, assert_scenario_check_fails, run_node, run_scenario

NAME = "ai_register_req103"
SOURCE = (STATIC / "terminal.js").read_text("utf-8")
TRUSTED_GUARD = "if (event.isTrusted !== true || registerLocked(a)) {\n            select.value = '';   // 人が実際に動かしたのではない・まだ押せない：受けない"


def test_the_bulk_platform_choice_is_shown_only_when_the_card_has_it_and_answers_as_decided():
    result = run_scenario(NAME)
    for key in ("shown", "perRow", "hidden", "text"):
        assert result[key] is True, key
    assert result["answer"] == [61, "t1", {"action": "platform_all", "platform": "cisco-ios"}, None]  # 機種だけ。行の番号・照合値は付けない


# ---- 守りの行

def test_accepting_the_bulk_choice_from_a_made_event_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, TRUSTED_GUARD, "if (registerLocked(a)) {\n            select.value = '';   // 人が実際に動かしたのではない・まだ押せない：受けない")


def test_sending_an_answer_for_the_choose_nothing_option_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "if (picked === '' || !REGISTER_PLATFORM_CHOICES.some(([value]) => value === picked)) {\n            select.value = '';   // 「選ばない」は何も送らない",
                                "if (!REGISTER_PLATFORM_CHOICES.some(([value]) => value === picked)) {\n            select.value = '';   // 「選ばない」は何も送らない")


def test_sending_a_row_number_or_another_action_with_the_bulk_choice_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "{ action: 'platform_all', platform: picked }", "{ action: 'platform_all', row: 2, platform: picked }")
    assert_scenario_check_fails(NAME, tmp_path, "{ action: 'platform_all', platform: picked }", "{ action: 'platform', row: 2, platform: picked }")


def test_not_putting_the_display_back_when_the_answer_was_not_accepted_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "if (tab.ai.ask === a) select.value = '';   // 受け付けられなかった：問いは残っている。表示を戻す", "")


def test_showing_the_bulk_choice_when_the_card_has_none_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "if (bulk !== null && registerCount(bulk.count) > 0) {", "if (bulk !== null) {")


def test_not_showing_the_bulk_label_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "line.append(aiEl('span', '', registerText(bulk.label)));", "")


def test_putting_the_bulk_choice_below_the_row_list_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "lines.unshift(line);", "lines.push(line);")


def test_putting_the_bulk_label_in_as_html_is_noticed(tmp_path: Path):
    old = "line.append(aiEl('span', '', registerText(bulk.label)));"
    assert old in SOURCE
    broken = tmp_path / "terminal-broken-html-bulk.js"
    broken.write_text(SOURCE.replace(old, "{ const label = aiEl('span', ''); label.innerHTML = registerText(bulk.label); line.append(label); }"), encoding="utf-8")
    done = run_node(NAME, broken)
    assert done.returncode != 0 and "innerHTML は使わない" in done.stderr


# ---- 静的な確かめ

def test_the_new_screen_code_never_uses_innerhtml_eval_or_focus_and_sends_through_the_one_answer_door():
    start = SOURCE.index("REQ-103：機種が空の行が1つ以上あるときだけ")
    block = SOURCE[start : SOURCE.index("const pickedCount = ", start)]
    for forbidden in ("innerHTML", "outerHTML", "insertAdjacentHTML", "eval(", "new Function", ".focus(", "autofocus"):
        assert forbidden not in block, forbidden
    assert block.count("answerAi(") == 1 and "api()" not in block  # 答えを送る口は answerAi だけ（直接 api を呼ばない）
    assert SOURCE.count("api().ai_answer(") == 1
