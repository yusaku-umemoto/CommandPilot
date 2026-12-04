"""AI の欄の会話と人の番（REQ-86。ADR-0042 決定1・4。gui/ai_pane.py）：

- ［手動で操作］→ 人の番で待つ（作業は終わらない）→ 人がコマンドを打つ → ［AI に戻す］で同じ作業が続き、人が打ったコマンドと結果が伏せ字つきで事実に入る
- 戻せない（入力途中の文字がある・人の番でない）・時計を進めても上限の問いは出ない・タブを閉じる／中止で終える
- 答えの後に続けて質問すると、同じ会話の id で新しい作業になり、前の事実が引き継がれる。［新しい会話］・機器が変わったとき
- 再起動のまね（同じフォルダで AI の欄の束を作り直す）：前の会話の一覧・開く・詳しいレポート・終わっていない作業は先に「記録を閉じた」を書く

偽の端末（機器）＋偽の LLM だけを使う。端末ログは、本物の書き手の代わりに、2つのファイルを実際に書く小さな偽物を使う（本物の書き手での読み取りは tests/flows/test_human_turn_req86.py）。値はすべて架空。
"""

from __future__ import annotations

import json
import time
from datetime import datetime
from pathlib import Path

import pytest

from commandpilot.gui import ai_pane
from commandpilot.gui.ai_pane import AiPanes
from commandpilot.settings.paths import audit_log_path
from commandpilot.tasks.record import TaskRecord
from commandpilot.terminal.logs import records
from commandpilot.terminal.logs.logger import LogFilesInfo
from tests.flows.investigate_support import PROMPT, Brain, plan, sufficient
from tests.gui.ai_support import make_ai_rig
from tests.terminal.fakes import wait_until

SECRET = "abcd1234efgh5678"


class StubLog:
    """端末ログの書き手の代わり：生ログと操作記録の2つのファイルを実際に書く（``files_info`` で場所・大きさ・状態を返す）。"""

    def __init__(self, folder: Path) -> None:
        folder.mkdir(parents=True, exist_ok=True)
        self.raw_path = folder / "log-core1.raw.log"
        self.events_path = folder / "log-core1.events.jsonl"
        self.raw_path.write_bytes(b"")
        self.events_path.write_bytes(b"")
        self.state = "recording"
        self.received_chars = 0

    def files_info(self, wait_seconds: float = 2.0) -> LogFilesInfo:
        return LogFilesInfo(self.raw_path, self.events_path, self.raw_path.stat().st_size, self.events_path.stat().st_size, self.state, self.received_chars)

    def human_types(self, command: str, output: str) -> None:
        """人がコマンドを打って、機器が答えた（打った文字は操作記録に、画面の流れは生ログに足される）。"""
        record = records.send(datetime.now().astimezone(), records.BY_HUMAN, command + "\r")
        with self.events_path.open("ab") as events:
            events.write(records.dump(record))
        with self.raw_path.open("ab") as raw:
            raw.write(f"{PROMPT}{command}\r\n{output}\r\n{PROMPT}\r\n".encode())


class Clock:
    """本物の時刻に、人の番の間に進めた分を足す時計（本物も進むので、待ちの処理は止まらない）。"""

    def __init__(self) -> None:
        self.offset = 0.0

    def __call__(self) -> float:
        return time.time() + self.offset


@pytest.fixture
def rigs(tmp_path):
    made = []

    def make(**kw):
        rig = make_ai_rig(tmp_path / f"r{len(made)}", **kw)
        made.append(rig)
        return rig

    yield make
    for rig in made:
        rig.close()


def new_device(rig, scripts=None, *, with_log: bool = True):
    device, target = rig.new_device(scripts or {})
    log = None
    if with_log:
        log = StubLog(rig.root / "logs")
        device.log = log
    return device, target, log


def task_rows(rig, task_id: str | None = None) -> list[dict]:
    """作業記録の行。task_id が無ければ、記録が1つだけのときのその記録（作業の ID は秒までの時刻なので、並びではなく ID で選ぶ）。"""
    if task_id is None:
        (file,) = rig.task_files()
    else:
        file = rig.locations.data_dir / "tasks" / f"{task_id}.jsonl"
    return [json.loads(line) for line in file.read_text("utf-8").splitlines()]


