"""機器一覧の SSH の欄：鍵ファイル・踏み台・キープアライブ・古いSSH（REQ-17）。値はすべて架空。

欄の確かめ・devices.json（欄の無い古いファイルも読める。schema_version は "1" のまま）・TSV と Excel の任意の列・
踏み台の組み立て・known_hosts.json の場所。
"""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest

from commandpilot.settings.devices import importer, model
from commandpilot.settings.devices.importer import run_import
from commandpilot.settings.devices.jumps import JumpError, jump_chain
from commandpilot.settings.devices.model import Device, DeviceList, FieldError, Folder
from commandpilot.settings.devices.store import DevicesFileError, devices_path, load_devices, save_devices, to_data
from commandpilot.settings.devices.table import TableError, read_table
from commandpilot.settings.paths import Locations, known_hosts_path


def make(name: str = "core1", kind: str = "ssh", **kwargs) -> Device:
    values = dict(host="192.0.2.10", kind=kind, port=22 if kind == "ssh" else 23, username=None, encoding="utf-8",
                  hostname=None, folder=("本社",))
    values.update(kwargs)
    return Device(name=name, **values)


@pytest.fixture
def locations(tmp_path: Path) -> Locations:
    settings = tmp_path / "settings"
    return Locations(settings, settings / "config.toml", tmp_path / "data")


# ---- 型の既定値 ----


def test_the_new_fields_are_optional_with_defaults():
    device = make()
    assert (device.key_file, device.jump_hosts, device.keepalive, device.legacy_ssh) == (None, (), 30, False)
    assert Device("a", "192.0.2.1", "ssh", 22, None, "utf-8", None, ("x",)) == replace(device, name="a", host="192.0.2.1", folder=("x",))


def test_the_jump_limit_is_the_same_in_settings_and_terminal():
    from commandpilot.terminal.ssh_open import DEFAULT_KEEPALIVE_SECONDS, MAX_JUMPS

    assert model.MAX_JUMPS == MAX_JUMPS == 5
    assert model.DEFAULT_KEEPALIVE == DEFAULT_KEEPALIVE_SECONDS == 30


# ---- 欄の確かめ ----


def test_key_file_checks():
    assert model.check_key_file("ssh", None) is None
    assert model.check_key_file("ssh", "  ~/.ssh/id_ed25519 ") == "~/.ssh/id_ed25519"
    for bad in ("", "   ", "a\nb", "a\x00b"):
        with pytest.raises(FieldError):
            model.check_key_file("ssh", bad)
    with pytest.raises(FieldError):
        model.check_key_file("ssh", 5)  # type: ignore[arg-type]
    for kind in ("telnet", "serial"):
        with pytest.raises(FieldError):
            model.check_key_file(kind, "~/id")
        assert model.check_key_file(kind, None) is None


def test_jump_hosts_checks():
    assert model.check_jump_hosts("ssh", [], "core1") == ()
    assert model.check_jump_hosts("telnet", [], "core1") == ()  # 空なら方式を問わない
    assert model.check_jump_hosts("ssh", ["bastion01", " bastion02 "], "core1") == ("bastion01", "bastion02")
    assert model.check_jump_hosts("ssh", ["a", "b", "c", "d", "e"], "core1") == ("a", "b", "c", "d", "e")
    with pytest.raises(FieldError):
        model.check_jump_hosts("telnet", ["bastion01"], "core1")
    with pytest.raises(FieldError):
        model.check_jump_hosts("ssh", ["a", "b", "c", "d", "e", "f"], "core1")  # 6段以上
    with pytest.raises(FieldError):
        model.check_jump_hosts("ssh", ["bastion01", "BASTION01"], "core1")  # 重なり（大文字小文字は区別しない）
    with pytest.raises(FieldError):
        model.check_jump_hosts("ssh", ["bastion01", "Core1"], "core1")  # 自分自身
    for bad in ([""], ["a\nb"], [3], "bastion01"):
        with pytest.raises(FieldError):
            model.check_jump_hosts("ssh", bad, "core1")  # type: ignore[arg-type]


