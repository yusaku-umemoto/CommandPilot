"""``flow run investigate`` の出力（REQ-77）：人向けの出力が 結論 → 確かめた項目（表）→ 未解明の点 → 推奨する次の対応 → 詳しい根拠 の順で、
--json は今の欄を残して新しい欄だけを足し（schema_version は "1" のまま）、logs investigate の出力は変わらない。

機器は偽の端末、LLM は偽の接続だけを使う。値はすべて架空（アドレスは 192.0.2.0/24）。
"""

from __future__ import annotations

import json

from tests.flows.investigate_support import Brain, plan
from tests.test_cli_flow_investigate import investigate, rigs  # noqa: F401  # 道具（fixture を含む）を使い回す


def intake_two(_prompt: str) -> dict:
    return {"purpose": "web01 の IP アドレスとディスクを調べる", "conditions": ["IP アドレスがわかっている", "原因がまとまっている"], "kind": "investigate"}


def report_two(_prompt: str) -> dict:
    return {
        "conclusion": "web01 の IP は 192.0.2.11 です。\n原因は分かっていません。",
        "fact_numbers": [1],
        "condition_results": [
            {"number": 1, "satisfied": True, "fact_numbers": [1], "value": "192.0.2.11/24"},
            {"number": 2, "satisfied": False, "fact_numbers": [], "value": ""},
        ],
        "unknowns": ["原因はこの調査では分からない"],
        "next_steps": ["ログを見る\n```\ntail -n 50 /var/log/syslog\n```"],
    }


def rig_two(rigs, tmp_path):  # noqa: ANN001, ANN201, F811
    brain = Brain(
        plans=[plan("ip -brief addr")], respond={"intake": intake_two, "report": report_two},
        facts={"ip -brief addr": [("eth0 の IP は 192.0.2.11/24", "eth0 UP 192.0.2.11/24")]},
    )
    return rigs(tmp_path, brain=brain)


def test_the_human_output_comes_in_the_order_conclusion_table_unknowns_next_steps_detail_then_the_sent_steps(rigs, tmp_path):  # noqa: F811
    rig = rig_two(rigs, tmp_path)
    code, out, err = rig.run(investigate())
    assert code == 0, err
    heads = ["【結論】", "【確かめた項目】", "【未解明の点】", "【推奨する次の対応】", "【詳しい根拠】", "【送った手】"]
    positions = [out.index(head) for head in heads]
    assert positions == sorted(positions)
    table = out.split("【確かめた項目】\n")[1].split("\n\n")[0].splitlines()
    assert table[0] == "| 項目 | 結果 | 分かった値 | 根拠 |" and len(table) == 4
    assert "達成" in table[2] and "192.0.2.11/24" in table[2] and "手順4" in table[2]  # 基本情報の3手の後の、4手目
    assert "未達成" in table[3] and table[3].rstrip().endswith("| － |")
    assert "ip -brief addr" not in "\n".join(table)  # 表にコマンドの全文を繰り返さない
    assert "- 4. ip -brief addr" in out  # 送った手の番号は、表の「手順4」と合う
    assert "tail -n 50 /var/log/syslog" in out.split("【推奨する次の対応】")[1].split("【詳しい根拠】")[0]
    assert "web01 の IP は 192.0.2.11 です。\n原因は分かっていません。" in out  # LLM の複数行の文は、改行を残す


def test_the_json_has_the_old_fields_and_the_new_ones_and_keeps_the_schema_version(rigs, tmp_path):  # noqa: F811
    rig = rig_two(rigs, tmp_path)
    code, out, err = rig.run(investigate("--json"))
    assert code == 0, err
    data = json.loads(out)
    assert data["schema_version"] == "1"
    result = data["result"]
    for name in ("conclusion", "evidence", "criteria_results", "unknowns", "next_steps", "task_id", "report_made_by", "stopped_by_limit", "warnings", "steps"):
        assert name in result  # 今の欄
    first, second = result["criteria_results"]
    assert {"id", "text", "satisfied"} <= set(first)  # 今の欄
    assert first == {**first, "satisfied": True, "status": "met", "value": "192.0.2.11/24", "fact_ids": ["F1"], "steps": [4]}
    assert (second["status"], second["value"], second["fact_ids"], second["steps"]) == ("not_met", "", [], [])
    assert result["evidence"][0]["steps"] == [4] and result["evidence"][0]["command"] == "ip -brief addr"
    assert "原因はこの調査では分からない" in result["unknowns"] and not [text for text in result["unknowns"] if text.startswith("「")]


def test_a_code_made_report_is_unverified_in_the_json(rigs, tmp_path):  # noqa: F811
    rig = rigs(tmp_path, brain=Brain(plans=[plan("ip -brief addr")], report_fail=True, respond={"intake": intake_two}))
    _code, out, _err = rig.run(investigate("--json"))
    result = json.loads(out)["result"]
    assert result["report_made_by"] == "code"
    assert [item["status"] for item in result["criteria_results"]] == ["unverified", "unverified"]


def test_the_record_read_back_gives_the_same_text_as_the_cli_output(rigs, tmp_path):  # noqa: F811
    from commandpilot.flows.report_layout import build_layout, layout_text
    from commandpilot.flows.report_record import report_from_events

    rig = rig_two(rigs, tmp_path)
    code, out, err = rig.run(investigate())
    assert code == 0, err
    again = report_from_events(rig.task_rows(), "T")
    assert again is not None
    text = layout_text(build_layout(again))
    assert text in out  # CLI の出力の報告の部分と、作業記録から読み直した報告が、同じ文字
