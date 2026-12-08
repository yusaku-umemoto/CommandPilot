"""AI の欄の機器の一括登録（REQ-97。``gui/app_register.py``・``gui/app_actions.py``・``gui/ai_pane.py``・ブリッジの ``ai_app_*``）：
今のひな形は LLM を呼ばずに確認の表が出る・送る前の確認が先で、確認の前に一覧の中身を1文字も送らない・パスワードらしい列の値は LLM にも作業記録にも渡らない・
登録は［登録］を押すまで devices.json に何も書かない・書くときは監査ログが先（requested_by は ai）・直前の1回だけ戻せる。LLM は偽、機器は書かない。
"""

from __future__ import annotations

import json

import pytest

from tests.gui.register_support import CSV_OTHER, CSV_TEMPLATE, OTHER_READING, SECRETS, RegWorld, act, device_list_reply, reply, table_reading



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


def test_template_headers_register_without_calling_the_llm(world):
    w = world()
    pane = w.pane()
    w.attach(pane, "list.csv", CSV_TEMPLATE)
    before = w.device_names()
    assert w.start(pane, "登録して")["ok"] is True
    table = w.wait_ask(pane, "register_table")
    assert w.brain.calls == []  # LLM を呼ばない
    assert w.asks(pane, "register_send") == []  # 送らないので、送る前の確認も出ない
    assert [row["name"] for row in table["rows"]] == ["sw-a1", "srv-a2"]
    assert w.device_names() == before  # ［登録］を押すまで、何も書かない
    assert w.register(pane, table)["ok"] is True
    w.finished(pane)
    assert w.device_names() == sorted([*before, "sw-a1", "srv-a2"])
    event = w.registered(pane)[0]
    assert event["count"] == 2 and event["undo_available"] is True and "東京/新館" in event["folders"]
    assert w.device_list().folder(("東京", "新館")) is not None
    assert [e for e in w.asks(pane) if e["kind"] not in ("register_table",)] == []


def test_registered_rows_carry_requested_by_ai_in_the_audit_log_and_the_audit_comes_first(world):
    w = world()
    pane = w.pane()
    w.attach(pane, "list.csv", CSV_TEMPLATE)
    w.start(pane, "登録して")
    table = w.wait_ask(pane, "register_table")
    w.register(pane, table)
    w.finished(pane)
    rows = w.audit_rows()
    placed = [r for r in rows if r.get("kind") == "device_placed" and r.get("device") in ("sw-a1", "srv-a2")]
    assert len(placed) == 2 and all(r.get("requested_by") == "ai" and r.get("source") == "import" for r in placed)
    actions = [r for r in rows if r.get("kind") == "ai_app_action"]
    before = [r for r in actions if r.get("op") == "register_devices" and r.get("phase") == "before"]
    assert len(before) == 1 and sorted(before[0]["devices"]) == ["srv-a2", "sw-a1"] and before[0]["outcome"] == "planned"
    assert rows.index(before[0]) < rows.index(placed[0])  # 行う前の記録が先（監査ログ → devices.json）
    other = [r for r in rows if r.get("kind") == "device_placed" and "requested_by" in r and r.get("device") not in ("sw-a1", "srv-a2")]
    assert other == []  # 欄は、AI からの登録の記録にだけ付く


