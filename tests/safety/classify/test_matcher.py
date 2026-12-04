"""一覧の1項目が、コマンドに当たるかの照合（ADR-0014 決定2。REQ-36）。長いオプションの縮めた形・動詞の頭の一致・厳しい側に倒す向き。"""

from __future__ import annotations

import pytest

from commandpilot.safety.classify.checks import CheckContext
from commandpilot.safety.classify.matcher import Entry, entry_matches, option_matches, parse_subcommand

CTX = CheckContext()


def entry(**kwargs) -> Entry:
    kwargs.setdefault("commands", ("tool",))
    kwargs.setdefault("section", "read")
    return Entry(**kwargs)


def hit(e: Entry, *args: str) -> bool:
    return entry_matches(e, "tool", args, CTX)


# ---- 長いオプションを頭だけに縮めた形 ----


@pytest.mark.parametrize(
    ("word", "pattern", "abbreviate", "expected"),
    [
        ("--output", "--output", False, True),
        ("--output=x", "--output", False, True),
        ("--out=x", "--output", False, False),
        ("--out=x", "--output", True, True),
        ("--out", "--output", True, True),
        ("--o", "--output", True, True),
        ("--", "--output", True, False),  # -- だけは縮めた形ではない（オプションの終わり）
        ("--x", "--output", True, False),
        ("--outputs", "--output", True, False),
        ("--out=x", "--output*", True, True),
        ("--outp", "--output*", True, True),
        ("--output-file=x", "--output*", False, True),
        ("--out=x", "--output*", False, False),
        ("--compress=sh", "--compress-program*", True, True),
        ("-o", "--output", True, False),  # 短いオプションは縮めた形ではない
        ("--o", "-o", True, False),
        ("-fpr", "-fprint*", True, False),  # 1つの - で始まる長い形（find）は、縮めた形を認めない
        ("-b", "=-b", False, True),
        ("-br", "=-b", False, False),
        ("-bb", "-b", False, True),  # まとめ書きの中の b
    ],
)
def test_option_matches_with_and_without_the_abbreviation(word, pattern, abbreviate, expected):
    assert option_matches(word, pattern, abbreviate) is expected


def test_with_any_and_without_see_the_shortened_form_in_read_danger_and_change_entries():
    assert hit(entry(with_any=("--recursive",)), "--rec", "x")
    assert not hit(entry(without=("--output*",)), "--out=x")
    assert hit(entry(without=("--output*",)), "--reverse")
    assert not hit(entry(without=("--output*",), section="danger"), "--out=x")
    assert not hit(entry(without=("--output*",), section="change"), "--out=x")


def test_without_of_a_mark_entry_does_not_take_the_shortened_form_so_the_mark_does_not_vanish():
    marks = entry(without=("--lines*",), section="marks.heavy_read")
    assert hit(marks, "--lines=5") is False  # そのままの形では外れる（印は付かない）
    assert hit(marks, "--lin=5") is True  # 縮めた形では外れず、印が付いたまま（厳しい側）


def test_unless_all_and_only_options_take_only_the_exact_form():
    stats = entry(unless_all=(("--no-stream",),), section="marks.never_ends")
    assert hit(stats, "--no-str") is True  # 縮めた形では満たしたことにならない（印は付いたまま）
    assert hit(stats, "--no-stream") is False
    only = entry(only_options=("--list", "-a"))
    assert hit(only, "--list", "-a")
    assert not hit(only, "--lis")


def test_a_shortened_value_option_takes_the_next_word_but_an_exact_long_option_does_not_lose_its_name():
    e = entry(value_options=("--report-cycles",), unless_all=(("--report",), ("--report-cycles",)), section="marks.never_ends")
    assert hit(e, "--report", "x") is True  # --report-cycles が無い
    assert hit(e, "--report", "--report-cycles", "5") is False  # どちらもある
    shorter = entry(value_options=("--output",), args_any=("f",))
    assert hit(shorter, "--out", "x", "f")  # --out は --output の縮めた形で、x は値
    assert hit(entry(value_options=("--output",), max_args=0), "--out", "x")  # x は値なので、位置引数は0個


# ---- 動詞の頭の一致 ----


def test_a_tilde_word_matches_every_head_of_the_word():
    seq = parse_subcommand("route~ delete~")
    e = entry(subcommands=(seq,), section="danger")
    for args in (("route", "delete"), ("r", "d"), ("ro", "de"), ("rou", "del"), ("rout", "dele"), ("route", "delet")):
        assert hit(e, *args), args
    for args in (("rule", "delete"), ("route", "add"), ("routes", "delete"), ("", "delete"), ("route",)):
        assert not hit(e, *args), args


def test_a_word_without_a_tilde_still_needs_the_whole_word_or_a_pattern():
    e = entry(subcommands=(parse_subcommand("status|show list-*?"),))
    assert hit(e, "status") and hit(e, "show", "list-units") and hit(e, "status", "list-x")
    assert not hit(e, "stat") and not hit(e, "status", "other")


def test_parse_subcommand_reads_alternatives_optional_and_tilde():
    seq = parse_subcommand("address|addr|a show|list?")
    assert [word.alternatives for word in seq] == [("address", "addr", "a"), ("show", "list")]
    assert [word.optional for word in seq] == [False, True]
    assert parse_subcommand("flush~ ruleset~")[0].alternatives == ("flush~",)


# ---- 引数の形 ----


def test_arguments_with_glob_patterns_and_counts():
    assert hit(entry(args_any=("*:*",)), "a:b") and not hit(entry(args_any=("*:*",)), "ab")
    assert hit(entry(args_any=("flush*ruleset*",)), "flush ruleset")
    assert hit(entry(args_none=("e", "ex", "exe", "exec")), "netns", "list") and not hit(entry(args_none=("e", "ex", "exe", "exec")), "netns", "e", "n")
    assert hit(entry(max_args=1), "a") and not hit(entry(max_args=1), "a", "b")
    assert hit(entry(min_args=2), "a", "b") and not hit(entry(min_args=2), "a")
