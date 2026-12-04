"""REQ-67（ADR-0036 決定5）：乗り込みのコマンドに付けられるオプション（VRF・送り元）と、機器一覧の登録から組み立て直す決まり。
値はすべて架空（アドレスは 192.0.2.0/24）。計算だけの部品とゲートの出力で確かめる。"""

from __future__ import annotations

import pytest

from commandpilot.safety.classify import load_rules
from commandpilot.safety.gate import hop_form, port, record
from commandpilot.safety.gate.hop_form import HopPlan, HopRefusal, OptionSkip, parse_hop, plan_hop
from commandpilot.safety.gate.result import GateStatus
from commandpilot.settings.config import ApprovalStage
from commandpilot.settings.devices.model import DeviceList
from tests.safety.gate.support import make_device
from tests.safety.gate.test_hop_gate import evaluate, hop_gate

LINUX, CISCO = "linux", "cisco-ios"


# ---- 認める形 ----


@pytest.mark.parametrize(
    ("command", "host", "user", "port_number", "vrf", "source"),
    [
        ("ssh -v 2 web01", "web01", None, None, None, None),
        ("ssh -v 2 -l admin -vrf MGMT -p 2222 web01", "web01", "admin", 2222, "MGMT", None),
        ("ssh -l admin -vrf MGMT web01", "web01", "admin", None, "MGMT", None),
        ("ssh web01 -vrf MGMT", "web01", None, None, "MGMT", None),  # 置き場所はホストの後ろでもよい
        ("ssh -vrf mgmt.1_a-b web01", "web01", None, None, "mgmt.1_a-b", None),
        ("telnet web01 /vrf MGMT", "web01", None, None, "MGMT", None),
        ("telnet web01 2323 /vrf MGMT", "web01", None, 2323, "MGMT", None),
        ("telnet web01 /source-interface Loopback0", "web01", None, None, None, "Loopback0"),
        ("telnet web01 /vrf MGMT /source-interface Gi0/1", "web01", None, None, "MGMT", "Gi0/1"),
        ("telnet web01 23 /source-interface Gi0/1.10 /vrf MGMT", "web01", None, 23, "MGMT", "Gi0/1.10"),  # 2つの順は問わない
    ],
)
def test_cisco_options_that_count_as_a_hop(command, host, user, port_number, vrf, source):
    parsed = parse_hop(command, CISCO)
    assert parsed is not None
    assert (parsed.host, parsed.user, parsed.port, parsed.vrf, parsed.source) == (host, user, port_number, vrf, source)


@pytest.mark.parametrize(
    ("command", "host", "user", "port_number", "vrf", "source"),
    [
        ("ip vrf exec MGMT ssh web01", "web01", None, None, "MGMT", None),
        ("ip vrf exec MGMT ssh -l admin -p 2222 web01", "web01", "admin", 2222, "MGMT", None),
        ("ip vrf exec MGMT ssh admin@web01", "web01", "admin", None, "MGMT", None),
        ("ssh -b 192.0.2.5 web01", "web01", None, None, None, "192.0.2.5"),
        ("ssh web01 -b 192.0.2.5", "web01", None, None, None, "192.0.2.5"),
        ("ssh -b 2001:db8::5 web01", "web01", None, None, None, "2001:db8::5"),
        ("ip vrf exec MGMT ssh -l admin -p 22 -b 192.0.2.5 web01", "web01", "admin", 22, "MGMT", "192.0.2.5"),
    ],
)
def test_linux_options_that_count_as_a_hop(command, host, user, port_number, vrf, source):
    parsed = parse_hop(command, LINUX)
    assert parsed is not None
    assert (parsed.host, parsed.user, parsed.port, parsed.vrf, parsed.source) == (host, user, port_number, vrf, source)


# ---- 認めない形（今までどおり、乗り込みとして扱わない） ----


