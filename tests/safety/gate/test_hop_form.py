"""REQ-65：乗り込みのコマンドを見分ける（hop_form.py）。計算だけの部品なので、端末も画面も要らない。値はすべて架空（アドレスは 192.0.2.0/24）。"""

from __future__ import annotations

import pytest

from commandpilot.safety.gate import hop_form, reasons
from commandpilot.safety.gate.hop_form import HopPlan, HopRefusal, parse_hop, plan_hop
from commandpilot.settings.devices.model import DeviceList
from tests.safety.gate.support import make_device

LINUX, CISCO = "linux", "cisco-ios"


# ---- 認める形 ----


@pytest.mark.parametrize(
    ("command", "kind", "host", "user", "port"),
    [
        ("ssh web01", "ssh", "web01", None, None),
        ("ssh 192.0.2.20", "ssh", "192.0.2.20", None, None),
        ("ssh admin@web01", "ssh", "web01", "admin", None),
        ("ssh -l admin web01", "ssh", "web01", "admin", None),
        ("ssh web01 -l admin", "ssh", "web01", "admin", None),  # オプションはホストの後ろでもよい（依頼書と ADR-0035 の両方の並び）
        ("ssh -p 2222 web01", "ssh", "web01", None, 2222),
        ("ssh web01 -p 2222", "ssh", "web01", None, 2222),
        ("ssh -l admin -p 2222 web01", "ssh", "web01", "admin", 2222),
        ("ssh -p 2222 admin@web01", "ssh", "web01", "admin", 2222),
        ("ssh -p 2222 -l admin web01", "ssh", "web01", "admin", 2222),
        ("ssh  -l   admin   web01 ", "ssh", "web01", "admin", None),  # 空白の数は問わない
        ("ssh fe80::1", "ssh", "fe80::1", None, None),  # IPv6 のためのコロン
        ("telnet web01", "telnet", "web01", None, None),
        ("telnet web01 2323", "telnet", "web01", None, 2323),
        ("telnet 192.0.2.20", "telnet", "192.0.2.20", None, None),
    ],
)
def test_linux_forms_that_count_as_a_hop(command, kind, host, user, port):
    parsed = parse_hop(command, LINUX)
    assert parsed is not None
    assert (parsed.kind, parsed.host, parsed.user, parsed.port) == (kind, host, user, port)


@pytest.mark.parametrize(
    ("command", "host", "user", "port"),
    [
        ("ssh web01", "web01", None, None),
        ("ssh -l admin web01", "web01", "admin", None),
        ("ssh -l admin -p 2222 web01", "web01", "admin", 2222),
        ("ssh -p 2222 web01", "web01", None, 2222),
        ("telnet web01", "web01", None, None),
        ("telnet web01 2323", "web01", None, 2323),
    ],
)
def test_cisco_forms_that_count_as_a_hop(command, host, user, port):
    parsed = parse_hop(command, CISCO)
    assert parsed is not None
    assert (parsed.host, parsed.user, parsed.port) == (host, user, port)


# ---- 認めない形（今までどおりの扱い） ----


@pytest.mark.parametrize(
    "command",
    [
        "",
        "   ",
        "ssh",
        "telnet",
        "ssh -o StrictHostKeyChecking=no web01",  # ほかのオプション
        "ssh -J jump web01",
        "ssh -L 8080:localhost:80 web01",
        "ssh -i key web01",
        "ssh -v web01",
        "ssh -lroot web01",  # 続け書き
        "ssh -p22 web01",
        "ssh -l admin -l other web01",  # -l は1回まで
        "ssh -p 22 -p 23 web01",  # -p は1回まで
        "ssh -l admin admin@web01",  # -l と ユーザー@ は同時に使えない
        "ssh a@b@web01",
        "ssh web01 uptime",  # 後ろにコマンド
        "ssh web01 -l admin uptime",
        "ssh web01 web02",
        "ssh -p 0 web01",
        "ssh -p 65536 web01",
        "ssh -p abc web01",
        "ssh -l",
        "ssh -p",
        "ssh -l admin",  # ホストが無い
        "ssh -",
        "/usr/bin/ssh web01",  # パスで呼ぶ形
        "./ssh web01",
        "sudo ssh web01",
        "ssh web01; id",
        "ssh web01 | cat",
        "ssh web01 && id",
        "ssh web01 > out",
        "ssh web01 < in",
        "ssh $(id) ",
        "ssh `id`",
        "ssh 'web01'",
        'ssh \"web01\"',
        "ssh web01\\ ",
        "ssh web01\nid",
        "ssh web01 &",
        "ssh ~web01",
        "ssh web01 #",
        "ssh -l 'a b' web01",
        "ssh -l -x web01",
        "telnet web01 23 extra",
        "telnet -l admin web01",
        "telnet web01 0",
        "telnet web01 70000",
        "telnet admin@web01",
        "telnet -4 web01",
        "SSH web01",
        "connect web01",
        "rsh web01",
        "scp web01:/etc/hosts .",
        "echo ssh web01",
    ],
)
def test_forms_that_are_not_a_hop(command):
    assert parse_hop(command, LINUX) is None
    assert parse_hop(command, CISCO) is None


