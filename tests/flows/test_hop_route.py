"""REQ-67：道を選ぶ部品（flows/hop_route.py）。経路 A が届けば新しい接続、届かなければ経路 B へ1回だけ、ほかの失敗では止まる。偽の開く口を使う。値は架空。"""

from __future__ import annotations

from dataclasses import dataclass, field

import pytest

from commandpilot.flows.hop_route import HopRoute
from commandpilot.flows.hop_support import REACH_FIRST_TIMEOUT_SECONDS, HopSupport, OpenFailure, OpenRequest
from commandpilot.safety.classify import load_rules
from commandpilot.safety.gate.hop import HopLogin
from commandpilot.safety.gate.hop_form import HopPlan
from commandpilot.safety.gate.hop_route import (
    ACTION_IN_SESSION,
    ACTION_OPENED,
    ACTION_STOP,
    ROUTE_IN_SESSION,
    ROUTE_TAB,
    SKIP_NO_OPEN,
    SKIP_REMEMBERED,
    SKIP_SERIAL,
)
from commandpilot.settings.devices import model
from commandpilot.settings.devices.model import DeviceList, Folder
from tests.safety.gate.support import make_device


@dataclass
class FakeOpened:
    link: object = None
    reused: bool = False
    jump_hosts: tuple[str, ...] = ()
    closed: bool = False

    def lost(self) -> bool:
        return False

    def give_back(self) -> None:
        pass

    def close(self) -> None:
        self.closed = True

    def notice_stuck(self, text: str) -> None:
        pass


@dataclass
class Openers:
    """偽の開く口。``find_open`` の答え・``open_new`` の答え（失敗なら OpenFailure）を決めて、呼ばれた中身を覚える。"""

    found: dict[str, FakeOpened] = field(default_factory=dict)
    answer: object = None
    requests: list[tuple[str, OpenRequest]] = field(default_factory=list)

    def find_open(self, device):  # noqa: ANN001, ANN201
        return self.found.get(device.name)

    def open_new(self, device, request):  # noqa: ANN001, ANN201
        self.requests.append((device.name, request))
        return self.answer if self.answer is not None else FakeOpened(jump_hosts=tuple(device.jump_hosts))


def devices() -> DeviceList:
    return DeviceList(
        roots=[Folder("本番")],
        devices=[
            make_device("core1", ("本番",), host="192.0.2.11", hostname="core-sw01"),
            make_device("web01", ("本番",), host="192.0.2.20", hostname="web01"),
            make_device("far01", ("本番",), host="192.0.2.30", hostname="far01", jump_hosts=("jump1",)),
            make_device("jump1", ("本番",), host="192.0.2.5", hostname="jump1"),
            model_serial(),
        ],
    )


def model_serial():  # noqa: ANN201
    return make_device("ser01", ("本番",), host="/dev/ttyUSB0", kind=model.KIND_SERIAL, port=9600, hostname="ser01")


def plan_for(name: str) -> HopPlan:
    return HopPlan("core1", name, ("本番",), "linux", f"ssh {name}", f"ssh {name}", "ssh")


def make_route(openers: Openers | None, *, with_open: bool = True, waits: list[str] | None = None, dests: list[str] | None = None) -> HopRoute:
    support = HopSupport(
        rules_for=lambda device: load_rules(device.platform), login_for=lambda device: HopLogin(), username_for=lambda device: None,
        find_open=openers.find_open if openers is not None and with_open else None,
        open_new=openers.open_new if openers is not None and with_open else None,
    )
    return HopRoute(
        support, devices(), origin=lambda: "core1", on_dest=(lambda d: dests.append(d.name)) if dests is not None else None,
        on_wait=waits.append if waits is not None else None,
    )


# ---- 経路 A が届けば新しい接続 ----


def test_route_a_that_reaches_opens_a_new_connection_with_the_5_second_wait():
    openers = Openers()
    route = make_route(openers)
    choice = route.choose(plan_for("web01"))
    assert choice.action == ACTION_OPENED and choice.opened is not None
    assert choice.info.kind == ROUTE_TAB and choice.info.reused is False and choice.info.failure == ""
    name, request = openers.requests[0]
    assert name == "web01" and request.origin_device == "core1"
    assert request.timeout == REACH_FIRST_TIMEOUT_SECONDS == 5.0


