"""「終わらない」の印（決定者の決定3。REQ-36）：終わらない形に印が付き、回数や時間を付けた形の例が入る。

AI が打とうとしたときに断って打ち直させるのは REQ-37。ここは印と例を付けるところまで。人が自分で打つときは止めない
（もとの分類は変わらない：読み取りのものは読み取りのまま）。
"""

from __future__ import annotations

import pytest

from commandpilot.safety.classify import Category, Mark, NeverEndsExample
from tests.safety.classify.support import NEVER, R, U, run

NEVER_ENDS = [
    ("tail -f x", R),
    ("tail -F /var/log/syslog", R),
    ("tail --follow=name x", R),
    ("tail -n 10 -f x", R),
    ("ping h", R),
    ("ping6 h", R),
    ("ping -i 1 h", R),
    ("top", R),
    ("top -b", R),
    ("top -n 1", R),
    ("watch df -h", U),
    ("tcpdump -i eth0", R),
    ("tcpdump", R),
    ("journalctl -f", R),
    ("journalctl -u x --follow", R),
    ("dmesg -w", R),
    ("dmesg --follow", R),
    ("docker logs -f x", R),
    ("podman logs --follow x", R),
    ("docker container logs -f x", R),
    ("docker stats", R),
    ("podman stats", R),
    ("docker events", U),
    ("kubectl logs -f p", R),
    ("kubectl -n kube-system logs -f p", R),
    ("kubectl get pods -w", R),
    ("kubectl get pods --watch", R),
    ("vmstat 1", R),
    ("vmstat", R),
    ("iostat 1", R),
    ("mpstat 1", R),
    ("sar 1", R),
    ("mtr h", R),
    ("mtr -r h", R),
    ("mtr -c 10 h", R),
    ("yes", U),
    ("vi f", U),
    ("vim f", U),
    ("nano f", U),
    ("htop", U),
    ("mc", U),
]

ENDS = [
    "ping -c 4 h",
    "ping -c4 h",
    "ping -w 5 h",
    "top -b -n 1",
    "top -bn1",
    "top -bn 1",
    "tail -n 100 x",
    "tail x",
    "timeout 10 tcpdump -c 100 -i eth0",
    "docker logs --tail 100 x",
    "docker logs x",
    "docker stats --no-stream",
    "kubectl logs --tail=200 p",
    "kubectl get pods",
    "journalctl -n 200 --no-pager",
    "dmesg",
    "vmstat 1 5",
    "iostat 1 5",
    "mpstat 1 5",
    "sar 1 5",
    "mtr -r -c 10 h",
    "mtr --report --report-cycles 10 h",
    "timeout 10 tail -f x",
    "timeout 5 ping h",
    "timeout -s KILL 5 watch ls",
    "timeout 2m journalctl -f",
    "sudo timeout 10 tail -f x",
    "timeout 10 docker events",
]


def test_the_listed_forms_are_the_ones_in_the_request():
    assert len(NEVER_ENDS) >= 35 and len(ENDS) >= 25


@pytest.mark.parametrize(("line", "category"), NEVER_ENDS)
def test_the_form_gets_the_mark_and_examples_and_keeps_its_category(line, category):
    result = run(line)
    assert NEVER in result.marks, line
    assert result.category is category, [r.text for r in result.reasons]
    assert result.never_ends_examples, line
    for example in result.never_ends_examples:
        assert isinstance(example, NeverEndsExample) and example.before and example.after and example.before != example.after


@pytest.mark.parametrize("line", ENDS)
def test_the_form_with_a_count_or_a_time_gets_no_mark(line):
    result = run(line)
    assert NEVER not in result.marks, [r.text for r in result.reasons]
    assert result.never_ends_examples == ()


def test_the_examples_from_the_request():
    pairs = {
        "tail -f x": "tail -n 200 x",
        "ping h": "ping -c 4 h",
        "top": "top -b -n 1",
        "journalctl -f": "journalctl -n 200 --no-pager",
        "tcpdump -i eth0": "timeout 10 tcpdump -c 100 -i eth0",
    }
    for line, after in pairs.items():
        examples = {(e.before, e.after) for e in run(line).never_ends_examples}
        assert any(e_after == after for _, e_after in examples), (line, examples)


def test_every_never_ends_entry_in_the_list_has_an_example_and_the_example_is_not_itself_endless():
    from tests.safety.classify.support import default_rules

    rules = default_rules()
    assert rules.never_ends
    for entry in rules.never_ends:
        assert entry.examples, entry.item
        for before, after in entry.examples:
            assert NEVER in run(before).marks, before
            assert NEVER not in run(after).marks, after


def test_timeout_removes_the_mark_but_a_zero_time_does_not():
    assert NEVER not in run("timeout 10 tail -f x").marks
    assert NEVER in run("timeout 0 tail -f x").marks
    assert NEVER in run("timeout 0s ping h").marks


def test_the_mark_is_not_a_change_of_category_so_a_person_typing_is_not_stopped():
    assert run("tail -f x").category is Category.READ
    assert Mark.NEVER_ENDS.label == "終了しない"


def test_the_mark_applies_to_each_part_of_a_joined_line_and_to_pipes():
    assert NEVER in run("ls; tail -f x").marks
    assert NEVER in run("tail -f x | grep error").marks
    assert NEVER in run("ls && ping h").marks
