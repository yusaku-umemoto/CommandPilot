"""調査の流れの「止めてよいか」（REQ-45。画面の「中止」。flows/investigate.py）。

偽の端末（機器）＋偽の LLM だけを使う。値はすべて架空。
- 周の頭・1手の前・上限の枠が空くのを待つ間に、真なら止まる
- 送っている途中に印を立てても、その1手の結果を受け取ってから止まる（送れたか不明を作らない）
- 止めたときは、作業記録に「中断・130」・報告なし・送った手の記録は結果に残る
- 渡さないと今と同じ。状態の帯の知らせに料金の目安が入る
"""

from __future__ import annotations

import pytest

from commandpilot.flows import investigate as flow
from commandpilot.flows import progress as pg
from commandpilot.flows.human import NoHuman
from commandpilot.llm.gateway import reasons as llm_reasons
from commandpilot.safety.gate import port
from commandpilot.safety.gate.llm_flag import LlmFlag
from commandpilot.safety.gate.run_result import LineOutcome, RunResult, RunStatus
from tests.flows.investigate_support import Brain, flow_profile, make_flow_world, plan, sent_commands, sufficient
from tests.safety.gate.fake_device import signal
from tests.safety.gate.support import FakeHuman

BASE = {"hostname": {"output": "web01\r\n"}, "uname -a": {"output": "Linux web01 6.1.0 x86_64\r\n"}}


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


class Flag:
    """別のスレッドが立てる中止の印の代わり。"""

    def __init__(self, value: bool = False) -> None:
        self.value = value
        self.calls = 0

    def __call__(self) -> bool:
        self.calls += 1
        return self.value

    def raise_it(self, *_args) -> None:
        self.value = True


def assert_interrupted(w, outcome) -> None:
    assert outcome.exit_code == flow.EXIT_INTERRUPTED == 130
    assert outcome.end_kind == flow.END_INTERRUPTED and outcome.stop_reason == flow.STOP_INTERRUPTED
    assert outcome.report is None
    finished = w.of("task_finished")
    assert finished and finished[-1]["exit_code"] == 130 and finished[-1]["stop_reason"] == flow.STOP_INTERRUPTED
    assert w.of("report_issued") == []


def test_a_stop_signal_before_the_first_step_sends_nothing(worlds):
    w = worlds(brain=Brain(), scripts=scripts())
    flag = Flag(True)
    outcome = w.run(should_stop=flag)
    assert_interrupted(w, outcome)
    assert sent_commands(w.device) == []
    assert outcome.steps == ()


def test_the_stop_is_checked_before_each_base_info_step(worlds):
    w = worlds(brain=Brain(), scripts=scripts())
    flag = Flag()
    w.device.behaviors["hostname"].handler = None
    original = w.device.behaviors["hostname"]

    def after_first(device, line, marker):  # noqa: ANN001
        flag.value = True  # 1つ目を受け取った（結果は普通に返す）
        device.say(line + "\r\n" + original.output + signal(marker, 0) + device.prompt)

    original.handler = after_first
    outcome = w.run(should_stop=flag)
    assert_interrupted(w, outcome)
    assert sent_commands(w.device) == ["hostname"]  # 2つ目の前で止まる
    assert [step.command for step in outcome.steps] == ["hostname"]  # 送った手の記録は残る
    assert outcome.steps[0].sent == pg.SENT


def test_the_stop_is_checked_before_each_planned_step(worlds):
    brain = Brain(plans=[plan("df -h", "free -m")])
    flag = Flag()
    brain.respond["next_step"] = lambda prompt: (flag.raise_it(), plan("df -h", "free -m"))[1]
    w = worlds(brain=brain, scripts=scripts(**{"df -h": {"output": "x\r\n"}, "free -m": {"output": "y\r\n"}}))
    outcome = w.run(should_stop=flag)
    assert_interrupted(w, outcome)
    assert sent_commands(w.device) == ["hostname", "uname -a"]  # 案は1つも送らない
    assert "report" not in brain.parts()


