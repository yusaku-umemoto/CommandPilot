"""AI の欄の機器の一括登録（REQ-97）：接続中のタブから頼む場合。添付と登録の言葉があるときは、送る前の確認の前に、アプリの操作か調査かを見分ける
（``decide_first``）。調査と決まったら、今までどおりの送る前の確認を開き直し、見分けは1回だけ。LLM は偽、機器は偽の端末。"""

from __future__ import annotations

import json

import pytest

from tests.gui.register_support import CSV_OTHER, CSV_TEMPLATE, OTHER_READING, RegWorld, act, device_list_reply, reply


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


def test_with_an_attachment_and_the_register_words_the_preview_decides_first_and_sends_nothing(world):
    w = world()
    gen = w.connect()
    w.attach(gen, "list.csv", CSV_TEMPLATE)
    preview = w.api.ai_attach_preview(gen, "登録して")
    assert preview == {"ok": True, "decide_first": True}  # 送る前の確認は作らない
    assert w.brain.calls == []


def test_a_request_without_the_register_words_still_gets_the_normal_preview(world):
    w = world()
    gen = w.connect()
    w.attach(gen, "notes.txt", "メモ：検証用の文\n")
    preview = w.api.ai_attach_preview(gen, "このメモを見て状況を教えて")
    assert preview["ok"] is True and "decide_first" not in preview and preview.get("token")


def test_the_connected_tab_registers_through_the_same_table_and_the_attachment_is_consumed(world):
    w = world()
    gen = w.connect()
    w.attach(gen, "list.csv", CSV_TEMPLATE)
    before = w.device_names()
    result = w.api.ai_start(gen, "登録して", "default")
    assert result["ok"] is True and result.get("attachments_cleared") is True
    table = w.wait_ask(gen, "register_table")
    assert [row["name"] for row in table["rows"]] == ["sw-a1", "srv-a2"] and w.device_names() == before
    w.register(gen, table)
    w.finished(gen)
    assert {"sw-a1", "srv-a2"} <= set(w.device_names())
    assert w.registered(gen)[0]["count"] == 2
    assert w.api.ai_app_undo(gen)["ok"] is True  # 接続中のタブの番号でも戻せる
    w.wait_ask(gen, "undo_confirm")


def test_when_the_part_decides_it_is_an_investigation_the_normal_confirmation_is_reopened_once_and_the_decision_is_remembered(world):
    w = world()
    w.brain.respond["app_action"] = lambda prompt: reply("investigate", text="添付の内容をもとに調べる")
    gen = w.connect()
    w.attach(gen, "notes.csv", CSV_OTHER)
    assert w.api.ai_attach_preview(gen, "登録して") == {"ok": True, "decide_first": True}
    refused = w.api.ai_start(gen, "登録して", "default")
    assert refused["ok"] is False and refused["code"] == "confirm_required" and refused.get("reopen_confirm") is True
    assert len(w.brain.of("app_action")) == 1
    again = w.api.ai_attach_preview(gen, "登録して")  # 見分け済み：今度は送る前の確認（札）が出る
    assert again["ok"] is True and "decide_first" not in again and again.get("token")
    assert len(w.brain.of("app_action")) == 1  # 見分けは1回だけ
    assert w.brain.of("device_list") == []
    again_no_token = w.api.ai_start(gen, "登録して", "default")
    assert again_no_token["ok"] is False and again_no_token["code"] == "confirm_required"
    assert len(w.brain.of("app_action")) == 1


def test_changing_the_request_or_the_attachment_asks_the_part_again(world):
    w = world()
    w.brain.respond["app_action"] = lambda prompt: reply("investigate", text="調べる")
    gen = w.connect()
    w.attach(gen, "a.csv", CSV_OTHER)
    w.api.ai_start(gen, "登録して", "default")
    assert w.api.ai_attach_preview(gen, "登録して")["ok"] is True and "decide_first" not in w.api.ai_attach_preview(gen, "登録して")
    assert w.api.ai_attach_preview(gen, "これも登録して") == {"ok": True, "decide_first": True}  # 依頼の文が変わった
    w.api.ai_attach_file(gen, "b.csv", __import__("base64").b64encode(CSV_TEMPLATE.encode("utf-8")).decode("ascii"))
    assert w.api.ai_attach_preview(gen, "登録して") == {"ok": True, "decide_first": True}  # 添付が変わった


def test_a_pasted_list_in_a_connected_tab_never_goes_down_the_investigation_path(world):
    w = world()
    w.brain.respond["app_action"] = lambda prompt: reply("investigate", text="調べる")  # 見分けの部品が調査と答えても
    gen = w.connect()
    pasted = "登録して\nサイト,機器,アドレス\n東京,sw-c1,203.0.113.31\n東京,sw-c2,203.0.113.32"
    w.script_list(lambda prompt: device_list_reply("table", reading=OTHER_READING))
    result = w.api.ai_start(gen, pasted, "default")
    assert result["ok"] is True
    card = w.wait_ask(gen, "register_send")  # 送る前の確認が先
    assert w.brain.of("app_action") == [] and w.brain.of("device_list") == [] and w.brain.of("intake") == []
    assert "203.0.113.31" in card["text"]
    assert w.answer(gen, card, card["cancel_value"])["ok"] is True
    w.finished(gen)
    assert w.brain.of("device_list") == []
    others = [e for e in w.rig.screen.events if e["type"] != "ai_ask"]  # 確認のカード以外には、一覧の中身は出ない
    assert "203.0.113.31" not in json.dumps(others, ensure_ascii=False) and "203.0.113.31" not in w.task_text()


def test_ai_attach_file_and_remove_accept_the_pane_number_of_a_tab_that_is_not_connected(world):
    w = world()
    pane = w.pane()
    result = w.attach(pane, "list.csv", CSV_TEMPLATE)
    attachments = result["attachments"]
    assert [item["name"] for item in attachments] == ["list.csv"]
    removed = w.api.ai_attach_remove(pane, attachments[0]["id"])
    assert removed["ok"] is True and removed["attachments"] == []
    assert w.api.ai_attach_preview(pane, "登録して")["ok"] is False  # 接続していないタブには、送る前の確認のダイアログは無い
    assert w.api.ai_attach_options(pane, 1, {})["ok"] is False
    assert w.api.ai_attach_file(424242, "x.csv", "eA==")["ok"] is False
