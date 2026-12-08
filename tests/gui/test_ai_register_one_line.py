"""1行の頼みに機器が書かれているとき（「機器一覧に 192.0.2.21 Ubuntu002 を登録して欲しい」）の一括登録。決定者がこの Mac で試して見つけた（2026-12-08）：
1行の入力は貼り付けた一覧と見なされず、見分けの部品が一括登録と決めても「一覧のファイルを添付するか…」と断っていた。
今は、頼みの文の中の一覧らしい部分を一覧として使い、送る前の確認を出してから送る。LLM は偽。値はすべて架空（アドレスは 192.0.2.0/24 など）。
"""

from __future__ import annotations

import pytest

from commandpilot.flows import device_register as reg
from tests.flows.investigate_support import device_list_reply
from tests.gui.register_support import RegWorld

REQUEST_TEXT = "機器一覧に192.0.2.21 Ubuntu002 を登録して欲しい"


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


def test_a_one_line_request_with_a_device_goes_through_the_send_confirmation_and_registers_it(world):
    w = world()
    w.script_list(lambda prompt: device_list_reply("rows", rows=[{"name": "Ubuntu002", "host": "192.0.2.21", "kind": "ssh", "platform": "", "folder": ""}]))
    pane = w.pane()
    assert w.start(pane, REQUEST_TEXT)["ok"] is True
    confirm = w.wait_ask(pane, "register_send")
    assert "192.0.2.21 Ubuntu002" in json_text(confirm)  # 送る文を確認で見せる
    assert w.brain.of("device_list") == []  # 確認の前には、一覧の部品へ送らない
    w.send_ok(pane, confirm)
    card = w.wait_ask(pane, "register_table")
    item = card["not_imported"][0]
    assert item["name"] == "Ubuntu002" and item["pickable"] and item["needs_folder"]
    assert w.answer(pane, card, {"action": "platform", "row": item["row"], "platform": "linux"})["ok"] is True
    card = w.wait_ask(pane, "register_table", 2)
    assert w.answer(pane, card, {"action": "folder_all", "folder": "大阪"})["ok"] is True
    card = w.wait_ask(pane, "register_table", 3)
    assert [row["name"] for row in card["rows"]] == ["Ubuntu002"]
    w.register(pane, card)
    w.finished(pane)
    device = next(device for device in w.device_list().devices if device.name == "Ubuntu002")
    assert (device.host, device.platform, device.folder) == ("192.0.2.21", "linux", ("大阪",))


def test_a_one_line_request_without_a_list_is_still_refused(world):
    w = world()
    pane = w.pane()
    assert w.start(pane, "機器を登録したい")["ok"] is True
    w.finished(pane)
    assert any(reg.TEXT_NO_DEVICE_IN_REQUEST in line for line in w.lines(pane))  # アドレスの打ち間違いを先に疑ってもらう文
    assert w.asks(pane, "register_send") == []


def test_a_mistyped_address_is_told_as_an_unreadable_address(world):
    w = world()
    pane = w.pane()
    assert w.start(pane, "Ubuntu002 を 19268.10.21で登録して")["ok"] is True
    w.finished(pane)
    lines = w.lines(pane)
    assert any("アドレスが読めませんでした" in line and "打ち間違い" in line for line in lines)
    assert not any(reg.TEXT_NO_LIST in line for line in lines)
    assert w.asks(pane, "register_send") == []


def json_text(value: object) -> str:
    import json

    return json.dumps(value, ensure_ascii=False)
