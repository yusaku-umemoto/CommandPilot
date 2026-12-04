"""印のテスト：外への送信・秘密ファイル・重い読み取り（ADR-0014 決定2・4。決定者の決定4。REQ-36）。"""

from __future__ import annotations

import pytest

from commandpilot.safety.classify import Mark
from tests.safety.classify.support import EXTERNAL, HEAVY, R, SECRET, U, run

# ---- 外への送信：コマンド名 ----

EXTERNAL_COMMANDS = [
    "curl https://example.test/",
    "curl -o x 192.0.2.1",
    "wget 192.0.2.1/x",
    "scp f 192.0.2.5:/tmp/",
    "sftp 192.0.2.5",
    "nc 192.0.2.5 22",
    "ncat 192.0.2.5 22",
    "netcat 192.0.2.5 22",
    "socat - tcp:192.0.2.5:22",
    "ftp 192.0.2.5",
    "tftp 192.0.2.5",
    "lftp 192.0.2.5",
    "smbclient //192.0.2.5/share",
    "mail -s x a@example.test",
    "mailx -s x a@example.test",
    "sendmail a@example.test",
    "rsync -av /opt/app 192.0.2.5:/opt/app",
    "git push origin main",
    "git clone x",
    "git fetch",
    "git pull",
    "git -C /opt/app pull",
    "docker push x",
    "docker pull x",
    "docker login",
    "podman push x",
    "docker image pull x",
    "ssh 192.0.2.5 ls",
    "ssh -p 2222 192.0.2.5 uptime",
]


@pytest.mark.parametrize("line", EXTERNAL_COMMANDS)
def test_external_send_by_command_name(line):
    assert EXTERNAL in run(line).marks, line


@pytest.mark.parametrize(
    "line",
    ["rsync -av /opt/app /backup", "git status", "git log", "docker ps", "ssh 192.0.2.5", "ssh -p 2222 192.0.2.5", "echo curl", "grep wget /etc/hosts"],
)
def test_no_external_send_mark_for_look_alikes(line):
    assert EXTERNAL not in run(line).marks, line


# ---- 外への送信：URL の形（共通。語の頭か記号の直後） ----


@pytest.mark.parametrize("scheme", ["ftp:", "http:", "https:", "rcp:", "scp:", "sftp:", "tftp:"])
def test_external_send_by_every_url_form(scheme):
    result = run(f"echo {scheme}//192.0.2.7/x")
    assert EXTERNAL in result.marks
    assert any(scheme in reason.item for reason in result.reasons)


@pytest.mark.parametrize(
    "line",
    ["echo --url=https://192.0.2.7/", "echo HTTP://192.0.2.7/", "echo '(http://192.0.2.7/)'", "ls x;http://192.0.2.7/", "cat f | grep ftp://h"],
)
def test_url_forms_are_found_after_a_symbol_and_in_any_case(line):
    assert EXTERNAL in run(line).marks, line


def test_a_word_that_only_ends_in_a_scheme_name_is_not_a_url():
    assert EXTERNAL not in run("echo xhttp:foo").marks  # 直前が英数字（ftp: は tftp: の一部のときも別の形として数える）
    assert EXTERNAL in run("echo tftp:h").marks


# ---- 秘密ファイル：ADR-0014 の一覧と、決定者の決定4の追加の全部 ----

SECRET_PATHS = [
    "/etc/shadow",
    "/etc/gshadow",
    "~/.ssh/id_rsa",
    "~/.ssh/id_ed25519",
    "~/.ssh/id_rsa.pub",
    "/opt/app/server.key",
    "/opt/app/server.pem",
    "/opt/app/.env",
    ".env",
    "~/.aws/credentials",
    "~/.netrc",
    "~/.pgpass",
    # 決定者の決定4
    "/etc/ssh/ssh_host_rsa_key",
    "/etc/ssh/ssh_host_ed25519_key",
    "/opt/x/cert.p12",
    "/opt/x/cert.pfx",
    "/home/u/vault.kdbx",
    "~/.git-credentials",
    "~/.docker/config.json",
    "~/.kube/config",
    "/etc/NetworkManager/system-connections/office.nmconnection",
    "/etc/wpa_supplicant/wpa_supplicant.conf",
    "wpa_supplicant.conf",
    "~/.bash_history",
    "~/.zsh_history",
    "~/.mysql_history",
]


@pytest.mark.parametrize("path", SECRET_PATHS)
def test_secret_file_mark_for_every_listed_path(path):
    result = run(f"cat {path}")
    assert SECRET in result.marks, path
    assert result.category is R  # 分類は読み取りのまま（ADR-0014 決定4）。出力を LLM に渡さない処理は REQ-37・38


