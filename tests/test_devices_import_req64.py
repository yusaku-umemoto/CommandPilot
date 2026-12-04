"""REQ-64：機器一覧の取り込みの見出しを新しい名前にし、古い名前も別名として受け付け続ける。値はすべて架空（192.0.2.0/24 など）。"""

from __future__ import annotations

from pathlib import Path

import pytest

from commandpilot.settings.devices import table as table_module
from commandpilot.settings.devices.importer import run_import
from commandpilot.settings.devices.store import devices_path, load_devices
from commandpilot.settings.devices.table import LABELS, TableError, read_table
from commandpilot.settings.paths import Locations

NEW_HEADERS = ["機器名", "ホスト", "接続方式", "ポート", "ユーザー名", "プロンプトのホスト名", "秘密鍵ファイル", "レガシーSSH", "Enter送信コード", "認証情報", "ウィンドウサイズを通知しない", "終了マーカーを使わない", "フォルダ"]
OLD_HEADERS = ["名前", "ホスト", "方式", "ポート", "ユーザー名", "ホスト名", "鍵ファイル", "古いSSH", "Enter改行", "資格情報", "窓の大きさを知らせない", "目印を使わない", "フォルダ"]
COLUMNS = ["name", "host", "kind", "port", "username", "hostname", "key_file", "legacy_ssh", "enter", "credential", "no_resize_notice", "no_marker", "folder"]
ROW = ["core1", "192.0.2.10", "ssh", "22", "admin", "core-sw01", "keys/id_demo", "TRUE", "CRLF", "demo-cred", "TRUE", "TRUE", "東京/本社"]


@pytest.fixture
def locations(tmp_path: Path) -> Locations:
    settings = tmp_path / "settings"
    return Locations(settings, settings / "config.toml", tmp_path / "data")


def _tsv(path: Path, header: list[str], row: list[str]) -> Path:
    path.write_text("\t".join(header) + "\n" + "\t".join(row) + "\n", encoding="utf-8")
    return path


def _xlsx(path: Path, header: list[str], row: list[str]) -> Path:
    from openpyxl import Workbook

    workbook = Workbook()
    sheet = workbook.active
    sheet.append(header)
    sheet.append(row)
    workbook.save(path)
    return path


def test_the_labels_are_the_new_names_without_spaces():
    assert [LABELS[c] for c in COLUMNS] == NEW_HEADERS
    assert not any(" " in label or "　" in label for label in LABELS.values())  # 表の列名なので、打ち間違えにくい空白なしの形


def test_a_tsv_with_only_new_headers_is_read(tmp_path: Path):
    table = read_table(_tsv(tmp_path / "a.tsv", NEW_HEADERS, ROW))
    assert list(table.columns) == COLUMNS
    assert table.rows[0].cells["name"] == "core1" and table.rows[0].cells["credential"] == "demo-cred"


def test_an_xlsx_with_only_new_headers_is_read(tmp_path: Path):
    table = read_table(_xlsx(tmp_path / "a.xlsx", NEW_HEADERS, ROW))
    assert list(table.columns) == COLUMNS


def test_a_tsv_with_only_old_headers_is_still_read(tmp_path: Path):
    table = read_table(_tsv(tmp_path / "a.tsv", OLD_HEADERS, ROW))
    assert list(table.columns) == COLUMNS


def test_an_xlsx_with_only_old_headers_is_still_read(tmp_path: Path):
    table = read_table(_xlsx(tmp_path / "a.xlsx", OLD_HEADERS, ROW))
    assert list(table.columns) == COLUMNS


def test_old_and_new_headers_can_be_mixed(tmp_path: Path):
    mixed = [new if index % 2 else old for index, (new, old) in enumerate(zip(NEW_HEADERS, OLD_HEADERS, strict=True))]
    table = read_table(_tsv(tmp_path / "a.tsv", mixed, ROW))
    assert list(table.columns) == COLUMNS


def test_the_english_headers_are_still_read(tmp_path: Path):
    table = read_table(_tsv(tmp_path / "a.tsv", COLUMNS, ROW))
    assert list(table.columns) == COLUMNS


@pytest.mark.parametrize("index", [0, 2, 5, 6, 7, 8, 9, 10, 11])
def test_the_same_column_in_old_and_new_names_is_a_duplicate_error(tmp_path: Path, index: int):
    header = [*NEW_HEADERS, OLD_HEADERS[index]]
    row = [*ROW, "x"]
    with pytest.raises(TableError, match="見出しが重なっています"):
        read_table(_tsv(tmp_path / "a.tsv", header, row))


def test_an_unknown_header_is_still_a_file_error(tmp_path: Path):
    with pytest.raises(TableError, match="知らない見出し"):
        read_table(_tsv(tmp_path / "a.tsv", [*NEW_HEADERS, "なぞの列"], [*ROW, "x"]))


def test_the_legacy_labels_cover_every_old_name_that_changed():
    changed = {old: new for old, new in zip(OLD_HEADERS, NEW_HEADERS, strict=True) if old != new}
    assert len(changed) == 9
    legacy = table_module.LEGACY_LABELS
    for old in changed:
        assert old in legacy


def test_a_device_list_in_old_headers_is_imported_the_same_as_in_new_headers(tmp_path: Path, locations: Locations):
    old = run_import(_tsv(tmp_path / "old.tsv", OLD_HEADERS, ROW), locations)
    assert old.exit_code == 0 and old.written
    old_devices = load_devices(devices_path(locations)).devices
    other = Locations(tmp_path / "s2", tmp_path / "s2" / "config.toml", tmp_path / "d2")
    new = run_import(_tsv(tmp_path / "new.tsv", NEW_HEADERS, ROW), other)
    assert new.exit_code == 0 and new.written
    assert load_devices(devices_path(other)).devices == old_devices


def test_a_field_error_names_the_column_with_the_new_name(tmp_path: Path, locations: Locations):
    bad = list(ROW)
    bad[8] = "XX"  # Enter送信コードが不正
    outcome = run_import(_tsv(tmp_path / "a.tsv", OLD_HEADERS, bad), locations)  # 古い見出しのファイルでも、エラーの欄名は新しい名前
    assert outcome.exit_code == 2
    columns = [e.column for e in outcome.plan.errors]
    assert "Enter送信コード" in columns
    assert "Enter改行" not in columns
    assert not devices_path(locations).exists()
