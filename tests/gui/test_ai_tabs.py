"""AI が新しいタブを開く口（REQ-67。gui/ai_tabs.py と、ブリッジの接続の処理・題・AI 調査の始める前の確かめ）。

頼みの番号つきの知らせ・開けたら答える・知らない鍵では待つ・取り消し・上限・中止・頼みの番号がある接続だけ5秒・使い回す条件・使用中のタブでは
AI 調査を始められない・返した後もタブとつながりが残る・閉じると見失った、を確かめる。機器・画面は偽物（窓は開かない）。値はすべて架空（192.0.2.0/24）。
"""

from __future__ import annotations

import errno
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from commandpilot.flows.hop_support import OpenFailure, OpenRequest
from commandpilot.gui import ai_tabs as ai_tabs_module
from commandpilot.gui.ai_pane import AiPanes
from commandpilot.gui.ai_tabs import AiTabs
from commandpilot.gui.bridge import AI_CONNECT_TIMEOUT_SECONDS, Api
from commandpilot.safety.gate import first_prompt
from commandpilot.settings.devices.model import Device
from commandpilot.terminal import reach
from commandpilot.terminal.hostkeys import HostKeyInfo
from commandpilot.terminal.ssh_errors import ChangedHostKey, StageInfo, UnknownHostKey
from tests.gui.ai_support import Events, FakeTarget
from tests.gui.helpers import Rig, wait_for


class FakeSession:
    def __init__(self, chars: int = 10) -> None:
        self.received_chars = chars
        self.is_closed = False


class FakeLink:
    """``GateLink`` の代わり（プロンプトの確認は常に通る。番と受け手の外しを数える）。"""

    created: list[FakeLink] = []

    def __init__(self, opened: Any) -> None:
        self.opened = opened
        self.closed = False
        self.has_turn = False
        self.turn_returned = 0
        FakeLink.created.append(self)

    @classmethod
    def of(cls, opened: Any, **_options: Any) -> FakeLink:
        return cls(opened)

    @property
    def is_closed(self) -> bool:
        return self.closed or bool(getattr(self.opened.session, "is_closed", False))

    def screen_state(self) -> Any:
        return SimpleNamespace(ok=not getattr(self.opened, "screen_busy", False))

    def give_back_turn(self) -> bool:
        self.turn_returned += 1
        self.has_turn = False
        return True

    def close(self) -> None:
        self.closed = True


class FakeLive(SimpleNamespace):
    """``bridge._Live`` の形の偽。"""


def live(gen: int, *, name: str = "core2", ai_turn: bool = False, closed: bool = False, busy_screen: bool = False,
         from_list: bool = True, chars: int = 10) -> FakeLive:
    opened = SimpleNamespace(session=FakeSession(chars), screen_busy=busy_screen)
    return FakeLive(gen=gen, opened=opened, device_name=name, ai_turn=ai_turn, closed=closed, in_device_list=from_list,
                    borrowed=False, ai_opened=False)


@pytest.fixture(autouse=True)
def fake_gate(monkeypatch):
    FakeLink.created.clear()
    monkeypatch.setattr(ai_tabs_module, "GateLink", FakeLink)
    monkeypatch.setattr(ai_tabs_module, "check_screen", lambda state: SimpleNamespace(ok=state.ok))
    monkeypatch.setattr(first_prompt, "check_screen", lambda state: SimpleNamespace(ok=state.ok))  # 最初のプロンプトを待つ共通の処理も同じ偽の確認にする


class Harness:
    def __init__(self, **options: Any) -> None:
        self.events = Events()
        self.lives: dict[int, FakeLive] = {}
        self.running: set[int] = set()
        self.closed: list[int] = []
        self.tabs = AiTabs(
            self.events, live_of=self.lives.get, candidates=lambda name: [item for item in self.lives.values() if item.device_name == name],
            pane_running=lambda gen: gen in self.running, close_live=self.close_live, poll=0.01, **options,
        )

    def close_live(self, gen: int) -> None:
        self.closed.append(gen)
        self.lives.pop(gen, None)

    def start_open(self, name: str = "core2", origin_gen: int = 1, **request: Any) -> tuple[threading.Thread, dict]:
        out: dict = {}
        device = Device(name, "192.0.2.22", "ssh", 22, None, "utf-8", None, ("検証",))

        def run() -> None:
            out["result"] = self.tabs.open_new(origin_gen, device, OpenRequest("core1", **request))

        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        return thread, out

    def request_id(self) -> str:
        return self.events.wait("ai_open_tab")[0]["id"]


