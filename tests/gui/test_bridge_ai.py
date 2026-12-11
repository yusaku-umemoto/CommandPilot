"""ブリッジの AI の口（REQ-45。gui/bridge.py の ai_*）：口の形と知らせの形・承認は ai_answer の照合を通ったときだけ・見えない文字・切断で取り消し・
再起動の後の記録と閉じる・報告の書き出し。

機器は偽の端末（FakeDevice）、LLM は偽の接続、画面は偽の「画面への知らせ」だけを使う（窓は開かない）。値はすべて架空（アドレスは 192.0.2.0/24）。
"""

from __future__ import annotations

import inspect
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from commandpilot.gui import bridge
from commandpilot.gui.bridge import PUBLIC_NAMES, Api
from commandpilot.safety.gate import port
from commandpilot.tasks.record import TaskRecord
from tests.flows.investigate_support import Brain, plan, sent_commands, sufficient
from tests.gui.ai_support import make_ai_rig
from tests.gui.helpers import Rig, wait_for
from tests.safety.gate.fake_device import FakeDevice

AI_NAMES = ("ai_options", "ai_start", "ai_stop", "ai_manual", "ai_resume", "ai_conversations", "ai_open_conversation", "ai_new_conversation", "ai_conversation_report", "ai_answer", "ai_drawn", "ai_unfinished", "ai_record_close", "ai_report_export")
RESTART = {"systemctl restart nginx": {"output": ""}}


class FakeOpened(SimpleNamespace):
    """``OpenedTerminal`` の形の偽（開いた端末の代わりに、偽の端末（機器）を包む）。"""


class World:
    def __init__(self, tmp_path: Path, *, brain: Brain | None = None, profile_ids=("default",), saver=None) -> None:
        self.ai = make_ai_rig(tmp_path, brain=brain, profile_ids=profile_ids)
        self.devices: list[FakeDevice] = []
        self.saved: list[str] = []
        self.opened_gens: list[int] = []

        def opener(target, *, attach=None, **kw):  # noqa: ANN001, ANN003, ANN202
            device = FakeDevice(prompt="core-sw01# ", kind="telnet")
            device.gate_link.close()
            for command, kwargs in {"hostname": {"output": "web01\r\n"}, "uname -a": {"output": "Linux\r\n"},
                                    "cat /etc/os-release": {"output": "x\r\n"}, "uptime": {"output": "up\r\n"},
                                    "ip -brief addr": {"output": "e\r\n"}, "df -h": {"output": "d\r\n"}, "free -m": {"output": "m\r\n"},
                                    **RESTART}.items():
                device.script(command, **kwargs)
            self.devices.append(device)
            if attach is not None:
                attach(device.session)
            return FakeOpened(session=device.session, screen=device.screen, log=device.log, device=device,
                              info=SimpleNamespace(kind="telnet", device_name="core1", host="192.0.2.11"),
                              raw_log_path=Path("/tmp/log-core1.raw.log"), events_log_path=None, login_watch=None,
                              close=lambda: None)

        self.rig = Rig(
            tmp_path, opener=opener, devices_file=self.ai.root / "devices.json", config_file=self.ai.root / "config.toml",
            audit_file=self.ai.root / "data" / "audit" / "audit.jsonl", locations=self.ai.locations, ai_hooks=self.ai.hooks,
            text_saver=saver if saver is not None else self._save,
        )
        self.api: Api = self.rig.api
        self.api._ai._notify = self.rig.api._notifier.event  # 知らせは、本物と同じ経路（知らせのスレッド → 偽の画面）

    def _save(self, name: str) -> str:
        path = str(self.ai.root / name)
        self.saved.append(path)
        return path

    def connect(self, name: str = "core1") -> int:
        result = self.api.connect({"device_name": name, "columns": 80, "rows": 24, "tab": "t1"})
        assert result["ok"] is True, result
        return result["generation"]

    def device_of(self, gen: int) -> FakeDevice:
        return self.api._live_of(gen).opened.device

    def events(self, kind: str) -> list[dict]:
        return self.rig.screen.of(kind)

    def wait_event(self, kind: str, count: int = 1, timeout: float = 10.0) -> list[dict]:
        assert wait_for(lambda: len(self.events(kind)) >= count, timeout), (kind, [e["type"] for e in self.rig.screen.events][-12:])
        return self.events(kind)

    def close(self) -> None:
        self.rig.close()
        self.ai.close()
        for device in self.devices:
            device.close()