def test_the_stop_is_checked_at_the_head_of_each_round(worlds):
    brain = Brain(plans=[plan("df -h"), plan("free -m"), sufficient()])
    flag = Flag()
    brain.respond["read_output"] = lambda prompt: (flag.raise_it(), {"facts": [{"statement": "df を確認した", "evidence": "x"}], "unknowns": []})[1]
    w = worlds(brain=brain, scripts=scripts(**{"df -h": {"output": "x\r\n"}, "free -m": {"output": "y\r\n"}}))
    outcome = w.run(should_stop=flag)
    assert_interrupted(w, outcome)
    assert sent_commands(w.device) == ["hostname", "uname -a", "df -h"]
    assert brain.parts().count("next_step") == 1  # 次の周の頭で止まり、次の一手は呼ばない
    assert [step.command for step in outcome.steps][-1] == "df -h"


def test_a_stop_during_sending_waits_for_that_steps_result_and_never_makes_send_unknown(worlds):
    brain = Brain(plans=[plan("df -h", "free -m"), sufficient()])
    flag = Flag()
    w = worlds(brain=brain, scripts=scripts(**{"df -h": {"output": "x\r\n"}, "free -m": {"output": "y\r\n"}}))
    behavior = w.device.behaviors.get("df -h")

    def in_flight(device, line, marker):  # noqa: ANN001
        flag.value = True  # 送られている最中に立つ。結果は返ってくる
        device.say(line + "\r\n" + behavior.output + signal(marker, 0) + device.prompt)

    behavior.handler = in_flight
    outcome = w.run(should_stop=flag)
    assert_interrupted(w, outcome)
    df = [step for step in outcome.steps if step.command == "df -h"]
    assert df and df[0].sent == pg.SENT and df[0].result == pg.RESULT_DONE  # その1手は、結果まで受け取った
    assert all(step.sent != pg.UNKNOWN for step in outcome.steps)
    assert sent_commands(w.device) == ["hostname", "uname -a", "df -h"]  # 次の手は送らない
    assert w.of("send_unknown") == [] and "send_unknown" not in w.kinds()


def test_a_cancelled_human_question_ends_as_an_interruption_not_needs_human(worlds):
    flag = Flag()

    def cancelled(question):  # noqa: ANN001
        flag.value = True  # 中止：待っている問いが取り消されて「答えなし」になる
        return None

    human = FakeHuman(approval=cancelled)
    brain = Brain(plans=[plan("systemctl restart nginx")], judge={"systemctl restart nginx": "unknown"})
    w = worlds(brain=brain, human=human, scripts=scripts(**{"systemctl restart nginx": {"output": ""}}))
    outcome = w.run(should_stop=flag)
    assert human.of_type(port.ApprovalQuestion)
    assert_interrupted(w, outcome)
    assert "systemctl restart nginx" not in sent_commands(w.device)  # 承認されていないものは送らない


def test_a_cancelled_continue_question_ends_as_an_interruption(worlds):
    flag = Flag()

    class Cancelling(FakeHuman):
        def ask_continue(self, question):  # noqa: ANN001
            flag.value = True
            return False

    brain = Brain(plans=[plan("df -h")], facts={"df -h": []})
    brain.plans += [plan("df -h"), plan("df -h"), plan("df -h")]
    w = worlds(brain=brain, human=Cancelling(), scripts=scripts(**{"df -h": {"output": "x\r\n"}}), profile=None)
    # 新しい事実が出ない周が続く → 「続けるか」を聞く → 中止で取り消される
    outcome = w.run(should_stop=flag)
    assert_interrupted(w, outcome)


