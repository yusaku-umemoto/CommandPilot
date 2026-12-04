"""判定役（ADR-0030。REQ-38）：一覧に当たらない行を、ゲートが差し込み口の判定役に「読み取りか」聞く。偽の判定役を使う（LLM には触れない）。値は架空。"""

from __future__ import annotations

import inspect
from dataclasses import fields
from pathlib import Path

import pytest

from commandpilot.cli import render_gate
from commandpilot.safety.audit import AuditLog
from commandpilot.safety.classify import Category
from commandpilot.safety.gate import binding, port, record
from commandpilot.safety.gate.gate import SendGate
from commandpilot.safety.gate.read_judge import (
    FAIL_EXCEPTION,
    FAIL_LIMIT,
    FAIL_NOT_SENT,
    ReadJudge,
    ReadJudgment,
)
from commandpilot.safety.gate.run_result import RunStatus
from commandpilot.safety.gate.step import Step
from commandpilot.safety.gate.waiting import WaitSettings
from commandpilot.settings.config import ApprovalStage, ApprovalUnit
from commandpilot.tools.run_step import run_step
from tests.safety.gate.fake_device import FakeDevice
from tests.safety.gate.run_support import FAST_LONG, FakeRecord, World, fast_config
from tests.safety.gate.support import (
    FakeClock,
    FakeHuman,
    counter_ids,
    default_rules,
    make_world,
    sample_devices,
    screen,
    step,
)

MANUAL, SEMI, AUTO = ApprovalStage.MANUAL, ApprovalStage.SEMI_AUTO, ApprovalStage.AUTO
R, C, D, U = Category.READ, Category.CHANGE, Category.DANGER, Category.UNKNOWN
MODEL = "fake-model-1"
REASON = "名前と引数から、表示だけと言える"


class FakeJudge:
    """偽の判定役。呼ばれた引数（コマンドの文と機種）を ``calls`` に残す。``answers`` はコマンド → 答え（無ければ ``default``）。"""

    def __init__(self, default=None, answers: dict | None = None, raises: Exception | None = None) -> None:
        self.default = default if default is not None else self.read()
        self.answers = answers or {}
        self.raises = raises
        self.calls: list[tuple[str, str]] = []

    @staticmethod
    def read(reason: str = REASON) -> ReadJudgment:
        return ReadJudgment("read", reason, model=MODEL, part_version="1")

    def judge(self, command: str, os_kind: str) -> ReadJudgment:
        self.calls.append((command, os_kind))
        if self.raises is not None:
            raise self.raises
        return self.answers.get(command, self.default)


def make_gate(judge, *, stage=SEMI, human=None):
    human = human if human is not None else FakeHuman()
    protected, config = make_world(stage=stage)
    gate = SendGate(
        rules=default_rules(), protected=protected, config=config, human=human, clock=FakeClock(), id_factory=counter_ids(), task_id="task-1",
        read_judge=judge,
    )
    return gate, human


def evaluate(gate, command, device="core1", prompt="core-sw01#", **kw):
    return gate.evaluate(step(command, device), screen(prompt, **kw))


def make_run_world(tmp_path: Path, judge, *, stage=SEMI, human=None, prompt="core-sw01# ") -> World:
    device = FakeDevice(prompt=prompt, kind="telnet")
    human = human if human is not None else FakeHuman()
    protected, base = make_world(stage=stage, devices=sample_devices())
    config = fast_config(stage=stage)
    rec = FakeRecord()
    audit = AuditLog(tmp_path / "audit" / "audit.jsonl", entrance="cli")
    clock = FakeClock()
    gate = SendGate(
        rules=default_rules(), protected=protected, config=config, human=human, clock=clock, id_factory=counter_ids(), task_id=rec.task_id,
        record=rec, audit=audit, waiting=WaitSettings(poll_seconds=0.01, long_stall_seconds=FAST_LONG, snapshot_seconds=2.0), read_judge=judge,
    )
    return World(device, gate, human, rec, tmp_path / "audit" / "audit.jsonl", audit, clock, protected, config)


@pytest.fixture
def run_world(tmp_path):
    worlds: list[World] = []

    def make(judge, **kw):
        world = make_run_world(tmp_path, judge, **kw)
        worlds.append(world)
        return world

    yield make
    for world in worlds:
        world.device.close()


# ---- 読み取りと答えたとき ----


