"""バグ調査（2026-12-09）で見つかった端末ログの穴の回帰テスト。値はすべて架空。

- プレーンテキストの CSI の数に上限が無く、大きな行・長い時間・戻らない書き手になった
- 書く所で失敗すると、復旧の後に確定済みの行が消えた
- LF の無い長い出力で、仮の行を塊ごとに全部書き直していた
- 操作記録のパスワードの判定が狭く、先打ちしたパスワードも平文で残った
"""

from __future__ import annotations

import errno
import io
import time
from pathlib import Path

import pytest

from commandpilot.terminal.logs.rawlog import MAX_LINE_CHARS, PlainText, RawLog
from commandpilot.terminal.prompts import is_password_prompt
from commandpilot.terminal.sendport import KEYS
from tests.terminal.logs.helpers import START, FlakyOpener, Rig

SECRET = "Fake-Pw-9z!"


class _Handle(io.BytesIO):
    """追記で開いたファイルの代わり。`fail` が真の間は、書き込み・切り詰めが失敗する。"""

    def __init__(self) -> None:
        super().__init__()
        self.fail = False
        self.fail_truncate = False

    def write(self, data) -> int:
        if self.fail:
            raise OSError(errno.ENOSPC, "No space left on device")
        self.seek(0, io.SEEK_END)
        return super().write(data)

    def truncate(self, size=None) -> int:
        if self.fail_truncate:
            raise OSError(errno.EIO, "Input/output error")
        return super().truncate(size)

    def close(self) -> None:
        pass


# ---- CSI の数の上限 ----


@pytest.mark.parametrize("seq", ["\x1b[30000000Cx", "\x1b[2000000000Cx", "\x1b[99999999@x", "ab\x1b[D\x1b[200000@",
                                 "\x1b[2000000000Gx", "\x1b[" + "9" * 4000 + "Cx"])
def test_a_huge_csi_number_is_cut_to_the_line_limit(seq: str):
    plain = PlainText()
    started = time.monotonic()
    plain.feed(seq)
    assert time.monotonic() - started < 1.0
    assert len(plain.pending) <= MAX_LINE_CHARS


def test_cursor_moves_and_inserts_still_work_inside_the_limit():
    plain = PlainText()
    assert plain.feed("abc\x1b[2D\x1b[2@XY\n") == "aXYbc\n"
    assert plain.feed("ab\x1b[5Cc\n") == "ab     c\n"
    assert plain.feed("abcdef\x1b[3GZ\n") == "abZdef\n"


def test_a_line_longer_than_the_limit_is_confirmed_and_continued_on_the_next_line():
    plain = PlainText()
    done = plain.feed("x" * (MAX_LINE_CHARS + 10))
    assert done == "x" * MAX_LINE_CHARS + "\n"
    assert plain.pending == "x" * 10


def test_long_output_without_lf_does_not_rewrite_more_than_one_line_each_time():
    handle = _Handle()
    raw = RawLog(handle, timestamps=False, plain=True)
    written: list[int] = []
    original = handle.write

    def counting(data) -> int:
        written.append(len(data))
        return original(data)

    handle.write = counting  # type: ignore[method-assign]
    chunk = "y" * 4096
    for index in range(200):  # 800KB の LF の無い出力
        raw.write(chunk, index * 4096, START)
    assert max(written) <= 2 * (MAX_LINE_CHARS + 4096)
    assert handle.getvalue().replace(b"\n", b"") == b"y" * (4096 * 200)


# ---- 書けなかったとき・開き直したとき ----


def test_a_failed_write_keeps_the_confirmed_lines_when_writing_continues_on_the_same_file():
    handle = _Handle()
    raw = RawLog(handle, timestamps=False, plain=True)
    raw.write("line1\r\nline2\r\npartial", 0, START)
    handle.fail = True
    with pytest.raises(OSError):
        raw.write("more\r\n", 21, START)
    handle.fail = False
    raw.write("\rafter\r\n", 27, START)
    text = handle.getvalue().decode()
    assert text.startswith("line1\r\nline2\r\n")
    assert text == "line1\r\nline2\r\nafteral\r\n"  # 仮の行 partial を CR の後で上書きした（画面と同じ）


def test_a_failed_truncate_keeps_the_state_as_it_was():
    handle = _Handle()
    raw = RawLog(handle, timestamps=False, plain=True)
    raw.write("line1\r\nab", 0, START)
    handle.fail_truncate = True
    with pytest.raises(OSError):
        raw.write("c", 9, START)
    handle.fail_truncate = False
    raw.write("d\r\n", 10, START)
    assert handle.getvalue() == b"line1\r\nabd\r\n"


