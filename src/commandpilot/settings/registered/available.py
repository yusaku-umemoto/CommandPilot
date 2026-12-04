"""機器ごとの「使える登録コマンド」と、どこから来たかを決める（REQ-26。ADR-0027 決定3）。

機器のフォルダを最上位からたどって、全体の一覧（commands.toml）に重ねる。同じ名前（大文字・小文字を区別しない）は
「近いフォルダ → 遠いフォルダ → 全体」の順に勝つ。各件に出どころ（全体か、フォルダのパス）を付ける。隠れた件にも
「どの出どころの件に隠れたか」を付けて返す。機器が無ければ（その場で打った接続・CLI で機器を指定しないとき）全体の一覧だけ。
フォルダの一覧は、兄弟のフォルダへは漏れない（その機器の入っているフォルダの鎖だけを見る）。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

from commandpilot.settings.devices.model import Device, DeviceList, folder_text
from commandpilot.settings.registered.model import RegisteredCommand, name_key

ORIGIN_GLOBAL: Final = "全体"


@dataclass(frozen=True)
class AvailableCommand:
    command: RegisteredCommand
    origin: str  # 「全体」か、フォルダのパス（東京/本社）
    is_global: bool
    hidden_by: str | None = None  # 隠れた件のとき、勝った件の出どころ

    @property
    def hidden(self) -> bool:
        return self.hidden_by is not None


@dataclass(frozen=True)
class Available:
    """使える一覧。``visible`` は勝った件（全体が先、近いフォルダが後）、``hidden`` は同じ名前の近い件に隠れた件。"""

    visible: tuple[AvailableCommand, ...]
    hidden: tuple[AvailableCommand, ...]

    def find(self, name: str) -> AvailableCommand | None:
        key = name_key(name)
        return next((item for item in self.visible if name_key(item.command.name) == key), None)


def available_for(global_commands: Sequence[RegisteredCommand], devices: DeviceList | None,
                  device: Device | None) -> Available:
    """機器（``device``）で使える一覧。``device`` が無ければ全体だけ。機器のフォルダが木に無ければ全体だけ。"""
    layers: list[tuple[str, bool, Sequence[RegisteredCommand]]] = [(ORIGIN_GLOBAL, True, tuple(global_commands))]
    if device is not None and devices is not None:
        chain = devices.chain(device.folder)
        if chain is not None:
            for depth, folder in enumerate(chain, start=1):
                layers.append((folder_text(device.folder[:depth]), False, folder.commands))
    winner: dict[str, int] = {}
    for index, (_origin, _is_global, commands) in enumerate(layers):
        for command in commands:
            winner[name_key(command.name)] = index
    visible: list[AvailableCommand] = []
    hidden: list[AvailableCommand] = []
    for index, (origin, is_global, commands) in enumerate(layers):
        for command in commands:
            won = winner[name_key(command.name)]
            if won == index:
                visible.append(AvailableCommand(command, origin, is_global))
            else:
                hidden.append(AvailableCommand(command, origin, is_global, hidden_by=layers[won][0]))
    return Available(tuple(visible), tuple(hidden))