def test_the_open_request_is_announced_with_its_number_device_and_origin_tab():
    h = Harness()
    thread, out = h.start_open()
    event = h.events.wait("ai_open_tab")[0]
    assert event["device_name"] == "core2" and event["origin_gen"] == 1 and event["origin_device"] == "core1"
    assert isinstance(event["id"], str) and len(event["id"]) > 8
    h.tabs.cancel(event["id"])
    thread.join(3)


def test_an_opened_tab_answers_the_request_and_the_flow_gets_the_tab_after_the_first_prompt():
    h = Harness()
    thread, out = h.start_open()
    request_id = h.request_id()
    h.lives[5] = live(5)
    assert h.tabs.claim(request_id, "core2") == request_id
    assert h.tabs.opened(request_id, 5) is True
    thread.join(5)
    opened = out["result"]
    assert opened.reused is False and opened.link.opened is h.lives[5].opened
    assert h.tabs.is_borrowed(5) and h.lives[5].borrowed is True
    borrowed = h.events.of("ai_borrowed", 5)[0]
    assert borrowed == {"type": "ai_borrowed", "gen": 5, "active": True, "origin_gen": 1, "origin_device": "core1"}


def test_a_request_only_matches_the_waiting_number_and_the_same_device():
    h = Harness()
    thread, _ = h.start_open()
    request_id = h.request_id()
    assert h.tabs.claim(request_id, "core3") is None  # 機器名が違う
    assert h.tabs.claim("zzz", "core2") is None and h.tabs.claim(None, "core2") is None
    h.tabs.cancel(request_id)
    thread.join(3)
    assert h.tabs.claim(request_id, "core2") is None  # 終わった頼み


def test_an_unreachable_failure_answers_unreachable_and_another_failure_answers_stop():
    for reason, unreachable in ((reach.REFUSED, True), (reach.TIMEOUT, True), (reach.AUTH, False), (reach.HOST_KEY_CHANGED, False), (reach.OTHER, False)):
        h = Harness()
        thread, out = h.start_open()
        assert h.tabs.failed(h.request_id(), reason) is True
        thread.join(3)
        failure = out["result"]
        assert isinstance(failure, OpenFailure) and failure.reason == reason and failure.unreachable is unreachable


def test_an_unknown_host_key_waits_and_tells_the_origin_tab_and_the_wait_ends_at_five_minutes():
    clock = [0.0]
    h = Harness(clock=lambda: clock[0], human_wait=300.0)
    said: list[str] = []
    thread, out = h.start_open(on_wait=said.append)
    request_id = h.request_id()
    assert h.tabs.waiting(request_id) is True
    assert said == ["新しいタブ core2 のホストキーの確認を待っています"]
    time.sleep(0.1)  # 待ちの上限は、待ちに入った時刻から数え直す（時計を動かす前に、1回見せる）
    assert thread.is_alive()
    clock[0] = 299.0
    assert wait_for(lambda: thread.is_alive(), 0.2) and out == {}
    clock[0] = 301.0
    thread.join(3)
    failure = out["result"]
    assert isinstance(failure, OpenFailure) and failure.unreachable is False and "5分" in failure.text


def test_cancelling_the_confirmation_stops_the_work_without_accepting_the_key():
    h = Harness()
    thread, out = h.start_open()
    request_id = h.request_id()
    h.tabs.waiting(request_id)
    assert h.tabs.cancel(request_id) is True
    thread.join(3)
    failure = out["result"]
    assert failure.reason == reach.HOST_KEY_UNKNOWN and failure.unreachable is False
    assert h.tabs.cancel(request_id) is False  # 2回目は何もしない
    assert h.tabs.cancel(123) is False


def test_the_stop_mark_ends_the_wait_and_is_checked_every_poll():
    stop = threading.Event()
    h = Harness()
    thread, out = h.start_open(should_cancel=stop.is_set)
    h.request_id()
    assert thread.is_alive()
    stop.set()
    thread.join(3)
    assert isinstance(out["result"], OpenFailure) and out["result"].unreachable is False and "中止" in out["result"].text


