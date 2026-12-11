"""接続の一覧の問い（REQ-96。gui/ai_asker.py の ``ask_connect_pick``）：承認とは別の種類の問いで、答えは選んだ番号の並びか「やめる」だけ。
承認の答えは使えず、この問いの答えは承認に使えない。問いの ID・出してから1秒・取り消しは、ほかの問いと同じ守り。画面は開かない。値はすべて架空。
"""

from __future__ import annotations

import threading

import pytest

from commandpilot.gui.ai_asker import CODE_BAD_ANSWER, CODE_NO_QUESTION, CODE_STALE, CODE_TOO_SOON, AiAsker
from commandpilot.safety.gate import port
from tests.gui.test_ai_asker import HASH, FakeClock, approval
from tests.terminal.fakes import wait_until

ROWS = [
    {"name": "core-sw01", "folder": "東京/本社", "host": "192.0.2.11"},
    {"name": "core-sw02", "folder": "東京/本社", "host": "192.0.2.12"},
    {"name": "ap-tokyo-01", "folder": "東京/支社", "host": "192.0.2.21"},
]


class Rig:
    def __init__(self) -> None:
        self.events: list[dict] = []
        self._lock = threading.Lock()
        self.clock = FakeClock()
        self.asker = AiAsker(self._notify, gen=7, clock=self.clock)
        self.results: list = []
        self.threads: list[threading.Thread] = []

    def _notify(self, event: dict) -> None:
        if event["type"] == "ai_ask":  # 画面の代わりに、描き終えた合図を返す（2026-12-09。合図の無い問いは答えにならない）。知らせを並べる前に返す
            self.asker.drawn(event["id"])
        with self._lock:
            self.events.append(event)

    def asks(self) -> list[dict]:
        with self._lock:
            return [e for e in self.events if e["type"] == "ai_ask"]

    def pick(self, preselected=(), many: bool = False) -> dict:
        count = len(self.asks())
        thread = threading.Thread(target=lambda: self.results.append(self.asker.ask_connect_pick(ROWS, preselected, many=many)), daemon=True)
        thread.start()
        self.threads.append(thread)
        assert wait_until(lambda: len(self.asks()) > count)
        return self.asks()[-1]

    def finish(self) -> None:
        self.asker.cancel("test")
        for thread in self.threads:
            thread.join(5)
            assert not thread.is_alive()


@pytest.fixture
def rig():
    made = Rig()
    yield made
    made.finish()


def test_the_card_has_the_rows_the_preselection_and_the_button_texts_and_is_its_own_kind(rig):
    event = rig.pick(preselected=(0, 2), many=True)
    assert event["kind"] == "connect_pick" and event["gen"] == 7 and event["id"]
    assert event["items"] == ROWS and event["preselected"] == [0, 2]
    assert event["connect_label"] == "{n} 台に接続" and event["select_all_label"] == "すべて選ぶ" and event["cancel_value"] == "cancel"
    assert rig.asker.pending_kind == "connect_pick" and "binding_hash" not in event  # 承認の問いではない
    assert rig.results == []  # 押すまで返らない


def test_the_answer_is_the_chosen_row_numbers_in_ascending_order_and_the_card_closes(rig):
    event = rig.pick()
    assert rig.asker.answer(event["id"], [{"device": 3}, {"device": 1}]) == {"ok": True}
    assert wait_until(lambda: rig.results) and rig.results == [(0, 2)]
    assert any(e["type"] == "ai_ask_close" and e["id"] == event["id"] and e["reason"] == "answered" for e in rig.events)


def test_cancel_is_an_empty_choice_and_a_stop_is_no_answer(rig):
    event = rig.pick()
    assert rig.asker.answer(event["id"], "cancel") == {"ok": True}
    assert wait_until(lambda: rig.results) and rig.results == [()]
    rig.pick()
    rig.asker.cancel("stop")
    assert wait_until(lambda: len(rig.results) == 2) and rig.results[1] is None


