"""タブごとの AI の欄の作業（REQ-45。gui/ai_pane.py）：タブごとの状態・1タブ1作業・始める前の確かめ・注意の印・中止・手動に切り替え。

偽の端末（機器）＋偽の LLM だけを使う（画面は開かない。本物の機器・LLM・外のネットワークには接続しない）。値はすべて架空。
"""

from __future__ import annotations

import pytest

from commandpilot.gui import ai_pane
from tests.flows.investigate_support import Brain, plan, sufficient
from tests.gui.ai_support import OTHER_PROFILE, make_ai_rig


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


APPROVAL_PLAN = {"systemctl restart nginx": {"output": ""}}


def wait_attention(rig, gen: int, value: str) -> None:
    from tests.terminal.fakes import wait_until

    assert wait_until(lambda: rig.panes.pane(gen) is not None and rig.panes.pane(gen).attention == value, 10), rig.events.types()


def sent(device) -> list[str]:
    from tests.flows.investigate_support import sent_commands

    return sent_commands(device)


# ---- 始めて、終わる ----


def test_it_starts_runs_in_another_thread_and_reports_the_result_to_the_screen(rigs):
    rig = rigs(brain=Brain(plans=[plan("ls /var/log"), sufficient()]))
    device, target = rig.new_device({"ls /var/log": {"output": "nginx\r\n"}})
    started = rig.panes.start(target, "web01 の nginx が 502 を返す原因を調べてください")
    assert started["ok"] is True and started["task_id"].startswith("T")
    finished = rig.events.wait("ai_finished", gen=1)[0]
    assert finished["outcome"]["exit_code"] == 0 and finished["outcome"]["report"] is not None
    types = rig.events.types()
    assert types[0] == "ai_started" and "ai_progress" in types and types[-1] == "ai_finished"
    pane = rig.panes.pane(1)
    assert pane.running is False and pane.attention == ""
    assert sent(device) == ["hostname", "uname -a", "cat /etc/os-release", "ls /var/log"]
    for heading in ("【依頼】", "【ステータス】", "【進捗】", "【承認】", "【質問】", "【レポート】"):
        assert heading in finished["report_text"]
    assert [row["type"] for row in rig.events.of("ai_progress")][0] == "ai_progress"
    assert any(e["section"] == "state" and "cost_text" in e for e in rig.events.of("ai_progress"))
    assert any(e["section"] == "progress" and e["command"] == "ls /var/log" for e in rig.events.of("ai_progress"))


def test_the_task_record_and_audit_entrance_say_gui(rigs):
    rig = rigs(brain=Brain(plans=[sufficient()]))
    device, target = rig.new_device()
    assert rig.panes.start(target, "調べてください")["ok"]
    rig.events.wait("ai_finished")
    files = rig.task_files()
    assert len(files) == 1
    import json

    rows = [json.loads(line) for line in files[0].read_text("utf-8").splitlines()]
    assert rows[0]["type"] == "request_received" and rows[0]["entrance"] == "gui"


# ---- 1タブ1作業・タブごとの状態 ----


def test_a_second_request_in_the_same_tab_is_refused_but_another_tab_runs_at_the_same_time(rigs):
    rig = rigs(brain=Brain(plans=[plan("systemctl restart nginx"), plan("systemctl restart nginx"), sufficient(), sufficient()]))
    device1, target1 = rig.new_device(APPROVAL_PLAN, gen=1)
    device2, target2 = rig.new_device(APPROVAL_PLAN, gen=2)
    assert rig.panes.start(target1, "1つ目")["ok"]
    wait_attention(rig, 1, ai_pane.ATTENTION_APPROVAL)
    again = rig.panes.start(target1, "2つ目")
    assert again["ok"] is False and again["code"] == ai_pane.CODE_RUNNING
    # 別のタブでは、同時に進めてよい（そのタブも承認待ちになり、状態はタブごとに別）
    assert rig.panes.start(target2, "別のタブ")["ok"]
    wait_attention(rig, 2, ai_pane.ATTENTION_APPROVAL)
    assert rig.panes.pane(1).attention == ai_pane.ATTENTION_APPROVAL
    assert rig.panes.pane(1).task_id != rig.panes.pane(2).task_id
    assert rig.panes.pane(1).device == "core1"
    assert len(rig.task_files()) == 2


# ---- 注意の印 ----