def test_attach_after_a_partial_write_cuts_back_to_the_confirmed_lines_and_keeps_them():
    handle = _Handle()
    raw = RawLog(handle, timestamps=False, plain=True)
    raw.write("line1\r\nline2\r\nprompt# ", 0, START)
    handle.fail = True
    with pytest.raises(OSError):
        raw.write("x", 22, START)
    # 書きかけで止まった（末尾にごみが残った）ファイルを開き直す
    handle.fail = False
    handle.seek(0, io.SEEK_END)
    io.BytesIO.write(handle, b"garb")
    raw.attach(handle, len(handle.getvalue()), START)
    raw.write("after\r\n", 23, START)
    assert handle.getvalue() == b"line1\r\nline2\r\nprompt# \nafter\r\n"


def test_the_writer_keeps_confirmed_lines_after_a_write_failure_and_recovery(tmp_path: Path):
    opener = FlakyOpener()
    rig = Rig(tmp_path, opener=opener, timestamps=False)
    rig.writer.receive("line1\r\nline2\r\nrouter# ", 0)
    opener.pull_out()
    rig.writer.receive("show\r\n", 22)  # 書けない（捨てる）
    assert rig.writer.failed
    opener.plug_in()
    rig.mono.advance(10)
    rig.writer.tick()
    assert not rig.writer.failed
    rig.writer.receive("after\r\n", 28)
    rig.writer.disconnect("user")
    text = rig.raw_text()
    assert text.startswith("line1\r\nline2\r\n")
    assert "after\r\n" in text
    assert "line1\rafter" not in text


def test_a_half_read_escape_before_a_pause_does_not_eat_text_after_resume(tmp_path: Path):
    rig = Rig(tmp_path, timestamps=False)
    rig.writer.receive("router# \x1b[", 0)
    rig.writer.pause()
    rig.writer.receive("ignored\r\n", 10)
    rig.writer.resume()
    rig.writer.receive("show clock\r\n", 19)
    rig.writer.disconnect("user")
    assert "show clock" in rig.raw_text()


# ---- パスワードの形・先打ち ----


@pytest.mark.parametrize("line", [
    "Password for admin@fw: ",
    "Enter password for user admin : ",
    "Enter host password for user 'a':",
    "Enter secret: ",
    "Passcode: ",
    "Enter PIN: ",
    "Verification code: ",
    "Passwort: ",
    "secret:",
    "key:",
    "passphrase:",
    "Password :",
    "パスワード：",
])
def test_more_password_prompt_shapes_are_recognized(line: str):
    assert is_password_prompt(line)


@pytest.mark.parametrize("line", ["router#", "monkey business", "Press any key to continue", "Last login: x"])
def test_ordinary_lines_are_still_not_password_prompts(line: str):
    assert not is_password_prompt(line)


def _type(rig: Rig, text: str) -> None:
    for char in text:
        rig.writer.sent(KEYS, char)


def test_a_password_typed_before_the_prompt_arrives_is_not_written(tmp_path: Path):
    rig = Rig(tmp_path)
    rig.writer.receive("router> ", 0)
    _type(rig, "enable\r")
    _type(rig, SECRET + "\r")  # Password: が届く前に先打ち
    rig.writer.receive("enable\r\nPassword: \r\nrouter# ", 8)
    rig.writer.disconnect("user")
    events = rig.writer.events_path.read_text(encoding="utf-8")
    assert SECRET not in events
    assert '"password_input"' in events


def test_after_enable_without_a_password_the_next_command_is_written(tmp_path: Path):
    rig = Rig(tmp_path)
    rig.writer.receive("router> ", 0)
    _type(rig, "enable\r")
    rig.writer.receive("enable\r\nrouter# ", 8)  # パスワードを聞かれずにプロンプトが出た
    _type(rig, "show clock\r")
    sends = [r["text"] for r in rig.events() if r["kind"] == "send"]
    assert "show clock\r" in sends


def test_a_password_after_the_prompt_shapes_added_today_is_not_written(tmp_path: Path):
    rig = Rig(tmp_path)
    rig.writer.receive("Enter password for user admin : ", 0)
    _type(rig, SECRET + "\r")
    assert SECRET not in rig.writer.events_path.read_text(encoding="utf-8")