def test_the_stop_is_checked_every_second_while_waiting_for_a_limit_window(worlds):
    brain = Brain()
    w = worlds(brain=brain, scripts=scripts(), per_task=1_000_000)
    flag = Flag()
    sleeps: list[float] = []

    def asked_limit(question):  # noqa: ANN001
        return True  # 待って続ける

    class Waiting(FakeHuman):
        done = 0

        def ask_limit(self, question):  # noqa: ANN001
            return asked_limit(question)

        def wait_notice(self, remaining_seconds: int) -> None:
            return None

        def wait_done(self) -> None:
            self.done += 1

    human = Waiting()
    w.human = human
    window_calls = {"n": 0}

    from commandpilot.llm.gateway import LimitReached

    def limited(*args, **kwargs):  # noqa: ANN002, ANN003
        window_calls["n"] += 1
        return LimitReached(llm_reasons.LIMIT_PER_MINUTE, 3, 3)

    w.gateway.ask = limited  # type: ignore[method-assign]

    def sleep(seconds: float) -> None:
        sleeps.append(seconds)
        if len(sleeps) >= 3:
            flag.value = True  # 3秒待ったところで中止
        w.clock_value[0] += seconds

    w._sleep = sleep  # type: ignore[method-assign]
    outcome = w.run(should_stop=flag)
    assert_interrupted(w, outcome)
    assert len(sleeps) == 3  # 1秒ごとに見ている（60秒の枠を待ち切らない）
    assert window_calls["n"] == 1
    assert human.done == 1  # 待ちの知らせは片付ける


def test_without_the_argument_the_flow_behaves_as_before(worlds):
    w = worlds(brain=Brain(plans=[plan("df -h"), sufficient()]), scripts=scripts(**{"df -h": {"output": "x\r\n"}}))
    outcome = w.run()
    assert outcome.exit_code == 0 and outcome.report is not None


def test_a_stop_signal_that_raises_stops_the_flow_on_the_safe_side(worlds):
    """2026-12-09 の直し：中止の印を確かめられないときは、止める側（見落として送り続けない）。中断で終え、作業の終わりを書く。"""

    def broken() -> bool:
        raise RuntimeError("見張りの誤り")

    w = worlds(brain=Brain(plans=[sufficient()]), scripts=scripts())
    outcome = w.run(should_stop=broken)
    assert outcome.exit_code == flow.EXIT_INTERRUPTED
    assert w.of("task_finished")[-1]["stop_reason"] == flow.STOP_INTERRUPTED


def test_a_false_stop_signal_changes_nothing(worlds):
    w = worlds(brain=Brain(plans=[plan("df -h"), sufficient()]), scripts=scripts(**{"df -h": {"output": "x\r\n"}}))
    flag = Flag(False)
    outcome = w.run(should_stop=flag)
    assert outcome.exit_code == 0 and flag.calls > 0


def test_the_state_notice_has_the_cost_estimate(worlds):
    w = worlds(brain=Brain(plans=[plan("df -h"), sufficient()]), scripts=scripts(**{"df -h": {"output": "x\r\n"}}))
    w.run()
    states = w.progress.of(pg.StateProgress)
    assert states
    last = states[-1]
    assert last.calls >= 1
    assert isinstance(last.cost_yen, float) and last.cost_yen >= 0.0
    assert isinstance(last.unpriced_calls, int) and last.unpriced_calls >= 0


def test_a_flow_with_no_human_still_stops_on_the_signal(worlds):
    w = worlds(brain=Brain(), human=NoHuman(), scripts=scripts())
    outcome = w.run(should_stop=Flag(True))
    assert_interrupted(w, outcome)


# ---- REQ-46：中止・手動への切り替えのあと、送り途中だった1手の出力は、出力の読み取り（LLM）に渡さない ----


def assert_withheld_for_the_stop(w, outcome, command: str) -> None:
    """その1手の出力は読み取りに渡らず、作業記録に「中止のため出力の解析に送信しなかった」が残り、調査メモに入らず、報告も無い。"""
    assert_interrupted(w, outcome)
    assert "read_output" not in w.brain.parts()  # 偽の LLM の読み取りは1度も呼ばれない
    assert "report" not in w.brain.parts()
    withheld = [row for row in w.of("output_withheld") if row["phase"] == "investigate"]
    assert len(withheld) == 1
    assert withheld[0]["command"] == command and withheld[0]["reasons"] == [flow.WITHHELD_BY_STOP] == ["中止のため出力の解析に送信しなかった"]
    assert w.of("memo_added") == []  # その出力から事実は作らない
    marked = [step for step in outcome.steps if step.command == command]
    assert marked and marked[0].withheld is True  # 1手の記録に「LLM に渡していない」の印


