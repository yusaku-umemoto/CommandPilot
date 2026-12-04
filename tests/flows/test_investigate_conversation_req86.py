"""会話（REQ-86。ADR-0042 決定1。flows/conversation.py と flows/investigate.py）：続けての質問が、前の作業の事実を引き継いで調べる。

偽の端末（機器）＋偽の LLM だけを使う。値はすべて架空。
- 前の事実が「［前の依頼］」の印つきで調査メモに入り、次の一手と報告の入力に届く。LLM の生の履歴（前の結論・前の出力）は届かない
- 引き継ぎの上限（4,000文字・40件）：報告の根拠を先に残し、古いものから捨て、注記が1件だけ入る
- プロファイルを許していないフォルダの事実は引き継がない
- 送れたか不明のコマンドは注記で渡り、送り直さない
- 作業記録に、会話の id・前の作業の ID・引き継いだ行がある
- 引き継ぎ（と会話の id）を渡さなければ、今までと同じ記録と動きになる
"""

from __future__ import annotations

import pytest

from commandpilot.flows import conversation as conv
from commandpilot.flows import investigate as flow
from commandpilot.flows import progress as pg
from commandpilot.tasks.record import TaskRecord
from tests.flows.investigate_support import Brain, make_flow_world, plan, sent_commands, sufficient

BASE = {"hostname": {"output": "web01\r\n"}, "uname -a": {"output": "Linux web01 6.1.0 x86_64\r\n"}}
FIRST_ID = "T20261130-100000-aa11"
SECOND_ID = "T20261130-100100-bb22"
FIRST_ASK = "web01 のディスクの空きを調べてください"
SECOND_ASK = "さっきの機器のメモリも教えてください"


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


def first_turn(w, *, conversation_id: str = "C20261130-100000-cc33"):
    w.brain.plans[:] = [plan("df -h"), sufficient(1, 2)]
    w.task = w.next_task(FIRST_ID)
    return w.run(FIRST_ASK, request_more={"conversation_id": conversation_id})


def second_turn(w, handoff, *, plans=None):
    w.brain.plans[:] = plans if plans is not None else [plan("free -m"), sufficient(1, 2)]
    w.task = w.next_task(SECOND_ID)
    first = len(w.brain.calls)
    outcome = w.run(SECOND_ASK, request_more={"conversation": handoff}, task=w.task)
    return outcome, w.brain.calls[first:]


def handoff_of(w, **kw):
    return conv.build_handoff(w.root / "data", FIRST_ID, device="core1", **kw)


def test_the_first_request_leaves_the_conversation_id_and_what_a_follow_up_needs(worlds):
    w = worlds(brain=Brain(), scripts=scripts(**{"df -h": {"output": "/dev/sda1 20G 5G 15G 25% /\r\n"}}))
    outcome = first_turn(w)
    assert outcome.exit_code == 0
    request = w.of("request_received")[0]
    assert request["conversation_id"] == "C20261130-100000-cc33" and request["turn"] == 1
    assert "previous_task_id" not in request
    intake = w.of(conv.EVENT_INTAKE)[0]
    assert intake["purpose"] and [item["id"] for item in intake["conditions"]] == ["C1", "C2"]
    base = w.of(conv.EVENT_BASE_INFO)[0]
    assert [item["key"] for item in base["items"]] == ["hostname", "uname -a"]
    assert "Linux web01" in base["items"][1]["text"]


def test_a_follow_up_gets_the_previous_facts_marked_and_no_raw_history(worlds):
    w = worlds(brain=Brain(), scripts=scripts(**{"df -h": {"output": "/dev/sda1 20G 5G 15G 25% /\r\n"}, "free -m": {"output": "Mem: 3900 1200 2700\r\n"}}))
    first_turn(w)
    handoff = handoff_of(w)
    assert handoff.conversation_id == "C20261130-100000-cc33" and handoff.previous_task_id == FIRST_ID and handoff.turn == 2
    assert [fact.command for fact in handoff.facts] == [f"{conv.MARK_PREVIOUS} df -h"]
    outcome, calls = second_turn(w, handoff)
    assert outcome.exit_code == 0
    parts = {name: sources for name, sources in calls}
    # 依頼の整理には、前の依頼の要点（依頼の文・満たしたか）が「前の依頼」の区切りで届く
    intake = parts["intake"]
    assert FIRST_ASK in intake["前の依頼"] and "C1" in intake["前の依頼"]
    # 次の一手と報告の調査メモには、前の事実が印つきで入る
    next_step = [sources for name, sources in calls if name == "next_step"][0]
    assert conv.MARK_PREVIOUS in next_step["調査メモ"] and "df -h" in next_step["調査メモ"]
    assert conv.MARK_PREVIOUS in parts["report"]["調査メモ"]
    # LLM の生の履歴（前の結論・前の機器の出力）は、どの部品にも届かない
    everything = "\n".join(value for _name, sources in calls for value in sources.values())
    assert "app が止まっていて" not in everything
    assert "/dev/sda1 20G 5G 15G" not in everything.replace("df -h の出力を確認した", "")
    # 基本情報は打ち直さない。新しく調べたコマンドだけを送る
    sent = sent_commands(w.device)
    assert sent.count("hostname") == 1 and sent.count("df -h") == 1 and sent.count("free -m") == 1
    # 引き継いだ事実は、新しい事実には数えない
    inherited = [row for row in w.of("memo_added") if row["source"]["command"].startswith(conv.MARK_PREVIOUS)]
    assert inherited and all(row["counted"] is False for row in inherited)


