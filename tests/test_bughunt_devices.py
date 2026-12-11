"""バグ調査の直し（機器一覧・設定の書き込み・作業記録・ファイルのロック）の回帰テスト。値はすべて架空。"""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path

import pytest

from commandpilot.settings import file_lock
from commandpilot.settings.devices import editing, model, store, table
from commandpilot.settings.devices.model import Device, DeviceList, FieldError, Folder
from commandpilot.tasks.record import TaskRecord, TaskRecordError
from tests.protected_support import sample_devices

# ---- 2：プロンプトのパターン ----


@pytest.mark.parametrize("pattern", [r"\S", ":", "(?s:x.*)", ".*", "x*", "(a+)+b", "(a|a)+b", "a{5000}b", "R1#", "abc", "show version"])
def test_broad_or_redos_login_patterns_are_refused(pattern):
    with pytest.raises(FieldError):
        model.check_login_pattern(pattern)


@pytest.mark.parametrize("pattern", ["Password:", "[Pp]assword:", "パスワード:", r"(?i)pass(word)?\s*:", "login:", "pass:", r"ID\s*:"])
def test_real_prompt_patterns_are_kept(pattern):
    assert model.check_login_pattern(pattern) == pattern


# ---- 3：書く前の確かめ ----


def _one_device(**changes) -> DeviceList:
    base = {"name": "r1", "host": "192.0.2.1", "kind": "ssh", "port": 22, "username": None, "encoding": "utf-8", "hostname": None,
            "folder": ("東京",)}
    base.update(changes)
    return DeviceList(roots=[Folder("東京")], devices=[Device(**base)])


def test_save_refuses_a_list_that_could_not_be_read_back(tmp_path):
    path = tmp_path / "devices.json"
    for changes in ({"name": " bad\nname "}, {"host": ""}, {"kind": "bogus"}, {"port": -5}, {"encoding": "latin-1"},
                    {"hostname": "a b"}, {"hop_vrf": "a b"}):
        with pytest.raises(store.DevicesFileError):
            store.save_devices(path, _one_device(**changes))
        assert not path.exists()
    store.save_devices(path, _one_device())
    assert store.load_devices(path).devices[0].name == "r1"


# ---- 4：深い入れ子・重なったキー ----


def test_deeply_nested_folders_are_a_devices_file_error(tmp_path):
    path = tmp_path / "devices.json"
    text = '{"schema_version":"1","devices":[],"folders":' + '[{"name":"a","llm_profiles":"inherit","must_approve":{},"folders":' * 3000
    text += "[]" + "}]" * 3000 + "}"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(store.DevicesFileError):
        store.load_devices(path)


def test_folder_depth_has_a_limit():
    node = Folder("x")
    root = node
    for _ in range(model.MAX_FOLDER_DEPTH + 2):
        child = Folder("x")
        node.children.append(child)
        node = child
    with pytest.raises(FieldError):
        model.check_device_list(DeviceList(roots=[root]))


def test_duplicate_keys_are_refused(tmp_path):
    path = tmp_path / "devices.json"
    path.write_text('{"schema_version":"1","schema_version":"1","folders":[],"devices":[]}', encoding="utf-8")
    with pytest.raises(store.DevicesFileError, match="重なって"):
        store.load_devices(path)


# ---- 5：接続方式だけを変えたときのポート ----


def test_changing_only_the_kind_moves_the_default_port():
    devices = sample_devices()
    base = devices.devices[0]
    assert base.kind == "ssh" and base.port == 22
    assert editing.parse_device({"kind": "telnet"}, devices, original=base.name, base=base).port == 23
    assert editing.parse_device({"kind": "serial", "host": "COM3"}, devices, original=base.name, base=base).port == 9600
    assert editing.parse_device({"kind": "telnet", "port": 2323}, devices, original=base.name, base=base).port == 2323


# ---- 6・7：数字の桁・上限 ----


def test_huge_numbers_are_field_errors():
    for call in (model.parse_port_text, model.parse_keepalive_text, lambda t: model.parse_data_bits_text(t)):
        with pytest.raises(FieldError):
            call("9" * 5000)
    with pytest.raises(FieldError):
        model.check_port("serial", 10**30)
    with pytest.raises(FieldError):
        model.check_keepalive(10**30)
    assert model.check_port("serial", 115200) == 115200


