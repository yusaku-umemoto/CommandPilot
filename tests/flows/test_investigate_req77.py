"""REQ-77：調査の流れの報告が、完了の条件ごとの根拠の手順・分かった値を持ち、「未解明の点」に「『コマンド』：文」の形の行を足さず、
作業記録から同じ形で読み直せ、「IP アドレスを調べて」で関係の薄いコマンドを打たない。

偽の端末（機器）＋偽の LLM だけを使う（本物の機器・LLM・外のネットワークには接続しない）。値はすべて架空（アドレスは 192.0.2.0/24）。
"""

from __future__ import annotations

import copy
import re

import pytest

from commandpilot.flows import investigate as flow
from commandpilot.flows.report_layout import build_layout, layout_text
from commandpilot.flows.report_record import read_report, report_from_events
from commandpilot.profiles.loader import load_profile
from tests.flows.investigate_support import Brain, flow_profile, make_flow_world, plan, sent_commands, sufficient

BASE = {"hostname": {"output": "web01\r\n"}, "uname -a": {"output": "Linux web01 6.1.0 x86_64\r\n"}}
THREE = ["IP アドレスがわかっている", "ディスクの空きがわかっている", "原因がまとまっている"]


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


def intake_three(_prompt: str) -> dict:
    return {"purpose": "web01 の状態を調べる", "conditions": THREE, "kind": "investigate"}


def report_for_three(_prompt: str) -> dict:
    """条件1は事実1（手順3）、条件2は事実2（手順4）を根拠にし、条件3は根拠が無い。"""
    return {
        "conclusion": "web01 の IP は 192.0.2.11 で、ディスクの空きは 22G。",
        "fact_numbers": [1, 2],
        "condition_results": [
            {"number": 1, "satisfied": True, "fact_numbers": [1], "value": "192.0.2.11/24"},
            {"number": 2, "satisfied": True, "fact_numbers": [2], "value": "空き 22G"},
            {"number": 3, "satisfied": False, "fact_numbers": [], "value": ""},
        ],
        "unknowns": ["原因はこの調査では分からない"],
        "next_steps": ["ログを見る\n```\ntail -n 50 /var/log/syslog\n```"],
    }


def three_world(worlds, **more):
    brain = Brain(
        plans=[plan("ip -brief addr"), plan("df -h"), sufficient(1, 2)], respond={"intake": intake_three, "report": report_for_three},
        facts={"ip -brief addr": [("eth0 の IP は 192.0.2.11/24", "eth0 UP 192.0.2.11/24")], "df -h": [("/ の空きは 22G", "/dev/sda1 40G 18G 22G")]},
        **more,
    )
    scripts = {**BASE, "ip -brief addr": {"output": "eth0 UP 192.0.2.11/24\r\n"}, "df -h": {"output": "/dev/sda1 40G 18G 22G\r\n"}}
    return worlds(brain=brain, scripts=scripts)


# --- 条件ごとの根拠の手順と値 ---


def test_each_condition_has_the_step_numbers_of_its_evidence_and_the_value_from_the_report(worlds):
    w = three_world(worlds)
    outcome = w.run()
    assert outcome.exit_code == 0
    first, second, third = outcome.report.criteria_results
    assert (first.id, first.satisfied, first.value, first.steps, first.fact_ids) == ("C1", True, "192.0.2.11/24", (3,), ("F1",))
    assert (second.value, second.steps, second.fact_ids) == ("空き 22G", (4,), ("F2",))
    assert (third.satisfied, third.value, third.steps, third.fact_ids) == (False, "", (), ())
    assert [(step.number, step.command) for step in outcome.steps][2:] == [(3, "ip -brief addr"), (4, "df -h")]  # 手順の番号は、進み具合の手の番号と同じ
    assert [(item.fact_id, item.steps) for item in outcome.report.evidence] == [("F1", (3,)), ("F2", (4,))]