@pytest.fixture
def world(tmp_path):
    made: list[World] = []

    def make(**options):
        item = World(tmp_path / f"w{len(made)}", **options)
        made.append(item)
        return item

    yield make
    for item in made:
        item.close()


# ---- 口の形 ----


def test_the_ai_doors_are_public_methods_and_nothing_else_of_the_ai_part_is_public():
    for name in AI_NAMES:
        assert name in PUBLIC_NAMES and inspect.ismethod(getattr(Api, name)) is False and callable(getattr(Api, name))
    assert len(PUBLIC_NAMES) == 138 and len(set(PUBLIC_NAMES)) == 138  # REQ-86：［AI に戻す］と会話の4つの口（一覧・開く・新しい会話・詳しいレポート）を足した
    public = {name for name in dir(Api) if not name.startswith("_") and callable(getattr(Api, name))}
    assert public == set(PUBLIC_NAMES)  # 公開は、PUBLIC_NAMES のとおりだけ（AI の部品は _ で始まる）
    assert "approve" not in " ".join(name for name in PUBLIC_NAMES if name.startswith("ai_"))  # 承認だけを通す口は無い（ai_answer の照合を通る）


def test_there_is_exactly_one_door_that_takes_an_approval_answer():
    source = inspect.getsource(bridge)
    assert source.count("self._ai.answer(") == 1  # 答えを受ける口は ai_answer の1か所だけ
    for name in dir(Api):
        if name.startswith("ai_") and name != "ai_answer":
            parameters = inspect.signature(getattr(Api, name)).parameters
            assert "answer" not in parameters and "binding_hash" not in parameters, name


# ---- 始める・知らせの形 ----


def test_options_say_no_when_not_connected_and_list_the_choices_when_connected(world):
    w = world()
    assert w.api.ai_options(99)["code"] == "no_tab"
    gen = w.connect()
    options = w.api.ai_options(gen)
    assert options["ok"] is True and options["running"] is False
    assert [(c["id"], c["name"]) for c in options["choices"]] == [("default", "偽の LLM")]
    assert options["usage"]["calls"] == 0 and options["usage"]["line"].startswith("呼び出し 0 回")  # REQ-86：状況の行の1つ目（作業の前）
    assert options["choices"][0]["usage_line"] == options["usage"]["line"]
    assert "192.0.2.11" in options["destination"]
    assert w.api.ai_options("x")["ok"] is False and w.api.ai_options(True)["ok"] is False


def test_start_runs_and_the_screen_gets_the_notices_in_the_decided_shape(world):
    w = world(brain=Brain(plans=[plan("ls /var/log"), sufficient()]))
    gen = w.connect()
    w.device_of(gen).script("ls /var/log", output="nginx\r\n")
    started = w.api.ai_start(gen, "nginx を調べてください")
    assert started["ok"] is True and started["task_id"].startswith("T")
    finished = w.wait_event("ai_finished")[0]
    assert finished["gen"] == gen and finished["outcome"]["exit_code"] == 0 and "【レポート】" in finished["report_text"]
    begin = w.events("ai_started")[0]
    assert begin["gen"] == gen and begin["device"] == "core1" and begin["profile"] == "偽の LLM" and begin["task_id"] == started["task_id"]
    sections = {e["section"] for e in w.events("ai_progress")}
    assert {"request", "state", "progress", "report"} <= sections
    step = [e for e in w.events("ai_progress") if e["section"] == "progress" and e["command"] == "ls /var/log"][0]
    assert step["sent"] == "sent" and step["log_chars"] is not None and step["sent_text"] == "送信済み"
    state = [e for e in w.events("ai_progress") if e["section"] == "state"][-1]
    assert state["destination"] and state["profile"] == "偽の LLM" and "円" in state["cost_text"]
    assert sent_commands(w.device_of(gen))[-1] == "ls /var/log"


