"""REQ-67 のレビューの修正：画面の新しいタブの周りの、つなぐ前の失敗・登録の前に切れた・取り消しの理由・使用中の印の付け方。偽の端末・偽の画面だけを使う。"""

from __future__ import annotations

import threading
from dataclasses import replace
from types import SimpleNamespace

import pytest

from commandpilot.flows.hop_support import OpenFailure, OpenRequest
from commandpilot.terminal import reach
from tests.gui.helpers import Rig, wait_for
from tests.gui.test_ai_tabs import (  # noqa: F401 - 偽の道具と部品を、同じ形で使う（autouse の fake_gate も含む）
    Harness,
    ai_tabs_module,
    bridge_rig,
    device_of,
    device_request_patch,
    fake_gate,
    fake_opened,
    live,
    start_request,
)

PARAMS = {"device_name": "core2", "columns": 80, "rows": 24, "tab": "t9"}


def test_a_failure_before_connecting_answers_the_waiting_request_with_the_real_text(bridge_rig, monkeypatch):
    """機器の登録が読めない・踏み台が無い・機器が消えた・認証情報の一覧が読めない（FormError）でも、待っている頼みに本当の文で答える。"""
    from commandpilot.gui import bridge as bridge_module
    from commandpilot.gui.form import FormError

    rig, calls, _ = bridge_rig

    def broken(params, devices_file, book, paths):  # noqa: ANN001, ANN202
        raise FormError("機器一覧に「core2」が見つかりません（devices.json を確認してください）")

    monkeypatch.setattr(bridge_module, "request_from_device", broken)
    thread, out, request_id = start_request(rig.api, rig)
    result = rig.api.connect({**PARAMS, "ai_request": request_id})
    assert result["ok"] is False and result["code"] == "invalid_input"
    thread.join(5)
    assert not thread.is_alive()  # 5分待たされない
    failure = out["result"]
    assert isinstance(failure, OpenFailure) and failure.unreachable is False and failure.reason == reach.OTHER
    assert "機器一覧に「core2」が見つかりません" in failure.text
    assert calls == []  # 接続には進んでいない


def test_a_config_error_before_connecting_also_answers(bridge_rig):
    rig, _, _ = bridge_rig
    rig.api._config_error = "config.toml の 3 行目が読めません"
    thread, out, request_id = start_request(rig.api, rig)
    result = rig.api.connect({**PARAMS, "ai_request": request_id})
    assert result["ok"] is False and result["code"] == "config_error"
    thread.join(5)
    assert not thread.is_alive() and "config.toml の 3 行目" in out["result"].text


def test_an_unexpected_error_while_preparing_answers_and_is_raised_again(bridge_rig, monkeypatch):
    from commandpilot.gui import bridge as bridge_module

    rig, _, _ = bridge_rig

    def boom(params, devices_file, book, paths):  # noqa: ANN001, ANN202
        raise RuntimeError("想定外")

    monkeypatch.setattr(bridge_module, "request_from_device", boom)
    thread, out, request_id = start_request(rig.api, rig)
    with pytest.raises(RuntimeError):
        rig.api._connect({**PARAMS, "ai_request": request_id}, None)
    thread.join(5)
    assert not thread.is_alive() and "RuntimeError" in out["result"].text


def test_a_request_for_another_device_is_not_claimed_even_before_preparing(bridge_rig):
    rig, _, _ = bridge_rig
    thread, out, request_id = start_request(rig.api, rig)  # 頼みは core2（device_of）
    assert rig.api._ai_tabs.claim(request_id, "other") is None
    assert rig.api._ai_tabs.claim(request_id, None) is None
    assert rig.api._ai_tabs.claim(request_id, " core2 ") == request_id
    rig.api.ai_tab_cancel(request_id)
    thread.join(5)