def test_the_layout_has_one_row_per_condition_with_the_step_numbers_and_never_repeats_the_command(worlds):
    w = three_world(worlds)
    report = w.run().report
    layout = build_layout(report)
    assert [row["steps_text"] for row in layout["rows"]] == ["手順3", "手順4", "－"]
    assert [row["status"] for row in layout["rows"]] == ["met", "met", "not_met"]
    table = layout_text(layout).split("【確かめた項目】")[1].split("【未解明の点】")[0]
    assert "ip -brief addr" not in table and "df -h" not in table  # コマンドの全文は表に繰り返さない
    assert "ip -brief addr" in layout_text(layout).split("【詳しい根拠】")[1]  # 詳しい根拠にだけ残す


# --- 未解明の点 ---


def test_the_things_the_output_reader_could_not_tell_are_not_added_as_command_colon_condition_lines(worlds):
    w = three_world(worlds, unknowns={"ip -brief addr": ["IPv6 の様子は出力から分からない", "原因はこの出力から分からない"], "df -h": ["IP アドレスがわかっている"]})
    outcome = w.run()
    unknowns = list(outcome.report.unknowns)
    assert unknowns == ["原因はこの調査では分からない"]  # 報告の部品が書いた、本当に分からない点だけ
    assert not [text for text in unknowns if re.match(r"「.+」：", text)]
    assert any("IPv6 の様子は出力から分からない" in str(row.get("response")) for row in w.of("part_answered"))  # 作業記録の部品の答えには、今までどおり残る


def test_the_cut_of_too_many_facts_stays_as_one_sentence_with_the_step_number(worlds):
    many = [(f"事実{i}", f"e{i}") for i in range(1, 23)]
    brain = Brain(plans=[plan("ip -brief addr"), sufficient(1, 2)], facts={"ip -brief addr": many})
    w = worlds(brain=brain, scripts={**BASE, "ip -brief addr": {"output": "eth0 UP\r\n"}})
    unknowns = list(w.run().report.unknowns)
    assert any(text.startswith(flow.FACTS_OMITTED_NOTE) and "手順3" in text and not text.startswith("「") for text in unknowns)


# --- 作業記録 ---


def test_the_record_has_the_new_fields_and_still_has_the_old_ones(worlds):
    w = three_world(worlds)
    outcome = w.run()
    (issued,) = w.of("report_issued")
    for name in ("made_by", "conclusion", "fact_ids", "criteria_results", "unknowns_count", "hops_count", "hops", "exit_code"):  # 今の欄
        assert name in issued
    assert issued["unknowns_count"] == len(outcome.report.unknowns)
    for name in ("unknowns", "next_steps", "evidence", "intro", "stopped_by_limit"):  # 足した欄
        assert name in issued
    assert issued["criteria_results"][0] == {"id": "C1", "satisfied": True, "text": THREE[0], "fact_ids": ["F1"], "steps": [3], "value": "192.0.2.11/24"}
    assert issued["evidence"][0]["steps"] == [3] and issued["evidence"][0]["command"] == "ip -brief addr"


def test_the_report_read_back_from_the_record_is_the_same_text_as_the_original(worlds):
    w = three_world(worlds)
    original = w.run().report
    again = read_report(w.task)
    assert again is not None
    assert layout_text(build_layout(again)) == layout_text(build_layout(original))
    assert again.task_id == original.task_id and again.made_by == "llm"


def test_a_record_written_before_the_new_fields_is_read_with_the_new_fields_empty_and_the_evidence_taken_from_the_facts(worlds):
    w = three_world(worlds)
    original = w.run().report
    events = copy.deepcopy(w.records())
    for event in events:
        if event["type"] == "report_issued":
            for name in ("unknowns", "next_steps", "evidence", "intro", "stopped_by_limit"):
                event.pop(name)
            event["criteria_results"] = [{"id": row["id"], "satisfied": row["satisfied"]} for row in event["criteria_results"]]
    old = report_from_events(events, original.task_id)
    assert old is not None
    assert old.conclusion == original.conclusion
    assert [(item.fact_id, item.command, item.statement) for item in old.evidence] == [(item.fact_id, item.command, item.statement) for item in original.evidence]
    assert old.unknowns == () and old.next_steps == () and [item.steps for item in old.criteria_results] == [(), (), ()]
    text = layout_text(build_layout(old))  # 古い記録でも、並びは同じ（足した欄は空）
    assert text.index("【結論】") < text.index("【確かめた項目】") < text.index("【未解明の点】") < text.index("【推奨する次の対応】") < text.index("【詳しい根拠】")


