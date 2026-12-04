"""``serial ports`` の出力を書き出す。表と JSON の形だけを持ち、ポートを読む処理は持たない（REQ-18）。"""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import TYPE_CHECKING, Any

from commandpilot.cli.render import _dump

if TYPE_CHECKING:  # 型の注釈だけ。端末の部品（paramiko・pyserial も読む）は、このコマンドを使うときだけ読み込む（main.py の _serial）
    from commandpilot.terminal.link import SerialPortInfo

NO_PORTS: str = "シリアルのポートはありません"
_CONTROL = re.compile("[\\x00-\\x1f\\x7f-\\x9f\\u2028\\u2029]")


def _hex4(value: int | None) -> str | None:
    return None if value is None else f"{value:04x}"


def _plain(text: str) -> str:
    """機器やドライバが返す説明の中の制御文字は、端末を乱さないよう空白に直す。"""
    return _CONTROL.sub(" ", text).strip()


def render_ports(ports: Sequence[SerialPortInfo]) -> str:
    """1行に1つのポート：機器一覧のホストに書ける指定の案内の文、説明（ポート名の順）。"""
    if not ports:
        return NO_PORTS
    lines = []
    for port in ports:
        description = _plain(port.description)
        lines.append(f"{port.guide}  {description}".rstrip())
    return "\n".join(lines)


def render_ports_json(ports: Sequence[SerialPortInfo]) -> str:
    items: list[dict[str, Any]] = [
        {
            "device": port.device,
            "description": port.description,
            "vid": _hex4(port.vid),
            "pid": _hex4(port.pid),
            "serial_number": port.serial_number,
            "spec": port.spec,
            "guide": port.guide,
        }
        for port in ports
    ]
    return _dump({"ports": items})