def test_a_read_answer_makes_the_line_a_read_that_is_sent_without_asking_in_semi_auto():
    judge = FakeJudge()
    gate, human = make_gate(judge)
    result = evaluate(gate, "lsns")
    assert result.ready and human.approvals_asked == 0
    (line,) = result.lines
    assert line.category is R and line.judge_eligible is False and line.opaque is False
    assert line.llm_judgment is not None and line.llm_judgment.reason == REASON and line.llm_judgment.model == MODEL
    assert line.llm_judgment.part == "read_judge" and line.llm_judgment.part_version == "1"
    assert any(reason.section == "LLM の判定" for reason in line.reasons)
    assert judge.calls == [("lsns", "linux")]
    assert result.to_dict()["lines"][0]["llm_judgment"]["model"] == MODEL


def test_a_read_answer_is_sent_without_asking_in_auto_too():
    gate, human = make_gate(FakeJudge(), stage=AUTO)
    assert evaluate(gate, "lsns").ready and human.approvals_asked == 0


def test_a_read_in_manual_still_needs_an_ok_even_if_the_judge_says_read():
    gate, human = make_gate(FakeJudge(), stage=MANUAL)
    result = evaluate(gate, "lsns")
    assert result.ready and human.approvals_asked == 1
    assert result.lines[0].llm_judgment is not None  # 印は付く（OK が要る理由は段階）


def test_a_sudo_n_line_and_a_pipe_to_a_filter_are_judged_by_the_command_text():
    judge = FakeJudge()
    gate, _ = make_gate(judge)
    assert evaluate(gate, "sudo -n lsns").lines[0].category is R
    assert evaluate(gate, "lsns | grep x").lines[0].category is R
    assert [command for command, _ in judge.calls] == ["sudo -n lsns", "lsns | grep x"]


def test_a_batch_judges_each_line_and_the_output_lines_of_a_run_are_recorded(run_world):
    judge = FakeJudge()
    w = run_world(judge)
    w.device.script("lsns", output="4026531835 cgroup\r\n")
    w.device.script("ls", output="a\r\n")
    result = w.run(step(["lsns", "ls"]))
    assert result.status is RunStatus.FINISHED and w.human.approvals_asked == 0
    assert judge.calls == [("lsns", "linux")]  # ls は一覧で読み取り。聞かない


# ---- 答えが読み取りでないとき ----

NOT_READ = [
    ReadJudgment("change", "ファイルを書き換える", model=MODEL),
    ReadJudgment("unknown", "何をするか分からない", model=MODEL),
    ReadJudgment.failed("failed", "答えが決まった形でない"),
    ReadJudgment.failed(FAIL_NOT_SENT),
    ReadJudgment.failed(FAIL_LIMIT),
]


@pytest.mark.parametrize("answer", NOT_READ)
def test_a_not_read_answer_keeps_the_line_unknown_and_asks_in_semi_auto(answer):
    gate, human = make_gate(FakeJudge(answer))
    result = evaluate(gate, "lsns")
    assert result.ready and human.approvals_asked == 1
    (line,) = result.lines
    assert line.category is U and line.llm_judgment is None and line.judge_eligible is True


@pytest.mark.parametrize("answer", NOT_READ)
def test_a_not_read_answer_follows_the_must_approve_unknown_in_auto(answer):
    gate, human = make_gate(FakeJudge(answer), stage=AUTO)
    result = evaluate(gate, "lsns")
    assert human.approvals_asked == 1 and result.lines[0].category is U
    assert "must_unknown" in result.approval.reason_codes


@pytest.mark.parametrize("answer", NOT_READ)
def test_a_not_read_answer_needs_an_ok_in_manual(answer):
    gate, human = make_gate(FakeJudge(answer), stage=MANUAL)
    evaluate(gate, "lsns")
    assert human.approvals_asked == 1


def test_a_judge_that_raises_or_returns_a_wrong_shape_is_unknown():
    gate, human = make_gate(FakeJudge(raises=RuntimeError("boom")))
    result = evaluate(gate, "lsns")
    assert result.lines[0].category is U and human.approvals_asked == 1

    class Wrong:
        def judge(self, command, os_kind):
            return "read"  # 形の違う答え

    gate, human = make_gate(Wrong())
    result = evaluate(gate, "lsns")
    assert result.lines[0].category is U and human.approvals_asked == 1


def test_a_read_judgment_cannot_carry_a_failure_and_must_be_a_known_answer():
    with pytest.raises(ValueError):
        ReadJudgment("read", "x", failure="failed")
    with pytest.raises(ValueError):
        ReadJudgment("maybe", "x")
    assert ReadJudgment("read", "x").is_read and not ReadJudgment.failed(FAIL_EXCEPTION).is_read


