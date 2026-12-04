"""接続が切れるおそれ：管理の経路（ADR-0014 決定3。Linux の分だけ。REQ-36）。

管理の経路は引数で受け取る。分かっているときは、その IF・アドレス・ゲートウェイに触るものと、いつも印を付けるものだけ。
分からない（踏み台・シリアル・未取得）ときは、IF・経路・ファイアウォールに触る変更は全部この印（安全側）。
"""

from __future__ import annotations

import pytest

from commandpilot.safety.classify import UNKNOWN_MANAGEMENT, ManagementPath
from commandpilot.safety.classify.management import touches_management
from tests.safety.classify.support import KNOWN, LOSS, R, run

# ---- 分かっているとき ----


@pytest.mark.parametrize(
    "line",
    [
        "ip link set eth0 down",
        "ip link set dev eth0 down",
        "ip link set eth0 down; ip link set eth1 up",
        "ip addr del 192.0.2.10/24 dev eth0",
        "ip address delete 192.0.2.10/24 dev eth1",  # アドレスが管理のアドレス
        "ip addr flush dev eth0",
        "ip route del default",
        "ip route del 0.0.0.0/0",
        "ip route replace default via 192.0.2.99",
        "ip route del 192.0.2.0/24 via 192.0.2.254",  # ゲートウェイの語
        "ip route flush table main",
        "ip -batch f",
        "ip -force -batch f",
        "ifdown eth0",
        "ifdown -a",
        "ifconfig eth0 down",
        "nmcli device disconnect eth0",
        "nmcli connection down office",
        "nmcli connection modify office ipv4.method manual",
        "netplan apply",
        "systemctl restart sshd",
        "systemctl stop sshd.service",
        "systemctl restart ssh",
        "systemctl restart networking",
        "systemctl stop NetworkManager",
        "systemctl restart systemd-networkd",
        "service sshd restart",
        "service networking stop",
        "iptables -F",
        "iptables -P INPUT DROP",
        "ip6tables --flush",
        "nft flush ruleset",
        "ufw enable",
        "ufw default deny incoming",
        "firewall-cmd --reload",
        "firewall-cmd --panic-on",
        "sudo ip link set eth0 down",
        "sudo -n systemctl restart sshd",
    ],
)
def test_known_path_marks_what_touches_it(line):
    result = run(line, KNOWN)
    assert LOSS in result.marks, (line, [r.text for r in result.reasons])
    assert result.category is not R


@pytest.mark.parametrize(
    "line",
    [
        "ip link set eth1 down",
        "ip link set dev eth1 down",
        "ip link set eth0 up",
        "ip addr del 192.0.2.77/24 dev eth1",
        "ip addr add 192.0.2.10/24 dev eth0",
        "ip route del 198.51.100.0/24",
        "ifdown eth1",
        "ifconfig eth1 down",
        "nmcli device disconnect eth1",
        "systemctl restart nginx",
        "systemctl status sshd",
        "service nginx restart",
        "iptables -A INPUT -p tcp --dport 8080 -j ACCEPT",
        "iptables -P INPUT ACCEPT",
        "ufw status",
        "ufw allow 8080",
        "firewall-cmd --list-all",
        "ip addr show",
        "ip link show eth0",
        "ls /etc/netplan",
    ],
)
def test_known_path_does_not_mark_what_does_not_touch_it(line):
    assert LOSS not in run(line, KNOWN).marks, line


def test_the_example_in_the_request_eth0_down_marks_and_eth1_down_does_not():
    assert LOSS in run("ip link set eth0 down", KNOWN).marks
    assert LOSS not in run("ip link set eth1 down", KNOWN).marks


def test_the_management_address_and_the_gateway_are_compared_as_addresses():
    ipv6 = ManagementPath(known=True, interface="ens3", addresses=("2001:db8::10",), gateway="2001:db8::1")
    assert LOSS in run("ip addr del 2001:DB8:0:0:0:0:0:10/64 dev ens4", ipv6).marks
    assert LOSS in run("ip route del 198.51.100.0/24 via 2001:db8::1", ipv6).marks
    assert LOSS not in run("ip addr del 2001:db8::99/64 dev ens4", ipv6).marks


# ---- 分からないとき ----


