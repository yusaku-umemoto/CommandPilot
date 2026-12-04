"""REQ-67：CLI（``flow run investigate``）で、AI が別の機器へ移るとき、登録の経路（経路 A）をタブの無い新しい接続で開く。偽の端末・偽の LLM だけを使う。値は架空。

開く処理（``opener``）は、機器の名前で偽の端末のつなぎを返す。2台目の接続を開くときに渡される引数（TCP の待ち5秒）・知らないホストキーで止まること・
同じ作業の中で使い回して終わりにまとめて閉じることを確かめる。
"""

from __future__ import annotations

import io
from typing import Any

import pytest

from commandpilot.cli.flow_cmd import FlowHooks
from commandpilot.cli.main import main
from commandpilot.llm.gateway.fake import FakeClient
from commandpilot.settings.devices import model
from commandpilot.settings.devices.model import DeviceList, Folder
from commandpilot.settings.paths import ENV_DATA
from commandpilot.terminal.reach import HOST_KEY_UNKNOWN, TIMEOUT, make_reach
from commandpilot.tools.open_device import EXIT_REJECTED, KIND_HOST_KEY, OpenDeviceError
from tests.cli_edit_support import FakeTty
from tests.flows.investigate_support import ASK, Brain, plan, sufficient
from tests.safety.gate.fake_device import FakeDevice
from tests.safety.gate.support import FakeHuman, make_device
from tests.test_cli_flow_investigate import FakeOpened, Rig, investigate, make_rig

WEB_PROMPT = "admin@web02:~$ "


def leave_plan() -> dict:
    return {"sufficient": False, "condition_numbers": [], "commands": [], "send_together": False, "leave": True}


class TwoDeviceRig:
    """core1 の偽の端末（最初の接続）と web02 の偽の端末（経路 A で開く）。``opener`` の呼び出しを覚える。"""

    def __init__(self, rig: Rig, second: FakeDevice) -> None:
        self.rig = rig
        self.second = second
        self.calls: list[dict[str, Any]] = []
        self.opened: dict[str, list[FakeOpened]] = {"core1": [], "web02": []}
        self.fail: Exception | None = None

    def hooks(self) -> FlowHooks:
        def opener(devices, device, **kwargs):  # noqa: ANN001, ANN003, ANN202
            self.calls.append({"device": device.name, **kwargs})
            if device.name != "core1" and self.fail is not None:
                raise self.fail
            link = self.rig.device.gate_link if device.name == "core1" else self.second.gate_link
            opened = FakeOpened(link)
            self.opened[device.name].append(opened)
            return opened

        return FlowHooks(opener=opener, client_factory=lambda profile, wire, custom, api_key, environ: self.rig.client)

    def run(self, argv: list[str]):  # noqa: ANN201
        out, err = io.StringIO(), io.StringIO()
        code = main(
            argv, environ={ENV_DATA: str(self.rig.root)}, stdout=out, stderr=err, stdin=io.StringIO(""), secret_prompt=lambda prompt: "",
            flow_hooks=self.hooks(), human=FakeHuman(),
        )
        return code, out.getvalue(), err.getvalue()


def devices_with_web02(profile_ids: tuple[str, ...]) -> DeviceList:
    core = Folder("コア")
    prod = Folder("本番", children=[core], llm_profiles=model.LlmPermission(model.LIST_MODE, profile_ids))
    return DeviceList(
        roots=[prod],
        devices=[
            make_device("core1", ("本番", "コア"), host="192.0.2.11", hostname="core-sw01.example.local"),
            make_device("web02", ("本番",), host="192.0.2.22", hostname="web02"),
        ],
    )


@pytest.fixture
def two(tmp_path):
    made: list[FakeDevice] = []

    def make(brain: Brain) -> TwoDeviceRig:
        rig = make_rig(tmp_path, brain=brain)
        from tests.protected_support import World  # noqa: F401

        # 機器の一覧を2台にして書き直す（make_rig が作った World の設定を使う）
        devices_file = rig.root / "devices.json"
        from commandpilot.safety.protected.guard import ProtectedPaths
        from commandpilot.settings.config import Config
        from tests.protected_support import World as W

        world = W(tmp_path)
        world.settings_dir = rig.root
        world.config_file = rig.root / "config.toml"
        world.devices_file = devices_file
        world.audit_file = rig.root / "data" / "audit" / "audit.jsonl"
        world.paths = ProtectedPaths(world.config_file, world.devices_file, world.audit_file)
        world.write_devices(devices_with_web02(("default",)))
        world.confirm_everything()
        second = FakeDevice(prompt=WEB_PROMPT, kind="ssh")
        second.script("hostname", output="web02\r\n")
        second.script("uname -a", output="Linux web02 6.1.0\r\n")
        second.gate_link.screen_state()
        made.append(second)
        made.append(rig.device)
        return TwoDeviceRig(rig, second)

    yield make
    for device in made:
        device.close()


