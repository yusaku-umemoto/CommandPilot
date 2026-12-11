"""バグ調査（2026-12-09）で見つかった送信ゲートの穴の回帰テスト。偽の機器・偽の人・偽の道を選ぶ部品を使う。値はすべて架空。

- タブ：機器の補完で、分類・承認した文と実行される文が食い違う（コマンドと確認の質問への答えの両方で断る）
- 承認の後の見直しで止まったら、帳面の承認も捨てる（同じ文の出し直しで、人に聞かずに通さない）
- 乗り込みの道を選んだ後、今の機器へ送る直前に見直す
- 判定役に聞くかの「モード」を、分類と同じ見方にそろえる
- 判定だけの呼び出しでも、帳面に書く承認は監査ログに残してから
- 承認の照合値で、確認の質問への答え・乗り込みの行き先を、コマンドの並びと取り違えない
- 中止の印を読めないときは、中止とみなす
- 乗り込みのとき、届いた文字の区切れ目の行だけで「乗り込み元に戻った」と決めない
- 分類の部品が思わぬ例外を出しても、送らずに止まる
"""

from __future__ import annotations

import threading

import pytest

from commandpilot.safety.classify import Category, Classification
from commandpilot.safety.gate import binding, gate as gate_module, link as link_module, port, reasons, record
from commandpilot.safety.gate.first_prompt import CANCELLED, wait_for_first_prompt
from commandpilot.safety.gate.hop import HopEntered, HopSession
from commandpilot.safety.gate.hop_form import HopPlan, HopScope, parse_hop
from commandpilot.safety.gate.hop_route import ACTION_IN_SESSION, ROUTE_IN_SESSION, RouteChoice, RouteInfo, RouteView
from commandpilot.safety.gate.gate import SendGate
from commandpilot.safety.gate.result import GateStatus
from commandpilot.safety.gate.run_result import RunStatus
from commandpilot.safety.gate.step import Step
from commandpilot.settings.config import ApprovalStage, ApprovalUnit
from tests.safety.gate.fake_device import Behavior, FakeDevice
from tests.safety.gate.run_support import FakeRecord, make_run_gate
from tests.safety.gate.support import (
    PROFILE_ID,
    FakeClock,
    FakeHuman,
    counter_ids,
    default_rules,
    make_gate,
    make_world,
    screen,
    step,
)
from tests.safety.gate.test_hop_session import DEST, PASSWORD, PASSWORD_CUE, SRC, SSH_TEXT, WAIT, login_with_password

SEMI, AUTO = ApprovalStage.SEMI_AUTO, ApprovalStage.AUTO


# ---- 1. タブ ----


@pytest.mark.parametrize("command", ["cat /etc/shado\t /dev/null", "find /tmp -delet\t -name x", "ls\t-l"])
def test_a_tab_inside_a_command_is_refused_even_in_auto(command):
    human = FakeHuman()
    gate, _, _ = make_gate(human, stage=AUTO)
    result = gate.evaluate(step(command), screen())
    assert result.status is GateStatus.REFUSED and result.stop.code == reasons.CONTROL_CHARACTERS
    assert "タブ" in result.stop_detail and result.send == () and human.questions == []


def test_a_tab_in_a_batch_line_is_refused():
    gate, _, _ = make_gate(stage=AUTO)
    result = gate.evaluate(step(["ls", "cat /etc/shado\t /dev/null"]), screen())
    assert result.stop.code == reasons.CONTROL_CHARACTERS


def test_a_reply_with_a_tab_cannot_be_made():
    with pytest.raises(ValueError):
        Step("core1", ("reboot",), reply="y\t")


def test_a_reply_with_a_tab_is_refused_by_the_gate_even_if_it_slips_past_the_step():
    gate, human, _ = make_gate(stage=AUTO)
    made = Step("core1", ("reboot",), reply="y")
    object.__setattr__(made, "reply", "y\t")  # 1手の確かめをすり抜けた形でも、ゲートが断る
    result = gate.evaluate(made, screen())
    assert result.status is GateStatus.REFUSED and result.stop.code == reasons.CONTROL_CHARACTERS
    assert "確認の質問への答え" in result.stop_detail and human.questions == []


