"""AI の欄の機器の一括登録（REQ-97）の続き：元に戻す・文の一覧・聞き返しと直し・機種の選び・貼り付けた一覧・作業記録に一覧の中身が残らないこと。LLM は偽、機器は書かない。"""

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


def registered_world(world) -> tuple[RegWorld, int]:
    w = world()
    pane = w.pane()
    w.attach(pane, "list.csv", CSV_TEMPLATE)
    w.start(pane, "登録して")
    table = w.wait_ask(pane, "register_table")
    w.register(pane, table)
    w.finished(pane)
    return w, pane


# ---------------------------------------------------------------- 元に戻す


def test_the_undo_button_shows_what_will_be_removed_and_removes_it_only_after_the_press(world):
    w, pane = registered_world(world)
    before = w.device_names()
    assert "sw-a1" in before
    assert w.api.ai_app_undo(pane)["ok"] is True
    card = w.wait_ask(pane, "undo_confirm")
    assert sorted(card["devices"]) == ["srv-a2", "sw-a1"] and "東京/新館" in card["folders"]
    assert w.device_names() == before  # ［元に戻す］を押すまで、何も消さない
    assert w.answer(pane, card, "approve")["ok"] is False  # 承認の答えは使えない
    assert w.answer(pane, card, card["undo_value"])["ok"] is True
    w.finished(pane, 2)
    names = w.device_names()
    assert "sw-a1" not in names and "srv-a2" not in names and len(names) == len(before) - 2
    assert w.device_list().folder(("東京", "新館")) is None
    rows = w.audit_rows()
    undo = [r for r in rows if r.get("kind") == "ai_app_action" and r.get("op") == "undo_registration"]
    assert [r["phase"] for r in undo] == ["undo_before"] and undo[0]["outcome"] == "planned"
    after = rows[rows.index(undo[0]) + 1:]
    cleared = [r for r in after if r.get("kind") == "protected_setting_changed" and r.get("place") in ("device:sw-a1", "device:srv-a2")]
    assert {r["place"] for r in cleared} == {"device:sw-a1", "device:srv-a2"} and all(r.get("requested_by") == "ai" and r["after"] is None for r in cleared)  # 戻す記録にも印が付く
    assert rows.index(undo[0]) < rows.index(cleared[0])  # 監査ログが先


def test_the_undo_works_only_once_and_the_second_press_says_there_is_nothing_to_undo(world):
    w, pane = registered_world(world)
    w.api.ai_app_undo(pane)
    card = w.wait_ask(pane, "undo_confirm")
    w.answer(pane, card, card["undo_value"])
    w.finished(pane, 2)
    second = w.api.ai_app_undo(pane)
    assert second["ok"] is False and second["code"] == "no_registration"
    assert len(w.asks(pane, "undo_confirm")) == 1


def test_cancelling_the_undo_card_keeps_the_devices_and_the_undo_stays_possible(world):
    w, pane = registered_world(world)
    before = w.device_names()
    w.api.ai_app_undo(pane)
    card = w.wait_ask(pane, "undo_confirm")
    assert w.answer(pane, card, card["cancel_value"])["ok"] is True
    w.finished(pane, 2)
    assert w.device_names() == before
    assert w.api.ai_app_undo(pane)["ok"] is True  # やめても、戻せる登録は残る
    w.wait_ask(pane, "undo_confirm", 2)


def test_nothing_to_undo_before_any_registration_and_for_unknown_tabs(world):
    w = world()
    pane = w.pane()
    nothing = w.api.ai_app_undo(pane)
    assert nothing["ok"] is False and nothing["code"] == "no_registration"
    gone = w.api.ai_app_undo(987654)
    assert gone["ok"] is False and gone["code"] == "no_tab"
    assert w.asks(pane) == []


def test_undo_by_a_request_in_words_goes_through_the_same_confirmation(world):
    w, pane = registered_world(world)
    w.brain.respond["app_action"] = lambda prompt: reply("actions", [act("undo_registration")])
    before = w.device_names()
    assert w.api.ai_app_start(pane, "さっきの登録を戻して", "default")["ok"] is True
    card = w.wait_ask(pane, "undo_confirm")
    assert w.device_names() == before
    w.answer(pane, card, card["undo_value"])
    w.finished(pane, 2)
    assert "sw-a1" not in w.device_names()


