"""会話の読み直し（REQ-86。ADR-0042 決定1。flows/conversation.py）：作業記録だけから、機器ごとの会話の一覧と1つの会話の中身を作り直せる。

再起動のまねは、状態を持ち越さずに同じフォルダを読み直すこと（この部品は状態を別に保存しない）。値はすべて架空。
- 一覧：新しい順・機器ごと・10件まで。会話の id の無い古い記録は、その作業の ID を会話の id にした1件の会話になる
- 中身：依頼・答えの数行（3行まで）・終わり方・詳しいレポートを開けるか。記録から報告を読み直せる
- 終わっていない作業の会話：終わっていない作業の ID と、送れたか不明の数が出る。続けての質問は、まず記録を閉じて、新しい作業として始める（続きからは動かさない）
"""

from __future__ import annotations

from commandpilot.flows import conversation as conv
from commandpilot.flows.report_record import read_report
from commandpilot.tasks import unfinished
from commandpilot.tasks.record import TaskRecord
from tests.flows.test_investigate_conversation_req86 import synthetic_task

CONV = "C20261130-100000-cc33"


def task(data_dir, task_id, *, ask="依頼", device="core1", conversation_id=CONV, previous="", turn=1, finished=True, facts=(), report=True,
         exit_code=0, stop_reason="sufficient", extra=()):
    record = TaskRecord(data_dir, task_id)
    first = {"ask": ask, "device": device, "profile_id": "p"}
    if conversation_id:
        first.update(conversation_id=conversation_id, turn=turn)
    if previous:
        first["previous_task_id"] = previous
    record.append("request_received", first)
    record.append(conv.EVENT_INTAKE, {"purpose": "目的です", "conditions": [{"id": "C1", "text": "条件1"}, {"id": "C2", "text": "条件2"}], "kind": "investigate"})
    for number, (statement, command) in enumerate(facts, start=1):
        record.append("memo_added", {"fact_id": f"F{number}", "statement": statement, "source": {"command": command}, "counted": True})
        record.append("command_sent", {"command": command})
    for kind, fields in extra:
        record.append(kind, fields)
    if report:
        record.append("report_issued", {
            "made_by": "llm", "conclusion": "ディスクの空きは 15G です。使用率は 25% でした。余裕があります。", "fact_ids": ["F1"],
            "criteria_results": [{"id": "C1", "satisfied": True, "text": "条件1", "fact_ids": ["F1"], "steps": [], "value": ""},
                                 {"id": "C2", "satisfied": False, "text": "条件2", "fact_ids": [], "steps": [], "value": ""}],
            "unknowns": ["原因は不明"], "next_steps": ["ログを確認する"],
            "evidence": [{"fact_id": "F1", "command": "df -h", "statement": "空きは 15G", "steps": []}],
            "hops": [{"source": "core1", "dest": "core9", "route": "in_session"}],
        })
    if finished:
        record.append("task_finished", {"exit_code": exit_code, "stop_reason": stop_reason, "calls": 2, "rounds": 1, "waited_seconds": 0})
    return record


def test_the_list_is_built_from_the_records_newest_first_per_device(tmp_path):
    task(tmp_path, "T20261130-100000-aa01", ask="1つ目の会話の最初", conversation_id="C20261130-100000-0001", facts=[("空き 15G", "df -h")])
    task(tmp_path, "T20261130-100100-aa02", ask="1つ目の会話の続き", conversation_id="C20261130-100000-0001", previous="T20261130-100000-aa01", turn=2)
    task(tmp_path, "T20261130-100200-aa03", ask="別の会話", conversation_id="C20261130-100200-0002")
    task(tmp_path, "T20261130-100300-aa04", ask="別の機器の会話", conversation_id="C20261130-100300-0003", device="core2")
    items = conv.list_conversations(tmp_path, "core1")
    assert [item.conversation_id for item in items] == ["C20261130-100200-0002", "C20261130-100000-0001"]  # 新しい順・別の機器は出ない
    older = items[1]
    assert older.task_ids == ("T20261130-100000-aa01", "T20261130-100100-aa02") and older.title == "1つ目の会話の最初"
    assert older.unfinished_task_id == "" and older.unknown_count == 0
    assert [item.conversation_id for item in conv.list_conversations(tmp_path, "core2")] == ["C20261130-100300-0003"]


