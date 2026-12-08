"""REQ-103：AI の一括登録の確かめの表で、機種が空の行に、まとめて同じ機種を入れる。LLM は偽、機器は偽の端末。値はすべて架空
（アドレスは 192.0.2.0/24・198.51.100.0/24・203.0.113.0/24）。

- 機種の列が無い表（AI は聞かずに、機種が空の読み方を返す）：3行とも「登録しない行」に出て、まとめて入れる欄（``bulk_platform``）が出る
- まとめて Cisco IOS を選ぶと、3行とも登録する行に移る。LLM はもう呼ばれない（案の作り直しだけ）
- 行ごとに選んだ機種は、まとめて選んでも上書きしない。まとめて選んだ後も、行ごとに変えられる
- 機種が空の行が無いカードには、欄が出ず、まとめての答えも受けない。扱えない機種（unsupported）の行は対象にしない
- 本体が断る答え：空・ほかの機種・余計な欄・行の番号つき
"""

from __future__ import annotations

import pytest

from tests.gui.register_support import RegWorld, device_list_reply, table_reading

NO_PLATFORM_CSV = "name,host\nsw-m1,192.0.2.201\nsw-m2,192.0.2.202\nsrv-m3,192.0.2.203\n"
NO_PLATFORM_READING = table_reading(columns=[{"role": "name", "column": 1}, {"role": "host", "column": 2}])
MIXED_CSV = "name,host,platform\nsw-n1,198.51.100.11,IOS\nsw-n2,198.51.100.12,\nnx-n3,198.51.100.13,NX-OS\n"
MIXED_READING = table_reading(columns=[{"role": "name", "column": 1}, {"role": "host", "column": 2}, {"role": "platform", "column": 3}],
                              platform_values=[{"value": "IOS", "to": "cisco-ios"}, {"value": "NX-OS", "to": "unsupported"}])
BULK_LABEL = "まとめて機種を指定（機種が空の {n} 行）："


@pytest.fixture
def world(tmp_path):
    made: list[RegWorld] = []

    def make(**options):
        item = RegWorld(tmp_path / f"w{len(made)}", **options)
        made.append(item)
        return item

    yield make
    for item in made:
        item.close()


def table_of(w: RegWorld, content: str, reading: dict) -> tuple[int, dict]:
    w.script_list(lambda prompt: device_list_reply("table", reading=reading))
    pane = w.pane()
    w.attach(pane, "devices.csv", content)
    assert w.start(pane, "登録して")["ok"] is True
    w.send_ok(pane, w.wait_ask(pane, "register_send"))
    return pane, w.wait_ask(pane, "register_table")


def llm_calls(w: RegWorld) -> int:
    return len(w.brain.of("device_list"))


def row_of(card: dict, name: str) -> dict:
    return next(item for item in card["not_imported"] if item["name"] == name)


def platforms_of(w: RegWorld) -> dict[str, str]:
    return {device.name: device.platform for device in w.device_list().devices}


# ---------------------------------------------------------------- まとめて入れる


def test_three_blank_platform_rows_are_listed_with_the_bulk_choice_and_choosing_cisco_ios_moves_all_three_without_calling_the_llm(world):
    w = world()
    pane, card = table_of(w, NO_PLATFORM_CSV, NO_PLATFORM_READING)
    assert card["rows"] == [] and [item["name"] for item in card["not_imported"]] == ["sw-m1", "sw-m2", "srv-m3"]
    assert all(item["pickable"] and "機種が書かれていません" in item["reason"] for item in card["not_imported"])
    assert card["bulk_platform"] == {"count": 3, "label": BULK_LABEL.format(n=3)}
    assert llm_calls(w) == 1 and w.brain.parts().count("device_list") == 1
    calls_before = len(w.brain.calls)
    assert w.answer(pane, card, {"action": "platform_all", "platform": "cisco-ios"})["ok"] is True
    after = w.wait_ask(pane, "register_table", 2)
    assert [row["name"] for row in after["rows"]] == ["sw-m1", "sw-m2", "srv-m3"] and {row["platform"] for row in after["rows"]} == {"cisco-ios"}
    assert "bulk_platform" not in after  # 空の行が無くなったので、欄は消える
    assert all(item["chosen"] == "cisco-ios" for item in after["not_imported"])  # 行ごとの選択は残る（選び直し・取り消しができる）
    assert len(w.brain.calls) == calls_before and llm_calls(w) == 1  # LLM は呼ばれていない
    w.register(pane, after)
    w.finished(pane)
    assert platforms_of(w)["sw-m1"] == platforms_of(w)["sw-m2"] == platforms_of(w)["srv-m3"] == "cisco-ios"


