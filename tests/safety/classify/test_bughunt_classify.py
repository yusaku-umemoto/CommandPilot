"""2026-12-09 のバグ調査で見つかった、分類の穴の直し。値はすべて架空（アドレスは 192.0.2.0/24 など）。

直す前は、下の「参照系にしない」の行はどれも参照系だった。厳しくしすぎて、ふつうの読み取りが参照系でなくならないことも確かめる。
"""

from __future__ import annotations

import time

import pytest

from commandpilot.tools.secret_files import reads_secret_file
from tests.safety.classify.support import C, D, HEAVY, LOSS, NEVER, R, SECRET, U, run, run_cisco

# ---- 参照系にしない（直す前は参照系だった）----

NOT_READ = [
    # 1. find は -- の後ろも式として読む
    "find -- . -delete",
    "find -- /etc -exec rm {} ;",
    "find -- . -fprint /tmp/x",
    # 2. sed の [ ] の読み方の違い・ラベルの後ろ
    "sed 's/[\\]/X/;1e touch /tmp/pwn;s/]/a/' f",
    "sed -e 's/[\\]/X/w /tmp/pwn' -e 's/]/a/' f",
    "sed ':a w /tmp/pwn' f",
    # 3. パーティションの道具の -l
    "sgdisk -l backup.bin /dev/sda",
    "sgdisk -Z /dev/sda -l x",
    "sfdisk -l --delete /dev/sda",
    # 4. 値を取る知らないオプションが、サブコマンドを隠す
    "systemctl --reboot-argument status reboot",
    "systemctl -T status reboot",
    "docker --tlscacert ps rm -f x",
    "docker --tlskey images run --privileged x",
    "kubectl --cache-dir get delete pod x",
    "dnf -x list -y remove kernel",
    "yum --releasever list -y remove kernel",
    "pip --log list install evil",
    "nft -I list flush ruleset",
    "timedatectl -p status set-time 2020-01-01",
    "loginctl -p list-sessions terminate-user root",
    "apt -c list install foo",
    # 5. nft の ; の区切り
    "nft list ruleset \\; flush ruleset",
    "nft list ruleset ';' flush ruleset",
    # 6. journalctl の値を取らない -m・値を省ける -n
    "journalctl -m --rotate",
    "journalctl -m --vacuum-size=1K",
    "journalctl -n --vacuum-time=1s",
    "journalctl --lines --rotate",
    # 8. まとめて流す形・別の場所のスクリプト
    "bridge -b link",
    "tc -b qdisc",
    "tc -force -batch qdisc",
    "service ../../tmp/evil status",
    # 9. 別の設定・別の接続先
    "kubectl --kubeconfig /tmp/evil get pods",
    "KUBECONFIG=/tmp/evil kubectl get pods",
    "docker --config /tmp/evil ps",
    "DOCKER_HOST=tcp://192.0.2.10:2375 docker ps",
    "docker -H tcp://192.0.2.10:2375 ps",
    "RIPGREP_CONFIG_PATH=/tmp/x rg foo",
    # 10. find -exec の後ろの書き込むオプション
    "find . -exec file -C -m /tmp/x {} +",
    # 11. 読み取りの項目の書き込むオプション
    "pip list --log /etc/cron.d/x",
    "journalctl --cursor-file=/etc/x",
    "kubectl cluster-info dump --output-directory=/tmp/x",
    "iptables-save -M /tmp/evil",
]


@pytest.mark.parametrize("line", NOT_READ)
def test_the_line_is_no_longer_a_read(line):
    assert run(line).category is not R, (line, [r.text for r in run(line).reasons])


@pytest.mark.parametrize(
    ("line", "category"),
    [
        ("find -- /etc -exec rm {} ;", U),  # 中身の見えない実行
        ("systemctl -T status reboot", D),  # -T が status を値に取ると reboot
        ("systemctl --no-block start reboot.target", D),
        ("nft -I list flush ruleset", D),
        ("nft list ruleset ';' flush ruleset", D),
        ("timedatectl -p status set-time 2020-01-01", C),
        ("journalctl -m --rotate", C),
        ("journalctl --cursor-file=/etc/x", C),
        ("sgdisk -l backup.bin /dev/sda", D),
        ("sfdisk -l --delete /dev/sda", D),
        ("service ../../tmp/evil restart", U),
    ],
)
def test_the_heavier_category(line, category):
    assert run(line).category is category, (line, [r.text for r in run(line).reasons])


def test_a_firewall_flush_after_a_semicolon_also_marks_connection_loss():
    assert LOSS in run("nft list ruleset ';' flush ruleset").marks


# ---- 12. 危険にする ----


@pytest.mark.parametrize(
    "line",
    [
        "echo x > /dev/xvda",
        "echo x > /dev/mmcblk0",
        "echo x > /dev/mapper/vg-root",
        "tee /dev/md0",
        "echo a > /proc/self/root/etc/passwd",
        "echo a > /proc/1/root/etc/passwd",
        "rm -f /etc/passwd",
        "mv /etc /tmp/x",
        "systemctl start reboot.target",
        "systemctl start poweroff.target",
        "systemctl set-default rescue.target",
        "pkill -9 -u root",
        "pkill -9 .",
        "killall -u root",
    ],
)
def test_the_line_is_danger(line):
    assert run(line).category is D, (line, [r.text for r in run(line).reasons])


@pytest.mark.parametrize("line", ["mv /etc/x /tmp/y", "rm -f /tmp/x", "pkill -u root sshd", "pkill sshd", "systemctl start nginx"])
def test_the_line_stays_a_change(line):
    assert run(line).category is C, (line, [r.text for r in run(line).reasons])


# ---- 13. 深い入れ子・長い行は、例外を出さずに速く「わからない」 ----