@pytest.mark.parametrize(
    "command",
    [
        "ssh -L 8080:localhost:80 web01",
        "ssh -R 8080:localhost:80 web01",
        "ssh -D 1080 web01",
        "ssh -o StrictHostKeyChecking=no web01",
        "ssh -o ProxyCommand=x web01",
        "ssh -J jump web01",
        "ssh -W web02:22 web01",
        "ssh -vrf MGMT -L 1:x:2 web01",
        "ssh web01 uptime",  # 後ろのコマンド
        "ssh -vrf MGMT web01 uptime",
        "ip vrf exec MGMT ssh web01 uptime",
        "ip vrf exec MGMT telnet web01",  # ip vrf exec の後ろが telnet の形
        "ip vrf exec MGMT telnet web01 23",
        "ip vrf exec MGMT ssh -o X=1 web01",
        "ip vrf exec MGMT ssh -L 1:x:2 web01",
        "ip vrf exec MGMT web01",
        "ip vrf exec ssh web01",
        "ip vrf exec MGMT ssh",
        "ip vrf exec -bad ssh web01",  # VRF の名前は - で始めない
        "ip vrf exec MGMT ip vrf exec OTHER ssh web01",  # 重ねられない
        "ip route show",
        "ip vrf show",
        "sudo ip vrf exec MGMT ssh web01",
        "/sbin/ip vrf exec MGMT ssh web01",  # パスで呼ぶ形
        "/usr/bin/ssh web01",
        "ssh -b web01 web02",  # -b の値はアドレスだけ
        "ssh -b eth0 web01",
        "ssh -b 192.0.2.256 web01",
        "ssh -b 192.0.2.5 -b 192.0.2.6 web01",  # 1回まで
        "ssh -b fe80::1%eth0 web01",
        "ssh -b",
        "ssh -b 192.0.2.5",
        "telnet web01 /vrf MGMT",  # Linux の telnet には付けられない（下で Cisco 側の形も確かめる）
    ],
)
def test_linux_forms_that_are_not_a_hop(command):
    assert parse_hop(command, LINUX) is None


@pytest.mark.parametrize(
    "command",
    [
        "ssh -L 8080:localhost:80 web01",
        "ssh -R 8080:localhost:80 web01",
        "ssh -D 1080 web01",
        "ssh -o StrictHostKeyChecking=no web01",
        "ssh -J jump web01",
        "ssh -W web02:22 web01",
        "ssh -v web01",  # -v の値は 2 だけ
        "ssh -v 1 web01",
        "ssh -v 3 web01",
        "ssh -v 2 -v 2 web01",
        "ssh -vrf MGMT -vrf OTHER web01",  # 1回まで
        "ssh -vrf web01",  # 値の後ろにホストが無い
        "ssh -vrf -bad web01",
        "ssh -vrf M;GMT web01",
        "ssh -b 192.0.2.5 web01",  # Cisco に -b は無い
        "ssh -vrf MGMT admin@web01",  # ユーザー@ は Cisco で認めない
        "ssh web01 uptime",
        "ip vrf exec MGMT ssh web01",  # Cisco に ip vrf exec は無い
        "telnet web01 /vrf",
        "telnet web01 /vrf MGMT /vrf OTHER",  # 重なり
        "telnet web01 /source-interface Gi0/1 /source-interface Gi0/2",
        "telnet web01 /vrf MGMT extra",
        "telnet web01 /vrf -bad",
        "telnet web01 /source-interface 192.0.2.5",  # インタフェース名は英字で始まる
        "telnet web01 /source-interface",
        "telnet web01 /unknown x",
        "telnet web01 /vrf MGMT 23",  # ポートは / の前
        "telnet /vrf MGMT web01",
        "telnet web01 /vrf MGMT/x",  # VRF の名前に / は使えない
        "telnet web01 /vrf MGMT /source-interface Gi0/1 /vrf MGMT",
    ],
)
def test_cisco_forms_that_are_not_a_hop(command):
    assert parse_hop(command, CISCO) is None


def test_the_slash_options_belong_to_cisco_telnet_only():
    assert parse_hop("telnet web01 /vrf MGMT", CISCO) is not None
    assert parse_hop("telnet web01 /vrf MGMT", LINUX) is None
    assert parse_hop("telnet web01 /source-interface Gi0/1", LINUX) is None
    assert parse_hop("ssh web01 /vrf MGMT", CISCO) is None
    assert parse_hop("ssh web01 /vrf MGMT", LINUX) is None


