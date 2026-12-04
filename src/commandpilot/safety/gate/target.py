"""接続先の軽い確認（ADR-0016 決定1。REQ-37）。

プロンプトのホスト名を、機器一覧に登録したホスト名と比べる。別の機器へ送ってしまうのを、軽く防ぐための確認で、ホスト鍵の確かめの代わりではない
（Telnet・シリアルなどホスト鍵のない接続で、これが主な確かめになる）。

- プロンプトからのホスト名の読み方：``@`` があれば、最後の ``@`` の後ろから、``:``・空白・``]`` の手前まで（``admin@core-sw01:~$``・``[root@host01 ~]#``・
  ``admin@router1>``）。``@`` が無ければ、覚えたプロンプトの大元の部分の全体（``core-sw01#``・``core-sw01(config)#`` の ``core-sw01``）
- 比べ方：大文字・小文字を区別しない。登録名と同じか、登録名の最初のドットより前（``core-sw01.example.local`` の ``core-sw01``）と同じなら合う
- 結果は3つ：合う・合わない・確かめていない（ホスト名が未登録）。**登録されているのにプロンプトから読めないときは「合わない」**（人に聞く）
- ホスト名が未登録なら止めず、「確かめていない」を結果に入れる（ADR-0013 決定1 の注記）
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

from commandpilot.safety.gate import port as _port
from commandpilot.terminal.completion.types import PromptState

MATCH: Final = "match"
MISMATCH: Final = "mismatch"
UNVERIFIED: Final = "unverified"  # ホスト名が未登録で、確かめていない
MISMATCH_CONTINUED: Final = "mismatch_continued"  # 合わなかったが、人が続けると答えた

_HOST_END: Final = (":", " ", "\t", "]")

# 比べる相手（登録のホスト名）の出どころ（REQ-80）。定義は port.py（軽い部品。ここは、使う側が target.ORIGIN_… と呼べるように写す）
ORIGIN_REGISTERED: Final = _port.ORIGIN_REGISTERED
ORIGIN_START_PROMPT: Final = _port.ORIGIN_START_PROMPT
registered_label = _port.registered_label


@dataclass(frozen=True)
class TargetCheck:
    status: str
    prompt_host: str | None = None  # プロンプトから読めたホスト名
    registered_host: str | None = None  # 機器一覧のホスト名

    def to_dict(self) -> dict[str, object]:
        return {"status": self.status, "prompt_host": self.prompt_host, "registered_host": self.registered_host}


def prompt_hostname(prompt: PromptState, os_kind: str = "linux") -> str | None:
    """覚えたプロンプトからホスト名を読む。読めなければ None。

    ``os_kind`` が ``cisco-ios`` のときは、大元の部分の全体を読む（``R1>``・``R1#``・``R1(config-if)#`` の ``R1``。``@`` では区切らない。REQ-48）。
    """
    base = prompt.base
    if base is None:
        return None
    if os_kind == "cisco-ios":
        host = base
    elif "@" in base:
        rest = base.rsplit("@", 1)[1]
        end = len(rest)
        for mark in _HOST_END:
            position = rest.find(mark)
            if position != -1:
                end = min(end, position)
        host = rest[:end]
    else:
        host = base
    host = host.strip()
    return host or None


def hosts_match(prompt_host: str, registered: str) -> bool:
    """大文字・小文字を区別せず、登録名か、登録名の最初のドットより前と同じなら真。"""
    seen = prompt_host.strip().casefold()
    wanted = registered.strip().casefold()
    if not seen or not wanted:
        return False
    return seen == wanted or seen == wanted.split(".", 1)[0]


def check_target(prompt: PromptState, registered: str | None, os_kind: str = "linux") -> TargetCheck:
    """プロンプトのホスト名を、登録のホスト名と比べる。``os_kind`` は機種（ホスト名の読み方が変わる）。"""
    if registered is None or not registered.strip():
        return TargetCheck(UNVERIFIED, prompt_hostname(prompt, os_kind), None)
    seen = prompt_hostname(prompt, os_kind)
    if seen is not None and hosts_match(seen, registered):
        return TargetCheck(MATCH, seen, registered)
    return TargetCheck(MISMATCH, seen, registered)