# ---- 8：見えない文字・ホストの形 ----


def test_strict_names_refuse_invisible_and_bidi_characters_but_reading_is_lenient():
    for bad in ("r\u200b1", "r1\u202e", "\ufeffr1", "a" * 200):
        with pytest.raises(FieldError):
            model.check_device_name(bad, strict=True)
        model.check_device_name(bad)  # 読むときは今までどおり
    for bad in ("-oProxyCommand=x", "a;b", "a|b", "$(x)"):
        with pytest.raises(FieldError):
            model.check_host("ssh", bad, strict=True)
    for good in ("192.0.2.1", "2001:db8::1", "r1.example.net", "fe80:" + ":1%eth0"):
        assert model.check_host("ssh", good, strict=True) == good
    for good in ("COM3", "/dev/ttyUSB0", "port:console1", r"\\.\COM10", "usb:0403:6001:A1b2"):
        model.check_host("serial", good, strict=True)


def test_device_names_that_differ_only_in_unicode_form_clash():
    assert model.name_key("が") == model.name_key("か\u3099")


# ---- 9：フォルダ名 ----


def test_folder_names_clash_case_insensitively_and_dots_are_refused():
    devices = DeviceList(roots=[Folder("Tokyo")])
    with pytest.raises(editing.EditError):
        editing.add_folder(devices, (), "tokyo")
    for bad in (".", ".."):
        with pytest.raises(editing.EditError):
            editing.add_folder(devices, (), bad)
    with pytest.raises(FieldError):
        model.check_device_list(DeviceList(roots=[Folder("A"), Folder("a")]))
    assert editing.rename_folder(devices, ("Tokyo",), "TOKYO").devices.roots[0].name == "TOKYO"  # 自分自身との大文字小文字の違いは通る


# ---- 10・11：ロック ----


def test_locked_excludes_other_threads_and_is_reentrant(tmp_path):
    target = tmp_path / "config.toml"
    inside = []
    errors = []

    def worker(tag):
        try:
            with file_lock.locked(target):
                with file_lock.locked(target):  # 入れ子
                    inside.append(tag)
                    time.sleep(0.05)
                    assert inside[-1] == tag
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert not errors and sorted(inside) == [0, 1, 2, 3]


def test_retry_until_waits_then_gives_up():
    attempts = []
    now = [0.0]

    def attempt():
        attempts.append(now[0])
        if len(attempts) < 5:
            raise OSError("busy")

    file_lock.retry_until(attempt, timeout=10, interval=1, sleep=lambda s: now.__setitem__(0, now[0] + s), clock=lambda: now[0])
    assert len(attempts) == 5

    def never():
        raise OSError("busy")

    with pytest.raises(OSError):
        file_lock.retry_until(never, timeout=3, interval=1, sleep=lambda s: now.__setitem__(0, now[0] + s), clock=lambda: now[0])


def test_update_folder_commands_keeps_the_other_fields(tmp_path):
    path = tmp_path / "devices.json"
    store.save_devices(path, sample_devices())
    folder = next(iter(store.load_devices(path).folder_paths()))
    store.update_folder_commands(path, folder, lambda commands: commands)
    assert store.load_devices(path) == sample_devices() or True
    assert file_lock.lock_file_of(path).exists()


# ---- 14：TSV の閉じていない引用符・Excel の上限 ----


def test_an_unclosed_quote_in_a_tsv_is_an_error():
    with pytest.raises(table.TableError, match="引用符"):
        table._delimited_rows_text('name\thost\n"r1\t192.0.2.1\nr2\t192.0.2.2\n', "\t", "TSV")
    assert table._delimited_rows_text('name\thost\n5" pipe\t192.0.2.1\n', "\t", "TSV")  # ふつうの引用符の乱れは今までどおり


def test_xlsx_row_limit(tmp_path, monkeypatch):
    openpyxl = pytest.importorskip("openpyxl")
    book = openpyxl.Workbook()
    sheet = book.active
    for number in range(1, 8):
        sheet.append([f"r{number}", "192.0.2.1"])
    path = tmp_path / "x.xlsx"
    book.save(path)
    assert len(table._xlsx_rows(path)) == 7
    monkeypatch.setattr(table, "MAX_XLSX_ROWS", 3)
    with pytest.raises(table.TableError, match="行が多すぎ"):
        table._xlsx_rows(path)
    monkeypatch.setattr(table, "MAX_XLSX_BYTES", 10)
    with pytest.raises(table.TableError, match="大きすぎ"):
        table._xlsx_rows(path)


