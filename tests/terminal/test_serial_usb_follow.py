"""USB の抜き差しの追従（REQ-18）：機器一覧のホストが `usb:VID:PID:シリアル番号` のとき、開くたびに今のポート名を引く。

一覧は `serial_device._comports` を差し替える（本物の `comports()` は呼ばない）。ポートは `loop://` で開く。値はすべて架空。
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from commandpilot.terminal.connect_text import screen_text
from commandpilot.terminal.errors import Unreachable
from commandpilot.terminal.link import SerialLink, serial_device
from commandpilot.terminal.link.serial_device import (
    SerialPortListError,
    ambiguous_message,
    not_found_message,
    resolve_serial_device,
    usb_device_present,
)
from commandpilot.terminal.sendport import KIND_CLOSED
from commandpilot.terminal.session import SerialTarget, open_session
from tests.terminal.fakes import EventLog, wait_until

USB = "usb:0403:6001:EXAMPLE01"


def port(device: str, *, vid: int | None = 0x0403, pid: int | None = 0x6001,
         serial_number: str | None = "EXAMPLE01", description: str = "USB Serial Port"):
    return SimpleNamespace(device=device, vid=vid, pid=pid, serial_number=serial_number, description=description)


class Listing:
    """今つながっているポートの偽の一覧。テストが中身を入れ替える。"""

    def __init__(self, monkeypatch, ports=()) -> None:
        self.ports = list(ports)
        self.error: Exception | None = None
        self.reads = 0
        monkeypatch.setattr(serial_device, "_comports", self._read)

    def _read(self):
        self.reads += 1
        if self.error is not None:
            raise self.error
        return list(self.ports)


class OpenRecorder:
    """`SerialLink.open` の呼び出しを記録して、`loop://` を開く（OS のポート名の代わり）。"""

    def __init__(self, monkeypatch) -> None:
        self.calls: list[tuple[str, int, object]] = []
        real = SerialLink.open.__func__  # type: ignore[attr-defined]

        def recording(cls, device, baudrate, *, settings=None):
            self.calls.append((device, baudrate, settings))
            return real(cls, "loop://", baudrate, settings=settings)

        monkeypatch.setattr(SerialLink, "open", classmethod(recording))


@pytest.fixture
def listing(monkeypatch):
    return Listing(monkeypatch, [port("COM5")])


@pytest.fixture
def opened(monkeypatch):
    return OpenRecorder(monkeypatch)


# ---- 開くたびに引く ----


def test_usb_spec_opens_the_port_found_now(listing, opened):
    session = open_session(SerialTarget(USB, 115200))
    try:
        assert opened.calls[0][0] == "COM5" and opened.calls[0][1] == 115200
        assert session.serial_device == USB and session.serial_port == "COM5"
    finally:
        session.close()


def test_when_the_com_number_changes_reopening_opens_the_new_port(listing, opened):
    first = open_session(SerialTarget(USB, 9600))
    first.close()
    listing.ports = [port("COM9")]  # 別の USB の口に挿し直して、COM 番号が変わった
    second = open_session(SerialTarget(USB, 9600))
    try:
        assert [call[0] for call in opened.calls] == ["COM5", "COM9"]
        assert (first.serial_port, second.serial_port) == ("COM5", "COM9")
        assert listing.reads >= 2  # 開くたびに一覧を読む（覚えない）
    finally:
        second.close()


def test_the_serial_number_ignores_case_and_other_devices_are_not_taken(listing, opened):
    listing.ports = [
        port("COM3", serial_number="OTHER02"),
        port("COM4", vid=0x067B, pid=0x2303, serial_number="EXAMPLE01"),
        port("COM6", serial_number="example01"),
    ]
    session = open_session(SerialTarget(USB, 9600))
    try:
        assert session.serial_port == "COM6"
    finally:
        session.close()


def test_the_settings_are_passed_together_with_the_resolved_port(listing, opened):
    session = open_session(SerialTarget(USB, 9600, parity="odd", stop_bits=2))
    try:
        device, baudrate, settings = opened.calls[0]
        assert (device, baudrate) == ("COM5", 9600)
        assert (settings.parity, settings.stop_bits) == ("odd", 2)
    finally:
        session.close()


@pytest.mark.parametrize(("value", "expected"), [("port:COM7", "COM7"), ("COM3", "COM3"), ("/dev/ttyUSB0", "/dev/ttyUSB0")])
def test_port_and_plain_names_are_not_looked_up(monkeypatch, opened, value, expected):
    def must_not_list():
        raise AssertionError("一覧を読んではいけない")

    monkeypatch.setattr(serial_device, "_comports", must_not_list)
    session = open_session(SerialTarget(value, 9600))
    try:
        assert opened.calls[0][0] == expected
    finally:
        session.close()


# ---- 見つからない・2つ当たる（写し元と同じ文） ----


def test_not_found_has_the_source_reason_and_sentence(listing, opened):
    listing.ports = [port("COM7", serial_number="OTHER02"), port("COM8", vid=None, pid=None, serial_number=None)]
    with pytest.raises(Unreachable) as caught:
        open_session(SerialTarget(USB, 9600))
    assert caught.value.reason == "serial_device_not_found"
    assert str(caught.value) == screen_text(not_found_message(USB, listing.ports))  # 写し元の文は、画面に出す言葉に直して出す
    assert "usb:0403:6001:OTHER02（COM7）" in str(caught.value)
    assert opened.calls == []  # 開いていない


def test_not_found_with_nothing_connected(listing, opened):
    listing.ports = []
    with pytest.raises(Unreachable) as caught:
        open_session(SerialTarget(USB, 9600))
    assert caught.value.reason == "serial_device_not_found"
    assert "（ありません）" in str(caught.value)


def test_two_matches_are_ambiguous_and_nothing_is_opened(listing, opened):
    listing.ports = [port("COM6"), port("COM5")]
    with pytest.raises(Unreachable) as caught:
        open_session(SerialTarget(USB, 9600))
    assert caught.value.reason == "serial_device_ambiguous"
    assert str(caught.value) == ambiguous_message(USB, listing.ports)
    assert "COM5、COM6" in str(caught.value) and "2 個" in str(caught.value)
    assert opened.calls == []


def test_the_messages_are_the_same_as_the_source_function(listing):
    """写した関数が投げる文と、セッションが出す文が同じ。"""
    listing.ports = []
    with pytest.raises(Unreachable) as direct:
        resolve_serial_device(USB)
    with pytest.raises(Unreachable) as through_session:
        open_session(SerialTarget(USB, 9600))
    assert screen_text(str(direct.value)) == str(through_session.value)  # セッションは、写し元の文を画面に出す言葉に直して出す
    assert direct.value.reason == through_session.value.reason


def test_a_list_that_cannot_be_read_is_unreachable(listing, opened):
    listing.error = OSError("no access")
    with pytest.raises(Unreachable) as caught:
        open_session(SerialTarget(USB, 9600))
    assert caught.value.reason == "connect_failed" and "一覧を読めません" in str(caught.value)


# ---- 抜けたときの知らせ ----


def started(spec: str = USB):
    session = open_session(SerialTarget(spec, 9600))
    events = EventLog()
    session.add_event_handler(events)
    session.start()
    return session, events


def unplug(session) -> None:
    session._channel.link.port.close()  # ポートが読めなくなる（USB の変換器が抜けた）


def test_unplugging_reports_the_usb_adapter_is_gone_and_how_to_reconnect(listing, opened):
    session, events = started()
    try:
        listing.ports = []
        unplug(session)
        assert wait_until(lambda: events.count(KIND_CLOSED, "disconnected") == 1)
        message = events.of(KIND_CLOSED)[0].message
        assert "USB の変換器が抜けました" in message
        assert USB in message and "COM5" in message
        assert "再接続" in message and "探し直して開きます" in message
        assert "自動" not in message  # 自動のつなぎ直しはしない（v0.2）
    finally:
        session.close()


def test_reconnecting_after_unplug_opens_the_new_port(listing, opened):
    session, events = started()
    listing.ports = []
    unplug(session)
    assert wait_until(lambda: events.count(KIND_CLOSED, "disconnected") == 1)
    session.close()
    listing.ports = [port("COM12")]  # 挿し直したら別の番号になった
    again = open_session(SerialTarget(USB, 9600))
    try:
        assert again.serial_port == "COM12" and again.is_alive()
        assert opened.calls[-1][0] == "COM12"
    finally:
        again.close()


def test_when_the_adapter_is_still_listed_the_message_is_the_plain_one_plus_the_hint(listing, opened):
    session, events = started()
    try:
        unplug(session)  # 一覧にはまだある
        assert wait_until(lambda: events.count(KIND_CLOSED, "disconnected") == 1)
        message = events.of(KIND_CLOSED)[0].message
        assert message.startswith("接続が切れました") and "抜けました" not in message
        assert "探し直して開きます" in message
    finally:
        session.close()


def test_when_the_list_cannot_be_read_the_message_is_the_plain_one_plus_the_hint(listing, opened):
    session, events = started()
    try:
        listing.error = OSError("no access")
        unplug(session)
        assert wait_until(lambda: events.count(KIND_CLOSED, "disconnected") == 1)
        message = events.of(KIND_CLOSED)[0].message
        assert message.startswith("接続が切れました") and "抜けました" not in message and "探し直して開きます" in message
    finally:
        session.close()


@pytest.mark.parametrize("error", [
    UnicodeDecodeError("utf-8", b"\xff", 0, 1, "bad"), ValueError("bad"), RuntimeError("bad"), KeyError("x"),
])
def test_any_failure_while_looking_for_the_adapter_still_reports_the_disconnect(listing, opened, error):
    """一覧の処理が OSError 以外の例外を出しても、読みのスレッドは止まらず、切断の事件が出る。"""
    session, events = started()
    try:
        listing.error = error
        unplug(session)
        assert wait_until(lambda: events.count(KIND_CLOSED, "disconnected") == 1)
        message = events.of(KIND_CLOSED)[0].message
        assert message.startswith("接続が切れました") and "抜けました" not in message and "探し直して開きます" in message
    finally:
        session.close()


def test_a_broken_port_object_in_the_list_still_reports_the_disconnect(listing, opened):
    session, events = started()
    try:
        listing.ports = [object()]  # vid などの属性が無い（一覧の処理が想定外の物を返した）
        unplug(session)
        assert wait_until(lambda: events.count(KIND_CLOSED, "disconnected") == 1)
        assert "探し直して開きます" in events.of(KIND_CLOSED)[0].message
    finally:
        session.close()


def test_the_write_failure_path_also_survives_a_failing_list(listing, opened):
    from commandpilot.terminal.sendport import KIND_CLOSED as CLOSED

    session, events = started()
    try:
        listing.error = ValueError("bad")
        session._channel.link.port.close()
        session._on_write_broken()
        assert wait_until(lambda: events.count(CLOSED, "disconnected") == 1)
    finally:
        session.close()


@pytest.mark.parametrize("spec", ["port:COM5", "COM5"])
def test_other_specs_get_only_the_plain_message(listing, opened, spec):
    session, events = started(spec)
    try:
        listing.ports = []
        reads_before = listing.reads
        unplug(session)
        assert wait_until(lambda: events.count(KIND_CLOSED, "disconnected") == 1)
        assert events.of(KIND_CLOSED)[0].message == "接続が切れました"
        assert listing.reads == reads_before  # usb: でないので一覧は読まない
    finally:
        session.close()


def test_closing_by_ourselves_does_not_look_for_the_adapter(listing, opened):
    session, events = started()
    reads = listing.reads
    session.close()
    assert listing.reads == reads
    assert events.of(KIND_CLOSED) == [] or events.of(KIND_CLOSED)[0].reason == "user"


# ---- usb_device_present ----


def test_usb_device_present_answers_present_absent_or_unknown(listing):
    assert usb_device_present(USB) is True
    assert usb_device_present("usb:0403:6001:example01") is True
    assert usb_device_present("usb:0403:6001:OTHER02") is False
    listing.ports = [port("COM5", serial_number=None)]
    assert usb_device_present(USB) is False  # シリアル番号のないポートには当てない
    assert usb_device_present("not-usb") is None  # 形が違う
    listing.error = OSError("no access")
    assert usb_device_present(USB) is None  # 一覧が読めない
    listing.error = UnicodeDecodeError("utf-8", b"\xff", 0, 1, "bad")
    assert usb_device_present(USB) is None  # OSError 以外の失敗も「分からない」
    with pytest.raises(SerialPortListError):
        serial_device.list_serial_ports()
