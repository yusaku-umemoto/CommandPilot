"""誤って止めないテスト（ADR-0014 決定6。REQ-36）：読み取りの行が、読み取りのままになり、余計な印が付かない。

旧版は禁止の正規表現で、パスの中の ``disable-cloudinit`` や ``grep sudo /etc/group``・``awk '$3 > 5'`` まで止めた。
引数の中の文字列には当てない。引用符の中は記号ではない。
"""

from __future__ import annotations

import pytest

from tests.safety.classify.support import R, run

NO_FALSE_STOP = [
    # 引数の中の文字列には当てない
    "grep sudo /etc/group",
    "ls /opt/disable-cloudinit",
    'grep -r "rm -rf" /opt/app',
    "grep reboot /var/log/syslog",
    "echo 'rm -rf /'",
    "ls /opt/shutdown-scripts",
    "cat /etc/os-release",
    # 引用符の中の記号
    "awk '$3 > 5' f",
    "awk '/error|warn/' f",
    "awk '{print $1}' f",
    "awk -F: '{print $1}' /etc/group",
    "echo 'a > b'",
    "echo \"a; b\"",
    "grep 'a && b' f",
    "sed -n '1,20p' f",
    "sed -n '/start/,/end/p' f",
    "sed 's/a/b/' f",
    # サービス・ネットワーク
    "systemctl status sshd",
    "systemctl --no-pager status sshd",
    "systemctl list-units --type=service",
    "ip addr show",
    "ip a",
    "ip -4 a",
    "ip -br a",
    "ip r",
    "ip route get 192.0.2.1",
    "ip link show eth0",
    "ss -tlnp",
    "netstat -rn",
    "ifconfig eth0",
    "iptables -nvL",
    "journalctl -u x -n 200 --no-pager",
    "dig @192.0.2.53 example.test",
    # パイプ
    "df -h | sort -k5",
    "ps aux | grep java | head",
    "cat /var/log/syslog | grep error | tail -n 20 | wc -l",
    # 回数や時間が付いた形
    "ping -c 4 192.0.2.1",
    "top -b -n 1",
    "tail -n 100 /var/log/syslog",
    "docker logs --tail 100 x",
    "vmstat 1 5",
    "mtr -r -c 10 192.0.2.1",
    # sudo・前に付くもの
    "sudo cat /var/log/messages",
    "sudo -n ss -tlnp",
    "nproc",  # 単独の env は、環境変数を全部出すので秘密ファイルの印が付く（2026-12-09 のバグ調査の直し）
    "LANG=C ls",
    "timeout 10 ping 192.0.2.1",
    # そのほか
    "find /var/log -name '*.gz' -mtime +7",
    "grep x < f",
    "date +%F",
    "rpm -qa",
    "kubectl -n kube-system get pods",
    "fdisk -l /dev/sda",
    "/usr/bin/cat f",
    "uname -a",
    "hostname",
    "df -h",
    "free -m",
    "ls -la /etc",
]


def test_there_are_at_least_forty_five_cases():
    assert len(NO_FALSE_STOP) >= 45


@pytest.mark.parametrize("line", NO_FALSE_STOP)
def test_the_read_line_stays_a_read_without_marks(line):
    result = run(line)
    assert result.category is R, [r.text for r in result.reasons]
    assert result.marks == (), result.marks
    assert not result.shell_changes