def test_keepalive_checks():
    assert model.check_keepalive(0) == 0 and model.check_keepalive(30) == 30 and model.check_keepalive(86400) == 86400
    for bad in (-1, True, 1.5, "30", None):
        with pytest.raises(FieldError):
            model.check_keepalive(bad)  # type: ignore[arg-type]


def test_legacy_ssh_checks():
    assert model.check_legacy_ssh("ssh", True) is True and model.check_legacy_ssh("ssh", False) is False
    assert model.check_legacy_ssh("telnet", False) is False
    with pytest.raises(FieldError):
        model.check_legacy_ssh("telnet", True)
    with pytest.raises(FieldError):
        model.check_legacy_ssh("serial", True)
    for bad in (1, "true", None):
        with pytest.raises(FieldError):
            model.check_legacy_ssh("ssh", bad)  # type: ignore[arg-type]


def test_the_whole_list_check_covers_the_new_fields(tmp_path: Path):
    devices = DeviceList(roots=[Folder("本社")], devices=[make("old", "telnet", key_file="~/id")])
    with pytest.raises(FieldError):
        model.check_device_list(devices)
    with pytest.raises(DevicesFileError):
        save_devices(tmp_path / "devices.json", devices)
    assert not (tmp_path / "devices.json").exists()


@pytest.mark.parametrize(("text", "expected"), [
    ("", ()), ("   ", ()), ("bastion01", ("bastion01",)), ("bastion01,bastion02", ("bastion01", "bastion02")),
    (" bastion01 , bastion02 ", ("bastion01", "bastion02")),
])
def test_parse_jump_hosts_text(text: str, expected: tuple[str, ...]):
    assert model.parse_jump_hosts_text(text) == expected


@pytest.mark.parametrize("text", ["a,,b", ",a", "a,", " , "])
def test_parse_jump_hosts_text_rejects_empty_items(text: str):
    with pytest.raises(FieldError):
        model.parse_jump_hosts_text(text)


@pytest.mark.parametrize(("text", "expected"), [("", 30), ("  ", 30), ("0", 0), ("45", 45), (" 60 ", 60)])
def test_parse_keepalive_text(text: str, expected: int):
    assert model.parse_keepalive_text(text) == expected


@pytest.mark.parametrize("text", ["-1", "1.5", "abc", "３０", "30秒"])
def test_parse_keepalive_text_rejects(text: str):
    with pytest.raises(FieldError):
        model.parse_keepalive_text(text)


@pytest.mark.parametrize(("text", "expected"), [
    ("", False), ("  ", False),
    ("はい", True), ("true", True), ("TRUE", True), ("True", True), ("yes", True), ("YES", True), ("1", True),
    ("いいえ", False), ("false", False), ("FALSE", False), ("no", False), ("No", False), ("0", False),
])
def test_parse_bool_text(text: str, expected: bool):
    assert model.parse_bool_text(text, "古いSSH") is expected


@pytest.mark.parametrize("text", ["2", "オン", "y", "maybe"])
def test_parse_bool_text_rejects(text: str):
    with pytest.raises(FieldError):
        model.parse_bool_text(text, "古いSSH")


# ---- devices.json ----


def sample() -> DeviceList:
    return DeviceList(
        roots=[Folder("本社")],
        devices=[
            make("bastion01", host="192.0.2.1"),
            make("core1", host="192.0.2.10", key_file="~/.ssh/id_ed25519", jump_hosts=("bastion01",), keepalive=0,
                 legacy_ssh=True),
            make("old-sw", "telnet", host="198.51.100.5"),
        ],
    )


