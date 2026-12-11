"""コマンドの前に付くもの（sudo・timeout・env・nice・ionice・stdbuf・「名前=値」）を外す（ADR-0014 決定2。REQ-36）。

外したあとの「後ろのコマンド」で分類する。外した段ごとに理由の文を残す。入れ子は8段まで（それより深ければ「わからない」）。

- ``sudo <コマンド>`` と ``sudo -n <コマンド>``（``--`` も可）は後ろで分類する（決定者の決定2）。それ以外のオプションつきの sudo は「わからない」。
  ``sudo -i``・``sudo -s``・``sudo su`` はシェルが変わるコマンド（ADR-0011 決定3）なので「わからない」にして、シェルが変わることを結果に書く
- ``timeout <時間> <コマンド>`` は後ろで分類し、終わる形なので「終わらない」の印を付けない（時間が 0 のときは時間で終わらないので外さない）
- ``env``・``nice``・``ionice``・``stdbuf``・``nohup``・``setsid`` と、行頭の「名前=値」は、後ろのコマンドで分類する（単独の env・nice・ionice は読み取り）。
  どの前置きを外したかは ``Unwrapped.wrappers`` に残す（分類器が「中身の見えない実行」の前置きかを見る。ADR-0030 決定1。REQ-38）
- 環境を汚す変数（``PATH``・``LD_*`` など）を変える前置きは「わからない」。ページャの変数（``PAGER``・``SYSTEMD_PAGER``・``SYSTEMD_LESS``・
  ``MANPAGER``・``GIT_PAGER``）は、値が空か ``cat`` のときだけ許す（値で動くコマンドが決まるため。UnisonPilot の REQ-242 の直し。2026-12-09）。
  ``LESSOPEN``・``GIT_SSH_COMMAND``・``PYTHONPATH`` など名前だけで危険とするものも足した（UnisonPilot の REQ-242 の直し。2026-12-09）。export などの判定も同じ組を使う
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import PurePosixPath

from commandpilot.safety.classify.lexer import Word

MAX_DEPTH = 8
WRAPPER_NAMES = frozenset({"sudo", "timeout", "env", "nice", "ionice", "stdbuf", "nohup", "setsid"})
OPAQUE_PREFIX_NAMES = WRAPPER_NAMES  # 「中身の見えない実行」の前置きとして書ける名前（外せる前置きだけ。ADR-0030 決定1）
_ASSIGNMENT = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)=")
_DURATION = re.compile(r"^(\d+(?:\.\d*)?|\.\d+)[smhd]?$")
_DANGEROUS_VARS = frozenset({
    "PATH", "LD_PRELOAD", "LD_LIBRARY_PATH", "BASH_ENV", "ENV", "IFS", "SHELLOPTS", "BASHOPTS", "PS4", "PROMPT_COMMAND", "GCONV_PATH",
    "LESSOPEN", "LESSCLOSE", "GIT_EXTERNAL_DIFF", "GIT_SSH_COMMAND", "GIT_ASKPASS", "SSH_ASKPASS", "OPENSSL_CONF", "PYTHONPATH", "PERL5OPT",
    "RUBYOPT", "NODE_OPTIONS",
    "KUBECONFIG", "DOCKER_HOST", "DOCKER_CONFIG", "DOCKER_CONTEXT", "CONTAINER_HOST", "CONTAINER_CONNECTION", "RIPGREP_CONFIG_PATH",
})  # 名前だけで危険（UnisonPilot の REQ-242 の直し。2026-12-09 で後ろの 11 個を足した。
# 2026-12-09 のバグ調査の直しで、別の設定・別の接続先を読ませる KUBECONFIG（中の exec でコマンドを動かせる）・DOCKER_HOST などを足した）
_PAGER_VARS = frozenset({"PAGER", "SYSTEMD_PAGER", "SYSTEMD_LESS", "MANPAGER", "GIT_PAGER"})  # 値が空か cat のときだけ許す（UnisonPilot の REQ-242 の直し。2026-12-09）
_DANGEROUS_PREFIXES = ("LD_", "DYLD_")


def command_name(word: str) -> str:
    """``/usr/bin/cat`` → ``cat``。"""
    return PurePosixPath(word).name or word


@dataclass(frozen=True)
class Unwrapped:
    """前に付くものを外した結果。``words`` が後ろのコマンド。``bare`` は単独の env・nice・ionice（読み取り）。"""

    words: tuple[Word, ...]
    steps: tuple[str, ...] = ()
    timeout: bool = False  # 終わる時間が付いている（終わらないの印を外す）
    shell_change: bool = False
    unknown: str | None = None  # 「わからない」にする理由
    bare: str | None = None
    wrappers: tuple[str, ...] = ()  # 外した前置きの名前（外した順。名前=値は入れない）


def _dangerous_var(name: str, value: str | None) -> bool:
    if name in _PAGER_VARS:
        return value not in ("", "cat")  # 値が無い（None）・+=・ほかの値は、何が動くか決められない
    return name in _DANGEROUS_VARS or name.startswith(_DANGEROUS_PREFIXES)


def is_dangerous_variable(name: str, value: str | None) -> bool:
    """環境を汚す変数か（名前=値を前に付ける形・export など、同じ組を使う。REQ-63・UnisonPilot の REQ-242 の直し。2026-12-09）。

    ``value`` は引用符を外した値。値の書かれていない形（``export PAGER``）と ``+=`` は None。
    ページャの変数は、値が空か ``cat`` のときだけ許す。
    """
    return _dangerous_var(name, value)


def _strip_assignments(words: list[Word], steps: list[str]) -> tuple[list[Word], str | None]:
    """行頭の「名前=値」を外す。環境を変える名前なら、その名前を返す。"""
    index = 0
    while index < len(words):
        match = _ASSIGNMENT.match(words[index].text)
        if not match:
            break
        if _dangerous_var(match.group(1), words[index].text[match.end() :]):
            return words, match.group(1)
        index += 1
    if index:
        steps.append(f"前に付いた「名前=値」{index}個を外して、後ろのコマンドで分類しました")
    return words[index:], None


def unwrap(words: tuple[Word, ...]) -> Unwrapped:
    steps: list[str] = []
    wrappers: list[str] = []
    current = list(words)
    timeout = False
    for depth in range(MAX_DEPTH + 1):
        current, bad = _strip_assignments(current, steps)
        if bad:
            return Unwrapped(tuple(current), tuple(steps), timeout, unknown=f"環境変数 {bad} を変える形です（コマンドの探し方や動きが変わるため）",
                             wrappers=tuple(wrappers))
        if not current:
            return Unwrapped((), tuple(steps), timeout, unknown="コマンドが無く、変数の代入だけです", wrappers=tuple(wrappers))
        name = command_name(current[0].text)
        if name not in WRAPPER_NAMES:
            return Unwrapped(tuple(current), tuple(steps), timeout, wrappers=tuple(wrappers))
        if depth == MAX_DEPTH:
            return Unwrapped(tuple(current), tuple(steps), timeout, unknown=f"sudo・timeout・env などの入れ子が {MAX_DEPTH} 段を超えています",
                             wrappers=tuple(wrappers))
        handler = _HANDLERS[name]
        outcome = handler(current[1:])
        if isinstance(outcome, _Stop):
            return Unwrapped(tuple(current), tuple(steps), timeout, shell_change=outcome.shell_change, unknown=outcome.reason,
                             wrappers=tuple(wrappers))
        rest, step, ends, bare = outcome  # ends：時間で終わる（timeout の時間が 0 でない）
        steps.append(step)
        wrappers.append(name)
        if name == "timeout" and ends:
            timeout = True
        if not rest:
            if bare:
                return Unwrapped((), tuple(steps), timeout, bare=bare, wrappers=tuple(wrappers))
            return Unwrapped((), tuple(steps), timeout, unknown=f"{name} の後ろにコマンドがありません", wrappers=tuple(wrappers))
        current = list(rest)
    raise AssertionError("到達しない")  # pragma: no cover


@dataclass(frozen=True)
class _Stop:
    reason: str
    shell_change: bool = False


_Outcome = tuple[list[Word], str, bool, str | None]


def _sudo(rest: list[Word]) -> _Outcome | _Stop:
    index = 0
    while index < len(rest):
        text = rest[index].text
        if text == "--":
            index += 1
            break
        if text in ("-n", "--non-interactive"):
            index += 1
            continue
        if text.startswith("-") and len(text) > 1:
            shell = text in ("-i", "-s", "--login", "--shell") or (not text.startswith("--") and bool(set(text[1:]) & set("is")))
            if shell:
                return _Stop(f"sudo {text} はシェルが変わるコマンドです（ADR-0011 決定3）", shell_change=True)
            return _Stop(f"sudo にオプション {text} が付いています（-n 以外のオプションつきは、何が起きるか決められません）")
        break
    command = rest[index:]
    if not command:
        return _Stop("sudo の後ろにコマンドがありません")
    if command_name(command[0].text) == "su":
        return _Stop("sudo su はシェルが変わるコマンドです（ADR-0011 決定3）", shell_change=True)
    return command, "sudo（オプション無しか -n）を外して、後ろのコマンドで分類しました", False, None


def _timeout(rest: list[Word]) -> _Outcome | _Stop:
    index = 0
    while index < len(rest):
        text = rest[index].text
        if text in ("-s", "--signal", "-k", "--kill-after"):
            index += 2
            continue
        if text.startswith(("--signal=", "--kill-after=")) or (text[:2] in ("-s", "-k") and len(text) > 2 and not text.startswith("--")):
            index += 1
            continue
        if text in ("--preserve-status", "--foreground", "-v", "--verbose"):
            index += 1
            continue
        if text == "--":
            index += 1
            break
        if text.startswith("-") and len(text) > 1:
            return _Stop(f"timeout の知らないオプション {text} が付いています")
        break
    if index >= len(rest):
        return _Stop("timeout の時間かコマンドがありません")
    duration = rest[index].text
    match = _DURATION.match(duration)
    if not match:
        return _Stop(f"timeout の時間 {duration!r} を読めません")
    ends = float(match.group(1)) > 0
    step = (
        f"timeout {duration} を外して、後ろのコマンドで分類しました（時間で終了するため「終了しない」フラグは付けません）"
        if ends
        else "timeout 0 を外して、後ろのコマンドで分類しました（時間が 0 の場合は時間で終了しないため「終了しない」フラグを外しません）"
    )
    return rest[index + 1 :], step, ends, None


def _env(rest: list[Word]) -> _Outcome | _Stop:
    index = 0
    while index < len(rest):
        text = rest[index].text
        if text == "--":
            index += 1
            break
        if text in ("-i", "--ignore-environment", "-"):
            index += 1
            continue
        if text in ("-u", "--unset"):
            index += 2
            continue
        if text.startswith("--unset="):
            index += 1
            continue
        if text.startswith("-"):
            return _Stop(f"env のオプション {text} は、何が起きるか決められません（-i・-u・--・名前=値だけ許します）")
        match = _ASSIGNMENT.match(text)
        if match:
            if _dangerous_var(match.group(1), text[match.end() :]):
                return _Stop(f"環境変数 {match.group(1)} を変える形です（コマンドの探し方や動きが変わるため）")
            index += 1
            continue
        break
    if index > len(rest):
        return _Stop("env のオプションの値がありません")
    return rest[index:], "env を外して、後ろのコマンドで分類しました（単独の env は参照系）", False, "env"


def _nice(rest: list[Word]) -> _Outcome | _Stop:
    index = 0
    while index < len(rest):
        text = rest[index].text
        if text in ("-n", "--adjustment"):
            index += 2
            continue
        if text == "--":
            index += 1
            break
        if text.startswith("--adjustment=") or re.fullmatch(r"-n-?\d+|--?\d+", text):
            index += 1
            continue
        if text.startswith("-") and len(text) > 1:
            return _Stop(f"nice のオプション {text} は、何が起きるか決められません")
        break
    if index > len(rest):
        return _Stop("nice のオプションの値がありません")
    return rest[index:], "nice を外して、後ろのコマンドで分類しました（単独の nice は参照系）", False, "nice"


def _ionice(rest: list[Word]) -> _Outcome | _Stop:
    index = 0
    while index < len(rest):
        text = rest[index].text
        if text in ("-c", "-n", "--class", "--classdata"):
            index += 2
            continue
        if text in ("-t", "--ignore"):
            index += 1
            continue
        if text == "--":
            index += 1
            break
        if re.fullmatch(r"-[cn]\d+", text) or text.startswith(("--class=", "--classdata=")):
            index += 1
            continue
        if text.startswith("-") and len(text) > 1:
            return _Stop(f"ionice のオプション {text} は、何が起きるか決められません（-p は動いているプロセスを変えます）")
        break
    if index > len(rest):
        return _Stop("ionice のオプションの値がありません")
    return rest[index:], "ionice を外して、後ろのコマンドで分類しました（単独の ionice は参照系）", False, "ionice"


def _stdbuf(rest: list[Word]) -> _Outcome | _Stop:
    index = 0
    while index < len(rest):
        text = rest[index].text
        if text in ("-i", "-o", "-e", "--input", "--output", "--error"):
            index += 2
            continue
        if re.fullmatch(r"-[ioe].+", text) or text.startswith(("--input=", "--output=", "--error=")):
            index += 1
            continue
        if text == "--":
            index += 1
            break
        if text.startswith("-") and len(text) > 1:
            return _Stop(f"stdbuf のオプション {text} は、何が起きるか決められません")
        break
    if index > len(rest):
        return _Stop("stdbuf のオプションの値がありません")
    return rest[index:], "stdbuf を外して、後ろのコマンドで分類しました", False, None


def _nohup(rest: list[Word]) -> _Outcome | _Stop:
    """``nohup <コマンド>``。オプションは無い（``--help``・``--version`` は後ろのコマンドが無い形になるので「わからない」）。"""
    index = 0
    if index < len(rest) and rest[index].text == "--":
        index += 1
    if index < len(rest) and rest[index].text.startswith("-") and len(rest[index].text) > 1:
        return _Stop(f"nohup のオプション {rest[index].text} は、何が起きるか決められません")
    return rest[index:], "nohup を外して、後ろのコマンドで分類しました（後ろを切り離して動かす形で、結果が見えないため「内容を判定できない実行」です）", False, None


def _setsid(rest: list[Word]) -> _Outcome | _Stop:
    """``setsid [-c|--ctty] [-f|--fork] [-w|--wait] <コマンド>``。"""
    index = 0
    while index < len(rest):
        text = rest[index].text
        if text in ("-c", "--ctty", "-f", "--fork", "-w", "--wait"):
            index += 1
            continue
        if text == "--":
            index += 1
            break
        if text.startswith("-") and len(text) > 1:
            return _Stop(f"setsid のオプション {text} は、何が起きるか決められません（-c・-f・-w だけ許します）")
        break
    return rest[index:], "setsid を外して、後ろのコマンドで分類しました（後ろを別のセッションで動かす形で、結果が見えないため「内容を判定できない実行」です）", False, None


_HANDLERS = {"sudo": _sudo, "timeout": _timeout, "env": _env, "nice": _nice, "ionice": _ionice, "stdbuf": _stdbuf, "nohup": _nohup, "setsid": _setsid}