def test_output_events_carry_the_received_character_count_for_jumping_to_the_log_position(world):
    w = world(brain=Brain(plans=[sufficient()]))
    gen = w.connect()
    device = w.device_of(gen)
    device.say("abc日本語\r\n")
    device.settle()
    assert wait_for(lambda: w.events("output") and sum(e["chars"] for e in w.events("output")) >= 8)
    outputs = w.events("output")
    # 受け取った文字の通し番号（セッションが受け手に渡した文字の数と同じ数え方）。各知らせの始まりは end - chars で、前の知らせの終わりにつながる
    assert outputs[-1]["end"] == sum(e["chars"] for e in outputs)
    previous = 0
    for event in outputs:
        assert event["end"] - event["chars"] == previous
        previous = event["end"]
    # この偽の端末は、接続の後に受け手をつなぐので最初のプロンプト（11文字）だけ数に入らない。本物は始める前につなぐので、数は session.received_chars と同じ
    assert device.session.received_chars - outputs[-1]["end"] == len("core-sw01# ")


def test_an_ad_hoc_connection_cannot_ask_the_ai(world):
    w = world()
    # その場で打った接続は、機器一覧の機器ではない
    result = w.api.ai_start(12345, "x")
    assert result["ok"] is False and result["code"] == "no_tab"
    live = bridge._Live(5, "telnet", "192.0.2.50", (), in_device_list=False)
    live.opened = FakeOpened(session=None, screen=None, log=None, info=SimpleNamespace(device_name=""))
    w.api._live[5] = live
    refused = w.api.ai_start(5, "x")
    assert refused["ok"] is False and refused["code"] == "not_from_device_list"
    assert w.api.ai_options(5)["code"] == "not_from_device_list"


# ---- 承認は ai_answer の照合を通ったときだけ ----


def pending_approval(w: World, gen: int) -> dict:
    return w.wait_event("ai_ask")[-1]


def test_an_approval_goes_through_only_with_the_asked_id_and_the_hash(world):
    w = world(brain=Brain(plans=[plan("systemctl restart nginx"), sufficient()]))
    gen = w.connect()
    assert w.api.ai_start(gen, "nginx を再起動してよいか調べて")["ok"]
    ask = pending_approval(w, gen)
    assert ask["kind"] == "approval" and ask["commands"] == ["systemctl restart nginx"]
    device = w.device_of(gen)
    assert "systemctl restart nginx" not in sent_commands(device)  # 答えるまで送らない
    stale = w.api.ai_answer(gen, "wrong-id", "approve", ask["binding_hash"])
    assert stale["ok"] is False and stale["code"] == "stale_question"
    bad = w.api.ai_answer(gen, ask["id"], "approve", "0" * 64)  # 照合値が違う：断って、新しい ID で出し直す
    assert bad["ok"] is False and bad["code"] == "changed" and bad["id"] != ask["id"]
    again = w.wait_event("ai_ask", count=2)[-1]
    assert again["id"] == bad["id"] and again["binding_hash"] == ask["binding_hash"]
    old = w.api.ai_answer(gen, ask["id"], "approve", ask["binding_hash"])  # 前の画面は使えない
    assert old["ok"] is False and old["code"] == "stale_question"
    assert "systemctl restart nginx" not in sent_commands(device)
    assert w.api.ai_answer(gen, again["id"], "approve", again["binding_hash"]) == {"ok": True}
    w.wait_event("ai_finished")
    assert "systemctl restart nginx" in sent_commands(device)  # 人の承認のあとだけ送られた
    audit = (w.ai.root / "data" / "audit" / "audit.jsonl").read_text("utf-8")
    assert '"entrance":"gui"' in audit.replace(" ", "")


def test_answers_to_a_tab_that_is_not_open_or_with_wrong_types_are_refused(world):
    w = world()
    assert w.api.ai_answer(404, "x", "approve", "h")["ok"] is False
    gen = w.connect()
    assert w.api.ai_answer(gen, "x", "approve", "h")["code"] == "no_question"  # 問いが無いときは受けない
    for bad_gen in ("1", None, 1.5, True):
        assert w.api.ai_answer(bad_gen, "x", "approve", "h")["ok"] is False


def test_hidden_characters_in_a_question_reach_the_screen_as_escapes_through_the_real_notifier(world):
    w = world()
    gen = w.connect()
    w.api._ai.start(w.api._live_of(gen), "x")  # 欄を作る（すぐ終わる。問いの確かめは、口を直に呼ぶ）
    w.wait_event("ai_finished")
    asker = w.api._ai.pane(gen).asker.__class__(w.api._notifier.event, gen)
    import threading

    thread = threading.Thread(target=lambda: asker.ask_target_mismatch(port.TargetMismatchQuestion("core1", "bad‮host", "core-sw01", "x‮#​")), daemon=True)
    thread.start()
    ask = w.wait_event("ai_ask")[-1]
    assert ask["kind"] == "target_mismatch" and "\\u202e" in ask["prompt_line"] and "\\u200b" in ask["prompt_line"]
    scripts = "\n".join(w.rig.screen.scripts)
    assert "‮" not in scripts and "​" not in scripts  # 画面へ渡す式にも、生の見えない文字は無い
    asker.cancel("test")
    thread.join(5)


