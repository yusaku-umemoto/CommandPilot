"""① 生ログの書き方：行頭の時刻・UTF-8・ページャの表示を除く切り詰め（REQ-15。ADR-0008 決定1・4・5）。"""

from __future__ import annotations

import io
from datetime import datetime

import pytest

from commandpilot.terminal.logs.rawlog import RawLog, render, tera_term_stamp
from commandpilot.tools.logs import read_log_file
from tests.terminal.logs.helpers import JST, START, Rig

STAMP = "[Sun Nov 15 10:23:45.123 2026] "


def test_the_stamp_is_in_the_tera_term_form():
    assert tera_term_stamp(START) == STAMP


def test_a_one_digit_day_is_padded_with_a_space():
    assert tera_term_stamp(datetime(2026, 11, 5, 9, 3, 7, 5000, tzinfo=JST)) == "[Thu Nov  5 09:03:07.005 2026] "


def test_names_do_not_depend_on_the_locale():
    import locale

    saved = locale.setlocale(locale.LC_TIME)
    try:
        try:
            locale.setlocale(locale.LC_TIME, "ja_JP.UTF-8")
        except locale.Error:
            pytest.skip("日本語のロケールが無い")
        assert tera_term_stamp(START) == STAMP
    finally:
        locale.setlocale(locale.LC_TIME, saved)


def test_render_puts_the_stamp_on_the_first_character_of_each_line():
    assert render("ab\ncd", True, "S ") == ("S ab\nS cd", False)
    assert render("ab\n", True, "S ") == ("S ab\n", True)
    assert render("cd", True, "S ") == ("S cd", False)
    assert render("cd", False, "S ") == ("cd", False)
    assert render("\n\nx", False, "S ") == ("\n\nS x", False)


def test_a_cr_alone_does_not_start_a_line():
    assert render("ab\rcd\r\nef", True, "S ") == ("S ab\rcd\r\nS ef", False)


def test_without_a_stamp_the_text_is_unchanged():
    assert render("a\x1b[31mb\r\n", True, None) == ("a\x1b[31mb\r\n", True)
    assert render("ab", True, None) == ("ab", False)


def test_the_first_character_after_a_chunk_ending_with_lf_gets_the_stamp(tmp_path):
    rig = Rig(tmp_path)
    rig.writer.receive("one\r\n", 0)
    rig.clock.advance(1)
    rig.writer.receive("two", 5)
    rig.writer.receive("-more\r\n", 8)
    assert rig.raw_text() == (
        "[Sun Nov 15 10:23:45.123 2026] one\r\n[Sun Nov 15 10:23:46.123 2026] two-more\r\n")


def test_the_stamp_is_not_added_until_the_first_character_of_the_line_comes(tmp_path):
    rig = Rig(tmp_path)
    rig.writer.receive("one\n", 0)
    assert rig.raw_text() == STAMP + "one\n"
    rig.writer.receive("", 4)
    assert rig.raw_text() == STAMP + "one\n"


def test_timestamps_can_be_turned_off(tmp_path):
    rig = Rig(tmp_path, timestamps=False)
    rig.writer.receive("one\r\ntwo\r\n", 0)
    assert rig.raw_text() == "one\r\ntwo\r\n"


def test_escape_sequences_and_text_are_written_as_received_with_no_annotation(tmp_path):
    rig = Rig(tmp_path, timestamps=False, plain=False)  # プレーンテキストを切ったとき（既定はオン。2026-11-20）
    text = "\x1b[1;31mred\x1b[0m\r\n\x1b]0;title\x07日本語\x00\x08\r"
    rig.writer.receive(text, 0)
    assert rig.raw_text() == text


def test_the_raw_log_is_utf_8_with_lf_kept_as_received(tmp_path):
    rig = Rig(tmp_path, timestamps=False)
    rig.writer.receive("日本語\nabc\r\n", 0)
    assert rig.raw_bytes() == "日本語\nabc\r\n".encode()  # Windows でも改行を変換しない


def test_the_raw_log_can_be_read_by_the_log_reader_and_the_times_come_out(tmp_path):
    rig = Rig(tmp_path)
    rig.writer.receive("show version\r\n", 0)
    rig.clock.advance(2.5)
    rig.writer.receive("Cisco IOS\r\n", 14)
    rig.clock.advance(60)
    rig.writer.receive("router#", 25)
    loaded = read_log_file(rig.writer.raw_path)
    assert [line.text for line in loaded.lines] == ["show version", "Cisco IOS", "router#"]
    assert [line.time for line in loaded.lines] == [
        datetime(2026, 11, 15, 10, 23, 45, 123000),
        datetime(2026, 11, 15, 10, 23, 47, 623000),
        datetime(2026, 11, 15, 10, 24, 47, 623000),
    ]
    assert loaded.encoding == "utf-8"
    assert loaded.replaced_chars == 0


def test_a_one_digit_day_is_read_back_too(tmp_path):
    rig = Rig(tmp_path)
    rig.clock.now = datetime(2026, 11, 5, 9, 3, 7, 5000, tzinfo=JST)
    rig.writer.receive("x\r\n", 0)
    loaded = read_log_file(rig.writer.raw_path)
    assert loaded.lines[0].time == datetime(2026, 11, 5, 9, 3, 7, 5000)
    assert loaded.lines[0].text == "x"


# ---- ページャの表示を除く切り詰め（RawLog。writer 経由の動きは test_writer.py） ----


class _Handle(io.BytesIO):
    """追記で開いたファイルの代わり（書くときはいつも末尾へ。閉じても中身を読める）。"""

    def write(self, data) -> int:
        self.seek(0, io.SEEK_END)
        return super().write(data)

    def close(self) -> None:
        pass


