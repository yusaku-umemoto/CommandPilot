"""接続の欄の入力から接続先と設定を作る（REQ-19）。誤りは利用者向けの文の `FormError`。"""

from __future__ import annotations

import pytest

from commandpilot.gui.form import ConnectionRequest, FormError, parse_request
from commandpilot.terminal.session import SerialTarget, SshTarget, TelnetTarget


def test_ssh_with_defaults():
    request = parse_request({"kind": "ssh", "host": " 192.0.2.10 ", "username": "admin", "password": "Fake-Pass1"})
    assert request.target == SshTarget(host="192.0.2.10", username="admin", port=22, legacy=False)
    assert (request.encoding, request.enter, request.backspace) == ("utf-8", "CR", "DEL")
    assert request.size == (80, 24) and request.password == "Fake-Pass1"
    assert request.label == "admin@192.0.2.10"
    assert "Fake-Pass1" not in repr(request)  # 表示にパスワードを出さない


def test_ssh_with_port_legacy_and_options():
    request = parse_request({"kind": "ssh", "host": "198.51.100.5", "port": "2222", "username": "u", "legacy": True,
                             "encoding": "shift_jis", "enter": "CRLF", "backspace": "BS", "columns": 120, "rows": 40})
    assert request.target == SshTarget(host="198.51.100.5", username="u", port=2222, legacy=True)
    assert (request.encoding, request.enter, request.backspace, request.size) == ("shift_jis", "CRLF", "BS", (120, 40))
    assert request.label == "u@198.51.100.5:2222"


def test_telnet_and_serial():
    assert parse_request({"kind": "telnet", "host": "203.0.113.7"}).target == TelnetTarget("203.0.113.7", 23)
    assert parse_request({"kind": "telnet", "host": "203.0.113.7", "port": "2323", "encoding": "euc-jp"}).target == \
        TelnetTarget("203.0.113.7", 2323)
    serial = parse_request({"kind": "serial", "device": "COM3", "baudrate": "115200"})
    assert serial.target == SerialTarget("COM3", 115200) and serial.label == "COM3（115200bps）"
    assert parse_request({"kind": "serial", "device": "COM3"}).target == SerialTarget("COM3", 9600)
    assert isinstance(parse_request({"kind": "telnet", "host": "h"}), ConnectionRequest)


def test_a_password_is_taken_only_for_ssh():
    assert parse_request({"kind": "telnet", "host": "h", "password": "x"}).password == ""


@pytest.mark.parametrize("params, word", [
    ({"kind": "ssh", "username": "u"}, "ホスト"),
    ({"kind": "ssh", "host": "h"}, "ユーザー名"),
    ({"kind": "ssh", "host": "h", "username": "  "}, "ユーザー名"),
    ({"kind": "telnet"}, "ホスト"),
    ({"kind": "telnet", "host": "a b"}, "空白"),
    ({"kind": "serial"}, "シリアル"),
    ({"kind": "ssh", "host": "h", "username": "u", "port": "abc"}, "ポート"),
    ({"kind": "ssh", "host": "h", "username": "u", "port": "0"}, "ポート"),
    ({"kind": "ssh", "host": "h", "username": "u", "port": "70000"}, "ポート"),
    ({"kind": "telnet", "host": "h", "port": "2.5"}, "ポート"),
    ({"kind": "telnet", "host": "h", "port": True}, "ポート"),
    ({"kind": "serial", "device": "COM3", "baudrate": "fast"}, "ボーレート"),
    ({"kind": "serial", "device": "COM3", "baudrate": "-1"}, "ボーレート"),
    ({"kind": "telnet", "host": "h", "encoding": "latin-1"}, "文字コード"),
    ({"kind": "telnet", "host": "h", "enter": "NL"}, "Enter"),
    ({"kind": "telnet", "host": "h", "backspace": "ESC"}, "BS/DEL"),
    ({"kind": "telnet", "host": "h", "columns": "wide"}, "桁"),
    ({"kind": "telnet", "host": "h", "rows": 0}, "行"),
    ({"kind": "web", "host": "h"}, "接続方式"),
    ({}, "接続方式"),
])
def test_bad_input_becomes_a_message_for_the_user(params, word):
    with pytest.raises(FormError) as caught:
        parse_request(params)
    assert word in str(caught.value)
    assert any(ord(ch) > 127 for ch in str(caught.value))  # 利用者向けの日本語の文


def test_non_dict_input_is_refused():
    with pytest.raises(FormError):
        parse_request("ssh")  # type: ignore[arg-type]


def test_the_form_error_is_a_value_error_with_a_japanese_sentence():
    with pytest.raises(ValueError):
        parse_request({"kind": "ssh"})