def test_is_hop_form_follows_the_same_forms():
    assert hop_form.is_hop_form("ip vrf exec MGMT ssh web01", LINUX) is True
    assert hop_form.is_hop_form("telnet web01 /vrf MGMT", CISCO) is True
    assert hop_form.is_hop_form("ssh -L 1:x:2 web01", LINUX) is False


@pytest.mark.parametrize("name", ["MGMT", "mgmt-1", "a.b_c", "0vrf"])
def test_vrf_names_that_are_valid(name):
    assert hop_form.valid_vrf(name)


@pytest.mark.parametrize("name", ["", None, "-x", "a b", "a;b", "a/b", "a$b", "日本語"])
def test_vrf_names_that_are_not_valid(name):
    assert not hop_form.valid_vrf(name)


def test_interface_names_and_addresses():
    assert hop_form.valid_interface("Gi0/1.10") and hop_form.valid_interface("Loopback0") and hop_form.valid_interface("Vlan-1")
    assert not hop_form.valid_interface("0/1") and not hop_form.valid_interface("Gi 0") and not hop_form.valid_interface("")
    assert hop_form.valid_source_address("192.0.2.5") and hop_form.valid_source_address("2001:db8::1")
    assert not hop_form.valid_source_address("eth0") and not hop_form.valid_source_address("192.0.2.5/24")
    assert not hop_form.valid_source_address("192.0.2.300") and not hop_form.valid_source_address("")


# ---- 登録のオプションから組み立て直す ----


def book(**kw) -> DeviceList:
    return DeviceList(
        roots=[],
        devices=[
            make_device("core1", ("本番",), host="192.0.2.11", username="ops"),
            make_device("web01", ("本番",), host="192.0.2.20", username="webadmin", **kw),
            make_device("nouser", ("本番",), host="192.0.2.21", username=None, **kw),
        ],
    )


def plan(command: str, *, os_kind: str = LINUX, **kw) -> HopPlan | HopRefusal | None:
    devices = book(**kw)
    return plan_hop(
        command, os_kind=os_kind, source=devices.find_device("core1"), source_name="core1", devices=devices.devices,
        username_of=lambda device: device.username,
    )


def planned(command: str, *, os_kind: str = LINUX, **kw) -> HopPlan:
    result = plan(command, os_kind=os_kind, **kw)
    assert isinstance(result, HopPlan), result
    return result


def test_without_registered_options_nothing_is_added():
    result = planned("ssh nouser")
    assert result.text == "ssh 192.0.2.21" and result.options_added == () and result.options_skipped == ()


def test_cisco_ssh_gets_the_vrf_after_ssh_and_the_user():
    result = planned("ssh web01", os_kind=CISCO, hop_vrf="MGMT")
    assert result.text == "ssh -vrf MGMT -l webadmin 192.0.2.20" or result.text == "ssh -l webadmin -vrf MGMT 192.0.2.20"
    again = parse_hop(result.text, CISCO)
    assert again is not None and again.vrf == "MGMT" and again.user == "webadmin" and again.host == "192.0.2.20"
    assert result.options_added == ((hop_form.OPTION_VRF, "MGMT"),) and result.user_added is True
    assert result.original == "ssh web01"


def test_cisco_telnet_gets_vrf_and_source_interface_at_the_end():
    result = planned("telnet web01 2323", os_kind=CISCO, hop_vrf="MGMT", hop_source="Loopback0")
    assert result.text == "telnet 192.0.2.20 2323 /vrf MGMT /source-interface Loopback0"
    assert result.options_added == ((hop_form.OPTION_VRF, "MGMT"), (hop_form.OPTION_SOURCE, "Loopback0"))
    assert result.options_skipped == ()


def test_linux_ssh_gets_ip_vrf_exec_in_front_and_dash_b_after_ssh():
    result = planned("ssh web01", hop_vrf="MGMT", hop_source="192.0.2.5")
    assert result.text == "ip vrf exec MGMT ssh -b 192.0.2.5 -l webadmin 192.0.2.20" or result.text == "ip vrf exec MGMT ssh -l webadmin -b 192.0.2.5 192.0.2.20"
    again = parse_hop(result.text, LINUX)
    assert again is not None and (again.vrf, again.source, again.user, again.host) == ("MGMT", "192.0.2.5", "webadmin", "192.0.2.20")
    assert result.options_added == ((hop_form.OPTION_VRF, "MGMT"), (hop_form.OPTION_SOURCE, "192.0.2.5"))