def make_raw(*, timestamps: bool = False) -> tuple[RawLog, _Handle]:
    handle = _Handle()
    return RawLog(handle, timestamps=timestamps), handle


def test_omit_tail_cuts_the_file_at_the_start_of_the_range():
    raw, handle = make_raw()
    raw.write("show log\r\n", 0, START)
    raw.write("line\r\n--More--", 10, START)
    assert raw.omit_tail(16, 24) == 8
    assert handle.getvalue() == b"show log\r\nline\r\n"
    assert raw.size == len(handle.getvalue())
    assert raw.at_line_start is True


def test_omit_tail_inside_a_chunk_and_with_stamps_removes_the_stamp_of_a_removed_line():
    raw, handle = make_raw(timestamps=True)
    raw.write("a\r\n", 0, START)
    raw.write("b\r\n--More--", 3, START)
    assert handle.getvalue().decode() == f"{STAMP}a\r\n{STAMP}b\r\n{STAMP}--More--"
    assert raw.omit_tail(6, 14) == 8
    assert handle.getvalue().decode() == f"{STAMP}a\r\n{STAMP}b\r\n"
    assert raw.at_line_start is True
    raw.write("c", 14, START)
    assert handle.getvalue().decode() == f"{STAMP}a\r\n{STAMP}b\r\n{STAMP}c"


def test_omit_tail_in_the_middle_of_a_line_keeps_the_stamp_of_that_line():
    raw, handle = make_raw(timestamps=True)
    raw.write("out: --More--", 0, START)
    assert raw.omit_tail(5, 13) == 8
    assert handle.getvalue().decode() == f"{STAMP}out: "
    assert raw.at_line_start is False


def test_omit_tail_refuses_a_range_that_is_not_at_the_end():
    raw, handle = make_raw()
    raw.write("abc--More--", 0, START)
    raw.write("\r\n", 11, START)
    assert raw.omit_tail(3, 11) is None
    assert handle.getvalue() == b"abc--More--\r\n"


def test_omit_tail_refuses_a_range_before_what_it_remembers_or_empty():
    raw, handle = make_raw()
    assert raw.omit_tail(0, 5) is None  # 何も書いていない
    raw.write("abc", 10, START)
    assert raw.omit_tail(5, 13) is None  # 覚えている範囲より前から始まる
    assert raw.omit_tail(11, 11) is None
    assert handle.getvalue() == b"abc"


def test_omit_tail_skips_text_that_was_already_removed():
    raw, handle = make_raw()
    raw.write("A\r\n", 0, START)
    raw.write("--More--", 3, START)
    assert raw.omit_tail(3, 11) == 8
    raw.write("\r\x1b[Kdata\r\n", 11, START)
    raw.write("--More--", 21, START)
    assert raw.omit_tail(21, 29) == 8
    assert handle.getvalue() == b"A\r\n\r\x1b[Kdata\r\n"
    # 範囲の始めが、先に消した所（通し番号の隙間）の中にあるときは、始めを隙間の後ろへ寄せて、残っている部分を消す
    raw.write("--More--", 29, START)
    assert raw.omit_tail(25, 37) == 8
    assert handle.getvalue() == b"A\r\n\r\x1b[Kdata\r\n"


def test_a_range_starting_in_a_gap_of_removed_text_cuts_what_is_left():
    raw, handle = make_raw()
    raw.write("A\r\n", 0, START)
    raw.write("--More--", 3, START)
    assert raw.omit_tail(3, 11) == 8
    raw.write("data\r\n", 11, START)
    raw.write("--More--", 17, START)
    assert raw.omit_tail(3, 25) == 14
    assert handle.getvalue() == b"A\r\n"


def test_attach_forgets_the_remembered_positions():
    raw, handle = make_raw()
    raw.write("abc", 0, START)
    raw.attach(_Handle(), 0)
    assert raw.omit_tail(0, 3) is None


def test_old_writes_are_forgotten_beyond_the_limit():
    from commandpilot.terminal.logs import rawlog

    raw, handle = make_raw()
    chunk = "x" * 40000
    for index in range(4):
        raw.write(chunk, index * 40000, START)
    assert raw.omit_tail(0, 40000) is None  # 最初の塊はもう覚えていない
    assert raw.omit_tail(3 * 40000, 4 * 40000) == 40000
    assert rawlog.REMEMBER_CHARS == 64 * 1024


def test_plain_text_is_the_default_and_keeps_only_what_was_seen(tmp_path):
    """2026-11-20：既定はプレーンテキスト。色・窓の題・シェルの統合の印を除き、Backspace と行の消去を当てて、見えたとおりの行にする。"""
    rig = Rig(tmp_path, timestamps=False)
    text = ("\x1b]3008;start=1;type=shell\x1b\\\x1b[?2004h\x1b]0;user@host: ~\x07\x1b[01;32muser@host\x1b[00m:~$ show"
            "\x08\x1b[K\x08\x1b[K\x08\x1b[K\x08\x1b[Kip addr\r\n\x1b[?2004l1: \x1b[1;36mlo: \x1b[0m<LOOPBACK>\r\n")
    rig.writer.receive(text[:25], 0)
    rig.writer.receive(text[25:], 25)
    assert rig.raw_text() == "user@host:~$ ip addr\r\n1: lo: <LOOPBACK>\r\n"


def test_plain_text_shows_the_unfinished_line_at_once(tmp_path):
    """確定していない行（プロンプト・パスワードの問い）も、すぐファイルに出る。続きが来たら、その行だけ書き直す。"""
    rig = Rig(tmp_path, timestamps=False)
    rig.writer.receive("Password: ", 0)
    assert rig.raw_text() == "Password: "
    rig.writer.receive("\r\nok\r\n", 10)
    assert rig.raw_text() == "Password:\r\nok\r\n"
