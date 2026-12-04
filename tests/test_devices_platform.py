"""機器一覧の任意の項目「機種」（devices.json では platform。linux・cisco-ios。既定は linux）（REQ-47）。値はすべて架空。

保護された設定ではない。読むときは省ける（linux）。書くときは全部書く。schema_version は "1" のまま。
欄の確かめ・devices.json・TSV の列（日本語と英語の見出し）・取り込みの違いの比べ・画面と CLI の編集の口・設定の書き出し（bundle）の往復・
実際に使うシェルの種類（cisco-ios なら other）・調査の流れの設定の選び方。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from commandpilot.settings.devices import editing, model, table
from commandpilot.settings.devices.editing import EditError
from commandpilot.settings.devices.importer import run_import
from commandpilot.settings.devices.model import Device, DeviceList, FieldError, Folder
from commandpilot.settings.devices.store import DevicesFileError, devices_path, load_devices, save_devices, to_data
from commandpilot.settings.devices.table import read_table
from commandpilot.settings.paths import Locations
from tests.cli_edit_support import new_home, run
from tests.test_devices_req42 import _sub_parsers

HEADER_JA = "名前\tホスト\t方式\tフォルダ\t機種"
HEADER_EN = "name\thost\tkind\tfolder\tplatform"


def make(name: str = "core1", kind: str = "ssh", **kwargs) -> Device:
    values = dict(host="192.0.2.10" if kind != "serial" else "COM3", kind=kind,
                  port={"serial": 9600, "ssh": 22, "telnet": 23}[kind], username="admin" if kind == "ssh" else None,
                  encoding="utf-8", hostname=None, folder=("本社",))
    values.update(kwargs)
    return Device(name=name, **values)


def sample(**kwargs) -> DeviceList:
    return DeviceList(roots=[Folder("本社")], devices=[make(**kwargs)])


@pytest.fixture
def locations(tmp_path: Path) -> Locations:
    settings = tmp_path / "settings"
    return Locations(settings, settings / "config.toml", tmp_path / "data")


def _tsv(path: Path, lines: list[str]) -> Path:
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


# ---- 型・確かめ ----


def test_the_default_is_linux_and_the_names_match_the_classifier():
    from commandpilot.safety.classify.loader import SUPPORTED_OS

    assert make().platform == "linux" == model.DEFAULT_PLATFORM
    assert model.PLATFORMS == ("linux", "cisco-ios") == tuple(SUPPORTED_OS)  # 設定の部品と分類の部品で同じ名前（同じ値を持つので、ここで確かめる）


@pytest.mark.parametrize("value", ["linux", "cisco-ios", "LINUX", " Cisco-IOS "])
def test_a_valid_platform_is_accepted_and_lowered(value):
    assert model.check_platform(value) == value.strip().lower()


@pytest.mark.parametrize("value", ["nx-os", "windows", "", "cisco", 1, None])
def test_a_wrong_platform_is_an_error(value):
    with pytest.raises(FieldError) as caught:
        model.check_platform(value)
    assert "機種は linux・cisco-ios のどれかにしてください" in str(caught.value)


def test_the_table_text_is_empty_means_linux():
    assert model.parse_platform_text("") == model.parse_platform_text("  ") == "linux"
    assert model.parse_platform_text("Cisco-IOS") == "cisco-ios"
    with pytest.raises(FieldError):
        model.parse_platform_text("fish")


def test_the_device_list_check_refuses_a_wrong_platform():
    devices = sample(platform="nx-os")
    with pytest.raises(FieldError):
        model.check_device_list(devices)
    model.check_device_list(sample(platform="cisco-ios"))


@pytest.mark.parametrize("kind", ["ssh", "telnet", "serial"])
def test_all_three_kinds_can_use_the_platform(kind):
    assert make(kind=kind, platform="cisco-ios").platform == "cisco-ios"


# ---- 実際に使うシェルの種類 ----


@pytest.mark.parametrize("shell", ["bash", "zsh", "sh", "busybox", "other"])
def test_cisco_ios_always_uses_other_whatever_the_shell_setting_is(shell):
    device = make(platform="cisco-ios", shell=shell)
    assert model.effective_shell(device) == "other"
    assert device.shell == shell  # 設定は書き換えない（設定の誤りにもしない）
    model.check_device_list(DeviceList(roots=[Folder("本社")], devices=[device]))
    assert model.shell_ignored(device) is (shell != "other")


@pytest.mark.parametrize("shell", ["bash", "zsh", "sh", "busybox", "other"])
def test_linux_uses_the_shell_setting(shell):
    device = make(shell=shell)
    assert model.effective_shell(device) == shell and model.shell_ignored(device) is False


# ---- devices.json ----


def test_round_trip_keeps_the_platform_writes_it_for_every_device_and_the_version_stays_one(tmp_path: Path):
    path = tmp_path / "devices.json"
    original = DeviceList(roots=[Folder("本社")], devices=[make("a"), make("b", "telnet", platform="cisco-ios"), make("c", "serial", platform="cisco-ios")])
    save_devices(path, original)
    data = json.loads(path.read_text("utf-8"))
    assert data["schema_version"] == "1"
    assert [d["platform"] for d in data["devices"]] == ["linux", "cisco-ios", "cisco-ios"]  # 書くときは全部書く
    assert [d.platform for d in load_devices(path).devices] == ["linux", "cisco-ios", "cisco-ios"]


def test_a_file_without_the_key_is_read_as_linux(tmp_path: Path):
    data = to_data(sample(platform="cisco-ios"))
    del data["devices"][0]["platform"]
    path = tmp_path / "devices.json"
    path.write_text(json.dumps(data, ensure_ascii=False), "utf-8")
    assert load_devices(path).devices[0].platform == "linux"


@pytest.mark.parametrize("value", ["nx-os", 1, None, True])
def test_a_wrong_value_in_the_file_is_an_error_with_the_place(tmp_path: Path, value):
    data = to_data(sample())
    data["devices"][0]["platform"] = value
    path = tmp_path / "devices.json"
    path.write_text(json.dumps(data), "utf-8")
    with pytest.raises(DevicesFileError) as caught:
        load_devices(path)
    assert "platform" in str(caught.value)


def test_the_settings_export_carries_the_platform_and_reads_it_back():
    from commandpilot.settings.transfer.bundle import Bundle, build_content, parse_content

    original = DeviceList(roots=[Folder("本社")], devices=[make("a", platform="cisco-ios"), make("b")])
    content = build_content(Bundle(("devices",), original))
    assert content["devices"]["devices"][0]["platform"] == "cisco-ios"
    assert [d.platform for d in parse_content(content).devices.devices] == ["cisco-ios", "linux"]
    for item in content["devices"]["devices"]:  # 機種を知らない古い書き出し
        del item["platform"]
    assert [d.platform for d in parse_content(content).devices.devices] == ["linux", "linux"]


# ---- 表（TSV・Excel）----


def test_the_column_is_optional_and_read_in_japanese_and_english(tmp_path: Path):
    japanese = read_table(_tsv(tmp_path / "a.tsv", [HEADER_JA, "c1\t192.0.2.1\ttelnet\t本社\tcisco-ios"]))
    assert table.COL_PLATFORM in japanese.columns and table.COL_PLATFORM == "platform"
    english = read_table(_tsv(tmp_path / "b.tsv", [HEADER_EN, "c1\t192.0.2.1\ttelnet\t本社\tcisco-ios"]))
    assert table.COL_PLATFORM in english.columns
    plain = read_table(_tsv(tmp_path / "c.tsv", ["名前\tホスト\t方式\tフォルダ", "c1\t192.0.2.1\ttelnet\t本社"]))
    assert table.COL_PLATFORM not in plain.columns
    assert table.COL_PLATFORM in table.COLUMNS and table.COL_PLATFORM not in table.REQUIRED_COLUMNS
    assert table.LABELS[table.COL_PLATFORM] == "機種"


@pytest.mark.parametrize("header", [HEADER_JA, HEADER_EN])
def test_import_reads_the_column_with_either_header(tmp_path: Path, locations: Locations, header: str):
    source = _tsv(tmp_path / "a.tsv", [
        header,
        "empty\t192.0.2.1\ttelnet\t本社\t",
        "linux1\t192.0.2.2\tssh\t本社\tLinux",
        "cisco1\t192.0.2.3\ttelnet\t本社\tcisco-ios",
    ])
    outcome = run_import(source, locations)
    assert outcome.exit_code == 0 and outcome.written, outcome.plan.errors
    got = {d.name: d.platform for d in load_devices(devices_path(locations)).devices}
    assert got == {"empty": "linux", "linux1": "linux", "cisco1": "cisco-ios"}


def test_import_without_the_column_gives_linux(tmp_path: Path, locations: Locations):
    source = _tsv(tmp_path / "a.tsv", ["名前\tホスト\t方式\tフォルダ", "c1\t192.0.2.1\ttelnet\t本社"])
    assert run_import(source, locations).written
    assert load_devices(devices_path(locations)).find_device("c1").platform == "linux"


def test_an_unknown_value_is_an_error_of_that_row_and_nothing_is_written(tmp_path: Path, locations: Locations):
    source = _tsv(tmp_path / "a.tsv", [HEADER_JA, "ok\t192.0.2.1\ttelnet\t本社\tcisco-ios", "bad\t192.0.2.2\ttelnet\t本社\tnx-os"])
    outcome = run_import(source, locations)
    assert outcome.exit_code == 2 and outcome.written is False
    assert {(e.row, e.column) for e in outcome.plan.errors} == {(3, "機種")}
    assert not devices_path(locations).exists()


def test_the_differing_fields_include_the_platform(tmp_path: Path, locations: Locations):
    assert run_import(_tsv(tmp_path / "a.tsv", [HEADER_JA, "c1\t192.0.2.1\ttelnet\t本社\t"]), locations).written
    again = run_import(_tsv(tmp_path / "b.tsv", [HEADER_JA, "c1\t192.0.2.1\ttelnet\t本社\tcisco-ios"]), locations)
    assert again.written is False and again.plan.existing[0].differing == ("機種",)
    same = run_import(_tsv(tmp_path / "c.tsv", [HEADER_JA, "c1\t192.0.2.1\ttelnet\t本社\tlinux"]), locations)
    assert len(same.plan.skipped) == 1  # 空は linux。中身が同じなら飛ばす


# ---- 画面と CLI の編集の口 ----


def test_the_screen_values_are_the_platform_name():
    assert "platform" in editing.FIELD_NAMES
    assert editing.new_device_raw(sample())["platform"] == "linux"
    assert editing.device_to_raw(make(platform="cisco-ios"))["platform"] == "cisco-ios"


@pytest.mark.parametrize("kind, host", [("ssh", "192.0.2.5"), ("telnet", "192.0.2.5"), ("serial", "COM4")])
@pytest.mark.parametrize("given, expected", [("", "linux"), (None, "linux"), ("cisco-ios", "cisco-ios"), ("CISCO-IOS", "cisco-ios"), (" linux ", "linux")])
def test_adding_a_device_reads_the_platform_for_every_kind(kind, host, given, expected):
    raw = {"name": "new1", "host": host, "kind": kind, "port": model.DEFAULT_PORTS[kind], "platform": given}
    added = editing.add_device(sample(), raw).devices.find_device("new1")
    assert added is not None and added.platform == expected


def test_editing_changes_only_when_given_and_keeps_the_value_otherwise():
    devices = sample(platform="cisco-ios")
    kept = editing.update_device(devices, "core1", {"hostname": "core"})
    assert kept.devices.devices[0].platform == "cisco-ios"
    changed = editing.update_device(devices, "core1", {"platform": "linux"})
    assert changed.devices.devices[0].platform == "linux" and changed.change.edited == (("core1", "core1"),)
    unchanged = editing.update_device(devices, "core1", {"platform": "cisco-ios"})
    assert unchanged.change.edited == ()


@pytest.mark.parametrize("bad", ["nx-os", 1])
def test_a_wrong_screen_value_is_an_error_of_that_field(bad):
    with pytest.raises(EditError) as caught:
        editing.update_device(sample(), "core1", {"platform": bad})
    assert caught.value.code == "invalid_input" and set(caught.value.errors) == {"platform"}


def test_editing_the_platform_is_not_a_protected_change():
    result = editing.update_device(sample(), "core1", {"platform": "cisco-ios"})
    assert result.change.prompts == ()


def test_the_cli_help_names_the_platform():
    from commandpilot.cli.main import _build_parser

    parser = _build_parser()
    help_text = parser.format_help() + "".join(sub.format_help() for sub in _sub_parsers(parser))
    assert "no_marker・platform" in help_text


def test_the_cli_edit_sets_the_platform(tmp_path: Path):
    home = new_home(tmp_path / "cli")
    code, _, err = run(["devices", "edit", "hq1", "--set", "platform=cisco-ios"], home, tty=False)
    assert code == 0, err
    assert load_devices(home.world.devices_file).find_device("hq1").platform == "cisco-ios"
    code, _, err = run(["devices", "edit", "hq1", "--set", "platform=nx-os"], home, tty=False)
    assert code != 0 and "機種は linux・cisco-ios のどれかにしてください" in err
    assert load_devices(home.world.devices_file).find_device("hq1").platform == "cisco-ios"  # 誤りのときは変わらない




# ---- 調査の流れの設定の選び方 ----


def test_the_flow_profile_name_accepts_a_hyphen_and_still_refuses_paths():
    from commandpilot.profiles.loader import ProfileError, load_profile

    assert load_profile("linux").name == "linux"
    for bad in ("../linux", "-linux", "cisco ios", "Cisco-IOS", "a/b", ""):
        with pytest.raises(ProfileError) as caught:
            load_profile(bad)
        assert "名前は" in str(caught.value), bad
    assert load_profile("cisco-ios").name == "cisco-ios"  # 2回目（REQ-48）で profiles/cisco-ios.toml を置いた
    with pytest.raises(ProfileError) as missing:
        load_profile("other-os")  # ハイフンを含む名前は受けるが、ファイルが無ければ「ファイルがありません」
    assert "other-os.toml: ファイルがありません" in str(missing.value)