def test_a_connection_closed_before_registration_answers_the_request(tmp_path, monkeypatch):
    from commandpilot.gui import bridge as bridge_module

    device_request_patch(monkeypatch, bridge_module)

    def opener(target, *, attach=None, **kw):  # noqa: ANN001, ANN003, ANN202
        opened = fake_opened()
        if attach is not None:
            attach(SimpleNamespace(add_receiver=lambda *a: None, add_event_handler=lambda *a: None, add_sent_handler=lambda *a: None))
            attach.__defaults__[0].closed = True  # 登録の前に、切断の知らせが先に来た（_open の gone の分かれ道）
        return opened

    rig = Rig(tmp_path, opener=opener, devices_file=tmp_path / "devices.json")
    try:
        thread, out, request_id = start_request(rig.api, rig)
        rig.api.connect({**PARAMS, "ai_request": request_id})
        thread.join(5)
        assert not thread.is_alive()
        assert isinstance(out["result"], OpenFailure) and out["result"].unreachable is False
        assert "閉じられました" in out["result"].text
    finally:
        rig.close()


def test_a_cancel_while_connecting_uses_the_cancelled_reason_and_at_the_host_key_wait_keeps_the_host_key_reason(bridge_rig):
    rig, _, _ = bridge_rig
    thread, out, request_id = start_request(rig.api, rig)
    assert rig.api.ai_tab_cancel(request_id)["cancelled"] is True
    thread.join(5)
    assert out["result"].reason == "cancelled" and "取り消されました" in out["result"].text
    assert "ホストキー" not in out["result"].text
    count = len(rig.screen.of("ai_open_tab"))
    out = {}
    thread = threading.Thread(target=lambda: out.update(result=rig.api._ai_tabs.open_new(1, device_of(), OpenRequest("core1"))), daemon=True)
    thread.start()
    assert wait_for(lambda: len(rig.screen.of("ai_open_tab")) > count)
    request_id = rig.screen.of("ai_open_tab")[-1]["id"]
    rig.api._ai_tabs.waiting(request_id)  # 知らないホストキーの確認を待っているときだけ、その理由
    rig.api.ai_tab_cancel(request_id)
    thread.join(5)
    assert out["result"].reason == reach.HOST_KEY_UNKNOWN


def test_the_used_marker_is_set_when_the_request_is_answered_not_after_the_prompt_wait(bridge_rig):
    """答えた時点で使用中の印が付く（最初のプロンプトを待つ最長30秒の間も、人や別の作業に取られない）。"""
    rig, _, _ = bridge_rig
    api = rig.api
    thread, out, request_id = start_request(api, rig)
    result = api.connect({**PARAMS, "ai_request": request_id})
    assert result["ok"] is True
    assert api._ai_tabs.is_borrowed(result["generation"]) is True
    assert wait_for(lambda: any(event.get("active") is True and event.get("gen") == result["generation"] for event in rig.screen.of("ai_borrowed")))
    thread.join(5)


# ---- 使い回しの確かめと印付けは1回のロックの中 ----


def test_two_flows_cannot_pick_the_same_reusable_tab():
    harness = Harness()
    harness.lives[7] = live(7)
    first = harness.tabs.find_open(1, device_of())
    second = harness.tabs.find_open(2, device_of())
    assert first is not None and second is None  # 先に選んだ作業が使用中にした
    assert harness.tabs.borrowed_from(7) == 1
    first.give_back()
    assert harness.tabs.find_open(2, device_of()) is not None


def test_a_tab_where_the_human_started_the_ai_after_the_check_is_not_reused():
    harness = Harness()
    harness.lives[7] = live(7)
    calls = {"n": 0}

    def running(gen: int) -> bool:
        calls["n"] += 1
        return calls["n"] >= 2  # 最初の確かめでは動いていない。印を付けた後の見直しで、人が AI 調査を押していた

    harness.tabs._pane_running = running
    assert harness.tabs.find_open(1, device_of()) is None
    assert harness.tabs.is_borrowed(7) is False and harness.lives[7].borrowed is False  # 付けた印は黙って外した
    assert harness.events.of("ai_borrowed") == []


