"""シリアルの速度を自動で探す（2026-11-20。CommandPilot が書いた。写し元に無い）。

よく使う速度で順にポートを開き、Enter（CR）を1回だけ送って、返ってきた文字が読める速度を探す。
人が画面のボタンを押したときだけ動かす（AI は使わない）。送るのは CR の1バイトだけ。ほかは何も送らない。

- 返ってきた文字のうち、表示できる文字（ASCII の表示できる文字・CR・LF・タブ）の割合で読めるかを決める
- 速度が合っていないと、文字化け（表示できない文字の並び）か、何も返らないことが多い
- 何も返らない機器（Enter に何も答えない機器）は、どの速度でも決められない
"""

from __future__ import annotations

import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any, Final

import serial

from commandpilot.terminal.link.serial_link import _BYTESIZES, _STOPBITS, PARITIES

COMMON_SPEEDS: Final = (9600, 115200, 19200, 38400, 57600, 4800, 2400, 1200)
WAIT_SECONDS: Final = 0.8  # Enter を送ってから、答えを待つ秒
READ_LIMIT: Final = 1024
READABLE_RATIO: Final = 0.9  # 表示できる文字の割合がこれ以上なら読める
MIN_CHARS: Final = 2  # これより短い答えは決め手にしない


@dataclass(frozen=True)
class SpeedTry:
    speed: int
    received: int  # 受け取ったバイトの数
    readable_ratio: float  # 表示できる文字の割合（受け取らなければ 0）
    readable: bool
    error: str = ""  # 開けなかったときの理由（型の名前だけ）


def _readable_ratio(data: bytes) -> float:
    if not data:
        return 0.0
    good = sum(1 for byte in data if 32 <= byte < 127 or byte in (9, 10, 13))
    return good / len(data)


def probe_speeds(device: str, *, speeds: Sequence[int] = COMMON_SPEEDS, data_bits: int = 8, parity: str = "none", stop_bits: int = 1,
                 wait: float = WAIT_SECONDS, opener: Callable[..., Any] = serial.Serial,
                 sleep: Callable[[float], None] = time.sleep) -> list[SpeedTry]:
    """速度ごとに開いて CR を1回送り、答えの読めかたを返す。開けない（使用中など）ときは、その速度の error に理由を入れる。"""
    results: list[SpeedTry] = []
    for speed in speeds:
        try:
            port = opener(port=device, baudrate=speed, bytesize=_BYTESIZES[data_bits], parity=PARITIES[parity],
                          stopbits=_STOPBITS[stop_bits], timeout=0, write_timeout=1)
        except (OSError, serial.SerialException, ValueError) as exc:
            results.append(SpeedTry(speed, 0, 0.0, False, type(exc).__name__))
            if isinstance(exc, (OSError, serial.SerialException)) and "busy" in str(exc).lower():
                break  # 使用中なら、ほかの速度でも開けない
            continue
        try:
            port.reset_input_buffer()
            port.write(b"\r")
            sleep(wait)
            data = port.read(READ_LIMIT)
        except (OSError, serial.SerialException) as exc:
            results.append(SpeedTry(speed, 0, 0.0, False, type(exc).__name__))
            continue
        finally:
            try:
                port.close()
            except (OSError, serial.SerialException):
                pass
        ratio = _readable_ratio(data)
        results.append(SpeedTry(speed, len(data), ratio, len(data) >= MIN_CHARS and ratio >= READABLE_RATIO))
    return results


def best_speed(tries: Sequence[SpeedTry]) -> int | None:
    """読めた速度のうち、表示できる文字の割合が一番高いもの（同じなら、多く受け取ったもの）。読めた速度が無ければ None。"""
    readable = [item for item in tries if item.readable]
    if not readable:
        return None
    return max(readable, key=lambda item: (item.readable_ratio, item.received)).speed