def test_the_origin_tab_closing_cancels_its_requests():
    h = Harness()
    thread, out = h.start_open(origin_gen=7)
    h.request_id()
    h.tabs.cancel_origin(7)
    thread.join(3)
    assert isinstance(out["result"], OpenFailure) and out["result"].unreachable is False


def test_no_prompt_within_the_limit_stops_the_work_and_shows_a_note_on_the_tab():
    clock = [0.0]
    h = Harness(clock=lambda: clock[0], sleep=lambda seconds: clock.__setitem__(0, clock[0] + 10.0), prompt_timeout=30.0)
    thread, out = h.start_open()
    request_id = h.request_id()
    h.lives[5] = live(5, busy_screen=True)  # 画面の確認が通らない（プロンプトが出ない）
    h.tabs.opened(request_id, 5)
    thread.join(5)
    failure = out["result"]
    assert failure.reason == reach.NO_PROMPT and failure.unreachable is False
    assert h.events.of("ai_tab_notice", 5) and not h.tabs.is_borrowed(5)
    assert FakeLink.created[-1].closed is True


def test_a_tab_closed_before_the_first_prompt_stops_the_work():
    h = Harness()
    thread, out = h.start_open()
    request_id = h.request_id()
    h.tabs.opened(request_id, 9)  # 通し番号に当たる接続が無い（もう閉じた）
    thread.join(3)
    assert isinstance(out["result"], OpenFailure) and out["result"].unreachable is False


def test_giving_back_returns_the_turn_and_the_band_but_keeps_the_tab_and_the_connection():
    h = Harness()
    thread, out = h.start_open()
    request_id = h.request_id()
    h.lives[5] = live(5)
    h.tabs.opened(request_id, 5)
    thread.join(5)
    opened = out["result"]
    opened.link.has_turn = True
    opened.give_back()
    assert opened.link.turn_returned == 1 and opened.link.closed is True  # 受け手を外すだけ
    assert not h.tabs.is_borrowed(5) and h.lives[5].borrowed is False
    assert h.events.of("ai_borrowed", 5)[-1]["active"] is False
    assert 5 in h.lives and h.closed == [] and h.lives[5].opened.session.is_closed is False  # タブとつながりは残る
    assert not opened.lost()
    opened.give_back()  # 何度呼んでもよい
    assert len(h.events.of("ai_borrowed", 5)) == 2


def test_closing_a_new_tab_after_a_name_mismatch_closes_the_tab_but_never_a_reused_one():
    h = Harness()
    thread, out = h.start_open()
    request_id = h.request_id()
    h.lives[5] = live(5)
    h.tabs.opened(request_id, 5)
    thread.join(5)
    out["result"].close()
    assert h.closed == [5] and h.events.of("ai_tab_closed", 5)
    reused = Harness()
    reused.lives[3] = live(3)
    found = reused.tabs.find_open(1, Device("core2", "192.0.2.22", "ssh", 22, None, "utf-8", None, ("検証",)))
    assert found is not None and found.reused is True
    found.close()
    assert reused.closed == [] and 3 in reused.lives


def test_the_tab_closed_by_a_person_or_a_dropped_connection_is_lost():
    h = Harness()
    thread, out = h.start_open()
    request_id = h.request_id()
    h.lives[5] = live(5)
    h.tabs.opened(request_id, 5)
    thread.join(5)
    opened = out["result"]
    assert opened.lost() is False
    h.lives[5].opened.session.is_closed = True  # 機器から切れた
    assert opened.lost() is True
    h.lives[5].opened.session.is_closed = False
    h.lives.pop(5)  # 人がタブを閉じた
    assert opened.lost() is True
    h.tabs.forget_tab(5)
    assert not h.tabs.is_borrowed(5)


def test_a_stuck_note_goes_to_the_new_tab_only():
    h = Harness()
    thread, out = h.start_open()
    request_id = h.request_id()
    h.lives[5] = live(5)
    h.tabs.opened(request_id, 5)
    thread.join(5)
    out["result"].notice_stuck("AI 用のシェルを抜けられませんでした")
    notice = h.events.of("ai_tab_notice")[0]
    assert notice["gen"] == 5 and "抜けられません" in notice["text"]


