"""REQ-67：送信ゲートの、道を選ぶ部品の呼び方（承認は1回・経路 A では元のつなぎに何も届かない・踏み台のフォルダは見ない）。偽の機器・偽の道を選ぶ部品を使う。値はすべて架空。"""

from __future__ import annotations

from dataclasses import replace

import pytest

from commandpilot.safety.gate import port, reasons, record
from commandpilot.safety.gate.hop_form import HopPlan, HopScope
from commandpilot.safety.gate.hop_route import (
    ACTION_IN_SESSION,
    ACTION_OPENED,
    ACTION_STOP,
    HOSTKEY_NOTE_TEXT,
    ROUTE_IN_SESSION,
    ROUTE_ORDER_TEXT,
    ROUTE_TAB,
    RouteChoice,
    RouteInfo,
    RouteView,
)
from commandpilot.safety.gate.run_result import RunStatus
from commandpilot.settings.config import ApprovalStage
from commandpilot.settings.devices import model
from tests.safety.gate.fake_device import FakeDevice
from tests.safety.gate.run_support import FakeRecord, make_run_gate
from tests.safety.gate.support import PROFILE_ID, FakeHuman, sample_devices, screen, step

SEMI, AUTO, MANUAL = ApprovalStage.SEMI_AUTO, ApprovalStage.AUTO, ApprovalStage.MANUAL


class FakeRouter:
    """道を選ぶ部品の偽。呼ばれた回数と受け取った行き先を覚え、決めた答えを返す。"""

    def __init__(self, choice: RouteChoice | None = None, view: RouteView | None = None) -> None:
        self.choice = choice or RouteChoice(ACTION_IN_SESSION, RouteInfo(ROUTE_IN_SESSION))
        self.view = view or RouteView("直接（PC から web01）")
        self.chosen: list[HopPlan] = []
        self.described: list[HopPlan] = []

    def describe(self, plan: HopPlan) -> RouteView:
        self.described.append(plan)
        return self.view

    def choose(self, plan: HopPlan) -> RouteChoice:
        self.chosen.append(plan)
        return self.choice


def run_world(tmp_path, router, *, stage=SEMI, human=None, **kw):
    device = FakeDevice(prompt="core-sw01# ", kind="telnet")
    scope = HopScope(PROFILE_ID, lambda dev: dev.username, router=router)
    world = make_run_gate(device, tmp_path, stage=stage, human=human, hop=scope, **kw)
    return device, world


def opened_choice(**info) -> RouteChoice:
    return RouteChoice(ACTION_OPENED, RouteInfo(ROUTE_TAB, **info), opened=object())


# ---- 経路 A：開けたら、今の機器には何も送らない ----


def test_when_the_new_connection_opens_nothing_is_sent_to_the_current_device(tmp_path):
    router = FakeRouter(opened_choice(jump_hosts=("jump1",)))
    device, world = run_world(tmp_path, router)
    try:
        result = world.run(step("ssh web01", "core1"))
        assert result.status is RunStatus.HOP_OPENED
        assert result.hop is not None and result.hop.dest == "web01"
        assert result.route is not None and result.route.kind == ROUTE_TAB and result.route.jump_hosts == ("jump1",)
        assert result.opened is router.choice.opened
        assert device.link.lines == []  # 元のつなぎには何も届かない
        assert world.record.of(record.SENDING) == [] and world.record.of(record.SENT) == []
        assert result.stop_kind is None
    finally:
        device.close()


def test_the_route_event_is_written_with_the_kind_jump_hosts_and_failure(tmp_path):
    router = FakeRouter(opened_choice(jump_hosts=("jump1",), reused=True))
    device, world = run_world(tmp_path, router)
    try:
        world.run(step("ssh web01", "core1"))
        row = world.record.of(record.HOP_ROUTE)[0]
        assert row["route"] == "tab" and row["jump_hosts"] == ["jump1"] and row["reused"] is True
        assert row["dest"] == "web01" and row["action"] == ACTION_OPENED
        assert world.record.kinds().index(record.JUDGED) < world.record.kinds().index(record.HOP_ROUTE)
    finally:
        device.close()


# ---- 経路 B：今までどおり送る。承認はそのまま ----


def test_the_in_session_route_sends_the_text_as_before_and_carries_the_route(tmp_path):
    info = RouteInfo(ROUTE_IN_SESSION, failure="timeout", failure_text="つなぐ時間切れ")
    router = FakeRouter(RouteChoice(ACTION_IN_SESSION, info))
    device, world = run_world(tmp_path, router)
    device.script("ssh -l admin 192.0.2.20", output="admin@192.0.2.20's password: ", marker=False, prompt="")
    try:
        result = world.run(step("ssh web01", "core1"))
        assert result.status is RunStatus.HOP_SENT
        assert device.link.lines == ["ssh -l admin 192.0.2.20"]
        assert result.route == info
        row = world.record.of(record.HOP_ROUTE)[0]
        assert row["route"] == "in_session" and row["route_failure"] == "timeout"
    finally:
        device.close()