def test_the_user_comes_first_then_the_options_and_a_port_is_kept():
    result = planned("ssh -p 2222 nouser", hop_vrf="MGMT")
    assert result.text == "ip vrf exec MGMT ssh -p 2222 192.0.2.21"
    assert parse_hop(result.text, LINUX).port == 2222


def test_a_vrf_named_ssh_does_not_confuse_where_the_user_and_dash_b_go():
    result = planned("ssh web01", hop_vrf="ssh", hop_source="192.0.2.5")
    assert result.text == "ip vrf exec ssh ssh -b 192.0.2.5 -l webadmin 192.0.2.20" or result.text == "ip vrf exec ssh ssh -l webadmin -b 192.0.2.5 192.0.2.20"
    again = parse_hop(result.text, LINUX)
    assert again is not None and (again.vrf, again.source, again.user, again.host) == ("ssh", "192.0.2.5", "webadmin", "192.0.2.20")
    assert result.options_added == ((hop_form.OPTION_VRF, "ssh"), (hop_form.OPTION_SOURCE, "192.0.2.5"))  # 乗り込みは止まらない


def test_options_that_do_not_come_back_as_expected_are_refused_with_the_option_reason_not_the_user_reason(monkeypatch):
    from commandpilot.safety.gate import reasons

    monkeypatch.setattr(hop_form, "_options_as_expected", lambda *args: False)
    result = plan("ssh web01", hop_vrf="MGMT")
    assert isinstance(result, HopRefusal) and result.code == reasons.HOP_OPTION_UNUSABLE
    assert reasons.REASONS[reasons.HOP_OPTION_UNUSABLE].title != reasons.REASONS[reasons.HOP_USER_UNUSABLE].title
    assert "ユーザー名" not in reasons.REASONS[reasons.HOP_OPTION_UNUSABLE].title


def test_options_the_ai_wrote_are_kept_and_only_missing_ones_are_added():
    result = planned("ssh -vrf OTHER web01", os_kind=CISCO, hop_vrf="MGMT")
    assert "-vrf OTHER" in result.text and "MGMT" not in result.text
    assert result.options_added == () and result.options_skipped == ()

    result = planned("ip vrf exec OTHER ssh web01", hop_vrf="MGMT", hop_source="192.0.2.5")
    assert "ip vrf exec OTHER ssh" in result.text and "MGMT" not in result.text
    assert result.options_added == ((hop_form.OPTION_SOURCE, "192.0.2.5"),)  # 付け忘れの送り元だけ足す

    result = planned("ssh -b 192.0.2.99 web01", hop_vrf="MGMT", hop_source="192.0.2.5")
    assert "-b 192.0.2.99" in result.text and "192.0.2.5" not in result.text
    assert result.options_added == ((hop_form.OPTION_VRF, "MGMT"),)

    result = planned("telnet web01 /vrf OTHER", os_kind=CISCO, hop_vrf="MGMT", hop_source="Gi0/1")
    assert result.text == "telnet 192.0.2.20 /vrf OTHER /source-interface Gi0/1"


