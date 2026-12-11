"""調査メモ（REQ-08。src/commandpilot/parts/memo.py）：ID の付き方・上限 8,000文字と省く順番・省いた印・LLM に渡す形。

メモはコードだけが作る・変える。値はすべて架空。
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from commandpilot.parts.memo import (
    MEMO_LIMIT,
    FactSource,
    InvestigationMemo,
    MemoError,
    MemoLimitExceeded,
    add_command,
    add_fact,
    add_hypothesis,
    remove_hypothesis,
    render_memo,
    set_device_info,
)

LOG = FactSource.of_log("app.log", 10, 12)
CMD = FactSource.of_command("show ip route")


def chars(memo: InvestigationMemo) -> int:
    return render_memo(memo).chars


def memo_of(**changes) -> InvestigationMemo:
    return InvestigationMemo().model_copy(update=changes)


# --- ID の付き方 ---


def test_the_limit_is_8000_chars():
    assert MEMO_LIMIT == 8_000


def test_fact_and_hypothesis_ids_are_given_by_the_code_in_order():
    memo, first = add_fact(InvestigationMemo(), "事実その1", LOG)
    memo, second = add_fact(memo, "事実その2", CMD)
    memo, h1 = add_hypothesis(memo, "仮説その1", [first])
    memo, h2 = add_hypothesis(memo, "仮説その2", [first, second])
    assert (first, second, h1, h2) == ("F1", "F2", "H1", "H2")
    assert [f.id for f in memo.facts] == ["F1", "F2"] and [h.id for h in memo.hypotheses] == ["H1", "H2"]
    assert memo.last_fact_no == 2 and memo.last_hypothesis_no == 2
    assert memo.hypotheses[1].fact_ids == ("F1", "F2")


def test_a_removed_hypothesis_id_is_never_used_again():
    memo, fact = add_fact(InvestigationMemo(), "事実", LOG)
    memo, h1 = add_hypothesis(memo, "仮説", [fact])
    memo = remove_hypothesis(memo, h1)
    assert memo.hypotheses == ()
    memo, h2 = add_hypothesis(memo, "別の仮説", [fact])
    assert (h1, h2) == ("H1", "H2")


def test_ids_continue_after_the_memo_is_written_as_json_and_read_back():
    memo, fact = add_fact(InvestigationMemo(), "事実", LOG)
    memo, _h = add_hypothesis(memo, "仮説", [fact])
    memo = remove_hypothesis(memo, "H1")
    again = InvestigationMemo.model_validate_json(memo.model_dump_json())
    assert again == memo
    again, next_fact = add_fact(again, "次の事実", CMD)
    again, next_hypothesis = add_hypothesis(again, "次の仮説", [next_fact])
    assert (next_fact, next_hypothesis) == ("F2", "H2")


def test_the_functions_return_a_new_memo_and_leave_the_old_one_as_it_was():
    base = InvestigationMemo()
    after, _ = add_fact(base, "事実", LOG)
    assert base.facts == () and len(after.facts) == 1
    with pytest.raises(ValidationError):
        base.facts = ()  # type: ignore[misc]  # 型は変更できない形


def test_device_info_is_set_as_pairs_and_replaced():
    memo = set_device_info(InvestigationMemo(), [("ホスト名", "core-sw01"), ("OS", "IOS-XE 17.9")])
    assert [(i.key, i.value) for i in memo.device_info] == [("ホスト名", "core-sw01"), ("OS", "IOS-XE 17.9")]
    memo = set_device_info(memo, [("ホスト名", "web01")])
    assert [(i.key, i.value) for i in memo.device_info] == [("ホスト名", "web01")]


# --- 誤りの確かめ ---


def test_a_hypothesis_pointing_at_a_fact_that_is_not_in_the_memo_is_an_error():
    memo, _ = add_fact(InvestigationMemo(), "事実", LOG)
    with pytest.raises(MemoError):
        add_hypothesis(memo, "仮説", ["F2"])
    with pytest.raises(MemoError):
        add_hypothesis(InvestigationMemo(), "仮説", ["F1"])


def test_a_hypothesis_cannot_point_at_an_omitted_fact():
    memo, _f1 = add_fact(InvestigationMemo(), "x" * 5000, LOG)
    memo, f2 = add_fact(memo, "y" * 5000, LOG)  # 2件で上限を超え、古い F1 が省かれる
    assert memo.omitted_fact_ids == ("F1",) and [f.id for f in memo.facts] == [f2]
    with pytest.raises(MemoError):
        add_hypothesis(memo, "仮説", ["F1"])


def test_removing_a_hypothesis_that_does_not_exist_is_an_error():
    with pytest.raises(MemoError):
        remove_hypothesis(InvestigationMemo(), "H1")


def test_empty_texts_are_errors():
    with pytest.raises(MemoError):
        add_fact(InvestigationMemo(), "  ", LOG)
    with pytest.raises(MemoError):
        add_command(InvestigationMemo(), "")
    with pytest.raises(MemoError):
        add_hypothesis(InvestigationMemo(), "", [])


def fact(fact_id: str = "F1") -> dict:
    return {"id": fact_id, "text": "事実", "source": {"command": "show version"}}


@pytest.mark.parametrize(
    ("data", "why"),
    [
        ({"facts": [fact("F1"), fact("F1")], "last_fact_no": 1}, "事実の ID が重なる"),
        ({"facts": [fact("X1")], "last_fact_no": 1}, "事実の ID の形が違う"),
        ({"facts": [fact("F0")], "last_fact_no": 1}, "F0 は使わない"),
        ({"facts": [fact("F3")], "last_fact_no": 2}, "最後の番号が、今ある ID より小さい"),
        ({"facts": [], "omitted_fact_ids": ["F4"], "last_fact_no": 3}, "最後の番号が、省いた ID より小さい"),
        ({"facts": [fact("F1")], "omitted_fact_ids": ["F1"], "last_fact_no": 1}, "省いた ID と今の ID が重なる"),
        (
            {"hypotheses": [{"id": "H1", "text": "仮説", "fact_ids": ["F9"]}], "last_hypothesis_no": 1},
            "仮説が、メモに無い事実を指す",
        ),
        (
            {"hypotheses": [{"id": "H1", "text": "a"}, {"id": "H1", "text": "b"}], "last_hypothesis_no": 1},
            "仮説の ID が重なる",
        ),
        ({"hypotheses": [{"id": "H5", "text": "a"}], "last_hypothesis_no": 4}, "仮説の最後の番号が小さい"),
        ({"omitted_commands": -1}, "省いた件数が負"),
        ({"surprise": 1}, "知らない欄"),
    ],
)
def test_a_memo_that_contradicts_itself_is_refused(data: dict, why: str):
    with pytest.raises(ValidationError):
        InvestigationMemo.model_validate(data)


@pytest.mark.parametrize(
    "source",
    [
        {"file": "app.log", "start_line": 0, "end_line": 3},
        {"file": "app.log", "start_line": 5, "end_line": 4},
        {"file": "app.log", "start_line": 5},
        {"file": "", "start_line": 1, "end_line": 1},
        {"command": "show version", "file": "app.log", "start_line": 1, "end_line": 2},
        {"command": " "},
        {},
    ],
)
def test_a_source_with_a_bad_line_range_or_a_mixed_form_is_refused(source: dict):
    with pytest.raises(ValidationError):
        FactSource.model_validate(source)


# --- 上限ちょうどと超えたとき ---


def texts(memo: InvestigationMemo) -> list[str]:
    return [item.text for item in memo.commands]


def base_with_two_old_commands() -> InvestigationMemo:
    memo = add_command(InvestigationMemo(), "a" * 300)
    return add_command(memo, "b" * 300)


def last_command_for(total: int) -> tuple[InvestigationMemo, str]:
    """base に1件足して、書き出しがちょうど total 文字になるコマンド（c の並び）を返す。"""
    base = base_with_two_old_commands()
    probe = add_command(base, "c")
    return base, "c" * (1 + total - chars(probe))


def test_a_memo_of_exactly_8000_chars_loses_nothing():
    base, command = last_command_for(MEMO_LIMIT)
    memo = add_command(base, command)
    assert chars(memo) == MEMO_LIMIT
    assert texts(memo) == ["a" * 300, "b" * 300, command] and memo.omitted_commands == 0
    assert not any(item.compact for item in memo.commands)
    assert "省いた印" not in render_memo(memo).text


def test_a_memo_of_8001_chars_first_drops_only_the_original_of_the_oldest_command():
    # 2026-12-09：まず古いコマンドの原文を省く（コマンドの行は残る）。コマンドそのものはまだ省かない
    base, command = last_command_for(MEMO_LIMIT + 1)
    memo = add_command(base, command)
    assert texts(memo) == ["a" * 300, "b" * 300, command] and memo.omitted_commands == 0
    assert [item.compact for item in memo.commands] == [True, False, False]
    assert chars(memo) <= MEMO_LIMIT
    assert "a" * 59 + "…（原文は省いた）" in render_memo(memo).text


def test_when_every_old_original_is_dropped_the_oldest_command_goes_next():
    base, command = last_command_for(MEMO_LIMIT + 500)  # 原文を2件省いても足りない（2件で462文字減る）
    memo = add_command(base, command)
    assert texts(memo) == ["b" * 300, command] and memo.omitted_commands == 1
    assert chars(memo) <= MEMO_LIMIT
    assert "（省いた印：古いコマンドを" in render_memo(memo).text


# --- 省く順番 ---


def memo_for_ordering() -> InvestigationMemo:
    """コマンド3件と、事実 F1（仮説の根拠）・F2・F3（根拠でない）、仮説 H1（根拠 F1）、機器の基本情報。"""
    memo = set_device_info(InvestigationMemo(), [("ホスト名", "web01")])
    for letter in "xyz":
        memo = add_command(memo, letter * 100)
    memo, f1 = add_fact(memo, "一つ目の事実。" + "あ" * 1000, LOG)
    memo, _f2 = add_fact(memo, "二つ目の事実。" + "い" * 1000, LOG)
    memo, _f3 = add_fact(memo, "三つ目の事実。" + "う" * 1000, LOG)
    memo, _h1 = add_hypothesis(memo, "仮説その1", [f1])
    assert memo.omitted_commands == 0 and memo.omitted_fact_ids == ()
    return memo


def test_commands_go_first_oldest_first_and_facts_are_kept_while_commands_remain():
    memo = memo_for_ordering()
    # 超過が小さいので、コマンド3件のうち古い方から省けば収まる
    probe, _ = add_fact(memo, "z", CMD)
    size = 1 + MEMO_LIMIT + 150 - chars(probe)  # 150 文字超える。コマンド1件（103文字）では足りず、2件で収まる
    result, _ = add_fact(memo, "z" * size, CMD)
    assert texts(result) == ["z" * 100] and result.omitted_commands == 2
    assert result.omitted_fact_ids == () and len(result.facts) == 4


def test_when_the_commands_run_out_the_oldest_fact_that_is_not_a_basis_goes_next():
    memo = memo_for_ordering()
    probe, _ = add_fact(memo, "z", CMD)
    size = 1 + MEMO_LIMIT + 800 - chars(probe)  # コマンドを全部省いても足りず、事実を1件省く
    result, new_id = add_fact(memo, "z" * size, CMD)
    assert new_id == "F4"
    assert texts(result) == [] and result.omitted_commands == 3
    assert result.omitted_fact_ids == ("F2",)  # F1 は仮説の根拠なので残り、根拠でない古い方の F2 が先
    assert [f.id for f in result.facts] == ["F1", "F3", "F4"]
    assert chars(result) <= MEMO_LIMIT


def test_device_info_hypotheses_and_basis_facts_are_never_omitted():
    memo = memo_for_ordering()
    probe, _ = add_fact(memo, "z", CMD)
    size = 1 + MEMO_LIMIT + 5000 - chars(probe)  # 根拠でない事実を全部省くほど大きい
    result, _ = add_fact(memo, "z" * size, CMD)
    assert "F1" in [f.id for f in result.facts]  # 根拠の事実は残る
    assert result.device_info == memo.device_info and result.hypotheses == memo.hypotheses
    assert set(result.omitted_fact_ids) >= {"F2", "F3"}
    assert chars(result) <= MEMO_LIMIT


def test_omitted_fact_ids_are_recorded_in_the_order_they_were_omitted_and_ids_are_not_reused():
    memo = memo_for_ordering()
    probe, _ = add_fact(memo, "z", CMD)
    size = 1 + MEMO_LIMIT + 5000 - chars(probe)
    result, _ = add_fact(memo, "z" * size, CMD)
    assert result.omitted_fact_ids[:2] == ("F2", "F3")
    result, next_id = add_fact(result, "次の事実", CMD)
    assert next_id == "F5" and result.last_fact_no == 5


# --- 省いた印 ---


def test_the_mark_for_omitted_facts_shows_the_count_and_counts_toward_the_limit():
    memo, _f1 = add_fact(InvestigationMemo(), "あ" * 3000, LOG)
    memo, _f2 = add_fact(memo, "い" * 3000, LOG)
    memo, _f3 = add_fact(memo, "う" * 3000, LOG)  # 3,000×3 を超える。古い F1 が省かれる
    assert memo.omitted_fact_ids == ("F1",)
    text = render_memo(memo).text
    assert "（省いた印：仮説の根拠になっていない古い事実を 1 件省いた）" in text
    assert render_memo(memo).chars == len(text) <= MEMO_LIMIT


def test_the_mark_text_is_part_of_what_is_counted():
    """印の行の分で超えるときは、もう1件省く（印を数えないと、書き出しが 8,000文字を超えてしまう）。"""
    base = InvestigationMemo()
    for number in range(1, 4):
        base = add_command(base, str(number) * 10)  # 短いコマンド（13文字）。省いて減る文字数より、印の行（22文字）のほうが長い
    probe = add_command(base, "c")
    command = "c" * (1 + MEMO_LIMIT - chars(probe))  # 書き出しがちょうど上限
    full = add_command(base, command)
    assert chars(full) == MEMO_LIMIT and full.omitted_commands == 0
    one_more = add_command(base, command + "c")  # 1文字超える。1件省くと、印の行が入ってかえって増えるので、もう1件省く
    assert one_more.omitted_commands == 2 and chars(one_more) <= MEMO_LIMIT


def test_no_mark_is_shown_when_nothing_was_omitted():
    memo, _ = add_fact(add_command(InvestigationMemo(), "show version"), "事実", LOG)
    assert "省いた印" not in render_memo(memo).text


# --- 全部省いても超えるとき ---


def test_when_everything_that_can_go_has_gone_and_it_is_still_over_the_memo_is_refused_with_only_the_count():
    big = "機" * 5000
    memo = set_device_info(InvestigationMemo(), [("ホスト名", big)])
    memo, fact_id = add_fact(memo, "事実" + "い" * 2000, LOG)
    memo, _h = add_hypothesis(memo, "仮説", [fact_id])
    before = memo
    with pytest.raises(MemoLimitExceeded) as caught:
        set_device_info(memo, [("ホスト名", big), ("OS", "あ" * 3000)])
    assert caught.value.limit == MEMO_LIMIT and caught.value.chars > MEMO_LIMIT
    assert f"{caught.value.chars:,}文字" in str(caught.value)
    assert big not in str(caught.value) and "ホスト名" not in str(caught.value)  # メモの中身は書かない
    assert memo == before  # 元のメモは変わらない


def test_a_basis_fact_is_not_omitted_so_the_memo_is_refused_instead():
    memo, f1 = add_fact(InvestigationMemo(), "あ" * 4500, LOG)
    memo, _h1 = add_hypothesis(memo, "仮説その1", [f1])
    memo, f2 = add_fact(memo, "い" * 2000, LOG)
    memo, _h2 = add_hypothesis(memo, "仮説その2", [f2])
    before = memo
    with pytest.raises(MemoLimitExceeded):
        set_device_info(memo, [("メモ", "う" * 3000)])
    assert memo == before and [f.id for f in memo.facts] == ["F1", "F2"]


# --- LLM に渡す形 ---


def test_the_render_has_the_four_headings_and_none_marks_for_empty_parts():
    text = render_memo(InvestigationMemo()).text
    assert [line for line in text.splitlines() if line.startswith("【")] == [
        "【機器の基本情報】",
        "【わかった事実】",
        "【打ったコマンド】",
        "【今の仮説】",
    ]
    assert text.count("（なし）") == 4


def test_a_fact_shows_its_source_as_file_and_lines_or_as_a_command():
    memo, _ = add_fact(InvestigationMemo(), "経路がある", CMD)
    memo, _ = add_fact(memo, "エラーが出ている", LOG)
    memo, _ = add_fact(memo, "一行だけの事実", FactSource.of_log("app.log", 7, 7))
    lines = render_memo(memo).text.splitlines()
    assert "1. 経路がある（根拠：コマンド「show ip route」）" in lines
    assert "2. エラーが出ている（根拠：app.log 10〜12行目）" in lines
    assert "3. 一行だけの事実（根拠：app.log 7行目）" in lines


def test_the_render_shows_numbers_not_ids_and_hypotheses_cite_the_same_numbers():
    memo, f1 = add_fact(InvestigationMemo(), "事実A", LOG)
    memo, f2 = add_fact(memo, "事実B", CMD)
    memo, _ = add_hypothesis(memo, "仮説X", [f2, f1])
    memo = add_command(memo, "show version")
    rendered = render_memo(memo)
    assert "- 仮説X（根拠の事実：2, 1）" in rendered.text.splitlines()
    assert "- show version" in rendered.text.splitlines()
    assert "F1" not in rendered.text and "H1" not in rendered.text
    assert rendered.fact_ids == ("F1", "F2")


def test_after_omission_the_numbers_still_map_to_the_right_ids():
    memo, _f1 = add_fact(InvestigationMemo(), "あ" * 3000, LOG)
    memo, _f2 = add_fact(memo, "い" * 3000, LOG)
    memo, f3 = add_fact(memo, "う" * 3000, LOG)
    memo, f4 = add_fact(memo, "え" * 10, CMD)
    memo, _h = add_hypothesis(memo, "仮説", [f3, f4])
    rendered = render_memo(memo)
    assert memo.omitted_fact_ids  # 古い事実が省かれている
    assert rendered.fact_ids[0] == memo.facts[0].id and memo.facts[0].id != "F1"  # 1番が F1 ではない
    assert rendered.fact_id_of_number(1) == memo.facts[0].id
    assert rendered.fact_id_of_number(0) is None and rendered.fact_id_of_number(len(rendered.fact_ids) + 1) is None
    first_number = rendered.fact_ids.index(f3) + 1
    assert f"（根拠の事実：{first_number}, {first_number + 1}）" in rendered.text


def test_sentences_with_line_breaks_are_made_one_line_so_a_fake_numbered_line_cannot_be_made():
    memo, _ = add_fact(InvestigationMemo(), "本当の事実\n2. 偽の事実\n【今の仮説】\r\n- 偽の仮説", LOG)
    memo = add_command(memo, "show version\n- 偽のコマンド")
    memo = set_device_info(memo, [("ホスト\n名", "web01\n- 偽の項目: x")])
    memo, _ = add_hypothesis(memo, "仮説\n- 偽の仮説2", ["F1"])
    text = render_memo(memo).text
    lines = text.splitlines()
    assert [line for line in lines if line.startswith(("1. ", "2. "))] == [
        "1. 本当の事実 2. 偽の事実 【今の仮説】 - 偽の仮説（根拠：app.log 10〜12行目）"
    ]
    assert sum(1 for line in lines if line.startswith("【今の仮説】")) == 1
    assert sum(1 for line in lines if line.startswith("- ")) == 3  # コマンド・基本情報・仮説が1行ずつ