def test_the_attention_mark_is_set_while_waiting_for_approval_and_cleared_after_answering(rigs):
    rig = rigs(brain=Brain(plans=[plan("systemctl restart nginx"), sufficient()]))
    device, target = rig.new_device(APPROVAL_PLAN)
    assert rig.panes.start(target, "nginx を再起動してよいか調べてください")["ok"]
    wait_attention(rig, 1, ai_pane.ATTENTION_APPROVAL)
    ask = rig.events.wait("ai_ask")[0]
    assert ask["kind"] == "approval" and ask["commands"] == ["systemctl restart nginx"] and ask["binding_hash"]
    assert "systemctl restart nginx" not in sent(device)  # 答えるまで送らない
    answered = rig.panes.answer(1, ask["id"], "decline", ask["binding_hash"])
    assert answered == {"ok": True}
    rig.events.wait("ai_finished")
    assert rig.panes.pane(1).attention != ai_pane.ATTENTION_APPROVAL
    assert "systemctl restart nginx" not in sent(device)  # 断った


def test_a_question_other_than_approval_sets_the_question_mark(rigs):
    rig = rigs(brain=Brain(plans=[plan("df -h")] * 4))
    device, target = rig.new_device()
    rig.new_device()  # 使わない
    from commandpilot.safety.gate.port import ApprovalQuestion  # noqa: F401

    assert rig.panes.start(target, "調べてください")["ok"]
    # 新しい事実が出ない周が続くと、「続けますか？」を聞く
    rig.events.wait("ai_ask", timeout=20)
    wait_attention(rig, 1, ai_pane.ATTENTION_QUESTION)
    ask = rig.events.of("ai_ask")[0]
    assert ask["kind"] == "continue"
    assert rig.panes.answer(1, ask["id"], "stop") == {"ok": True}
    rig.events.wait("ai_finished")
    assert rig.panes.pane(1).attention == ai_pane.ATTENTION_STOPPED  # 人の判断で止まった（止まった印）


# ---- 始める前の確かめ ----


def test_a_tab_that_is_not_open_not_connected_closed_or_typed_by_hand_is_refused_before_anything_is_sent(rigs):
    rig = rigs()
    device, target = rig.new_device()
    assert rig.panes.start(None, "x")["code"] == ai_pane.CODE_NO_TAB
    target.opened = None
    assert rig.panes.start(target, "x")["code"] == ai_pane.CODE_DISCONNECTED  # まだ開いていない（接続前）
    target.opened = device
    target.closed = True
    assert rig.panes.start(target, "x")["code"] == ai_pane.CODE_DISCONNECTED  # 切断
    target.closed = False
    target.in_device_list = False
    assert rig.panes.start(target, "x")["code"] == ai_pane.CODE_NOT_FROM_LIST  # その場で打った接続
    target.in_device_list = True
    target.device_name = ""
    assert rig.panes.start(target, "x")["code"] == ai_pane.CODE_NOT_FROM_LIST
    assert sent(device) == [] and rig.brain.calls == [] and rig.task_files() == []


def test_the_options_say_why_the_request_cannot_be_used(rigs):
    rig = rigs()
    device, target = rig.new_device()
    assert rig.panes.options(target)["ok"] is True
    target.closed = True
    problem = rig.panes.options(target)
    assert problem["ok"] is False and problem["code"] == ai_pane.CODE_DISCONNECTED and "接続" in problem["message"]


def test_a_folder_without_llm_permission_and_an_empty_request_are_refused(rigs):
    rig = rigs(profile_ids=None)
    device, target = rig.new_device()
    refused = rig.panes.start(target, "調べてください")
    assert refused["ok"] is False and refused["code"] == "folder_no_llm_permission"
    assert rig.panes.start(target, "   ")["code"] == "bad_ask"
    assert sent(device) == [] and rig.brain.calls == [] and rig.task_files() == []


def test_two_allowed_profiles_need_a_choice_and_a_chosen_one_goes_through(rigs):
    rig = rigs(profile_ids=("default", OTHER_PROFILE), brain=Brain(plans=[sufficient()]))
    device, target = rig.new_device()
    need = rig.panes.start(target, "調べてください")
    assert need["ok"] is False and need["code"] == ai_pane.CODE_PROFILE_REQUIRED and [c["id"] for c in need["choices"]] == ["default", OTHER_PROFILE]
    assert sent(device) == []
    other = rig.panes.start(target, "調べてください", "zzz")
    assert other["ok"] is False and other["code"] == "profile_not_allowed"
    assert rig.panes.start(target, "調べてください", "default")["ok"] is True
    rig.events.wait("ai_finished")


