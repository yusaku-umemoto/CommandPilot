"""REQ-42 で終わりの判定の部品に足した3つ：見つけた全部の合図を結果に入れる・照合の写しの最後の行を読む口・「止まってからだけプロンプトで決める」指定。

写したファイル（prompt.py など）は直していない。足したのは自前のファイル（marker.py・watch.py）だけ。
"""

from __future__ import annotations

from commandpilot.terminal.completion import (
    FINISHED,
    WAITING,
    CommandWatch,
    MarkerScanner,
    prepare_command,
)
from commandpilot.terminal.completion.prompt import learn_prompt

ESC = "\x1b"
BASH = learn_prompt("user@web01:~$")


def signal(marker_id: str, code: int) -> str:
    return f"{ESC}]7701;commandpilot-end;{marker_id};{code}\x07"


# ---- 見つけた全部の合図 ----


def test_the_scanner_returns_every_signal_in_order_including_other_numbers():
    scanner = MarkerScanner("0000000c")
    result = scanner.feed(f"a{signal('00000001', 0)}b{signal('00000002', 1)}c{signal('0000000C', 7)}d")
    assert result.signals == (("00000001", 0), ("00000002", 1), ("0000000c", 7))  # 番号は小文字にそろえる
    assert result.exit_code == 7 and result.text == "abcd" and result.found_at == 3  # 自分の番号の挙動は今までどおり


def test_the_scanner_finds_a_signal_split_across_chunks_once():
    scanner = MarkerScanner(None)
    first = scanner.feed("x" + signal("00000001", 3)[:12])
    second = scanner.feed(signal("00000001", 3)[12:] + "y")
    assert first.signals == () and second.signals == (("00000001", 3),) and first.text + second.text == "xy"


def test_a_scan_without_a_signal_has_an_empty_tuple():
    assert MarkerScanner("1").feed("plain").signals == ()


def test_the_receive_result_carries_the_signals_of_a_batch():
    watch = CommandWatch(prepare_command("pwd", id_factory=lambda: "0000000b"), state=BASH, started_at=0.0)
    result = watch.receive(f"x{signal('0000000a', 1)}y{signal('0000000b', 0)}z", 0.1)
    assert result.signals == (("0000000a", 1), ("0000000b", 0))
    assert result.verdict is not None and result.verdict.kind == FINISHED and result.verdict.exit_code == 0
    later = watch.receive(signal("0000000c", 5), 0.2)  # 終わったあとでも、合図は結果に入る（判定は変わらない）
    assert later.signals == (("0000000c", 5),) and later.verdict is None


# ---- 照合の写しの最後の行 ----


def test_the_last_line_is_read_from_the_matching_copy_before_masking():
    watch = CommandWatch(prepare_command("ls", use_marker=False), state=BASH, started_at=0.0)
    watch.receive("ls\r\nfile1\r\nProceed? [y/N] ", 0.1)
    assert watch.last_line() == "Proceed? [y/N]"
    watch.receive("\r\n\x1b[31mred\x1b[0m", 0.2)
    assert watch.last_line() == "red"  # エスケープ列を除いた照合の写し


# ---- 止まってからだけプロンプトで決める ----


def test_without_settle_only_a_prompt_after_a_newline_finishes_an_unmarked_command_at_once():
    watch = CommandWatch(prepare_command("ls", use_marker=False), state=BASH, started_at=0.0)
    result = watch.receive("ls\r\na\r\nuser@web01:~$ ", 0.1)
    assert result.verdict is not None and result.verdict.kind == FINISHED


def test_with_settle_only_the_prompt_decides_only_after_the_output_stops():
    watch = CommandWatch(prepare_command("pwd", use_marker=False), state=BASH, started_at=0.0, settle_only=True, stall_seconds=1.0)
    first = watch.receive("ls\r\na\r\nuser@web01:~$ pwd\r\n/home\r\n", 0.1)  # 前の行のプロンプトが混ざっていても、終わりにしない
    assert first.verdict is None and watch.done is False
    assert watch.check(0.5) is None  # まだ止まっていない
    watch.receive("user@web01:~$ ", 0.6)
    assert watch.check(1.0) is None  # 最後の文字から1秒たっていない
    verdict = watch.check(1.7)
    assert verdict is not None and verdict.kind == FINISHED and verdict.decided_by == "prompt"


def test_settle_only_does_not_change_a_marked_command():
    watch = CommandWatch(prepare_command("pwd", id_factory=lambda: "0000000d"), state=BASH, started_at=0.0, settle_only=True)
    result = watch.receive("/home\r\n" + signal("0000000d", 0), 0.1)
    assert result.verdict is not None and result.verdict.kind == FINISHED and result.verdict.decided_by == "marker"


def test_settle_only_still_reports_an_input_wait():
    watch = CommandWatch(prepare_command("x", use_marker=False), state=BASH, started_at=0.0, settle_only=True, stall_seconds=1.0)
    watch.receive("x\r\n[sudo] password for admin: ", 0.1)
    verdict = watch.check(1.5)
    assert verdict is not None and verdict.kind == WAITING and verdict.waiting == "password"
