"""ログの読み込み（REQ-07）：時刻・文字コード・制御文字・行番号。ログは tests/fixtures/logs/ の架空のもの。"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pytest

from commandpilot.tools.logs import LogReadError, load_logs, make_readable, parse_timestamp, read_log_file

LOGS = Path(__file__).resolve().parent.parent / "fixtures" / "logs"


# --- 時刻 ---


def test_stamped_line_has_time_and_readable_text_without_prefix():
    log = read_log_file(LOGS / "linux_teraterm_stamped.log")
    first = log.lines[0]
    assert first.time == datetime(2026, 11, 15, 9, 30, 0, 0)
    assert first.raw.startswith("[Sun Nov 15 09:30:00.000 2026] Last login")
    assert first.text == "Last login: Sun Nov 15 09:00:00 2026 from 192.0.2.10"
    assert log.lines[1].time == datetime(2026, 11, 15, 9, 30, 0, 500000)
    assert log.first_time == datetime(2026, 11, 15, 9, 30, 0)
    assert log.last_time == log.lines[-1].time


def test_parse_timestamp_example_from_adr():
    when, rest = parse_timestamp("[Sun Nov 15 09:30:12.345 2026] user@web01:~$ ls")
    assert when == datetime(2026, 11, 15, 9, 30, 12, 345000)
    assert rest == "user@web01:~$ ls"


def test_unstamped_lines_have_no_time():
    log = read_log_file(LOGS / "cisco_plain.log")
    assert all(line.time is None for line in log.lines)
    assert log.first_time is None and log.last_time is None
    assert log.lines[2].text == "edge-rt01>enable"
    assert log.lines[2].raw == "edge-rt01>enable"


@pytest.mark.parametrize(
    "line, expected",
    [
        ("[Sun Nov  5 09:30:12.345 2026] x", datetime(2026, 11, 5, 9, 30, 12, 345000)),  # 日の前の空白が2つ
        ("[Sun Nov 5 09:30:12.345 2026] x", datetime(2026, 11, 5, 9, 30, 12, 345000)),  # 日が1桁
        ("[Sun Nov 15 09:30:12 2026] x", datetime(2026, 11, 15, 9, 30, 12)),  # 小数の秒なし
        ("[Mon Jan 01 00:00:00.5 2026] x", datetime(2026, 1, 1, 0, 0, 0, 500000)),
    ],
)
def test_timestamp_variants(line: str, expected: datetime):
    when, rest = parse_timestamp(line)
    assert when == expected
    assert rest == "x"


@pytest.mark.parametrize(
    "line",
    [
        "[Sun Feb 30 09:30:12.345 2026] x",  # 2月30日はない
        "[Sun Nov 15 25:30:12.345 2026] x",
        "[Xyz Nov 15 09:30:12.345 2026] x",  # 曜日の名前が違う
        "[Sun Foo 15 09:30:12.345 2026] x",
        "x [Sun Nov 15 09:30:12.345 2026] x",  # 行頭ではない
        "[error] something",
    ],
)
def test_not_a_timestamp_stays_as_text(line: str):
    assert parse_timestamp(line) == (None, line)


def test_weekday_is_not_checked_against_date():
    when, _ = parse_timestamp("[Mon Nov 15 09:30:12.345 2026] x")  # 2026-11-15 は日曜
    assert when == datetime(2026, 11, 15, 9, 30, 12, 345000)


def test_line_without_time_does_not_inherit_previous_time(tmp_path: Path):
    path = tmp_path / "mixed.log"
    path.write_text("[Sun Nov 15 09:30:12.345 2026] a\nb\n", encoding="utf-8")
    log = read_log_file(path)
    assert log.lines[0].time is not None
    assert log.lines[1].time is None


# --- 文字コード ---


def test_utf8_without_bom():
    log = read_log_file(LOGS / "linux_teraterm_stamped.log")
    assert (log.encoding, log.encoding_auto, log.replaced_chars) == ("utf-8", True, 0)
    assert any(line.text == "日本語のテスト" for line in log.lines)


def test_utf8_with_bom_leaves_no_bom_in_first_line():
    log = read_log_file(LOGS / "juniper_bom.log")
    assert log.encoding == "utf-8-sig"
    assert log.lines[0].raw == "--- JUNOS 21.4R3 Example"
    assert "﻿" not in log.lines[0].raw


def test_shift_jis_is_read_as_cp932():
    log = read_log_file(LOGS / "rhel_sjis.log")
    assert (log.encoding, log.encoding_auto, log.replaced_chars) == ("cp932", True, 0)
    texts = [line.text for line in log.lines]
    assert "   説明: ① データベース ㈱テスト" in texts
    assert "①㈱" in texts
    assert "● mariadb.service - MariaDB 10.5 database server" in texts


def test_given_encoding_wins_and_replacements_are_warned():
    # Shift_JIS のファイルを utf-8 と指定すると、読めないバイトが置き換えの文字になる
    log = read_log_file(LOGS / "rhel_sjis.log", encoding="utf-8")
    assert (log.encoding, log.encoding_auto) == ("utf-8", False)
    assert log.replaced_chars > 0
    assert sum(line.text.count("�") for line in log.lines) == log.replaced_chars
    warnings = load_logs([LOGS / "rhel_sjis.log"], encoding="utf-8").warnings
    assert len(warnings) == 1
    assert "rhel_sjis.log" in warnings[0] and str(log.replaced_chars) in warnings[0]


def test_given_encoding_can_be_cp932_explicitly():
    log = read_log_file(LOGS / "rhel_sjis.log", encoding="shift_jis")
    assert log.encoding_auto is False
    assert log.encoding == "shift_jis"


def test_given_utf8_removes_bom_of_the_file():
    log = read_log_file(LOGS / "juniper_bom.log", encoding="utf-8")
    assert log.lines[0].raw == "--- JUNOS 21.4R3 Example"
    assert log.replaced_chars == 0


def test_unknown_encoding_name_is_an_error():
    with pytest.raises(LogReadError) as e:
        read_log_file(LOGS / "cisco_plain.log", encoding="no-such-codec")
    assert "no-such-codec" in str(e.value) and "cisco_plain.log" in str(e.value)


def test_non_text_codec_name_is_an_error():
    with pytest.raises(LogReadError):
        read_log_file(LOGS / "cisco_plain.log", encoding="rot13")


def test_invalid_byte_with_bom_gives_one_replacement_and_a_warning():
    log = read_log_file(LOGS / "invalid_bytes_bom.log")
    assert log.encoding == "utf-8-sig"
    assert log.replaced_chars == 1
    assert log.lines[1].text == "bad byte � here"
    warnings = load_logs([LOGS / "invalid_bytes_bom.log"]).warnings
    assert len(warnings) == 1 and "invalid_bytes_bom.log" in warnings[0] and "1" in warnings[0]


def test_invalid_byte_without_bom_is_read_as_cp932():
    log = read_log_file(LOGS / "invalid_bytes_nobom.log")
    assert (log.encoding, log.encoding_auto) == ("cp932", True)
    assert log.replaced_chars == 1
    assert log.lines[1].text == "value=� end"
    assert [line.text for line in log.lines] == ["first line", "value=� end", "last line"]


# --- 制御文字 ---


def control_texts() -> list[str]:
    return [line.text for line in read_log_file(LOGS / "control_chars.log").lines]


def test_colors_are_removed():
    assert control_texts()[0] == "ERROR service failed"
    assert control_texts()[12] == "bold end"


def test_backspace_edits():
    texts = control_texts()
    assert texts[1] == "ls"  # lss + BS + 空白 + BS
    assert texts[2] == "ls"  # lss + BS + ESC[K
    assert texts[3] == "lss"  # lsx + BS + s


def test_carriage_return_overwrites_the_line():
    texts = control_texts()
    assert texts[4] == "xycdef"
    assert texts[5] == "Progress: 100%"


def test_title_bell_and_mode_commands_are_removed():
    texts = control_texts()
    assert texts[6] == "user@web01:~$ ls"  # OSC（題名）+ BEL
    assert texts[7] == "bellring"
    assert texts[9] == "user@web01:~$"  # ESC[?2004h・ESC[?2004l


def test_tab_is_kept():
    assert control_texts()[8] == "col1\tcol2"


def test_cursor_moves_and_delete_chars():
    texts = control_texts()
    assert texts[10] == "axy"  # abc の後に ESC[2D、xy
    assert texts[11] == "abcf"  # abcdef の後に ESC[3D、ESC[2P


def test_raw_keeps_control_characters():
    lines = read_log_file(LOGS / "control_chars.log").lines
    assert lines[0].raw == "\x1b[31mERROR\x1b[0m service failed"
    assert lines[4].raw == "abcdef\rxy"
    assert lines[7].raw == "bell\x07ring"


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("\x1b[2Kabc", "abc"),
        ("abc\x1b[1K", ""),  # 行頭からカーソルまで消す（空白になり、行末の空白は取る）
        ("abcdef\x1b[3D\x1b[1Kxy", "   xyf"),
        ("abc\x1b[0G" + "XY", "XYc"),  # 桁の指定（0 は 1 と同じ）
        ("abcdef\x1b[2G" + "ZZ", "aZZdef"),
        ("ab\x1b[2@XY", "abXY"),  # 空白を2つ差し込み、XY で上書き
        ("abcdef\x1b[3D\x1b[2Xz", "abcz f"),  # 文字を2つ消して（空白になる）、z で上書き
        ("a\x1b[3Cb", "a   b"),  # 右へ動かす
        ("a\x1b[Zb", "ab"),  # 反映しない命令は取り除く
        ("\x1b(Bplain", "plain"),
        ("x\x1b7y\x1b8z", "xyz"),  # ESC 7・ESC 8 は取り除く
        ("abc\x1b[31", "abc"),  # 終わりのない命令は行末まで取り除く
        ("abc\x1b]0;title", "abc"),  # 終わりのない題名も行末まで
        ("a\x1b]0;t\x1b\\b", "ab"),  # ESC \ で終わる題名
        ("a\x1bPdata\x1b\\b", "ab"),  # DCS
        ("a\x00\x7fb", "ab"),  # NUL・DEL
        ("abc\x1b", "abc"),  # 行末の ESC
    ],
)
def test_make_readable_cases(raw: str, expected: str):
    assert make_readable(raw) == expected


def test_huge_cursor_move_does_not_blow_up():
    text = make_readable("a\x1b[999999999Cb")
    assert len(text) < 10000
    assert text.startswith("a") and text.endswith("b")


# --- 行番号（物理行） ---


def test_line_numbers_match_physical_lines_with_crlf():
    log = read_log_file(LOGS / "cisco_plain.log")
    assert len(log.lines) == 18
    assert [line.line_no for line in log.lines] == list(range(1, 19))
    assert log.lines[4].raw == "edge-rt01#show ip bgp"  # CRLF の CR は残らない
    assert all("\r" not in line.raw for line in log.lines)


def test_mid_line_cr_does_not_make_a_new_line(tmp_path: Path):
    path = tmp_path / "cr.log"
    path.write_bytes(b"first\nprogress 10%\rprogress 100%\r\nlast")
    log = read_log_file(path)
    assert [line.line_no for line in log.lines] == [1, 2, 3]
    assert log.lines[1].raw == "progress 10%\rprogress 100%"
    assert log.lines[1].text == "progress 100%"
    assert log.lines[2].text == "last"  # 最後の行は改行がなくても行


def test_source_is_file_name_only_and_index_is_given():
    log = read_log_file(LOGS / "cisco_plain.log", file_index=3)
    assert log.source == "cisco_plain.log"
    assert {(line.source, line.file_index) for line in log.lines} == {("cisco_plain.log", 3)}


def test_empty_file_has_no_lines(tmp_path: Path):
    path = tmp_path / "empty.log"
    path.write_bytes(b"")
    log = read_log_file(path)
    assert log.lines == () and log.first_time is None


def test_blank_line_is_a_line(tmp_path: Path):
    path = tmp_path / "blank.log"
    path.write_bytes(b"\n\nx\n")
    assert [line.line_no for line in read_log_file(path).lines] == [1, 2, 3]


# --- 読めないとき ---


def test_missing_file_is_a_log_error_naming_the_file(tmp_path: Path):
    with pytest.raises(LogReadError) as e:
        read_log_file(tmp_path / "nothing.log")
    assert "nothing.log" in str(e.value)


def test_folder_is_a_log_error(tmp_path: Path):
    with pytest.raises(LogReadError) as e:
        read_log_file(tmp_path)
    assert tmp_path.name in str(e.value) and "フォルダ" in str(e.value)


def test_lines_are_immutable():
    log = read_log_file(LOGS / "cisco_plain.log")
    with pytest.raises(AttributeError):
        log.lines[0].text = "x"  # type: ignore[misc]
    with pytest.raises(AttributeError):
        log.encoding = "x"  # type: ignore[misc]


def test_huge_number_in_escape_sequence_does_not_stop_reading(tmp_path: Path):
    # 数字9を4301桁並べた命令（Python の整数の桁数の上限を超える）
    big = "9" * 4301
    path = tmp_path / "huge.log"
    path.write_bytes(f"a\x1b[{big}Cb\nafter\n\x1b[{big};{big}Hok\nx\x1b[{big}@y\n".encode())
    logs = load_logs([path])
    texts = [line.text for line in logs.lines]
    assert len(texts) == 4
    assert texts[0].startswith("a") and texts[0].endswith("b") and len(texts[0]) < 10000
    assert texts[1] == "after"  # 後続の行まで読める
    assert texts[2] == "ok"
    assert texts[3] == "xy"  # 巨大な差し込みは反映しない


@pytest.mark.parametrize("final", ["K", "D", "G", "P", "X", "C", "@"])
def test_huge_number_with_every_supported_command(final: str):
    big = "9" * 4301
    text = make_readable(f"abc\x1b[{big}{final}def")
    assert text.endswith("def")