def test_unsent_typing_fullscreen_and_unreadable_screens_do_not_start_and_send_nothing(rigs):
    rig = rigs()
    device, target = rig.new_device()
    device.session.send_keys("ls -l")  # 人が打ちかけた文字
    device.settle()
    typing = rig.panes.start(target, "調べてください")
    assert typing["ok"] is False and typing["code"] == ai_pane.CODE_SCREEN and typing["handover"] == "unsent_typing"
    assert "入力途中" in typing["message"]
    assert rig.panes.pane(1).running is False
    device2, target2 = rig.new_device(gen=2)
    device2.say("\x1b[?1049h~\r\n~\r\n")
    device2.settle()
    full = rig.panes.start(target2, "調べてください")
    assert full["ok"] is False and full["code"] == ai_pane.CODE_SCREEN and full["handover"] == "fullscreen"
    device3, target3 = rig.new_device(gen=3)
    from types import SimpleNamespace

    target3.opened = SimpleNamespace(session=device3.session, screen=None, log=None)  # 見えない画面が無く、画面を読めない
    unreadable = rig.panes.start(target3, "調べてください")
    assert unreadable["ok"] is False and unreadable["code"] == ai_pane.CODE_SCREEN
    assert all(sent(d) == [] for d in (device, device2, device3)) and rig.brain.calls == [] and rig.task_files() == []


# ---- 中止・手動に切り替え ----


def test_stop_cancels_the_waiting_question_ends_as_an_interruption_and_never_sends_ctrl_c(rigs):
    rig = rigs(brain=Brain(plans=[plan("systemctl restart nginx"), sufficient()]))
    device, target = rig.new_device(APPROVAL_PLAN)
    assert rig.panes.start(target, "nginx を調べてください")["ok"]
    wait_attention(rig, 1, ai_pane.ATTENTION_APPROVAL)
    ctrl_c_before = device.session.abort_count
    assert rig.panes.stop(1) == {"ok": True}
    finished = rig.events.wait("ai_finished")[0]
    assert finished["outcome"]["exit_code"] == 130 and finished["outcome"]["end_kind"] == "interrupted"
    assert finished["outcome"]["report"] is None
    assert "systemctl restart nginx" not in sent(device)
    assert device.session.abort_count == ctrl_c_before  # 端末へ Ctrl+C は送らない
    assert rig.events.of("ai_ask_close")
    assert rig.panes.pane(1).running is False
    assert rig.panes.stop(1)["code"] == ai_pane.CODE_NOT_RUNNING  # もう動いていない


def test_switching_to_manual_does_not_end_the_work_it_waits_for_the_human_and_hands_the_terminal_over(rigs):
    """REQ-86：［手動で操作］は作業を終わらせない。キーボードをすぐ人に渡し、承認の問いは取り消し（そのコマンドは送らない）、人の番で待つ。中止で終える。"""
    rig = rigs(brain=Brain(plans=[plan("systemctl restart nginx"), sufficient()]))
    device, target = rig.new_device(APPROVAL_PLAN)
    assert rig.panes.start(target, "nginx を調べてください")["ok"]
    wait_attention(rig, 1, ai_pane.ATTENTION_APPROVAL)
    assert rig.panes.manual(1) == {"ok": True}
    started = rig.events.wait("ai_human_turn")[0]
    assert started["phase"] == "start" and "人の番" in started["text"] and started["task_id"] == rig.panes.pane(1).task_id
    pane = rig.panes.pane(1)
    assert pane.running is True and pane.human_waiting is True and pane.manual_requested is True
    assert rig.events.of("ai_finished") == []  # 作業は終わっていない
    assert device.session.is_ai_turn is False  # キーボードは人にある
    assert "systemctl restart nginx" not in sent(device)
    assert rig.panes.manual(1) == {"ok": True}  # もう一度押しても何も変わらない
    assert rig.panes.stop(1) == {"ok": True}  # 中止で、人の番のまま作業を終える
    finished = rig.events.wait("ai_finished")[0]
    assert finished["outcome"]["exit_code"] == 130 and finished["outcome"]["end_kind"] == "interrupted"
    assert pane.running is False and pane.human_waiting is False
    assert "systemctl restart nginx" not in sent(device)


def _during_sending(rig, device, command: str, action) -> None:  # noqa: ANN001
    """``command`` を機器が受け取った最中に ``action`` を行い（中止・手動に切り替えを押す）、結果はふつうに返す。"""
    behavior = device.behaviors[command]
    original = behavior.output
    from tests.safety.gate.fake_device import signal

    def in_flight(dev, line, marker):  # noqa: ANN001
        action()
        dev.say(line + "\r\n" + original + signal(marker, 0) + dev.prompt)

    behavior.handler = in_flight


