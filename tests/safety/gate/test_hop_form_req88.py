"""REQ-88：乗り込みの行き先が名前で当たったとき、送る文のホストを、機器一覧に登録のホストに置き換える（hop_form.py）。値はすべて架空。

AI は一覧の名前（``ssh Ubuntu``）で書く。機器が名前を引けない場合があるので、送る文は登録のホスト（IP アドレス）にする。
"""

from __future__ import annotations

import pytest

from commandpilot.safety.gate import hop_form, reasons
from commandpilot.safety.gate.hop_form import HopPlan, HopRefusal, parse_hop, plan_hop
from commandpilot.settings.devices.model import DeviceList
from tests.safety.gate.support import make_device

LINUX, CISCO = "linux", "cisco-ios"


def book(**kw) -> DeviceList:
    return DeviceList(
        roots=[],
        devices=[
            make_device("C1000", ("本番",), host="192.0.2.11", username="ops"),
            make_device("Ubuntu", ("本番",), host="192.0.2.20", username="ubuntu", **kw),
            make_device("Si-R", ("本番",), host="192.0.2.50", username=None, kind="telnet", port=23),
            make_device("same", ("本番",), host="same", username=None),  # 名前とホストが同じ
            make_device("Console1", ("本番",), host="/dev/ttyUSB9", kind="serial", port=9600),
            make_device("nohost", ("本番",), host="", username=None),
            make_device("oddhost", ("本番",), host="bad;host", username=None),
            make_device("dashhost", ("本番",), host="-oProxy", username=None),
            make_device("Alias", ("本番",), host="192.0.2.60", username=None),
            make_device("192.0.2.60b", ("本番",), host="192.0.2.61", username=None),
        ],
    )


def plan(command: str, *, os_kind: str = LINUX, devices: DeviceList | None = None, **kw) -> HopPlan | HopRefusal | None:
    found = devices if devices is not None else book(**kw)
    return plan_hop(
        command, os_kind=os_kind, source=found.find_device("C1000"), source_name="C1000", devices=found.devices,
        username_of=lambda device: device.username,
    )


def planned(command: str, **kw) -> HopPlan:
    result = plan(command, **kw)
    assert isinstance(result, HopPlan), result
    return result


# ---- 名前で当たる形：ホストの部分だけが登録のホストになる ----


@pytest.mark.parametrize(
    ("command", "text"),
    [
        ("ssh Ubuntu", "ssh -l ubuntu 192.0.2.20"),
        ("ssh -l ubuntu Ubuntu", "ssh -l ubuntu 192.0.2.20"),
        ("ssh ubuntu@Ubuntu", "ssh ubuntu@192.0.2.20"),
        ("ssh -l other Ubuntu", "ssh -l other 192.0.2.20"),
        ("ssh other@Ubuntu", "ssh other@192.0.2.20"),
        ("ssh Ubuntu -l other", "ssh 192.0.2.20 -l other"),
        ("ssh -p 2222 Ubuntu", "ssh -l ubuntu -p 2222 192.0.2.20"),
        ("ssh Ubuntu -p 2222", "ssh -l ubuntu 192.0.2.20 -p 2222"),
        ("ssh UBUNTU", "ssh -l ubuntu 192.0.2.20"),
        ("telnet Si-R 23", "telnet 192.0.2.50 23"),
        ("telnet Si-R", "telnet 192.0.2.50"),
        ("ip vrf exec Ubuntu ssh Ubuntu", "ip vrf exec Ubuntu ssh -l ubuntu 192.0.2.20"),  # VRF の名前が機器の名前と同じでも、置き換わるのはホストだけ
        ("ip vrf exec MGMT ssh -l ubuntu Ubuntu", "ip vrf exec MGMT ssh -l ubuntu 192.0.2.20"),
        ("ip vrf exec MGMT ssh ubuntu@Ubuntu", "ip vrf exec MGMT ssh ubuntu@192.0.2.20"),
    ],
)
def test_a_name_is_replaced_by_the_registered_host_in_the_sent_text(command, text):
    result = planned(command)
    assert result.text == text
    assert result.original == command
    assert result.dest in ("Ubuntu", "Si-R")
    assert result.host_replaced is not None and result.host_replaced[1] in result.text.split() + [word.split("@")[-1] for word in result.text.split()]


def test_the_replacement_is_recorded_as_the_written_name_and_the_registered_host():
    assert planned("ssh Ubuntu").host_replaced == ("Ubuntu", "192.0.2.20")
    assert planned("ssh ubuntu@Ubuntu").host_replaced == ("Ubuntu", "192.0.2.20")
    assert planned("ssh UBUNTU").host_replaced == ("UBUNTU", "192.0.2.20")  # 書かれたまま残す
    assert planned("telnet Si-R 23").host_replaced == ("Si-R", "192.0.2.50")


