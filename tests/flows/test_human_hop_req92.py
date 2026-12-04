"""人が打ったコマンドが別の機器へ移る形か（REQ-92。flows/human_hop.py）。表で確かめる。値はすべて架空（アドレスは 192.0.2.0/24）。

- ``ssh`` のオプション（-i・-o・-J・-A・-p など）・``user@host``・``sudo``・フルパス・``;`` の後ろ・``telnet``・Cisco の ``ssh -l`` と省略形は「移った」
- ``ssh-keygen -l``・``ls ~/.ssh``・``grep ssh /etc/services`` のように、移らないコマンドは「移った」とみなさない
- ``ssh`` で移った後の出力は、``exit`` で戻った後も渡さない（端末ログの書き手を通して確かめる）
"""

from __future__ import annotations

from pathlib import Path

import pytest

from commandpilot.flows import human_hop
from commandpilot.flows import human_turn as ht
from tests.flows.human_turn_support import Term, everything, handed_text

LINUX_HOPS = [
    "ssh 192.0.2.10",
    "ssh admin@192.0.2.10",
    "ssh -i ~/.ssh/key admin@192.0.2.10",
    "ssh -o StrictHostKeyChecking=no 192.0.2.10",
    "ssh -J jump01 192.0.2.10",
    "ssh -A 192.0.2.10",
    "ssh -p 2222 192.0.2.10",
    "ssh -l admin -p 22 192.0.2.10",
    "ssh -L 8080:localhost:80 192.0.2.10",
    "ssh -tt 192.0.2.10",
    "sudo ssh 192.0.2.10",
    "sudo -u admin ssh 192.0.2.10",
    "/usr/bin/ssh 192.0.2.10",
    "cd /tmp; ssh 192.0.2.10",
    "cd /tmp && ssh -i k 192.0.2.10",
    "true || ssh 192.0.2.10",
    "echo hi | ssh 192.0.2.10 cat",
    "VAR=1 ssh 192.0.2.10",
    "LC_ALL=C TERM=xterm ssh -A 192.0.2.10",
    "ip vrf exec mgmt ssh 192.0.2.10",
    "sudo ip netns exec ns1 ssh -o X=y 192.0.2.10",
    "env FOO=bar ssh 192.0.2.10",
    "env -S 'ssh 192.0.2.10'",
    "env -S'ssh 192.0.2.10'",
    "env -iS 'ssh 192.0.2.10'",
    "env --split-string='ssh 192.0.2.10'",
    "timeout 30 ssh 192.0.2.10",
    "nohup ssh 192.0.2.10",
    "telnet 192.0.2.10",
    "telnet 192.0.2.10 2323",
    "sudo telnet 192.0.2.10",
    "slogin 192.0.2.10",
    "mosh admin@192.0.2.10",
    "rlogin 192.0.2.10",
    "sftp admin@192.0.2.10",
    "sshpass -p x ssh 192.0.2.10",
    "xargs ssh",
    "bash -c 'ssh 192.0.2.10'",
    'sh -c "cd /tmp; ssh 192.0.2.10"',
    "watch ssh 192.0.2.10",
    "docker exec web01 ssh 192.0.2.10",
    "nc 192.0.2.10 22",
    "socat - TCP:192.0.2.10:22",
    "screen /dev/ttyUSB0 9600",
    "virsh console vm01",
    "minicom -D /dev/ttyUSB0",
    "$CMD 192.0.2.10",
    "eval $CMD",
    "for h in a b; do ssh $h; done",
    "if ssh 192.0.2.10 true; then echo ok; fi",
    "\\ssh 192.0.2.10",
    "'ssh' 192.0.2.10",
    "$(which ssh) admin@192.0.2.5",
    "`which ssh` admin@192.0.2.5",
    "echo hi; $(which ssh) admin@192.0.2.5",
    "aws ssm start-session --target i-0123456789abcdef0",
    "ipmitool -I lanplus -H 192.0.2.9 sol activate",
]

LINUX_STAY = [
    "ssh-keygen -l -f key.pub",
    "ssh-keygen -t ed25519",
    "ssh-add -l",
    "ls ~/.ssh",
    "ls -l /usr/bin/ssh",
    "cat ~/.ssh/config",
    "grep ssh /etc/services",
    "grep -r telnet /etc",
    "man ssh",
    "which ssh",
    "type ssh",
    "systemctl status ssh",
    "sudo systemctl restart ssh",
    "service ssh status",
    "journalctl -u ssh",
    "apt install telnet",
    "sudo apt-get install openssh-client",
    "ps aux | grep ssh",
    "pgrep ssh",
    "pkill ssh",
    "tail -f /var/log/ssh.log",
    "scp file admin@192.0.2.10:/tmp",
    "rsync -a dir admin@192.0.2.10:/tmp",
    "git clone ssh://git@192.0.2.10/repo.git",
    "command -v ssh",
    "nc -z 192.0.2.10 22",
    "nc -vz 192.0.2.10 22",
    "su -",
    "sudo -i",
    "sudo su -",
    "docker exec web01 bash",
    "uname -a",
    "cat /etc/shadow",
    "echo ssh",
    "ping 192.0.2.10",
    "echo $(date)",
    "echo `date`",
    "ls | grep ssh",
    "aws s3 ls",
    "ipmitool sensor list",
]

