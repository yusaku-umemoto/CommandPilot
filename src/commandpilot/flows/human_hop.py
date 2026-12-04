"""人が打ったコマンドが「別の機器へ移る」ものか（REQ-92。ADR-0042 決定4・ADR-0017 決定2）。計算だけの部品（端末も画面も作業記録も知らない）。

人の番（``human_turn.py``）で、人が ssh・telnet などで別の機器へつないだら、その後の出力は LLM に渡さない（別の機器のフォルダが LLM を許しているか確かめられないため）。
AI が乗り込む形を決める部品（``safety/gate/hop_form.py``。``-l`` と ``-p`` だけの狭い形）とは別で、ここでは **付いているオプションに関係なく**、
外の機器へ対話でつなぐコマンドを多めに見つける（見逃すと別の機器の出力が渡るため。迷うときは「移った」とみなす）。

見つけ方：
- 行を ``; && || | & ( ) ` $(`` と改行で区切る（引用符の中でも区切る。多めに見つける向き）。区切りごとに次を見る
- 頭の ``名前=値`` と、前に付くもの（``sudo``・``doas``・``env``・``nice``・``timeout``・``nohup``・``setsid``・``stdbuf``・``time``・``command``・``exec``・
  ``ip vrf exec 名前``・``ip netns exec 名前``・``do``・``then`` など）を外す。ふつうは外した後の最初の語（フルパスは最後の部分）が、つなぐコマンドかどうかで決める
- つなぐコマンド：ssh・slogin・autossh・mosh・telnet・rlogin・rsh・sftp・ftp・lftp・tftp・nc・ncat・netcat・socat・cu・minicom・picocom・microcom・tio・kermit など
  （nc 系は ``-z``＝ポートを確かめるだけ、なら除く）
- 名前を引数に取るだけのコマンド（grep・man・which・systemctl・service・apt・ls・cat・ps・pkill・journalctl・scp・rsync・git など）は、後ろに ssh が出ても移っていない
- それ以外のコマンドで、後ろの語につなぐコマンドが出てきたら移った（``xargs ssh``・``bash -c "ssh …"``・``watch``・``strace``・``docker exec … ssh``）
- 実行するコマンドの名前が変数・コマンドの置き換えで決まる形（``$CMD host``）と ``eval`` は、何を実行するか分からないので移ったとみなす
- ``screen /dev/tty…``・``virsh console``・``aws ssm start-session``・``ipmitool sol activate`` も移った。Cisco の ``resume``（止めておいた telnet の接続に戻る）も移った
- 機器が Cisco か、機種が分からないとき：最初の語が ssh・telnet・connect・rlogin の頭の部分（省略形）なら移った。
  1語だけの行が IP アドレスか ``.`` を含むなら移った（IOS が自動で telnet するため）
- ``su``・``sudo -i``・``docker exec … bash`` は同じ機器の中なので、移ったとみなさない（依頼書の決め）
- 今の ``is_hop_form`` が当たる行も移った（今より広くだけなる）
"""

from __future__ import annotations

import re
from typing import Final

from commandpilot.safety.gate.hop_form import OS_LINUX, is_hop_form

_SPLIT: Final = re.compile(r"[;&|()`\n\r]+")
_COARSE_SPLIT: Final = re.compile(r"[;&|\n\r]+")
_QUOTES: Final = re.compile(r"""["'\\`$]""")
_ASSIGN: Final = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=")
_NC_CHECK_ONLY: Final = re.compile(r"-[A-Za-z]*z")
_IPV4: Final = re.compile(r"\d{1,3}(?:\.\d{1,3}){3}")

CONNECT_COMMANDS: Final = frozenset(
    {
        "ssh", "slogin", "autossh", "mosh", "mosh-client", "telnet", "rlogin", "rsh", "sftp", "ftp", "lftp", "tftp",
        "nc", "ncat", "netcat", "socat", "cu", "minicom", "picocom", "microcom", "tio", "kermit", "plink", "putty",
    }
)
_NC_LIKE: Final = frozenset({"nc", "ncat", "netcat", "socat"})