def test_cisco_does_not_accept_the_user_at_host_form():
    assert parse_hop("ssh admin@web01", LINUX) is not None
    assert parse_hop("ssh admin@web01", CISCO) is None


def test_cisco_connect_is_not_a_hop_form_in_this_request():
    """依頼書の「使えるなら」の connect は、事前の質問の答えで今回は認めない（実機で確かめてから別の依頼で足す）。"""
    assert parse_hop("connect web01", CISCO) is None
    assert parse_hop("connect web01", LINUX) is None


# ---- 機器一覧と比べる ----


def devices() -> DeviceList:
    return DeviceList(
        roots=[],
        devices=[
            make_device("core1", ("本番",), host="192.0.2.11", username="ops"),
            make_device("web01", ("本番",), host="192.0.2.20", username="webadmin"),
            make_device("db01", ("本番",), host="192.0.2.30", username=None),
            make_device("Web-Two", ("本番",), host="SW2.example.test", username="webadmin"),
            make_device("dup-a", ("本番",), host="192.0.2.40"),
            make_device("dup-b", ("本番",), host="192.0.2.40"),
            make_device("serial1", ("本番",), host="/dev/ttyUSB9", kind="serial", port=9600),
            make_device("odd", ("本番",), host="192.0.2.50", username="bad name"),
        ],
    )


def plan(command: str, *, os_kind: str = LINUX, source: str = "core1", username_of=None) -> HopPlan | HopRefusal | None:
    book = devices()
    found = book.find_device(source)
    return plan_hop(
        command, os_kind=os_kind, source=found, source_name=source, devices=book.devices,
        username_of=username_of or (lambda device: device.username),
    )


def test_a_host_that_matches_one_device_is_the_destination():
    result = plan("ssh 192.0.2.20")
    assert isinstance(result, HopPlan)
    assert (result.source, result.dest, result.kind) == ("core1", "web01", "ssh")
    assert result.dest_folder == ("本番",)
    assert result.dest_platform == "linux"
    assert result.original == "ssh 192.0.2.20"


def test_a_name_that_matches_one_device_is_the_destination():
    result = plan("ssh web01")
    assert isinstance(result, HopPlan) and result.dest == "web01"


@pytest.mark.parametrize("command", ["ssh WEB01", "ssh Web01", "ssh web-two", "ssh sw2.example.test", "ssh SW2.EXAMPLE.TEST"])
def test_the_match_ignores_upper_and_lower_case(command):
    result = plan(command)
    assert isinstance(result, HopPlan)
    assert result.dest in ("web01", "Web-Two")


def test_telnet_matches_the_same_way():
    result = plan("telnet 192.0.2.20 2323")
    assert isinstance(result, HopPlan) and result.dest == "web01" and result.kind == "telnet"


@pytest.mark.parametrize("command", ["ssh nobody", "ssh 192.0.2.99", "telnet nowhere", "ssh ttyUSB9", "ssh web01.example.test"])
def test_a_host_that_matches_no_device_is_not_sent(command):
    result = plan(command)
    assert isinstance(result, HopRefusal)
    assert result.code == reasons.HOP_NOT_LISTED


def test_the_host_of_a_serial_device_does_not_match_and_its_name_is_refused_for_having_no_usable_address():
    # ホストで当てるのは、接続方式が ssh・telnet の機器だけ。シリアルの機器は名前でなら当たるが、乗り込みに使える登録のホストが無いので送らない（REQ-88。決定者 2026-12-01）
    result = plan("ssh serial1")
    assert isinstance(result, HopRefusal) and result.code == reasons.HOP_ADDRESS_UNUSABLE
    assert parse_hop("ssh /dev/ttyUSB9", LINUX) is None  # パスの形は、そもそも乗り込みの形ではない