CISCO_HOPS = [
    "ssh -l admin 192.0.2.10",
    "ssh -v 2 -l admin 192.0.2.10",
    "telnet 192.0.2.10",
    "telnet 192.0.2.10 /vrf MGMT",
    "tel 192.0.2.10",
    "ssh 192.0.2.10",
    "connect 192.0.2.10",
    "conn 192.0.2.10",
    "rlogin 192.0.2.10",
    "192.0.2.10",
    "core02.example.net",
    "do ssh -l admin 192.0.2.10",
    "resume",
    "resume 1",
]

CISCO_STAY = [
    "show version",
    "show ip interface brief",
    "show running-config",
    "configure terminal",
    "conf t",
    "show ssh",
    "write memory",
    "exit",
]


@pytest.mark.parametrize("command", LINUX_HOPS)
def test_linux_commands_that_connect_to_another_device_are_hops(command):
    assert human_hop.is_hop(command, "linux"), command


@pytest.mark.parametrize("command", LINUX_STAY)
def test_linux_commands_that_do_not_move_are_not_hops(command):
    assert not human_hop.is_hop(command, "linux"), command


@pytest.mark.parametrize("command", CISCO_HOPS)
def test_cisco_commands_that_connect_to_another_device_are_hops(command):
    assert human_hop.is_hop(command, "cisco-ios"), command


@pytest.mark.parametrize("command", CISCO_STAY)
def test_cisco_commands_that_do_not_move_are_not_hops(command):
    assert not human_hop.is_hop(command, "cisco-ios"), command


def test_the_old_narrow_form_is_still_a_hop():
    from commandpilot.safety.gate.hop_form import is_hop_form

    for command in ("ssh -l admin 192.0.2.10", "ssh -p 22 192.0.2.10", "telnet 192.0.2.10"):
        assert is_hop_form(command) and human_hop.is_hop(command)


def test_an_unknown_machine_type_also_uses_the_cisco_forms():
    assert human_hop.is_hop("conn 192.0.2.10", "unknown") and human_hop.is_hop("192.0.2.10", "unknown")
    assert not human_hop.is_hop("conn 192.0.2.10", "linux") and not human_hop.is_hop("192.0.2.10", "linux")


def test_su_and_sudo_i_and_docker_exec_are_the_same_device():
    for command in ("su -", "su - admin", "sudo -i", "sudo -s", "docker exec -it web01 bash", "docker exec web01 sh"):
        assert not human_hop.is_hop(command)


# --- ssh で移った後は、exit で戻った後も渡さない（端末ログの書き手を通す） ---


@pytest.mark.parametrize("timestamps,plain", [(True, True), (False, False)])
@pytest.mark.parametrize(
    "hop",
    [
        "ssh -i ~/.ssh/key -o StrictHostKeyChecking=no admin@192.0.2.50",
        "ssh -J jump01 -A 192.0.2.50",
        "sudo ssh -p 2222 admin@192.0.2.50",
        "/usr/bin/ssh admin@192.0.2.50",
        "cd /tmp; ssh -o X=y admin@192.0.2.50",
        "telnet 192.0.2.50",
    ],
)
def test_nothing_after_a_hop_is_handed_over_even_after_exit(tmp_path: Path, timestamps, plain, hop):
    t = Term(tmp_path, timestamps=timestamps, plain=plain)
    before = t.snapshot()
    t.cmd("hostname", "web01")
    t.cmd(hop, "Last login: from 192.0.2.1")
    t.cmd("cat /etc/hostname", "REMOTE-ONLY-OUTPUT")
    t.cmd("exit", "logout")
    t.cmd("uname -a", "Linux web01 6.1.0 x86_64")
    result = t.read(before)
    assert "web01" in handed_text(result)  # 移る前は渡る
    assert "REMOTE-ONLY-OUTPUT" not in everything(result) and "Last login" not in everything(result)
    assert "Linux web01 6.1.0" not in everything(result)  # exit で戻った後も、今の決まりどおり渡さない
    assert ht.NOTE_HOPPED in result.notes and ht.REASON_HOPPED in result.reasons
    assert result.total == 5 and result.handed == 1 and result.skipped == 4


def test_a_hop_typed_with_the_history_or_tab_is_judged_by_the_line_that_was_run(tmp_path: Path):
    t = Term(tmp_path, completions={"ssh -i key adm": "ssh -i key admin@192.0.2.50"})
    t.cmd("ssh -o X=y admin@192.0.2.50", "Last login")
    t.cmd("exit", "logout")
    before = t.snapshot()
    t.type("ssh -i key adm\t\r")
    t.run("REMOTE-A")
    t.cmd("cat /etc/hostname", "REMOTE-B")
    result = t.read(before)
    assert "REMOTE-A" not in everything(result) and "REMOTE-B" not in everything(result)
    assert ht.NOTE_HOPPED in result.notes