# ---- 使い回す条件 ----


def device_of(name: str = "core2") -> Device:
    return Device(name, "192.0.2.22", "ssh", 22, None, "utf-8", None, ("検証",))


@pytest.mark.parametrize("change", [
    {"from_list": False}, {"closed": True}, {"ai_turn": True}, {"busy_screen": True},
])
def test_a_tab_is_not_reused_when_a_condition_fails(change):
    h = Harness()
    h.lives[3] = live(3, **change)
    assert h.tabs.find_open(1, device_of()) is None


def test_a_tab_is_not_reused_while_an_ai_work_runs_in_it_or_another_work_uses_it():
    h = Harness()
    h.lives[3] = live(3)
    h.running.add(3)
    assert h.tabs.find_open(1, device_of()) is None
    h.running.clear()
    first = h.tabs.find_open(1, device_of())
    assert first is not None and h.tabs.is_borrowed(3)
    assert h.tabs.find_open(2, device_of()) is None  # ほかの作業が使用中
    first.give_back()
    assert h.tabs.find_open(2, device_of()) is not None


def test_the_tab_with_the_smallest_number_is_reused_and_the_origin_tab_and_other_devices_are_skipped():
    h = Harness()
    h.lives[8] = live(8)
    h.lives[4] = live(4)
    h.lives[2] = live(2, name="core9")
    h.lives[1] = live(1)  # 元のタブ（同じ機器でも自分は使わない）
    found = h.tabs.find_open(1, device_of())
    assert found is not None and found.link.opened is h.lives[4].opened
    assert h.events.of("ai_borrowed", 4)[0]["origin_gen"] == 1


def test_a_reused_tab_is_not_marked_as_opened_by_ai_and_keeps_its_connection_when_given_back():
    h = Harness()
    h.lives[3] = live(3)
    found = h.tabs.find_open(1, device_of())
    assert found is not None and h.lives[3].ai_opened is False
    found.give_back()
    assert 3 in h.lives and h.closed == [] and not found.lost()


# ---- ブリッジの接続の処理 ----


class FakeOpenedTerminal(SimpleNamespace):
    pass


def fake_opened(session: Any = None) -> FakeOpenedTerminal:
    session = session or FakeSession()
    session.close = lambda: None
    return FakeOpenedTerminal(
        session=session, screen=None, log=SimpleNamespace(state="recording"), info=SimpleNamespace(kind="ssh", device_name="core2", host="192.0.2.22"),
        raw_log_path=Path("/tmp/a.raw.log"), events_log_path=None, login_watch=None, close=lambda: None,
    )


def device_request_patch(monkeypatch, bridge_module) -> None:
    """機器一覧の読み込みを使わず、機器一覧から選んだ接続の形の要求を返す。"""
    from commandpilot.gui.form import ConnectionRequest
    from commandpilot.terminal.ssh_open import SshTarget

    def request_from_device(params, devices_file, book, paths):  # noqa: ANN001, ANN202
        return ConnectionRequest(
            target=SshTarget("192.0.2.22", "admin", 22), name="core2", device_name="core2", in_device_list=True,
            label="192.0.2.22:22", size=(80, 24),
        )

    monkeypatch.setattr(bridge_module, "request_from_device", request_from_device)
    monkeypatch.setattr(bridge_module, "is_device_request", lambda params: "device_name" in params)


@pytest.fixture
def bridge_rig(tmp_path, monkeypatch):
    from commandpilot.gui import bridge as bridge_module

    device_request_patch(monkeypatch, bridge_module)
    calls: list[dict] = []
    behavior: dict[str, Any] = {"raise": None}

    def opener(target, *, attach=None, **kw):  # noqa: ANN001, ANN003, ANN202
        calls.append(kw)
        if behavior["raise"] is not None:
            raise behavior["raise"]
        opened = fake_opened()
        if attach is not None:
            attach(SimpleNamespace(add_receiver=lambda *a: None, add_event_handler=lambda *a: None, add_sent_handler=lambda *a: None))
        return opened

    rig = Rig(tmp_path, opener=opener, devices_file=tmp_path / "devices.json")
    yield rig, calls, behavior
    rig.close()