def test_two_matching_devices_are_ambiguous():
    result = plan("ssh 192.0.2.40")
    assert isinstance(result, HopRefusal) and result.code == reasons.HOP_AMBIGUOUS
    assert "dup-a" in result.detail and "dup-b" in result.detail


def test_the_name_of_one_of_them_picks_it_but_the_address_it_would_be_replaced_with_matches_both_so_it_is_not_sent():
    # REQ-88：名前で当たった機器のホストに置き換えると、同じホストの2台に当たる。置き換えた文が元の行き先と合わないので送らない
    result = plan("ssh dup-a")
    assert isinstance(result, HopRefusal) and result.code == reasons.HOP_ADDRESS_UNUSABLE


def test_the_source_device_itself_is_not_sent():
    for command in ("ssh core1", "ssh 192.0.2.11", "ssh CORE1", "telnet core1"):
        result = plan(command)
        assert isinstance(result, HopRefusal) and result.code == reasons.HOP_SELF, command


def test_a_command_that_is_not_a_hop_form_returns_none_even_for_a_listed_device():
    assert plan("ssh -o ProxyCommand=x web01") is None
    assert plan("ls") is None
    assert plan("ssh web01 uptime") is None
    assert plan("ssh -J core1 web01") is None


# ---- ユーザーを足す ----


def test_the_registered_user_is_added_after_ssh_when_the_command_has_none():
    result = plan("ssh web01")
    assert isinstance(result, HopPlan)
    assert result.text == "ssh -l webadmin 192.0.2.20"  # 名前は登録のホストに置き換わる（REQ-88）
    assert result.user_added is True
    assert result.original == "ssh web01"
    assert result.host_replaced == ("web01", "192.0.2.20")


def test_the_user_is_added_before_other_words_and_the_port_is_kept():
    result = plan("ssh -p 2222 web01")
    assert isinstance(result, HopPlan)
    assert result.text == "ssh -l webadmin -p 2222 192.0.2.20"


def test_a_user_written_by_the_ai_is_sent_as_it_is():
    for command in ("ssh -l other web01", "ssh other@web01", "ssh web01 -l other"):
        result = plan(command)
        assert isinstance(result, HopPlan)
        assert result.text == command.replace("web01", "192.0.2.20")
        assert result.user_added is False


def test_a_device_without_a_user_gets_no_user_added():
    result = plan("ssh db01")
    assert isinstance(result, HopPlan)
    assert result.text == "ssh 192.0.2.30"
    assert result.user_added is False


def test_telnet_never_gets_a_user():
    result = plan("telnet web01")
    assert isinstance(result, HopPlan)
    assert result.text == "telnet 192.0.2.20"
    assert result.user_added is False


def test_the_user_comes_from_the_function_the_caller_passes():
    """ユーザー名の探し方（機器一覧の欄 → 認証情報の順）は、呼ぶ側が決めた関数で引く。機器一覧の欄が先、が呼ぶ側の決まり。"""
    result = plan("ssh db01", username_of=lambda device: "fromcredential")
    assert isinstance(result, HopPlan) and result.text == "ssh -l fromcredential 192.0.2.30"


@pytest.mark.parametrize("name", ["bad name", "a;b", "a$b", "a|b", "-oProxy", "a`b", "日本語"])
def test_a_registered_user_with_characters_outside_the_form_is_not_sent(name):
    result = plan("ssh odd", username_of=lambda device: name)
    assert isinstance(result, HopRefusal) and result.code == reasons.HOP_USER_UNUSABLE


def test_the_added_text_is_a_hop_form_that_matches_the_same_device():
    result = plan("ssh web01")
    assert isinstance(result, HopPlan)
    again = parse_hop(result.text, LINUX)
    assert again is not None and again.host == "192.0.2.20" and again.user == "webadmin"
    assert [d.name for d in hop_form.match_devices(again.host, devices().devices)] == ["web01"]


def test_cisco_adds_the_user_with_dash_l_and_never_with_at():
    result = plan("ssh web01", os_kind=CISCO)
    assert isinstance(result, HopPlan)
    assert result.text == "ssh -l webadmin 192.0.2.20"


def test_is_hop_form_does_not_look_at_the_device_list():
    assert hop_form.is_hop_form("ssh nobody-in-the-list") is True
    assert hop_form.is_hop_form("ssh -o X=1 host") is False
