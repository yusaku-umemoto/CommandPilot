"""REQ-106：AI の一括登録で、入れるフォルダが決まらない行は、確かめの表でフォルダを選ぶ（行ごと・まとめて。今あるフォルダか新しい名前）。
LLM は偽、機器は偽の端末。値はすべて架空（アドレスは 192.0.2.0/24・198.51.100.0/24・203.0.113.0/24）。

- フォルダが分からない表（AI は聞かずに mode none を返す）：断らず、全部の行が「フォルダを選べば登録できる行」に出る。まとめての欄（bulk_folder）と、今あるフォルダの選択肢が出る
- まとめて選ぶと、全部の行が登録する行に移る。LLM はもう呼ばれない（選んだフォルダは LLM に送らない）
- 行ごとに選んだフォルダは、まとめて選んでも上書きしない。新しいフォルダの名前も選べ、作るフォルダに出る
- 本体が断る答え：まとめての空・制御文字・長すぎる名前・決まっている行への行ごとの答え・余計な欄
"""

from __future__ import annotations

import pytest

from tests.gui.register_support import RegWorld, device_list_reply, table_reading

CSV = "name,host\nsw-f1,192.0.2.211\nsw-f2,192.0.2.212\nsw-f3,192.0.2.213\n"
READING = table_reading(columns=[{"role": "name", "column": 1}, {"role": "host", "column": 2}], platform_default="linux", folder_plan={"mode": "none"})
FIXED = table_reading(columns=[{"role": "name", "column": 1}, {"role": "host", "column": 2}], platform_default="linux")
BULK_LABEL = "まとめてフォルダを指定（フォルダが決まらない {n} 行）："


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


def table_of(w: RegWorld, reading: dict = READING) -> tuple[int, dict]:
    w.script_list(lambda prompt: device_list_reply("table", reading=reading))
    pane = w.pane()
    w.attach(pane, "devices.csv", CSV)
    assert w.start(pane, "ssh で登録して")["ok"] is True
    w.send_ok(pane, w.wait_ask(pane, "register_send"))
    return pane, w.wait_ask(pane, "register_table")


def row_of(card: dict, name: str) -> dict:
    return next(item for item in card["not_imported"] if item["name"] == name)


def folders_of(w: RegWorld) -> dict[str, tuple[str, ...]]:
    return {device.name: device.folder for device in w.device_list().devices}


def test_an_undecided_folder_is_not_refused_and_the_bulk_choice_puts_every_row_in_without_calling_the_llm(world):
    w = world()
    pane, card = table_of(w)
    assert card["rows"] == [] and [item["name"] for item in card["not_imported"]] == ["sw-f1", "sw-f2", "sw-f3"]
    assert all(item["needs_folder"] and item["chosen_folder"] == "" and not item["picked"] and "フォルダ" in item["reason"] for item in card["not_imported"])
    assert card["bulk_folder"] == {"count": 3, "label": BULK_LABEL.format(n=3)}
    assert {"東京", "東京/本社", "大阪", "検証"} <= set(card["folder_choices"])
    calls = len(w.brain.calls)
    assert w.answer(pane, card, {"action": "folder_all", "folder": "大阪"})["ok"] is True
    after = w.wait_ask(pane, "register_table", 2)
    assert [row["name"] for row in after["rows"]] == ["sw-f1", "sw-f2", "sw-f3"]
    assert "bulk_folder" not in after and all(item["chosen_folder"] == "大阪" and item["picked"] for item in after["not_imported"])  # 選び直し・取り消しができる（選んだ行は picked）
    assert len(w.brain.calls) == calls  # LLM は呼ばれていない
    w.register(pane, after)
    w.finished(pane)
    assert folders_of(w)["sw-f1"] == folders_of(w)["sw-f3"] == ("大阪",)


def test_a_row_picked_one_by_one_is_kept_and_a_new_folder_name_is_planned(world):
    w = world()
    pane, card = table_of(w)
    assert w.answer(pane, card, {"action": "folder", "row": row_of(card, "sw-f2")["row"], "folder": " 名古屋/新館/ "})["ok"] is True
    one = w.wait_ask(pane, "register_table", 2)
    assert one["bulk_folder"]["count"] == 2 and [row["name"] for row in one["rows"]] == ["sw-f2"]
    assert "名古屋/新館" in one["folder_choices"] and row_of(one, "sw-f2")["chosen_folder"] == "名古屋/新館"
    assert w.answer(pane, one, {"action": "folder_all", "folder": "東京/本社"})["ok"] is True
    both = w.wait_ask(pane, "register_table", 3)
    assert len(both["rows"]) == 3
    # 行ごとの「選ばない」で取り消すと、その行は登録しない行に戻る
    assert w.answer(pane, both, {"action": "folder", "row": row_of(both, "sw-f1")["row"], "folder": ""})["ok"] is True
    back = w.wait_ask(pane, "register_table", 4)
    assert sorted(row["name"] for row in back["rows"]) == ["sw-f2", "sw-f3"] and "bulk_folder" not in back  # 残り1行：まとめての欄は出さない
    w.register(pane, back)
    w.finished(pane)
    assert folders_of(w)["sw-f2"] == ("名古屋", "新館") and folders_of(w)["sw-f3"] == ("東京", "本社") and "sw-f1" not in folders_of(w)


def test_no_folder_choice_is_shown_or_accepted_when_the_folder_is_decided(world):
    w = world()
    pane, card = table_of(w, FIXED)
    assert len(card["rows"]) == 3 and "bulk_folder" not in card
    for bad in ({"action": "folder_all", "folder": "大阪"}, {"action": "folder", "row": 2, "folder": "大阪"}):
        refused = w.answer(pane, card, bad)
        assert refused["ok"] is False and refused["code"] == "bad_answer", bad
    w.answer(pane, card, "cancel")
    w.finished(pane)


@pytest.mark.parametrize("bad", [
    {"action": "folder_all", "folder": ""}, {"action": "folder_all", "folder": " / "}, {"action": "folder_all", "folder": "a\nb"},
    {"action": "folder_all", "folder": "x" * 301}, {"action": "folder_all", "folder": None}, {"action": "folder_all"},
    {"action": "folder_all", "folder": "大阪", "row": 2}, {"action": "folder", "row": 99, "folder": "大阪"},
    {"action": "folder", "row": "2", "folder": "大阪"}, {"action": "folder", "folder": "大阪"}, {"action": "folder", "row": 2, "folder": "a\x00b"},
])
def test_the_body_refuses_a_bad_folder_answer(world, bad):
    w = world()
    pane, card = table_of(w)
    refused = w.answer(pane, card, bad)
    assert refused["ok"] is False and refused["code"] == "bad_answer", bad
    assert len(w.asks(pane, "register_table")) == 1
    assert w.answer(pane, card, {"action": "folder_all", "folder": "大阪"})["ok"] is True  # 問いは残っていて、正しい答えは受ける
    w.wait_ask(pane, "register_table", 2)
    w.answer(pane, w.asks(pane, "register_table")[1], "cancel")
    w.finished(pane)
