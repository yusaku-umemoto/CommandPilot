"""`commandpilot-cli serial ports [--json]`（REQ-18）。偽の一覧（`serial_device._comports` を差し替え）で確かめる。値はすべて架空。

ポートを開かない・何も送らない：ポートを開く関数を呼んだら失敗するように差し替えて確かめる。
"""

from __future__ import annotations

import io
import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
import serial

from commandpilot.cli.main import main
from commandpilot.terminal.link import SerialLink, serial_device
from commandpilot.terminal.session import TerminalSession
from commandpilot.settings.paths import ENV_DATA


def port(device: str, vid=None, pid=None, serial_number=None, description="n/a"):
    return SimpleNamespace(device=device, vid=vid, pid=pid, serial_number=serial_number, description=description)


PORTS = [
    port("COM6", 0x0403, 0x6001, None, "USB Serial Port (COM6)"),
    port("COM5", 0x0403, 0x6001, "EXAMPLE01", "USB Serial Port (COM5)"),
    port("COM1", description="Communications Port (COM1)"),
]


def run(argv: list[str], tmp_path: Path):
    out, err = io.StringIO(), io.StringIO()
    code = main(argv, environ={ENV_DATA: str(tmp_path)}, stdout=out, stderr=err)
    return code, out.getvalue(), err.getvalue()


@pytest.fixture(autouse=True)
def nothing_is_opened(monkeypatch):
    """このコマンドは、ポートを開かず、何も送らない。開く・書く関数が呼ばれたら失敗させる。"""

    def forbidden(*_args, **_kwargs):
        raise AssertionError("ポートを開いたり、何かを送ったりしてはいけない")

    monkeypatch.setattr(SerialLink, "open", forbidden)
    monkeypatch.setattr(serial, "serial_for_url", forbidden)
    monkeypatch.setattr(serial, "Serial", forbidden)
    monkeypatch.setattr(TerminalSession, "start", forbidden)


@pytest.fixture
def listing(monkeypatch):
    monkeypatch.setattr(serial_device, "_comports", lambda: list(PORTS))


# ---- --json ----


def test_json_shape(tmp_path: Path, listing):
    code, out, err = run(["serial", "ports", "--json"], tmp_path)
    assert code == 0 and err == ""
    data = json.loads(out)
    assert list(data) == ["ports"]
    assert [p["device"] for p in data["ports"]] == ["COM1", "COM5", "COM6"]  # ポート名の順
    assert all(list(p) == ["device", "description", "vid", "pid", "serial_number", "spec", "guide"] for p in data["ports"])
    com1, com5, com6 = data["ports"]
    assert com5 == {
        "device": "COM5", "description": "USB Serial Port (COM5)", "vid": "0403", "pid": "6001",
        "serial_number": "EXAMPLE01", "spec": "usb:0403:6001:EXAMPLE01", "guide": "usb:0403:6001:EXAMPLE01（COM5）",
    }
    assert com6["serial_number"] is None and com6["spec"] == "port:COM6"
    assert com6["guide"] == "port:COM6（シリアル番号がないため usb: では指せません。port: を使ってください）"
    assert (com1["vid"], com1["pid"], com1["serial_number"]) == (None, None, None)
    assert com1["spec"] == "port:COM1" and com1["guide"] == "port:COM1（USB の変換器ではないため usb: では指せません）"


def test_json_before_the_subcommand_is_accepted(tmp_path: Path, listing):
    after = run(["serial", "ports", "--json"], tmp_path)
    before = run(["--json", "serial", "ports"], tmp_path)
    assert after == before