def _task_rows(rig) -> list[dict]:
    import json

    (file,) = rig.task_files()
    return [json.loads(line) for line in file.read_text("utf-8").splitlines()]


@pytest.mark.parametrize("how", ["stop", "manual"])
def test_the_output_of_the_step_being_sent_when_stop_or_manual_was_pressed_is_not_given_to_the_reader(rigs, how):
    rig = rigs(brain=Brain(plans=[plan("ls /var/log"), sufficient()]))
    device, target = rig.new_device({"ls /var/log": {"output": "marker-line-for-the-listing\r\n"}})
    press = (lambda: rig.panes.stop(1)) if how == "stop" else (lambda: rig.panes.manual(1))
    _during_sending(rig, device, "ls /var/log", press)
    assert rig.panes.start(target, "web01 の nginx が 502 を返す原因を調べてください")["ok"]
    if how == "manual":  # REQ-86：手動のときは作業は終わらず人の番で待つ（その手の出力は、中止のときと同じく LLM に渡さない）。中止で終える
        rig.events.wait("ai_human_turn")
        assert rig.events.of("ai_finished") == [] and rig.panes.pane(1).human_waiting is True
        assert rig.panes.stop(1) == {"ok": True}
    finished = rig.events.wait("ai_finished")[0]
    assert finished["outcome"]["exit_code"] == 130 and finished["outcome"]["end_kind"] == "interrupted" and finished["outcome"]["report"] is None
    assert "read_output" not in rig.brain.parts()  # 偽の LLM の読み取りが呼ばれない
    assert all("marker-line-for-the-listing" not in str(sources) for _part, sources in rig.brain.calls)  # その出力は、どの部品にも渡っていない
    rows = _task_rows(rig)
    withheld = [row for row in rows if row["type"] == "output_withheld" and row["phase"] == "investigate"]
    expected_reason = "中止のため出力の解析に送信しなかった" if how == "stop" else "コマンドを送った後に人の番に入ったため"
    assert len(withheld) == 1 and withheld[0]["reasons"] == [expected_reason]  # 手動でも、渡さなかったことが作業記録に残る（ADR-0022）
    assert "ls /var/log" in withheld[0]["command"]  # 作業記録に、その出来事がある
    if how == "manual":  # 人の番に入って待ち、中止で終えた：記録に「人の番を始めた」「人の番のまま終えた」が残る。「渡さなかった」は人の番に入る前にある
        types = [row["type"] for row in rows]
        assert "human_turn_started" in types and "human_turn_aborted" in types and "human_turn_ended" not in types
        assert types.index("output_withheld") < types.index("human_turn_started")
    assert not any(row["type"] in ("memo_added", "report_issued") for row in rows)
    assert [row["type"] for row in rows][-1] == "task_finished" and rows[-1]["exit_code"] == 130
    steps = [e for e in rig.events.of("ai_progress") if e["section"] == "progress" and e["command"] == "ls /var/log"]
    assert steps and "ls /var/log" in sent(device)  # 送った手は、画面の進み具合に残る（出力は端末ログにある）
    assert rig.panes.pane(1).manual_requested is (how == "manual")


def test_disconnecting_or_closing_the_tab_cancels_the_work(rigs):
    rig = rigs(brain=Brain(plans=[plan("systemctl restart nginx"), sufficient()]))
    device, target = rig.new_device(APPROVAL_PLAN)
    assert rig.panes.start(target, "調べてください")["ok"]
    wait_attention(rig, 1, ai_pane.ATTENTION_APPROVAL)
    rig.panes.forget(1)
    assert rig.panes.pane(1) is None
    rig.events.wait("ai_finished")
    assert rig.events.of("ai_finished")[0]["outcome"]["exit_code"] == 130
    assert "systemctl restart nginx" not in sent(device)


def test_a_new_request_can_start_after_the_work_ended(rigs):
    rig = rigs(brain=Brain(plans=[sufficient(), sufficient()]))
    device, target = rig.new_device()
    assert rig.panes.start(target, "1回目")["ok"]
    rig.events.wait("ai_finished", count=1)
    assert rig.panes.start(target, "2回目")["ok"]
    rig.events.wait("ai_finished", count=2)
    assert len(rig.task_files()) == 2