def test_the_judge_never_moves_a_line_down_from_change_or_danger_or_up_from_unknown_to_change():
    judge = FakeJudge(ReadJudgment("change", "変更", model=MODEL))
    gate, _ = make_gate(judge, stage=AUTO)
    assert evaluate(gate, "lsns").lines[0].category is U  # 「変更」と言われても わからない のまま


# ---- 使い回し ----


def test_the_same_sentence_is_remembered_within_one_gate():
    judge = FakeJudge()
    gate, _ = make_gate(judge)
    evaluate(gate, "lsns")
    evaluate(gate, "lsns")
    evaluate(gate, "  lsns  ")  # 前後の空白は同じ文
    assert judge.calls == [("lsns", "linux")]
    assert evaluate(gate, "lsns").lines[0].category is R


def test_a_not_read_answer_is_remembered_too_but_a_failure_is_not():
    judge = FakeJudge(ReadJudgment("unknown", "分からない", model=MODEL))
    gate, _ = make_gate(judge)
    evaluate(gate, "lsns")
    evaluate(gate, "lsns")
    assert len(judge.calls) == 1
    failing = FakeJudge(ReadJudgment.failed("failed"))
    gate, _ = make_gate(failing)
    evaluate(gate, "lsns")
    evaluate(gate, "lsns")
    assert len(failing.calls) == 2


def test_each_gate_remembers_on_its_own_not_across_tasks():
    judge = FakeJudge()
    first, _ = make_gate(judge)
    second, _ = make_gate(judge)
    evaluate(first, "lsns")
    evaluate(second, "lsns")
    assert len(judge.calls) == 2


def test_the_reuse_is_written_in_the_record(run_world):
    judge = FakeJudge()
    w = run_world(judge)
    w.device.script("lsns", output="x\r\n")
    w.run(step("lsns"))
    w.run(step("lsns"))
    first, second = w.record.of("read_judged")
    assert first["reused"] is False and second["reused"] is True
    assert len(judge.calls) == 1


# ---- 呼ばれない場合 ----


def test_no_judge_is_called_for_a_device_whose_folder_has_no_llm_permission():
    judge = FakeJudge()
    gate, human = make_gate(judge)
    result = evaluate(gate, "lsns", device="lab1", prompt="LAB-SW01#")
    assert judge.calls == [] and result.lines[0].category is U and human.approvals_asked == 1


def test_no_judge_is_called_for_an_adhoc_connection():
    judge = FakeJudge()
    gate, human = make_gate(judge)
    result = gate.evaluate(step("lsns", "no-such-device", adhoc=True), screen("anywhere#"))
    assert judge.calls == [] and result.lines[0].category is U and human.approvals_asked == 1


def test_no_judge_means_the_line_stays_unknown():
    gate, human = make_gate(None)
    result = evaluate(gate, "lsns")
    assert result.lines[0].category is U and human.approvals_asked == 1


def test_no_judge_is_called_when_the_prompt_has_a_mode():
    judge = FakeJudge()
    gate, _ = make_gate(judge)
    result = gate.evaluate(step("lsns"), screen("core-sw01(config)#"))
    assert judge.calls == []
    assert result.lines[0].category is U or result.stop is not None


def test_no_judge_is_called_when_the_screen_check_fails():
    judge = FakeJudge()
    gate, _ = make_gate(judge)
    result = gate.evaluate(step("lsns"), screen("core-sw01#", typing=True))
    assert judge.calls == [] and not result.ready


@pytest.mark.parametrize(
    "command",
    [
        "./check.sh",
        "source ~/.bashrc",
        ". ./env.sh",
        "eval ls",
        'bash -c "ls"',
        "python3 -c 'print(1)'",
        "make",
        "npm run build",
        "xargs rm < list",
        "nohup ls",
        "rm -rf /",
        "touch x",
        "cat /etc/shadow",
        "lsns > x",
        "lsns; ls",
        "$(lsns)",
        "lsns &",
        "tail -f /var/log/messages",
        "ls",
    ],
)
def test_a_line_that_may_not_ask_the_judge_never_reaches_it(command):
    judge = FakeJudge()
    gate, _ = make_gate(judge)
    evaluate(gate, command)
    assert judge.calls == []