def test_a_record_without_a_report_gives_none(worlds):
    w = three_world(worlds)
    assert report_from_events([], "T1") is None
    assert report_from_events([row for row in w.records() if row["type"] != "report_issued"], "T1") is None


# --- 範囲の外の番号 ---


def test_a_condition_fact_number_that_is_not_in_the_memo_stops_the_report_and_the_code_makes_one(worlds):
    def bad(_prompt: str) -> dict:
        answer = report_for_three(_prompt)
        answer["condition_results"][0]["fact_numbers"] = [99]
        return answer

    brain = Brain(plans=[plan("ip -brief addr"), sufficient(1, 2)], respond={"intake": intake_three, "report": bad})
    w = worlds(brain=brain, scripts={**BASE, "ip -brief addr": {"output": "eth0 UP\r\n"}})
    outcome = w.run()
    assert outcome.report.made_by == "code"  # 番号が一覧に無い：LLM の報告は使わず、コードが調査メモから作る
    assert {row["status"] for row in build_layout(outcome.report)["rows"]} == {"unverified"}


def test_the_code_made_report_marks_every_condition_as_unverified_not_as_not_met(worlds):
    brain = Brain(plans=[plan("ip -brief addr"), sufficient(1, 2)], report_fail=True, respond={"intake": intake_three})
    w = worlds(brain=brain, scripts={**BASE, "ip -brief addr": {"output": "eth0 UP\r\n"}})
    report = w.run().report
    assert report.made_by == "code"
    layout = build_layout(report)
    assert [row["status"] for row in layout["rows"]] == ["unverified"] * 3
    assert [row["status_text"] for row in layout["rows"]] == ["未確認"] * 3


# --- 「IP アドレスを調べて」 ---


def ip_intake(_prompt: str) -> dict:
    return {"purpose": "web01 の IP アドレスを調べる", "conditions": ["web01 に設定されている IP アドレスがわかっている"], "kind": "investigate"}


def test_asking_for_the_ip_address_on_linux_sends_three_base_commands_and_one_more_without_uptime_df_or_free(worlds):
    brain = Brain(plans=[plan("ip -brief addr"), sufficient(1)], respond={"intake": ip_intake})
    scripts = {
        "hostname": {"output": "web01\r\n"}, "uname -a": {"output": "Linux web01 6.1.0 x86_64\r\n"}, "cat /etc/os-release": {"output": "NAME=Ubuntu\r\n"},
        "ip -brief addr": {"output": "eth0 UP 192.0.2.11/24\r\n"},
    }
    w = worlds(brain=brain, scripts=scripts, profile=load_profile("linux"))
    outcome = w.run("web01 の IP アドレスを調べて")
    sent = sent_commands(w.device)
    assert sent == ["hostname", "uname -a", "cat /etc/os-release", "ip -brief addr"]  # 送るのは 3＋1 手
    assert not {"uptime", "df -h", "free -m"} & set(sent)
    assert len(outcome.steps) == 4 and len(outcome.report.criteria_results) == 1


def test_the_instruction_of_the_next_step_part_tells_it_not_to_ask_for_commands_the_conditions_do_not_need():
    from commandpilot.parts.loader import load_part_by_name
    from commandpilot.parts.spec import PartPlaces

    instruction = load_part_by_name(PartPlaces(), "next_step").spec.instruction
    assert "要るものだけ" in instruction and "uptime" in instruction and "飾らずに" in instruction


def test_the_flow_profile_helper_still_builds_a_profile_for_other_tests():
    assert flow_profile().base_info == ("hostname", "uname -a")
