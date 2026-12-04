"""REQ-83：AI の調査の動きの不具合（変更の依頼で終わらない・省いたコマンドを AI に知らせる・変更の依頼への最後の答え）。

偽の端末（機器）＋偽の LLM だけを使う。値はすべて架空。
"""

from __future__ import annotations

import json

import pytest

from commandpilot.flows import investigate as flow
from commandpilot.flows import progress as pg
from commandpilot.flows.report_layout import build_layout, layout_text
from tests.flows.investigate_support import Brain, make_flow_world, plan, sent_commands, sufficient
from tests.safety.gate.support import FakeHuman

BASE = {"hostname": {"output": "web01\r\n"}, "uname -a": {"output": "Linux web01 6.1.0 x86_64\r\n"}}
INSERT_COMMAND = "sudo apt-get install squid"
CHANGE_ASK = "squid をインストールして"


def scripts(**more) -> dict:
    return {**BASE, **more}


@pytest.fixture
def worlds(tmp_path):
    made = []

    def make(**kw):
        world = make_flow_world(tmp_path / f"w{len(made)}", **kw)
        made.append(world)
        return world

    yield make
    for world in made:
        world.device.close()


def change_intake(_prompt: str) -> dict:
    return {
        "purpose": "squid を入れられるかを確かめ、入れる手順を示す",
        "conditions": ["squid が今入っているかがわかっている", "squid を入れられる見込みがわかっている", "squid を入れる手順を示せる"],
        "kind": "change",
    }


def squid_report(_prompt: str) -> dict:
    return {
        "conclusion": "squid は今は入っていません。入れられる見込みです。この AI は調べるだけで、機器は何も変えていません。",
        "fact_numbers": [1],
        "condition_results": [
            {"number": 1, "satisfied": True, "fact_numbers": [1], "value": "入っていない"},
            {"number": 2, "satisfied": True, "fact_numbers": [1], "value": "入る見込み"},
            {"number": 3, "satisfied": True, "fact_numbers": [1], "value": INSERT_COMMAND},
        ],
        "unknowns": [],
        "next_steps": [f"squid を入れるには sudo の権限が要ります。次のコマンドで入ります。\n```\n{INSERT_COMMAND}\n```\n設定は `/etc/squid/squid.conf` にあります。"],
    }


def change_world(worlds):
    brain = Brain(
        plans=[plan("dpkg -s squid"), sufficient(1, 2, 3)], intake_kind="change",
        respond={"intake": change_intake, "report": squid_report}, judge={"dpkg -s squid": "read"},
    )
    return worlds(brain=brain, scripts=scripts(**{"dpkg -s squid": {"output": "dpkg-query: package 'squid' is not installed\r\n", "exit_code": 1}}))


# ---- 変更の依頼：数ラウンドで十分になり、最後の答えが「確かめた結果」と「次にできること」で終わる ----


def test_a_change_request_ends_in_a_few_rounds_with_the_change_notice_first(worlds):
    w = change_world(worlds)
    outcome = w.run(ask=CHANGE_ASK)
    assert outcome.exit_code == 0 and outcome.stop_reason == flow.STOP_SUFFICIENT
    assert len(w.of("plan_made")) <= 3
    requests = w.progress.of(pg.RequestProgress)
    assert requests[0].notice == ""  # 整理の前は、まだ分からない
    assert requests[-1].kind == "change" and requests[-1].notice == flow.CHANGE_NOTICE
    assert flow.CHANGE_NOTICE == "この AI は調べるだけで、変更はしません。確かめた結果と手順を示します"
    assert "試しに" not in "".join(item.notice for item in requests)  # 別の「試しに流すだけ」の知らせは出さない


def test_the_change_report_ends_with_what_was_checked_and_what_can_be_done_next(worlds):
    w = change_world(worlds)
    report = w.run(ask=CHANGE_ASK).report
    assert report.is_change and report.intro == flow.CHANGE_INTRO
    assert flow.CHANGE_INTRO == "この AI は調べるだけで、機器は何も変えていません。確かめた結果と、次にできることを示します。"
    layout = build_layout(report)
    assert layout["heads"]["next"] == "次にできること" and layout["is_change"] is True
    assert layout["commands"] == [INSERT_COMMAND]  # 行内のコードは、ボタンにしない
    text = layout_text(layout)
    assert "【次にできること】" in text and "【推奨する次の対応】" not in text
    for inner in ("調査メモ", "未実施", "この流れ", "メモ上"):
        assert inner not in text
    assert text.index("【結論】") < text.index("【次にできること】") < text.index("【詳しい根拠】")


def test_an_investigation_report_keeps_the_old_heading_and_has_no_buttons(worlds):
    w = worlds(brain=Brain(plans=[plan("hostname"), sufficient()]), scripts=scripts())
    report = w.run().report
    layout = build_layout(report)
    assert not report.is_change and layout["heads"]["next"] == "推奨する次の対応" and layout["commands"] == []


def test_the_record_keeps_the_change_mark_for_a_report_read_back(worlds):
    from commandpilot.flows.report_record import read_report

    w = change_world(worlds)
    w.run(ask=CHANGE_ASK)
    again = read_report(w.task)
    assert again is not None and again.is_change and build_layout(again)["commands"] == [INSERT_COMMAND]