def test_a_jump_host_device_goes_through_the_registered_route_only_and_never_directly():
    openers = Openers()
    route = make_route(openers)
    choice = route.choose(plan_for("far01"))
    assert choice.action == ACTION_OPENED and choice.info.jump_hosts == ("jump1",)
    # 開く口は機器を渡されるだけ。接続先は登録から作られる（build_target）ので、ここで PC からの直接の接続を作る道は無い
    assert [name for name, _request in openers.requests] == ["far01"]
    view = route.describe(plan_for("far01"))
    assert view.jump_hosts == ("jump1",) and "jump1" in view.plan_a and "far01" in view.plan_a
    assert "直接" in route.describe(plan_for("web01")).plan_a


# ---- 届かなければ経路 B へ1回だけ ----


def test_an_unreachable_failure_switches_to_the_in_session_route():
    openers = Openers(answer=OpenFailure("timeout", "つなぐ時間切れ", True))
    route = make_route(openers)
    choice = route.choose(plan_for("web01"))
    assert choice.action == ACTION_IN_SESSION and choice.info.kind == ROUTE_IN_SESSION
    assert choice.info.failure == "timeout" and choice.info.failure_text == "つなぐ時間切れ"
    assert len(openers.requests) == 1


def test_unreachable_is_remembered_for_this_work_only_and_route_a_is_not_tried_again():
    openers = Openers(answer=OpenFailure("refused", "断られた", True))
    route = make_route(openers)
    route.choose(plan_for("web01"))
    again = route.choose(plan_for("web01"))
    assert again.action == ACTION_IN_SESSION and again.info.skipped == SKIP_REMEMBERED
    assert len(openers.requests) == 1  # 2回目は経路 A を試していない
    assert route.remembered("web01")
    view = route.describe(plan_for("web01"))
    assert view.skipped == SKIP_REMEMBERED and view.try_open is False
    other = route.choose(plan_for("far01"))  # ほかの機器は覚えていない
    assert other.info.skipped == ""
    # 新しい作業（新しい部品）では忘れている
    fresh = make_route(openers)
    assert not fresh.remembered("web01")
    fresh.choose(plan_for("web01"))
    assert len(openers.requests) == 3


@pytest.mark.parametrize("reason", ["host_key_unknown", "host_key_changed", "auth", "kex", "banner", "forward_prohibited", "no_prompt", "other"])
def test_every_other_failure_stops_and_never_goes_to_route_b(reason):
    openers = Openers(answer=OpenFailure(reason, "理由の文", False))
    route = make_route(openers)
    choice = route.choose(plan_for("web01"))
    assert choice.action == ACTION_STOP and choice.reason == reason and choice.detail == "理由の文"
    assert not route.remembered("web01")  # 「届かない」ではないので覚えない


# ---- 開いているタブを使い回す・経路 A を飛ばす ----


def test_an_open_tab_is_reused_without_opening_a_new_one():
    found = FakeOpened(reused=True, jump_hosts=())
    openers = Openers(found={"web01": found})
    route = make_route(openers)
    choice = route.choose(plan_for("web01"))
    assert choice.action == ACTION_OPENED and choice.opened is found
    assert choice.info.reused is True and choice.info.kind == ROUTE_TAB
    assert openers.requests == []


def test_a_serial_device_skips_route_a():
    openers = Openers()
    route = make_route(openers)
    choice = route.choose(plan_for("ser01"))
    assert choice.action == ACTION_IN_SESSION and choice.info.skipped == SKIP_SERIAL
    assert openers.requests == []
    assert route.describe(plan_for("ser01")).skipped == SKIP_SERIAL


def test_a_call_that_cannot_open_skips_route_a():
    route = make_route(Openers(), with_open=False)
    choice = route.choose(plan_for("web01"))
    assert choice.action == ACTION_IN_SESSION and choice.info.skipped == SKIP_NO_OPEN


def test_the_destination_secrets_are_added_before_anything_else():
    dests: list[str] = []
    route = make_route(Openers(), dests=dests)
    route.choose(plan_for("web01"))
    route.choose(plan_for("far01"))
    assert dests == ["web01", "far01"]