def ssh_like(device: FakeDevice) -> list[str]:
    return [line for line in device.link.lines if line.startswith(("ssh", "telnet"))]


def test_route_a_opens_the_second_device_with_the_5_second_wait_and_sends_nothing_to_the_first(two):
    brain = Brain(plans=[plan("ssh web02"), plan("hostname"), leave_plan(), sufficient(1, 2)])
    rig = two(brain)
    code, out, err = rig.run(investigate())
    assert code == 0, err
    second_calls = [call for call in rig.calls if call["device"] == "web02"]
    assert len(second_calls) == 1 and second_calls[0]["connect_timeout"] == 5.0  # 自動で試すときだけ5秒
    assert "connect_timeout" not in rig.calls[0]  # 最初の接続は今までの待ち
    assert ssh_like(rig.rig.device) == []  # 最初の機器には ssh が届いていない
    assert "hostname" in [line.split(" ;")[0] for line in rig.second.link.lines]
    # パスワードを聞く関数は、最初の接続と同じもの
    assert rig.calls[0]["ask_secret"] is None and second_calls[0]["ask_secret"] is None
    assert second_calls[0]["known_hosts"] == rig.calls[0]["known_hosts"] and second_calls[0]["book"] is rig.calls[0]["book"]


def test_the_opened_connections_are_closed_together_at_the_end(two):
    brain = Brain(plans=[plan("ssh web02"), plan("hostname"), leave_plan(), sufficient(1, 2)])
    rig = two(brain)
    code, _out, err = rig.run(investigate())
    assert code == 0, err
    assert [opened.closed for opened in rig.opened["web02"]] == [1]  # 戻った後も閉じず、終わりに閉じる
    assert [opened.closed for opened in rig.opened["core1"]] == [1]


def test_an_unknown_host_key_stops_and_points_to_hostkeys_accept(two):
    brain = Brain(plans=[plan("ssh web02"), plan("df -h"), sufficient(1, 2)])
    rig = two(brain)
    rig.fail = OpenDeviceError(
        KIND_HOST_KEY, "web02：ホスト鍵が記録にありません。何も送っていません。人が指紋を確かめて、commandpilot-cli hostkeys accept web02 を実行してから、もう一度やり直してください",
        EXIT_REJECTED, reach=make_reach(HOST_KEY_UNKNOWN),
    )
    code, out, err = rig.run(investigate())
    assert code == 3
    assert "hostkeys accept web02" in out + err
    assert ssh_like(rig.rig.device) == []  # 乗り込みの経路 B へは進まない
    assert len([call for call in rig.calls if call["device"] == "web02"]) == 1


def test_an_unreachable_failure_goes_to_route_b_with_the_reason_in_the_work_record(two):
    brain = Brain(plans=[plan("ssh web02"), sufficient(1, 2)])
    rig = two(brain)
    rig.fail = OpenDeviceError("failed", "web02 につなげませんでした：つなぐ時間切れ", 1, reach=make_reach(TIMEOUT))
    rig.rig.device.script("ssh -l admin 192.0.2.22", output="Permission denied (publickey).\r\n")  # 経路 B の ssh はすぐ元に戻る（理由の確認だけが目的）
    code, _out, err = rig.run(investigate())
    rows = rig.rig.task_rows()
    routes = [row for row in rows if row["type"] == "hop_route"]
    assert routes and routes[0]["route"] == "in_session" and routes[0]["route_failure"] == "timeout"
    assert ssh_like(rig.rig.device) and ssh_like(rig.rig.device)[0].startswith("ssh")  # 経路 B：今の機器から乗り込む
    assert code == 3  # 経路 B では乗り込めなかった（人の判断が要る）


def test_the_same_destination_is_reused_in_the_same_work(two):
    brain = Brain(plans=[plan("ssh web02"), plan("hostname"), leave_plan(), plan("telnet web02"), plan("uname -a"), leave_plan(), sufficient(1, 2)])
    rig = two(brain)
    code, _out, err = rig.run(investigate())
    assert code == 0, err
    assert len([call for call in rig.calls if call["device"] == "web02"]) == 1  # 2回目は開き直さず、使い回す
    rows = rig.rig.task_rows()
    routes = [row for row in rows if row["type"] == "hop_route"]
    assert [row["reused"] for row in routes] == [False, True]
    assert [opened.closed for opened in rig.opened["web02"]] == [1]


def test_pilot_call_style_calls_have_no_opening(two):
    """乗り込みの道具を渡さない呼び出し（pilot-call など）は、経路 A を使わない：build_hop_support を渡さなければ道を選ぶ部品が作られない。"""
    from commandpilot.flows.hop_support import HopSupport

    support = HopSupport(rules_for=lambda d: None, login_for=lambda d: None, username_for=lambda d: None)
    assert support.find_open is None and support.open_new is None