# 決定者の答え（2回目のレビュー）で足した形と、網の目の決まり：どれも「わからない」で、判定役に回らない
WIDENED = [
    "time rm -rf /",
    "command reboot",
    "doas reboot",
    "su -c reboot",
    "busybox reboot",
    "chroot / rm -rf /",
    "strace rm -rf /",
    "find . -exec rm {} \\;",
    "bash script.sh",
    "python3 x.py",
    "fish -c 'ls'",
    "php -r 'echo 1;'",
    "tmux ls",
    "pwsh -Command ls",
    "ionice -c3 cat f",
    "stdbuf -oL cat f",
    "taskset 1 ls",
    "fooctl rm -rf /",
    "fooctl /usr/sbin/reboot",
    "lsns reboot",
]


@pytest.mark.parametrize("command", WIDENED)
def test_a_widened_form_never_reaches_the_judge_and_stays_unknown_or_heavier(command):
    for stage in (SEMI, AUTO):
        judge = FakeJudge()
        gate, human = make_gate(judge, stage=stage)
        result = evaluate(gate, command)
        assert judge.calls == []
        assert result.lines[0].category in (U, Category.DANGER), command
        assert result.lines[0].llm_judgment is None
        assert human.approvals_asked == 1  # 半自動でも自動でも、人の承認が要る


def test_a_line_that_the_list_does_not_know_still_goes_to_the_judge_after_the_widening():
    judge = FakeJudge()
    gate, human = make_gate(judge)
    # REQ-63：シェルが変わるコマンド（bash・python など）は、--version だけの形も判定役に回さず人の承認にする（厳しくする向き）。ここでは、一覧に無い別の名前で確かめる
    for command in ("lsns", "lsns --version"):
        result = evaluate(gate, command)
        assert result.ready and result.lines[0].category is Category.READ and result.lines[0].llm_judgment is not None
    assert [call[0] for call in judge.calls] == ["lsns", "lsns --version"] and human.approvals_asked == 0


def test_a_shell_change_command_is_never_sent_to_the_judge_even_for_version():
    judge = FakeJudge()
    gate, human = make_gate(judge)
    result = evaluate(gate, "bash --version")
    assert judge.calls == [] and result.lines[0].category is Category.UNKNOWN and human.approvals_asked == 1


def test_the_approval_question_shows_the_danger_word_of_the_net():
    judge = FakeJudge()
    gate, human = make_gate(judge)
    evaluate(gate, "fooctl rm -rf /")
    (question,) = human.of_type(port.ApprovalQuestion)
    assert question.lines[0].danger_words == ("rm",)
    assert "危険のコマンド名が後ろにある：rm" in render_gate.render_approval(question)


@pytest.mark.parametrize("command", ["./check.sh", "source ~/.bashrc", "eval ls", "make", "xargs rm < list", "nohup ls"])
def test_an_opaque_line_stays_unknown_and_asks_in_every_stage(command):
    for stage in (SEMI, AUTO, MANUAL):
        judge = FakeJudge()
        gate, human = make_gate(judge, stage=stage)
        result = evaluate(gate, command)
        assert result.lines[0].category is U and result.lines[0].opaque is True
        assert human.approvals_asked == 1 and judge.calls == []


# ---- 判定役が受け取るもの ----


def test_the_judge_receives_only_the_command_and_the_os_kind():
    assert [name for name in inspect.signature(ReadJudge.judge).parameters if name != "self"] == ["command", "os_kind"]
    judge = FakeJudge()
    gate, _ = make_gate(judge)
    evaluate(gate, "lsns")
    ((command, os_kind),) = judge.calls
    assert (command, os_kind) == ("lsns", "linux")


def test_the_gate_has_no_way_to_hand_in_a_judgement():
    names = lambda func: [p for p in inspect.signature(func).parameters]  # noqa: E731
    forbidden = {"judgment", "judgement", "verdict", "classification", "category", "approved", "read_judgment"}
    for func in (SendGate.evaluate, SendGate.run, run_step):
        assert not forbidden & set(names(func)), func
    assert names(SendGate.evaluate) == ["self", "step", "screen", "management"]
    assert names(SendGate.run) == ["self", "step", "link", "management"]
    assert names(run_step) == ["gate", "link", "step", "management"]
    assert not forbidden & {f.name for f in fields(Step)}
    assert [p for p in names(SendGate.__init__) if "judg" in p] == ["read_judge"]  # 口だけ。判定の結果ではない


# ---- 作業記録・承認の画面・承認のハッシュ ----