def test_a_row_chosen_one_by_one_stays_as_it_is_when_the_bulk_choice_is_made(world):
    w = world()
    pane, card = table_of(w, NO_PLATFORM_CSV, NO_PLATFORM_READING)
    row = row_of(card, "sw-m2")["row"]
    assert w.answer(pane, card, {"action": "platform", "row": row, "platform": "linux"})["ok"] is True
    one = w.wait_ask(pane, "register_table", 2)
    assert one["bulk_platform"]["count"] == 2 and one["bulk_platform"]["label"] == BULK_LABEL.format(n=2)  # 行ごとに選んだ行は、空の行に数えない
    assert w.answer(pane, one, {"action": "platform_all", "platform": "cisco-ios"})["ok"] is True
    both = w.wait_ask(pane, "register_table", 3)
    assert {row["name"]: row["platform"] for row in both["rows"]} == {"sw-m1": "cisco-ios", "sw-m2": "linux", "srv-m3": "cisco-ios"}
    # まとめて選んだ後も、行ごとに変えられる
    first = row_of(both, "sw-m1")["row"]
    assert w.answer(pane, both, {"action": "platform", "row": first, "platform": "linux"})["ok"] is True
    changed = w.wait_ask(pane, "register_table", 4)
    assert {row["name"]: row["platform"] for row in changed["rows"]} == {"sw-m1": "linux", "sw-m2": "linux", "srv-m3": "cisco-ios"}
    assert llm_calls(w) == 1
    w.register(pane, changed)
    w.finished(pane)
    assert platforms_of(w)["sw-m1"] == "linux" and platforms_of(w)["srv-m3"] == "cisco-ios"


def test_rows_with_an_unsupported_platform_are_not_targets_of_the_bulk_choice(world):
    w = world()
    pane, card = table_of(w, MIXED_CSV, MIXED_READING)
    assert [row["name"] for row in card["rows"]] == ["sw-n1"]
    assert "bulk_platform" not in card  # 空なのは sw-n2 だけ（nx-n3 は扱えない機種）。1行だけのときは、まとめての欄を出さない（行の欄で選ぶ）
    assert w.answer(pane, card, {"action": "platform_all", "platform": "linux"})["ok"] is True
    after = w.wait_ask(pane, "register_table", 2)
    assert {row["name"]: row["platform"] for row in after["rows"]} == {"sw-n1": "cisco-ios", "sw-n2": "linux"}
    still = row_of(after, "nx-n3")
    assert still["chosen"] == "" and "扱えない機種" in still["reason"] and "bulk_platform" not in after
    # 扱えない機種の行は、行ごとになら選べる
    assert w.answer(pane, after, {"action": "platform", "row": still["row"], "platform": "cisco-ios"})["ok"] is True
    last = w.wait_ask(pane, "register_table", 3)
    assert {row["name"] for row in last["rows"]} == {"sw-n1", "sw-n2", "nx-n3"}


# ---------------------------------------------------------------- 欄が出ない・受けない


def test_no_bulk_choice_is_shown_or_accepted_when_there_is_no_blank_platform_row(world):
    w = world()
    reading = table_reading(columns=[{"role": "name", "column": 1}, {"role": "host", "column": 2}, {"role": "platform", "column": 3}],
                            platform_values=[{"value": "IOS", "to": "cisco-ios"}, {"value": "NX-OS", "to": "unsupported"}])
    pane, card = table_of(w, "name,host,platform\nsw-q1,203.0.113.11,IOS\nnx-q2,203.0.113.12,NX-OS\n", reading)
    assert "bulk_platform" not in card and [row["name"] for row in card["rows"]] == ["sw-q1"]
    refused = w.answer(pane, card, {"action": "platform_all", "platform": "linux"})
    assert refused["ok"] is False and refused["code"] == "bad_answer"
    assert llm_calls(w) == 1 and len(w.asks(pane, "register_table")) == 1
    w.answer(pane, card, "cancel")
    w.finished(pane)


@pytest.mark.parametrize("bad", [
    {"action": "platform_all", "platform": ""}, {"action": "platform_all", "platform": "nxos"}, {"action": "platform_all", "platform": "unsupported"},
    {"action": "platform_all", "platform": None}, {"action": "platform_all", "platform": 1}, {"action": "platform_all"},
    {"action": "platform_all", "platform": "linux", "row": 2}, {"action": "platform_all", "platform": "linux", "rows": [2, 3]},
    {"action": "platform_all", "platform": "linux", "extra": 1}, "platform_all",
])
def test_the_body_refuses_a_bulk_answer_with_an_empty_or_other_platform_or_an_extra_field(world, bad):
    w = world()
    pane, card = table_of(w, NO_PLATFORM_CSV, NO_PLATFORM_READING)
    refused = w.answer(pane, card, bad)
    assert refused["ok"] is False and refused["code"] == "bad_answer", bad
    assert len(w.asks(pane, "register_table")) == 1 and llm_calls(w) == 1  # 受けなかったので、表は出し直されない
    assert w.answer(pane, card, {"action": "platform_all", "platform": "linux"})["ok"] is True  # 問いは残っていて、正しい答えは受ける
    w.wait_ask(pane, "register_table", 2)
    w.answer(pane, w.asks(pane, "register_table")[1], "cancel")
    w.finished(pane)


def test_the_card_of_a_list_whose_platform_is_given_by_the_user_has_no_blank_rows(world):
    """依頼で機種を頼んだ（機種の既定が入った）表は、機種が空の行が無く、欄は出ない。"""
    w = world()
    pane, card = table_of(w, NO_PLATFORM_CSV, table_reading(columns=[{"role": "name", "column": 1}, {"role": "host", "column": 2}], platform_default="linux"))
    assert "bulk_platform" not in card and len(card["rows"]) == 3
    w.answer(pane, card, "cancel")
    w.finished(pane)