def stop_while_sending(w, flag, command: str) -> None:
    """``command`` を送っている最中に、中止の印が立つ（結果はふつうに返ってくる）。"""
    behavior = w.device.behaviors[command]
    original = behavior.output

    def in_flight(device, line, marker):  # noqa: ANN001
        flag.value = True
        device.say(line + "\r\n" + original + signal(marker, 0) + device.prompt)

    behavior.handler = in_flight


def test_the_output_of_the_step_being_sent_when_the_stop_came_is_not_given_to_the_reader_and_the_record_says_so(worlds):
    brain = Brain(plans=[plan("df -h"), sufficient()])
    flag = Flag()
    w = worlds(brain=brain, scripts=scripts(**{"df -h": {"output": "x\r\n"}}))
    stop_while_sending(w, flag, "df -h")
    outcome = w.run(should_stop=flag)
    assert_withheld_for_the_stop(w, outcome, "df -h")
    assert sent_commands(w.device) == ["hostname", "uname -a", "df -h"]
    df = [step for step in outcome.steps if step.command == "df -h"]
    assert df[0].sent == pg.SENT and df[0].result == pg.RESULT_DONE  # 送った・結果は受け取った（出力は端末ログにある）
    assert brain.parts().count("next_step") == 1  # 次の一手も呼ばない
    finished = w.of("task_finished")
    assert finished and finished[-1]["exit_code"] == 130


def test_the_output_that_is_withheld_for_the_stop_never_reaches_the_fake_llm_even_as_text(worlds):
    secret_line = "marker-line-for-df-output"
    brain = Brain(plans=[plan("df -h"), sufficient()])
    flag = Flag()
    w = worlds(brain=brain, scripts=scripts(**{"df -h": {"output": secret_line + "\r\n"}}))
    stop_while_sending(w, flag, "df -h")
    outcome = w.run(should_stop=flag)
    assert_interrupted(w, outcome)
    assert all(secret_line not in str(sources) for _part, sources in brain.calls)  # どの部品にも、その出力は渡っていない


def test_when_the_stop_comes_just_before_the_reader_is_called_the_output_is_not_given_either(worlds, monkeypatch):
    brain = Brain(plans=[plan("df -h"), sufficient()])
    flag = Flag()
    brain.respond["next_step"] = lambda prompt: (setattr(flag, "armed", True), plan("df -h"))[1]
    w = worlds(brain=brain, scripts=scripts(**{"df -h": {"output": "x\r\n"}}))
    original = flow.add_command

    def raising_after_add(memo, command, **kwargs):  # noqa: ANN001, ANN003
        result = original(memo, command, **kwargs)
        if getattr(flag, "armed", False):
            flag.value = True  # 結果を受け取った後、読み取りを呼ぶ直前に立つ
        return result

    monkeypatch.setattr(flow, "add_command", raising_after_add)
    outcome = w.run(should_stop=flag)
    assert_withheld_for_the_stop(w, outcome, "df -h")
    assert sent_commands(w.device) == ["hostname", "uname -a", "df -h"]


def test_a_gate_stop_that_ends_a_step_that_was_sent_leaves_the_same_record(worlds):
    # 送った手が「人に渡した」形（パスワードの入力を求められた）で終わり、同じ時に中止・手動への切り替えの印が立った
    brain = Brain(plans=[plan("df -h"), sufficient()])
    flag = Flag()
    w = worlds(brain=brain, scripts=scripts(**{"df -h": {"output": "x\r\n"}}))
    behavior = w.device.behaviors["df -h"]

    def asks_for_a_password(device, line, marker):  # noqa: ANN001
        flag.value = True
        device.say(line + "\r\nPassword: ")

    behavior.handler = asks_for_a_password
    outcome = w.run(should_stop=flag)
    assert_withheld_for_the_stop(w, outcome, "df -h")


def assert_interrupted_without_a_withheld_record(w, outcome) -> None:
    """もともと読み取りに渡さない形の手：「中止のため読み取りに渡さなかった」は書かない。読み取りは呼ばれず、終わりは 130。"""
    assert_interrupted(w, outcome)
    assert w.of("output_withheld") == []
    assert not any(flow.WITHHELD_BY_STOP in str(row) for row in w.records())
    assert "read_output" not in w.brain.parts() and "report" not in w.brain.parts()
    assert w.of("memo_added") == []