def test_vid_and_pid_are_lowercase_four_digit_hex(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(serial_device, "_comports", lambda: [port("COM3", 0x0A1B, 0x00FF, "N1")])
    _code, out, _err = run(["serial", "ports", "--json"], tmp_path)
    entry = json.loads(out)["ports"][0]
    assert (entry["vid"], entry["pid"], entry["spec"]) == ("0a1b", "00ff", "usb:0a1b:00ff:N1")


def test_json_with_no_ports(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(serial_device, "_comports", lambda: [])
    code, out, err = run(["serial", "ports", "--json"], tmp_path)
    assert code == 0 and err == "" and json.loads(out) == {"ports": []}


# ---- 表 ----


def test_table_has_one_line_per_port_with_the_guide_and_the_description(tmp_path: Path, listing):
    code, out, err = run(["serial", "ports"], tmp_path)
    assert code == 0 and err == ""
    lines = out.splitlines()
    assert len(lines) == 3
    assert lines[0].startswith("port:COM1（USB の変換器ではないため usb: では指せません）")
    assert lines[0].endswith("Communications Port (COM1)")
    assert lines[1] == "usb:0403:6001:EXAMPLE01（COM5）  USB Serial Port (COM5)"
    assert lines[2].startswith("port:COM6（シリアル番号がないため usb: では指せません。port: を使ってください）")


def test_table_when_there_is_no_port(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(serial_device, "_comports", lambda: [])
    code, out, err = run(["serial", "ports"], tmp_path)
    assert code == 0 and out == "シリアルのポートはありません\n" and err == ""


def test_control_characters_in_the_description_become_spaces_in_the_table(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(serial_device, "_comports",
                        lambda: [port("COM3", 0x0403, 0x6001, "N1", "Evil\x1b[2J\nname\x07")])
    _code, out, _err = run(["serial", "ports"], tmp_path)
    assert "\x1b" not in out and "\x07" not in out
    assert len(out.splitlines()) == 1
    assert out.rstrip().endswith("Evil [2J name")


# ---- 一覧が読めない・使い方の誤り ----


def test_unreadable_list_is_exit_1_with_the_reason_on_stderr(tmp_path: Path, monkeypatch):
    def broken():
        raise OSError("no access")

    monkeypatch.setattr(serial_device, "_comports", broken)
    for argv in (["serial", "ports"], ["serial", "ports", "--json"]):
        code, out, err = run(argv, tmp_path)
        assert code == 1 and out == ""
        assert "一覧を読めません" in err and "OSError" in err


def test_without_a_subcommand_it_is_a_usage_error(tmp_path: Path, listing):
    code, out, err = run(["serial"], tmp_path)
    assert code == 2 and out == "" and "ports" in err


def test_unknown_options_are_usage_errors(tmp_path: Path, listing):
    code, out, err = run(["serial", "ports", "--device", "COM5"], tmp_path)
    assert code == 2 and out == ""


def test_the_command_does_not_open_a_port_or_send_anything(tmp_path: Path, listing):
    """autouse の差し替えが、開く・送る関数の呼び出しを失敗にしている。それでも成功する。"""
    assert run(["serial", "ports"], tmp_path)[0] == 0
    assert run(["serial", "ports", "--json"], tmp_path)[0] == 0


def test_importing_the_cli_does_not_load_the_terminal_parts_or_the_serial_libraries():
    """serial ports 以外のコマンドのために、端末の部品と paramiko・pyserial を読み込まない（読むのは serial ports を使うときだけ）。"""
    code = (
        "import sys, commandpilot.cli.main\n"
        "loaded = [m for m in ('paramiko', 'serial', 'commandpilot.terminal', 'commandpilot.terminal.link') if m in sys.modules]\n"
        "print(','.join(loaded))"
    )
    result = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, timeout=60, check=True)
    assert result.stdout.strip() == ""


def test_serial_ports_loads_the_terminal_parts_only_when_used():
    code = (
        "import sys, io\n"
        "from commandpilot.cli.main import main\n"
        "assert 'serial' not in sys.modules\n"
        "main(['serial', 'ports'], stdout=io.StringIO(), stderr=io.StringIO())\n"
        "print('serial' in sys.modules)"
    )
    result = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, timeout=60, check=True)
    assert result.stdout.strip() == "True"


def test_a_list_that_raises_a_non_os_error_is_exit_1(tmp_path: Path, monkeypatch):
    def broken():
        raise UnicodeDecodeError("utf-8", b"\xff", 0, 1, "bad")

    monkeypatch.setattr(serial_device, "_comports", broken)
    code, out, err = run(["serial", "ports"], tmp_path)
    assert code == 1 and out == "" and "UnicodeDecodeError" in err
