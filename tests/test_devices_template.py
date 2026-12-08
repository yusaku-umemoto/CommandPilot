"""REQ-95：取り込み用のひな形（settings/devices/template.py）。値はすべて架空（アドレスは 192.0.2.0/24）。"""

from __future__ import annotations

import zipfile
from pathlib import Path

import pytest
from openpyxl import Workbook, load_workbook

from commandpilot.settings.devices import importer, model, table, template
from commandpilot.settings.devices.editing import NewDeviceDefaults
from commandpilot.settings.devices.model import DeviceList, Folder
from commandpilot.settings.devices.table import COLUMNS, LABELS, read_table


def _headers() -> list[str]:
    return [LABELS[c] for c in COLUMNS]


def test_headers_come_from_the_table() -> None:
    assert template.headers() == _headers()
    assert len(template.headers()) == len(COLUMNS) == 27


@pytest.mark.parametrize("name", ["t.xlsx", "t.csv"])
def test_written_file_reads_back_with_the_same_columns(tmp_path: Path, name: str) -> None:
    written = template.write_template(tmp_path / name)
    assert written.path == tmp_path / name
    loaded = read_table(tmp_path / name)
    assert loaded.columns == COLUMNS
    assert loaded.rows == ()  # 機器を渡さなければ、見出しだけ（記入例は1枚目に入れない）


def test_xlsx_has_two_sheets_with_the_header_first(tmp_path: Path) -> None:
    template.write_template(tmp_path / "t.xlsx")
    book = load_workbook(tmp_path / "t.xlsx")
    try:
        assert book.sheetnames == [template.HEADER_SHEET, template.NOTES_SHEET, template.EXAMPLES_SHEET]
        first = book.worksheets[0]
        assert [c.value for c in first[1]] == _headers()
        assert first.max_row == 1
        assert first.freeze_panes == "A2"
        assert all(c.font.bold for c in first[1])
    finally:
        book.close()


def test_notes_sheet_lists_every_column_and_choices_from_model(tmp_path: Path) -> None:
    template.write_template(tmp_path / "t.xlsx")
    book = load_workbook(tmp_path / "t.xlsx")
    try:
        rows = [[c or "" for c in row] for row in book.worksheets[1].iter_rows(values_only=True)]
    finally:
        book.close()
    assert tuple(rows[0]) == template.NOTES_HEADER
    by_column = {row[1]: row for row in rows[1:] if row[1]}
    assert tuple(by_column) == COLUMNS  # 説明が全部の列にあり、並びも同じ
    for column in COLUMNS:
        label, english, required, how, empty = by_column[column]
        assert label == LABELS[column]
        assert required == (template.REQUIRED_TEXT if column in table.REQUIRED_COLUMNS else template.OPTIONAL_TEXT)
        assert how.strip() and empty.strip()
    # 選べる値は model.py の表から出ている
    for column, values in {
        table.COL_KIND: model.KINDS, table.COL_ENCODING: model.ENCODINGS, table.COL_PARITY: model.PARITIES,
        table.COL_FLOW_CONTROL: model.FLOW_CONTROLS, table.COL_DATA_BITS: model.DATA_BITS,
        table.COL_STOP_BITS: model.STOP_BITS, table.COL_ENTER: model.ENTERS, table.COL_BACKSPACE: model.BACKSPACES,
        table.COL_SHELL: model.SHELL_KINDS, table.COL_PLATFORM: model.PLATFORMS,
    }.items():
        for value in values:
            assert str(value) in by_column[column][3], (column, value)
    assert str(model.DEFAULT_KEEPALIVE) in by_column[table.COL_KEEPALIVE][3]
    assert str(model.MAX_JUMPS) in by_column[table.COL_JUMP_HOSTS][3]
    assert model.PATH_SEPARATOR in by_column[table.COL_FOLDER][3]
    for word in (*model.TRUE_WORDS, *model.FALSE_WORDS):
        assert word in by_column[table.COL_LEGACY_SSH][3]
    for word in (*model.ON_WORDS, *model.OFF_WORDS):
        assert word in by_column[table.COL_DTR][3]
    # 注意の行（読むのは1枚目だけ・古い見出しも読める・パスワードの列は無い）
    notes = "\n".join(row[0] for row in rows if row[0].startswith("注意"))
    assert "1枚目" in notes and "古い名前" in notes and "パスワードの列はありません" in notes
    assert not any("password" in str(c).casefold() or "パスワード" in str(c) and c != "" and "ありません" not in str(c)
                   for row in rows[1:len(COLUMNS) + 1] for c in row[:3])


def test_notes_cover_exactly_the_columns() -> None:
    """列が増えて説明の書き漏れがあれば、ここで分かる。"""
    assert set(template.notes()) == set(COLUMNS)