def test_the_list_stops_at_ten(tmp_path):
    for number in range(12):
        task(tmp_path, f"T20261130-1000{number:02d}-aa{number:02d}", conversation_id=f"C20261130-100000-{number:04d}")
    items = conv.list_conversations(tmp_path, "core1")
    assert len(items) == conv.LIST_LIMIT == 10
    assert items[0].task_ids == ("T20261130-100011-aa11",)  # 新しいほうから10件


def test_a_conversation_is_read_back_with_answer_lines_and_a_report(tmp_path):
    task(tmp_path, "T20261130-100000-aa01", ask="ディスクの空きは？", facts=[("空き 15G", "df -h")])
    task(tmp_path, "T20261130-100100-aa02", ask="メモリは？", previous="T20261130-100000-aa01", turn=2, report=False, exit_code=130, stop_reason="interrupted")
    view = conv.read_conversation(tmp_path, CONV)
    assert view is not None and view.device == "core1" and [turn.ask for turn in view.turns] == ["ディスクの空きは？", "メモリは？"]
    first, second = view.turns
    assert first.has_report and first.end_kind == "completed"
    # 決定者 2026-12-08：結論は全文・わかったこと・まだ分からないこと・次にできることも出す
    assert first.answer_lines[0] == "ディスクの空きは 15G です。使用率は 25% でした。余裕があります。"
    assert first.answer_lines[1:5] == ("わかったこと：", "・空きは 15G", "まだ分からないこと：", "・原因は不明")
    assert first.answer_lines[5] == "次にできること："
    assert first.answer_lines[-2] == "調べたこと：コマンド 1 個（core1・core9）・事実 1 件"
    assert first.answer_lines[-1] == "完了条件：一部達成（1/2）"
    assert not second.has_report and second.end_kind == "interrupted"
    assert second.answer_lines == (conv.END_TEXTS["interrupted"], conv.NO_REASON_TEXT)  # 報告が無い終わり方は、終わり方の文と理由の2行
    report = read_report(TaskRecord(tmp_path, "T20261130-100000-aa01"))  # 詳しいレポートは、記録から読み直せる
    assert report is not None and report.conclusion.startswith("ディスクの空きは 15G") and report.unknowns == ("原因は不明",)
    assert view.unfinished_task_id == "" and view.last_task_id == "T20261130-100100-aa02"
    assert conv.read_conversation(tmp_path, "C00000000-000000-zzzz") is None


def test_answer_lines_add_the_stop_reason_when_the_work_did_not_complete():
    class Item:
        satisfied = True

    class Report:
        conclusion = "あ" * 300
        criteria_results = (Item(),)
        made_by = "llm"

    lines = conv.answer_lines(Report(), end_kind="limit", end_text=conv.END_TEXTS["limit"], reason="呼び出しの上限", commands=3, devices=("core1",), facts=2)
    assert len(lines) == 3 and len(lines[0]) == 300 and not lines[0].endswith("…")  # 結論は全文（1200 文字まで）
    assert lines[2] == "完了条件：達成（1/1）。止めた理由：呼び出しの上限"


def test_a_record_without_a_conversation_id_is_a_conversation_of_its_own(tmp_path):
    task(tmp_path, "T20261101-090000-old1", ask="古い依頼", conversation_id="")
    items = conv.list_conversations(tmp_path, "core1")
    assert [item.conversation_id for item in items] == ["T20261101-090000-old1"] and items[0].task_ids == ("T20261101-090000-old1",)
    handoff = conv.build_handoff(tmp_path, "T20261101-090000-old1")
    assert handoff.conversation_id == "T20261101-090000-old1" and handoff.turn == 2
    # その会話で続けて質問した作業は、同じ会話に入る
    task(tmp_path, "T20261130-100000-new1", ask="続き", conversation_id="T20261101-090000-old1", previous="T20261101-090000-old1", turn=2)
    view = conv.read_conversation(tmp_path, "T20261101-090000-old1")
    assert view is not None and [turn.ask for turn in view.turns] == ["古い依頼", "続き"]


