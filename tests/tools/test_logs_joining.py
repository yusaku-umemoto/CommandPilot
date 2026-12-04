"""複数のログのつなぎ（REQ-07）：時刻順・指定した順・警告・根拠のファイル名と行番号。"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pytest

from commandpilot.tools.logs import ORDER_AS_GIVEN, ORDER_BY_TIME, LogReadError, load_logs

LOGS = Path(__file__).resolve().parent.parent / "fixtures" / "logs"
A = LOGS / "join_a_0930.log"
B = LOGS / "join_b_0900.log"
OVERLAP = LOGS / "join_overlap.log"
PLAIN = LOGS / "join_plain.log"


def find(logs, text: str):
    hits = [line for line in logs.lines if line.text == text]
    assert len(hits) == 1, text
    return hits[0]


def test_later_file_given_first_is_still_sorted_by_time():
    logs = load_logs([A, B])  # 09:30 のファイルを先に指定
    assert logs.order == ORDER_BY_TIME
    assert [f.source for f in logs.files] == ["join_b_0900.log", "join_a_0930.log"]
    assert logs.warnings == ()
    assert logs.lines[0].source == "join_b_0900.log"
    assert logs.lines[-1].source == "join_a_0930.log"
    assert len(logs.lines) == 6


def test_evidence_has_file_name_given_index_and_physical_line_number():
    logs = load_logs([A, B])
    restart = find(logs, "user@web01:~$ systemctl restart nginx")
    assert (restart.source, restart.file_index, restart.line_no) == ("join_a_0930.log", 1, 1)
    active = find(logs, "active")
    assert (active.source, active.file_index, active.line_no) == ("join_a_0930.log", 1, 3)
    started = find(logs, "Nov 15 09:00:00 web01 nginx[100]: started")
    assert (started.source, started.file_index, started.line_no) == ("join_b_0900.log", 2, 2)
    assert started.time == datetime(2026, 11, 15, 9, 0, 5)


def test_files_keep_their_own_line_order_inside():
    logs = load_logs([A, B])
    for f in logs.files:
        assert [line.line_no for line in f.lines] == list(range(1, len(f.lines) + 1))


def test_untimed_file_makes_the_whole_order_as_given_with_a_warning():
    logs = load_logs([A, PLAIN, B])
    assert logs.order == ORDER_AS_GIVEN
    assert [f.source for f in logs.files] == ["join_a_0930.log", "join_plain.log", "join_b_0900.log"]
    assert any("join_plain.log" in w and "時刻のない" in w for w in logs.warnings)
    assert not any("join_a_0930.log" in w for w in logs.warnings)
    assert [line.file_index for line in logs.lines][:3] == [1, 1, 1]


def test_given_order_is_kept_for_untimed_files_only():
    logs = load_logs([PLAIN, A])
    assert logs.order == ORDER_AS_GIVEN
    assert [f.source for f in logs.files] == ["join_plain.log", "join_a_0930.log"]


def test_single_untimed_file_has_no_warning():
    logs = load_logs([PLAIN])
    assert logs.order == ORDER_AS_GIVEN
    assert logs.warnings == ()


def test_overlap_gives_a_warning_naming_both_files():
    logs = load_logs([A, B, OVERLAP])
    assert logs.order == ORDER_BY_TIME
    assert [f.source for f in logs.files] == ["join_b_0900.log", "join_a_0930.log", "join_overlap.log"]
    overlaps = [w for w in logs.warnings if "重な" in w]
    assert len(overlaps) == 1
    assert "join_a_0930.log" in overlaps[0] and "join_overlap.log" in overlaps[0]
    assert "join_b_0900.log" not in overlaps[0]


def test_no_overlap_no_warning_even_when_touching(tmp_path: Path):
    first = tmp_path / "first.log"
    second = tmp_path / "second.log"
    first.write_text("[Sun Nov 15 09:00:00.000 2026] a\n[Sun Nov 15 09:00:10.000 2026] b\n", encoding="utf-8")
    second.write_text("[Sun Nov 15 09:00:10.000 2026] c\n[Sun Nov 15 09:00:20.000 2026] d\n", encoding="utf-8")
    logs = load_logs([first, second])
    assert logs.warnings == ()
    assert [f.source for f in logs.files] == ["first.log", "second.log"]


def test_same_first_time_keeps_given_order(tmp_path: Path):
    one = tmp_path / "one.log"
    two = tmp_path / "two.log"
    one.write_text("[Sun Nov 15 09:00:00.000 2026] a\n", encoding="utf-8")
    two.write_text("[Sun Nov 15 09:00:00.000 2026] b\n", encoding="utf-8")
    assert [f.source for f in load_logs([two, one]).files] == ["two.log", "one.log"]
    assert [f.source for f in load_logs([one, two]).files] == ["one.log", "two.log"]


def test_same_file_name_in_different_folders_is_told_apart_by_index(tmp_path: Path):
    (tmp_path / "x").mkdir()
    (tmp_path / "y").mkdir()
    one = tmp_path / "x" / "web.log"
    two = tmp_path / "y" / "web.log"
    one.write_text("a\n", encoding="utf-8")
    two.write_text("b\n", encoding="utf-8")
    logs = load_logs([one, two])
    assert [(line.source, line.file_index) for line in logs.lines] == [("web.log", 1), ("web.log", 2)]
    assert any("1番目" in w and "2番目" in w for w in logs.warnings)  # 警告の文でも見分けられる
    assert all(str(tmp_path) not in line.source for line in logs.lines)  # フォルダ名は入らない


def test_lines_are_the_concatenation_of_files_in_order():
    logs = load_logs([A, B, OVERLAP])
    assert logs.lines == tuple(line for f in logs.files for line in f.lines)


def test_no_files_is_an_error():
    with pytest.raises(LogReadError):
        load_logs([])


def test_missing_file_is_an_error_naming_it(tmp_path: Path):
    with pytest.raises(LogReadError) as e:
        load_logs([A, tmp_path / "gone.log"])
    assert "gone.log" in str(e.value)


def test_encoding_applies_to_all_files():
    logs = load_logs([A, B], encoding="utf-8")
    assert all(f.encoding == "utf-8" and not f.encoding_auto for f in logs.files)


def test_overlap_is_warned_even_when_an_untimed_file_is_mixed_in():
    logs = load_logs([A, PLAIN, OVERLAP])
    assert logs.order == ORDER_AS_GIVEN
    assert [f.source for f in logs.files] == ["join_a_0930.log", "join_plain.log", "join_overlap.log"]
    assert any("時刻のない" in w and "join_plain.log" in w for w in logs.warnings)
    overlaps = [w for w in logs.warnings if "重な" in w]
    assert len(overlaps) == 1
    assert "join_a_0930.log" in overlaps[0] and "join_overlap.log" in overlaps[0]
    assert "join_plain.log" not in overlaps[0]


def test_overlap_warning_does_not_depend_on_given_order_of_untimed_file():
    logs = load_logs([OVERLAP, PLAIN, A])
    overlaps = [w for w in logs.warnings if "重な" in w]
    assert len(overlaps) == 1
    assert "join_a_0930.log" in overlaps[0] and "join_overlap.log" in overlaps[0]


def test_sort_uses_first_appearing_time_even_if_clock_goes_back(tmp_path: Path):
    a = tmp_path / "a.log"
    b = tmp_path / "b.log"
    # A は 10:00 から始まり、途中で 08:00 に戻る。B は 09:00 から始まる
    a.write_text("[Sun Nov 15 10:00:00.000 2026] a1\n[Sun Nov 15 08:00:00.000 2026] a2\n", encoding="utf-8")
    b.write_text("[Sun Nov 15 09:00:00.000 2026] b1\n", encoding="utf-8")
    logs = load_logs([a, b])
    assert logs.order == ORDER_BY_TIME
    assert [f.source for f in logs.files] == ["b.log", "a.log"]  # 最初の時刻は B が 09:00、A が 10:00
    assert logs.files[1].first_time == datetime(2026, 11, 15, 10, 0, 0)
    assert [line.text for line in logs.lines] == ["b1", "a1", "a2"]