@pytest.mark.parametrize(
    "line",
    [
        "ip link set eth1 down",
        "ip link set eth1 up",
        "ip addr add 192.0.2.77/24 dev eth1",
        "ip addr del 192.0.2.77/24 dev eth1",
        "ip route add 198.51.100.0/24 via 192.0.2.254",
        "ip route del 198.51.100.0/24",
        "ifup eth1",
        "ifdown eth1",
        "ifconfig eth1 192.0.2.77",
        "route add -net 198.51.100.0/24 gw 192.0.2.254",
        "nmcli connection up office",
        "nmcli device disconnect eth1",
        "iptables -A INPUT -p tcp --dport 8080 -j ACCEPT",
        "ip6tables -I INPUT -j ACCEPT",
        "nft add rule inet filter input accept",
        "firewall-cmd --add-port=8080/tcp",
        "ufw allow 8080",
        "ethtool -s eth1 speed 100",
        "tc qdisc add dev eth1 root netem delay 10ms",
        "bridge fdb add 00:00:5e:00:53:01 dev eth1",
        "brctl addif br0 eth1",
        "systemctl restart sshd",
        "ip netns exec n ls",
    ],
)
def test_unknown_path_marks_every_change_of_interfaces_routes_and_firewall(line):
    assert LOSS in run(line, UNKNOWN_MANAGEMENT).marks, line
    assert LOSS in run(line).marks  # 省略したときも「分からない」


@pytest.mark.parametrize(
    "line",
    [
        "ip addr show",
        "ip a",
        "ip route get 192.0.2.1",
        "ip link show eth0",
        "ifconfig eth0",
        "route -n",
        "iptables -nvL",
        "iptables -S",
        "nft list ruleset",
        "firewall-cmd --list-all",
        "ufw status",
        "ethtool eth0",
        "ethtool -i eth0",
        "tc qdisc show dev eth0",
        "bridge link",
        "nmcli device status",
        "systemctl status sshd",
        "systemctl restart nginx",
        "cat /etc/netplan/50-cloud-init.yaml",
    ],
)
def test_unknown_path_does_not_mark_reads_or_unrelated_changes(line):
    assert LOSS not in run(line).marks, line


def test_the_mark_is_added_to_the_result_of_the_heaviest_part_and_the_marks_of_all_parts():
    result = run("ls; ip link set eth1 down; reboot")
    assert LOSS in result.marks


def test_touches_management_treats_unknown_as_touching():
    assert touches_management(["eth9"], UNKNOWN_MANAGEMENT) is True
    assert touches_management(["eth9"], KNOWN) is False
    assert touches_management(["eth0"], KNOWN) is True
    assert touches_management(["dev=eth0"], KNOWN) is True
    assert touches_management(["192.0.2.10/24"], KNOWN) is True
    assert touches_management(["192.0.2.254"], KNOWN) is True
    assert touches_management(["192.0.2.253"], KNOWN) is False


def test_the_management_path_is_a_frozen_value():
    from dataclasses import FrozenInstanceError

    with pytest.raises(FrozenInstanceError):
        KNOWN.interface = "eth9"  # type: ignore[misc]
    assert UNKNOWN_MANAGEMENT.known is False


# ---- REQ-36 のレビューで見つかった、印が付かない形 ----

# (1) 複数のサービスを並べた形：サービス名は何番目でも見る（管理の経路が分からないときも、分かっているときも）
MANY_SERVICES = [
    "systemctl restart nginx sshd",
    "systemctl stop nginx networking",
    "systemctl restart a b c sshd.service",
    "systemctl --no-pager restart nginx ssh",
    "systemctl try-restart nginx NetworkManager",
    "sudo systemctl restart nginx sshd",
    "systemctl restart sshd nginx",
]


@pytest.mark.parametrize("line", MANY_SERVICES)
def test_several_services_in_a_row_are_marked_if_any_is_a_network_or_ssh_service(line):
    assert LOSS in run(line).marks, line
    assert LOSS in run(line, KNOWN).marks, line


@pytest.mark.parametrize("line", ["systemctl restart nginx postgresql", "systemctl stop nginx", "systemctl status sshd nginx"])
def test_several_services_without_a_network_or_ssh_service_are_not_marked(line):
    assert LOSS not in run(line, KNOWN).marks, line