@pytest.mark.parametrize("bad", [
    None, 1, True, "approve", "decline", "approve_always", "CANCEL", "ok", [], [{"device": 0}], [{"device": 4}], [{"device": True}], [{"device": "1"}], [{"device": 1.0}],
    [{"device": 1}, {"device": 1}], [{"device": 1, "extra": 2}], [{"choice": 1}], [1], ["1"], [{"device": 1}] * 4, {"device": 1},
])
def test_answers_other_than_row_numbers_or_cancel_are_refused_and_the_question_stays(rig, bad):
    event = rig.pick()
    refused = rig.asker.answer(event["id"], bad)
    assert refused["ok"] is False and refused["code"] == CODE_BAD_ANSWER
    assert rig.results == [] and rig.asker.pending_kind == "connect_pick"


def test_an_approval_answer_and_a_hash_cannot_answer_the_list(rig):
    event = rig.pick()
    for answer in ("approve", "approve_always", "decline"):
        refused = rig.asker.answer(event["id"], answer, HASH)
        assert refused["ok"] is False and refused["code"] == CODE_BAD_ANSWER
    assert rig.results == []


def test_the_answer_to_the_list_cannot_answer_an_approval(rig):
    thread = threading.Thread(target=lambda: rig.results.append(rig.asker.ask_approval(approval())), daemon=True)
    thread.start()
    rig.threads.append(thread)
    assert wait_until(lambda: rig.asker.pending_kind == "approval")
    event = rig.asks()[-1]
    for answer in ([{"device": 1}], "cancel"):
        refused = rig.asker.answer(event["id"], answer, HASH)
        assert refused["ok"] is False and refused["code"] == CODE_BAD_ANSWER
    assert rig.results == [] and rig.asker.pending_kind == "approval"
    assert rig.asker.answer(event["id"], "approve", HASH) == {"ok": True}
    assert wait_until(lambda: rig.results) and rig.results == [port.ApprovalChoice.APPROVE]


def test_a_wrong_id_and_an_old_id_are_refused(rig):
    event = rig.pick()
    refused = rig.asker.answer("zzz", [{"device": 1}])
    assert refused["ok"] is False and refused["code"] == CODE_STALE
    assert rig.asker.answer(event["id"], [{"device": 1}]) == {"ok": True}
    wait_until(lambda: rig.results)
    again = rig.asker.answer(event["id"], [{"device": 1}])
    assert again["ok"] is False and again["code"] == CODE_NO_QUESTION
    event2 = rig.pick()
    assert event2["id"] != event["id"]
    assert rig.asker.answer(event["id"], [{"device": 2}])["code"] == CODE_STALE  # 前の問いの ID は新しい問いには通らない


def test_an_answer_within_one_second_of_showing_is_refused_and_the_question_stays(rig):
    rig.clock.auto = False
    rig.clock.now = 100.0
    event = rig.pick()
    rig.clock.now = 100.9
    refused = rig.asker.answer(event["id"], [{"device": 1}])
    assert refused["ok"] is False and refused["code"] == CODE_TOO_SOON and rig.results == []
    rig.clock.now = 101.0  # ちょうど1.0秒は答えになる
    assert rig.asker.answer(event["id"], [{"device": 1}]) == {"ok": True}
    assert wait_until(lambda: rig.results) and rig.results == [(0,)]


def test_a_cancelled_asker_does_not_ask_the_list_and_returns_no_answer(rig):
    rig.asker.cancel("closed")
    assert rig.asker.ask_connect_pick(ROWS, (), many=False) is None
    assert rig.asks() == []


def test_the_rows_are_not_html_the_view_only_carries_text_fields():
    from commandpilot.gui import ai_view

    view = ai_view.connect_pick_view([{"name": "<b>x</b>", "folder": "東京", "host": "192.0.2.1"}], (0, 5, -1), many=False)
    assert view["items"] == [{"name": "<b>x</b>", "folder": "東京", "host": "192.0.2.1"}]  # 文字のまま渡す（画面が textContent で入れる）
    assert view["preselected"] == [0]  # 範囲の外は捨てる