def test_a_link_error_in_find_open_does_not_raise_and_does_not_leave_the_marker(monkeypatch):
    harness = Harness()
    harness.lives[7] = live(7)

    def broken(opened, **_options):  # noqa: ANN001, ANN003, ANN202
        raise RuntimeError("つなぎを作れない")

    monkeypatch.setattr(ai_tabs_module, "GateLink", SimpleNamespace(of=broken))
    assert harness.tabs.find_open(1, device_of()) is None
    assert harness.tabs.is_borrowed(7) is False and harness.lives[7].borrowed is False


def test_the_reused_tab_carries_the_registered_jump_hosts():
    harness = Harness()
    harness.lives[7] = live(7)
    device = replace(device_of(), jump_hosts=("jump1",))
    found = harness.tabs.find_open(1, device)
    assert found is not None and found.jump_hosts == ("jump1",)


def test_a_new_tab_carries_the_registered_jump_hosts_and_a_failure_releases_the_marker():
    harness = Harness()
    device = replace(device_of(), jump_hosts=("jump1",))
    out: dict = {}

    def run() -> None:
        out["result"] = harness.tabs.open_new(1, device, OpenRequest("core1"))

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    request_id = harness.request_id()
    harness.lives[5] = live(5)
    harness.tabs.opened(request_id, 5)
    assert harness.tabs.is_borrowed(5) is True  # 答えた時点で印が付く
    thread.join(5)
    assert out["result"].jump_hosts == ("jump1",)
    out["result"].give_back()
    assert harness.tabs.is_borrowed(5) is False


def test_a_prompt_that_never_comes_releases_the_marker_set_when_answered():
    harness = Harness(prompt_timeout=0.2)
    harness.lives[5] = live(5, chars=0)  # 何も出ない
    thread, out = harness.start_open()
    request_id = harness.request_id()
    harness.tabs.opened(request_id, 5)
    thread.join(5)
    assert isinstance(out["result"], OpenFailure) and out["result"].reason == reach.NO_PROMPT
    assert harness.tabs.is_borrowed(5) is False


# ---- 元のタブの「手動に切り替える」が、借りている新しいタブにも効く ----


def test_a_manual_switch_at_the_origin_tab_also_switches_the_borrowed_tabs_link(monkeypatch):
    switched: list[object] = []
    monkeypatch.setattr(type(fake_link_class()), "switch_to_manual", lambda self: switched.append(self) or True, raising=False)
    harness = Harness()
    harness.lives[7] = live(7)
    harness.lives[8] = live(8, name="core3")
    found = harness.tabs.find_open(1, device_of())
    other = harness.tabs.find_open(2, device_of("core3"))  # 別の元のタブが借りているタブには、触らない
    assert found is not None and other is not None
    harness.tabs.switch_to_manual_from(1)
    assert switched == [found.link]
    found.give_back()
    harness.tabs.switch_to_manual_from(1)  # 返した後は、何もしない
    assert switched == [found.link]


def fake_link_class():  # noqa: ANN201
    from tests.gui.test_ai_tabs import FakeLink

    return FakeLink(None)


def test_the_panes_manual_calls_the_tabs_when_the_origin_pane_enters_the_human_turn():
    from commandpilot.gui.ai_pane import AiPanes

    called: list[int] = []
    tabs = SimpleNamespace(switch_to_manual_from=called.append)
    panes = AiPanes(lambda event: None, None, None, tabs_provider=lambda: tabs)
    pane = panes.pane  # 動いている欄が無ければ、何も切り替えない
    assert panes.manual(3)["ok"] is False and called == []
    from commandpilot.gui.ai_pane import AiPane

    running = panes._new_pane(3)
    running.running = True
    panes._panes[3] = running
    assert panes.manual(3) == {"ok": True}
    assert called == [] and running.manual_requested is True  # REQ-86：借りたタブのつなぎは、人の番に入ったとき（流れが送っている途中の手順の結果を受け取った後）に手動にする
    running._human_entered({"round": 1})
    assert called == [3]
    del pane
