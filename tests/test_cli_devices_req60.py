"""REQ-60（CLI）：``devices add`` は、``--set`` に無い文字コード・Enter の改行・BS/DEL・古いSSH に全体の既定（config.toml の ``[comfort] default_*``）を使う。
``--set`` が優先・作った後の機器は既定を変えても変わらない・画面の口と同じ結果。値はすべて架空。"""

from __future__ import annotations

from pathlib import Path

import pytest

from commandpilot.settings.devices.store import load_devices
from tests.cli_edit_support import new_home, run
from tests.gui.helpers import Rig
from tests.transfer_support import Home


@pytest.fixture
def home(tmp_path: Path) -> Home:
    return new_home(tmp_path / "cli")


def device_of(home: Home, name: str):
    return load_devices(home.world.devices_file).find_device(name)


def triple(device) -> tuple:
    return device.encoding, device.enter, device.backspace, device.legacy_ssh


def set_defaults(home: Home) -> None:
    for name, text in (("default_encoding", "shift_jis"), ("default_enter", "CRLF"), ("default_backspace", "BS"),
                       ("default_legacy_ssh", "on")):
        assert run(["config", "set", name, text], home, tty=False)[0] == 0


def test_add_uses_the_global_defaults_for_the_fields_not_given(home: Home):
    set_defaults(home)
    code, out, err = run(["devices", "add", "dev-x", "--set", "host=192.0.2.50", "--set", "folder=大阪"], home, tty=False)
    assert code == 0, err
    assert triple(device_of(home, "dev-x")) == ("shift_jis", "CRLF", "BS", True)


def test_without_config_values_add_keeps_the_fixed_first_values(home: Home):
    code, out, err = run(["devices", "add", "dev-x", "--set", "host=192.0.2.50", "--set", "folder=大阪"], home, tty=False)
    assert code == 0, err
    assert triple(device_of(home, "dev-x")) == ("utf-8", "CR", "DEL", False)


def test_set_values_win_over_the_defaults(home: Home):
    set_defaults(home)
    code, out, err = run(["devices", "add", "dev-x", "--set", "host=192.0.2.50", "--set", "folder=大阪", "--set", "encoding=euc-jp",
                          "--set", "legacy_ssh=false"], home, tty=False)
    assert code == 0, err
    assert triple(device_of(home, "dev-x")) == ("euc-jp", "CRLF", "BS", False)


def test_the_legacy_ssh_default_does_not_reach_a_telnet_device(home: Home):
    set_defaults(home)
    code, out, err = run(["devices", "add", "dev-t", "--set", "kind=telnet", "--set", "host=192.0.2.51", "--set", "folder=大阪"],
                         home, tty=False)
    assert code == 0, err
    assert triple(device_of(home, "dev-t")) == ("shift_jis", "CRLF", "BS", False)


def test_changing_the_defaults_with_config_set_leaves_the_made_devices_alone(home: Home):
    before = {device.name: triple(device) for device in load_devices(home.world.devices_file).devices}
    run(["devices", "add", "dev-x", "--set", "host=192.0.2.50", "--set", "folder=大阪"], home, tty=False)
    made = triple(device_of(home, "dev-x"))
    assert made == ("utf-8", "CR", "DEL", False)
    set_defaults(home)
    assert triple(device_of(home, "dev-x")) == made
    for name, values in before.items():
        assert triple(device_of(home, name)) == values
    run(["devices", "add", "dev-y", "--set", "host=192.0.2.52", "--set", "folder=大阪"], home, tty=False)
    assert triple(device_of(home, "dev-y")) == ("shift_jis", "CRLF", "BS", True)


def test_add_with_defaults_matches_the_screen_door(home: Home, tmp_path: Path):
    twin = new_home(tmp_path / "screen")
    rig = Rig(tmp_path / "rigdir", config_file=twin.world.config_file, devices_file=twin.world.devices_file,
              audit_file=twin.world.audit_file, commands_file=twin.commands_file)
    try:
        set_defaults(home)
        set_defaults(twin)
        assert run(["devices", "add", "dev-x", "--set", "host=192.0.2.50", "--set", "folder=大阪"], home, tty=False)[0] == 0
        assert rig.api.device_save(None, {"name": "dev-x", "host": "192.0.2.50", "folder": "大阪"})["ok"] is True
        assert home.world.devices_file.read_bytes() == twin.world.devices_file.read_bytes()
    finally:
        rig.close()


def test_a_broken_config_file_stops_add_without_writing(home: Home):
    before = home.world.devices_file.read_bytes()
    home.world.config_file.write_text("[comfort\n", encoding="utf-8")
    code, out, err = run(["devices", "add", "dev-x", "--set", "host=192.0.2.50", "--set", "folder=大阪"], home, tty=False)
    assert code != 0 and "設定ファイル" in err
    assert home.world.devices_file.read_bytes() == before


def test_the_add_help_says_the_defaults_are_used(capsys):
    import io

    from commandpilot.cli.main import main

    main(["devices", "add", "--help"], stdout=io.StringIO(), stderr=io.StringIO())
    text = "".join(capsys.readouterr().out.split())  # 折り返しの改行・空白に頼らない
    assert "default_*" in text and "--setが優先" in text


# ---- devices import（表の空の欄も、全体の既定を使う。決定者 2026-11-21） ----
def _table(path: Path, rows: list[str]) -> Path:
    header = "名前\tホスト\t方式\tフォルダ\t文字コード\tEnter改行\tBackspace\t古いSSH"
    path.write_text("\n".join([header, *rows]) + "\n", encoding="utf-8")
    return path


def test_import_uses_the_global_defaults_for_empty_cells(home: Home, tmp_path: Path):
    set_defaults(home)
    table = _table(tmp_path / "devices.tsv", [
        "imp-ssh\t192.0.2.60\tssh\t大阪\t\t\t\t",
        "imp-tel\t192.0.2.61\ttelnet\t大阪\t\t\t\t",
        "imp-own\t192.0.2.62\tssh\t大阪\teuc-jp\tLF\tDEL\tいいえ",
    ])
    code, out, err = run(["devices", "import", str(table)], home, tty=False)
    assert code == 0, err + out
    assert triple(device_of(home, "imp-ssh")) == ("shift_jis", "CRLF", "BS", True)
    assert triple(device_of(home, "imp-tel")) == ("shift_jis", "CRLF", "BS", False)  # 古いSSH は SSH だけ
    assert triple(device_of(home, "imp-own")) == ("euc-jp", "LF", "DEL", False)  # 書いた値が優先


def test_import_without_config_values_keeps_the_fixed_first_values(home: Home, tmp_path: Path):
    table = _table(tmp_path / "devices.tsv", ["imp-ssh\t192.0.2.60\tssh\t大阪\t\t\t\t"])
    code, out, err = run(["devices", "import", str(table)], home, tty=False)
    assert code == 0, err + out
    assert triple(device_of(home, "imp-ssh")) == ("utf-8", "CR", "DEL", False)


def test_import_matches_devices_add(home: Home, tmp_path: Path):
    set_defaults(home)
    run(["devices", "add", "by-add", "--set", "host=192.0.2.70", "--set", "folder=大阪"], home, tty=False)
    table = _table(tmp_path / "devices.tsv", ["by-import\t192.0.2.71\tssh\t大阪\t\t\t\t"])
    assert run(["devices", "import", str(table)], home, tty=False)[0] == 0
    assert triple(device_of(home, "by-import")) == triple(device_of(home, "by-add"))
