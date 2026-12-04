"""ログの流し読み（REQ-29。tools/logs/stream.py）：今の読み込み＋区切りと同じ結果になること・大きすぎる区切り・止める合図・メモリ。

ログは一時フォルダに作る（架空の値。アドレスは 192.0.2.0/24）。
"""

from __future__ import annotations

import tracemalloc
from collections.abc import Sequence
from pathlib import Path

import pytest

from commandpilot.tools.logs import (
    DEFAULT_CHUNK_LINES,
    LogReadError,
    ScanStopped,
    load_logs,
    make_readable,
    scan_logs,
    split_segments,
)
from commandpilot.tools.logs.model import KIND_CHUNK, KIND_COMMAND

LOGS = Path(__file__).resolve().parent.parent / "fixtures" / "logs"
FIXTURES = sorted(p for p in LOGS.glob("*.log"))


def reference_ranges(segments) -> list[tuple[int, int, int, int]]:
    """ファイルごとの (指定順の番号、最小の行、最大の行、数)。最初に出た順。"""
    order: list[int] = []
    spans: dict[int, list[int]] = {}
    for s in segments:
        if s.file_index not in spans:
            order.append(s.file_index)
            spans[s.file_index] = [s.first_line, s.last_line, 0]
        span = spans[s.file_index]
        span[0], span[1], span[2] = min(span[0], s.first_line), max(span[1], s.last_line), span[2] + 1
    return [(i, *spans[i]) for i in order]


def assert_same_as_before(paths: Sequence[Path], *, encoding: str | None = None, keep: int = 1000, chunk_lines: int = DEFAULT_CHUNK_LINES, max_chars: int = 50_000_000):
    """流し読みの結果が、今の load_logs＋split_segments と同じ。"""
    loaded = load_logs(paths, encoding=encoding)
    expected = split_segments(loaded, chunk_lines)
    scanned = scan_logs(paths, encoding=encoding, keep=keep, chunk_lines=chunk_lines, max_segment_chars=max_chars)
    assert scanned.order == loaded.order
    assert scanned.warnings == loaded.warnings
    assert [f.file_index for f in scanned.files] == [f.file_index for f in loaded.files]
    for new, old in zip(scanned.files, loaded.files, strict=True):
        assert (new.source, new.encoding, new.encoding_auto, new.replaced_chars) == (
            old.source, old.encoding, old.encoding_auto, old.replaced_chars,
        )
        assert (new.line_count, new.first_time, new.last_time) == (len(old.lines), old.first_time, old.last_time)
    kept = expected[-keep:] if len(expected) > keep else expected
    pushed = expected[: len(expected) - len(kept)]
    assert list(scanned.segments) == list(kept)
    assert [(r.file_index, r.first_line, r.last_line, r.count) for r in scanned.unread] == reference_ranges(pushed)
    assert scanned.oversized == ()
    assert scanned.total_segments == len(expected)
    return scanned


@pytest.mark.parametrize("path", FIXTURES, ids=lambda p: p.name)
def test_each_fixture_gives_the_same_segments(path: Path):
    assert_same_as_before([path])


@pytest.mark.parametrize("keep", [1, 2, 3])
@pytest.mark.parametrize("path", FIXTURES, ids=lambda p: p.name)
def test_the_tail_and_the_unread_ranges_match(path: Path, keep: int):
    assert_same_as_before([path], keep=keep)


def test_several_files_by_time_by_given_order_and_overlap():
    a, b = LOGS / "join_a_0930.log", LOGS / "join_b_0900.log"
    overlap, plain = LOGS / "join_overlap.log", LOGS / "join_plain.log"
    web1, web2 = LOGS / "investigate_web01_0930.log", LOGS / "investigate_web01_1000.log"
    for paths in ([a, b], [b, a], [a, b, overlap], [a, plain, b], [web2, web1], [web1, web2]):
        for keep in (1000, 2):
            scanned = assert_same_as_before(paths, keep=keep)
    assert scanned.order == "time"
    untimed = assert_same_as_before([a, plain, b])
    assert untimed.order == "given" and any("時刻のない" in w for w in untimed.warnings)
    assert any("時間が重なっています" in w for w in assert_same_as_before([a, b, overlap]).warnings)