def test_other_headers_ask_to_confirm_before_sending_and_send_nothing_before(world):
    w = world()
    w.script_list(lambda prompt: device_list_reply("table", reading=OTHER_READING))
    pane = w.pane()
    w.attach(pane, "devices.csv", CSV_OTHER)
    assert w.start(pane, "登録して")["ok"] is True
    card = w.wait_ask(pane, "register_send")
    assert w.brain.of("device_list") == []  # 確認の前に、一覧の中身は1文字も送らない
    assert "sw-b1" not in json.dumps(w.brain.calls, ensure_ascii=False) and "198.51.100.11" not in json.dumps(w.brain.calls, ensure_ascii=False)  # 見分けの部品にも、一覧の中身は渡らない
    assert card["list_name"] == "devices.csv" and "sw-b1" in card["text"] and "198.51.100.11" in card["text"]
    for secret in SECRETS:  # REQ-101：一覧は伏せずにそのまま送るので、確認の文に値が全部出る（送るかどうかは人が決める）
        assert secret in card["text"]
    assert "パスワード" in card["warning"] and "伏せずにそのまま送ります" in card["warning"] and "伏せずにそのまま送ります" in card["send_note"]
    assert "dropped_columns" not in card and "masked_lines" not in card and "no_raw_note" not in card
    assert card["profile"] and card["destination"]
    assert w.send_ok(pane, card)["ok"] is True
    table = w.wait_ask(pane, "register_table")
    assert [part for part, _ in w.brain.calls] == ["app_action", "device_list"]
    sent = w.brain.of("device_list")[0]
    assert sent["一覧の中身"] == card["text"]  # 確認で見せた文と、偽の LLM が受け取った一覧の中身が同じ（REQ-101）
    assert all(secret in sent["一覧の中身"] for secret in SECRETS)  # 伏せずにそのまま送る
    assert all(secret not in w.task_text() for secret in SECRETS)  # 作業記録には、一覧の中身を書かない
    assert all(secret not in json.dumps(w.audit_rows(), ensure_ascii=False) for secret in SECRETS)
    assert [row["name"] for row in table["rows"]] == ["sw-b1", "srv-b2"] and [row["host"] for row in table["rows"]] == ["198.51.100.11", "198.51.100.12"]
    assert table["secret_columns"] == []  # 確かめの表の「読まなかった列」は、台帳の取り込みが読まない列だけ（REQ-101）
    w.register(pane, table)
    w.finished(pane)
    assert "sw-b1" in w.device_names() and "srv-b2" in w.device_names()
    sends = [r for r in w.audit_rows() if r.get("kind") == "ai_app_action" and r.get("phase") == "send_confirm"]
    assert len(sends) == 1 and sends[0]["outcome"] == "sent" and "devices.csv" in sends[0]["target"]
    assert w.asks(pane, "register_send") == [card]  # 確認は1回だけ


def test_cancelling_the_send_confirmation_sends_nothing_and_writes_nothing(world):
    w = world()
    w.script_list(lambda prompt: device_list_reply("table", reading=OTHER_READING))
    pane = w.pane()
    w.attach(pane, "devices.csv", CSV_OTHER)
    before = w.device_names()
    w.start(pane, "登録して")
    card = w.wait_ask(pane, "register_send")
    assert w.answer(pane, card, card["cancel_value"])["ok"] is True
    w.finished(pane)
    assert w.brain.of("device_list") == [] and w.device_names() == before
    assert any("やめ" in line for line in w.lines(pane))
    cancelled = [r for r in w.audit_rows() if r.get("kind") == "ai_app_action" and r.get("phase") == "send_confirm"]
    assert cancelled and cancelled[0]["outcome"] == "cancelled"


def test_the_send_answer_needs_the_binding_of_what_was_shown(world):
    w = world()
    w.script_list(lambda prompt: device_list_reply("table", reading=OTHER_READING))
    pane = w.pane()
    w.attach(pane, "devices.csv", CSV_OTHER)
    w.start(pane, "登録して")
    card = w.wait_ask(pane, "register_send")
    for bad in (None, "", "x" * 64, card["binding"][:-1]):
        refused = w.answer(pane, card, card["send_value"], bad)
        assert refused["ok"] is False and refused["code"] == "bad_answer"
    assert w.brain.of("device_list") == []  # 照合値が無い・違う［送る］は、送らない
    assert w.answer(pane, card, "approve", card["binding"])["ok"] is False  # 承認の答えは使えない
    assert w.answer(pane, card, card["send_value"], card["binding"])["ok"] is True
    w.wait_ask(pane, "register_table")


def test_a_register_answer_is_not_an_approval_and_approval_answers_are_not_register_answers(world):
    w = world()
    pane = w.pane()
    w.attach(pane, "list.csv", CSV_TEMPLATE)
    w.start(pane, "登録して")
    table = w.wait_ask(pane, "register_table")
    for bad in ("approve", "register", ["x"], {"action": "register", "rows": []}, {"action": "register", "rows": [999]}, {"action": "register", "rows": [2, 2]},
                {"action": "register", "rows": [True]}, {"action": "register", "rows": [2], "extra": 1}, {"action": "revise", "text": ""},
                {"action": "platform", "row": 2, "platform": "linux"}):
        refused = w.answer(pane, table, bad, table.get("binding_hash"))
        assert refused["ok"] is False and refused["code"] == "bad_answer", bad
    assert w.device_names() == w.device_names()
    assert w.answer(pane, table, "cancel")["ok"] is True
    w.finished(pane)
    assert "sw-a1" not in w.device_names()
