"""接続が切れるおそれ：管理の経路に触るかを見る（ADR-0014 決定3。Linux の分だけ。REQ-36）。

管理の経路（接続元の IP とそこへの IF・ゲートウェイ）は引数で受け取る。調べる処理（``ss`` の出力を読むなど）はここには無い（REQ-37）。
分かっているとき：コマンドの語が、その IF の名前・接続元のアドレス・ゲートウェイのどれかを含めば「触る」。
分からないとき：IF・経路・ファイアウォールに触る変更は全部この印（安全側）。
"""

from __future__ import annotations

import ipaddress
from collections.abc import Iterable

from commandpilot.safety.classify.types import ManagementPath


def _address(text: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    try:
        return ipaddress.ip_address(text.split("/", 1)[0].strip("[]"))
    except ValueError:
        return None


def touches_management(words: Iterable[str], management: ManagementPath) -> bool:
    """語のどれかが、管理の IF・アドレス・ゲートウェイに当たるか。分からないときは、触るとして扱う（安全側）。"""
    if not management.known:
        return True
    known = {address for address in (_address(text) for text in (*management.addresses, management.gateway or "")) if address}
    for word in words:
        for candidate in {word, word.split("=", 1)[-1]}:
            if management.interface and candidate == management.interface:
                return True
            parsed = _address(candidate)
            if parsed is not None and parsed in known:
                return True
    return False