def _fill_xlsx(path: Path) -> None:
    book = load_workbook(path)
    sheet = book.worksheets[0]
    row = {table.COL_NAME: "core-sw1", table.COL_HOST: "192.0.2.10", table.COL_KIND: "ssh", table.COL_FOLDER: "東京"}
    sheet.append([row.get(c, "") for c in COLUMNS])
    book.save(path)
    book.close()


def test_filled_xlsx_imports(tmp_path: Path) -> None:
    template.write_template(tmp_path / "t.xlsx")
    _fill_xlsx(tmp_path / "t.xlsx")
    plan = importer.plan_import(tmp_path / "t.xlsx", DeviceList(roots=[Folder("東京")], devices=[]))
    assert not plan.errors
    assert [d.name for d in plan.add] == ["core-sw1"]
    assert plan.add[0].host == "192.0.2.10"


def test_filled_csv_imports(tmp_path: Path) -> None:
    path = tmp_path / "t.csv"
    template.write_template(path)
    row = ["" for _ in COLUMNS]
    row[COLUMNS.index(table.COL_NAME)] = "edge-r1"
    row[COLUMNS.index(table.COL_HOST)] = "192.0.2.20"
    row[COLUMNS.index(table.COL_KIND)] = "telnet"
    row[COLUMNS.index(table.COL_FOLDER)] = "大阪"
    with path.open("ab") as f:
        f.write((",".join(row) + "\r\n").encode("utf-8"))
    plan = importer.plan_import(path, DeviceList(roots=[], devices=[]))
    assert not plan.errors
    assert [d.name for d in plan.add] == ["edge-r1"]


def test_first_sheet_is_the_one_read(tmp_path: Path) -> None:
    template.write_template(tmp_path / "t.xlsx")
    with zipfile.ZipFile(tmp_path / "t.xlsx") as z:
        assert "xl/worksheets/sheet1.xml" in z.namelist()
    book = load_workbook(tmp_path / "t.xlsx")
    try:
        assert book.worksheets[0].title == template.HEADER_SHEET
    finally:
        book.close()


def test_csv_is_utf8_bom_and_crlf(tmp_path: Path) -> None:
    template.write_template(tmp_path / "t.csv")
    raw = (tmp_path / "t.csv").read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf")
    assert raw.endswith(b"\r\n")
    assert raw.count(b"\r\n") == 1
    assert b"\n" not in raw.replace(b"\r\n", b"")
    assert raw[3:].decode("utf-8").rstrip("\r\n").split(",") == _headers()


@pytest.mark.parametrize("name", ["t.xlsx", "t.csv", "T.CSV"])
def test_existing_file_is_not_overwritten(tmp_path: Path, name: str) -> None:
    path = tmp_path / name
    path.write_bytes(b"keep me")
    with pytest.raises(template.TemplateError, match="上書きしません"):
        template.write_template(path)
    assert path.read_bytes() == b"keep me"


def test_missing_folder_and_wrong_suffix_write_nothing(tmp_path: Path) -> None:
    with pytest.raises(template.TemplateError, match="保存先のフォルダがありません"):
        template.write_template(tmp_path / "nope" / "t.csv")
    assert not (tmp_path / "nope").exists()
    for name in ("t.tsv", "t.xls", "t", "t.txt"):
        with pytest.raises(template.TemplateError, match="xlsx"):
            template.write_template(tmp_path / name)
        assert not (tmp_path / name).exists()
    assert list(tmp_path.iterdir()) == []


def test_directory_name_is_refused(tmp_path: Path) -> None:
    (tmp_path / "d.csv").mkdir()
    with pytest.raises(template.TemplateError):
        template.write_template(tmp_path / "d.csv")


def test_unwritable_folder_gives_a_reason(tmp_path: Path) -> None:
    folder = tmp_path / "ro"
    folder.mkdir()
    folder.chmod(0o500)
    try:
        with pytest.raises(template.TemplateError, match="作れません"):
            template.write_template(folder / "t.csv")
    finally:
        folder.chmod(0o700)
    assert list(folder.iterdir()) == []


def test_failure_while_writing_removes_the_partial_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    real_open = Path.open

    class Broken:
        def __init__(self, handle) -> None:  # noqa: ANN001
            self._handle = handle

        def __enter__(self):  # noqa: ANN204
            return self

        def __exit__(self, *exc) -> None:  # noqa: ANN002
            self._handle.close()

        def write(self, data: bytes) -> None:
            self._handle.write(data[:5])
            raise OSError(28, "No space left on device")

    def fake_open(self: Path, mode: str = "r", *args, **kwargs):  # noqa: ANN002, ANN003
        handle = real_open(self, mode, *args, **kwargs)
        return Broken(handle) if mode == "xb" else handle

    monkeypatch.setattr(Path, "open", fake_open)
    with pytest.raises(template.TemplateError, match="書けません"):
        template.write_template(tmp_path / "t.csv")
    assert not (tmp_path / "t.csv").exists()


