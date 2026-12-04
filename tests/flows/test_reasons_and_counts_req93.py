"""REQ-93 の8：状況の数（呼び出し・今月の使用量・周）が、終わったときに実際の値と同じ。理由の名前を、人が読む所に出さない。"""

from __future__ import annotations

import io
import json
import re

import pytest

from commandpilot.cli.render_flow import CliProgress
from commandpilot.flows import progress as pg
from commandpilot.llm.check import human_detail
from commandpilot.llm.gateway import reasons
from commandpilot.llm.gateway.reason_texts import REASON_TEXTS
from tests.flows.investigate_support import Brain, make_flow_world, plan, sufficient

SCRIPTS = {"hostname": {"output": "web01\r\n"}, "uname -a": {"output": "Linux\r\n"}, "df -h": {"output": "x\r\n"}}


def month_calls(world) -> int:
    data = json.loads((world.root / "data" / "llm-usage.json").read_text("utf-8"))
    return sum(month["calls"] for month in data["months"].values())


def last_state(world) -> pg.StateProgress:
    return world.progress.of(pg.StateProgress)[-1]


def check_counts(world, outcome) -> None:
    last = last_state(world)
    assert last.calls == outcome.calls == month_calls(world) > 0
    assert last.rounds == outcome.rounds
    assert last.usage is not None and last.usage.calls == outcome.calls


def test_the_last_state_has_the_real_numbers_after_a_normal_end(tmp_path):
    world = make_flow_world(tmp_path, brain=Brain(plans=[plan("df -h"), sufficient()]), scripts=SCRIPTS)
    outcome = world.run()
    assert outcome.exit_code == 0 and outcome.rounds == 2
    check_counts(world, outcome)
    assert isinstance(world.progress.items[-1], pg.ReportProgress)  # 進み具合の最後は報告のまま


def test_the_state_is_fresh_before_the_first_command(tmp_path):
    seen: list[int] = []

    class Human:
        interactive = True

    world = make_flow_world(tmp_path, brain=Brain(plans=[sufficient()]), scripts=SCRIPTS)
    original = world.progress.notify

    def notify(item):
        if isinstance(item, pg.RequestProgress) and item.purpose:  # 依頼の整理の直後
            seen.append(last_state(world).calls)
        original(item)

    world.progress.notify = notify
    world.run()
    assert seen == [1]


def test_an_early_failure_shows_the_real_numbers_and_a_sentence(tmp_path):
    world = make_flow_world(tmp_path, brain=Brain(respond={"intake": lambda prompt: {"wrong": True}}), scripts=SCRIPTS)
    outcome = world.run()
    assert outcome.exit_code == 1 and outcome.detail == reasons.SCHEMA_MISMATCH  # 記録・JSON の名前は変えない
    check_counts(world, outcome)
    assert human_detail(outcome.detail) == REASON_TEXTS[reasons.SCHEMA_MISMATCH]


def test_a_failed_report_says_why_in_words(tmp_path):
    world = make_flow_world(tmp_path, brain=Brain(plans=[plan("df -h"), sufficient()], report_fail=True), scripts=SCRIPTS)
    outcome = world.run()
    check_counts(world, outcome)
    assert "schema_mismatch" not in outcome.report.conclusion and "形式" in outcome.report.conclusion


def test_an_interruption_shows_the_real_numbers(tmp_path):
    world = make_flow_world(tmp_path, brain=Brain(plans=[plan("df -h"), sufficient()]), scripts=SCRIPTS)
    outcome = world.run(should_stop=lambda: len(world.brain.calls) >= 2)
    assert outcome.exit_code == 130
    check_counts(world, outcome)


def test_the_refresh_adds_no_line_to_the_cli():
    out = io.StringIO()
    sink = CliProgress(out)
    sink.notify(pg.StateProgress(stage="semi_auto", calls=1, refresh=True))
    assert out.getvalue() == ""
    sink.notify(pg.StateProgress(stage="semi_auto", calls=1))
    assert "呼び出し：1 回" in out.getvalue()


@pytest.mark.parametrize("reason", sorted(reasons.NOT_SENT_REASONS | reasons.FAILED_REASONS))
def test_every_gateway_reason_has_a_japanese_sentence(reason: str):
    text = human_detail(reason)
    assert text != reason and re.search(r"[ぁ-ん]", text) and not re.search(r"\b[a-z]+_[a-z_]+\b", text)


def test_the_list_of_reasons_is_complete():
    """reasons.py に足した理由の名前が、2つの集まりのどちらかに入っている（入っていなければ、上の確かめから漏れる）。"""
    names = {value for key, value in vars(reasons).items() if key.isupper() and isinstance(value, str) and not key.startswith("LIMIT_")}
    names |= {reasons.LIMIT_REACHED, reasons.LIMIT_KIND_UNAVAILABLE}
    assert names - {reasons.OK} == set(reasons.NOT_SENT_REASONS | reasons.FAILED_REASONS)