def sent(device) -> list[str]:
    from tests.flows.investigate_support import sent_commands

    return sent_commands(device)


def go_to_human_turn(rig, target) -> dict:
    """依頼を始め、最初の調査コマンドを送っている途中で［手動で操作］を押す（結果を受け取ってから人の番になる）。"""
    device = target.opened
    behavior = device.behaviors["ls /var/log"]
    original = behavior.output
    from tests.safety.gate.fake_device import signal

    def in_flight(dev, line, marker):  # noqa: ANN001
        rig.panes.manual(1)
        dev.say(line + "\r\n" + original + signal(marker, 0) + dev.prompt)

    behavior.handler = in_flight
    assert rig.panes.start(target, "web01 の nginx が 502 を返す原因を調べてください")["ok"]
    return rig.events.wait("ai_human_turn")[0]


# ---- 人の番 ----


def test_the_human_types_then_ai_returns_and_the_same_task_continues_with_the_masked_facts(rigs):
    rig = rigs(brain=Brain(plans=[plan("ls /var/log"), sufficient()]))
    device, target, log = new_device(rig, {"ls /var/log": {"output": "nginx\r\n"}})
    start = go_to_human_turn(rig, target)
    pane = rig.panes.pane(1)
    task_id = pane.task_id
    assert start["phase"] == "start" and start["task_id"] == task_id
    assert pane.running is True and pane.human_waiting is True and rig.events.of("ai_finished") == []
    log.human_types("hostname -f", "web01.example.test")
    log.human_types(f"export API_TOKEN={SECRET}", "")
    assert rig.panes.resume(1) == {"ok": True}
    end = rig.events.wait("ai_human_turn", count=2)[1]
    assert end["phase"] == "end" and end["handed"] == 2 and end["skipped"] == 0
    finished = rig.events.wait("ai_finished")[0]
    assert finished["outcome"]["exit_code"] == 0 and finished["outcome"]["task_id"] == task_id and pane.task_id == task_id  # 同じ作業のまま
    assert len(rig.task_files()) == 1
    rows = task_rows(rig)
    types = [row["type"] for row in rows]
    assert types.count("request_received") == 1 and types.count("task_finished") == 1
    assert types.index("human_turn_started") < types.index("human_turn_ended") < types.index("task_finished")
    facts = [row for row in rows if row["type"] == "memo_added" and "人が打った" in row.get("source", {}).get("command", "")]
    assert any("web01.example.test" in row["statement"] for row in facts)  # 人が打ったコマンドと結果が事実に入る（印つき）
    whole = json.dumps(rows, ensure_ascii=False) + json.dumps(rig.brain.calls, ensure_ascii=False, default=str)
    assert SECRET not in whole  # 作業記録にも LLM へ渡した文にも、伏せ字の前の値は無い
    assert "web01.example.test" in json.dumps(rig.brain.calls, ensure_ascii=False, default=str)  # 結果は、次の一手の部品に届いている
    assert pane.human_waiting is False and pane.manual_requested is False
    assert "ls /var/log" in sent(device)
    assert not any(command.startswith("hostname -f") for command in sent(device))  # 人が打ったコマンドを AI は送り直さない


def test_it_cannot_return_while_there_is_unsent_typing_and_it_stays_in_the_human_turn(rigs):
    rig = rigs(brain=Brain(plans=[plan("ls /var/log"), sufficient()]))
    device, target, log = new_device(rig, {"ls /var/log": {"output": "nginx\r\n"}})
    go_to_human_turn(rig, target)
    device.session.send_keys("ab")  # Enter を押していない入力途中の文字
    assert wait_until(lambda: device.session.has_unsent_typing, 5)
    refused = rig.panes.resume(1)
    assert refused["ok"] is False and refused["code"] == ai_pane.CODE_SCREEN and "AI に戻せません" in refused["message"]
    assert "直してから" in refused["message"]
    pane = rig.panes.pane(1)
    assert pane.human_waiting is True and rig.events.of("ai_finished") == []  # 人の番のまま
    assert rig.panes.stop(1) == {"ok": True}
    assert rig.events.wait("ai_finished")[0]["outcome"]["end_kind"] == "interrupted"