def test_a_value_that_does_not_fit_the_form_is_skipped_with_a_reason_but_the_hop_goes_on():
    # Cisco の ssh には送り元の形が無い
    result = planned("ssh nouser", os_kind=CISCO, hop_vrf="MGMT", hop_source="Loopback0")
    assert result.text == "ssh -vrf MGMT 192.0.2.21"
    assert [skip.option for skip in result.options_skipped] == [hop_form.OPTION_SOURCE]
    assert "Cisco IOS の ssh" in result.options_skipped[0].reason and result.options_skipped[0].value == "Loopback0"
    # Linux の telnet には VRF も送り元も付けられない
    result = planned("telnet nouser", hop_vrf="MGMT", hop_source="192.0.2.5")
    assert result.text == "telnet 192.0.2.21" and result.options_added == ()
    assert [skip.option for skip in result.options_skipped] == [hop_form.OPTION_VRF, hop_form.OPTION_SOURCE]
    # Linux の ssh の送り元は IP アドレスだけ
    result = planned("ssh nouser", hop_source="eth0", hop_vrf="MGMT")
    assert result.text == "ip vrf exec MGMT ssh 192.0.2.21"
    assert result.options_skipped == (OptionSkip(hop_form.OPTION_SOURCE, "eth0", "Linux の ssh の送り元（-b）は IP アドレスだけです"),)
    # Cisco の telnet の送り元はインタフェース名だけ
    result = planned("telnet nouser", os_kind=CISCO, hop_source="192.0.2.5")
    assert result.text == "telnet 192.0.2.21" and result.options_skipped[0].option == hop_form.OPTION_SOURCE
    # VRF の名前の形が合わない
    result = planned("ssh nouser", hop_vrf="a;b")
    assert result.text == "ssh 192.0.2.21" and result.options_skipped[0].option == hop_form.OPTION_VRF


@pytest.mark.parametrize("vrf", ["a;b", "$(id)", "-x", "a/b", "a|b"])
def test_a_registered_vrf_with_unsafe_characters_is_never_put_into_the_text(vrf):
    for os_kind, command in ((LINUX, "ssh nouser"), (CISCO, "ssh nouser"), (CISCO, "telnet nouser"), (LINUX, "telnet nouser")):
        result = planned(command, os_kind=os_kind, hop_vrf=vrf)
        assert result.text == command.replace("nouser", "192.0.2.21") and result.options_skipped  # 付けないのは VRF だけ。名前は登録のホストに置き換わる（REQ-88）


def test_the_added_text_is_again_a_hop_form_to_the_same_device_and_user():
    for os_kind, command in ((LINUX, "ssh web01"), (CISCO, "ssh web01"), (CISCO, "telnet web01 2323"), (LINUX, "ssh -p 2222 web01")):
        result = planned(command, os_kind=os_kind, hop_vrf="MGMT", hop_source="192.0.2.5" if os_kind == LINUX else "Gi0/1")
        again = parse_hop(result.text, os_kind)
        assert again is not None and again.host == "192.0.2.20"
        assert [d.name for d in hop_form.match_devices(again.host, book().devices)] == ["web01"]
        assert again.port == parse_hop(command, os_kind).port


# ---- ゲートの出力：足した後の文が分類・照合値・承認の画面・記録・送る文で同じ ----


def test_the_gate_uses_the_text_with_the_registered_options_everywhere():
    devices = _gate_devices(hop_vrf="MGMT", hop_source="192.0.2.5")
    gate, human = hop_gate(devices=devices)
    result = evaluate(gate, "ssh web01")
    question = human.of_type(port.ApprovalQuestion)[0]
    expected = "ip vrf exec MGMT ssh -b 192.0.2.5 -l admin 192.0.2.20"
    texts = {expected, "ip vrf exec MGMT ssh -l admin -b 192.0.2.5 192.0.2.20"}
    assert result.hop is not None and result.hop.text in texts
    text = result.hop.text
    assert question.commands == (text,) and question.send_texts == (text,)
    assert result.send[0].text == text and result.lines[0].command == text  # 送る文・分類に渡る文
    assert question.hop.ai_proposal == "ssh web01"
    # AI が最初から同じ文を書いたときと照合値が同じ（照合値は足した後の文のもの）
    gate2, human2 = hop_gate(devices=_gate_devices())
    evaluate(gate2, text)
    assert human2.of_type(port.ApprovalQuestion)[0].binding_hash == question.binding_hash
    assert result.hop.options_added and not result.hop.options_skipped
    data = result.to_dict()["hop"]
    assert data["text"] == text and [item["option"] for item in data["options_added"]] == ["vrf", "source"]