def test_a_connection_with_a_waiting_request_number_uses_five_seconds_and_marks_the_tab(bridge_rig):
    rig, calls, _ = bridge_rig
    api: Api = rig.api
    out: dict = {}
    device = device_of()

    def run() -> None:
        out["result"] = api._ai_tabs.open_new(1, device, OpenRequest("core1", timeout=5.0))

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    assert wait_for(lambda: rig.screen.of("ai_open_tab"))
    request_id = rig.screen.of("ai_open_tab")[0]["id"]
    result = api.connect({"device_name": "core2", "columns": 80, "rows": 24, "tab": "t9", "ai_request": request_id})
    assert result["ok"] is True, result
    assert result["title"].endswith("[AI が開いた]")
    assert calls[-1]["connect_timeout"] == AI_CONNECT_TIMEOUT_SECONDS == 5.0
    thread.join(5)
    opened = out["result"]
    assert opened.link.opened is api._live_of(result["generation"]).opened  # 流れが使うつなぎは、開いた端末から作る
    assert api._live_of(result["generation"]).borrowed is True


def test_a_connection_without_a_request_number_keeps_the_ordinary_wait_and_title(bridge_rig):
    rig, calls, _ = bridge_rig
    result = rig.api.connect({"device_name": "core2", "columns": 80, "rows": 24, "tab": "t1"})
    assert result["ok"] is True and "AI が開いた" not in result["title"]
    assert "connect_timeout" not in calls[-1]  # 人が押す接続の待ちは今のまま（引数を渡さない）


def test_a_stale_request_number_changes_nothing(bridge_rig):
    rig, calls, _ = bridge_rig
    result = rig.api.connect({"device_name": "core2", "columns": 80, "rows": 24, "tab": "t1", "ai_request": "no-such-request"})
    assert result["ok"] is True and "AI が開いた" not in result["title"] and "connect_timeout" not in calls[-1]


def start_request(api: Api, rig: Rig) -> tuple[threading.Thread, dict, str]:
    out: dict = {}

    def run() -> None:
        out["result"] = api._ai_tabs.open_new(1, device_of(), OpenRequest("core1"))

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    assert wait_for(lambda: rig.screen.of("ai_open_tab"))
    return thread, out, rig.screen.of("ai_open_tab")[-1]["id"]


def test_an_unreachable_failure_answers_unreachable_and_tells_the_screen_to_close_the_empty_tab(bridge_rig):
    from commandpilot.terminal.errors import Unreachable

    rig, _, behavior = bridge_rig
    refused = Unreachable("connect_failed", "接続できません")
    refused.__cause__ = ConnectionRefusedError(errno.ECONNREFUSED, "Connection refused")  # 元の例外の鎖から「届かない」と見分ける
    behavior["raise"] = refused
    thread, out, request_id = start_request(rig.api, rig)
    result = rig.api.connect({"device_name": "core2", "columns": 80, "rows": 24, "tab": "t9", "ai_request": request_id})
    assert result["ok"] is False and result["ai_close"] is True
    thread.join(5)
    assert isinstance(out["result"], OpenFailure) and out["result"].unreachable is True


def test_a_failure_that_is_not_unreachable_keeps_the_tab_with_its_reason(bridge_rig):
    from commandpilot.terminal.errors import LoginFailed

    rig, _, behavior = bridge_rig
    behavior["raise"] = LoginFailed("認証に失敗しました", kind="auth")
    thread, out, request_id = start_request(rig.api, rig)
    result = rig.api.connect({"device_name": "core2", "columns": 80, "rows": 24, "tab": "t9", "ai_request": request_id})
    assert result["ok"] is False and result["ai_close"] is False and result["message"]
    thread.join(5)
    assert out["result"].reason == reach.AUTH and out["result"].unreachable is False


