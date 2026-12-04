"""AI の欄の「ほかの機器へは、今の機器から乗り込む」のチェックの受け渡し（REQ-79。ADR-0036 の 2026-11-28 の注記。gui/bridge.py・gui/ai_pane.py）。

偽の端末（機器）・偽の LLM だけを使う（窓は開かない）。値は架空。見る：開始の口（ai_start）が、チェックの値を最後の引数で受け、**真そのものだけ**をオンとして
乗り込みの道具の印（in_session_only）にして流れへ渡す／既定はオフ／ほかの値（文字・数・None）は偽／新しい口は増えない（承認を通す口でもない）／行き先のタブに端末ログが一時停止中のものがあるかを答える口も渡る。
"""

from __future__ import annotations

import inspect

import pytest

from commandpilot.flows import investigate as flow
from commandpilot.gui.bridge import PUBLIC_NAMES, Api
from tests.flows.investigate_support import Brain, plan, sufficient
from tests.gui.test_bridge_ai_attach import AttachWorld, attach, brain  # noqa: F401

ASK = "web01 の nginx を調べてください"


@pytest.fixture
def spy(monkeypatch):
    """run_investigate に渡された hop（乗り込みの道具）を集める。流れそのものは本物を動かす。"""
    seen: list = []
    original = flow.run_investigate

    def wrapper(*args, **kwargs):  # noqa: ANN002, ANN003, ANN202
        seen.append(kwargs.get("hop"))
        return original(*args, **kwargs)

    monkeypatch.setattr(flow, "run_investigate", wrapper)
    return seen


def run_with(w: AttachWorld, gen: int, *extra) -> dict:  # noqa: ANN002
    w.device_of(gen).script("ls /var/log", output="nginx\r\n")
    started = w.api.ai_start(gen, ASK, None, None, False, True, *extra)
    assert started["ok"], started
    w.wait_event("ai_finished")
    return started


def test_the_start_door_takes_the_check_as_its_last_argument_with_the_default_off():
    parameters = inspect.signature(Api.ai_start).parameters
    assert list(parameters)[-2:] == ["hop_in_session", "platform"] and parameters["hop_in_session"].default is False  # REQ-80：機種は、チェックの後ろに足した
    assert parameters["platform"].default is None
    assert len(PUBLIC_NAMES) == 132  # 新しい口は増やさない（承認を通す口でもない）


def test_the_default_is_off(attach, spy):
    w = attach(brain=brain())
    run_with(w, w.connect())
    assert spy[0] is not None and spy[0].in_session_only is False


def test_true_turns_it_on_for_the_flow(attach, spy):
    w = attach(brain=brain())
    run_with(w, w.connect(), True)
    assert spy[0].in_session_only is True


@pytest.mark.parametrize("value", ["true", "True", 1, "yes", None, [True], {"on": True}, 0, ""])
def test_only_the_true_value_itself_turns_it_on(attach, spy, value):
    w = attach(brain=brain())
    run_with(w, w.connect(), value)
    assert spy[0].in_session_only is False


def test_each_work_decides_again_and_the_check_is_not_remembered_by_the_backend(attach, spy):
    w = attach(brain=brain())
    gen = w.connect()
    run_with(w, gen, True)
    w.device_of(gen).script("ls /var/log", output="nginx\r\n")
    assert w.api.ai_start(gen, ASK, None, None, False, True)["ok"]  # 次の依頼で渡さなければ、オフに戻る（覚えるのは画面のタブだけ）
    w.wait_event("ai_finished", count=2)
    assert [item.in_session_only for item in spy] == [True, False]


def test_the_hop_tools_always_carry_the_pause_answer_when_the_tab_registry_exists(attach, spy):
    w = attach(brain=brain())
    run_with(w, w.connect())
    assert spy[0].has_paused is not None and spy[0].find_open is not None and spy[0].open_new is not None
