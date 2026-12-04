"""devices folder rename / remove / move と「シリアル」フォルダ（REQ-80。ADR-0041 決定1）。値はすべて架空。keyring はメモリ。

CLI も画面と同じ中核（settings/devices/editing.py）を通るので、「シリアル」フォルダの名前の変更・削除・移動は、同じ断りになる：
終了コード 2・文が出る・ファイルと監査ログは1バイトも変わらない。機器を入れる・下にフォルダを作るのはできる。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from commandpilot.safety.protected import operations
from commandpilot.settings.devices import serial_folder
from commandpilot.settings.devices.store import load_devices
from tests.cli_edit_support import new_home, run, snapshot
from tests.transfer_support import Home

NAME = serial_folder.SERIAL_FOLDER_NAME


@pytest.fixture
def home(tmp_path: Path) -> Home:
    made = new_home(tmp_path / "cli")
    assert operations.ensure_serial_folder(made.world.paths, made.audit("cli")) is True
    made.world.confirm_everything()
    return made


@pytest.mark.parametrize("argv", [
    ["devices", "folder", "rename", NAME, "別の名前"],
    ["devices", "folder", "remove", NAME],
    ["devices", "folder", "move", NAME, "東京"],
])
def test_rename_remove_and_move_are_refused_with_exit_code_2_and_change_nothing(home: Home, argv):
    before = snapshot(home)
    code, out, err = run(argv, home, typed="yes\n")
    assert code == 2, (out, err)
    assert "『シリアル』フォルダ" in err and "名前の変更・削除・移動はできません" in err
    assert snapshot(home) == before  # ファイルと監査ログは変わらない


def test_the_refusal_is_the_same_without_a_tty(home: Home):
    before = snapshot(home)
    code, out, err = run(["devices", "folder", "remove", NAME], home, tty=False)
    assert code == 2 and "『シリアル』フォルダ" in err
    assert snapshot(home) == before


def test_a_folder_with_the_same_name_in_a_lower_level_can_still_be_renamed(home: Home):
    assert run(["devices", "folder", "add", "東京", "予備"], home, tty=False)[0] == 0
    assert run(["devices", "folder", "add", "東京/予備", NAME], home, tty=False)[0] == 0
    code, out, err = run(["devices", "folder", "rename", f"東京/予備/{NAME}", "別"], home, tty=False)
    assert code == 0, err
    assert load_devices(home.world.devices_file).folder(("東京", "予備", "別")) is not None


def test_a_device_can_be_put_in_the_serial_folder_and_a_folder_can_be_made_below_it(home: Home):
    code, out, err = run(["devices", "add", "tty-sw", "--set", "kind=serial", "--set", "host=COM3", "--set", "port=9600",
                          "--set", f"folder={NAME}"], home, tty=False)
    assert code == 0, err
    assert load_devices(home.world.devices_file).find_device("tty-sw").folder == (NAME,)
    code, out, err = run(["devices", "folder", "add", NAME, "予備"], home, tty=False)
    assert code == 0, err
    assert load_devices(home.world.devices_file).folder((NAME, "予備")) is not None
