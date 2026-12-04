"""ログのファイル名と、上書きしない作り方（REQ-15。ADR-0008 決定3）。"""

from __future__ import annotations

import errno
import os
import stat
import sys
from datetime import datetime
from pathlib import Path

import pytest

from commandpilot.terminal.logs.naming import (
    EVENTS_SUFFIX,
    MAX_NAME_CHARS,
    RAW_SUFFIX,
    create_log_files,
    log_stem,
    open_log_file,
    sanitize_name,
)
from tests.terminal.logs.helpers import START, Rig


def test_stem_has_time_device_and_method():
    assert log_stem(START, "core-sw01", "192.0.2.10", "ssh") == "20261115-102345_core-sw01_ssh"


@pytest.mark.parametrize("bad", ['a\\b', "a/b", "a:b", "a*b", "a?b", 'a"b', "a<b", "a>b", "a|b", "a b", "a\tb", "a\x00b", "a\x1fb",
                                 "a\x7fb", "a　b"])
def test_characters_not_allowed_in_a_file_name_become_underscores(bad: str):
    assert sanitize_name(bad) == "a_b"


def test_a_device_name_is_fixed_in_the_stem():
    assert log_stem(START, "core sw/01:a", "192.0.2.10", "telnet") == "20261115-102345_core_sw_01_a_telnet"


def test_without_a_device_name_the_host_is_used():
    assert log_stem(START, "", "192.0.2.10", "ssh") == "20261115-102345_192.0.2.10_ssh"
    assert log_stem(START, "   ", "192.0.2.10", "ssh") == "20261115-102345_192.0.2.10_ssh"
    assert log_stem(START, "", "2001:db8::1", "telnet") == "20261115-102345_2001_db8__1_telnet"


def test_without_a_device_name_a_serial_connection_uses_the_port_name():
    assert log_stem(START, "", "COM3", "serial") == "20261115-102345_COM3_serial"
    assert log_stem(START, "", "/dev/ttyUSB0", "serial") == "20261115-102345__dev_ttyUSB0_serial"


def test_nothing_to_name_it_by_gives_a_placeholder():
    assert log_stem(START, "", "", "ssh") == "20261115-102345_unknown_ssh"


def test_a_long_device_name_is_cut():
    stem = log_stem(START, "x" * 500, "192.0.2.10", "ssh")
    assert stem == f"20261115-102345_{'x' * MAX_NAME_CHARS}_ssh"


def test_the_time_is_the_local_time_of_the_connection():
    assert log_stem(datetime(2026, 1, 2, 3, 4, 5), "r1", "h", "ssh") == "20260102-030405_r1_ssh"


def test_creating_makes_both_files_and_the_folder(tmp_path: Path):
    directory = tmp_path / "deep" / "logs"
    paths, raw, events = create_log_files(directory, "20261115-102345_r1_ssh")
    raw.close()
    events.close()
    assert paths.raw == directory / f"20261115-102345_r1_ssh{RAW_SUFFIX}"
    assert paths.events == directory / f"20261115-102345_r1_ssh{EVENTS_SUFFIX}"
    assert paths.raw.name == "20261115-102345_r1_ssh.log"
    assert paths.events.name == "20261115-102345_r1_ssh.events.jsonl"
    assert paths.raw.exists() and paths.events.exists()


def test_the_same_name_gets_2_and_3_for_both_files(tmp_path: Path):
    names = []
    for _ in range(3):
        paths, raw, events = create_log_files(tmp_path, "s")
        raw.close()
        events.close()
        names.append((paths.raw.name, paths.events.name))
    assert names == [
        ("s.log", "s.events.jsonl"),
        ("s_2.log", "s_2.events.jsonl"),
        ("s_3.log", "s_3.events.jsonl"),
    ]


def test_existing_files_are_never_overwritten(tmp_path: Path):
    (tmp_path / "s.log").write_text("keep raw", encoding="utf-8")
    (tmp_path / "s.events.jsonl").write_text("keep events", encoding="utf-8")
    paths, raw, events = create_log_files(tmp_path, "s")
    raw.write(b"new")
    raw.close()
    events.close()
    assert paths.raw.name == "s_2.log"
    assert (tmp_path / "s.log").read_text(encoding="utf-8") == "keep raw"
    assert (tmp_path / "s.events.jsonl").read_text(encoding="utf-8") == "keep events"


def test_when_only_the_events_file_exists_both_files_move_to_the_same_next_number(tmp_path: Path):
    (tmp_path / "s.events.jsonl").write_text("keep events", encoding="utf-8")
    paths, raw, events = create_log_files(tmp_path, "s")
    raw.close()
    events.close()
    assert (paths.raw.name, paths.events.name) == ("s_2.log", "s_2.events.jsonl")
    assert not (tmp_path / "s.log").exists()  # 今作った空の①は残らない
    assert (tmp_path / "s.events.jsonl").read_text(encoding="utf-8") == "keep events"


