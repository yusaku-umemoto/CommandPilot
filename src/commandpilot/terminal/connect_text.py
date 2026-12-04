"""つなげなかった理由を、人が次に何を確かめればよいか分かる文にする（2026-11-20）。

写し元の接続の部品（terminal/link/。ConvoyPilot の写し）は「接続できない（OSError）」のような文を作る。写しは直さず、
CommandPilot の側で、元の例外をたどって文を差し替える。
"""

from __future__ import annotations

import errno
import socket
from typing import Final

from commandpilot.terminal.link import ssh_kinds
from commandpilot.terminal.link.ssh_kinds import ssh_kind

OLD_PREFIX: Final = "接続できない（"
NOT_REACHED_HEAD: Final = "機器に届きません。"  # 経路が無い・相手が見つからない（しばらく通信していない相手への最初の1回で出ることがある）


def is_not_reached(exc: BaseException) -> bool:
    """つながる前に「機器に届きません」で止まったか（何も送っていない段階。1回だけつなぎ直してよい）。"""
    return NOT_REACHED_HEAD in str(exc) or any(
        getattr(linked, "errno", None) in (errno.EHOSTUNREACH, errno.ENETUNREACH, errno.EHOSTDOWN) for linked in _chain(exc))


def _chain(exc: BaseException):  # noqa: ANN202
    seen: set[int] = set()
    work: list[BaseException] = [exc]
    while work:
        item = work.pop(0)
        if id(item) in seen:
            continue
        seen.add(id(item))
        yield item
        for linked in (item.__cause__, item.__context__):
            if linked is not None:
                work.append(linked)


def describe_connect_error(exc: BaseException) -> str:
    """つなげなかった理由の文（例外の型の名前は括弧で添える）。分からなければ今までの「接続できない（型）」。"""
    chain = list(_chain(exc))
    for linked in chain:  # バナーが来ない（中に時間切れを包んでいても、こちらを先に言う）・踏み台の転送の失敗（REQ-67）
        name = type(linked).__name__
        kind = ssh_kind(linked)
        if kind == ssh_kinds.BANNER:
            return f"SSH のバナーが届きません。相手が SSH の機器か、ポートの番号を確認してください（{name}）"
        if kind == ssh_kinds.FORWARD_PROHIBITED:
            return f"踏み台が、この行き先への転送を断りました。踏み台の転送の許可と、登録した行き先を確認してください（{name}）"
        if kind == ssh_kinds.FORWARD_CONNECT_FAILED:
            return f"踏み台から行き先へつなげませんでした（Connect failed）。行き先のアドレスとポート、踏み台からの経路を確認してください（{name}）"
        if kind == ssh_kinds.CHANNEL_TIMEOUT:
            return f"踏み台からの転送が時間内に開きませんでした。行き先のアドレスと、踏み台からの経路を確認してください（{name}）"
    for linked in chain:
        name = type(linked).__name__
        if isinstance(linked, socket.gaierror):
            return f"ホスト名が見つかりません。名前の綴りか DNS を確認してください（{name}）"
        if isinstance(linked, (socket.timeout, TimeoutError)):
            return f"応答がありません。機器の電源・IP アドレス・途中のファイアウォールを確認してください（{name}）"
        if isinstance(linked, ConnectionRefusedError) or getattr(linked, "errno", None) == errno.ECONNREFUSED:
            return f"接続を断られました。ポートの番号と、機器の SSH・Telnet が動いているかを確認してください（{name}）"
        if getattr(linked, "errno", None) in (errno.EHOSTUNREACH, errno.ENETUNREACH, errno.EHOSTDOWN):
            return f"{NOT_REACHED_HEAD}機器の電源・IP アドレス・ネットワークの接続状態を確認してください（{name}）"
    return f"{OLD_PREFIX}{type(exc).__name__}）"


# 写し元（terminal/link/）が作る文のうち、画面に出るものの言い換え（写しの文は契約テストが固定しているので直さず、画面に出す側で差し替える。REQ-64）
COPIED_PHRASES: Final = (
    ("SSH の鍵交換の方式が合わない（機器が出した方式：", "SSH の鍵交換方式が一致しない（機器が提示した方式："),
    ("SSH のホスト鍵が記録と違う", "SSH ホストキーが登録済みのものと異なる"),
    ("SSH のホスト鍵が記録にない", "SSH ホストキーが未登録"),
    (" の USB シリアルの変換器が見つかりません。今つながっている変換器:", " の USB シリアル変換器が見つかりません。現在接続されている変換器:"),
)


def screen_text(message: str) -> str:
    """写し元の文を、画面に出す言葉に直す（該当する言い回しだけ。ほかはそのまま）。"""
    for old, new in COPIED_PHRASES:
        message = message.replace(old, new)
    return message


def better_message(message: str, exc: BaseException) -> str:
    """写し元が作った「接続できない（…）」の文だけを、分かる文に差し替える。そのほかの文は、言い回しだけ画面の言葉に直す。"""
    if not message.startswith(OLD_PREFIX):
        return screen_text(message)
    better = describe_connect_error(exc)
    return message if better.startswith(OLD_PREFIX) else better
