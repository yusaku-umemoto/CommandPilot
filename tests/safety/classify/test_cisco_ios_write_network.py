"""Cisco IOS の ``write network`` に、URL が無くても外への送信の印を付ける（REQ-50。ADR-0014 決定4）。値は架空（アドレスは 192.0.2.0/24）。"""

from __future__ import annotations

import pytest

from commandpilot.safety.classify import classify_batch
from tests.safety.classify.support import C, D, EXTERNAL, R, cisco_rules, run_cisco


def reason_for(result, item: str = "write network"):
    return next(r for r in result.reasons if r.section == "フラグ（外部への送信）" and r.item == item)


@pytest.mark.parametrize(
    "line",
    ["write network", "wr net", "write net", "write network tftp://192.0.2.10/r1.cfg", "wr n", "WRITE NETWORK", "  wr   net  "],
)
def test_write_network_and_its_short_forms_are_a_change_with_the_outbound_mark(line):
    result = run_cisco(line)
    assert result.category is C, line
    assert EXTERNAL in result.marks, line
    reason = reason_for(result)
    assert reason.source == "cisco-ios.yaml" and "write network" in reason.text


@pytest.mark.parametrize("line", ["write memory", "wr mem", "write", "wr", "copy running-config startup-config"])
def test_write_memory_stays_a_change_without_the_mark(line):
    result = run_cisco(line)
    assert result.category is C, line
    assert EXTERNAL not in result.marks and result.marks == ()


@pytest.mark.parametrize("line", ["write erase", "wr e"])
def test_write_erase_stays_danger_without_the_mark(line):
    result = run_cisco(line)
    assert result.category is D, line
    assert EXTERNAL not in result.marks


def test_write_network_with_a_url_has_one_mark_and_keeps_the_url_reason():
    result = run_cisco("write network tftp://192.0.2.10/r1.cfg")
    assert result.marks == (EXTERNAL,)
    assert any(r.item == "tftp:" for r in result.reasons) and any(r.item == "write network" for r in result.reasons)


def test_do_write_network_in_a_config_mode_has_the_mark():
    result = run_cisco("do wr net", "config")
    assert result.category is C and EXTERNAL in result.marks


def test_write_network_alone_in_a_config_mode_also_has_the_mark_and_stays_a_change():
    result = run_cisco("write network", "config")
    assert result.category is C and EXTERNAL in result.marks


def test_the_last_line_of_a_batch_has_the_mark_and_the_other_lines_do_not():
    results = classify_batch(["conf t", "end", "wr net"], rules=cisco_rules())
    assert [r.category for r in results] == [C, C, C]
    assert [EXTERNAL in r.marks for r in results] == [False, False, True]


def test_a_batch_inside_a_config_mode_marks_the_write_network_line_too():
    results = classify_batch(["conf t", "interface Gi0/1", "do wr net"], rules=cisco_rules())
    assert [EXTERNAL in r.marks for r in results] == [False, False, True]


@pytest.mark.parametrize("line", ["show running-config | include network", "show network", "show ip route network", "sh run | section write network"])
def test_a_line_that_only_has_the_word_network_as_an_argument_stays_a_read_without_the_mark(line):
    result = run_cisco(line)
    assert result.category is R, line
    assert result.marks == (), line


def test_a_line_whose_second_word_only_starts_like_network_is_not_marked():
    assert EXTERNAL not in run_cisco("write nettest").marks
    assert EXTERNAL not in run_cisco("write memory network").marks