def test_the_follow_up_leaves_conversation_records(worlds):
    w = worlds(brain=Brain(), scripts=scripts(**{"df -h": {"output": "x\r\n"}, "free -m": {"output": "y\r\n"}}))
    first_turn(w)
    second_turn(w, handoff_of(w))
    rows = TaskRecord(w.root / "data", SECOND_ID).read()
    request = next(row for row in rows if row["type"] == "request_received")
    assert request["conversation_id"] == "C20261130-100000-cc33" and request["previous_task_id"] == FIRST_ID and request["turn"] == 2
    received = next(row for row in rows if row["type"] == conv.EVENT_HANDOFF)
    assert received["previous_task_id"] == FIRST_ID and received["facts"] == 1 and received["omitted"] == 0 and received["excluded"] == 0
    assert received["devices"] == ["core1"] and received["condition_ids"] == ["C1", "C2"]
    assert any(row["type"] == conv.EVENT_BASE_INHERITED for row in rows)
    assert not any(row["type"] == "device_info_collected" for row in rows)  # 基本情報のコマンドは打ち直さない
    kinds = [row["type"] for row in rows]
    assert kinds.index(conv.EVENT_HANDOFF) < kinds.index("memo_added")  # 引き継いだ行の後に、事実の行
    assert any(isinstance(item, pg.NoticeProgress) and item.kind == pg.NOTICE_CONVERSATION for item in w.progress.items)


def test_a_different_device_does_not_reuse_base_info(worlds):
    w = worlds(brain=Brain(), scripts=scripts(**{"df -h": {"output": "x\r\n"}, "free -m": {"output": "y\r\n"}}))
    first_turn(w)
    handoff = conv.build_handoff(w.root / "data", FIRST_ID, device="core2")  # 続けての質問の機器が、前と違う
    assert handoff.base_info == ()


def test_without_a_handoff_the_records_are_the_same_as_before(worlds):
    plain = worlds(brain=Brain(), scripts=scripts(**{"df -h": {"output": "x\r\n"}}))
    plain.brain.plans[:] = [plan("df -h"), sufficient(1, 2)]
    plain.run(FIRST_ASK)
    request = plain.of("request_received")[0]
    assert "conversation_id" not in request and "turn" not in request and "previous_task_id" not in request
    kinds = plain.kinds()
    assert conv.EVENT_INTAKE not in kinds and conv.EVENT_BASE_INFO not in kinds and conv.EVENT_HANDOFF not in kinds
    assert not any(isinstance(item, pg.NoticeProgress) for item in plain.progress.items)


# --- 引き継ぎの上限・送り先の決まり・送れたか不明 ---


def synthetic_task(data_dir, task_id, facts, *, cited=(), commands=None, device="core1", extra_rows=()):
    """作業記録を直接作る（引き継ぎの上限の試験用。事実は (statement, command) の並び）。"""
    task = TaskRecord(data_dir, task_id)
    task.append("request_received", {"ask": "前の依頼", "device": device, "profile_id": "p", "conversation_id": "C20261130-100000-cc33", "turn": 1})
    for number, (statement, command) in enumerate(facts, start=1):
        task.append("memo_added", {"fact_id": f"F{number}", "statement": statement, "source": {"command": command}, "counted": True})
    task.append("report_issued", {
        "made_by": "llm", "conclusion": "結論です。", "fact_ids": list(cited), "criteria_results": [], "unknowns": [], "next_steps": [],
        "evidence": [{"fact_id": item, "command": "c", "statement": "s", "steps": []} for item in cited],
    })
    for row_kind, fields in extra_rows:
        task.append(row_kind, fields)
    task.append("task_finished", {"exit_code": 0, "stop_reason": "sufficient", "calls": 1, "rounds": 1, "waited_seconds": 0})
    return task


def test_over_the_limit_the_cited_facts_stay_and_old_ones_go_with_one_note(tmp_path):
    facts = [(f"事実{number:02d}：" + "あ" * 150, f"cmd{number:02d}") for number in range(1, 61)]  # 60件・約 10,000 文字
    synthetic_task(tmp_path, FIRST_ID, facts, cited=("F2", "F3"))
    handoff = conv.build_handoff(tmp_path, FIRST_ID)
    assert len(handoff.facts) <= conv.MAX_FACTS
    assert sum(len(f.statement) + len(f.command) for f in handoff.facts) <= conv.MAX_FACT_CHARS
    statements = [f.statement for f in handoff.facts]
    assert any(s.startswith("事実02") for s in statements) and any(s.startswith("事実03") for s in statements)  # 根拠にした事実は残る
    assert any(s.startswith("事実60") for s in statements)  # 残りは新しい順
    assert not any(s.startswith("事実01") for s in statements)  # 古いものから捨てる
    assert handoff.omitted == 60 - len(handoff.facts)
    old_notes = [note for note in handoff.notes if "古い" in note]
    assert len(old_notes) == 1 and f"{handoff.omitted} 件" in old_notes[0]
    assert [f.statement for f in handoff.facts] == sorted(statements)  # 元の並び（古い順）のまま