def test_devices_changed_or_removed_after_the_registration_are_kept_or_left_out_of_the_undo_card(world):
    from commandpilot.settings.devices.store import load_devices, save_devices

    w, pane = registered_world(world)
    current = load_devices(w.devices_file)
    changed = current.find_device("srv-a2")
    assert changed is not None
    from dataclasses import replace

    others = [replace(device, host="192.0.2.222") if device.name == "srv-a2" else device for device in current.devices]
    save_devices(w.devices_file, replace(current, devices=tuple(others)))
    w.api.ai_app_undo(pane)
    card = w.wait_ask(pane, "undo_confirm")
    assert card["devices"] == ["sw-a1"]  # 登録の後に直された機器は、戻さない
    assert card["keep"]  # 残す理由を見せる
    w.answer(pane, card, card["undo_value"])
    w.finished(pane, 2)
    names = w.device_names()
    assert "sw-a1" not in names and "srv-a2" in names


# ---------------------------------------------------------------- 文の一覧・聞き返し・直し・機種の選び


TEXT_LIST = "新館のスイッチ sw-t1 は 192.0.2.201 です\nサーバ srv-t2 は 192.0.2.202 です\n"


def text_rows(*items: tuple[str, str]) -> list[dict]:
    return [{"name": name, "host": host, "kind": "ssh", "platform": "cisco-ios", "folder": "東京/新館"} for name, host in items]


def test_a_text_list_goes_through_the_llm_and_only_rows_written_in_the_original_are_registered(world):
    w = world()
    w.script_list(lambda prompt: device_list_reply("rows", rows=text_rows(("sw-t1", "192.0.2.201"), ("srv-t2", "192.0.2.202"), ("ghost-9", "192.0.2.209"))))
    pane = w.pane()
    w.attach(pane, "memo.txt", TEXT_LIST)
    w.start(pane, "登録して")
    card = w.wait_ask(pane, "register_send")
    assert "sw-t1" in card["text"]
    w.send_ok(pane, card)
    table = w.wait_ask(pane, "register_table")
    assert [row["name"] for row in table["rows"]] == ["sw-t1", "srv-t2"]
    assert [item["name"] for item in table["not_imported"]] == ["ghost-9"]  # 元の文に無い名前は、登録しない
    assert "元の文" in table["not_imported"][0]["reason"]
    w.register(pane, table)
    w.finished(pane)
    assert "sw-t1" in w.device_names() and "ghost-9" not in w.device_names()
    placed = {d.name: d for d in w.device_list().devices}
    assert placed["sw-t1"].host == "192.0.2.201"  # 値は元の文からそのまま


def test_the_llm_may_ask_back_at_most_twice_and_then_the_request_stops_without_writing(world):
    w = world()
    ask = lambda prompt: device_list_reply("ask", questions=[{"text": "どのフォルダに入れますか", "choices": ["東京", "大阪"], "recommended": None}])  # noqa: E731
    w.script_list(ask)
    pane = w.pane()
    w.attach(pane, "devices.csv", CSV_OTHER)
    before = w.device_names()
    w.start(pane, "登録して")
    w.send_ok(pane, w.wait_ask(pane, "register_send"))
    for number in (1, 2):
        question = w.wait_ask(pane, "ai_question", number)
        assert w.api.ai_answer(pane, question["id"], [{"choice": 1}])["ok"] is True
    w.finished(pane)
    assert len(w.brain.of("device_list")) == 3  # 初めの1回 + 聞き返しの後の2回
    assert w.device_names() == before and len(w.asks(pane, "ai_question")) == 2
    assert w.asks(pane, "register_table") == []
    assert any("決められませんでした" in line and "何も登録していません" in line for line in w.lines(pane))  # 聞き返しの後の呼び出しは、もう聞き返せない


def test_the_answer_to_an_ask_back_is_passed_to_the_part_and_the_list_is_not_sent_again_for_confirmation(world):
    w = world()
    calls: list[str] = []

    def respond(prompt: str):
        calls.append(prompt)
        if len(calls) == 1:
            return device_list_reply("ask", questions=[{"text": "どのフォルダですか", "choices": ["東京", "大阪"], "recommended": None}])
        return device_list_reply("table", reading=OTHER_READING)

    w.script_list(respond)
    pane = w.pane()
    w.attach(pane, "devices.csv", CSV_OTHER)
    w.start(pane, "登録して")
    w.send_ok(pane, w.wait_ask(pane, "register_send"))
    question = w.wait_ask(pane, "ai_question")
    w.api.ai_answer(pane, question["id"], [{"choice": 2}])
    w.wait_ask(pane, "register_table")
    assert len(calls) == 2 and "大阪" in calls[1]
    assert len(w.asks(pane, "register_send")) == 1  # 送る前の確認は、1回の依頼で1回だけ
    for secret in SECRETS:  # REQ-101：一覧は伏せずに、確認した文のまま送る（聞き返しの答えのあとも同じ文）
        assert all(secret in prompt for prompt in calls)