def test_the_same_name_in_two_folders_gets_numbered_labels(tmp_path: Path):
    (tmp_path / "x").mkdir()
    (tmp_path / "y").mkdir()
    for folder in ("x", "y"):
        (tmp_path / folder / "same.log").write_text("user@web01:~$ id\nuid=0\n", encoding="utf-8")
    scanned = scan_logs([tmp_path / "x" / "same.log", tmp_path / "y" / "same.log"])
    assert [f.label for f in scanned.files] == ["same.log（1番目）", "same.log（2番目）"]
    assert scanned.labels == {1: "same.log（1番目）", 2: "same.log（2番目）"}


def test_encodings_cp932_bom_and_utf16_given(tmp_path: Path):
    sjis = tmp_path / "sjis.log"
    sjis.write_bytes("user@web01:~$ echo こんにちは\nこんにちは\n".encode("cp932"))
    scanned = assert_same_as_before([sjis])
    assert scanned.files[0].encoding == "cp932" and scanned.files[0].encoding_auto
    bom = tmp_path / "bom.log"
    bom.write_bytes(b"\xef\xbb\xbf" + "user@web01:~$ echo 日本語\n日本語\n".encode())
    assert assert_same_as_before([bom]).files[0].encoding == "utf-8-sig"
    assert assert_same_as_before([bom], encoding="utf-8").segments[0].heading == "echo 日本語"  # 先頭に残った BOM は取る
    utf16 = tmp_path / "u16.log"
    utf16.write_bytes("user@web01:~$ echo 日本語\n日本語\n".encode("utf-16"))
    scanned = assert_same_as_before([utf16], encoding="utf-16")
    assert scanned.files[0].encoding == "utf-16" and not scanned.files[0].encoding_auto
    assert scanned.segments[0].output == "日本語"
    sjis_given = assert_same_as_before([LOGS / "rhel_sjis.log"], encoding="cp932")
    assert not sjis_given.files[0].encoding_auto


def test_a_multibyte_character_across_the_read_boundary(tmp_path: Path):
    """1MiB の境目にまたがる全角の文字（読み込みを1MiB ずつに分けても、文字が壊れない）。"""
    path = tmp_path / "boundary.log"
    head = "user@web01:~$ echo a\n"
    filler = "x" * (1024 * 1024 - len(head.encode()) - 1)  # 次の「あ」（3バイト）が境目をまたぐ
    path.write_bytes((head + filler + "あいう\nuser@web01:~$ echo b\n").encode("utf-8"))
    scanned = assert_same_as_before([path])
    assert scanned.files[0].replaced_chars == 0 and scanned.files[0].encoding == "utf-8"
    sjis = tmp_path / "boundary_sjis.log"
    sjis.write_bytes((head + "y" * (1024 * 1024 - len(head.encode()) - 1) + "あいう\nuser@web01:~$ echo b\n").encode("cp932"))
    scanned = assert_same_as_before([sjis])
    assert scanned.files[0].encoding == "cp932" and scanned.files[0].replaced_chars == 0


def test_an_unknown_encoding_name_is_a_read_error(tmp_path: Path):
    path = tmp_path / "a.log"
    path.write_text("user@web01:~$ id\n", encoding="utf-8")
    for name in ("no-such-codec", "rot13"):
        with pytest.raises(LogReadError, match="文字コードの名前が分かりません"):
            scan_logs([path], encoding=name)


def test_read_errors_name_the_file(tmp_path: Path):
    with pytest.raises(LogReadError, match="missing.log：ファイルがありません"):
        scan_logs([tmp_path / "missing.log"])
    with pytest.raises(LogReadError, match="フォルダを指しています"):
        scan_logs([tmp_path])
    with pytest.raises(LogReadError, match="1本も指定されていません"):
        scan_logs([])