def test_an_inherited_fact_is_not_marked_twice(tmp_path):
    synthetic_task(tmp_path, FIRST_ID, [("前の前の事実", f"{conv.MARK_PREVIOUS} df -h"), ("今の事実", "free -m")])
    handoff = conv.build_handoff(tmp_path, FIRST_ID)
    assert [f.command for f in handoff.facts] == [f"{conv.MARK_PREVIOUS} df -h", f"{conv.MARK_PREVIOUS} free -m"]


def test_facts_from_a_folder_that_does_not_allow_the_profile_are_not_inherited(tmp_path):
    facts = [("core1 の事実", "df -h"), ("core2 の事実", "[core2] show version"), ("印つきの core2 の事実", f"{conv.MARK_PREVIOUS} [core2] show clock")]
    synthetic_task(tmp_path, FIRST_ID, facts)
    handoff = conv.build_handoff(tmp_path, FIRST_ID, allowed_for_profile=lambda name: name == "core1")
    assert [f.statement for f in handoff.facts] == ["core1 の事実"]
    assert handoff.excluded == 2
    assert any("2 件" in note and "引き継いでいません" in note for note in handoff.notes)
    everything = conv.build_handoff(tmp_path, FIRST_ID)
    assert len(everything.facts) == 3 and everything.excluded == 0
    # 判定が例外になるときは、引き継がない（安全側）
    def broken(_name: str) -> bool:
        raise RuntimeError("読めない")
    assert conv.build_handoff(tmp_path, FIRST_ID, allowed_for_profile=broken).facts == ()


def test_an_unknown_delivery_command_is_passed_as_a_note_and_never_resent(worlds, tmp_path):
    w = worlds(brain=Brain(), scripts=scripts(**{"free -m": {"output": "y\r\n"}}))
    # 前の作業は、「送ります」を書いたのに「送った」が無いまま終わっている（送れたか不明）
    synthetic_task(
        w.root / "data", FIRST_ID, [("核の事実", "df -h")],
        extra_rows=[("command_sending", {"device": "core1", "commands": ["systemctl restart nginx"]})],
    )
    handoff = conv.build_handoff(w.root / "data", FIRST_ID, device="core1")
    assert handoff.unknown_commands == ("systemctl restart nginx",)
    note = next(note for note in handoff.notes if "送れたか不明" in note)
    assert "systemctl restart nginx" in note and "送り直していません" in note
    outcome, calls = second_turn(w, handoff)
    assert outcome.exit_code in (0, 4)
    memo = [sources for name, sources in calls if name == "next_step"][0]["調査メモ"]
    assert "送れたか不明" in memo
    assert "systemctl restart nginx" not in sent_commands(w.device)  # 自動で送り直さない
    # 注記は事実として入るが、報告の根拠には選べない（注記の事実）
    assert not any("systemctl restart nginx" in item.statement for item in (outcome.report.evidence if outcome.report else ()))


def test_a_follow_up_in_a_follow_up_only_carries_the_last_memo(tmp_path):
    """3つ目の依頼が引き継ぐのは直前の作業のメモだけ（その中に、前の前から引き継いだ事実が印つきで入っている）。長さは伸び続けない。"""
    synthetic_task(tmp_path, FIRST_ID, [("1つ目の事実", "df -h")])
    second = TaskRecord(tmp_path, SECOND_ID)
    second.append("request_received", {
        "ask": "2つ目", "device": "core1", "profile_id": "p", "conversation_id": "C20261130-100000-cc33", "previous_task_id": FIRST_ID, "turn": 2,
    })
    second.append("memo_added", {"fact_id": "F1", "statement": "1つ目の事実", "source": {"command": f"{conv.MARK_PREVIOUS} df -h"}, "counted": False})
    second.append("memo_added", {"fact_id": "F2", "statement": "2つ目の事実", "source": {"command": "free -m"}, "counted": True})
    second.append("task_finished", {"exit_code": 0, "stop_reason": "sufficient", "calls": 1, "rounds": 1, "waited_seconds": 0})
    handoff = conv.build_handoff(tmp_path, SECOND_ID)
    assert handoff.turn == 3 and handoff.previous_task_id == SECOND_ID and handoff.conversation_id == "C20261130-100000-cc33"
    assert [(f.statement, f.command) for f in handoff.facts] == [
        ("1つ目の事実", f"{conv.MARK_PREVIOUS} df -h"), ("2つ目の事実", f"{conv.MARK_PREVIOUS} free -m"),
    ]