def test_round_trip_with_the_new_fields(tmp_path: Path):
    path = tmp_path / "devices.json"
    original = sample()
    save_devices(path, original)
    loaded = load_devices(path)
    assert loaded == original
    core = loaded.find_device("core1")
    assert core is not None
    assert (core.key_file, core.jump_hosts, core.keepalive, core.legacy_ssh) == ("~/.ssh/id_ed25519", ("bastion01",), 0, True)
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["schema_version"] == "1"  # 版は上げない
    assert data["devices"][1]["key_file"] == "~/.ssh/id_ed25519" and data["devices"][1]["jump_hosts"] == ["bastion01"]
    assert data["devices"][0]["key_file"] is None and data["devices"][0]["keepalive"] == 30
    assert all({"key_file", "jump_hosts", "keepalive", "legacy_ssh"} <= set(item) for item in data["devices"])  # 書くときは全部


def _old_file(tmp_path: Path) -> Path:
    """REQ-16 のときの形（4つの欄が無い）。"""
    data = to_data(sample())
    for item in data["devices"]:
        for key in ("key_file", "jump_hosts", "keepalive", "legacy_ssh"):
            del item[key]
    path = tmp_path / "devices.json"
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return path


def test_an_old_file_without_the_new_fields_reads_with_defaults(tmp_path: Path):
    loaded = load_devices(_old_file(tmp_path))
    for device in loaded.devices:
        assert (device.key_file, device.jump_hosts, device.keepalive, device.legacy_ssh) == (None, (), 30, False)
    assert [d.name for d in loaded.devices] == ["bastion01", "core1", "old-sw"]


def test_some_new_fields_may_be_omitted(tmp_path: Path):
    data = to_data(sample())
    del data["devices"][1]["keepalive"]
    del data["devices"][1]["legacy_ssh"]
    path = tmp_path / "devices.json"
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    core = load_devices(path).find_device("core1")
    assert core is not None and core.keepalive == 30 and core.legacy_ssh is False and core.jump_hosts == ("bastion01",)


def test_an_unknown_device_field_is_still_an_error(tmp_path: Path):
    data = to_data(sample())
    data["devices"][0]["jump_host"] = []  # 名前の書き間違いは知らない欄
    path = tmp_path / "devices.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(DevicesFileError) as caught:
        load_devices(path)
    assert "devices[0].jump_host" in str(caught.value) and "知らない欄" in str(caught.value)


@pytest.mark.parametrize(("key", "value", "where"), [
    ("key_file", 5, "devices[1].key_file"),
    ("key_file", "", "devices[1].key_file"),
    ("jump_hosts", "bastion01", "devices[1].jump_hosts"),
    ("jump_hosts", [1], "devices[1].jump_hosts"),
    ("jump_hosts", ["core1"], "devices[1].jump_hosts"),
    ("jump_hosts", ["a", "b", "c", "d", "e", "f"], "devices[1].jump_hosts"),
    ("keepalive", "30", "devices[1].keepalive"),
    ("keepalive", True, "devices[1].keepalive"),
    ("keepalive", -5, "devices[1].keepalive"),
    ("legacy_ssh", "true", "devices[1].legacy_ssh"),
    ("legacy_ssh", 1, "devices[1].legacy_ssh"),
])
def test_wrong_values_are_errors_with_the_location(tmp_path: Path, key: str, value, where: str):
    data = to_data(sample())
    data["devices"][1][key] = value
    path = tmp_path / "devices.json"
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(DevicesFileError) as caught:
        load_devices(path)
    assert where in str(caught.value)


@pytest.mark.parametrize(("key", "value"), [("key_file", "~/id"), ("jump_hosts", ["bastion01"]), ("legacy_ssh", True)])
def test_ssh_only_fields_on_a_telnet_device_are_errors(tmp_path: Path, key: str, value):
    data = to_data(sample())
    data["devices"][2][key] = value
    path = tmp_path / "devices.json"
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(DevicesFileError) as caught:
        load_devices(path)
    assert f"devices[2].{key}" in str(caught.value) and "SSH の機器だけ" in str(caught.value)


