"""接続の失敗を「届かない」と「それ以外」に分ける（ADR-0036 決定1・2。REQ-67）。

AI がほかの機器を調べるとき、登録の経路（経路 A）で失敗したのが「届かない」なら、今の機器から乗り込む経路（経路 B）へ1回だけ
切り替えてよい。「それ以外」（知らない鍵・違う鍵・認証・鍵交換・バナー・転送の拒否・最初のプロンプトが出ない・分からないもの）では、
確かめの厳しい道で失敗したのを確かめの弱い道で逃げないために、止めて人に聞く。

写したファイル（terminal/link/errors.py）は直さず、元の例外の鎖（`__cause__`・`__context__`）をたどって分ける。
鎖は途中で捨てられることがある（`ssh_open.py` が段の例外を作るとき）ので、捨てる前に `classify_reach` で理由を分け、
段の例外の `reach` 欄に持たせる（`reach_of` で取り出す）。

理由の名前（`Reach.reason`）：
- 届かない：`timeout`（つなぐ時間切れ・踏み台の転送が時間内に開かない）・`refused`（接続を断られた）・`no_route`（網・ホストへの道が無い）・
  `dns`（名前を引けない）・`forward_connect_failed`（踏み台からの転送が Connect failed）
- それ以外：`host_key_unknown`・`host_key_changed`・`auth`・`kex`・`banner`・`forward_prohibited`・`no_prompt`・`other`
"""

from __future__ import annotations

import errno
import socket
from dataclasses import dataclass
from typing import Final

from commandpilot.terminal.errors import HostKeyMismatch, LoginFailed
from commandpilot.terminal.link import ssh_kinds
from commandpilot.terminal.link.errors import exception_chain
from commandpilot.terminal.link.ssh_kinds import no_valid_connection_errors, ssh_kind

# 届かない理由
TIMEOUT: Final = "timeout"
REFUSED: Final = "refused"
NO_ROUTE: Final = "no_route"
DNS: Final = "dns"
FORWARD_CONNECT_FAILED: Final = "forward_connect_failed"
# それ以外の理由
HOST_KEY_UNKNOWN: Final = "host_key_unknown"
HOST_KEY_CHANGED: Final = "host_key_changed"
AUTH: Final = "auth"
KEX: Final = "kex"
BANNER: Final = "banner"
FORWARD_PROHIBITED: Final = "forward_prohibited"
NO_PROMPT: Final = "no_prompt"
OTHER: Final = "other"

UNREACHABLE_REASONS: Final = (TIMEOUT, REFUSED, NO_ROUTE, DNS, FORWARD_CONNECT_FAILED)
STOP_REASONS: Final = (HOST_KEY_UNKNOWN, HOST_KEY_CHANGED, AUTH, KEX, BANNER, FORWARD_PROHIBITED, NO_PROMPT, OTHER)

# 「それ以外」に当たる paramiko の例外の種類（link/ssh_kinds.py の名前は、ここの理由の名前と同じ）
_STOP_KINDS: Final = (HOST_KEY_CHANGED, HOST_KEY_UNKNOWN, AUTH, KEX, BANNER, FORWARD_PROHIBITED)

_NO_ROUTE_ERRNOS = (errno.ENETUNREACH, errno.EHOSTUNREACH, errno.EHOSTDOWN)

REASON_TEXTS: Final = {
    TIMEOUT: "接続の時間切れ",
    REFUSED: "接続を断られた",
    NO_ROUTE: "網やホストへの道が無い",
    DNS: "名前を引けない",
    FORWARD_CONNECT_FAILED: "踏み台からの転送が Connect failed で返った",
    HOST_KEY_UNKNOWN: "知らないホストキー",
    HOST_KEY_CHANGED: "違うホストキー",
    AUTH: "認証の失敗",
    KEX: "鍵交換の方式が合わない",
    BANNER: "SSH のバナーが来ない",
    FORWARD_PROHIBITED: "踏み台が転送を断った（administratively prohibited）",
    NO_PROMPT: "最初のプロンプトが出ない",
    OTHER: "分からない失敗",
}


