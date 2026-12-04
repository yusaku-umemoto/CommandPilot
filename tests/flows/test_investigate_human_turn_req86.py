"""人の番（REQ-86。ADR-0042 決定4。flows/investigate.py の ``human_turn`` の口）：流れの側の動き。

偽の端末（機器）＋偽の LLM＋偽の人の番の口（画面の AI の欄の代わり）。端末ログの2つのファイルは、手で書いた一時フォルダのもの（読み取りそのものは test_human_turn_req86.py）。
- ［手動で操作］が押されていたら、各手順の前で人の番に入って待ち、戻されたら同じ作業を続ける。人が打ったコマンドと結果が、印つきで調査メモの事実に入る
- 人の番の時間は、どの上限にも数えない（時計を2時間進めても、上限の問いは出ない）
- 中止・タブを閉じたときは、記録に「人の番のまま終えた」を書いて、中断で終える
- 送っている途中に押されたときは、その手の結果を受け取ってから入り、その出力は LLM に渡さない。承認の問いが取り消されただけのときは、そのコマンドは送らない
- 渡さないと（CLI・実験室）、今までと同じ
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from commandpilot.flows import human_turn as ht
from commandpilot.flows import investigate as flow
from commandpilot.flows import progress as pg
from commandpilot.flows.human import ContinueQuestion, LimitQuestion
from commandpilot.safety.gate import port
from commandpilot.settings.config import ApprovalStage
from commandpilot.terminal.logs.logger import LogFilesInfo
from tests.flows.investigate_support import Brain, make_flow_world, plan, sent_commands, sufficient
from tests.safety.gate.support import FakeHuman

BASE = {"hostname": {"output": "web01\r\n"}, "uname -a": {"output": "Linux web01 6.1.0 x86_64\r\n"}}
SECRET = "s3cr3t-value-xyz"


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


class Logs:
    """端末ログの2つのファイルの代わり（手で書く）。``info`` が ``GateLink.log_info()`` の値の代わり。"""

    def __init__(self, directory: Path) -> None:
        directory.mkdir(parents=True, exist_ok=True)
        self.raw, self.events = directory / "raw.log", directory / "events.jsonl"
        self.raw.write_text("", encoding="utf-8")
        self.events.write_text("", encoding="utf-8")
        self.state = "recording"

    def info(self) -> LogFilesInfo:
        return LogFilesInfo(self.raw, self.events, self.raw.stat().st_size, self.events.stat().st_size, self.state, 0)

    def human_types(self, command: str, output: str) -> None:
        with self.events.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps({"kind": "send", "by": "human", "text": command + "\r"}, ensure_ascii=False) + "\n")
        with self.raw.open("a", encoding="utf-8") as handle:
            handle.write(f"{command}\r\n{output}\r\ncore-sw01# ")


class FakePort:
    """画面の AI の欄の代わり。``flag`` が真のあいだ［手動で操作］が押されている（enter で下がる）。``on_wait`` は人の番の間にすること。"""

    def __init__(self, on_wait=None, answer: str = ht.RESUME) -> None:
        self.flag = False
        self.on_wait = on_wait
        self.answer = answer
        self.entered: list[dict] = []
        self.resumed_info: list[dict] = []

    def requested(self) -> bool:
        return self.flag

    def enter(self, info: dict) -> None:
        self.flag = False
        self.entered.append(info)

    def wait(self) -> str:
        if self.on_wait is not None:
            self.on_wait()
        return self.answer

    def resumed(self, info: dict) -> None:
        self.resumed_info.append(info)


def setup(worlds, monkeypatch, tmp_path, *, scripts=None, port_obj=None, **kw):
    logs = Logs(tmp_path / "logs")
    w = worlds(brain=Brain(), scripts={**BASE, "df -h": {"output": "x\r\n"}, "free -m": {"output": "y\r\n"}, **(scripts or {})}, **kw)
    monkeypatch.setattr(w.device.gate_link, "log_info", logs.info)
    return w, logs


def press_on_first_plan(w, port_obj, *plans):
    """最初の次の一手を聞かれたときに［手動で操作］が押される（次の1手を送る前の見張りで、人の番に入る）。"""
    queue = list(plans)

    def respond(_prompt: str):
        if len(queue) == len(plans):
            port_obj.flag = True
        return queue.pop(0)

    w.brain.respond["next_step"] = respond


def test_the_flow_waits_in_the_human_turn_and_continues_with_the_typed_commands_as_marked_facts(worlds, monkeypatch, tmp_path):
    w, logs = setup(worlds, monkeypatch, tmp_path)
    p = FakePort(on_wait=lambda: logs.human_types(f"echo {SECRET}", f"token={SECRET}"))
    press_on_first_plan(w, p, plan("df -h"), sufficient(1, 2))
    outcome = w.run(human_turn=p, known_secrets=(SECRET,))
    assert outcome.exit_code == 0 and outcome.end_kind == flow.END_COMPLETED  # 作業は終わらず、同じ作業が続いた
    assert len(p.entered) == 1 and p.entered[0]["round"] == 1 and p.entered[0]["task_id"] == w.task.task_id
    assert p.resumed_info[0]["handed"] == 1 and p.resumed_info[0]["skipped"] == 0
    assert sent_commands(w.device)[-1] == "df -h"  # AI は、そのあとの手順を送った
    assert [row["round"] for row in w.of("human_turn_started")] == [1]
    ended = w.of("human_turn_ended")[0]
    assert ended["commands"] == 1 and ended["handed"] == 1 and ended["skipped"] == 0 and ended["log_ok"] is True
    facts = [row for row in w.of("memo_added") if row["source"]["command"].startswith(ht.MARK_HUMAN)]
    assert len(facts) == 1 and facts[0]["counted"] is False
    assert SECRET not in json.dumps(w.records(), ensure_ascii=False)  # 伏せ字の後（記録にも秘密は残らない）
    # 次の一手と報告の調査メモに、人が打った印つきで入る
    assert ht.MARK_HUMAN in w.brain.of("next_step")[-1]["調査メモ"] and ht.MARK_HUMAN in w.brain.of("report")[0]["調査メモ"]
    assert SECRET not in "\n".join(value for _name, sources in w.brain.calls for value in sources.values())
    notices = [item for item in w.progress.items if isinstance(item, pg.NoticeProgress) and item.kind == pg.NOTICE_HUMAN_HANDED]
    assert len(notices) == 1 and notices[0].handed == 1


def test_the_result_after_a_secret_shaped_command_survives_the_second_masking_before_it_is_sent_to_the_llm(worlds, monkeypatch, tmp_path):
    """伏せ字の型（"API_TOKEN=" の後ろを空白まで隠す）が、事実の文の続き（結果）まで飲み込まない。偽の LLM が受けた文に、結果が残っている。"""
    token = "abcd1234efgh5678"
    w, logs = setup(worlds, monkeypatch, tmp_path)
    p = FakePort(on_wait=lambda: logs.human_types(f"export API_TOKEN={token}", "RESULT-LINE-AFTER-SECRET"))
    press_on_first_plan(w, p, plan("df -h"), sufficient(1, 2))
    outcome = w.run(human_turn=p)
    assert outcome.exit_code == 0 and p.resumed_info[0]["handed"] == 1
    sent_to_llm = "\n".join(value for _name, sources in w.brain.calls for value in sources.values())
    assert token not in sent_to_llm and token not in json.dumps(w.records(), ensure_ascii=False)  # 秘密は出ない
    assert "RESULT-LINE-AFTER-SECRET" in w.brain.of("next_step")[-1]["調査メモ"]  # 結果は残る（閉じかっこ以降が消えない）
    assert "RESULT-LINE-AFTER-SECRET" in w.brain.of("report")[0]["調査メモ"]


def test_the_human_turn_time_is_not_counted_against_any_limit(worlds, monkeypatch, tmp_path):
    w, logs = setup(worlds, monkeypatch, tmp_path)

    def two_hours():
        w.clock_value[0] += 7200
        logs.human_types("hostname", "web01")

    p = FakePort(on_wait=two_hours)
    press_on_first_plan(w, p, plan("df -h"), sufficient(1, 2))
    outcome = w.run(human_turn=p)
    assert outcome.exit_code == 0 and outcome.waited_seconds == 0
    assert not [q for q in w.human.questions if isinstance(q, (LimitQuestion, ContinueQuestion))]  # 上限の問いは出ない
    finished = w.of("task_finished")[-1]
    assert finished["human_seconds"] == 7200 and finished["waited_seconds"] == 0
    assert finished["rounds"] == outcome.rounds


def test_the_rounds_calls_and_facts_are_kept_across_the_human_turn(worlds, monkeypatch, tmp_path):
    w, logs = setup(worlds, monkeypatch, tmp_path)
    queue = [plan("df -h"), plan("free -m"), sufficient(1, 2)]
    p = FakePort(on_wait=lambda: logs.human_types("uptime", "up 3 days"))

    def respond(_prompt: str):
        if len(queue) == 2:  # 2つ目の次の一手の前に押される
            p.flag = True
        return queue.pop(0)

    w.brain.respond["next_step"] = respond
    outcome = w.run(human_turn=p)
    assert outcome.exit_code == 0 and outcome.rounds == 3
    assert w.of("human_turn_started")[0]["round"] == 2  # 1ラウンド目の事実は残ったまま、2ラウンド目の途中で人の番
    statements = [row["statement"] for row in w.of("memo_added")]
    assert any("df -h" in text for text in statements) and any("free -m" in text for text in statements) and any("up 3 days" in text for text in statements)
    assert len(w.of("request_received")) == 1  # 同じ作業のまま（新しい作業ではない）


def test_an_abort_in_the_human_turn_ends_the_work_as_interrupted(worlds, monkeypatch, tmp_path):
    w, logs = setup(worlds, monkeypatch, tmp_path)
    p = FakePort(answer=ht.ABORT)
    press_on_first_plan(w, p, plan("df -h"), sufficient(1, 2))
    outcome = w.run(human_turn=p)
    assert outcome.exit_code == flow.EXIT_INTERRUPTED and outcome.end_kind == flow.END_INTERRUPTED and outcome.report is None
    assert w.of("human_turn_started") and w.of("human_turn_aborted") and not w.of("human_turn_ended")  # 「人の番のまま終えた」
    assert w.of("task_finished")[-1]["exit_code"] == 130
    assert p.resumed_info == [] and "df -h" not in sent_commands(w.device)


def test_a_port_that_fails_is_treated_as_an_abort(worlds, monkeypatch, tmp_path):
    w, logs = setup(worlds, monkeypatch, tmp_path)

    class Broken(FakePort):
        def wait(self) -> str:
            raise RuntimeError("画面の口が壊れた")

    p = Broken()
    press_on_first_plan(w, p, plan("df -h"), sufficient(1, 2))
    outcome = w.run(human_turn=p)
    assert outcome.end_kind == flow.END_INTERRUPTED and w.of("human_turn_aborted")  # 黙って続けない


def test_a_stop_signal_is_stronger_than_the_human_turn_request(worlds, monkeypatch, tmp_path):
    w, logs = setup(worlds, monkeypatch, tmp_path)
    p = FakePort()
    p.flag = True
    outcome = w.run(human_turn=p, should_stop=lambda: True)
    assert outcome.end_kind == flow.END_INTERRUPTED and p.entered == []  # 中止は人の番には入らない


def test_a_pressed_button_during_an_approval_question_sends_nothing_and_enters_the_human_turn(worlds, monkeypatch, tmp_path):
    p = FakePort(on_wait=None)
    asked: list[int] = []

    def approval(question):
        if question.commands == ("df -h",) and not asked:
            asked.append(1)
            p.flag = True  # 承認の問いの最中に、［手動で操作］が押された（問いは取り消され、答えは無い）
            return None
        return port.ApprovalChoice.APPROVE

    w, logs = setup(worlds, monkeypatch, tmp_path, stage=ApprovalStage.MANUAL, human=FakeHuman(approval=approval))
    p.on_wait = lambda: logs.human_types("hostname", "web01")
    w.brain.plans[:] = [plan("df -h"), plan("df -h"), sufficient(1, 2)]
    outcome = w.run(human_turn=p)
    assert outcome.exit_code == 0 and len(p.entered) == 1
    assert w.of("human_turn_started") and w.of("human_turn_ended")
    sent = sent_commands(w.device)
    assert sent.count("df -h") == 1  # 取り消された1回目は送らず、人の番の後の2回目だけ送った
    kinds = [row["type"] for row in w.records()]
    df_sent = next(index for index, row in enumerate(w.records()) if row["type"] == "command_sent" and row.get("command") == "df -h")
    assert kinds.index("human_turn_started") < df_sent  # 人の番に入ったのは、df -h を送る前


def test_a_pressed_button_after_a_sent_command_withholds_its_output_from_the_llm(worlds, monkeypatch, tmp_path):
    p = FakePort()

    def approval(question):
        if question.commands == ("df -h",):
            p.flag = True  # 承認して送る途中に、［手動で操作］が押された（送った手の結果を受け取ってから入る）
        return port.ApprovalChoice.APPROVE

    w, logs = setup(worlds, monkeypatch, tmp_path, stage=ApprovalStage.MANUAL, human=FakeHuman(approval=approval))
    p.on_wait = lambda: logs.human_types("hostname", "web01")
    w.brain.plans[:] = [plan("df -h"), sufficient(1, 2)]
    outcome = w.run(human_turn=p)
    assert outcome.exit_code in (0, 4) and len(p.entered) == 1
    assert "df -h" in sent_commands(w.device)  # 送った
    assert all("df -h" not in sources.get("コマンド", "") for sources in w.brain.of("read_output"))  # その出力は、LLM（出力の読み取り）に渡していない
    withheld = w.of("output_withheld")
    assert withheld and ht.MARK_HUMAN not in withheld[0]["command"] and flow.HUMAN_TURN_WITHHELD in withheld[0]["reasons"]
    assert w.of("human_turn_ended")


def test_without_a_port_the_flow_is_the_same_as_before(worlds, monkeypatch, tmp_path):
    w, _logs = setup(worlds, monkeypatch, tmp_path)
    w.brain.plans[:] = [plan("df -h"), sufficient(1, 2)]
    outcome = w.run()
    assert outcome.exit_code == 0
    kinds = w.kinds()
    assert not any(kind.startswith("human_turn") for kind in kinds)
    assert "human_seconds" not in w.of("task_finished")[-1]