def test_cisco_ssh_and_telnet_are_replaced_too():
    result = planned("ssh -l ubuntu Ubuntu", os_kind=CISCO)
    assert result.text == "ssh -l ubuntu 192.0.2.20" and result.host_replaced == ("Ubuntu", "192.0.2.20")
    result = planned("telnet Si-R 23 /vrf MGMT", os_kind=CISCO)
    assert result.text == "telnet 192.0.2.50 23 /vrf MGMT"


def test_the_replaced_text_is_a_hop_form_to_the_same_device_user_and_port():
    for command, os_kind in (("ssh -l ubuntu -p 2222 Ubuntu", LINUX), ("ssh ubuntu@Ubuntu", LINUX), ("telnet Si-R 23", LINUX), ("ssh -l ubuntu Ubuntu", CISCO)):
        result = planned(command, os_kind=os_kind)
        before, again = parse_hop(command, os_kind), parse_hop(result.text, os_kind)
        assert before is not None and again is not None
        assert (again.kind, again.port) == (before.kind, before.port)
        assert again.host == result.host_replaced[1]
        assert [device.name for device in hop_form.match_devices(again.host, book().devices)] == [result.dest]


# ---- ユーザー・ポート・登録のオプションは今までどおり足される ----


def test_the_registered_user_and_options_are_added_as_before_after_the_replacement():
    result = planned("ssh Ubuntu", hop_vrf="MGMT", hop_source="192.0.2.5")
    assert result.text in (
        "ip vrf exec MGMT ssh -b 192.0.2.5 -l ubuntu 192.0.2.20", "ip vrf exec MGMT ssh -l ubuntu -b 192.0.2.5 192.0.2.20",
    )
    assert result.user_added is True
    assert result.options_added == ((hop_form.OPTION_VRF, "MGMT"), (hop_form.OPTION_SOURCE, "192.0.2.5"))
    assert result.host_replaced == ("Ubuntu", "192.0.2.20") and result.original == "ssh Ubuntu"
    again = parse_hop(result.text, LINUX)
    assert again is not None and (again.vrf, again.source, again.user, again.host) == ("MGMT", "192.0.2.5", "ubuntu", "192.0.2.20")


def test_a_cisco_telnet_by_name_gets_the_registered_vrf_and_source_after_the_replacement():
    result = planned("telnet Si-R 23", os_kind=CISCO, devices=_si_r_with_options())
    assert result.text == "telnet 192.0.2.50 23 /vrf MGMT /source-interface Loopback0"
    assert result.host_replaced == ("Si-R", "192.0.2.50")


def _si_r_with_options() -> DeviceList:
    return DeviceList(
        roots=[],
        devices=[
            make_device("C1000", ("本番",), host="192.0.2.11"),
            make_device("Si-R", ("本番",), host="192.0.2.50", username=None, kind="telnet", port=23, hop_vrf="MGMT", hop_source="Loopback0"),
        ],
    )


def test_the_user_the_ai_wrote_is_kept_and_no_user_is_marked_added():
    result = planned("ssh -l other Ubuntu")
    assert result.user_added is False and parse_hop(result.text, LINUX).user == "other"


# ---- 置き換えない場合 ----


def test_a_host_that_matches_by_host_is_not_changed():
    result = planned("ssh 192.0.2.20")
    assert result.text == "ssh -l ubuntu 192.0.2.20" and result.host_replaced is None
    result = planned("telnet 192.0.2.50 23")
    assert result.text == "telnet 192.0.2.50 23" and result.host_replaced is None
    assert planned("ssh -l ubuntu 192.0.2.20").text == "ssh -l ubuntu 192.0.2.20"


def test_the_host_match_ignores_upper_and_lower_case_and_changes_nothing():
    devices = DeviceList(roots=[], devices=[make_device("C1000", ("本番",), host="192.0.2.11"), make_device("web", ("本番",), host="Web.Example.Test", username=None)])
    result = planned("ssh web.example.test", devices=devices)
    assert result.text == "ssh web.example.test" and result.host_replaced is None


def test_a_device_whose_name_and_host_are_the_same_is_not_replaced():
    result = planned("ssh same")
    assert result.text == "ssh same" and result.host_replaced is None
    result = planned("ssh SAME")
    assert result.text == "ssh SAME" and result.host_replaced is None


# ---- 使える登録のホストが無い機器は、名前で当たっても送らない ----


@pytest.mark.parametrize("name", ["Console1", "nohost", "oddhost", "dashhost"])
def test_a_device_without_a_usable_registered_host_is_refused_by_name(name):
    for command in (f"ssh {name}", f"telnet {name}", f"ssh -l ops {name}"):
        result = plan(command)
        assert isinstance(result, HopRefusal) and result.code == reasons.HOP_ADDRESS_UNUSABLE, command
        assert name in result.detail


def test_the_serial_device_is_not_matched_by_its_path_so_it_is_not_listed():
    result = plan("ssh ttyUSB9")
    assert isinstance(result, HopRefusal) and result.code == reasons.HOP_NOT_LISTED


