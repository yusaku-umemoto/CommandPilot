"""実際に送る処理：作業記録の出来事・監査ログ・LLM に渡さない印・「1手を実行」の形（REQ-42）。値は架空。"""

from __future__ import annotations

import inspect

import pytest

from commandpilot.safety.audit import AuditError, AuditLog, verify_audit_log
from commandpilot.safety.gate import port, reasons
from commandpilot.safety.gate import link as link_module
from commandpilot.safety.gate.link import GateLink
from commandpilot.safety.gate.llm_flag import SECRET_FILE
from commandpilot.safety.gate.run_result import RunStatus
from commandpilot.safety.gate.step import Step
from commandpilot.settings.config import ApprovalStage
from commandpilot.tools.run_step import run_step
from tests.safety.gate.support import FakeHuman, step

SECRET_LINE = "enable password 7 0822455D0A16"


# ---- 作業記録 ----


def test_the_events_are_written_in_order_proposal_judgement_approval_sending_sent_output(make_device_world):
    w = make_device_world()
    w.device.script("touch /tmp/x")
    result = w.run(step("touch /tmp/x"))
    assert result.status is RunStatus.FINISHED
    assert w.record.kinds() == [
        "command_proposed", "gate_judged", "approval_asked", "approval_granted", "command_sending", "command_sent", "output_received",
    ]
    assert [row["seq"] for row in w.record.rows] == list(range(1, 8))


def test_a_read_that_needs_no_approval_has_no_approval_events(make_device_world):
    w = make_device_world()
    w.device.script("ls", output="a\r\n")
    w.run(step("ls"))
    assert w.record.kinds() == ["command_proposed", "gate_judged", "command_sending", "command_sent", "output_received"]


def test_the_commands_in_the_record_are_masked_and_the_output_too(make_device_world):
    w = make_device_world()
    w.device.script(f"echo {SECRET_LINE}", output=SECRET_LINE + "\r\n")
    result = w.run(step(f"echo {SECRET_LINE}"))
    assert "0822455D0A16" in result.output  # 結果の出力は、伏せ字の前（関所に渡す前）
    text = str(w.record.rows)
    assert "0822455D0A16" not in text  # 作業記録には、コマンドも出力も、伏せ字の後だけ
    assert "<secret:1>" in w.record.of("output_received")[0]["output"]


def test_the_output_of_a_device_in_a_folder_without_a_llm_permission_is_not_written_only_the_log_position(make_device_world):
    w = make_device_world(prompt="LAB-SW01# ")
    w.device.script("ls", output="a\r\n")
    result = w.run(step("ls", device="lab1"))
    assert result.status is RunStatus.FINISHED and result.llm.allowed is False
    (row,) = w.record.of("output_received")
    assert "output" not in row and row["log_file"] == "log-core1.raw.log" and "log_end" in row  # 端末ログの位置だけ


def test_the_output_of_a_secret_file_command_is_not_written_and_is_not_for_the_llm(make_device_world):
    w = make_device_world()
    w.device.script("cat /etc/shadow", output="root:$6$abc:0:0\r\n")
    result = w.run(step("cat /etc/shadow"))
    assert result.llm.allowed is False and SECRET_FILE in result.llm.reasons
    assert "output" not in w.record.of("output_received")[0]


def test_an_allowed_device_writes_the_output_after_masking(make_device_world):
    w = make_device_world()
    w.device.script("ls", output="a.log\r\n")
    result = w.run(step("ls"))
    assert result.llm.allowed is True and w.record.of("output_received")[0]["output"] == "a.log"


def test_the_precheck_redone_notice_is_written_to_the_task_record_with_task_id_device_and_time(make_device_world):
    w = make_device_world()
    notice = w.gate.precheck_redone("core1")  # やり直しを待つ承認が無いので断られる。知らせの結果は変わらない
    (row,) = w.record.of("precheck_redone")
    assert row["task"] == w.record.task_id and row["device"] == "core1" and row["accepted"] is False
    assert row["at"] == notice.at.isoformat() and row["stop"] == reasons.RECONFIRM_NOT_WAITING


def test_the_precheck_redone_notice_after_a_read_is_accepted_and_recorded(make_device_world):
    w = make_device_world(stage=ApprovalStage.MANUAL)
    w.device.script("ls", output="a\r\n")
    w.device.script("touch /tmp/x")
    assert w.run(step("touch /tmp/x")).status is RunStatus.FINISHED  # 承認 → 送る（承認は消える）
    # 承認だけを取って送らずにおく：別の中身の承認を取り、30分以上たたせる
    w.human.approval = port.ApprovalChoice.APPROVE
    gate_result = w.gate.evaluate(step("touch /tmp/y"), w.link.screen_state())
    assert gate_result.ready
    w.clock.advance(minutes=31)
    assert w.gate.evaluate(step("touch /tmp/y"), w.link.screen_state()).stop.code == reasons.RECONFIRM
    assert w.run(step("ls")).status is RunStatus.FINISHED  # 読み取りが終わる
    notice = w.gate.precheck_redone("core1")
    assert notice.accepted is True
    assert w.record.of("precheck_redone")[-1]["accepted"] is True


# ---- 監査ログ ----