@dataclass(frozen=True)
class Reach:
    """接続の失敗の見分け。`unreachable` が真なら「届かない」（経路 B へ進んでよい）。`reason` は理由の名前（上の定数）。"""

    reason: str
    unreachable: bool

    @property
    def text(self) -> str:
        return REASON_TEXTS.get(self.reason, self.reason)


def make_reach(reason: str) -> Reach:
    """理由の名前から見分けの結果を作る（届かないかは名前で決まる）。"""
    return Reach(reason, reason in UNREACHABLE_REASONS)


def classify_reach(exc: BaseException) -> Reach:
    """失敗の例外を「届かない」か「それ以外」に分ける。元の例外の鎖をたどる。段の例外など `reach` 欄を持つ例外は、その値を使う。"""
    carried = reach_of(exc)
    if carried is not None:
        return carried
    return make_reach(_classify_chain(exc))


def reach_of(exc: BaseException) -> Reach | None:
    """例外（段の例外・開く道具の失敗）が持っている見分けの結果。持っていなければ None。"""
    value = getattr(exc, "reach", None)
    return value if isinstance(value, Reach) else None


def _classify_chain(exc: BaseException) -> str:
    chain = list(exception_chain(exc))
    # 1) 先に「それ以外」の印を見る（バナーが来ないは、中に時間切れを包んでいても、届かないには入れない）
    for linked in chain:
        if isinstance(linked, HostKeyMismatch):
            return HOST_KEY_UNKNOWN if linked.expected_fingerprint is None else HOST_KEY_CHANGED
        if isinstance(linked, LoginFailed):
            return AUTH
        kind = ssh_kind(linked)
        if kind in _STOP_KINDS:
            return kind  # type: ignore[return-value]
    # 2) 届かない
    for linked in chain:
        kind = ssh_kind(linked)
        if kind == ssh_kinds.FORWARD_CONNECT_FAILED:
            return FORWARD_CONNECT_FAILED
        if kind == ssh_kinds.CHANNEL_TIMEOUT:
            return TIMEOUT
        inner_errors = no_valid_connection_errors(linked)
        if inner_errors is not None:
            inner = _classify_no_valid(inner_errors)
            if inner is not None:
                return inner
            continue
        simple = _classify_simple(linked)
        if simple is not None:
            return simple
    return OTHER


def _classify_simple(exc: BaseException) -> str | None:
    if isinstance(exc, socket.gaierror):
        return DNS
    if isinstance(exc, (socket.timeout, TimeoutError)):
        return TIMEOUT
    if isinstance(exc, ConnectionRefusedError) or getattr(exc, "errno", None) == errno.ECONNREFUSED:
        return REFUSED
    if getattr(exc, "errno", None) in _NO_ROUTE_ERRNOS:
        return NO_ROUTE
    return None


def _classify_no_valid(errors: tuple[BaseException, ...]) -> str | None:
    """paramiko の `NoValidConnectionsError` は、アドレスごとの失敗を持つ。1つずつ見て、全部が届かないなら届かない。"""
    reasons: list[str] = []
    for inner in errors:
        simple = _classify_simple(inner)
        if simple is None:
            return None
        reasons.append(simple)
    return reasons[0] if reasons else None


__all__ = [
    "AUTH", "BANNER", "DNS", "FORWARD_CONNECT_FAILED", "FORWARD_PROHIBITED", "HOST_KEY_CHANGED", "HOST_KEY_UNKNOWN",
    "KEX", "NO_PROMPT", "NO_ROUTE", "OTHER", "REASON_TEXTS", "REFUSED", "STOP_REASONS", "TIMEOUT",
    "UNREACHABLE_REASONS", "Reach", "classify_reach", "make_reach", "reach_of",
]