def test_revising_calls_the_part_again_up_to_three_times_and_then_the_button_is_gone(world):
    w = world()
    w.script_list(lambda prompt: device_list_reply("table", reading=OTHER_READING))
    pane = w.pane()
    w.attach(pane, "devices.csv", CSV_OTHER)
    w.start(pane, "登録して")
    w.send_ok(pane, w.wait_ask(pane, "register_send"))
    table = w.wait_ask(pane, "register_table")
    assert table["revisions_left"] == 3
    for number in (1, 2, 3):
        table = w.wait_ask(pane, "register_table", number)
        assert table["revisions_left"] == 3 - (number - 1)
        assert w.answer(pane, table, {"action": "revise", "text": f"大阪は別のフォルダに {number}"})["ok"] is True
    last = w.wait_ask(pane, "register_table", 4)
    assert last["revisions_left"] == 0
    assert w.answer(pane, last, {"action": "revise", "text": "もう1回"})["ok"] is False  # 4回目は受けない
    assert len(w.brain.of("device_list")) == 4 and len(w.asks(pane, "register_send")) == 1
    assert "大阪は別のフォルダに 3" in w.brain.of("device_list")[3]["直してほしいこと"]
    w.answer(pane, last, "cancel")
    w.finished(pane)


def test_a_platform_picked_for_an_unsupported_row_is_used_and_picking_nothing_takes_it_back(world):
    w = world()
    reading = table_reading(columns=[{"role": "name", "column": 1}, {"role": "host", "column": 2}, {"role": "platform", "column": 3}], platform_values=[{"value": "IOS", "to": "cisco-ios"}])
    w.script_list(lambda prompt: device_list_reply("table", reading=reading))
    pane = w.pane()
    w.attach(pane, "devices.csv", CSV_OTHER)
    w.start(pane, "登録して")
    w.send_ok(pane, w.wait_ask(pane, "register_send"))
    table = w.wait_ask(pane, "register_table")
    assert [row["name"] for row in table["rows"]] == ["sw-b1"]
    pickable = [item for item in table["not_imported"] if item["pickable"]]
    assert [item["name"] for item in pickable] == ["srv-b2"]
    row = pickable[0]["row"]
    assert w.answer(pane, table, {"action": "platform", "row": row, "platform": "linux"})["ok"] is True
    after = w.wait_ask(pane, "register_table", 2)
    assert [r["name"] for r in after["rows"]] == ["sw-b1", "srv-b2"]
    assert w.answer(pane, after, {"action": "platform", "row": row, "platform": ""})["ok"] is True
    again = w.wait_ask(pane, "register_table", 3)
    assert [r["name"] for r in again["rows"]] == ["sw-b1"]
    assert w.answer(pane, again, {"action": "platform", "row": row, "platform": "linux"})["ok"] is True
    third = w.wait_ask(pane, "register_table", 4)
    w.register(pane, third)
    w.finished(pane)
    assert {d.name: d.platform for d in w.device_list().devices}["srv-b2"] == "linux"


# ---------------------------------------------------------------- 貼り付けた一覧


PASTED = "登録して\nname\thost\tkind\tfolder\tplatform\nsw-p1\t192.0.2.111\tssh\t東京/貼付\tcisco-ios\nsrv-p2\t192.0.2.112\tssh\t東京/貼付\tlinux"


def test_a_pasted_list_skips_the_deciding_part_and_the_body_is_kept_out_of_the_task_record_the_audit_and_the_events(world):
    w = world()
    pane = w.pane()
    result = w.start(pane, PASTED)
    assert result["ok"] is True
    table = w.wait_ask(pane, "register_table")
    assert [row["name"] for row in table["rows"]] == ["sw-p1", "srv-p2"]
    assert w.brain.calls == []  # 貼り付けた一覧は、見分けの部品を呼ばず、ひな形なら LLM も呼ばない
    started = w.rig.screen.of("ai_app_started")[-1]
    assert started["pasted_lines"] == 3 and "sw-p1" not in json.dumps(started, ensure_ascii=False)
    w.register(pane, table)
    w.finished(pane)
    assert {"sw-p1", "srv-p2"} <= set(w.device_names())
    for text in (w.task_text(), json.dumps(w.audit_rows(), ensure_ascii=False)):
        assert "192.0.2.111" not in text and "sw-p1,192" not in text
    every_event = json.dumps([e for e in w.rig.screen.events if e["type"] in ("ai_app_started", "ai_app_line", "ai_app_finished")], ensure_ascii=False)
    assert "192.0.2.111" not in every_event