# ---- 中止・手動・切断 ----


def test_stop_ends_as_an_interruption_without_ctrl_c(world):
    w = world(brain=Brain(plans=[plan("systemctl restart nginx"), sufficient()]))
    gen = w.connect()
    assert w.api.ai_start(gen, "調べて")["ok"]
    pending_approval(w, gen)
    device = w.device_of(gen)
    aborts = device.session.abort_count
    assert w.api.ai_stop(gen) == {"ok": True}
    finished = w.wait_event("ai_finished")[0]
    assert finished["outcome"]["exit_code"] == 130 and device.session.abort_count == aborts
    assert w.api.ai_stop(gen)["ok"] is False  # もう動いていない
    assert w.api.ai_stop(999)["ok"] is False


def test_manual_switch_waits_in_the_human_turn_and_stop_or_closing_ends_the_work_as_interrupted(world):
    """REQ-86：［手動で操作］は作業を終わらせず人の番で待つ。［AI に戻す］は人の番でなければ断る。人の番のまま中止すると、作業は中断で終わる。"""
    w = world(brain=Brain(plans=[plan("systemctl restart nginx"), sufficient()]))
    gen = w.connect()
    assert w.api.ai_resume(gen)["code"] == "not_human_turn"  # 動いていない
    assert w.api.ai_start(gen, "調べて")["ok"]
    pending_approval(w, gen)
    assert w.api.ai_resume(gen)["code"] == "not_human_turn"  # 動いているが、人の番ではない
    assert w.api.ai_manual(gen) == {"ok": True}
    start = w.wait_event("ai_human_turn")[0]
    assert start["phase"] == "start" and start["gen"] == gen
    assert w.events("ai_finished") == [] and w.device_of(gen).session.is_ai_turn is False
    assert w.api.ai_stop(gen) == {"ok": True}
    assert w.wait_event("ai_finished")[0]["outcome"]["exit_code"] == 130


def test_disconnecting_cancels_the_ai_and_sends_nothing(world):
    w = world(brain=Brain(plans=[plan("systemctl restart nginx"), sufficient()]))
    gen = w.connect()
    device = w.device_of(gen)
    assert w.api.ai_start(gen, "調べて")["ok"]
    pending_approval(w, gen)
    w.api.disconnect(gen)
    finished = w.wait_event("ai_finished")[0]
    assert finished["outcome"]["exit_code"] == 130
    assert "systemctl restart nginx" not in sent_commands(device)
    assert w.api.ai_answer(gen, "x", "approve", "h")["ok"] is False


def test_shutting_down_the_app_cancels_every_tab(world):
    w = world(brain=Brain(plans=[plan("systemctl restart nginx"), plan("systemctl restart nginx"), sufficient(), sufficient()]))
    first = w.connect()
    second = w.connect()
    assert w.api.ai_start(first, "1")["ok"]
    w.wait_event("ai_ask", 1)
    assert w.api.ai_start(second, "2")["ok"]
    w.wait_event("ai_ask", 2)
    pane1, pane2 = w.api._ai.pane(first), w.api._ai.pane(second)  # 閉じた接続の欄は、作業が止まった後に捨てるので、先に持っておく
    w.api._shutdown()
    pane1.join(10)
    pane2.join(10)
    assert pane1.running is False and pane2.running is False


def test_the_title_event_carries_the_ai_turn_flag_for_the_terminal_frame(world):
    w = world(brain=Brain(plans=[sufficient()]))
    gen = w.connect()
    assert w.api.ai_start(gen, "調べて")["ok"]
    w.wait_event("ai_finished")
    titles = w.events("title")
    assert titles and all("ai_turn" in event for event in titles)
    assert any(event["ai_turn"] is True for event in titles) and titles[-1]["ai_turn"] is False


# ---- 再起動の後の記録 ----