# 名前を引数に取るだけで、機器へはつながないコマンド
_ARGUMENT_ONLY: Final = frozenset(
    {
        "grep", "egrep", "fgrep", "rg", "ag", "man", "info", "help", "which", "whereis", "whatis", "type", "apropos",
        "systemctl", "service", "journalctl", "chkconfig", "update-rc.d", "rc-service", "launchctl",
        "apt", "apt-get", "aptitude", "dpkg", "yum", "dnf", "rpm", "zypper", "pacman", "apk", "brew", "snap", "pip", "pip3", "npm", "gem", "cargo",
        "ls", "ll", "la", "cat", "tac", "less", "more", "head", "tail", "bat", "wc", "file", "stat", "du", "df",
        "ps", "pgrep", "pkill", "killall", "kill", "top", "htop", "pidof",
        "scp", "rsync", "git", "svn", "hg", "diff", "cmp", "cp", "mv", "rm", "ln", "mkdir", "rmdir", "touch", "chmod", "chown", "chgrp",
        "echo", "printf", "cd", "pushd", "popd", "export", "unset", "set", "alias", "unalias", "history", "true", "false", "test", "[", "read",
        "vi", "vim", "nvim", "nano", "emacs", "view", "ed", "sed", "awk", "sort", "uniq", "cut", "tr", "tee", "locate", "ssh-keygen", "ssh-add", "ssh-keyscan",
        "ssh-copy-id", "ssh-agent", "sshd", "tar", "zip", "unzip", "gzip", "gunzip", "dig", "nslookup", "host", "ping", "ping6", "traceroute", "tracepath", "mtr",
        "show", "display", "debug", "undebug", "terminal", "write", "copy", "clear", "no", "configure", "enable", "disable", "end", "ip",
        "basename", "dirname", "readlink", "realpath", "id", "whoami", "who", "w", "uname", "hostname", "date", "env", "sleep", "clear", "exit", "logout",
    }
)
# 外すと、その後ろに実行するコマンドが続くもの
_WRAPPERS: Final = frozenset(
    {
        "sudo", "doas", "env", "nice", "ionice", "timeout", "nohup", "setsid", "stdbuf", "time", "command", "exec", "do", "then", "else", "elif",
        "if", "while", "until", "!", "{", "builtin", "chroot", "unbuffer",
    }
)
# 値を1つ取るオプション（値は実行するコマンドではない）
_OPTION_WITH_VALUE: Final = {
    "sudo": frozenset({"-u", "-g", "-h", "-p", "-C", "-D", "-R", "-T", "-U", "-r", "-t", "--user", "--group", "--host", "--prompt", "--close-from", "--chdir", "--role", "--type"}),
    "doas": frozenset({"-u", "-C"}),
    "env": frozenset({"-u", "-C", "--unset", "--chdir"}),  # -S（後ろの文字をコマンドにする）は _after_wrappers で開く
    "nice": frozenset({"-n", "--adjustment"}),
    "ionice": frozenset({"-c", "-n", "-p", "-P", "-u"}),
    "timeout": frozenset({"-s", "-k", "--signal", "--kill-after"}),
    "stdbuf": frozenset({"-i", "-o", "-e"}),
    "exec": frozenset({"-a"}),
    "chroot": frozenset(),
}
_CISCO_ABBREVIATED: Final = ("ssh", "telnet", "connect", "rlogin", "resume")  # resume は止めておいた telnet の接続に戻る


def _normalize(word: str) -> str:
    return _QUOTES.sub("", word)


def _base(word: str) -> str:
    """語の名前の部分（フルパスの最後。小文字。.exe は除く）。"""
    name = word.replace("\\", "/").rsplit("/", 1)[-1].lower()
    return name[:-4] if name.endswith(".exe") else name


