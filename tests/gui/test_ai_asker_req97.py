"""一括登録の3つの問い（REQ-97。gui/ai_asker.py の ``ask_register_send``・``ask_register_table``・``ask_undo_confirm``）：承認とは別の種類の問い。
承認の答えは使えず、この問いの答えは承認に使えない。［送る］は見せた内容の照合値が要る。問いの ID・出してから1秒・取り消しは、ほかの問いと同じ守り。画面は開かない。値はすべて架空。
"""

from __future__ import annotations

import threading

import pytest

from commandpilot.gui import ai_view
from commandpilot.gui.ai_asker import CODE_BAD_ANSWER, CODE_NO_QUESTION, CODE_STALE, CODE_TOO_SOON, AiAsker, RegisterAnswer
from commandpilot.safety.gate import port
from tests.gui.test_ai_asker import HASH, FakeClock, approval
from tests.terminal.fakes import wait_until

BINDING = "a" * 64


def send_view() -> dict:
    return ai_view.register_send_view(list_name="devices.csv", profile="既定", model="m", destination="PC 内", text="行 1: sw-b1 | 198.51.100.11", warning_words=["パスワード"],
                                      omitted_rows=0, binding=BINDING)


def table_view(revisions_left: int = 3) -> dict:
    return ai_view.register_table_view(list_name="devices.csv", rows=[{"index": 2, "name": "sw-b1"}, {"index": 4, "name": "sw-b2"}], new_folders=[], not_imported=[],
                                       existing=[], missing_credentials=[], secret_columns=[], omitted_rows=0, revisions_left=revisions_left, undo_note="戻せます")


def undo_view() -> dict:
    return ai_view.undo_confirm_view(devices=["sw-b1"], folders=["東京"], keep=[])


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

    def run(self, call) -> dict:  # noqa: ANN001
        count = len(self.asks())
        thread = threading.Thread(target=lambda: self.results.append(call()), daemon=True)
        thread.start()
        self.threads.append(thread)
        assert wait_until(lambda: len(self.asks()) > count)
        return self.asks()[-1]

    def send(self) -> dict:
        return self.run(lambda: self.asker.ask_register_send(send_view(), BINDING))

    def table(self, revisions_left: int = 3) -> dict:
        return self.run(lambda: self.asker.ask_register_table(table_view(revisions_left), [2, 4], [4], revisions_left))

    def undo(self) -> dict:
        return self.run(lambda: self.asker.ask_undo_confirm(undo_view()))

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


# ---------------------------------------------------------------- 送る前の確認


def test_the_send_card_is_its_own_kind_and_carries_the_binding_in_the_card_only(rig):
    event = rig.send()
    assert event["kind"] == "register_send" and event["gen"] == 7 and event["binding"] == BINDING and "binding_hash" not in event
    assert rig.asker.pending_kind == "register_send" and rig.results == []


def test_send_needs_the_exact_binding_and_cancel_does_not(rig):
    event = rig.send()
    for binding in (None, "", "b" * 64, BINDING[:-1], BINDING + "a", 1):
        refused = rig.asker.answer(event["id"], event["send_value"], binding)
        assert refused["ok"] is False and refused["code"] == CODE_BAD_ANSWER
    assert rig.results == [] and rig.asker.pending_kind == "register_send"
    assert rig.asker.answer(event["id"], event["send_value"], BINDING) == {"ok": True}
    assert wait_until(lambda: rig.results) and rig.results == [RegisterAnswer("send")]
    cancel = rig.send()
    assert rig.asker.answer(cancel["id"], cancel["cancel_value"]) == {"ok": True}
    assert wait_until(lambda: len(rig.results) == 2) and rig.results[1] == RegisterAnswer("cancel")


@pytest.mark.parametrize("bad", ["approve", "approve_always", "decline", "SEND", "", None, 1, ["send"], {"action": "register", "rows": [2]}])
def test_approval_answers_and_other_values_cannot_answer_the_send_card(rig, bad):
    event = rig.send()
    refused = rig.asker.answer(event["id"], bad, BINDING)
    assert refused["ok"] is False and refused["code"] == CODE_BAD_ANSWER and rig.results == []


# ---------------------------------------------------------------- 確認の表


