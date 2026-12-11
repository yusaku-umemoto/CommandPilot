"""シリアルのリンク（ADR-0058 決定4）。pyserial を直接使う。

開いただけでは何も送らない（ADR-0003 決定13）。書くのは `send`・`send_break` を呼ばれたときだけ。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

import serial

from commandpilot.terminal.link.errors import LinkClosed

_READ_ERRORS = (OSError, EOFError, serial.SerialException)

# ---- 開くときの設定（REQ-18。写し元に無い足し。ConvoyPilot へ返す候補。vendor.toml の serial_link.py の項） ----

DATA_BITS: Final = (7, 8)
STOP_BITS: Final = (1, 2)
PARITIES: Final = {
    "none": serial.PARITY_NONE,
    "even": serial.PARITY_EVEN,
    "odd": serial.PARITY_ODD,
    "mark": serial.PARITY_MARK,
    "space": serial.PARITY_SPACE,
}
FLOW_CONTROLS: Final = ("none", "rtscts", "xonxoff")  # DSR/DTR のフロー制御は使わない
WRITE_TIMEOUT: Final = 60.0  # 書く待ちの上限（秒。2026-12-09。CTS が落ちたまま・XOFF のままで、送りがいつまでも戻らないことを防ぐ。越えたら切断として扱う）
_BYTESIZES: Final = {7: serial.SEVENBITS, 8: serial.EIGHTBITS}
_STOPBITS: Final = {1: serial.STOPBITS_ONE, 2: serial.STOPBITS_TWO}


@dataclass(frozen=True)
class SerialSettings:
    """シリアルの設定（速度は別の引数）。既定は 8 ビット・パリティなし・ストップビット1・フロー制御なし・DTR オン・RTS オン。

    誤った値は `ValueError`。`dtr`・`rts` は開いたときの状態。`rtscts`（RTS/CTS）では RTS は機器との間で自動で
    切り替わるので、`rts` をオフにはできない。
    """

    data_bits: int = 8
    parity: str = "none"
    stop_bits: int = 1
    flow_control: str = "none"
    dtr: bool = True
    rts: bool = True

    def __post_init__(self) -> None:
        if isinstance(self.data_bits, bool) or self.data_bits not in DATA_BITS:
            raise ValueError(f"データビットが違う: {self.data_bits!r}（7・8 のどちらか）")
        if not isinstance(self.parity, str) or self.parity not in PARITIES:
            raise ValueError(f"パリティが違う: {self.parity!r}（{'・'.join(PARITIES)} のどれか）")
        if isinstance(self.stop_bits, bool) or self.stop_bits not in STOP_BITS:
            raise ValueError(f"ストップビットが違う: {self.stop_bits!r}（1・2 のどちらか）")
        if not isinstance(self.flow_control, str) or self.flow_control not in FLOW_CONTROLS:
            raise ValueError(f"フロー制御が違う: {self.flow_control!r}（{'・'.join(FLOW_CONTROLS)} のどれか）")
        for name in ("dtr", "rts"):
            if not isinstance(getattr(self, name), bool):
                raise ValueError(f"{name.upper()} は真偽で渡す: {getattr(self, name)!r}")
        if self.flow_control == "rtscts" and not self.rts:
            raise ValueError("フロー制御が RTS/CTS のとき、RTS はオフにできない（機器との間で自動で切り替わる）")


class SerialLink:
    """開いたシリアルのポート。`port` は `serial.Serial`（`socket://` などの URL のものも）。"""

    def __init__(self, port: serial.Serial) -> None:
        self._port = port
        self._closed = False
        self._ended = False  # 切断を見た（届いた分を返した後は LinkClosed）

    def __repr__(self) -> str:
        return f"SerialLink(closed={self._closed!r})"

    @classmethod
    def open(cls, device: str, baudrate: int, *, settings: SerialSettings | None = None) -> SerialLink:
        """ポートを開く。開けなければ pyserial の例外（`SerialException`・`OSError`・`ValueError`）をそのまま投げる。"""
        if settings is not None:
            return cls._open_with(device, baudrate, settings)
        port = serial.serial_for_url(device, baudrate=baudrate, bytesize=serial.EIGHTBITS,
                                     parity=serial.PARITY_NONE, stopbits=serial.STOPBITS_ONE)
        _set_write_timeout(port)
        return cls(port)

    @classmethod
    def _open_with(cls, device: str, baudrate: int, settings: SerialSettings) -> SerialLink:
        """設定を渡して開く。開かずに作り、DTR・RTS を決めてから開く（開いた瞬間の線の状態を決めるため）。

        RTS/CTS のときは RTS に触らない（機器との間で自動で切り替わる）。開けなければ pyserial の例外をそのまま投げる。
        """
        port = serial.serial_for_url(device, do_not_open=True, baudrate=baudrate,
                                     bytesize=_BYTESIZES[settings.data_bits], parity=PARITIES[settings.parity],
                                     stopbits=_STOPBITS[settings.stop_bits],
                                     rtscts=settings.flow_control == "rtscts",
                                     xonxoff=settings.flow_control == "xonxoff")
        port.dtr = settings.dtr
        if settings.flow_control != "rtscts":
            port.rts = settings.rts
        _set_write_timeout(port)
        port.open()
        return cls(port)

    @property
    def port(self) -> serial.Serial:
        return self._port

    def recv(self) -> bytes:
        """今届いている分を待たずに全部返す。切れたら、届いた分を返した後で `LinkClosed`。"""
        if self._closed or self._ended:
            raise LinkClosed("接続が切れた")
        chunks: list[bytes] = []
        try:
            while self._port.in_waiting > 0:
                data = self._port.read(self._port.in_waiting)
                if not data:
                    # 届いていると言いながら0バイトだったのは切れた印（届いた分を返した後は LinkClosed）
                    self._ended = True
                    break
                chunks.append(data)
        except _READ_ERRORS:
            self._ended = True
        data = b"".join(chunks)
        if data:
            return data
        if self._ended:
            raise LinkClosed("接続が切れた")
        return b""

    def send(self, data: bytes) -> None:
        if self._closed:
            raise LinkClosed("リンクは閉じている")
        self._port.write(data)
        self._port.flush()

    def send_break(self) -> None:
        if self._closed:
            raise LinkClosed("リンクは閉じている")
        self._port.send_break()

    def set_dtr(self, on: bool) -> None:
        """DTR をオン・オフする（REQ-18。人の操作だけが呼ぶ）。"""
        if self._closed:
            raise LinkClosed("リンクは閉じている")
        self._port.dtr = bool(on)

    def set_rts(self, on: bool) -> None:
        """RTS をオン・オフする（REQ-18。人の操作だけが呼ぶ）。RTS/CTS のフロー制御のときも、この部品は断らない（pyserial も断らず、線がそのまま変わる）。断るのは呼び出す側（セッション）の役目。"""
        if self._closed:
            raise LinkClosed("リンクは閉じている")
        self._port.rts = bool(on)

    def is_alive(self) -> bool:
        if self._closed or self._ended:
            return False
        try:
            return bool(self._port.is_open)
        except Exception:
            return False

    def close(self) -> None:
        """何も書かずに閉じる。何度呼んでもよく、例外を投げない。"""
        if self._closed:
            return
        self._closed = True
        try:
            self._port.close()
        except Exception:
            pass


def _set_write_timeout(port: serial.Serial) -> None:
    """書く待ちに上限を付ける（2026-12-09 の足し。付けられないポートの種類は、そのまま）。"""
    try:
        port.write_timeout = WRITE_TIMEOUT
    except (AttributeError, ValueError, serial.SerialException):
        pass