def _after_wrappers(words: list[str]) -> list[str] | None:
    """前に付くものを外して、実行するコマンドの語から始まる並びにする。``command -v`` のように実行しない形は None。"""
    rest = list(words)
    while rest:
        word = rest[0]
        if _ASSIGN.match(word):
            rest.pop(0)
            continue
        name = _base(word)
        if name == "ip" and len(rest) >= 3 and rest[1].lower() in ("vrf", "netns") and rest[2].lower() == "exec":
            rest = rest[4:]  # ip vrf exec 名前
            continue
        if name not in _WRAPPERS:
            break
        rest.pop(0)
        value_options = _OPTION_WITH_VALUE.get(name, frozenset())
        while rest and rest[0].startswith("-") and len(rest[0]) > 1:
            option = rest.pop(0)
            if name == "command" and option in ("-v", "-V"):
                return None  # 名前を調べるだけ
            if option == "--":
                break
            if name == "env" and (glued := re.match(r"(?:-[A-Za-z0]*S|--split-string=?)(.+)", option)):
                rest.insert(0, glued.group(1))  # env -S"ssh host" のように、後ろに付いた文字がコマンド
                break
            if option in value_options and rest:
                rest.pop(0)
        if name == "timeout" and rest and re.fullmatch(r"[0-9.]+[smhd]?", rest[0]):
            rest.pop(0)  # 時間の長さ
        elif name == "nice" and rest and re.fullmatch(r"-?[0-9]+", rest[0]):
            rest.pop(0)
    return rest


def _segment_hops(raw_words: list[str], *, cisco_like: bool) -> bool:
    words = [_normalize(word) for word in raw_words]
    command_words = _after_wrappers(words)
    if not command_words:
        return False
    raw_first = raw_words[len(words) - len(command_words)]
    first = command_words[0]
    name = _base(first)
    if not name:
        return False
    if name in CONNECT_COMMANDS:
        if name in _NC_LIKE and any(_NC_CHECK_ONLY.fullmatch(word) for word in command_words[1:]):
            return False  # -z：ポートを確かめるだけ
        return True
    if name == "eval" or "$" in raw_first or "`" in raw_first:
        return True  # 何を実行するか、打った文字から分からない
    if name == "screen" and any(re.match(r"/dev/(tty|cu)", word) for word in command_words[1:]):
        return True
    lowered_rest = [word.lower() for word in command_words[1:]]
    if name == "aws" and "ssm" in lowered_rest and "start-session" in lowered_rest:
        return True
    if name == "ipmitool" and "sol" in lowered_rest and "activate" in lowered_rest:
        return True
    if name == "virsh" and "console" in (word.lower() for word in command_words[1:]):
        return True
    if cisco_like:
        lowered = first.lower()
        if any(abbrev.startswith(lowered) for abbrev in _CISCO_ABBREVIATED):
            return True
        if len(command_words) == 1 and (_IPV4.fullmatch(first) or "." in first):
            return True
    if name in _ARGUMENT_ONLY:
        return False
    return any(_base(word) in CONNECT_COMMANDS for word in command_words[1:])


def is_hop(command: str, os_kind: str = OS_LINUX) -> bool:
    """人が打った1行（実際に実行された1行の全体）が、別の機器へ移る形か。移るかどうか分からない形は、移ったとみなす。"""
    if is_hop_form(command, os_kind):
        return True
    cisco_like = os_kind != OS_LINUX  # Cisco か、機種が分からない
    # 先に、 ; & | と改行だけで大きく区切る（$( や逆引用符で始まる「実行するコマンドの名前が置き換えで決まる形」を、区切る前に見つけるため）。次に、細かく区切る
    for pieces in (_COARSE_SPLIT.split(command), _SPLIT.split(command.replace("$(", " "))):
        for segment in pieces:
            raw_words = segment.split()
            if raw_words and _segment_hops(raw_words, cisco_like=cisco_like):
                return True
    return False


__all__ = ["CONNECT_COMMANDS", "is_hop"]