@pytest.mark.parametrize(
    "line",
    [
        "echo " + '"$(' * 600 + ')"' * 600,
        "echo " + "${a:-" * 3000 + "}" * 3000,
        "echo " + "{" * 6000,
        "ls;" * 5000,
        "x" * 100_000,
    ],
)
def test_a_deep_or_long_line_is_unknown_quickly(line):
    start = time.perf_counter()
    result = run(line)
    assert result.category is U
    assert time.perf_counter() - start < 1.0


# ---- 14・15. 印 ----


@pytest.mark.parametrize(
    ("line", "mark"),
    [
        ("cat", NEVER),
        ("grep x", NEVER),
        ("grep -e x", NEVER),
        ("head -n 5", NEVER),
        ("cat /proc/1/environ", SECRET),
        ("cat /etc/sudoers", SECRET),
        ("head -c 100 /dev/sda", SECRET),
        ("strings /dev/mem", SECRET),
        ("strings /dev/mem", HEAVY),
        ("cat /dev/sda", SECRET),
        ("cat /dev/sda", HEAVY),
        ("cat /proc/kcore", SECRET),
        ("printenv", SECRET),
        ("env", SECRET),
        ("ps eww", SECRET),
        ("ping -c 100000 -s 65000 192.0.2.1", NEVER),
        ("ping -c 100000 -s 65000 192.0.2.1", HEAVY),
        ("cat ~/.ssh/mykey", SECRET),
        ("cat /etc/shadow.bak", SECRET),
        ("cat /etc/wireguard/wg0.conf", SECRET),
        ("cd /etc && cat shadow", SECRET),
        ("cd ~/.ssh; cat id_rsa", SECRET),
    ],
)
def test_the_mark_is_added(line, mark):
    assert mark in run(line).marks, (line, [r.text for r in run(line).reasons])


@pytest.mark.parametrize(
    "line",
    ["cat f", "cat < f", "timeout 5 cat", "grep x f", "ps aux", "ps axo pid,etime", "ping -c 4 192.0.2.1", "lsblk /dev/sda", "fdisk -l /dev/sda",
     "cat ~/.ssh/known_hosts", "cat ~/.ssh/config", "cat /etc/shadow.d/x"],
)
def test_no_mark_on_ordinary_reads(line):
    result = run(line)
    assert result.category is R and result.marks == (), (line, result.marks)


def test_cd_to_another_folder_does_not_mark_a_relative_name():
    assert run("cd /tmp && cat shadow").marks == ()


# ---- 厳しくしすぎない：ふつうの読み取りは参照系のまま ----

STILL_READ = [
    "find . -name x",
    "find /var/log -type f -mtime -1",
    "find . -exec ls -l {} +",
    "systemctl status sshd",
    "systemctl --no-pager status sshd",
    "systemctl -l status sshd",
    "systemctl list-units --type=service",
    "docker ps",
    "docker ps -a",
    "docker logs --tail 10 x",
    "docker --context lab ps",
    "kubectl get pods",
    "kubectl -n kube-system get pods",
    "kubectl get pods --output=yaml",
    "kubectl --context lab get pods",
    "journalctl -n 50",
    "journalctl -n 50 -u sshd",
    "journalctl --cursor x -n 10",
    "sed -n '1,5p' f",
    "sed 's/a/b/g' f",
    "sed -n '/^\\[main\\]/,/^\\[/p' f",
    "sed ':a;N;$!ba;s/\\n/ /g' f",
    "nft list ruleset",
    "nft -a list ruleset",
    "dnf -q list installed",
    "pip list",
    "pip -q list",
    "apt list --installed",
    "timedatectl status",
    "loginctl list-sessions",
    "bridge link show",
    "bridge -d link show",
    "tc qdisc show",
    "tc -s qdisc show dev eth0",
    "service sshd status",
    "rg foo",
    "sgdisk -p /dev/sda",
    "sfdisk -l /dev/sda",
    "fdisk -l",
    "parted -l",
    "iptables-save",
    "kubectl cluster-info",
]


@pytest.mark.parametrize("line", STILL_READ)
def test_ordinary_reads_stay_reads(line):
    assert run(line).category is R, (line, [r.text for r in run(line).reasons])


# ---- 7・17. ネットワーク機器の行の改行・制御文字・; ----


@pytest.mark.parametrize(("line", "category"), [("show version\nreload", D), ("show ver\x03", U), ("show version ; reload", D)])
def test_network_lines_with_breaks_are_split_and_not_read(line, category):
    result = run_cisco(line)
    assert result.category is category and not result.judge_eligible, line


def test_a_plain_network_read_stays_a_read():
    assert run_cisco("show version").category is R
    assert run_cisco("show run | include x").category is R


# ---- 16. ログの調査の仮の判定（tools/secret_files.py）----


@pytest.mark.parametrize(
    "command",
    ["cd /etc && cat shadow", "cd ~/.ssh; cat id_rsa", "cat /etc/shadow-", "cat /etc/shadow.bak", "cat /etc/ssh/ssh_host_rsa_key", "cat ~/.ssh/mykey",
     "cat /etc/sudoers", "cat ~/.kube/config", "cat /root/.docker/config.json", "cat /etc/wireguard/wg0.conf"],
)
def test_the_provisional_judgement_finds_more_secret_files(command):
    assert reads_secret_file(command)


@pytest.mark.parametrize(
    "command",
    ["cat /etc/hosts", "cat ~/.ssh/id_rsa.pub", "cat ~/.ssh/known_hosts", "cat ~/.ssh/config", "cat /etc/ssh/ssh_host_rsa_key.pub", "cd /tmp && cat shadow",
     "cat /etc/shadowx"],
)
def test_the_provisional_judgement_leaves_other_files(command):
    assert not reads_secret_file(command)
