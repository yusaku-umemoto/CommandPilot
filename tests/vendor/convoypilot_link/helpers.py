"""写した接続の部品のテストの小さな部品（ConvoyPilot の tests/drivers/connection/helpers.py から `read_until_closed` だけを写した）。"""

from __future__ import annotations

import time

from commandpilot.terminal.errors import ChannelClosed


def read_until_closed(channel, timeout: float = 10.0) -> str:
    """`ChannelClosed` まで読んだ文字列を返す。"""
    text = ""
    deadline = time.monotonic() + timeout
    while True:
        if time.monotonic() > deadline:
            raise AssertionError(f"切断が届かない（届いた分：{text!r}）")
        try:
            text += channel.read()
        except ChannelClosed:
            return text
        time.sleep(0.01)