def test_the_three_parts_got_the_new_rules_in_their_instructions(worlds):
    w = change_world(worlds)
    w.run(ask=CHANGE_ASK)
    prompts = w.client.prompts
    intake = next(text for text in prompts if "利用者の文" in text)
    step = next(text for text in prompts if "出す数の上限" in text)
    report = next(text for text in prompts if "調査メモ" in text and "出す数の上限" not in text and "知りたいこと" not in text)
    assert "変更できるかを確かめ、手順を示す" in intake and "変えた後でしか満たせない条件は書かないでください" in intake
    assert "すぐに「十分」にしてください" in step and "前に打ったので省きました" in step
    assert "この仕組みの中の言葉" in report and "1つの囲みに1行だけ" in report and "要る権限と一緒に" in report


# ---- 省いたコマンドを AI に知らせる ----


def run_repeating(worlds, rounds: int, command: str = "df -h"):
    brain = Brain(plans=[plan(command)] * rounds + [sufficient(1, 2)], facts={command: [(f"{command} の結果を確認した", "x")]})
    w = worlds(brain=brain, human=FakeHuman(continue_answer=True), scripts=scripts(**{command: {"output": "x\r\n"}}))
    return w, brain


def test_a_skipped_command_is_told_to_the_next_step_with_the_fact_number_and_recorded(worlds):
    w, brain = run_repeating(worlds, 2)
    w.run()
    assert sent_commands(w.device).count("df -h") == 1
    notice = brain.of("next_step")[2]["前の案への知らせ"]
    assert "次のコマンドは前に打ったので省きました" in notice and "「df -h」" in notice
    assert "結果は調査メモの事実 1 にあります" in notice
    plans = w.of("plan_made")
    assert plans[0]["skipped"] == 0 and plans[0]["skipped_commands"] == []
    assert plans[1]["skipped"] == 1 and plans[1]["skipped_commands"] == ["df -h"] and plans[1]["dropped"] == 0


def test_the_same_command_again_and_again_is_urged_to_use_the_previous_result(worlds):
    w, brain = run_repeating(worlds, 3)
    w.run()
    notices = [block.get("前の案への知らせ", "") for block in brain.of("next_step")]
    assert "続けて挙げています" not in notices[2]  # 1回目に省いた直後は、まだ促さない
    assert "「df -h」を続けて挙げています" in notices[3] and "前の結果を使って次を決めてください" in notices[3]
    assert [row["skipped"] for row in w.of("plan_made")][:4] == [0, 1, 1, 0]


def test_a_base_info_command_points_to_the_device_info(worlds):
    brain = Brain(plans=[plan("hostname"), sufficient(1, 2)])
    w = worlds(brain=brain, human=FakeHuman(continue_answer=True), scripts=scripts())
    w.run()
    notice = brain.of("next_step")[1]["前の案への知らせ"]
    assert "「hostname」" in notice and "結果は調査メモの機器の基本情報にあります" in notice


def test_a_refused_command_has_no_fact_so_the_notice_says_the_result_is_not_in_the_memo(worlds):
    brain = Brain(plans=[plan("ping 192.0.2.1"), plan("ping 192.0.2.1"), sufficient(1, 2)])
    w = worlds(brain=brain, human=FakeHuman(continue_answer=True), scripts=scripts())
    w.run()
    notice = brain.of("next_step")[2]["前の案への知らせ"]
    assert "「ping 192.0.2.1」" in notice and "結果は調査メモに残っていません" in notice


def test_a_plan_of_new_and_old_commands_records_only_the_old_as_skipped(worlds):
    brain = Brain(plans=[plan("df -h"), plan("df -h", "free -m"), sufficient(1, 2)])
    w = worlds(brain=brain, scripts=scripts(**{"df -h": {"output": "x\r\n"}, "free -m": {"output": "y\r\n"}}))
    w.run()
    plans = w.of("plan_made")
    assert plans[1]["commands"] == ["df -h", "free -m"] and plans[1]["skipped_commands"] == ["df -h"] and plans[1]["skipped"] == 1


def test_a_sufficient_answer_does_not_count_any_skipped_command(worlds):
    brain = Brain(plans=[plan("df -h"), sufficient(1, 2)])
    w = worlds(brain=brain, scripts=scripts(**{"df -h": {"output": "x\r\n"}}))
    w.run()
    plans = w.of("plan_made")
    assert plans[-1]["sufficient"] is True and plans[-1]["skipped"] == 0


def test_the_record_row_keeps_the_old_keys(worlds):
    w, _ = run_repeating(worlds, 2)
    w.run()
    for key in ("round", "sufficient", "condition_ids", "commands", "send_together", "dropped", "rejected"):
        assert key in w.of("plan_made")[0]
    json.dumps(w.of("plan_made"))  # 記録は JSON にできる


# ---- 知らせの出し方（画面・CLI） ----


def test_the_request_progress_is_shown_with_the_notice_in_the_screen_and_the_cli():
    from commandpilot.cli.render_flow import CliProgress
    from commandpilot.gui import ai_view

    item = pg.RequestProgress(ask="a", device="web01", kind="change", purpose="p", conditions=("c",), notice=flow.CHANGE_NOTICE)
    view = ai_view.progress_view(item)
    assert view["section"] == "request" and view["notice"] == flow.CHANGE_NOTICE and view["kind"] == "change"
    lines = CliProgress.lines(item)
    notice_at = next(index for index, line in enumerate(lines) if flow.CHANGE_NOTICE in line)
    assert notice_at < next(index for index, line in enumerate(lines) if "目的：" in line)  # 目的の上に出す
    plain = pg.RequestProgress(ask="a", device="web01", kind="investigate", purpose="p", conditions=("c",))
    assert ai_view.progress_view(plain)["notice"] == "" and not any(flow.CHANGE_NOTICE in line for line in CliProgress.lines(plain))