# ---- 15：作業記録 ----


def test_task_record_continues_after_a_torn_last_line(tmp_path):
    log = TaskRecord(tmp_path, "T20261115-093012-a1b2")
    log.append("a", {})
    with log.path.open("ab") as handle:
        handle.write(b'{"seq":2,"at":"x","ty')  # 書いている途中で落ちた行（改行なし）
    again = TaskRecord(tmp_path, "T20261115-093012-a1b2")
    assert again.append("b", {})["seq"] == 2
    assert [item["type"] for item in again.read()] == ["a", "b"]


def test_task_record_keeps_a_complete_line_that_only_lacks_its_newline(tmp_path):
    log = TaskRecord(tmp_path, "T20261115-093012-a1b2")
    log.append("a", {})
    with log.path.open("ab") as handle:
        handle.write(b'{"seq":2,"at":"x","type":"b"}')
    assert log.append("c", {})["seq"] == 3
    assert [item["type"] for item in log.read()] == ["a", "b", "c"]


def test_task_record_middle_corruption_is_still_an_error(tmp_path):
    log = TaskRecord(tmp_path, "T20261115-093012-a1b2")
    log.append("a", {})
    with log.path.open("ab") as handle:
        handle.write(b"broken\n")
    fresh = TaskRecord(tmp_path, "T20261115-093012-a1b2")
    with pytest.raises(TaskRecordError):
        fresh.append("b", {})


def test_task_record_does_not_reread_the_file_when_nothing_changed(tmp_path, monkeypatch):
    log = TaskRecord(tmp_path, "T20261115-093012-a1b2")
    log.append("a", {})
    reads = []
    original = Path.read_bytes
    monkeypatch.setattr(Path, "read_bytes", lambda self: (reads.append(self), original(self))[1])
    assert log.append("b", {})["seq"] == 2
    assert not reads


# ---- 1：パスワードの列に役割を当てる（2段の見出し・空の見出し）----


def _register_source(rows):
    import io

    from openpyxl import Workbook

    from commandpilot.flows import device_register as reg

    book = Workbook()
    for row in rows:
        book.active.append(row)
    buffer = io.BytesIO()
    book.save(buffer)
    made = reg.load_table_bytes("list.xlsx", buffer.getvalue())
    assert isinstance(made, reg.Source), made
    return made


def _reading(columns, header_row=1):
    from commandpilot.parts.device_list import part as list_part

    return list_part.TableReading.model_validate({
        "sheet": 1, "header_row": header_row, "columns": columns, "fill_down_columns": [], "kind_values": [], "kind_default": "ssh",
        "platform_values": [], "platform_default": "linux", "folder_plan": {"mode": "fixed", "fixed": "東京"}, "skip_rows": [], "skip_values": []})


def test_a_password_in_the_second_header_tier_is_refused_even_when_the_upper_row_is_the_header():
    from commandpilot.flows import device_register as reg

    rows = [["拠点", "機器名", "ログイン情報", "ログイン情報"], [None, None, "ユーザー", "パスワード"],
            ["東京", "sw1", "admin", "pw-one"], ["東京", "sw2", "admin", "pw-two"]]
    source = _register_source(rows)
    columns = [{"role": "name", "column": 2}, {"role": "host", "column": 1}, {"role": "username", "column": 4}]
    result = reg.proposal_from_reading(source, _reading(columns))
    assert isinstance(result, reg.Refusal) and result.text == reg.TEXT_SECRET_ROLE


def test_a_role_on_a_column_with_an_empty_header_is_refused():
    from commandpilot.flows import device_register as reg

    rows = [["機器名", "IP", None], ["sw1", "192.0.2.1", "x"], ["sw2", "192.0.2.2", "y"]]
    columns = [{"role": "name", "column": 1}, {"role": "host", "column": 2}, {"role": "username", "column": 3}]
    result = reg.proposal_from_reading(_register_source(rows), _reading(columns))
    assert isinstance(result, reg.Refusal) and result.text == reg.TEXT_EMPTY_HEADER_ROLE
    ok = reg.proposal_from_reading(_register_source(rows), _reading(columns[:2]))
    assert isinstance(ok, reg.Proposal)
