"""シリアルの設定（データビット・パリティ・ストップビット・フロー制御・DTR・RTS）が pyserial のポートに渡る（REQ-18）。

`loop://`（pyserial の折り返しのポート。外へ出ない）で確かめる。値はすべて架空。
"""

from __future__ import annotations

import pytest
import serial

from commandpilot.terminal.errors import Unreachable
from commandpilot.terminal.link import LinkChannel, LinkClosed, SerialLink, SerialSettings
from commandpilot.terminal.link import serial_link as serial_link_module
from commandpilot.terminal.sendport import KIND_INPUT_DROPPED, KIND_SIGNAL
from commandpilot.terminal.session import SerialTarget, SshTarget, open_session
from tests.terminal.fakes import EventLog, make_session, wait_until

LOOP = "loop://"


def open_link(**kwargs) -> SerialLink:
    return SerialLink.open(LOOP, 115200, settings=SerialSettings(**kwargs))


# ---- 設定が pyserial のポートに渡る ----


@pytest.mark.parametrize(("word", "expected"), [
    ("none", serial.PARITY_NONE), ("even", serial.PARITY_EVEN), ("odd", serial.PARITY_ODD),
    ("mark", serial.PARITY_MARK), ("space", serial.PARITY_SPACE),
])
def test_each_parity_reaches_the_port(word: str, expected: str):
    link = open_link(parity=word)
    try:
        assert link.port.parity == expected
        assert link.port.baudrate == 115200
    finally:
        link.close()


@pytest.mark.parametrize("stop_bits", [1, 2])
def test_stop_bits_reach_the_port(stop_bits: int):
    link = open_link(stop_bits=stop_bits)
    try:
        assert link.port.stopbits == stop_bits
    finally:
        link.close()


@pytest.mark.parametrize("data_bits", [7, 8])
def test_data_bits_reach_the_port(data_bits: int):
    link = open_link(data_bits=data_bits)
    try:
        assert link.port.bytesize == data_bits
    finally:
        link.close()


@pytest.mark.parametrize(("flow", "rtscts", "xonxoff"), [
    ("none", False, False), ("rtscts", True, False), ("xonxoff", False, True),
])
def test_each_flow_control_reaches_the_port(flow: str, rtscts: bool, xonxoff: bool):
    link = open_link(flow_control=flow)
    try:
        assert (link.port.rtscts, link.port.xonxoff) == (rtscts, xonxoff)
        assert link.port.dsrdtr is False  # DSR/DTR のフロー制御は使わない
    finally:
        link.close()


@pytest.mark.parametrize(("dtr", "rts"), [(True, True), (True, False), (False, True), (False, False)])
def test_dtr_and_rts_open_states_reach_the_port(dtr: bool, rts: bool):
    link = open_link(dtr=dtr, rts=rts)
    try:
        assert (link.port.dtr, link.port.rts) == (dtr, rts)
    finally:
        link.close()


def test_rts_is_left_alone_with_rtscts(monkeypatch):
    """RTS/CTS のときは RTS に触らない（機器との間で自動で切り替わる）。"""
    touched: list[bool] = []
    real = serial.Serial.rts.fset  # type: ignore[attr-defined]

    def spy(self, value):
        touched.append(value)
        real(self, value)

    monkeypatch.setattr(serial.Serial, "rts", serial.Serial.rts.setter(spy))  # type: ignore[attr-defined]
    link = open_link(flow_control="rtscts")
    try:
        assert touched == []
    finally:
        link.close()


def test_the_defaults_are_9600_8n1_without_flow_control_and_dtr_rts_on():
    settings = SerialSettings()
    assert (settings.data_bits, settings.parity, settings.stop_bits, settings.flow_control, settings.dtr,
            settings.rts) == (8, "none", 1, "none", True, True)
    link = SerialLink.open(LOOP, 9600, settings=settings)
    try:
        port = link.port
        assert (port.bytesize, port.parity, port.stopbits, port.rtscts, port.xonxoff, port.dtr, port.rts) == (
            8, "N", 1, False, False, True, True)
    finally:
        link.close()


def test_without_settings_the_source_8n1_is_used():
    """settings を渡さなければ、写し元と同じ 8N1・フロー制御なし（DTR・RTS は pyserial の既定のまま）。"""
    link = SerialLink.open(LOOP, 9600)
    try:
        port = link.port
        assert (port.baudrate, port.bytesize, port.parity, port.stopbits, port.rtscts, port.xonxoff) == (
            9600, 8, "N", 1, False, False)
    finally:
        link.close()


# ---- 誤った値は、開く前に ValueError（pyserial を呼ばない） ----


@pytest.mark.parametrize("kwargs", [
    {"data_bits": 5}, {"data_bits": 6}, {"data_bits": 9}, {"data_bits": True}, {"data_bits": "8"},
    {"parity": "even-ish"}, {"parity": "EVEN"}, {"parity": None}, {"parity": ["none"]},
    {"stop_bits": 0}, {"stop_bits": 3}, {"stop_bits": 1.5}, {"stop_bits": True},
    {"flow_control": "dsrdtr"}, {"flow_control": "RTSCTS"}, {"flow_control": None},
    {"dtr": 1}, {"dtr": "on"}, {"rts": None},
    {"flow_control": "rtscts", "rts": False},
])
def test_wrong_values_are_value_errors_before_opening(kwargs, monkeypatch):
    def must_not_open(*_args, **_kwargs):
        raise AssertionError("pyserial を呼んではいけない")

    monkeypatch.setattr(serial_link_module.serial, "serial_for_url", must_not_open)
    with pytest.raises(ValueError):
        SerialSettings(**kwargs)
    with pytest.raises(ValueError):
        SerialTarget(LOOP, 9600, **kwargs)