def test_attached_prompts_count_only_when_the_same_device_appears_twice(tmp_path: Path):
    once = tmp_path / "once.log"
    once.write_text("edge-rt01#show version\nVersion 1\nother\n", encoding="utf-8")
    twice = tmp_path / "twice.log"
    twice.write_text("edge-rt01#show version\nVersion 1\nedge-rt01#show clock\n10:00\n", encoding="utf-8")
    assert [s.kind for s in assert_same_as_before([once]).segments] == [KIND_CHUNK]
    assert [s.kind for s in assert_same_as_before([twice]).segments] == [KIND_COMMAND, KIND_COMMAND]


def test_lines_before_the_first_command_become_chunks_and_empty_prompts_stay(tmp_path: Path):
    path = tmp_path / "chunks.log"
    header = [f"banner line {n}" for n in range(1, 451)]
    body = ["user@web01:~$ echo a", "a", "user@web01:~$ ", "user@web01:~$ echo b", "b", "user@web01:~$"]
    path.write_text("\n".join([*header, *body]) + "\n", encoding="utf-8")
    scanned = assert_same_as_before([path])
    assert [s.kind for s in scanned.segments] == [KIND_CHUNK, KIND_CHUNK, KIND_CHUNK, KIND_COMMAND, KIND_COMMAND]
    assert [s.heading for s in scanned.segments][:3] == [
        "chunks.log 1〜200行目", "chunks.log 201〜400行目", "chunks.log 401〜450行目"
    ]
    assert_same_as_before([path], chunk_lines=7)


def test_carriage_returns_overwrites_and_missing_final_newline(tmp_path: Path):
    path = tmp_path / "cr.log"
    path.write_bytes(b"user@web01:~$ echo a\r\nprogress 10%\rprogress 100%\r\nuser@web01:~$ echo b\r\n\r\n\r\nlast line no newline")
    scanned = assert_same_as_before([path])
    assert scanned.segments[0].output == "progress 100%"
    assert scanned.segments[-1].lines[-1].raw == "last line no newline"
    empty = tmp_path / "empty.log"
    empty.write_bytes(b"")
    assert scan_logs([empty]).total_segments == 0
    only_newline = tmp_path / "newline.log"
    only_newline.write_bytes(b"\n")
    assert_same_as_before([only_newline])


def test_make_readable_fast_path_gives_the_same_result():
    assert make_readable("plain text   ") == "plain text"
    assert make_readable("tab\there  ") == "tab\there"
    assert make_readable("日本語 ★ ") == "日本語 ★"
    assert make_readable("a\rb") == "b"  # 制御文字がある行は、今までの処理
    assert make_readable("\x1b[31mred\x1b[0m") == "red"


# --- 大きすぎる区切り ---


def commands(count: int) -> list[str]:
    out: list[str] = []
    for n in range(1, count + 1):
        out += [f"user@web01:~$ echo s{n}", f"s{n} out"]
    return out


def test_an_oversized_segment_is_not_held_and_does_not_use_a_slot(tmp_path: Path):
    path = tmp_path / "big.log"
    lines = commands(30)  # 区切り 30 個
    lines += ["user@web01:~$ show tech", *["z" * 40 for _ in range(10)], "user@web01:~$ echo last", "last out"]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    scanned = scan_logs([path], keep=25, max_segment_chars=200)
    assert [s.heading for s in scanned.segments][-1] == "echo last"
    assert "show tech" not in [s.heading for s in scanned.segments]
    assert len(scanned.segments) == 25  # 大きすぎる区切りは、25個の枠を使わない
    assert scanned.oversized_count == 1
    [big] = scanned.oversized
    assert (big.first_line, big.last_line) == (61, 71)
    assert scanned.unread_count == 6 and scanned.total_segments == 32  # 30＋大きすぎる1＋最後の1 のうち、押し出されたのは6


def test_the_size_limit_boundary_is_in_characters_including_newlines(tmp_path: Path):
    limit = 100

    def segments(extra: int):
        path = tmp_path / f"edge{extra}.log"
        command = "user@web01:~$ echo a"  # 20文字＋改行
        output = "x" * (limit - (len(command) + 1) - 1 + extra)  # 出力の行（改行を含めて足りる分）
        path.write_text(f"{command}\n{output}\nuser@web01:~$ echo b\nb\n", encoding="utf-8")
        return scan_logs([path], max_segment_chars=limit)

    exact = segments(0)  # ちょうど 100 文字：持つ
    assert [s.heading for s in exact.segments] == ["echo a", "echo b"] and exact.oversized_count == 0
    over = segments(1)  # 101 文字：大きすぎる
    assert [s.heading for s in over.segments] == ["echo b"] and over.oversized_count == 1