def test_an_unknown_host_key_waits_and_accepting_through_the_normal_screen_ends_the_wait(bridge_rig):
    rig, calls, behavior = bridge_rig
    api: Api = rig.api
    said: list[str] = []
    out: dict = {}

    def run() -> None:
        out["result"] = api._ai_tabs.open_new(1, device_of(), OpenRequest("core1", on_wait=said.append))

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    assert wait_for(lambda: rig.screen.of("ai_open_tab"))
    request_id = rig.screen.of("ai_open_tab")[-1]["id"]
    behavior["raise"] = UnknownHostKey(StageInfo(1, 1, "core2", "192.0.2.22:22"), HostKeyInfo("ssh-ed25519", "a2V5", "SHA256:abc"), "core2")
    params = {"device_name": "core2", "columns": 80, "rows": 24, "tab": "t9", "ai_request": request_id}
    result = api.connect(params)
    assert result["ok"] is False and result["code"] == "host_key_unknown" and result["ai_request"] == request_id
    assert said == ["新しいタブ core2 のホストキーの確認を待っています"]  # 元のタブの AI の欄へ出す文
    assert thread.is_alive()  # 人が受け入れるまで AI の作業は止まる
    behavior["raise"] = None
    api._known_hosts.parent.mkdir(parents=True, exist_ok=True)
    accepted = api.accept_and_connect(params, result["passcode"], result["fingerprint"])
    assert accepted["ok"] is True and accepted["title"].endswith("[AI が開いた]")
    thread.join(5)
    assert not isinstance(out["result"], OpenFailure)


def test_a_changed_host_key_answers_stop_at_once_and_keeps_the_band(bridge_rig):
    rig, _, behavior = bridge_rig
    thread, out, request_id = start_request(rig.api, rig)
    behavior["raise"] = ChangedHostKey(
        StageInfo(1, 1, "core2", "192.0.2.22:22"), expected_fingerprint="SHA256:old", actual_fingerprint="SHA256:new",
        known_hosts=Path("/tmp/known_hosts.json"), host_key=None, device_name="core2",
    )
    result = rig.api.connect({"device_name": "core2", "columns": 80, "rows": 24, "tab": "t9", "ai_request": request_id})
    assert result["ok"] is False and result["code"] == "host_key_changed" and result.get("ai_close") is False
    thread.join(5)
    assert out["result"].reason == reach.HOST_KEY_CHANGED and out["result"].unreachable is False


def test_ai_tab_cancel_is_a_public_door_and_a_bad_argument_is_refused(bridge_rig):
    rig, _, _ = bridge_rig
    thread, out, request_id = start_request(rig.api, rig)
    assert rig.api.ai_tab_cancel(request_id) == {"ok": True, "cancelled": True}
    thread.join(5)
    assert out["result"].unreachable is False
    assert rig.api.ai_tab_cancel(request_id) == {"ok": True, "cancelled": False}
    assert rig.api.ai_tab_cancel(5)["ok"] is False


def test_closing_a_borrowed_tab_through_disconnect_makes_the_work_lose_it(bridge_rig):
    rig, _, _ = bridge_rig
    api: Api = rig.api
    thread, out, request_id = start_request(api, rig)
    result = api.connect({"device_name": "core2", "columns": 80, "rows": 24, "tab": "t9", "ai_request": request_id})
    thread.join(5)
    opened = out["result"]
    assert opened.lost() is False
    api.disconnect(result["generation"])  # 人がタブを閉じた
    assert opened.lost() is True
    assert api._ai_tabs.is_borrowed(result["generation"]) is False


# ---- AI 調査を始める前の確かめ ----


def test_a_borrowed_tab_cannot_start_an_ai_work_and_says_why():
    panes = AiPanes(lambda event: None, None, None)
    target = FakeTarget(1, SimpleNamespace(session=None))
    target.borrowed = True  # type: ignore[attr-defined]
    for result in (panes.options(target), panes.start(target, "調べて")):
        assert result["ok"] is False and result["code"] == "borrowed" and "使用中" in result["message"]


def test_the_panes_bind_the_open_hooks_to_the_origin_tab():
    calls: list[tuple] = []
    tabs = SimpleNamespace(find_open=lambda gen, device: calls.append(("find", gen, device)),
                           open_new=lambda gen, device, request: calls.append(("open", gen, device, request)))
    panes = AiPanes(lambda event: None, None, None, tabs_provider=lambda: tabs)
    hooks = panes._open_hooks(4)
    hooks["find_open"]("D")
    hooks["open_new"]("D", "R")
    assert calls == [("find", 4, "D"), ("open", 4, "D", "R")]
    assert AiPanes(lambda event: None, None, None)._open_hooks(4) == {}  # 渡さなければ経路 A は使わない