def test_resume_is_refused_when_it_is_not_the_human_turn(rigs):
    rig = rigs(brain=Brain(plans=[sufficient()]))
    device, target, _log = new_device(rig)
    assert rig.panes.resume(1)["code"] == ai_pane.CODE_NOT_HUMAN_TURN  # 欄が無い
    assert rig.panes.start(target, "調べてください")["ok"]
    rig.events.wait("ai_finished")
    assert rig.panes.resume(1)["code"] == ai_pane.CODE_NOT_HUMAN_TURN  # 終わっている


def test_two_hours_in_the_human_turn_do_not_raise_a_limit_question(rigs):
    rig = rigs(brain=Brain(plans=[plan("ls /var/log"), sufficient()]))
    clock = Clock()
    rig.hooks.clock = clock
    device, target, log = new_device(rig, {"ls /var/log": {"output": "nginx\r\n"}})
    go_to_human_turn(rig, target)
    clock.offset += 2 * 3600  # 人が2時間操作した
    assert rig.panes.resume(1) == {"ok": True}
    finished = rig.events.wait("ai_finished")[0]
    assert finished["outcome"]["exit_code"] == 0 and finished["outcome"]["end_kind"] == "completed"
    assert rig.events.of("ai_ask") == []  # 時間の上限の問い（続けるか）は出ない
    ended = [row for row in task_rows(rig) if row["type"] == "human_turn_ended"][0]
    assert ended["seconds"] >= 2 * 3600 - 5  # 人の番の時間は別に記録される
    assert [row for row in task_rows(rig) if row["type"] == "task_finished"][0].get("human_seconds", 0) >= 2 * 3600 - 5


@pytest.mark.parametrize("how", ["close", "stop"])
def test_closing_the_tab_or_stopping_in_the_human_turn_ends_the_work(rigs, how):
    rig = rigs(brain=Brain(plans=[plan("ls /var/log"), sufficient()]))
    device, target, _log = new_device(rig, {"ls /var/log": {"output": "nginx\r\n"}})
    go_to_human_turn(rig, target)
    if how == "close":
        rig.panes.forget(1)
    else:
        assert rig.panes.stop(1) == {"ok": True}
    finished = rig.events.wait("ai_finished")[0]
    assert finished["outcome"]["exit_code"] == 130 and finished["outcome"]["end_kind"] == "interrupted"
    types = [row["type"] for row in task_rows(rig)]
    assert "human_turn_started" in types and "human_turn_aborted" in types and "human_turn_ended" not in types  # 「人の番のまま終えた」


def test_without_a_terminal_log_nothing_the_human_typed_is_given_and_the_notice_says_so(rigs):
    rig = rigs(brain=Brain(plans=[plan("ls /var/log"), sufficient()]))
    device, target, _log = new_device(rig, {"ls /var/log": {"output": "nginx\r\n"}}, with_log=False)
    go_to_human_turn(rig, target)
    assert rig.panes.resume(1) == {"ok": True}
    rig.events.wait("ai_finished")
    notices = [event["text"] for event in rig.events.of("ai_notice")]
    assert any("端末ログが無いため" in text for text in notices)  # 人がログを止めた意図を守る：何も渡さない


# ---- 会話 ----