def test_an_oversized_chunk_before_the_first_command_is_listed(tmp_path: Path):
    path = tmp_path / "chunk.log"
    path.write_text("a" * 500 + "\nuser@web01:~$ echo b\nb\n", encoding="utf-8")
    scanned = scan_logs([path], max_segment_chars=100)
    assert [s.heading for s in scanned.segments] == ["echo b"]
    assert [(r.first_line, r.last_line) for r in scanned.oversized] == [(1, 1)]


def test_a_huge_single_line_without_a_newline_is_oversized_and_light(tmp_path: Path):
    path = tmp_path / "oneline.log"
    path.write_bytes(b"user@web01:~$ cat blob\n" + b"x" * (5 * 1024 * 1024))  # 改行の無い 5MB の1行
    tracemalloc.start()
    try:
        scanned = scan_logs([path])
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert scanned.segments == () and scanned.oversized_count == 1
    assert scanned.files[0].line_count == 2
    assert peak < 16 * 1024 * 1024


def test_a_stop_signal_leaves_the_scan(tmp_path: Path):
    path = tmp_path / "stop.log"
    path.write_bytes(b"user@web01:~$ echo a\n" + b"line\n" * (1024 * 1024))  # 5MB 余り（5回以上の読み込み）
    with pytest.raises(ScanStopped):
        scan_logs([path], should_stop=lambda: True)
    calls = []

    def stop_after_three() -> bool:
        calls.append(1)
        return len(calls) > 3

    with pytest.raises(ScanStopped):
        scan_logs([path], should_stop=stop_after_three)
    assert len(calls) == 4  # 1MiB 読むごとに確かめて、すぐ抜ける
    assert scan_logs([path], should_stop=lambda: False).total_segments == 1


# --- メモリ ---


def write_big_log(path: Path, megabytes: int) -> None:
    """コマンドの区切りがたくさんあるログ。"""
    with path.open("w", encoding="utf-8") as handle:
        written, number = 0, 0
        while written < megabytes * 1024 * 1024:
            number += 1
            block = f"user@web01:~$ echo step{number}\n" + "".join(
                f"step{number} line{k} 192.0.2.{k % 250 + 1} filler text for size\n" for k in range(1, 12)
            )
            handle.write(block)
            written += len(block)


def peak_of(path: Path) -> tuple[int, object]:
    tracemalloc.start()
    try:
        scanned = scan_logs([path])
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    return peak, scanned


def test_memory_does_not_grow_with_the_file_size(tmp_path: Path):
    small, big = tmp_path / "small.log", tmp_path / "big.log"
    write_big_log(small, 3)
    write_big_log(big, 30)
    assert big.stat().st_size > 30 * 1024 * 1024
    small_peak, small_scan = peak_of(small)
    big_peak, big_scan = peak_of(big)
    assert len(big_scan.segments) == 25 and big_scan.unread_count > 1000  # 区切りの数で上限がかかる
    assert big_peak < 32 * 1024 * 1024  # 30MB のファイルでも、決まった上限より下
    assert big_peak < 2 * small_peak  # 3MB のときの2倍未満（ファイルの大きさに比例しない）
    assert len(small_scan.segments) == 25


def test_one_huge_command_output_stays_under_the_limit(tmp_path: Path):
    path = tmp_path / "tech.log"
    with path.open("w", encoding="utf-8") as handle:
        handle.write("user@web01:~$ show tech-support\n")
        block = "".join(f"output line {n:06d} 192.0.2.1 padding padding padding\n" for n in range(20_000))
        for _ in range(25):  # 約 25MB の1つのコマンドの出力
            handle.write(block)
        handle.write("user@web01:~$ echo done\ndone\n")
    peak, scanned = peak_of(path)
    assert [s.heading for s in scanned.segments] == ["echo done"]
    assert scanned.oversized_count == 1 and scanned.total_segments == 2
    assert peak < 32 * 1024 * 1024