def test_the_approval_and_the_decline_are_audited_with_hash_and_classes_but_no_command_text(make_device_world):
    w = make_device_world(human=FakeHuman(approval=[port.ApprovalChoice.APPROVE, port.ApprovalChoice.DECLINE]))
    w.device.script("touch /tmp/secret-name-x")
    ok = w.run(step("touch /tmp/secret-name-x"))
    declined = w.run(step("touch /tmp/secret-name-y"))
    assert ok.status is RunStatus.FINISHED and declined.stop.code == reasons.DECLINED
    approvals = [row for row in w.audit_rows() if row["kind"] == "command_approval"]
    assert [row["payload"]["approved"] for row in approvals] == [True, False]
    first = approvals[0]["payload"]
    assert first["device"] == "core1" and first["hostname"] == "core-sw01.example.local" and first["subject"] == "command"
    assert first["stage"] == "semi_auto" and first["unit"] == "per_step" and first["lines"] == ["change"] and first["batch"] is False
    assert len(first["binding_hash"]) == 64 and approvals[0]["task_id"] == w.record.task_id and approvals[0]["entrance"] == "cli"
    raw = w.audit_path.read_text("utf-8")
    assert "secret-name" not in raw and "touch" not in raw  # コマンドの文は、監査ログに入れない


def test_the_audit_log_verifies_after_the_run(make_device_world):
    w = make_device_world()
    w.device.script("touch /tmp/x")
    w.run(step("touch /tmp/x"))
    result = verify_audit_log(w.audit_path)
    assert result.status == "ok" and result.records == 3  # 接続先の確認（送る前）・承認・接続先の確認（送った後）


def test_an_approval_cannot_be_written_from_the_pilot_call_entrance_but_a_target_check_can(tmp_path):
    log = AuditLog(tmp_path / "audit.jsonl", entrance="pilot_call")
    log.record("target_checked", device="core1", result="match", phase="before", prompt_host="core-sw01", registered_host="core-sw01")
    with pytest.raises(AuditError) as caught:
        log.record(
            "command_approval", device="core1", hostname=None, binding_hash="a" * 64, approved=True, stage="semi_auto", unit="per_step",
            lines=["change"], subject="command", batch=False, must_off=[],
        )
    assert caught.value.code == "entrance_not_allowed"


@pytest.mark.parametrize("entrance", ["gui", "cli"])
def test_an_approval_can_be_written_from_the_screen_and_the_cli(tmp_path, entrance):
    log = AuditLog(tmp_path / "audit.jsonl", entrance=entrance)
    record = log.record(
        "command_approval", device="core1", hostname=None, binding_hash="a" * 64, approved=False, stage="manual", unit="per_step",
        lines=["read"], subject="reply", batch=True, must_off=["危険"],
    )
    assert record.payload["approved"] is False and record.entrance == entrance


def test_the_approval_kind_refuses_a_command_text_field(tmp_path):
    log = AuditLog(tmp_path / "audit.jsonl", entrance="cli")
    with pytest.raises(AuditError):
        log.record(
            "command_approval", device="core1", hostname=None, binding_hash="a" * 64, approved=True, stage="manual", unit="per_step",
            lines=["read"], subject="command", batch=False, must_off=[], command="ls",
        )


# ---- 1手を実行 ----

FORBIDDEN = ("approv", "confirm", "yes", "verified", "checked", "consent", "answer", "permit", "authoriz", "granted", "ok")


def test_run_step_has_no_parameter_that_carries_an_approval():
    names = [p.name for p in inspect.signature(run_step).parameters.values()]
    assert names == ["gate", "link", "step", "management"]
    for name in names:
        assert not any(word in name.lower() for word in FORBIDDEN), name
    for parameter in inspect.signature(run_step).parameters.values():
        annotation = str(parameter.annotation)
        assert not any(word in annotation for word in ("ApprovalChoice", "ApprovalQuestion", "Choice", "Answer", "NoAnswer")), annotation


def test_run_step_takes_the_turn_and_always_returns_it(make_device_world):
    w = make_device_world()
    w.device.script("ls", output="a\r\n")
    assert w.device.session.is_ai_turn is False
    seen = []
    original = w.link.send_line

    def spy(text):  # noqa: ANN001, ANN202
        seen.append(w.device.session.is_ai_turn)
        return original(text)

    w.link.send_line = spy  # type: ignore[method-assign]
    w.run(step("ls"))
    assert seen == [True]  # 送るときは AI の番
    assert w.device.session.is_ai_turn is False and w.link.has_turn is False  # 終わったら返している


def test_run_step_does_nothing_when_the_human_already_switched_to_manual(make_device_world):
    w = make_device_world()
    assert w.link.take_turn() is True
    w.device.session.switch_to_manual()
    assert w.link.give_back_turn() is False  # 返す処理は何もしない（人の操作を邪魔しない）
    assert w.device.session.is_ai_turn is False


def test_the_link_has_no_way_to_send_break_dtr_or_rts_and_keeps_the_token_to_itself(make_device_world):
    w = make_device_world()
    names = {name for name in dir(GateLink) if not name.startswith("__")} | {name for name in vars(w.link)}
    assert not any(word in name.lower() for name in names for word in ("break", "dtr", "rts")), sorted(names)
    public = {name for name in dir(GateLink) if not name.startswith("_")}
    assert "token" not in public and not any("token" in name for name in public)
    assert not hasattr(w.gate, "link") and "token" not in str(w.gate.__dict__)  # 合言葉はゲートの本体も、道具も持たない
    assert link_module.GateLink is GateLink
    parameters = inspect.signature(Step).parameters
    assert "token" not in parameters
