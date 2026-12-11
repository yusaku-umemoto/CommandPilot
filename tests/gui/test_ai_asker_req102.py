"""一括登録の送る前の確認（``ask_register_send``）の、送る列の選び直し（REQ-102）：答えの形の確かめと、［送る］の照合値。画面は開かない。値はすべて架空。

- 選び直しの答え `{"action": "columns", "excluded": [[シート, 列], ...]}` は、カードに出した列だけ・重ならない・整数だけ・余計な欄が無い、ときだけ受ける（昇順にして返す）
- 外す列が空なら「全部送る」。選び直しは何も送らない（［送る］の答えにはならない）
- 古い照合値・空の照合値の［送る］は受けない（全部の列を外したカードは、照合値が空）
"""

from __future__ import annotations

import threading

import pytest

from commandpilot.gui import ai_view
from commandpilot.gui.ai_asker import CODE_BAD_ANSWER, CODE_TOO_SOON, AiAsker, RegisterAnswer
from tests.gui.test_ai_asker import FakeClock
from tests.terminal.fakes import wait_until

BINDING = "a" * 64
COLUMNS = ((1, 1), (1, 2), (1, 3), (2, 1))  # カードに出した列（シート, 列）


def send_view(binding: str = BINDING) -> dict:
    return ai_view.register_send_view(list_name="devices.csv", profile="既定", model="m", destination="PC 内", text="行 1: sw-b1 | 198.51.100.11", warning_words=[],
                                      omitted_rows=0, binding=binding, columns=[])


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

    def send(self, binding: str = BINDING) -> dict:
        count = len(self.asks())
        thread = threading.Thread(target=lambda: self.results.append(self.asker.ask_register_send(send_view(binding), binding, COLUMNS)), daemon=True)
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


def columns_answer(*excluded) -> dict:
    return {"action": "columns", "excluded": [list(item) for item in excluded]}


def test_a_column_reselection_is_returned_in_ascending_order_and_sends_nothing(rig):
    event = rig.send()
    assert rig.asker.answer(event["id"], columns_answer((2, 1), (1, 2))) == {"ok": True}
    assert wait_until(lambda: rig.results) and rig.results == [RegisterAnswer("columns", excluded=((1, 2), (2, 1)))]
    assert rig.results[0].action != "send"  # 選び直しは、［送る］の答えにはならない


def test_an_empty_exclusion_means_to_send_every_column(rig):
    event = rig.send()
    assert rig.asker.answer(event["id"], columns_answer()) == {"ok": True}
    assert wait_until(lambda: rig.results) and rig.results == [RegisterAnswer("columns", excluded=())]


@pytest.mark.parametrize("bad", [
    columns_answer((1, 4)),  # カードに出していない列
    columns_answer((3, 1)),  # カードに出していないシート
    columns_answer((0, 1)),
    columns_answer((1, 1), (1, 1)),  # 重なり
    {"action": "columns", "excluded": [[True, 1]]},  # 真偽の値
    {"action": "columns", "excluded": [[1, False]]},
    {"action": "columns", "excluded": [["1", 1]]},  # 整数でない値
    {"action": "columns", "excluded": [[1.0, 1]]},
    {"action": "columns", "excluded": [[None, 1]]},
    {"action": "columns", "excluded": [[1]]},  # 組が2つでない
    {"action": "columns", "excluded": [[1, 1, 1]]},
    {"action": "columns", "excluded": [1]},
    {"action": "columns", "excluded": "1,1"},
    {"action": "columns", "excluded": None},
    {"action": "columns", "excluded": [[1, 1]] * 5},  # 出した列の数より多い
    {"action": "columns"},  # 欄が足りない
    {"action": "columns", "excluded": [], "extra": 1},  # 余計な欄
    {"action": "columns", "keep": [[1, 1]]},
    {"action": "column", "excluded": []},
    {"excluded": []},
    ["columns"],
    "columns",
])
def test_a_reselection_outside_the_shown_columns_or_the_shape_is_refused_and_the_card_stays(rig, bad):
    event = rig.send()
    refused = rig.asker.answer(event["id"], bad)
    assert refused["ok"] is False and refused["code"] == CODE_BAD_ANSWER
    assert rig.results == [] and rig.asker.pending_kind == "register_send"


def test_a_reselection_answer_is_not_accepted_within_one_second_after_the_card_is_shown(rig):
    rig.clock.auto = False
    rig.clock.now = 10.0
    event = rig.send()
    rig.clock.now = 10.5
    early = rig.asker.answer(event["id"], columns_answer((1, 1)))
    assert early["ok"] is False and early["code"] == CODE_TOO_SOON and rig.results == []
    rig.clock.now = 11.0  # ちょうど1秒なら受ける
    assert rig.asker.answer(event["id"], columns_answer((1, 1))) == {"ok": True}
    assert wait_until(lambda: rig.results) and rig.results == [RegisterAnswer("columns", excluded=((1, 1),))]


def test_the_send_answer_still_needs_the_exact_binding_after_a_reselection(rig):
    first = rig.send()
    assert rig.asker.answer(first["id"], columns_answer((1, 1))) == {"ok": True}
    assert wait_until(lambda: rig.results)
    second = rig.send("b" * 64)  # 作り直したカード（照合値が変わる）
    for binding in (BINDING, None, "", "c" * 64):  # 前のカードの照合値・空・違う値の［送る］は受けない
        refused = rig.asker.answer(second["id"], second["send_value"], binding)
        assert refused["ok"] is False and refused["code"] == CODE_BAD_ANSWER
    assert rig.asker.answer(second["id"], second["send_value"], "b" * 64) == {"ok": True}
    assert wait_until(lambda: len(rig.results) == 2) and rig.results[1] == RegisterAnswer("send")


def test_the_old_card_cannot_be_answered_after_the_card_was_issued_again(rig):
    first = rig.send()
    assert rig.asker.answer(first["id"], columns_answer((1, 1))) == {"ok": True}
    assert wait_until(lambda: rig.results)
    second = rig.send("b" * 64)
    old = rig.asker.answer(first["id"], first["send_value"], BINDING)
    assert old["ok"] is False and old["code"] != "ok"  # 古いカードの［送る］は、前の照合値が合っていても受けない
    assert rig.asker.pending_id == second["id"]


def test_the_send_button_is_not_accepted_with_an_empty_binding_even_when_the_answer_carries_an_empty_one(rig):
    """全部の列を外したカード（照合値が空）は、［送る］を受けない。［やめる］は受ける。"""
    event = rig.send("")
    assert event["binding"] == ""
    for binding in ("", None, BINDING):
        refused = rig.asker.answer(event["id"], event["send_value"], binding)
        assert refused["ok"] is False and refused["code"] in (CODE_BAD_ANSWER, CODE_TOO_SOON)
    assert rig.results == []
    assert rig.asker.answer(event["id"], event["cancel_value"]) == {"ok": True}
    assert wait_until(lambda: rig.results) and rig.results == [RegisterAnswer("cancel")]