def test_when_only_the_raw_file_exists_both_files_move_to_the_next_number(tmp_path: Path):
    (tmp_path / "s_2.log").write_text("keep raw", encoding="utf-8")
    (tmp_path / "s.log").write_text("keep raw 1", encoding="utf-8")
    paths, raw, events = create_log_files(tmp_path, "s")
    raw.close()
    events.close()
    assert (paths.raw.name, paths.events.name) == ("s_3.log", "s_3.events.jsonl")
    assert not (tmp_path / "s.events.jsonl").exists()
    assert not (tmp_path / "s_2.events.jsonl").exists()


def test_another_process_creating_the_file_first_is_not_overwritten(tmp_path: Path):
    """別の処理が、こちらの確かめと作る間に先に作っても、上書きしない（作るときは「無ければ作る」の開き方）。"""
    calls: list[tuple[str, str]] = []

    def racing_opener(path: Path, mode: str):
        calls.append((path.name, mode))
        if path.name == "s.log" and mode == "x":
            path.write_text("someone else", encoding="utf-8")  # こちらが開く直前に、別の処理が作った
        return open_log_file(path, mode)

    paths, raw, events = create_log_files(tmp_path, "s", racing_opener)
    raw.close()
    events.close()
    assert paths.raw.name == "s_2.log"
    assert (tmp_path / "s.log").read_text(encoding="utf-8") == "someone else"
    assert ("s.log", "x") in calls


def test_creation_failure_is_an_os_error_and_leaves_no_half_made_file(tmp_path: Path):
    def opener(path: Path, mode: str):
        if path.name.endswith(EVENTS_SUFFIX):
            raise OSError(errno.ENOSPC, "No space left on device")
        return open_log_file(path, mode)

    with pytest.raises(OSError):
        create_log_files(tmp_path, "s", opener)
    assert list(tmp_path.iterdir()) == []


def test_a_folder_that_cannot_be_made_is_an_os_error(tmp_path: Path):
    blocker = tmp_path / "file"
    blocker.write_text("x", encoding="utf-8")
    with pytest.raises(OSError):
        create_log_files(blocker / "logs", "s")


def test_append_mode_does_not_create_a_missing_file(tmp_path: Path):
    with pytest.raises(FileNotFoundError):
        open_log_file(tmp_path / "gone.log", "a")
    assert list(tmp_path.iterdir()) == []


def test_append_mode_adds_to_the_end(tmp_path: Path):
    path = tmp_path / "a.log"
    path.write_bytes(b"abc")
    handle = open_log_file(path, "a")
    assert handle.seek(0, 2) == 3
    handle.write(b"def")
    handle.close()
    assert path.read_bytes() == b"abcdef"


def test_a_bad_open_mode_is_refused(tmp_path: Path):
    with pytest.raises(ValueError):
        open_log_file(tmp_path / "a.log", "w")


@pytest.mark.skipif(sys.platform.startswith("win"), reason="Windows では権限の bit を持たない")
def test_files_are_readable_only_by_the_owner(tmp_path: Path):
    _paths, raw, events = create_log_files(tmp_path, "s")
    raw.close()
    events.close()
    for name in ("s.log", "s.events.jsonl"):
        mode = stat.S_IMODE(os.stat(tmp_path / name).st_mode)
        assert mode & 0o077 == 0, oct(mode)


def test_writer_names_the_files_from_the_connection(tmp_path: Path):
    rig = Rig(tmp_path)
    assert rig.writer.raw_path == rig.directory / "20261115-102345_core-sw01_ssh.log"
    assert rig.writer.events_path == rig.directory / "20261115-102345_core-sw01_ssh.events.jsonl"
    second = Rig(tmp_path)  # 同じ秒・同じ機器名
    assert second.writer.raw_path == rig.directory / "20261115-102345_core-sw01_ssh_2.log"
    assert second.writer.events_path == rig.directory / "20261115-102345_core-sw01_ssh_2.events.jsonl"
    assert rig.raw_bytes() == b""


# ---- REQ-93 の15：Windows の予約名を避ける（どの OS でも同じ名前にする） ----
@pytest.mark.parametrize("host,name_format,expected", [
    ("COM3", "{host}", "COM3_"), ("COM3", "{device}", "COM3_"), ("con", "{host}", "con_"), ("LPT1.txt", "{host}", "LPT1_.txt"),
    ("COM3", "{host}.{kind}", "COM3_.serial"), ("NUL", ".{host}.", "NUL_"), ("COM10", "{host}", "COM10"), ("COM3", "{host}_{kind}", "COM3_serial"),
])
def test_reserved_windows_names_get_an_underscore(host, name_format, expected):
    assert log_stem(START, "", host, "serial", name_format) == expected


def test_numbered_names_of_a_reserved_port_are_made_too(tmp_path: Path):
    stem = log_stem(START, "", "COM3", "serial", "{host}")
    for expected in ("COM3_", "COM3__2"):
        paths, raw, events = create_log_files(tmp_path, stem)
        raw.close()
        events.close()
        assert paths.stem == expected


def test_a_format_that_is_a_reserved_name_is_still_usable():
    from commandpilot.terminal.logs.naming import check_name_format

    assert check_name_format("CON") == "CON" and log_stem(START, "r1", "h", "ssh", "CON") == "CON_"