def test_xlsx_without_openpyxl_is_refused_with_a_reason(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import builtins

    real = builtins.__import__

    def fake(name, *args, **kwargs):  # noqa: ANN001, ANN002, ANN003
        if name.startswith("openpyxl"):
            raise ImportError(name)
        return real(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake)
    with pytest.raises(template.TemplateError, match="openpyxl"):
        template.write_template(tmp_path / "t.xlsx")
    assert not (tmp_path / "t.xlsx").exists()


def test_a_workbook_made_by_hand_with_the_same_header_also_imports(tmp_path: Path) -> None:
    """比べの基準：自分で作った見出しだけの表と、ひな形が同じ見出しになる。"""
    book = Workbook()
    book.active.append(_headers())
    book.save(tmp_path / "hand.xlsx")
    template.write_template(tmp_path / "t.xlsx")
    assert read_table(tmp_path / "hand.xlsx").columns == read_table(tmp_path / "t.xlsx").columns


def _plan_with(tmp_path: Path, kind: str, defaults: NewDeviceDefaults, sub: str):
    (tmp_path / sub).mkdir()
    path = tmp_path / sub / f"{kind}.csv"
    template.write_template(path)
    row = ["" for _ in COLUMNS]  # 空の欄は全部空のまま
    row[COLUMNS.index(table.COL_NAME)] = f"dev-{kind}"
    row[COLUMNS.index(table.COL_HOST)] = "192.0.2.30" if kind != "serial" else "COM3"
    row[COLUMNS.index(table.COL_KIND)] = kind
    row[COLUMNS.index(table.COL_FOLDER)] = "テスト"
    with path.open("ab") as f:
        f.write((",".join(row) + "\r\n").encode("utf-8"))
    plan = importer.plan_import(path, DeviceList(roots=[], devices=[]), None, defaults)
    assert not plan.errors, plan.errors
    return plan.add[0]


def test_empty_cells_described_as_following_the_new_device_defaults_really_follow_them(tmp_path: Path) -> None:
    """列の説明の「空のとき」と、実際の取り込みの動きが合う（レガシーSSH は弱い暗号を許す設定なので、特に）。"""
    follow = {column for column, (_, empty) in template.notes().items() if "新しい機器の最初の値" in empty}
    assert follow == {table.COL_ENCODING, table.COL_ENTER, table.COL_BACKSPACE, table.COL_LEGACY_SSH}
    off = NewDeviceDefaults()
    on = NewDeviceDefaults(encoding="shift_jis", enter="CRLF", backspace="BS", legacy_ssh=True)
    ssh_off = _plan_with(tmp_path, "ssh", off, "a")
    ssh_on = _plan_with(tmp_path, "ssh", on, "b")
    assert ssh_off.legacy_ssh is False and ssh_on.legacy_ssh is True  # 空のまま取り込むと、最初の値がオンならオンになる
    assert (ssh_on.encoding, ssh_on.enter, ssh_on.backspace) == ("shift_jis", "CRLF", "BS")
    assert (ssh_off.encoding, ssh_off.enter, ssh_off.backspace) == (model.DEFAULT_ENCODING, model.DEFAULT_ENTER, model.DEFAULT_BACKSPACE)
    assert _plan_with(tmp_path, "telnet", on, "c").legacy_ssh is False  # SSH の機器だけに効く（説明にも「SSH のみ」）
    legacy_note = template.notes()[table.COL_LEGACY_SSH]
    assert "SSH のみ" in legacy_note[0] and "default_legacy_ssh" in legacy_note[1]


def test_host_and_folder_notes_cover_what_the_import_accepts() -> None:
    notes = template.notes()
    host = notes[table.COL_HOST][0]
    assert "COM3" in host and "/dev/" in host and "port:" in host and "usb:" in host
    for text in ("COM3", "/dev/ttyUSB0", "port:ttyUSB0", "usb:1a2b:3c4d:A1"):
        assert model.check_host(model.KIND_SERIAL, text)  # 説明に書いた形は、実際に受け付ける
    folder_empty = notes[table.COL_FOLDER][1]
    assert "--folder" in folder_empty and "機器一覧の登録先フォルダ" in folder_empty



# ---- 今の機器一覧を入れる（決定者 2026-12-05）
def _all_kinds() -> DeviceList:
    tokyo = ("東京", "本社")
    base = dict(username=None, hostname=None, encoding=model.ENCODINGS[-1])
    devices = [
        model.Device(name="core-sw01", host="192.0.2.1", kind="ssh", port=2222, folder=tokyo, username="admin", encoding=model.ENCODINGS[0],
                     hostname="core", key_file="~/.ssh/id_test", jump_hosts=("bastion01", "bastion02"), keepalive=0, legacy_ssh=True,
                     enter=model.ENTERS[-1], backspace=model.BACKSPACES[-1], no_resize_notice=False, shell="other", no_marker=True,
                     platform="cisco-ios", credential="社内", hop_vrf="MGMT", hop_source="Loopback0"),
        model.Device(name="plain", host="192.0.2.2", kind="ssh", port=22, folder=("大阪",), **base),
        model.Device(name="=1+1", host="192.0.2.3", kind="telnet", port=23, folder=("大阪",), no_resize_notice=True, **base),
        model.Device(name="console01", host="COM3", kind="serial", port=115200, folder=("大阪",), data_bits=7, parity="even", stop_bits=2,
                     flow_control="xonxoff", dtr=False, rts=False, **base),
    ]
    return DeviceList(roots=[Folder("東京", children=[Folder("本社")]), Folder("大阪")], devices=devices)


# 空の欄に入る「新しい機器の最初の値」が今の機器と違っても、読み直した機器は同じ
_OTHER_DEFAULTS = NewDeviceDefaults(encoding=model.ENCODINGS[1], enter=model.ENTERS[1], backspace=model.BACKSPACES[1], legacy_ssh=True)


@pytest.mark.parametrize("name", ["t.xlsx", "t.csv"])
def test_current_devices_are_written_and_read_back_as_the_same(tmp_path: Path, name: str) -> None:
    current = _all_kinds()
    written = template.write_template(tmp_path / name, current.devices)
    assert written.devices == 4
    plan = importer.plan_import(tmp_path / name, current, defaults=_OTHER_DEFAULTS)
    assert not plan.errors
    assert plan.existing == () and plan.add == ()
    assert {d.name for d in plan.skipped} == {d.name for d in current.devices}
    # 空の機器一覧に取り込めば、同じ機器になる
    fresh = importer.plan_import(tmp_path / name, DeviceList(), defaults=_OTHER_DEFAULTS)
    assert not fresh.errors
    assert sorted(fresh.add, key=lambda d: d.name) == sorted(current.devices, key=lambda d: d.name)


def test_rows_added_under_the_current_devices_are_the_only_ones_imported(tmp_path: Path) -> None:
    current = _all_kinds()
    template.write_template(tmp_path / "t.xlsx", current.devices)
    _fill_xlsx(tmp_path / "t.xlsx")
    plan = importer.plan_import(tmp_path / "t.xlsx", current)
    assert not plan.errors and [d.name for d in plan.add] == ["core-sw1"]


def test_cells_are_text_and_never_formulas(tmp_path: Path) -> None:
    template.write_template(tmp_path / "t.xlsx", _all_kinds().devices)
    book = load_workbook(tmp_path / "t.xlsx")
    try:
        cells = [c for row in book.worksheets[0].iter_rows(min_row=2) for c in row]
        assert all(c.number_format == template.TEXT_FORMAT for c in cells)
        assert {c.data_type for c in cells if c.value is not None} == {"s"}
        assert "=1+1" in {c.value for c in cells}
    finally:
        book.close()


def test_login_prompts_and_secrets_are_not_written() -> None:
    device = model.Device(name="a", host="192.0.2.9", kind="ssh", port=22, username=None, encoding=model.ENCODINGS[0], hostname=None, folder=("大阪",),
                          login_prompts=model.LoginPrompts(username=("xyz-user",), password=("xyz-pass",)))
    assert "xyz" not in "".join(template.device_rows([device])[0])
    assert set(template.device_cells(device)) == set(COLUMNS)


def test_examples_are_importable_but_not_read(tmp_path: Path) -> None:
    template.write_template(tmp_path / "t.xlsx")
    assert read_table(tmp_path / "t.xlsx").rows == ()
    book = Workbook()
    for row in (_headers(), *template.example_rows()):
        book.active.append(row)
    book.save(tmp_path / "examples.xlsx")
    plan = importer.plan_import(tmp_path / "examples.xlsx", DeviceList())
    assert not plan.errors and len(plan.add) == len(template.example_rows()) == 4


def test_a_failed_replace_keeps_the_old_file_and_leaves_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "t.csv"
    path.write_bytes(b"keep me")

    def refuse(src, dst) -> None:  # noqa: ANN001
        raise PermissionError(13, "in use")

    monkeypatch.setattr(template.os, "replace", refuse)
    with pytest.raises(template.TemplateError, match="閉じてください"):
        template.write_template(path, overwrite=True)
    assert path.read_bytes() == b"keep me"
    assert list(tmp_path.iterdir()) == [path]
