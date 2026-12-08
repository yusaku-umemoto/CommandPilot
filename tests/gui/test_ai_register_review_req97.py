"""AI の欄の機器の一括登録（REQ-97）のレビュー後の追加：貼り付けた一覧の依頼の切り出し（一覧の行を依頼の文にしない）・日本語のひな形を貼り付けたら LLM を呼ばない・
ユーザー名・enable・SNMP のコミュニティ・パスワードらしい列の値が、LLM へ送る文・作業記録・監査ログ・画面へ渡す JSON のどこにも無いこと。LLM は偽、機器は書かない。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from commandpilot.settings.devices import template as template_mod
from tests.gui.register_support import RegWorld, device_list_reply, table_reading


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


def everything(w: RegWorld, *, without_events: tuple[str, ...] = ()) -> str:
    """LLM へ送った文・作業記録・監査ログ・画面へ渡した全部の JSON を1つの文字にする。"""
    events = [e for e in w.rig.screen.events if e["type"] not in without_events]
    return json.dumps({"llm": w.brain.calls, "task": w.task_text(), "audit": w.audit_rows(), "screen": events}, ensure_ascii=False)


def records(w: RegWorld, *, without_events: tuple[str, ...] = ("ai_ask",)) -> str:
    """作業記録・監査ログ・（確認の画面以外の）画面へ渡した JSON を1つの文字にする。REQ-101：LLM へ送る一覧と確認の画面には値が入る（送る前に人が見る）ので、ここには入れない。"""
    events = [e for e in w.rig.screen.events if e["type"] not in without_events]
    return json.dumps({"task": w.task_text(), "audit": w.audit_rows(), "screen": events}, ensure_ascii=False)


def test_a_pasted_row_with_a_register_word_and_a_password_never_reaches_the_request_the_audit_or_the_task(world):
    w = world()
    w.script_list(lambda prompt: device_list_reply("table", reading=table_reading(columns=[{"role": "name", "column": 1}, {"role": "host", "column": 2}], platform_values=[], platform_default="linux")))
    pane = w.pane()
    pasted = "登録して\n機器名,ホスト,備考,パスワード\nsw-r1,198.51.100.41,移設後に登録する,Hunter77x\nsw-r2,198.51.100.42,フォルダを分けて登録する,Other88y"
    assert w.start(pane, pasted)["ok"] is True
    card = w.wait_ask(pane, "register_send")
    assert "Hunter77x" in card["text"] and "Other88y" in card["text"]  # REQ-101：一覧は伏せずにそのまま見せる
    assert "パスワード" in card["warning"] and "移設後に登録する" in card["text"]  # 備考の語は一覧の中身（送る前に人が見る文）
    assert w.brain.of("device_list") == []  # 確認の前に送らない
    w.send_ok(pane, card)
    table = w.wait_ask(pane, "register_table")
    assert [row["name"] for row in table["rows"]] == ["sw-r1", "sw-r2"]
    sent = json.dumps(w.brain.of("device_list"), ensure_ascii=False)
    assert "登録して" in sent and "移設後に登録する" in sent and "Hunter77x" in sent  # 備考は一覧の側（依頼の文の側ではない）。一覧は伏せずに送る
    request_blocks = [call["依頼の文"] for call in w.brain.of("device_list")]
    assert request_blocks == ["登録して"]
    assert w.brain.of("device_list")[0]["一覧の中身"] == card["text"]  # 見せた文と送った文が同じ
    w.register(pane, table)
    w.finished(pane)
    text = records(w)
    assert "Hunter77x" not in text and "Other88y" not in text and "sw-r1" not in w.task_text()  # 作業記録・監査ログに、一覧の中身は無い
    assert "Hunter77x" not in w.devices_file.read_text("utf-8") and "Other88y" not in w.devices_file.read_text("utf-8")  # 登録した機器に、パスワードの値は無い
    requests = [row.get("request", "") for row in w.audit_rows() if row.get("kind") == "ai_app_action"]
    assert requests and all("sw-r1" not in item and "移設後" not in item for item in requests)


@pytest.mark.parametrize("delimiter", ["\t", ","])
def test_the_japanese_template_pasted_goes_to_the_table_without_calling_the_llm_and_without_sending(world, tmp_path: Path, delimiter: str):
    path = tmp_path / "template.csv"
    template_mod.write_template(path)
    header = path.read_text(encoding="utf-8-sig").splitlines()[0]
    width = len(header.split(","))
    names = header.split(",")
    row = ["sw-t1", "192.0.2.151", "ssh"] + [""] * (width - 3)
    row[names.index("機種")] = "linux"
    row[names.index("フォルダ")] = "東京/貼付"
    pasted = "登録して\n" + delimiter.join(header.split(",")) + "\n" + delimiter.join(row)
    w = world()
    pane = w.pane()
    assert w.start(pane, pasted)["ok"] is True
    table = w.wait_ask(pane, "register_table")
    assert w.brain.of("device_list") == [] and w.asks(pane, "register_send") == []
    assert [item["name"] for item in table["rows"]] == ["sw-t1"] and table["revisions_left"] == 0  # 直してもらう（AI を呼ぶ）は無い
    started = w.rig.screen.of("ai_app_started")[-1]
    assert started["pasted_lines"] == 2 and "sw-t1" not in json.dumps(started, ensure_ascii=False)


def test_the_values_of_the_username_enable_snmp_and_password_columns_are_nowhere_when_a_title_row_is_above(world):
    w = world()
    w.script_list(lambda prompt: device_list_reply("table", reading=table_reading(
        header_row=2, columns=[{"role": "name", "column": 2}, {"role": "host", "column": 3}, {"role": "username", "column": 4}, {"role": "credential", "column": 5}],
        platform_values=[], platform_default="linux")))
    pane = w.pane()
    csv_text = ("機器一覧,2026年12月版,,,,,,\n"
                "拠点,機器名,ホスト,SSH user,認証情報,enable,SNMP community,PW\n"
                "東京,sw-u1,198.51.100.51,usr-Aa11,cred-Bb22,en-Cc33,comm-Dd44,pw-Ee55\n"
                "東京,sw-u2,198.51.100.52,usr-Ff66,cred-Gg77,en-Hh88,comm-Ii99,pw-Jj00\n")
    w.attach(pane, "devices.csv", csv_text)
    w.start(pane, "登録して")
    card = w.wait_ask(pane, "register_send")
    values = ("usr-Aa11", "cred-Bb22", "en-Cc33", "comm-Dd44", "pw-Ee55", "usr-Ff66", "cred-Gg77", "en-Hh88", "comm-Ii99", "pw-Jj00")
    assert all(value in card["text"] for value in values)  # REQ-101：伏せずにそのまま見せる（送るかどうかは人が決める）
    assert "dropped_columns" not in card and card["warning"]
    w.send_ok(pane, card)
    table = w.wait_ask(pane, "register_table")
    assert [row["name"] for row in table["rows"]] == ["sw-u1", "sw-u2"]
    sent = w.brain.of("device_list")[0]["一覧の中身"]
    assert sent == card["text"] and all(value in sent for value in values)  # 見せた文と送った文が同じ
    w.register(pane, table)
    w.finished(pane)
    text = records(w)  # 認証情報の名前は、確かめの表（ai_ask）にだけ出る
    assert "cred-Bb22" not in text and "cred-Gg77" not in text
    for value in ("en-Cc33", "comm-Dd44", "pw-Ee55", "en-Hh88", "comm-Ii99", "pw-Jj00", "usr-Aa11", "usr-Ff66"):
        assert value not in text, value  # enable・SNMP・パスワード・ユーザー名の値は、作業記録・監査ログ・画面（確認以外）のどこにも無い
    saved = w.devices_file.read_text("utf-8")
    for value in ("en-Cc33", "comm-Dd44", "pw-Ee55", "en-Hh88", "comm-Ii99", "pw-Jj00"):
        assert value not in saved, value  # 登録した機器に、パスワードなどの値は無い


def test_a_pasted_list_with_an_attachment_is_refused_without_the_list_body_in_the_task_record_and_keeps_the_attachment(world):
    w = world()
    pane = w.pane()
    w.attach(pane, "other.csv", "name,host,kind\nsw-z1,192.0.2.61,ssh\n")
    pasted = "機器名,ホスト,備考,パスワード\nsw-p1,198.51.100.61,移設後に登録する,Hunter77x\nsw-p2,198.51.100.62,フォルダを分けて登録する,Other88y\nsw-p3,198.51.100.63,通常,Third99z"
    result = w.start(pane, pasted)
    w.finished(pane)
    assert result.get("attachments_cleared") is not True  # 断ったときは、添付を預かりに残す
    assert any("一緒には使えません" in line for line in w.lines(pane))
    text = everything(w)
    for value in ("Hunter77x", "Other88y", "Third99z", "sw-p1", "198.51.100.61"):
        assert value not in text, value
    assert w.brain.calls == [] and w.asks(pane) == []
    removed = w.api.ai_attach_remove(pane, 1)  # 添付は、まだ預かりにある（外せる）
    assert removed["ok"] is True and removed["attachments"] == []


def test_a_pasted_list_with_no_request_line_uses_the_fixed_request_and_never_the_whole_text(world):
    w = world()
    pane = w.pane()
    pasted = "機器名,ホスト,備考,パスワード\nsw-p1,198.51.100.61,移設後に登録する,Hunter77x\nsw-p2,198.51.100.62,通常,Other88y"
    w.script_list(lambda prompt: device_list_reply("cannot", reason="一覧として読めない"))
    w.start(pane, pasted)
    card = w.wait_ask(pane, "register_send")
    assert "Hunter77x" in card["text"] and w.brain.of("device_list") == []  # 確認の画面には全部出る。送るのは確認のあと
    w.answer(pane, card, card["cancel_value"])
    w.finished(pane)
    assert w.brain.of("device_list") == []  # やめたら何も送らない
    text = records(w)
    assert "Hunter77x" not in text and "Other88y" not in text and "sw-p1" not in text
    requests = [row.get("request", "") for row in w.audit_rows() if row.get("kind") == "ai_app_action"]
    assert requests and set(requests) <= {"登録して"}
