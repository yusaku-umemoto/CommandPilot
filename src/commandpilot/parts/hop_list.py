"""部品に渡す「乗り込める機器の一覧」の型と、区切りの文の作り方（REQ-79。依頼の整理 版5・次の一手 版9 が使う）。

一覧は、流れ（``flows/hop_devices.py``）がコードで作る。機器1台につき、名前・機種（Linux／Cisco IOS の決まった文）・ホスト（登録のホスト。
シリアルの機器は「シリアル」）の3つだけ。ユーザー名・認証情報・ポート・踏み台・フォルダの名前は、この型に欄が無い（渡せない）。

区切りの文は、整形の文（部品が決めた固定の文字）と値（``Value``）に分けて作る。名前とホストは値なので、関所が整形の前に1つずつ伏せ字にかける。
端末・作業記録・伏せ字は知らない。
"""

from __future__ import annotations

from collections.abc import Sequence

from pydantic import BaseModel

from commandpilot.llm.gateway import Value

BLOCK_HOP_DEVICES = "乗り込める機器"
HOP_DEVICES_LEAD = "名前（機種・ホスト）"


class HopDeviceItem(BaseModel):
    """乗り込める機器1台。部品に渡す3つだけ。"""

    name: str
    platform: str  # Linux・Cisco IOS
    host: str  # 登録のホスト。シリアルの機器は「シリアル」


def device_lines(devices: Sequence[HopDeviceItem], omitted: int) -> list[str | Value]:
    """一覧の行（「- 名前（機種・ホスト）」）と、「ほかに N 台」。先頭の改行つき（区切りの本文の後ろに続けて置く）。"""
    pieces: list[str | Value] = []
    for item in devices:
        pieces.extend(("\n- ", Value(item.name), f"（{item.platform}・", Value(item.host), "）"))
    if omitted > 0:
        pieces.append(f"\nほかに {omitted} 台")
    return pieces


__all__ = ["BLOCK_HOP_DEVICES", "HOP_DEVICES_LEAD", "HopDeviceItem", "device_lines"]
