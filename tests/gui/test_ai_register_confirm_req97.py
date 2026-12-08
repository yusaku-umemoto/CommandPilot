"""AI の欄の機器の一括登録（REQ-97）：登録の計画が保護された設定の確認（既存の確認の窓）を求めるときは、書かずにその確認へ回し、人が押したときだけ書く。
押した後に、直前の登録として覚える（戻せる）。押さなければ何も書かず、戻す物も無い。LLM は偽、機器は書かない。

足すだけの登録（新しい機器・新しいフォルダ）は、今の計画の作り方では確認を求めない（効く値が下がるのは、すでにある機器・フォルダだけを比べるため）。
ここでは、計画が確認を求める形を、計画の ``needs_confirm`` を真に差し替えて作る（確認の窓が出る道が壊れていないことを確かめる）。"""

from __future__ import annotations

import pytest

from commandpilot.safety.protected import change
from tests.gui.register_support import RegWorld

CSV_INHERIT = "name,host,kind,folder,platform\nsw-i1,192.0.2.131,ssh,東京/本社,cisco-ios\n"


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


def request(w: RegWorld, monkeypatch) -> tuple[int, dict]:
    monkeypatch.setattr(change.ChangePlan, "needs_confirm", property(lambda self: True))  # 計画が確認を求める形
    pane = w.pane()
    w.attach(pane, "list.csv", CSV_INHERIT)
    w.start(pane, "登録して")
    table = w.wait_ask(pane, "register_table")
    w.register(pane, table)
    w.finished(pane)
    return pane, table


def test_a_plan_that_asks_for_the_protected_confirmation_waits_for_it_and_nothing_is_written_before(world, monkeypatch):
    w = world()
    before = w.device_names()
    pane, _table = request(w, monkeypatch)
    confirms = [e for e in w.rig.screen.of("ai_app_protected_confirm") if e.get("gen") == pane]
    assert len(confirms) == 1 and confirms[0]["result"]["confirm"] is True and confirms[0]["result"]["token"]
    assert w.device_names() == before and "sw-i1" not in w.device_names()  # 確認の窓で押すまで、何も書かない
    assert w.registered(pane) == []  # 登録できたとは言わない
    assert w.api.ai_app_undo(pane)["ok"] is False  # まだ、戻せる登録は無い
    rows = w.audit_rows()
    assert [r for r in rows if r.get("kind") == "device_placed" and r.get("device") == "sw-i1"] == []
    assert any(r.get("kind") == "ai_app_action" and r.get("phase") == "before" for r in rows)  # 行う前の記録は、確認の前に書く


def test_pressing_the_confirmation_writes_with_the_ai_mark_and_makes_the_registration_undoable(world, monkeypatch):
    w = world()
    pane, _table = request(w, monkeypatch)
    token = [e for e in w.rig.screen.of("ai_app_protected_confirm") if e.get("gen") == pane][0]["result"]["token"]
    applied = w.api.protected_apply(token)
    assert applied["ok"] is True
    assert "sw-i1" in w.device_names()
    placed = [r for r in w.audit_rows() if r.get("kind") == "device_placed" and r.get("device") == "sw-i1"]
    assert len(placed) == 1 and placed[0]["requested_by"] == "ai" and placed[0]["source"] == "import"
    assert w.api.ai_app_undo(pane)["ok"] is True  # 押した後は、直前の登録として戻せる
    card = w.wait_ask(pane, "undo_confirm")
    assert card["devices"] == ["sw-i1"]


def test_a_confirmation_that_is_never_pressed_leaves_nothing_to_undo(world, monkeypatch):
    w = world()
    pane, _table = request(w, monkeypatch)
    token = [e for e in w.rig.screen.of("ai_app_protected_confirm") if e.get("gen") == pane][0]["result"]["token"]
    assert w.api.ai_app_undo(pane)["code"] == "no_registration"
    assert "sw-i1" not in w.device_names()
    wrong = w.api.protected_apply(token + "x")
    assert wrong["ok"] is False
    assert "sw-i1" not in w.device_names()