def test_a_follow_up_question_is_a_new_task_in_the_same_conversation_with_the_previous_facts(rigs):
    rig = rigs(brain=Brain(plans=[plan("ls /var/log"), sufficient(), sufficient()]))
    device, target, _log = new_device(rig, {"ls /var/log": {"output": "nginx\r\n"}})
    first = rig.panes.start(target, "1つ目：ログを調べて")
    rig.events.wait("ai_finished", count=1)
    started = rig.events.of("ai_started")[0]
    assert started["conversation_id"].startswith("C") and started["turn"] == 1
    finished = rig.events.of("ai_finished")[0]
    assert finished["conversation_id"] == started["conversation_id"]
    assert 1 <= len(finished["answer_lines"]) <= 3 and all(isinstance(line, str) and line for line in finished["answer_lines"])
    assert finished["status_detail"] and finished["status_detail"][0]["label"] == "承認必須を無効にしている項目"
    second = rig.panes.start(target, "2つ目：続けて教えて")
    assert second["ok"] and second["task_id"] != first["task_id"]
    rig.events.wait("ai_finished", count=2)
    again = rig.events.of("ai_started")[1]
    assert again["conversation_id"] == started["conversation_id"] and again["turn"] == 2
    rows = task_rows(rig, second["task_id"])
    request = [row for row in rows if row["type"] == "request_received"][0]
    assert request["conversation_id"] == started["conversation_id"] and request["previous_task_id"] == first["task_id"] and request["turn"] == 2
    first_request = [row for row in task_rows(rig, first["task_id"]) if row["type"] == "request_received"][0]
    assert first_request["conversation_id"] == started["conversation_id"]  # 1つ目にも会話の id が残る
    assert any(row["type"] == "memo_added" and "［前の依頼］" in row.get("source", {}).get("command", "") for row in rows)  # 前の事実が印つきで入る


def test_a_new_conversation_forgets_the_conversation_and_does_not_carry_facts(rigs):
    rig = rigs(brain=Brain(plans=[sufficient(), sufficient()]))
    device, target, _log = new_device(rig)
    assert rig.panes.start(target, "1つ目")["ok"]
    rig.events.wait("ai_finished", count=1)
    assert rig.panes.new_conversation(target) == {"ok": True}
    assert rig.panes.start(target, "2つ目")["ok"]
    rig.events.wait("ai_finished", count=2)
    first, second = rig.events.of("ai_started")
    assert first["conversation_id"] != second["conversation_id"] and second["turn"] == 1
    assert "previous_task_id" not in [row for row in task_rows(rig, second["task_id"]) if row["type"] == "request_received"][0]


def test_a_new_conversation_is_refused_while_a_work_is_running(rigs):
    rig = rigs(brain=Brain(plans=[plan("systemctl restart nginx"), sufficient()]))
    device, target, _log = new_device(rig, {"systemctl restart nginx": {"output": ""}})
    assert rig.panes.start(target, "調べて")["ok"]
    from tests.gui.test_ai_pane import wait_attention

    wait_attention(rig, 1, ai_pane.ATTENTION_APPROVAL)
    assert rig.panes.new_conversation(target)["code"] == ai_pane.CODE_RUNNING
    rig.panes.cancel_all()


def test_the_conversation_comes_back_after_a_restart_and_a_follow_up_carries_the_facts(rigs):
    rig = rigs(brain=Brain(plans=[plan("ls /var/log"), sufficient(), sufficient()]))
    device, target, _log = new_device(rig, {"ls /var/log": {"output": "nginx\r\n"}})
    assert rig.panes.start(target, "ログを調べて")["ok"]
    first_done = rig.events.wait("ai_finished", count=1)[0]
    conversation_id = rig.events.of("ai_started")[0]["conversation_id"]
    # 再起動のまね：同じフォルダで、AI の欄の束を作り直す（メモリの会話は無い）
    again = AiPanes(rig.events, rig.locations, audit_log_path(rig.locations), rig.hooks)
    listed = again.conversations(target)
    assert listed["ok"] and [item["conversation_id"] for item in listed["items"]] == [conversation_id]
    assert listed["items"][0]["turns"] == 1 and listed["items"][0]["unfinished"] is False
    opened = again.open_conversation(target, conversation_id)
    assert opened["ok"] and opened["conversation_id"] == conversation_id and opened["unfinished"] is None
    (turn,) = opened["turns"]
    assert turn["ask"] == "ログを調べて" and turn["answer_lines"] == first_done["answer_lines"] and turn["has_report"] is True  # 再起動の前と同じ数行
    report = again.conversation_report(target, turn["task_id"])
    assert report["ok"] and report["outcome"]["report"] is not None and "【レポート】" in report["report_text"]
    assert again.conversation_report(target, "../x")["ok"] is False
    assert again.start(target, "続けて質問")["ok"]
    rig.events.wait("ai_finished", count=2)
    follow = rig.events.of("ai_started")[1]
    assert follow["conversation_id"] == conversation_id and follow["turn"] == 2
    rows = task_rows(rig, follow["task_id"])
    assert [row for row in rows if row["type"] == "request_received"][0]["previous_task_id"] == turn["task_id"]
    assert any(row["type"] == "memo_added" and "［前の依頼］" in row.get("source", {}).get("command", "") for row in rows)
    again.cancel_all()