def test_a_pasted_list_with_other_headers_asks_to_confirm_before_sending_even_without_an_attachment(world):
    w = world()
    w.script_list(lambda prompt: device_list_reply("table", reading=OTHER_READING))
    pane = w.pane()
    w.start(pane, "登録して\n" + "\t".join(["装置名", "管理IP", "機種", "パスワード"]) + "\nsw-q1\t198.51.100.21\tIOS\thunter2-secret\nsrv-q2\t198.51.100.22\tLinux\tpw-zzz-top")
    card = w.wait_ask(pane, "register_send")
    assert w.brain.of("device_list") == []
    assert "198.51.100.21" in card["text"] and all(secret in card["text"] for secret in SECRETS)  # REQ-101：伏せずにそのまま見せる
    w.send_ok(pane, card)
    table = w.wait_ask(pane, "register_table")
    assert [row["name"] for row in table["rows"]] == ["sw-q1", "srv-q2"]
    assert all(secret not in w.task_text() for secret in SECRETS) and "198.51.100.21" not in w.task_text()


# ---------------------------------------------------------------- 添付の決まり・一覧が無いとき・変わったとき


def test_without_any_list_the_request_says_to_attach_one_and_calls_nothing(world):
    w = world()
    pane = w.pane()
    w.start(pane, "登録して")
    w.finished(pane)
    assert any("添付" in line for line in w.lines(pane))
    assert w.asks(pane) == [] and w.brain.of("device_list") == []


def test_two_files_or_an_image_are_refused_and_nothing_is_sent(world):
    w = world()
    pane = w.pane()
    w.attach(pane, "a.csv", CSV_TEMPLATE)
    w.attach(pane, "b.csv", CSV_OTHER)
    before = w.device_names()
    w.start(pane, "登録して")
    w.finished(pane)
    assert w.asks(pane, "register_table") == [] and w.asks(pane, "register_send") == [] and w.device_names() == before
    assert w.brain.of("device_list") == []


def test_a_fingerprint_mismatch_after_the_confirmation_is_refused_and_nothing_is_sent(world, monkeypatch):
    from commandpilot.gui import app_register

    w = world()
    w.script_list(lambda prompt: device_list_reply("table", reading=OTHER_READING))
    pane = w.pane()
    w.attach(pane, "devices.csv", CSV_OTHER)
    original = app_register.reg.fingerprint
    calls = {"count": 0}

    def changing(*args, **kwargs):
        calls["count"] += 1
        value = original(*args, **kwargs)
        return value if calls["count"] == 1 else "0" * 64

    monkeypatch.setattr(app_register.reg, "fingerprint", changing)
    w.start(pane, "登録して")
    w.send_ok(pane, w.wait_ask(pane, "register_send"))
    w.finished(pane)
    assert w.brain.of("device_list") == [] and "sw-b1" not in w.device_names()
    assert w.asks(pane, "register_table") == []


def test_a_device_list_that_changed_after_the_table_was_shown_re_shows_the_table_without_writing(world):
    from dataclasses import replace

    from commandpilot.settings.devices.store import load_devices, save_devices

    w = world()
    pane = w.pane()
    w.attach(pane, "list.csv", CSV_TEMPLATE)
    w.start(pane, "登録して")
    table = w.wait_ask(pane, "register_table")
    current = load_devices(w.devices_file)
    first = current.devices[0]
    changed = [replace(first, host="192.0.2.250") if device is first else device for device in current.devices]
    save_devices(w.devices_file, replace(current, devices=tuple(changed)))
    before = w.device_names()
    # 先に sw-a1 と同じ名前の機器が別に増えた、という変化を作る
    current = load_devices(w.devices_file)
    extra = replace(current.devices[0], name="sw-a1", host="192.0.2.77")
    save_devices(w.devices_file, replace(current, devices=(*current.devices, extra)))
    assert w.register(pane, table)["ok"] is True
    again = w.wait_ask(pane, "register_table", 2)
    assert "変わ" in again["note"]
    assert w.device_names().count("sw-a1") == 1 and sorted(set(w.device_names()) - {"sw-a1"}) == sorted(set(before) - {"sw-a1"})
    w.answer(pane, again, "cancel")
    w.finished(pane)