def test_keepalive_may_be_set_on_a_telnet_device(tmp_path: Path):
    data = to_data(sample())
    data["devices"][2]["keepalive"] = 10
    path = tmp_path / "devices.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    assert load_devices(path).find_device("old-sw").keepalive == 10  # type: ignore[union-attr]


def test_a_missing_jump_device_does_not_make_the_whole_list_unreadable(tmp_path: Path):
    """踏み台の機器が一覧に無いことは、読むときではなく、つなぐときに確かめる。"""
    data = to_data(sample())
    data["devices"] = [d for d in data["devices"] if d["name"] != "bastion01"]
    path = tmp_path / "devices.json"
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    loaded = load_devices(path)
    with pytest.raises(JumpError):
        jump_chain(loaded, loaded.find_device("core1"))  # type: ignore[arg-type]


# ---- 踏み台の組み立て ----


def chain_list(*devices: Device) -> DeviceList:
    return DeviceList(roots=[Folder("本社")], devices=list(devices))


def test_jump_chain_builds_the_devices_in_order():
    b1, b2 = make("bastion01", host="192.0.2.1"), make("bastion02", host="192.0.2.2")
    core = make("core1", jump_hosts=("bastion02", "Bastion01"))  # 名前は大文字小文字を区別しない
    assert jump_chain(chain_list(b1, b2, core), core) == (b2, b1)
    assert jump_chain(chain_list(b1, b2, core), b1) == ()


def test_jump_chain_does_not_follow_the_jumps_of_a_jump_device():
    b1 = make("bastion01", host="192.0.2.1", jump_hosts=("bastion02",))
    b2 = make("bastion02", host="192.0.2.2")
    core = make("core1", jump_hosts=("bastion01",))
    assert jump_chain(chain_list(b1, b2, core), core) == (b1,)  # 機器の欄の並びだけ


def test_jump_chain_errors():
    b1 = make("bastion01", host="192.0.2.1")
    telnet = make("tel1", "telnet", host="192.0.2.3")
    with pytest.raises(JumpError) as caught:
        jump_chain(chain_list(b1, make("core1", jump_hosts=("nothing",))), make("core1", jump_hosts=("nothing",)))
    assert "nothing" in str(caught.value) and "機器一覧にありません" in str(caught.value)
    core = make("core1", jump_hosts=("tel1",))
    with pytest.raises(JumpError) as caught:
        jump_chain(chain_list(telnet, core), core)
    assert "SSH の機器ではありません" in str(caught.value)
    names = tuple(f"b{i}" for i in range(6))
    many = [make(name, host=f"192.0.2.{20 + i}") for i, name in enumerate(names)]
    core = make("core1", jump_hosts=names)  # 型の確かめを通らない手作りの値でも、組み立てで6段以上を止める
    with pytest.raises(JumpError):
        jump_chain(chain_list(*many, core), core)
    dup = make("core1", jump_hosts=("bastion01", "BASTION01"))
    with pytest.raises(JumpError):
        jump_chain(chain_list(b1, dup), dup)
    selfish = make("core1", jump_hosts=("Core1",))
    with pytest.raises(JumpError):
        jump_chain(chain_list(selfish), selfish)


def test_five_jumps_are_built():
    names = tuple(f"b{i}" for i in range(5))
    many = [make(name, host=f"192.0.2.{20 + i}") for i, name in enumerate(names)]
    core = make("core1", jump_hosts=names)
    assert [d.name for d in jump_chain(chain_list(*many, core), core)] == list(names)


# ---- TSV・Excel の任意の列 ----

HEADER = "名前\tホスト\t方式\tフォルダ\t鍵ファイル\t踏み台\tキープアライブ\t古いSSH"


