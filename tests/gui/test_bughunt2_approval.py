"""バグ調査（2026-12-09）の直し：承認の「表示から1秒は押せない」の数え始めと、編集の確認の表の選択の戻し。

1. 承認などの問いの1秒は、画面が描き終えた合図（``ai_drawn``）から数える（決定者 2026-12-09）。合図が来ていない問いの答えは受けない。
   画面（JavaScript）は信用しない：合図の時刻は Python が受けた時刻で、知らせを出した時刻より早くはならない（知らせの時刻から1秒は下限のまま）。
   合図は問いごとに1回だけ効く（2回目で時刻を動かせない）。知らない ID・古い ID の合図は捨てる。
2. 機器の編集の確認の表（REQ-98）：チェック・移す先の選び直しの送信が断られたら、表の選択をそのカードが出たときの選択に戻す（決定者 2026-12-09）。

画面は開かない（知らせは偽の口に集める。画面の動きは node の簡易の DOM で動かす）。値はすべて架空。
"""

from __future__ import annotations

import threading
from pathlib import Path

import pytest

from commandpilot.gui.ai_asker import CODE_CHANGED, CODE_NO_QUESTION, CODE_NOT_DRAWN, CODE_STALE, CODE_TOO_SOON, AiAsker
from tests.gui.test_ai_asker import HASH, FakeClock, approval
from tests.gui.test_dom_behavior import assert_scenario_check_fails, run_scenario
from tests.terminal.fakes import wait_until


class Rig:
    """合図を自分で送る（自動では送らない）人に聞く口。時計は手で動かす。"""

    def __init__(self) -> None:
        self.events: list[dict] = []
        self._lock = threading.Lock()
        self.clock = FakeClock()
        self.clock.auto = False
        self.asker = AiAsker(self._notify, gen=7, clock=self.clock)
        self.results: list = []
        self.threads: list[threading.Thread] = []

    def _notify(self, event: dict) -> None:
        with self._lock:
            self.events.append(event)

    def asks(self) -> list[dict]:
        with self._lock:
            return [e for e in self.events if e["type"] == "ai_ask"]

    def ask_approval(self) -> dict:
        count = len(self.asks())
        thread = threading.Thread(target=lambda: self.results.append(self.asker.ask_approval(approval())), daemon=True)
        thread.start()
        self.threads.append(thread)
        assert wait_until(lambda: len(self.asks()) > count)
        return self.asks()[-1]

    def at(self, seconds: float) -> None:
        self.clock.now = seconds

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


# ---------------------------------------------------------------- 1. 描き終えた合図から数える

def test_an_answer_without_the_drawn_signal_is_refused_even_long_after_the_ask(rig):
    rig.at(10.0)
    event = rig.ask_approval()
    rig.at(100.0)  # 知らせから 90 秒たっていても、合図が無ければ受けない（描けていない画面で押させない）
    refused = rig.asker.answer(event["id"], "approve", HASH)
    assert refused["ok"] is False and refused["code"] == CODE_NOT_DRAWN
    assert rig.results == [] and rig.asker.pending_id == event["id"]  # 問いは同じ ID のまま残る（出し直さない）


def test_the_one_second_counts_from_the_drawn_signal_not_from_the_ask(rig):
    rig.at(10.0)
    event = rig.ask_approval()
    rig.at(30.0)  # 描くのが遅れた（20 秒後に描き終えた）
    assert rig.asker.drawn(event["id"]) == {"ok": True}
    for early in (30.0, 30.5, 30.999):
        rig.at(early)
        refused = rig.asker.answer(event["id"], "approve", HASH)
        assert refused["ok"] is False and refused["code"] == CODE_TOO_SOON
    rig.at(31.0)
    assert rig.asker.answer(event["id"], "approve", HASH) == {"ok": True}


def test_the_one_second_from_the_ask_stays_as_the_lower_bound(rig):
    """合図がすぐ来ても（嘘の合図でも）、知らせを出した時刻から1秒は押せない（今より弱くならない）。"""
    rig.at(10.0)
    event = rig.ask_approval()
    assert rig.asker.drawn(event["id"]) == {"ok": True}  # 知らせと同じ時刻に合図
    rig.at(10.999)
    assert rig.asker.answer(event["id"], "approve", HASH)["code"] == CODE_TOO_SOON
    rig.at(11.0)
    assert rig.asker.answer(event["id"], "approve", HASH) == {"ok": True}