def test_log_investigations_and_other_programs_are_not_conversations(tmp_path):
    record = TaskRecord(tmp_path, "T20261130-100000-aa01")
    record.append("request_received", {"ask": "ログを調べる", "device": "core1", "files": ["a.log"]})
    record = TaskRecord(tmp_path, "T20261130-100100-aa02")
    record.append("request_received", {"ask": "他のソフトから", "device": "core1", "caller": "partspilot"})
    assert conv.list_conversations(tmp_path, "core1") == []


def test_an_unfinished_conversation_shows_it_and_a_follow_up_closes_the_record_first(tmp_path):
    task(tmp_path, "T20261130-100000-aa01", facts=[("空き 15G", "df -h")], finished=False, report=False,
         extra=[("command_sending", {"device": "core1", "commands": ["systemctl restart nginx"]})])
    item = conv.list_conversations(tmp_path, "core1")[0]
    assert item.unfinished_task_id == "T20261130-100000-aa01" and item.unknown_count == 1
    view = conv.read_conversation(tmp_path, CONV)
    assert view is not None and view.unfinished_task_id == "T20261130-100000-aa01" and view.unknown_count == 1
    assert view.turns[0].end_kind == conv.END_UNFINISHED and view.turns[0].end_text == conv.END_TEXTS[conv.END_UNFINISHED]
    # 続けて質問するときは、先にその作業の記録を閉じる（続きからは動かさない）。引き継ぎは、閉じた後の記録からも作れる
    unfinished.close_task(tmp_path, "T20261130-100000-aa01", choice=unfinished.CHOICE_NEW_REQUEST)
    rows = TaskRecord(tmp_path, "T20261130-100000-aa01").read()
    assert rows[-1]["type"] == "task_closed" and rows[-1]["choice"] == "new_request"
    after = conv.list_conversations(tmp_path, "core1")[0]
    assert after.unfinished_task_id == "" and conv.read_conversation(tmp_path, CONV).turns[0].end_kind == conv.END_CLOSED  # type: ignore[union-attr]
    handoff = conv.build_handoff(tmp_path, "T20261130-100000-aa01", device="core1")
    assert handoff.unknown_commands == ("systemctl restart nginx",) and any("送れたか不明" in note for note in handoff.notes)


def test_reading_does_not_write_anything(tmp_path):
    synthetic_task(tmp_path, "T20261130-100000-aa01", [("事実", "df -h")])
    before = TaskRecord(tmp_path, "T20261130-100000-aa01").path.read_bytes()
    conv.list_conversations(tmp_path, "core1")
    conv.read_conversation(tmp_path, CONV)
    conv.build_handoff(tmp_path, "T20261130-100000-aa01")
    assert TaskRecord(tmp_path, "T20261130-100000-aa01").path.read_bytes() == before
    assert sorted(path.name for path in (tmp_path / "tasks").iterdir() if path.suffix == ".jsonl") == ["T20261130-100000-aa01.jsonl"]


def test_a_dot_inside_an_address_is_not_the_end_of_a_sentence_and_the_whole_conclusion_is_shown():
    from types import SimpleNamespace
    report = SimpleNamespace(conclusion="Ubuntu002 は今インターネットに接続できています。既定経路が 192.0.2.1 で、8.8.8.8 への ping が通りました。名前の解決もできました。",
                             evidence=(), unknowns=(), next_steps=(), criteria_results=())
    assert conv._first_sentences(report.conclusion) == "Ubuntu002 は今インターネットに接続できています。既定経路が 192.0.2.1 で、8.8.8.8 への ping が通りました。"
    lines = conv.answer_lines(report, end_kind="completed", end_text="", commands=1, devices=("Ubuntu002",), facts=1)
    assert lines[0] == report.conclusion