def test_a_ssh_kind_device_with_a_ssh_host_that_has_a_bad_character_in_a_host_is_refused():
    # 登録のホストに、乗り込みの形のホストの文字（英数字 . - _ :）以外がある
    devices = DeviceList(
        roots=[],
        devices=[make_device("C1000", ("本番",), host="192.0.2.11"), make_device("Quoted", ("本番",), host="a b", username=None)],
    )
    result = plan("ssh Quoted", devices=devices)
    assert isinstance(result, HopRefusal) and result.code == reasons.HOP_ADDRESS_UNUSABLE


def test_a_replacement_that_does_not_match_the_original_destination_is_refused():
    # 機器 Alias の登録のホストは 192.0.2.60。ほかの機器の名前が 192.0.2.60 と同じなので、置き換えた文は2台に当たる
    devices = DeviceList(
        roots=[],
        devices=[
            make_device("C1000", ("本番",), host="192.0.2.11"),
            make_device("Alias", ("本番",), host="192.0.2.60", username=None),
            make_device("192.0.2.60", ("本番",), host="192.0.2.61", username=None),
        ],
    )
    result = plan("ssh Alias", devices=devices)
    assert isinstance(result, HopRefusal) and result.code == reasons.HOP_ADDRESS_UNUSABLE
    assert "置き換えた文が元の行き先と合いません" in result.detail
    # 名前で当たらず、ホストで当たる書き方は、今までどおり曖昧として止まる
    again = plan("ssh 192.0.2.60", devices=devices)
    assert isinstance(again, HopRefusal) and again.code == reasons.HOP_AMBIGUOUS


def test_two_devices_with_the_same_host_are_refused_when_the_name_picks_one():
    devices = DeviceList(
        roots=[],
        devices=[
            make_device("C1000", ("本番",), host="192.0.2.11"),
            make_device("a1", ("本番",), host="192.0.2.70", username=None),
            make_device("a2", ("本番",), host="192.0.2.70", username=None),
        ],
    )
    result = plan("ssh a1", devices=devices)
    assert isinstance(result, HopRefusal) and result.code == reasons.HOP_ADDRESS_UNUSABLE


def test_a_replacement_that_comes_back_different_is_refused_even_when_the_form_is_valid(monkeypatch):
    real = hop_form._replace_host
    monkeypatch.setattr(hop_form, "_replace_host", lambda text, parsed, host: real(text, parsed, "192.0.2.99"))
    result = plan("ssh Ubuntu")
    assert isinstance(result, HopRefusal) and result.code == reasons.HOP_ADDRESS_UNUSABLE


def test_a_replacement_that_changes_the_user_is_refused(monkeypatch):
    real = hop_form._replace_host
    monkeypatch.setattr(hop_form, "_replace_host", lambda text, parsed, host: real(text, parsed, host).replace("ubuntu@", "root@"))
    result = plan("ssh ubuntu@Ubuntu")
    assert isinstance(result, HopRefusal) and result.code == reasons.HOP_ADDRESS_UNUSABLE


def test_the_destination_stays_one_hop_and_self_is_still_refused():
    assert isinstance(plan("ssh C1000"), HopRefusal) and plan("ssh C1000").code == reasons.HOP_SELF
    assert plan("ssh nobody").code == reasons.HOP_NOT_LISTED


# ---- 見分けの結果の、ホストの語の位置 ----


@pytest.mark.parametrize(
    ("command", "index"),
    [
        ("ssh Ubuntu", 1), ("ssh -l ubuntu Ubuntu", 3), ("ssh ubuntu@Ubuntu", 1), ("ssh Ubuntu -p 22", 1), ("ssh -p 22 -l ubuntu Ubuntu", 5),
        ("telnet Si-R 23", 1), ("ip vrf exec MGMT ssh Ubuntu", 5), ("ip vrf exec ssh ssh -l ubuntu Ubuntu", 7),
    ],
)
def test_the_parsed_hop_knows_the_position_of_the_host_word(command, index):
    parsed = parse_hop(command, LINUX)
    assert parsed is not None and parsed.host_index == index
    assert parsed.tokens[index].split("@")[-1] == parsed.host


def test_the_cisco_forms_know_the_position_too():
    assert parse_hop("ssh -v 2 -l ubuntu -vrf MGMT Ubuntu", CISCO).host_index == 7
    assert parse_hop("telnet Si-R 23 /vrf MGMT", CISCO).host_index == 1


def test_the_new_reason_has_a_screen_text_with_the_next_steps():
    reason = reasons.REASONS[reasons.HOP_ADDRESS_UNUSABLE]
    assert reason.code == "hop_address_unusable"
    assert "登録のアドレス" in reason.title and "何も送信していません" in reason.explanation
    assert reason.next_actions == reasons.REASONS[reasons.HOP_SELF].next_actions