def test_a_hop_form_with_a_tab_is_not_a_hop():
    assert parse_hop("ssh\tweb01") is None
    assert parse_hop("ssh web01") is not None


def test_a_trailing_tab_is_still_trimmed_like_other_blanks():
    gate, _, _ = make_gate(stage=AUTO)
    result = gate.evaluate(step("ls\t"), screen())
    assert result.ready and result.send[0].raw == "ls"


# ---- 2. 承認の後の見直しで止まったら、承認を捨てる ----


def test_an_approval_stopped_by_the_review_after_it_is_dropped_from_the_ledger(make_device_world):
    calls = {"n": 0}

    def approve_then_pause(question):  # noqa: ANN001, ANN202
        calls["n"] += 1
        if calls["n"] == 1:  # 承認を待っている間に、人が端末ログを一時停止した
            w.link.log_problem = lambda: link_module.LOG_PAUSED  # type: ignore[method-assign]
        return port.ApprovalChoice.APPROVE

    w = make_device_world(human=FakeHuman(approval=approve_then_pause))
    w.device.script("touch /tmp/x")
    first = w.run(step("touch /tmp/x"))
    assert first.status is RunStatus.STOPPED and first.stop.code == reasons.LOG_PAUSED
    assert w.device.link.sent_bytes == b""
    digest = first.gate.approval.binding_hash
    assert digest and w.gate._ledger.status("core1", digest) == binding.NONE
    del w.link.log_problem  # 一時停止を戻す
    second = w.run(step("touch /tmp/x"))
    assert w.human.approvals_asked == 2  # 同じ文の出し直しでも、人に聞き直す
    assert second.status is RunStatus.FINISHED


def test_an_approval_stopped_because_the_turn_was_released_is_dropped(make_device_world):
    def approve_and_release(question):  # noqa: ANN001, ANN202
        w.link.give_back_turn()  # 承認を待っている間に、人が手動に切り替えた
        return port.ApprovalChoice.APPROVE

    w = make_device_world(human=FakeHuman(approval=approve_and_release))
    w.device.script("touch /tmp/x")
    result = w.run(step("touch /tmp/x"))
    assert result.status is RunStatus.STOPPED and result.stop.code == reasons.NO_TURN
    assert w.gate._ledger.status("core1", result.gate.approval.binding_hash) == binding.NONE


# ---- 3. 乗り込みの道を選んだ後、送る直前に見直す ----


class _Router:
    def __init__(self, during) -> None:  # noqa: ANN001
        self.during = during

    def describe(self, plan: HopPlan) -> RouteView:
        return RouteView("直接")

    def choose(self, plan: HopPlan) -> RouteChoice:
        self.during()
        return RouteChoice(ACTION_IN_SESSION, RouteInfo(ROUTE_IN_SESSION))


def _hop_world(tmp_path, during):  # noqa: ANN001, ANN202
    device = FakeDevice(prompt="core-sw01# ", kind="telnet")
    router = _Router(lambda: during(device))
    scope = HopScope(PROFILE_ID, lambda dev: dev.username, router=router)
    world = make_run_gate(device, tmp_path, stage=SEMI, hop=scope)
    return device, world


def test_a_log_pause_while_choosing_the_route_stops_before_sending(tmp_path):
    def pause(device):  # noqa: ANN001, ANN202
        device.gate_link.log_problem = lambda: link_module.LOG_PAUSED

    device, world = _hop_world(tmp_path, pause)
    try:
        result = world.run(step("ssh web01", "core1"))
        assert result.status is RunStatus.STOPPED and result.stop.code == reasons.LOG_PAUSED
        assert device.link.lines == [] and world.record.of(record.SENDING) == []
        assert result.route is not None and result.route.kind == ROUTE_IN_SESSION
    finally:
        device.close()


def test_the_turn_released_while_choosing_the_route_stops_before_sending(tmp_path):
    device, world = _hop_world(tmp_path, lambda device: device.gate_link.give_back_turn())
    try:
        result = world.run(step("ssh web01", "core1"))
        assert result.status is RunStatus.STOPPED and result.stop.code == reasons.NO_TURN
        assert device.link.lines == []
    finally:
        device.close()