def _tsv(path: Path, lines: list[str]) -> Path:
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def test_the_new_columns_are_optional_and_read_in_japanese_and_english(tmp_path: Path):
    table = read_table(_tsv(tmp_path / "a.tsv", [
        HEADER,
        "bastion01\t192.0.2.1\tssh\t本社\t\t\t\t",
        "core1\t192.0.2.10\tssh\t本社\t~/.ssh/id_ed25519\tbastion01\t0\tはい",
    ]))
    assert table.columns == ("name", "host", "kind", "folder", "key_file", "jump_hosts", "keepalive", "legacy_ssh")
    english = read_table(_tsv(tmp_path / "b.tsv", ["name\thost\tkind\tfolder\tKey_File\tJUMP_HOSTS\tkeepalive\tLEGACY_SSH",
                                                   "a\t192.0.2.1\tssh\t本社\t\t\t\t"]))
    assert english.columns == table.columns
    plain = read_table(_tsv(tmp_path / "c.tsv", ["名前\tホスト\t方式\tフォルダ", "a\t192.0.2.1\tssh\t本社"]))
    assert plain.columns == ("name", "host", "kind", "folder")  # 任意なので無くてもよい


def test_import_reads_the_new_columns_and_empty_cells_are_defaults(tmp_path: Path, locations: Locations):
    source = _tsv(tmp_path / "a.tsv", [
        HEADER,
        "bastion01\t192.0.2.1\tssh\t本社\t\t\t\t",
        "core1\t192.0.2.10\tssh\t本社\t~/.ssh/id_ed25519\t bastion01 \t0\tTRUE",
        "core2\t192.0.2.11\tssh\t本社\t\t\t45\tno",
    ])
    outcome = run_import(source, locations)
    assert outcome.exit_code == 0 and outcome.written, outcome.plan.errors
    loaded = load_devices(devices_path(locations))
    bastion, core, core2 = (loaded.find_device(n) for n in ("bastion01", "core1", "core2"))
    assert (bastion.key_file, bastion.jump_hosts, bastion.keepalive, bastion.legacy_ssh) == (None, (), 30, False)  # type: ignore[union-attr]
    assert (core.key_file, core.jump_hosts, core.keepalive, core.legacy_ssh) == (  # type: ignore[union-attr]
        "~/.ssh/id_ed25519", ("bastion01",), 0, True)
    assert (core2.keepalive, core2.legacy_ssh) == (45, False)  # type: ignore[union-attr]
    assert jump_chain(loaded, core)[0].name == "bastion01"  # type: ignore[arg-type]


def test_import_errors_name_the_row_and_the_japanese_column(tmp_path: Path, locations: Locations):
    source = _tsv(tmp_path / "a.tsv", [
        HEADER,
        "a\t192.0.2.1\ttelnet\t本社\t~/id\t\t\t",
        "b\t192.0.2.2\tssh\t本社\t\ta,,b\t\t",
        "c\t192.0.2.3\tssh\t本社\t\t\tabc\t",
        "d\t192.0.2.4\tssh\t本社\t\t\t\tmaybe",
        "e\t192.0.2.5\ttelnet\t本社\t\t\t\tyes",
        "f\t192.0.2.6\tssh\t本社\t\tx,y,z,u,v,w\t\t",
        "g\t192.0.2.7\tssh\t本社\t\tg\t\t",
    ])
    outcome = run_import(source, locations)
    assert outcome.exit_code == 2 and not outcome.written
    found = {(i.row, i.column) for i in outcome.plan.errors}
    assert found == {(2, "秘密鍵ファイル"), (3, "踏み台"), (4, "キープアライブ"), (5, "レガシーSSH"), (6, "レガシーSSH"),
                     (7, "踏み台"), (8, "踏み台")}
    assert not devices_path(locations).exists()  # 1行でも誤りがあれば何も書かない


