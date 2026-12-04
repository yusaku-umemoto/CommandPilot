"""AI に渡す「乗り込める機器の一覧」を作る（REQ-79。ADR-0035・0036・0017・0018）。

AI が「Ubuntu へ SSH して調べて」と頼まれても、機器一覧にどんな機器があるかを知らなければ、依頼の機器へ乗り込めない。
そこで、依頼の整理（intake）と次の一手（next_step）に、乗り込める機器の一覧を、コードが作った文で渡す。

- 入れる機器：機器一覧のうち、今いる機器を除き、**フォルダの許可が次の両方を許している機器だけ**。①主の LLM のプロファイル（送信ゲートが乗り込みを許すのと同じ条件）、
  ②その部品を実際に送るプロファイル（役割ごとの送り先を決める仕組みが、呼ぶ前に決めたもの。主と同じなら①だけ）。乗り込めない機器は入れない。
- 1台ごとに渡すのは、名前・機種（Linux／Cisco IOS）・ホスト（登録のホスト。シリアルの機器は「シリアル」）だけ。
  ユーザー名・認証情報・ポート・踏み台・フォルダの名前は持たない。
- 並べ方：依頼の文に名前（かホスト）が出てくる機器を先に置き（大文字・小文字は区別しない）、残りは名前の順。上限で切っても、依頼の機器が残るようにするため。
- 上限（Claude の判断）：30台まで、一覧の行の文字数は合わせて3,000文字まで。超えた分は数えて「ほかに N 台」と書く。
- 部品を呼ぶたびに作り直す。

関所の伏せ字と送り先の許可は、渡した先（部品の入力。名前とホストは値として渡す）で当たる。ここは文字列を作るだけで、LLM も端末も知らない。
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Final

from commandpilot.parts.hop_list import HopDeviceItem
from commandpilot.settings.devices.model import KIND_SERIAL, Device

MAX_HOP_DEVICES: Final = 30  # Claude の判断（決定者に未確認）：一覧に載せる機器は30台まで
MAX_HOP_DEVICES_CHARS: Final = 3_000  # Claude の判断：一覧の行の文字数は合わせて3,000文字まで
SERIAL_HOST_TEXT: Final = "シリアル"

PLATFORM_TEXTS: Final = {"linux": "Linux", "cisco-ios": "Cisco IOS"}


HopDevice = HopDeviceItem  # 乗り込める機器1台（名前・機種・ホストの3つだけ。型は部品の層にある）


@dataclass(frozen=True)
class HopDeviceList:
    """乗り込める機器の一覧と、上限で載せなかった台数。"""

    devices: tuple[HopDevice, ...] = ()
    omitted: int = 0

    @property
    def total(self) -> int:
        return len(self.devices) + self.omitted

    @property
    def names(self) -> tuple[str, ...]:
        return tuple(item.name for item in self.devices)


EMPTY: Final = HopDeviceList()


def platform_text(platform: str) -> str:
    return PLATFORM_TEXTS.get(platform, platform)


def host_text(device: Device) -> str:
    return SERIAL_HOST_TEXT if device.kind == KIND_SERIAL else device.host


def line_length(item: HopDevice) -> int:
    """部品に渡す1行の長さ（「- 名前（機種・ホスト）」の形）。上限の数え方。"""
    return len(f"- {item.name}（{item.platform}・{item.host}）\n")


def _mentioned(device: Device, ask: str) -> bool:
    folded = ask.casefold()
    if not folded:
        return False
    if device.name.casefold() in folded:
        return True
    return device.kind != KIND_SERIAL and bool(device.host) and device.host.casefold() in folded


def build_hop_devices(
    devices: Iterable[Device],
    *,
    current: str,
    ask: str,
    allowed: Callable[[Device], bool],
    max_devices: int = MAX_HOP_DEVICES,
    max_chars: int = MAX_HOP_DEVICES_CHARS,
) -> HopDeviceList:
    """乗り込める機器の一覧を作る。``allowed(機器)`` は、その機器のフォルダが、主と部品の送り先の両方を許しているか。``current`` は今いる機器の名前（入れない）。"""
    eligible = [device for device in devices if device.name.casefold() != current.casefold() and allowed(device)]
    # 依頼の文に出てくる機器を先に（その中は名前の順）、残りも名前の順
    ordered = sorted(eligible, key=lambda device: (0 if _mentioned(device, ask) else 1, device.name.casefold(), device.name))
    kept: list[HopDevice] = []
    chars = 0
    for device in ordered:
        item = HopDevice(name=device.name, platform=platform_text(device.platform), host=host_text(device))
        size = line_length(item)
        if len(kept) >= max_devices or chars + size > max_chars:
            break
        kept.append(item)
        chars += size
    return HopDeviceList(tuple(kept), len(ordered) - len(kept))


__all__ = [
    "EMPTY",
    "MAX_HOP_DEVICES",
    "MAX_HOP_DEVICES_CHARS",
    "PLATFORM_TEXTS",
    "SERIAL_HOST_TEXT",
    "HopDevice",
    "HopDeviceList",
    "build_hop_devices",
    "host_text",
    "line_length",
    "platform_text",
]