def test_the_in_session_route_still_sends_when_nothing_changed(tmp_path):
    device, world = _hop_world(tmp_path, lambda device: None)
    device.script("ssh -l admin 192.0.2.20", output="admin@192.0.2.20's password: ", marker=False, prompt="")
    try:
        result = world.run(step("ssh web01", "core1"))
        assert result.status is RunStatus.HOP_SENT and device.link.lines == ["ssh -l admin 192.0.2.20"]
    finally:
        device.close()


# ---- 4. 判定役に聞くかのモード ----


class _Judge:
    def __init__(self) -> None:
        self.calls: list[str] = []

    def judge(self, command: str, os_kind: str):  # noqa: ANN201
        from commandpilot.safety.gate.read_judge import ReadJudgment

        self.calls.append(command)
        return ReadJudgment("read", "表示だけ", model="fake-model-1", part_version="1")


def test_the_judge_is_not_asked_when_only_the_last_line_shows_a_mode():
    judge = _Judge()
    protected, config = make_world(stage=SEMI)
    gate = SendGate(rules=default_rules(), protected=protected, config=config, human=FakeHuman(), clock=FakeClock(),
                    id_factory=counter_ids(), read_judge=judge)
    shown = screen("core-sw01#", last_line="core-sw01(config)#")
    assert shown.prompt.mode is None and gate_module._prompt_mode(shown) == "config"
    gate.evaluate(step("lsns"), shown)
    assert judge.calls == []


# ---- 5. 判定だけの呼び出しの承認も監査ログに ----


class _Audit:
    def __init__(self, fail: bool = False) -> None:
        self.fail = fail
        self.rows: list[tuple[str, dict]] = []

    def record(self, kind: str, **fields) -> None:  # noqa: ANN003
        if self.fail:
            raise OSError("書けない")
        self.rows.append((kind, fields))


def _evaluate_gate(audit: _Audit):  # noqa: ANN202
    human = FakeHuman(approval=port.ApprovalChoice.APPROVE)
    protected, config = make_world(stage=SEMI)
    gate = SendGate(rules=default_rules(), protected=protected, config=config, human=human, clock=FakeClock(),
                    id_factory=counter_ids(), audit=audit)
    return gate, human


def test_an_approval_in_evaluate_is_written_to_the_audit_log():
    audit = _Audit()
    gate, _ = _evaluate_gate(audit)
    result = gate.evaluate(step("touch /tmp/x"), screen())
    assert result.ready and result.approval.answered_by == "human"
    assert [kind for kind, _ in audit.rows] == ["command_approval"]
    assert audit.rows[0][1]["approved"] is True and audit.rows[0][1]["binding_hash"] == result.approval.binding_hash


def test_an_approval_in_evaluate_that_cannot_be_audited_is_not_kept():
    gate, human = _evaluate_gate(_Audit(fail=True))
    result = gate.evaluate(step("touch /tmp/x"), screen())
    assert result.status is GateStatus.REFUSED and result.stop.code == reasons.AUDIT_UNWRITABLE and result.send == ()
    assert gate._ledger.status("core1", result.approval.binding_hash) == binding.NONE
    gate.evaluate(step("touch /tmp/x"), screen())
    assert human.approvals_asked == 2


# ---- 6. 承認の照合値 ----


def _line(command: str) -> Classification:
    return Classification(command=command, category=Category.DANGER, marks=frozenset(), reasons=())


def _hash(commands, lines, **kw):  # noqa: ANN001, ANN003, ANN202
    return binding.binding_hash(device="core1", hostname="h", commands=commands, lines=lines, stage=SEMI, unit=ApprovalUnit.PER_STEP, **kw)


def test_a_reply_is_not_confused_with_a_line_that_reads_reply():
    lines = (_line("reboot"),)
    assert _hash(("reboot",), lines, reply="y") != _hash(("reboot", "reply:y"), lines)
    assert _hash(("reboot",), lines, reply="") != _hash(("reboot",), lines)