def test_the_table_card_is_its_own_kind_and_accepts_only_the_four_forms(rig):
    event = rig.table()
    assert event["kind"] == "register_table" and event["revisions_left"] == 3 and "binding_hash" not in event
    assert rig.asker.answer(event["id"], {"action": "register", "rows": [4, 2]}) == {"ok": True}
    assert wait_until(lambda: rig.results) and rig.results == [RegisterAnswer("register", rows=(2, 4))]  # 昇順にして返す


@pytest.mark.parametrize("bad", [
    None, 1, True, "approve", "register", "CANCEL", [], [2], {}, {"action": "register"}, {"action": "register", "rows": []}, {"action": "register", "rows": [3]},
    {"action": "register", "rows": [2, 2]}, {"action": "register", "rows": [True]}, {"action": "register", "rows": ["2"]}, {"action": "register", "rows": [2.0]},
    {"action": "register", "rows": [2, 4, 2]}, {"action": "register", "rows": [2], "extra": 1}, {"action": "register", "rows": "2"},
    {"action": "platform", "row": 2, "platform": "linux"}, {"action": "platform", "row": 4, "platform": "windows"}, {"action": "platform", "row": 4},
    {"action": "platform", "row": True, "platform": "linux"}, {"action": "platform", "row": 4, "platform": None}, {"action": "platform", "row": 4, "platform": "linux", "x": 1},
    {"action": "revise", "text": ""}, {"action": "revise", "text": "   "}, {"action": "revise", "text": "x" * 501}, {"action": "revise", "text": "a\x00b"},
    {"action": "revise", "text": 1}, {"action": "revise"}, {"action": "revise", "text": "ok", "extra": 1}, {"action": "undo"}, {"action": "send"},
])
def test_other_answers_are_refused_and_the_table_stays(rig, bad):
    event = rig.table()
    refused = rig.asker.answer(event["id"], bad, BINDING)
    assert refused["ok"] is False and refused["code"] == CODE_BAD_ANSWER
    assert rig.results == [] and rig.asker.pending_kind == "register_table"


def test_platform_picks_cancel_and_revise_are_returned_as_they_are(rig):
    for answer, expected in (
        ({"action": "platform", "row": 4, "platform": "cisco-ios"}, RegisterAnswer("platform", row=4, platform="cisco-ios")),
        ({"action": "platform", "row": 4, "platform": ""}, RegisterAnswer("platform", row=4, platform="")),
        ({"action": "revise", "text": "  大阪は別のフォルダに  "}, RegisterAnswer("revise", text="大阪は別のフォルダに")),
        ("cancel", RegisterAnswer("cancel")),
    ):
        event = rig.table()
        assert rig.asker.answer(event["id"], answer) == {"ok": True}
        assert wait_until(lambda: rig.results and rig.results[-1] == expected)
        rig.results.clear()


def test_revise_is_refused_when_no_revisions_are_left_and_the_others_still_work(rig):
    event = rig.table(revisions_left=0)
    refused = rig.asker.answer(event["id"], {"action": "revise", "text": "もう1回"})
    assert refused["ok"] is False and refused["code"] == CODE_BAD_ANSWER
    assert rig.asker.answer(event["id"], {"action": "register", "rows": [2]}) == {"ok": True}
    assert wait_until(lambda: rig.results)


def test_a_table_answer_cannot_answer_an_approval_and_an_approval_answer_cannot_answer_the_table(rig):
    thread = threading.Thread(target=lambda: rig.results.append(rig.asker.ask_approval(approval())), daemon=True)
    thread.start()
    rig.threads.append(thread)
    assert wait_until(lambda: rig.asker.pending_kind == "approval")
    event = rig.asks()[-1]
    for answer in ({"action": "register", "rows": [2]}, "cancel", "send"):
        refused = rig.asker.answer(event["id"], answer, HASH)
        assert refused["ok"] is False and refused["code"] == CODE_BAD_ANSWER
    assert rig.results == [] and rig.asker.pending_kind == "approval"
    assert rig.asker.answer(event["id"], "approve", HASH) == {"ok": True}
    assert wait_until(lambda: rig.results) and rig.results == [port.ApprovalChoice.APPROVE]


