"""プロンプトの行の見分け（ADR-0026 決定4。読む用の文字の行頭で見る）。

見分ける形は3つ。どれも、印は ``$``・``#``・``>`` のどれか。
- 空白の形：行頭の「空白までのまとまり」の最後の文字が印で、その後に空白か行の終わりが来る
  （``user@web01:~$ ls``・``user@core01> show route``・``edge-rt01#``）
- 角かっこの形（RHEL 系）：``[admin@db01 ~]$ ls``。角かっこの中は空白を含んでもよい
- 印のすぐ後にコマンドが続く形（Cisco・Huawei）：``edge-rt01#show version``・``<core-sw01>display version``。
  ``a->b`` のような出力の行を誤らないよう、同じ機器名が同じファイルの中で2回以上プロンプトとして出たときだけ数える
  （数には空白の形と、この形の両方を数える。機器名は印の前の部分から ``(config-if)`` のような丸かっこの中を除いたもの）

印の前の部分は、空白を含まず（角かっこの形を除く）、2〜64文字で、英字か数字を1つ以上含むものに限る。
これで BGP の表の ``*> 203.0.113.0/24``・FRR の経路表の ``B>* ...``・Juniper の経路の ``> to 198.51.100.1`` を誤らない。

見分けられない形：Huawei のシステムビュー ``[core-sw01]``（最後が印でない形）。``<html>`` のような行は誤ることがある。
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass

MARKS = "$#>"
MAX_PREFIX = 64
MIN_PREFIX = 2

_BRACKET = re.compile(r"\[(?P<inner>[^\[\]]{1,64})\](?P<mark>[$#])(?:\s+(?P<cmd>.*))?$")
_PAREN_GROUP = re.compile(r"\([^()]*\)")


@dataclass(frozen=True)
class PromptMatch:
    """プロンプトの行。prompt は印までの文字（例：``user@web01:~$``）、command は印の後のコマンド（空のこともある）。"""

    prompt: str
    command: str
    device: str
    form: str  # "spaced"・"bracket"・"attached"


def device_name(prefix: str) -> str:
    """印の前の部分から、丸かっこの中（設定モードの名前）を除いた機器名。"""
    return _PAREN_GROUP.sub("", prefix)


def _valid_prefix(prefix: str, *, allow_space: bool = False) -> bool:
    if not (MIN_PREFIX <= len(prefix) <= MAX_PREFIX):
        return False
    if not allow_space and any(c.isspace() for c in prefix):
        return False
    return any(c.isalnum() for c in prefix)


def _candidate(text: str) -> PromptMatch | None:
    """1行がプロンプトの形かを見る（形が「attached」のものは、数えて確かめる前の候補）。"""
    if "$" not in text and "#" not in text and ">" not in text:
        return None  # どの形にも印が要る（速い見切り。結果は同じ）
    bracket = _BRACKET.match(text)
    if bracket is not None:
        inner = bracket["inner"]
        if any(c.isalnum() for c in inner):
            return PromptMatch(
                prompt=f"[{inner}]{bracket['mark']}",
                command=(bracket["cmd"] or "").strip(),
                device=inner,
                form="bracket",
            )
    token_match = re.match(r"\S+", text)
    if token_match is None:
        return None
    token = token_match.group()
    rest = text[token_match.end() :]
    if token[-1] in MARKS:  # 空白の形（後ろは空白か行の終わり。\S+ の後なので必ずそうなる）
        prefix = token[:-1]
        if _valid_prefix(prefix) and (device := device_name(prefix)):
            return PromptMatch(prompt=token, command=rest.strip(), device=device, form="spaced")
        return None
    positions = [p for p in (token.find(m) for m in MARKS) if p >= 0]
    if not positions:
        return None
    at = min(positions)
    prefix = token[:at]
    if _valid_prefix(prefix) and (device := device_name(prefix)):
        return PromptMatch(
            prompt=token[: at + 1], command=(token[at + 1 :] + rest).strip(), device=device, form="attached"
        )
    return None


def prompt_candidate(text: str) -> PromptMatch | None:
    """1行（読む用の文字）がプロンプトの形かを見る。形が ``attached`` のものは、同じ機器名が2回以上出たと確かめる前の候補。

    ファイルを1行ずつ流して読むとき（tools/logs/stream.py）に使う。1回目に ``counts_toward`` で機器名を数え、
    2回目に、``attached`` の候補を2回以上出た機器名だけ残す。``detect_prompts`` は、同じ見分けをまとめて行う。
    """
    return _candidate(text)


def counts_toward(found: PromptMatch | None) -> bool:
    """機器名の数え表に数える候補か（空白の形と、印のすぐ後にコマンドが続く形）。"""
    return found is not None and found.form in ("spaced", "attached")


def match_prompt(text: str) -> PromptMatch | None:
    """1行だけを見て、空白の形か角かっこの形のプロンプトなら返す（印のすぐ後にコマンドが続く形は返さない）。"""
    found = _candidate(text)
    return found if found is not None and found.form != "attached" else None


def detect_prompts(texts: Sequence[str]) -> tuple[PromptMatch | None, ...]:
    """1本のファイルの全部の行（読む用の文字）を見て、行ごとにプロンプトか（そうでなければ None）を返す。"""
    candidates = [_candidate(t) for t in texts]
    counts = Counter(c.device for c in candidates if c is not None and c.form in ("spaced", "attached"))
    return tuple(
        c if c is not None and (c.form != "attached" or counts[c.device] >= 2) else None for c in candidates
    )