def test_a_hop_destination_is_not_confused_with_a_line_that_reads_hop():
    lines = (_line("ssh web01"),)
    assert _hash(("ssh web01",), lines, hop="web01") != _hash(("ssh web01", "hop:web01"), lines)


def test_a_hash_without_reply_or_hop_keeps_its_old_value():
    lines = (_line("reboot"),)
    assert _hash(("reboot",), lines) == _hash(("reboot",), lines, reply=None, hop=None)


# ---- 7. 中止の印を読めないとき ----


class _Session:
    received_chars = 0
    is_closed = False


def test_a_cancel_flag_that_raises_is_taken_as_cancelled_while_waiting_for_the_first_prompt():
    def broken() -> bool:
        raise RuntimeError("読めない")

    now = [0.0]
    got = wait_for_first_prompt(
        object(), _Session(), timeout=5, quiet=1, poll=0.1, clock=lambda: now[0], sleep=lambda s: now.__setitem__(0, now[0] + s),
        should_cancel=broken,
    )
    assert got == CANCELLED


def test_a_cancel_flag_that_raises_is_taken_as_cancelled_during_a_hop():
    device = FakeDevice(prompt=SRC, kind="telnet")
    try:
        plan = HopPlan("core1", "db01", ("本番",), "linux", "ssh db01", SSH_TEXT, "ssh", True)

        def broken() -> bool:
            raise RuntimeError("読めない")

        session = HopSession(device.gate_link, plan=plan, source_os="linux", dest_os="linux", dest_hostname="db01", should_cancel=broken)
        assert session._cancelled() is True
    finally:
        device.close()


# ---- 8. 乗り込み：区切れ目の行だけで「戻った」と決めない ----


def test_a_banner_line_that_looks_like_the_source_prompt_is_not_taken_as_a_return():
    device = FakeDevice(prompt=SRC, kind="telnet")
    received: list[str] = []
    try:
        def hop_command(dev, line, marker):  # noqa: ANN001, ANN202
            dev.say(line + "\r\nWelcome to db01\r\n" + SRC)  # 行き先のバナーの行が、乗り込み元のプロンプトと同じ形で区切れた

            def rest() -> None:
                dev.say("\r\n" + PASSWORD_CUE)

            def got(password_line: str) -> None:
                received.append(password_line.strip())
                dev.prompt = DEST
                dev.say("\r\n" + DEST)

            dev.next_line = got
            threading.Timer(0.1, rest).start()

        device.behaviors[SSH_TEXT] = Behavior(handler=hop_command)
        plan = HopPlan("core1", "db01", ("本番",), "linux", "ssh db01", SSH_TEXT, "ssh", True)
        session = HopSession(
            device.gate_link, plan=plan, source_os="linux", dest_os="linux", dest_hostname="db01", login=login_with_password(),
            record_sink=FakeRecord(), waiting=WAIT, stall_seconds=0.5, auto_wait_seconds=4.0,
        )
        link = device.gate_link
        link.screen_state()
        assert link.take_turn()
        assert link.send_line(SSH_TEXT).wait(3) == "sent"
        link.give_back_turn()
        result = session.enter()
        assert isinstance(result, HopEntered), result
        assert received == [PASSWORD]
    finally:
        device.close()


# ---- 9. 分類の部品の思わぬ例外 ----


def test_a_classifier_that_raises_stops_without_sending(monkeypatch, make_device_world):
    def broken(*args, **kwargs):  # noqa: ANN002, ANN003, ANN202
        raise RuntimeError("分類の部品の誤り")

    monkeypatch.setattr(gate_module, "classify_batch", broken)
    gate, human, _ = make_gate(stage=AUTO)
    result = gate.evaluate(step("ls"), screen())
    assert result.status is GateStatus.REFUSED and result.send == () and "分類" in result.stop_detail and human.questions == []

    w = make_device_world(stage=AUTO)
    w.device.script("ls")
    run = w.run(step("ls"))
    assert run.status is RunStatus.STOPPED and w.device.link.sent_bytes == b""