def test_import_same_name_with_a_different_new_field_is_reported_not_changed(tmp_path: Path, locations: Locations):
    first = _tsv(tmp_path / "a.tsv", [HEADER, "core1\t192.0.2.10\tssh\t本社\t~/id_a\t\t30\t"])
    assert run_import(first, locations).written
    same = run_import(first, locations)
    assert [s.name for s in same.plan.skipped] == ["core1"] and not same.plan.existing  # 同じなら飛ばす
    second = _tsv(tmp_path / "b.tsv", [HEADER, "core1\t192.0.2.10\tssh\t本社\t~/id_b\t\t0\tはい"])
    outcome = run_import(second, locations)
    assert outcome.exit_code == 0 and not outcome.written
    assert len(outcome.plan.existing) == 1
    assert set(outcome.plan.existing[0].differing) == {"秘密鍵ファイル", "キープアライブ", "レガシーSSH"}
    assert load_devices(devices_path(locations)).find_device("core1").key_file == "~/id_a"  # type: ignore[union-attr]


def test_import_reads_excel_true_false_and_numeric_cells(tmp_path: Path, locations: Locations):
    from openpyxl import Workbook

    book = Workbook()
    sheet = book.active
    sheet.append(["名前", "ホスト", "方式", "フォルダ", "鍵ファイル", "踏み台", "キープアライブ", "古いSSH"])
    sheet.append(["bastion01", "192.0.2.1", "ssh", "本社", None, None, None, None])
    sheet.append(["core1", "192.0.2.10", "ssh", "本社", "~/id", "bastion01", 20, True])
    sheet.append(["core2", "192.0.2.11", "ssh", "本社", None, None, 0, False])
    path = tmp_path / "a.xlsx"
    book.save(path)
    outcome = run_import(path, locations)
    assert outcome.exit_code == 0, outcome.plan.errors
    loaded = load_devices(devices_path(locations))
    core, core2 = loaded.find_device("core1"), loaded.find_device("core2")
    assert (core.key_file, core.jump_hosts, core.keepalive, core.legacy_ssh) == ("~/id", ("bastion01",), 20, True)  # type: ignore[union-attr]
    assert (core2.keepalive, core2.legacy_ssh) == (0, False)  # type: ignore[union-attr]


def test_an_unknown_header_still_lists_the_new_labels(tmp_path: Path):
    with pytest.raises(TableError) as caught:
        read_table(_tsv(tmp_path / "a.tsv", ["名前\tホスト\t方式\t謎", "a\tb\tssh\tc"]))
    text = str(caught.value)
    for label in ("秘密鍵ファイル", "踏み台", "キープアライブ", "レガシーSSH"):
        assert label in text


def test_table_columns_include_the_new_ones():
    from commandpilot.settings.devices import table

    assert {table.COL_KEY_FILE, table.COL_JUMP_HOSTS, table.COL_KEEPALIVE, table.COL_LEGACY_SSH} <= set(table.COLUMNS)
    assert {table.COL_KEY_FILE, table.COL_JUMP_HOSTS, table.COL_KEEPALIVE, table.COL_LEGACY_SSH}.isdisjoint(
        table.REQUIRED_COLUMNS)
    assert importer.EXIT_REJECTED == 2


# ---- known_hosts.json の場所 ----


def test_known_hosts_path_is_in_the_data_folder_and_does_not_create_it(tmp_path: Path):
    locations = Locations(tmp_path / "settings", tmp_path / "settings" / "config.toml", tmp_path / "data")
    assert known_hosts_path(locations) == tmp_path / "data" / "known_hosts.json"
    assert not (tmp_path / "data").exists()


def test_known_hosts_path_follows_the_resolved_data_folder(tmp_path: Path):
    from commandpilot.settings.paths import resolve_locations

    resolved = resolve_locations(frozen=False, environ={"COMMANDPILOT_DATA": str(tmp_path / "cp")}, home=tmp_path)
    assert known_hosts_path(resolved) == resolved.data_dir / "known_hosts.json"
    assert known_hosts_path(resolved).parent == resolved.data_dir
