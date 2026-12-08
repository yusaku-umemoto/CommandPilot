"""REQ-105：AI の欄に貼った一覧の一括登録（文の一覧）で、名前の大文字・小文字・全角・半角の違いで落とさず、登録できる行が無いときは理由を会話に出す。
LLM は偽、機器は偽の端末。値はすべて架空（アドレスは 192.0.2.0/24・198.51.100.0/24・203.0.113.0/24）。

- 接続していないタブに依頼の行と一覧を貼る → 送る前の確認 → AI が SW01 を返す → 確かめの表に sw01 → 登録すると機器一覧に sw01 が入る。全角の ｓｗ01 も同じ
- AI が元の文に無い名前（sw02）だけを返す → 確かめの表は出ない。会話に「登録できる機器がありません」と「sw02：名前が元の文に…」が出る
- 全角のホストだけの行 → 会話に全角の理由が出る
- どの場合も、作業記録・監査ログに一覧の本文（アドレス）が無い。依頼が始まった知らせにも本文が無い
"""

from __future__ import annotations

import json

import pytest

from commandpilot.flows import device_register as reg
from commandpilot.gui import app_register
from tests.flows.investigate_support import device_list_reply
from tests.gui.register_support import RegWorld

REQUEST = "機器一覧に以下機器を追加してください"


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


def row(name: str, host: str) -> dict:
    return {"name": name, "host": host, "kind": "ssh", "platform": "cisco-ios", "folder": "東京"}


def paste(w: RegWorld, listing: str, rows: list[dict]) -> int:
    w.script_list(lambda prompt: device_list_reply("rows", rows=rows))
    pane = w.pane()
    assert w.start(pane, f"{REQUEST}\n{listing}")["ok"] is True
    w.send_ok(pane, w.wait_ask(pane, "register_send"))
    return pane


def nothing_leaks(w: RegWorld, pane: int, *needles: str) -> None:
    """作業記録・監査ログ・画面への知らせ（確認のカード以外）に、貼った一覧の本文が無い。"""
    assert not any(needle in w.task_text() for needle in needles)
    assert not any(needle in json.dumps(w.audit_rows(), ensure_ascii=False) for needle in needles)
    started = [event for event in w.rig.screen.of("ai_app_started") if event.get("gen") == pane]
    assert started and all(not any(needle in json.dumps(event, ensure_ascii=False) for needle in needles) for event in started)
    assert started[0]["pasted_lines"] == 1  # 行の数だけ。本文は送らない（画面は、自分が送った入力欄の文を吹き出しに出す）


@pytest.mark.parametrize(("listing", "returned"), [("sw01 192.0.2.21", "SW01"), ("ｓｗ01 192.0.2.21", "sw01"), ("sw01 192.0.2.21", "ｓｗ０１")])
def test_a_name_that_differs_only_in_case_or_width_is_registered_in_the_form_of_the_original(world, listing, returned):
    w = world()
    expected = listing.split()[0]
    pane = paste(w, listing, [row(returned, "192.0.2.21")])
    table = w.wait_ask(pane, "register_table")
    assert [item["name"] for item in table["rows"]] == [expected] and [item["host"] for item in table["rows"]] == ["192.0.2.21"]
    assert table["not_imported"] == []
    nothing_leaks(w, pane, listing)  # 登録の前：作業記録・監査ログ・画面への知らせに、一覧の本文が無い（AI の答えの記録にある名前・ホストは別）
    w.register(pane, table)
    w.finished(pane)
    placed = {device.name: device for device in w.device_list().devices}
    assert expected in placed and placed[expected].host == "192.0.2.21"  # 元の文の形で入る
    assert returned == expected or returned not in placed  # AI の書いた形では入らない
    assert listing not in w.task_text() and listing not in json.dumps(w.audit_rows(), ensure_ascii=False)  # 登録の後も、一覧の本文は残らない


def test_a_name_that_is_not_in_the_original_stops_with_the_reason_in_the_conversation(world):
    w = world()
    before = w.device_names()
    pane = paste(w, "sw01 192.0.2.21", [row("sw02", "192.0.2.21")])
    w.finished(pane)
    assert w.asks(pane, "register_table") == []  # 確かめの表は出ない
    lines = w.lines(pane)
    assert app_register.TEXT_NOTHING in lines
    assert f"sw02：{reg.REASON_NAME_NOT_IN_TEXT}" in lines and lines.index(app_register.TEXT_NOTHING) < lines.index(f"sw02：{reg.REASON_NAME_NOT_IN_TEXT}")
    assert w.device_names() == before
    nothing_leaks(w, pane, "sw01 192.0.2.21")


def test_every_excluded_row_is_listed_in_the_order_of_the_rows(world):
    w = world()
    pane = paste(w, "sw01 192.0.2.21", [row("sw09", "192.0.2.21"), row("sw01", "192.0.2.99")])
    w.finished(pane)
    lines = w.lines(pane)
    assert lines[-2:] == [f"sw09：{reg.REASON_NAME_NOT_IN_TEXT}", f"sw01：{reg.REASON_HOST_NOT_IN_TEXT}"]


def test_a_fullwidth_host_stops_with_the_fullwidth_reason_in_the_conversation(world):
    w = world()
    before = w.device_names()
    pane = paste(w, "sw01\t１９２．０．２．２１", [row("sw01", "192.0.2.21")])
    w.finished(pane)
    assert w.asks(pane, "register_table") == []
    assert f"sw01：{reg.REASON_HOST_FULLWIDTH}" in w.lines(pane)
    assert w.device_names() == before