# ---------------------------------------------------------------- 元に戻す確認


def test_the_undo_card_accepts_only_its_two_values(rig):
    event = rig.undo()
    assert event["kind"] == "undo_confirm" and event["devices"] == ["sw-b1"] and event["folders"] == ["東京"]
    for bad in ("approve", "approve_always", "decline", "UNDO", "", None, 1, ["undo"], {"action": "undo"}, "send"):
        refused = rig.asker.answer(event["id"], bad, HASH)
        assert refused["ok"] is False and refused["code"] == CODE_BAD_ANSWER
    assert rig.results == []
    assert rig.asker.answer(event["id"], event["undo_value"]) == {"ok": True}
    assert wait_until(lambda: rig.results) and rig.results == [RegisterAnswer("undo")]
    cancel = rig.undo()
    assert rig.asker.answer(cancel["id"], cancel["cancel_value"]) == {"ok": True}
    assert wait_until(lambda: len(rig.results) == 2) and rig.results[1] == RegisterAnswer("cancel")


# ---------------------------------------------------------------- 3つに共通の守り


@pytest.mark.parametrize("make, good", [
    ("send", None), ("table", {"action": "register", "rows": [2]}), ("undo", None),
])
def test_a_wrong_id_an_old_id_and_a_stop_are_handled_like_the_other_questions(rig, make, good):
    event = getattr(rig, make)()
    answer = good if good is not None else (event["send_value"] if make == "send" else event["undo_value"])
    binding = BINDING if make == "send" else None
    refused = rig.asker.answer("zzz", answer, binding)
    assert refused["ok"] is False and refused["code"] == CODE_STALE
    assert rig.asker.answer(event["id"], answer, binding) == {"ok": True}
    assert wait_until(lambda: rig.results)
    again = rig.asker.answer(event["id"], answer, binding)
    assert again["ok"] is False and again["code"] == CODE_NO_QUESTION
    stopped = getattr(rig, make)()
    assert stopped["id"] != event["id"] and rig.asker.answer(event["id"], answer, binding)["code"] == CODE_STALE  # 前の ID は新しい問いには通らない
    rig.asker.cancel("stop")
    assert wait_until(lambda: len(rig.results) == 2) and rig.results[1] is None


@pytest.mark.parametrize("make", ["send", "table", "undo"])
def test_an_answer_within_one_second_is_refused_and_exactly_one_second_is_accepted(rig, make):
    rig.clock.auto = False
    rig.clock.now = 100.0
    event = getattr(rig, make)()
    answer = {"send": event.get("send_value"), "table": {"action": "register", "rows": [2]}, "undo": event.get("undo_value")}[make]
    binding = BINDING if make == "send" else None
    rig.clock.now = 100.9
    refused = rig.asker.answer(event["id"], answer, binding)
    assert refused["ok"] is False and refused["code"] == CODE_TOO_SOON and rig.results == []
    rig.clock.now = 101.0
    assert rig.asker.answer(event["id"], answer, binding) == {"ok": True}
    assert wait_until(lambda: rig.results)


def test_a_cancelled_asker_asks_nothing_and_returns_no_answer(rig):
    rig.asker.cancel("closed")
    assert rig.asker.ask_register_send(send_view(), BINDING) is None
    assert rig.asker.ask_register_table(table_view(), [2, 4], [4], 3) is None
    assert rig.asker.ask_undo_confirm(undo_view()) is None
    assert rig.asks() == []


def test_the_views_only_carry_text_fields_and_cut_what_is_too_long():
    view = ai_view.register_send_view(list_name="<b>x</b>", profile="p", model="m", destination="d", text="a\u200bb\n" + "z" * 10, warning_words=["<i>パスワード</i>"],
                                      omitted_rows=5, binding=BINDING)
    assert view["list_name"] == "<b>x</b>" and "<i>パスワード</i>" in view["warning"] and "\u200b" not in view["text"] and view["omitted_rows"] == 5
    undo = ai_view.undo_confirm_view(devices=["<b>sw</b>"], folders=[], keep=["x" * 1000])
    assert undo["devices"] == ["<b>sw</b>"] and len(undo["keep"][0]) <= 401