def test_a_cisco_source_gets_the_cisco_form_not_the_linux_one():
    devices = _gate_devices(hop_vrf="MGMT", hop_source="Loopback0")
    gate, human = hop_gate(devices=devices, rules=load_rules("cisco-ios"))
    result = evaluate(gate, "telnet web01")
    assert result.hop.text == "telnet 192.0.2.20 /vrf MGMT /source-interface Loopback0"
    assert human.of_type(port.ApprovalQuestion)[0].commands == (result.hop.text,)
    assert result.send[0].text == result.hop.text


def test_the_skipped_items_are_in_the_result_and_the_hop_still_goes_on():
    devices = _gate_devices(hop_source="Loopback0")  # Linux の ssh に送り元のインタフェース名は付けられない
    gate, human = hop_gate(devices=devices)
    result = evaluate(gate, "ssh web01")
    assert result.status is not GateStatus.REFUSED
    assert result.hop.text == "ssh -l admin 192.0.2.20"
    assert [skip.option for skip in result.hop.options_skipped] == ["source"]
    assert result.to_dict()["hop"]["options_skipped"][0]["value"] == "Loopback0"
    assert human.approvals_asked == 1


def test_the_proposed_record_carries_the_added_and_skipped_options(tmp_path):
    from tests.safety.gate.fake_device import FakeDevice
    from tests.safety.gate.run_support import make_run_gate
    from tests.safety.gate.support import step
    from tests.safety.gate.test_hop_gate import scope

    device = FakeDevice(prompt="core-sw01# ", kind="telnet")
    world = make_run_gate(device, tmp_path, hop=scope(), devices=_gate_devices(hop_vrf="MGMT", hop_source="eth0"))
    device.script("ip vrf exec MGMT ssh -l admin 192.0.2.20", output="x", marker=False, prompt="")
    try:
        world.run(step("ssh web01", "core1"))
        proposed = world.record.of(record.PROPOSED)[0]
        assert proposed["commands"] == ["ip vrf exec MGMT ssh -l admin 192.0.2.20"] and proposed["ai_proposal"] == "ssh web01"
        assert proposed["options_added"] == [{"option": "vrf", "value": "MGMT"}]
        assert proposed["options_skipped"][0]["option"] == "source" and proposed["options_skipped"][0]["value"] == "eth0"
        assert device.link.lines == ["ip vrf exec MGMT ssh -l admin 192.0.2.20"]
    finally:
        device.close()


def test_a_form_the_ai_wrote_outside_the_list_is_still_not_a_hop_even_with_registered_options():
    gate, _human = hop_gate(devices=_gate_devices(hop_vrf="MGMT"))
    for command in ("ssh -L 1:x:2 web01", "ssh -o X=1 web01", "ssh -J core1 web01", "ip vrf exec MGMT telnet web01"):
        assert evaluate(gate, command).hop is None, command


@pytest.mark.parametrize(
    ("platform", "command"),
    [
        ("linux", "ip vrf exec MGMT ssh web01"),
        ("linux", "ssh -b 192.0.2.5 web01"),
        ("cisco-ios", "telnet web01 /vrf MGMT"),
        ("cisco-ios", "ssh -vrf MGMT web01"),
    ],
)
def test_the_second_hop_gate_stops_the_new_forms_too(platform, command):
    from commandpilot.safety.classify import Category
    from tests.safety.gate.support import screen, step

    class Judge:
        def judge(self, command, os_kind):
            raise AssertionError("乗り込みの形は判定役に回さない")

    gate, _human = hop_gate(stage=ApprovalStage.AUTO, rules=load_rules(platform), read_judge=Judge(), destination=True)
    result = gate.evaluate(step(command, "core1"), screen("core-sw01#"))
    line = result.lines[0]
    assert result.hop is None
    assert line.category in (Category.UNKNOWN, Category.DANGER)
    assert line.judge_eligible is False and line.standing is None
    assert any(reason.section == "乗り込みは1段だけです" for reason in line.reasons)
    assert result.approval.required is True


def _gate_devices(**kw) -> DeviceList:
    from tests.safety.gate.support import sample_devices

    devices = sample_devices()
    devices.devices = [
        make_device(d.name, d.folder, host=d.host, hostname=d.hostname, **(kw if d.name == "web01" else {})) if d.name == "web01" else d
        for d in devices.devices
    ]
    return devices