def test_the_record_has_read_judged_before_gate_judged_with_masked_fields(run_world):
    judge = FakeJudge(ReadJudgment("read", "token=abc123abc123abc123 は出さない", model=MODEL, part_version="1"))
    w = run_world(judge)
    w.device.script("lsns", output="x\r\n")
    result = w.run(step("lsns"))
    assert result.status is RunStatus.FINISHED
    kinds = w.record.kinds()
    assert kinds.index(record.READ_JUDGED) < kinds.index(record.JUDGED) < kinds.index("command_sending")
    (row,) = w.record.of("read_judged")
    assert row["verdict"] == "read" and row["model"] == MODEL and row["part"] == "read_judge" and row["part_version"] == "1"
    assert row["command"] == "lsns" and row["reused"] is False and row["failure"] is None and row["list_candidate"] is True
    (judged,) = w.record.of("gate_judged")
    entry = judged["lines"][0]
    assert entry["category"] == "read" and entry["opaque"] is False and entry["llm_judgment"]["model"] == MODEL
    assert w.record.of("approval_asked") == []


def test_a_not_read_answer_is_recorded_and_is_not_a_list_candidate(run_world):
    w = run_world(FakeJudge(ReadJudgment("change", "変更する", model=MODEL)))
    w.device.script("lsns", output="x\r\n")
    w.run(step("lsns"))
    (row,) = w.record.of("read_judged")
    assert row["verdict"] == "change" and row["list_candidate"] is False
    assert w.record.of("gate_judged")[0]["lines"][0]["llm_judgment"] is None
    assert len(w.record.of("approval_asked")) == 1


def test_a_failure_is_recorded_with_its_kind(run_world):
    w = run_world(FakeJudge(raises=RuntimeError("boom")))
    w.device.script("lsns", output="x\r\n")
    w.run(step("lsns"))
    (row,) = w.record.of("read_judged")
    assert row["verdict"] == "unknown" and row["failure"] == FAIL_EXCEPTION and row["list_candidate"] is False


def test_the_gate_judged_row_of_an_opaque_line_says_so(run_world):
    w = run_world(FakeJudge())
    w.device.script("./check.sh", output="x\r\n")
    w.run(step("./check.sh"))
    assert w.record.of("read_judged") == []
    assert w.record.of("gate_judged")[0]["lines"][0]["opaque"] is True


def test_a_run_stops_without_sending_when_the_judged_event_cannot_be_written(run_world):
    w = run_world(FakeJudge())
    w.record.fail_kinds = {"read_judged"}
    w.device.script("lsns", output="x\r\n")
    result = w.run(step("lsns"))
    assert result.status is RunStatus.STOPPED and w.device.link.lines == []
    assert result.stop.code == "record_unwritable"


def test_the_approval_question_carries_opaque_and_the_judgement():
    human = FakeHuman()
    gate, _ = make_gate(FakeJudge(), stage=MANUAL, human=human)
    evaluate(gate, "lsns")
    (question,) = human.of_type(port.ApprovalQuestion)
    (view,) = question.lines
    assert view.llm_judgment and MODEL in view.llm_judgment and REASON in view.llm_judgment and view.opaque is False
    text = render_gate.render_approval(question)
    assert "LLM の判定" in text and REASON in text

    human = FakeHuman()
    gate, _ = make_gate(FakeJudge(), human=human)
    evaluate(gate, "./check.sh")
    (question,) = human.of_type(port.ApprovalQuestion)
    assert question.lines[0].opaque is True and question.lines[0].llm_judgment == ""
    text = render_gate.render_approval(question)
    assert "中身の見えない実行" in text and "LLM の判定" not in text


def test_the_approval_hash_changes_when_the_judgement_changes_the_classification():
    gate_read, _ = make_gate(FakeJudge())
    gate_unknown, _ = make_gate(FakeJudge(ReadJudgment("unknown", "?", model=MODEL)))
    read_line = evaluate(gate_read, "lsns").lines
    unknown_line = evaluate(gate_unknown, "lsns").lines
    assert read_line[0].category is R and unknown_line[0].category is U

    def digest(lines):
        return binding.binding_hash(device="core1", hostname="core-sw01.example.local", commands=("lsns",), lines=lines, stage=SEMI,
                                    unit=ApprovalUnit.PER_STEP)

    assert digest(read_line) != digest(unknown_line)
    assert digest(read_line) == digest(evaluate(make_gate(FakeJudge())[0], "lsns").lines)