def test_a_target_with_wrong_values_fails_before_any_connection(monkeypatch):
    def must_not_open(*_args, **_kwargs):
        raise AssertionError("開いてはいけない")

    monkeypatch.setattr(SerialLink, "open", must_not_open)
    with pytest.raises(ValueError):
        open_session(SerialTarget(LOOP, 9600, parity="bad"))


# ---- セッションを通して開く ----


def test_open_session_passes_the_target_settings_to_the_port():
    target = SerialTarget(LOOP, 19200, data_bits=7, parity="even", stop_bits=2, flow_control="xonxoff",
                          dtr=False, rts=False)
    session = open_session(target)
    try:
        port = session._channel.link.port
        assert (port.baudrate, port.bytesize, port.parity, port.stopbits, port.xonxoff, port.dtr, port.rts) == (
            19200, 7, "E", 2, True, False, False)
        assert (session.dtr, session.rts) == (False, False)
        assert (session.serial_device, session.serial_port) == (LOOP, LOOP)
    finally:
        session.close()


def test_open_failure_with_settings_is_unreachable(monkeypatch):
    def broken(*_args, **_kwargs):
        raise serial.SerialException("could not open port")

    monkeypatch.setattr(serial_link_module.serial, "serial_for_url", broken)
    with pytest.raises(Unreachable) as caught:
        open_session(SerialTarget(LOOP, 9600, parity="odd"))
    assert caught.value.reason == "connect_failed"


def test_a_busy_port_is_reported_as_in_use(monkeypatch):
    """2つのソフトで同じ COM を開いたときの「使用中」（Windows の確認機で実機を確かめる。ここは errno の形だけ）。"""
    import errno

    def busy(*_args, **_kwargs):
        raise serial.SerialException(errno.EBUSY, "port busy")

    monkeypatch.setattr(serial_link_module.serial, "serial_for_url", busy)
    with pytest.raises(Unreachable) as caught:
        open_session(SerialTarget(LOOP, 9600))
    assert caught.value.reason == "com_port_busy"


# ---- 接続中の DTR・RTS の切り替え ----


def test_set_dtr_and_rts_reach_the_port_and_are_reported():
    session = open_session(SerialTarget(LOOP, 9600))
    events = EventLog()
    session.add_event_handler(events)
    session.start()
    try:
        port = session._channel.link.port
        session.set_dtr(False)
        assert wait_until(lambda: port.dtr is False)
        session.set_rts(False)
        assert wait_until(lambda: port.rts is False)
        session.set_dtr(True)
        session.set_rts(True)
        assert wait_until(lambda: port.dtr is True and port.rts is True)
        assert wait_until(lambda: events.count(KIND_SIGNAL) == 4)
        assert [e.reason for e in events.of(KIND_SIGNAL)] == ["dtr_off", "rts_off", "dtr_on", "rts_on"]
        assert (session.dtr, session.rts) == (True, True)
    finally:
        session.close()


def test_dtr_and_rts_are_value_errors_when_not_serial():
    session, _link, _events = make_session(kind="telnet")
    try:
        with pytest.raises(ValueError):
            session.set_dtr(True)
        with pytest.raises(ValueError):
            session.set_rts(False)
        assert (session.dtr, session.rts) == (None, None)
    finally:
        session.close()


def test_rts_cannot_be_switched_with_rtscts():
    session = open_session(SerialTarget(LOOP, 9600, flow_control="rtscts"))
    session.start()
    try:
        with pytest.raises(ValueError):
            session.set_rts(False)
        session.set_dtr(False)  # DTR は切り替えられる
        assert wait_until(lambda: session._channel.link.port.dtr is False)
    finally:
        session.close()


def test_the_link_refuses_dtr_when_closed():
    link = open_link()
    link.close()
    with pytest.raises(LinkClosed):
        link.set_dtr(False)
    with pytest.raises(LinkClosed):
        link.set_rts(False)


def test_the_channel_refuses_dtr_for_ssh_and_when_closed():
    from commandpilot.terminal.errors import ChannelClosed, NotSupported
    from tests.terminal.fakes import FakeLink

    channel = LinkChannel("ssh", FakeLink(), "utf-8")
    with pytest.raises(NotSupported):
        channel.set_dtr(True)
    serial_channel = LinkChannel("serial", FakeLink(), "utf-8")
    serial_channel.close()
    with pytest.raises(ChannelClosed):
        serial_channel.set_rts(True)


def test_a_failing_line_change_is_reported_as_a_disconnect():
    session, link, events = make_session(kind="serial")
    link.line_error = OSError("gone")
    try:
        session.set_dtr(False)
        assert wait_until(lambda: events.count("closed", "disconnected") == 1)
        assert events.count(KIND_INPUT_DROPPED) >= 1
    finally:
        session.close()


def test_serial_only_fields_are_not_accepted_for_ssh_targets():
    # SSH の接続先には、シリアルの設定の欄そのものが無い
    with pytest.raises(TypeError):
        SshTarget("192.0.2.10", "user", parity="even")  # type: ignore[call-arg]