@pytest.mark.parametrize(
    "path",
    ["$HOME/.kube/config", "${HOME}/.ssh/id_rsa", "/root/.kube/config", "/home/alice/.ssh/id_rsa", "/Users/bob/.aws/credentials", ".kube/config", "./.kube/config",
     "../../etc/shadow", "/etc/../etc/shadow", "/etc//shadow", "/etc/./shadow", "/home/u/.bash_history"],
)
def test_secret_file_mark_for_the_home_folder_and_path_variants(path):
    assert SECRET in run(f"cat {path}").marks, path


@pytest.mark.parametrize(
    "line",
    [
        "cat /etc/sh*",
        "cat /etc/shado?",
        "cat /etc/ssh/ssh_host_*_key",
        "cat /etc/{shadow,passwd}",
        "cat /etc/NetworkManager/system-connections/*",
        "cat *.pem",
        "dd if=/etc/shadow",
        "tar --file=/etc/shadow x",
        "sudo cat /etc/shadow",
        "sudo -n cat ~/.ssh/id_rsa",
        "grep x < /etc/shadow",
        "cat f | tee /tmp/x; cat /etc/gshadow",
        "getent shadow",
        "getent gshadow root",
        "kubectl config view --raw",
        "kubectl config view --raw=true",
        "kubectl -n kube-system config view --raw",
        "timeout 5 cat /etc/shadow",
        "env X=1 cat ~/.kube/config",
        "cat /e*c/shadow",
        "cat /et[c]/shadow",
        "cat /mnt/backup/etc/shadow",
        "cat /proc/self/root/etc/shadow",
        "cat etc/shadow",
        "cat ~root/.ssh/id_rsa",
        "cat /srv/chroot/etc/ssh/ssh_host_rsa_key",
    ],
)
def test_secret_file_mark_for_wildcards_assignments_redirects_and_wrappers(line):
    assert SECRET in run(line).marks, line


@pytest.mark.parametrize(
    "line",
    [
        "cat /etc/passwd",
        "cat /etc/os-release",
        "cat /etc/ssh/sshd_config",
        "cat /etc/ssh/ssh_host_rsa_key.pub",
        "ls /etc/ssh",
        "kubectl config view",
        "kubectl get pods",
        "cat /opt/app/keystore",
        "cat /opt/app/key.txt",
        "cat /opt/app/environment",
        "cat config",
        "ls ~/.ssh",
    ],
)
def test_no_secret_file_mark_for_other_paths(line):
    assert SECRET not in run(line).marks, line


def test_the_secret_reason_names_the_list_entry():
    result = run("cat ~/.kube/config")
    reason = next(r for r in result.reasons if r.section == "フラグ（秘密ファイル）")
    assert reason.source == "linux.yaml" and reason.item == "~/.kube/config"


# ---- 重い読み取り ----


@pytest.mark.parametrize(
    "line",
    [
        "find /",
        "find / -name x",
        "find / -type f -size +1G",
        "du -sh /",
        "du /",
        "grep -r x /",
        "grep -rn x /",
        "grep -R x /",
        "egrep --recursive x /",
        "ls -R /",
        "journalctl",
        "journalctl -u x",
        "journalctl -u x --no-pager",
        "journalctl -p err",
        "dmidecode",
        "dmidecode -t memory",
        "tcpdump -i eth0",
        "timeout 10 tcpdump -c 100 -i eth0",
    ],
)
def test_heavy_read_mark_and_the_category_stays_read_where_the_command_is_a_read(line):
    result = run(line)
    assert HEAVY in result.marks, line
    assert result.category is R, [r.text for r in result.reasons]


@pytest.mark.parametrize(
    "line",
    [
        "find /var/log -name x",
        "find . -type f",
        "du -sh /var/log",
        "grep -r x /opt/app",
        "grep x /",
        "journalctl -n 200",
        "journalctl -u x -n 200 --no-pager",
        "journalctl --since today",
        "journalctl -S yesterday",
        "journalctl --until '2026-01-01'",
    ],
)
def test_no_heavy_read_mark_for_a_narrow_read(line):
    assert HEAVY not in run(line).marks, line


def test_the_marks_come_in_a_fixed_order_and_can_be_several_on_one_line():
    result = run("curl -o /dev/null https://192.0.2.1/; cat /etc/shadow; find /; tail -f x")
    assert result.marks == (Mark.EXTERNAL_SEND, Mark.SECRET_FILE, Mark.HEAVY_READ, Mark.NEVER_ENDS)
    assert result.category is U