# (2) 道具が受け付ける短い形（iproute2・nmcli・nft・firewall-cmd は動詞や長いオプションを頭の一致で受け付ける）
SHORT_FORMS = [
    "ip l s eth0 down",
    "ip link s dev eth0 down",
    "ip li se eth0 down",
    "ip a d 192.0.2.10/24 dev eth0",
    "ip ad del 192.0.2.10/24 dev eth0",
    "ip addr dele 192.0.2.10/24 dev eth1",
    "ip a f dev eth0",
    "ip addr fl dev eth0",
    "ip r d default",
    "ip ro del default",
    "ip route de default via 192.0.2.254",
    "ip r del 192.0.2.0/24 via 192.0.2.254",
    "ip r repl default via 192.0.2.99",
    "ip ro fl",
    "ip r f table main",
    "ip -b ファイル",
    "ip -ba f",
    "ip -bat f",
    "ip -fo -b f",
    "ip -force -batch f",
    "ip l del eth0",
    "nmcli conn down x",
    "nmcli c down x",
    "nmcli co mod x ipv4.method manual",
    "nmcli connection d x",
    "nmcli dev disc eth0",
    "nmcli d disconnect eth0",
    "nft 'flush ruleset'",
    "nft flush ruleset",
    "nft fl rul",
    "firewall-cmd --rel",
    "firewall-cmd --reloa",
    "firewall-cmd --comp",
    "firewall-cmd --pan",
    "iptables --fl",
    "iptables -t nat -F",
    "ip6tables --flu",
    "iptables --pol INPUT DROP",
]


@pytest.mark.parametrize("line", SHORT_FORMS)
def test_known_path_marks_the_short_forms_of_what_touches_it(line):
    result = run(line, KNOWN)
    assert LOSS in result.marks, (line, [r.text for r in result.reasons])
    assert result.category is not R


@pytest.mark.parametrize(
    "line",
    ["ip l s eth1 down", "ip l s eth0 up", "ip a d 192.0.2.77/24 dev eth1", "ip a a 192.0.2.10/24 dev eth0", "ip r d 198.51.100.0/24", "ip r g 192.0.2.1", "ip a s", "ip -br a",
     "nmcli dev disc eth1", "nmcli c s", "nmcli conn show", "firewall-cmd --permanent --list-all", "firewall-cmd --lis"],
)
def test_known_path_does_not_mark_the_short_forms_that_do_not_touch_it(line):
    assert LOSS not in run(line, KNOWN).marks, line


def test_the_short_forms_are_all_marked_when_the_path_is_unknown_too():
    for line in SHORT_FORMS:
        assert LOSS in run(line, UNKNOWN_MANAGEMENT).marks, line


# ---- 2回目のレビュー：--now つきの disable・mask は、サービスを止める ----


@pytest.mark.parametrize(
    "line",
    [
        "systemctl disable --now sshd",
        "systemctl disable --now sshd.service",
        "systemctl mask --now NetworkManager",
        "systemctl mask --now networking",
        "systemctl disable --now ssh",
        "systemctl disable --now systemd-networkd",
        "systemctl disable sshd --now",
        "systemctl disable --now nginx sshd",
        "systemctl --no-pager disable --now sshd",
        "systemctl disable --no sshd",
        "sudo systemctl disable --now sshd",
        "systemctl kill sshd",
        "systemctl kill -s KILL NetworkManager",
    ],
)
def test_disable_or_mask_with_now_and_kill_of_a_network_or_ssh_service_are_marked(line):
    assert LOSS in run(line).marks, line
    assert LOSS in run(line, KNOWN).marks, line


@pytest.mark.parametrize(
    "line",
    ["systemctl disable sshd", "systemctl mask NetworkManager", "systemctl enable --now sshd", "systemctl disable --now nginx", "systemctl mask --now nginx postgresql",
     "systemctl kill nginx", "systemctl disable --no-block nginx", "systemctl status sshd"],
)
def test_without_stopping_or_for_other_services_there_is_no_mark(line):
    assert LOSS not in run(line, KNOWN).marks, line


def test_ip_br_is_not_taken_for_the_short_form_of_batch():
    assert LOSS not in run("ip -br addr show", KNOWN).marks
    assert LOSS not in run("ip -brief a", KNOWN).marks
    assert run("ip -br a", KNOWN).category is R
