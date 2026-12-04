"""AI が新しいタブを開く口：端末ログが一時停止中のタブは使い回さない（REQ-79。ADR-0036 決定1 の「使い回せるなら」への例外）。機器・画面は偽物（窓は開かない）。値は架空。

見る：端末ログが一時停止中のタブは、使い回しの候補から外れる（ほかの条件が通っていても）／再開すれば使い回せる／「一時停止中のタブがあるか」の答え／
元のタブ自身・ほかの機器のタブ・つながっていないタブ・機器一覧から開いていないタブは数えない／AI の欄（ai_pane）が、その答えと、人が選んだ「今の機器から乗り込む」の印を乗り込みの道具に渡す。
"""

from __future__ import annotations

from types import SimpleNamespace

from commandpilot.gui.ai_pane import AiPanes
from tests.gui.test_ai_tabs import Harness, device_of, fake_gate, live  # noqa: F401


def paused(item, state: str = "paused"):  # noqa: ANN001, ANN201
    item.opened.log = SimpleNamespace(state=state)
    return item


def test_a_tab_with_a_paused_terminal_log_is_not_reused_even_when_everything_else_passes():
    h = Harness()
    h.lives[3] = paused(live(3))
    assert h.tabs.find_open(1, device_of()) is None
    assert not h.tabs.is_borrowed(3)  # 使用中の印も付けない


def test_a_recording_or_failed_log_tab_is_reused_and_a_resumed_tab_too():
    h = Harness()
    h.lives[3] = paused(live(3), "recording")
    assert h.tabs.find_open(1, device_of()) is not None
    h2 = Harness()
    h2.lives[3] = paused(live(3))
    assert h2.tabs.find_open(1, device_of()) is None
    h2.lives[3].opened.log.state = "recording"  # 人が再開した
    assert h2.tabs.find_open(1, device_of()) is not None


def test_the_next_tab_is_reused_when_the_smallest_numbered_one_is_paused():
    h = Harness()
    h.lives[2] = paused(live(2))
    h.lives[5] = live(5)
    found = h.tabs.find_open(1, device_of())
    assert found is not None and found.link.opened is h.lives[5].opened


def test_a_tab_whose_log_state_cannot_be_read_is_treated_as_not_paused():
    h = Harness()
    h.lives[3] = live(3)  # opened に log が無い
    assert h.tabs.find_open(1, device_of()) is not None


def test_has_paused_answers_whether_a_connected_tab_of_that_device_has_a_paused_log():
    h = Harness()
    assert h.tabs.has_paused(1, device_of()) is False  # タブが無い
    h.lives[3] = paused(live(3))
    assert h.tabs.has_paused(1, device_of()) is True
    h.lives[3].opened.log.state = "recording"
    assert h.tabs.has_paused(1, device_of()) is False


def test_has_paused_does_not_count_the_origin_tab_other_devices_closed_or_unlisted_tabs():
    h = Harness()
    h.lives[1] = paused(live(1))  # 元のタブ自身
    h.lives[2] = paused(live(2, name="core9"))  # ほかの機器
    h.lives[3] = paused(live(3, closed=True))  # つながっていない
    h.lives[4] = paused(live(4, from_list=False))  # 機器一覧から開いていない
    assert h.tabs.has_paused(1, device_of()) is False
    h.lives[6] = paused(live(6))
    assert h.tabs.has_paused(1, device_of()) is True


def test_a_paused_tab_that_is_in_use_by_ai_still_counts_as_paused_for_the_stop_message():
    h = Harness()
    h.lives[3] = paused(live(3))
    h.running.add(3)
    assert h.tabs.has_paused(1, device_of()) is True


def test_the_panes_pass_the_pause_answer_and_the_human_choice_to_the_hop_tools():
    calls: list[tuple] = []
    tabs = SimpleNamespace(
        find_open=lambda gen, device: None, open_new=lambda gen, device, request: None,
        has_paused=lambda gen, device: calls.append((gen, device)) or True,
    )
    panes = AiPanes(lambda event: None, None, None, tabs_provider=lambda: tabs)
    hooks = panes._open_hooks(4)
    assert hooks["has_paused"]("D") is True and calls == [(4, "D")]
    assert "in_session_only" not in hooks  # 既定はオフ
    assert panes._open_hooks(4, True)["in_session_only"] is True


def test_the_human_choice_is_passed_even_without_any_open_hook():
    panes = AiPanes(lambda event: None, None, None)
    assert panes._open_hooks(4) == {} and panes._open_hooks(4, True) == {"in_session_only": True}