def test_a_step_that_ended_as_send_unknown_with_the_stop_signal_leaves_no_withheld_record(worlds):
    flag = Flag()

    def lose_connection(device, line, marker):  # noqa: ANN001
        flag.value = True
        device.say(line + "\r\n")
        device.end()

    w = worlds(brain=Brain(plans=[plan("df -h"), sufficient()]), scripts=scripts(**{"df -h": {"handler": lose_connection}}))
    outcome = w.run(should_stop=flag)
    assert_interrupted_without_a_withheld_record(w, outcome)
    assert sent_commands(w.device).count("df -h") == 1  # 送り直さない


def test_a_step_after_which_the_prompt_changed_with_the_stop_signal_leaves_no_withheld_record(worlds):
    flag = Flag()

    def changes_prompt(device, line, marker):  # noqa: ANN001
        flag.value = True
        device.say(line + "\r\nx\r\n" + signal(marker, 0) + "other-sw02# ")

    w = worlds(brain=Brain(plans=[plan("su-ish"), sufficient()]), scripts=scripts(**{"su-ish": {"handler": changes_prompt}}))
    outcome = w.run(should_stop=flag)
    assert_interrupted_without_a_withheld_record(w, outcome)
    assert [step for step in outcome.steps if step.command == "su-ish" and step.run_status == "changed"]  # 送った手が「変わった」で終わった形だった


def test_a_step_whose_end_could_not_be_confirmed_with_the_stop_signal_leaves_no_withheld_record(worlds, monkeypatch):
    flag = Flag()
    w = worlds(brain=Brain(plans=[plan("df -h"), sufficient()]), profile=flow_profile(base_info=("hostname",)), scripts=scripts())
    real = flow.run_step
    state = {"n": 0}

    def run_step(gate, link, step, *, management=None):  # noqa: ANN001
        state["n"] += 1
        if state["n"] == 1:
            return real(gate, link, step, management=management)  # 基本情報は本物
        flag.value = True
        sent = (LineOutcome(raw="df -h", text="df -h", marker_id=None, skip_reason=None, ticket="sent"),)
        return RunResult(RunStatus.UNCERTAIN, "core1", lines=sent, output="x", llm=LlmFlag(True))

    monkeypatch.setattr(flow, "run_step", run_step)
    outcome = w.run(should_stop=flag)
    assert state["n"] == 2
    assert_interrupted_without_a_withheld_record(w, outcome)


def test_a_step_that_was_not_sent_leaves_no_withheld_record_when_it_is_stopped(worlds):
    flag = Flag()

    def cancelled(question):  # noqa: ANN001
        flag.value = True
        return None

    human = FakeHuman(approval=cancelled)
    brain = Brain(plans=[plan("systemctl restart nginx")], judge={"systemctl restart nginx": "unknown"})
    w = worlds(brain=brain, human=human, scripts=scripts(**{"systemctl restart nginx": {"output": ""}}))
    outcome = w.run(should_stop=flag)
    assert_interrupted(w, outcome)
    assert w.of("output_withheld") == []  # 送っていない手には、渡さなかった出力が無い
    assert "read_output" not in brain.parts()


def test_a_step_that_finishes_before_the_signal_is_read_as_before(worlds):
    brain = Brain(plans=[plan("df -h"), sufficient()])
    w = worlds(brain=brain, scripts=scripts(**{"df -h": {"output": "x\r\n"}}))
    outcome = w.run(should_stop=Flag(False))
    assert outcome.exit_code == 0 and "read_output" in brain.parts()
    assert w.of("output_withheld") == [] and w.of("memo_added")


def test_the_base_info_steps_are_not_read_by_the_llm_so_the_stop_stays_as_before(worlds):
    w = worlds(brain=Brain(), scripts=scripts())
    flag = Flag()
    stop_while_sending(w, flag, "hostname")
    outcome = w.run(should_stop=flag)
    assert_interrupted(w, outcome)
    assert w.of("output_withheld") == []  # 基本情報は LLM を使わない決まった手順。次の1手の前に止まるだけ
    assert sent_commands(w.device) == ["hostname"]