def test_the_approval_is_asked_once_and_not_again_when_switching_to_the_in_session_route(tmp_path):
    human = FakeHuman()
    router = FakeRouter(RouteChoice(ACTION_IN_SESSION, RouteInfo(ROUTE_IN_SESSION, failure="refused")))
    device, world = run_world(tmp_path, router, human=human)
    device.script("ssh -l admin 192.0.2.20", output="x", marker=False, prompt="")
    try:
        result = world.run(step("ssh web01", "core1"))
        assert result.status is RunStatus.HOP_SENT
        assert human.approvals_asked == 1
        assert len(world.record.of(record.APPROVAL_ASKED)) == 1
        assert len(router.chosen) == 1
    finally:
        device.close()


def test_the_approval_is_asked_once_for_the_new_connection_route_too(tmp_path):
    human = FakeHuman()
    router = FakeRouter(opened_choice())
    device, world = run_world(tmp_path, router, human=human)
    try:
        world.run(step("ssh web01", "core1"))
        assert human.approvals_asked == 1 and len(router.chosen) == 1
        # 同じ承認でもう一度は通らない（送ろうとした時点で消える）
        world.run(step("ssh web01", "core1"))
        assert human.approvals_asked == 2
    finally:
        device.close()


def test_with_both_items_off_in_a_semi_auto_stage_neither_route_asks(tmp_path):
    devices = sample_devices(root_must={model.APPROVE_HOP: False}, child_must={model.APPROVE_HOP: False})
    for choice in (opened_choice(), RouteChoice(ACTION_IN_SESSION, RouteInfo(ROUTE_IN_SESSION))):
        human = FakeHuman()
        device, world = run_world(tmp_path, FakeRouter(choice), human=human, devices=devices)
        device.script("ssh -l admin 192.0.2.20", output="x", marker=False, prompt="")
        try:
            result = world.run(step("ssh web01", "core1"))
            assert result.status in (RunStatus.HOP_OPENED, RunStatus.HOP_SENT)
            assert human.approvals_asked == 0
        finally:
            device.close()


def test_in_a_manual_stage_both_routes_ask_once(tmp_path):
    devices = sample_devices(root_must={model.APPROVE_HOP: False}, child_must={model.APPROVE_HOP: False})
    human = FakeHuman()
    device, world = run_world(tmp_path, FakeRouter(opened_choice()), human=human, devices=devices, stage=MANUAL)
    try:
        result = world.run(step("ssh web01", "core1"))
        assert result.status is RunStatus.HOP_OPENED and human.approvals_asked == 1
    finally:
        device.close()


# ---- 「道を選んだ」を作業記録に書けなかった ----


class ClosableOpened:
    def __init__(self) -> None:
        self.closed = 0

    def close(self) -> None:
        self.closed += 1


@pytest.mark.parametrize("reused", [False, True])
def test_when_the_route_event_cannot_be_written_the_opened_thing_is_given_back_even_if_it_was_reused(tmp_path, reused):
    opened = ClosableOpened()
    router = FakeRouter(RouteChoice(ACTION_OPENED, RouteInfo(ROUTE_TAB, reused=reused), opened=opened))
    record_sink = FakeRecord()
    record_sink.fail_kinds = {record.HOP_ROUTE}
    device, world = run_world(tmp_path, router, record=record_sink)
    try:
        result = world.run(step("ssh web01", "core1"))
        assert result.status is RunStatus.STOPPED and result.stop.code == reasons.RECORD_UNWRITABLE
        assert opened.closed == 1  # 使い回したタブも返す（使用中の印・帯が残らない）
        assert device.link.lines == []
    finally:
        device.close()


# ---- 止める ----


def test_a_stop_choice_sends_nothing_and_stops_for_a_human(tmp_path):
    choice = RouteChoice(ACTION_STOP, RouteInfo(ROUTE_TAB, failure="auth"), detail="認証の失敗", reason="auth")
    device, world = run_world(tmp_path, FakeRouter(choice))
    try:
        result = world.run(step("ssh web01", "core1"))
        assert result.status is RunStatus.STOPPED and result.stop.code == reasons.HOP_ROUTE_FAILED
        assert result.stop_detail == "認証の失敗"
        assert device.link.lines == []
        stopped = world.record.of(record.STOPPED)[-1]
        assert stopped["reason"] == reasons.HOP_ROUTE_FAILED and stopped["phase"] == "route"
    finally:
        device.close()