def test_an_unfinished_last_task_is_closed_first_then_a_new_task_starts_and_it_is_not_resumed(rigs):
    rig = rigs(brain=Brain(plans=[sufficient()]))
    device, target, _log = new_device(rig)
    old_id = "T20260101-000000-aaaa"
    old = TaskRecord(rig.locations.data_dir, old_id)
    old.append("request_received", {"ask": "前の依頼", "device": "core1", "profile_id": "default", "profile": "偽の LLM", "batch_size": 3, "max_rounds": 5,
                                    "entrance": "gui", "conversation_id": "C20260101-000000-aaaa", "turn": 1})
    old.append("command_sending", {"commands": ["systemctl restart nginx"]})  # 送るところで止まった（送れたか不明）
    again = AiPanes(rig.events, rig.locations, audit_log_path(rig.locations), rig.hooks)
    listed = again.conversations(target)["items"]
    assert listed[0]["unfinished"] is True and listed[0]["unknown_count"] == 1
    opened = again.open_conversation(target, listed[0]["conversation_id"])
    assert opened["unfinished"] == {"task_id": old_id, "unknown_count": 1}
    before = [row["type"] for row in old.read()]
    assert "task_closed" not in before  # 開いただけでは書かない
    assert again.start(target, "続けて質問")["ok"]
    rig.events.wait("ai_finished")
    after = [row["type"] for row in old.read()]
    assert after[-1] == "task_closed" and after.count("task_closed") == 1  # 先に「記録を閉じた」
    assert sent(device).count("systemctl restart nginx") == 0  # 続きからは動かさない・自動で送り直さない
    again.cancel_all()


def test_a_conversation_of_another_device_cannot_be_opened(rigs):
    rig = rigs(brain=Brain(plans=[sufficient()]))
    device, target, _log = new_device(rig)
    other = TaskRecord(rig.locations.data_dir, "T20260101-000000-bbbb")
    other.append("request_received", {"ask": "別の機器", "device": "edge9", "profile_id": "default", "profile": "偽の LLM", "batch_size": 3, "max_rounds": 5,
                                      "entrance": "gui", "conversation_id": "C20260101-000000-bbbb", "turn": 1})
    other.append("task_finished", {"exit_code": 0, "stop_reason": "none", "calls": 0, "rounds": 0, "waited_seconds": 0})
    assert rig.panes.conversations(target)["items"] == []  # この機器の会話だけ出る
    assert rig.panes.open_conversation(target, "C20260101-000000-bbbb")["code"] == "no_conversation"
    assert rig.panes.conversation_report(target, "T20260101-000000-bbbb")["code"] == "no_report"


def test_the_confirmation_preview_of_a_follow_up_shows_the_previous_request_block_that_is_really_sent(rigs):
    """資料を添える続けての質問：確認の画面に出す文は、実際に送る依頼の整理の文と同じ（「前の依頼」の区切りも入る）。"""
    import base64

    rig = rigs(brain=Brain(plans=[sufficient(), sufficient()]))
    device, target, _log = new_device(rig)
    assert rig.panes.start(target, "1つ目：UNIQUE-FIRST-ASK を調べて")["ok"]
    rig.events.wait("ai_finished", count=1)
    added = rig.panes.attach_file(target, "memo.txt", base64.b64encode(b"hostname web01\n").decode())
    assert added["results"][0]["ok"] is True
    shown = rig.panes.attach_preview(target, "2つ目：続けて")
    assert shown["ok"] is True and "前の依頼" in shown["prompt"] and "UNIQUE-FIRST-ASK" in shown["prompt"]
    rig.client.prompts.clear()
    time.sleep(1.1)  # 確認の画面を出してから1秒は、札は使えない
    started = rig.panes.start(target, "2つ目：続けて", None, shown["token"])
    assert started["ok"], started
    rig.events.wait("ai_finished", count=2)
    from commandpilot.gui import ai_view

    assert ai_view.full(rig.client.prompts[0]) == shown["prompt"]
