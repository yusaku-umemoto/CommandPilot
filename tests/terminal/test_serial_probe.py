"""シリアルの速度を自動で探す（2026-11-20）。偽のポートで。送るのは CR の1バイトだけ。"""

from __future__ import annotations

from commandpilot.terminal.link.serial_probe import best_speed, probe_speeds


class _FakePort:
    """9600 のときだけ読める答えを返す偽のポート。ほかの速度では文字化け。"""

    sent: list[bytes] = []

    def __init__(self, *, port: str, baudrate: int, **_: object) -> None:
        self.baudrate = baudrate

    def reset_input_buffer(self) -> None:
        pass

    def write(self, data: bytes) -> int:
        _FakePort.sent.append(data)
        return len(data)

    def read(self, size: int) -> bytes:
        return b"\r\nswitch01>" if self.baudrate == 9600 else bytes([0xFE, 0x80, 0x00, 0xE7, 0x9F])

    def close(self) -> None:
        pass


def test_the_readable_speed_is_found_and_only_cr_is_sent() -> None:
    _FakePort.sent = []
    tries = probe_speeds("COM9", speeds=(115200, 9600, 19200), opener=_FakePort, sleep=lambda _s: None)
    assert best_speed(tries) == 9600
    assert set(_FakePort.sent) == {b"\r"} and len(_FakePort.sent) == 3


def test_no_answer_means_no_speed() -> None:
    class Silent(_FakePort):
        def read(self, size: int) -> bytes:
            return b""

    assert best_speed(probe_speeds("COM9", speeds=(9600, 115200), opener=Silent, sleep=lambda _s: None)) is None


def test_a_port_that_cannot_open_is_reported() -> None:
    def opener(**_: object) -> object:
        raise OSError("Resource busy")

    tries = probe_speeds("COM9", speeds=(9600, 115200), opener=opener, sleep=lambda _s: None)
    assert tries[0].error == "OSError" and len(tries) == 1 and best_speed(tries) is None