def test_only_the_first_drawn_signal_counts(rig):
    """2回目の合図では、時刻を遅らせることも早めることもできない。"""
    rig.at(10.0)
    event = rig.ask_approval()
    rig.at(12.0)
    assert rig.asker.drawn(event["id"]) == {"ok": True}
    rig.at(20.0)
    assert rig.asker.drawn(event["id"]) == {"ok": True}  # 受けるが、時刻は動かさない
    assert rig.asker.answer(event["id"], "approve", HASH) == {"ok": True}  # 20 秒から数え直していない


def test_a_drawn_signal_with_an_unknown_or_old_id_is_dropped(rig):
    rig.at(10.0)
    event = rig.ask_approval()
    assert rig.asker.drawn("not-the-id")["code"] == CODE_STALE
    assert rig.asker.drawn(None)["code"] == CODE_STALE
    assert rig.asker.drawn(123)["code"] == CODE_STALE
    rig.at(20.0)
    assert rig.asker.answer(event["id"], "approve", HASH)["code"] == CODE_NOT_DRAWN  # 捨てた合図は数えない


def test_a_reissued_approval_needs_a_new_drawn_signal_and_the_old_id_signal_is_dropped(rig):
    rig.at(10.0)
    event = rig.ask_approval()
    rig.asker.drawn(event["id"])
    rig.at(12.0)
    changed = rig.asker.answer(event["id"], "approve", "b" * 64)  # 照合値が違う：新しい ID で出し直す
    assert changed["code"] == CODE_CHANGED
    new_id = changed["id"]
    assert rig.asker.drawn(event["id"])["code"] == CODE_STALE  # 古い ID の合図は捨てる
    rig.at(20.0)
    assert rig.asker.answer(new_id, "approve", HASH)["code"] == CODE_NOT_DRAWN
    assert rig.asker.drawn(new_id) == {"ok": True}
    assert rig.asker.answer(new_id, "approve", HASH)["code"] == CODE_TOO_SOON
    rig.at(21.0)
    assert rig.asker.answer(new_id, "approve", HASH) == {"ok": True}


def test_a_drawn_signal_with_no_question_is_refused():
    asker = AiAsker(lambda event: None, gen=7)
    assert asker.drawn("x")["code"] == CODE_NO_QUESTION


def test_the_bridge_has_the_drawn_signal_entry_and_routes_it_to_the_pane(tmp_path: Path):
    """画面からの合図の口（ai_drawn）。接続していない番号は断る。待っている問いの ID の合図だけを受ける。"""
    from tests.gui.test_bridge_ai import World  # noqa: PLC0415

    world = World(tmp_path)
    try:
        assert world.rig.api.ai_drawn(999, "x")["code"] == "not_connected"
    finally:
        world.rig.close()


# ---------------------------------------------------------------- 1. 画面の側（合図を返す・同じ起点で押せない形にする）

SCENARIO = "bughunt2_approval"


def test_the_screen_sends_the_drawn_signal_after_drawing_and_counts_from_its_reply():
    result = run_scenario(SCENARIO)
    for key in ("drawnAfterFrames", "disabledUntilReply", "countFromReply", "noSignalWhileHidden", "failedSignalStaysDisabled", "notDrawnResends",
                "editRevertOnRefusedSelect", "editRevertOnRefusedDest"):
        assert result[key] is True, key


def test_counting_from_the_render_instead_of_the_reply_is_noticed(tmp_path: Path):
    """今までの作り（描く関数を呼んだ時刻から数え、合図を出さない）に戻すと落ちる。"""
    assert_scenario_check_fails(SCENARIO, tmp_path, "aiArmDraw(tab, a);", "if (typeof a.shownAt !== 'number') a.shownAt = aiNow();")


def test_counting_before_the_reply_comes_is_noticed(tmp_path: Path):
    """合図を出した時点（返事の前）から数えると落ちる（Python より先に押せる形になる）。"""
    assert_scenario_check_fails(SCENARIO, tmp_path, "    a.drawWaiting = true;\n    requestAnimationFrame(",
                                "    a.drawWaiting = true;\n    a.shownAt = aiNow();\n    requestAnimationFrame(")


def test_not_sending_the_drawn_signal_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(SCENARIO, tmp_path, "result = await api().ai_drawn(aiAskGen(tab, a), a.id);", "result = { ok: true };")


# ---------------------------------------------------------------- 2. 編集の確認の表：断られたら選択を戻す

def test_keeping_the_refused_selection_in_the_edit_table_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(SCENARIO, tmp_path, "      if (tab.ai.ask === a) editTableRestore(a);",
                                "      if (tab.ai.ask === a) editTableRefresh(a);")