def test_a_router_that_raises_stops_without_sending(tmp_path):
    class Broken(FakeRouter):
        def choose(self, plan):  # noqa: ANN001, ANN201
            raise RuntimeError("壊れた")

    device, world = run_world(tmp_path, Broken())
    try:
        result = world.run(step("ssh web01", "core1"))
        assert result.status is RunStatus.STOPPED and result.stop.code == reasons.HOP_ROUTE_FAILED
        assert device.link.lines == []
    finally:
        device.close()


def test_a_declined_approval_never_reaches_the_router(tmp_path):
    router = FakeRouter(opened_choice())
    human = FakeHuman(approval=port.ApprovalChoice.DECLINE)
    device, world = run_world(tmp_path, router, human=human)
    try:
        result = world.run(step("ssh web01", "core1"))
        assert result.status is RunStatus.STOPPED and result.stop.code == reasons.DECLINED
        assert router.chosen == []
    finally:
        device.close()


# ---- フォルダの許可・踏み台のフォルダ ----


def test_a_destination_folder_without_the_llm_permission_never_calls_the_router(tmp_path):
    router = FakeRouter(opened_choice())
    device, world = run_world(tmp_path, router)
    try:
        result = world.run(step("ssh lab1", "core1"))  # lab1 は「検証」フォルダ（LLM の許可なし）
        assert result.status is RunStatus.STOPPED and result.stop.code == reasons.HOP_LLM_NOT_ALLOWED
        assert router.chosen == [] and router.described == []
        assert device.link.lines == []
    finally:
        device.close()


def test_the_jump_hosts_folder_approval_is_not_looked_at(tmp_path):
    """踏み台の機器のフォルダの承認必須「乗り込み」がオンでも、行き先と今の機器の決まりだけで承認が決まる。"""
    devices = sample_devices(root_must={model.APPROVE_HOP: False}, child_must={model.APPROVE_HOP: False})
    jump = next(d for d in devices.devices if d.name == "lab1")  # 別のフォルダ（検証）にある踏み台
    web = next(d for d in devices.devices if d.name == "web01")
    index = devices.devices.index(web)
    devices.devices[index] = replace(web, jump_hosts=(jump.name,))
    human = FakeHuman()
    jump_folder = devices.folder(tuple(jump.folder))
    jump_folder.must_approve = {**jump_folder.must_approve, model.APPROVE_HOP: True}
    device, world = run_world(tmp_path, FakeRouter(opened_choice(jump_hosts=(jump.name,))), human=human, devices=devices)
    try:
        result = world.run(step("ssh web01", "core1"))
        assert result.status is RunStatus.HOP_OPENED
        assert human.approvals_asked == 0
    finally:
        device.close()


# ---- 承認の画面 ----


def test_the_approval_view_shows_the_order_the_host_key_note_and_the_route_a_content(tmp_path):
    human = FakeHuman()
    router = FakeRouter(opened_choice(), view=RouteView("踏み台 jump1 → web01", jump_hosts=("jump1",)))
    device, world = run_world(tmp_path, router, human=human)
    try:
        world.run(step("ssh web01", "core1"))
        view = human.of_type(port.ApprovalQuestion)[0].hop
        assert view.route_order == ROUTE_ORDER_TEXT and view.hostkey_note == HOSTKEY_NOTE_TEXT
        assert view.route_a == "踏み台 jump1 → web01"
        assert "新しいタブ" in view.route_order and "乗り込み" in view.route_order
        assert "ホストキー" in view.hostkey_note
        assert view.added == ("ユーザー",)
    finally:
        device.close()


def test_without_a_router_the_view_keeps_the_req65_shape(tmp_path):
    human = FakeHuman()
    device, world = run_world(tmp_path, None, human=human)
    device.script("ssh -l admin 192.0.2.20", output="x", marker=False, prompt="")
    try:
        result = world.run(step("ssh web01", "core1"))
        assert result.status is RunStatus.HOP_SENT and result.route is None
        view = human.of_type(port.ApprovalQuestion)[0].hop
        assert view.route_order == "" and view.route_a == "" and view.hostkey_note == ""
        assert world.record.of(record.HOP_ROUTE) == []
    finally:
        device.close()


def test_a_router_is_not_asked_when_the_gate_is_for_the_destination(tmp_path):
    router = FakeRouter(opened_choice())
    device = FakeDevice(prompt="core-sw01# ", kind="telnet")
    scope = HopScope(PROFILE_ID, lambda dev: dev.username, destination=True, router=router)
    world = make_run_gate(device, tmp_path, hop=scope)
    try:
        result = world.gate.evaluate(step("ssh web01", "core1"), screen("core-sw01#"))
        assert result.hop is None
        assert router.chosen == []
    finally:
        device.close()


def test_evaluate_alone_never_calls_the_router(tmp_path):
    router = FakeRouter(opened_choice())
    device, world = run_world(tmp_path, router)
    try:
        result = world.gate.evaluate(step("ssh web01", "core1"), screen("core-sw01#"))
        assert result.hop is not None and router.chosen == []
    finally:
        device.close()