def write_unfinished(root: Path, task_id: str = "T20261117-090000-ab12", *, unknown: bool = True) -> TaskRecord:
    task = TaskRecord(root / "data", task_id)
    task.append("request_received", {"ask": "前の依頼", "device": "core1", "profile_id": "default"})
    task.append("command_sent", {"device": "core1", "command": "hostname"})
    if unknown:
        task.append("send_unknown", {"device": "core1", "scene": "ticket_unknown", "command": "reboot"})
    return task


def test_unfinished_records_are_listed_with_the_unknown_ones_marked_and_can_be_closed_with_a_line(world):
    w = world()
    task = write_unfinished(w.ai.root)
    result = w.api.ai_unfinished()
    assert result["ok"] is True and [item["task_id"] for item in result["items"]] == [task.task_id]
    item = result["items"][0]
    assert item["has_unknown"] is True and [entry["unknown"] for entry in item["sent"]] == [False, True] and item["ask"] == "前の依頼"
    before = task.path.read_bytes()
    closed = w.api.ai_record_close(task.task_id, "close")
    assert closed == {"ok": True, "task_id": task.task_id, "choice": "close"}
    assert task.path.read_bytes().startswith(before) and task.read()[-1]["type"] == "task_closed"
    assert w.api.ai_unfinished()["items"] == []  # 再起動のたびに同じ記録が出ない


def test_a_closing_that_cannot_be_written_says_why_and_leaves_the_record(world, monkeypatch):
    w = world()
    task = write_unfinished(w.ai.root, unknown=False)

    def broken(self, kind, fields):  # noqa: ANN001, ANN202
        raise OSError("書けない")

    monkeypatch.setattr(TaskRecord, "append", broken)
    result = w.api.ai_record_close(task.task_id, "new_request")
    assert result["ok"] is False and result["code"] == "record_close_failed" and "そのまま残っています" in result["message"]
    assert [item["task_id"] for item in w.api.ai_unfinished()["items"]] == [task.task_id]


def test_closing_refuses_bad_input_and_the_running_task_is_not_listed_or_closable(world):
    w = world(brain=Brain(plans=[plan("systemctl restart nginx"), sufficient()]))
    assert w.api.ai_record_close("../x", "close")["code"] == "record_close_failed"
    assert w.api.ai_record_close("T20261117-090000-ab12", "resume")["code"] == "invalid_input"
    assert w.api.ai_record_close(5, "close")["code"] == "invalid_input"
    gen = w.connect()
    assert w.api.ai_start(gen, "調べて")["ok"]
    pending_approval(w, gen)
    running = w.api._ai.pane(gen).task_id
    assert w.api.ai_unfinished()["items"] == []  # いま動いている作業は、終わっていない記録として出さない
    assert w.api.ai_record_close(running, "close")["code"] == "task_running"
    w.api.ai_stop(gen)
    w.wait_event("ai_finished")


# ---- 報告の書き出し ----


def test_the_report_export_writes_the_pythons_own_report_text_to_the_chosen_file(world):
    w = world(brain=Brain(plans=[sufficient()]))
    gen = w.connect()
    assert w.api.ai_report_export(gen)["code"] == "no_report"  # まだ無い
    assert w.api.ai_start(gen, "調べて")["ok"]
    finished = w.wait_event("ai_finished")[0]
    result = w.api.ai_report_export(gen)
    assert result["ok"] is True and result["saved"] is True
    written = Path(w.saved[0]).read_text("utf-8")
    assert written.strip() == finished["report_text"].strip() and "【レポート】" in written and "【依頼】" in written


def test_the_report_export_does_nothing_when_the_save_window_is_cancelled(world):
    w = world(brain=Brain(plans=[sufficient()]), saver=lambda name: None)
    gen = w.connect()
    assert w.api.ai_start(gen, "調べて")["ok"]
    w.wait_event("ai_finished")
    assert w.api.ai_report_export(gen) == {"ok": True, "saved": False}


def test_the_report_export_says_why_when_it_cannot_write(world, tmp_path):
    w = world(brain=Brain(plans=[sufficient()]), saver=lambda name: str(tmp_path / "no-such-dir" / name))
    gen = w.connect()
    assert w.api.ai_start(gen, "調べて")["ok"]
    w.wait_event("ai_finished")
    result = w.api.ai_report_export(gen)
    assert result["ok"] is False and result["code"] == "save_failed"
    assert json.dumps(result)  # JSON にできる
