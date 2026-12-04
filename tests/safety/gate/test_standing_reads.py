"""「常に承認」：送信ゲートでの効き方・申し出・答え・作業記録（REQ-63）。値は架空。偽の機器は sh のまねで答える。"""

from __future__ import annotations

import pytest

from tests.dev_tree import dev_tree_only

from commandpilot.safety.gate import port
from commandpilot.safety.gate.run_result import RunStatus
from commandpilot.settings.config import ApprovalStage
from commandpilot.settings.devices import model
from commandpilot.settings.devices.model import AlwaysApprove, AlwaysApproveSource
from tests.safety.gate.support import FakeHuman, sample_devices, step

STATUS = AlwaysApprove(("appctl", "status"), rest=True)
EXACT = AlwaysApprove(("mytool", "show", "state"), rest=False)
CORE = ("本番", "コア")


def devices_with(*entries: AlwaysApprove, at: tuple[str, ...] = CORE, must_unknown: bool = False, load_rc: bool = False):
    """必ず承認の「わからない」を既定でオフにした機器一覧（既定は常に承認が効く形）。``entries`` を ``at`` のフォルダに覚えさせる。"""
    devices = sample_devices(root_must=None if must_unknown else {model.APPROVE_UNKNOWN: False})
    devices.folder(at).always_approve = tuple(entries)
    if load_rc:
        devices.folder(("本番",)).ai_shell_load_rc = True
    return devices


@pytest.fixture
def world(make_device_world):
    """``make(*entries, stage=…, shell=…, **options)`` で、AI 用のシェルを立ち上げた世界を作る。"""

    def make(*entries: AlwaysApprove, shell: bool = True, at=CORE, must_unknown: bool = False, load_rc: bool = False, **options):
        options.setdefault("ai_shell", {"load_rc": load_rc})
        w = make_device_world(devices=devices_with(*entries, at=at, must_unknown=must_unknown, load_rc=load_rc), **options)
        if shell:
            w.extra["ai_shell"].start()
        return w

    return make


def sent(w) -> list[str]:
    return [line.split(" ;")[0] for line in w.device.link.lines]


# ---- 当たる・当たらない ----


def test_the_same_leading_words_are_sent_without_approval_and_other_words_are_asked(world):
    w = world(STATUS)
    w.device.script("appctl status nginx", output="active\r\n")
    w.device.script("appctl stop nginx", output="")
    first = w.run(step("appctl status nginx"))
    assert first.status is RunStatus.FINISHED and w.human.approvals_asked == 0
    assert first.gate.lines[0].standing is not None and first.gate.lines[0].standing.words == ("appctl", "status")
    second = w.run(step("appctl stop nginx"))
    assert second.status is RunStatus.FINISHED and w.human.approvals_asked == 1  # 聞き直す
    assert sent(w) == ["appctl status nginx", "appctl stop nginx"]


def test_a_matched_line_is_a_read_so_semi_auto_and_auto_send_it_and_manual_asks(world):
    for stage, asked in ((ApprovalStage.SEMI_AUTO, 0), (ApprovalStage.AUTO, 0), (ApprovalStage.MANUAL, 1)):
        w = world(STATUS, stage=stage)
        w.device.script("appctl status nginx", output="active\r\n")
        result = w.run(step("appctl status nginx"))
        assert result.status is RunStatus.FINISHED and w.human.approvals_asked == asked, stage


def test_this_line_only_matches_only_the_same_number_of_words(world):
    w = world(EXACT)
    w.device.script("mytool show state", output="ok\r\n")
    w.device.script("mytool show state extra", output="ok\r\n")
    w.run(step("mytool show state"))
    assert w.human.approvals_asked == 0
    w.run(step("mytool show state extra"))
    assert w.human.approvals_asked == 1


def test_a_new_option_after_the_boundary_is_asked_again(world):
    w = world(AlwaysApprove(("appctl", "status"), rest=True, options=("-l",)))
    w.device.script("appctl status nginx -l", output="x\r\n")
    w.device.script("appctl status nginx --no-pager", output="x\r\n")
    w.run(step("appctl status nginx -l"))
    assert w.human.approvals_asked == 0  # 承認のときにあった -l はよい
    w.run(step("appctl status nginx --no-pager"))
    assert w.human.approvals_asked == 1  # 新しい - で始まる語は聞き直す


@pytest.mark.parametrize(
    "command",
    [
        "appctl status nginx > /tmp/out",  # リダイレクト
        "appctl status $(hostname)",  # $( )
        "appctl status nginx ; appctl stop nginx",  # ;
        "appctl status nginx && appctl stop nginx",  # &&
        "appctl status nginx | tee /tmp/x",  # パイプの右が書き込みの道具
    ],
)
def test_marks_and_shell_symbols_still_apply_to_a_matched_prefix(world, command):
    w = world(STATUS)
    w.device.script(command.split(" ;")[0].split(" &&")[0], output="x\r\n")
    judged = w.gate.evaluate(step(command), w.link.screen_state())
    # 部分が当たっても、印・記号・つなぎの決まりが後から効くので、行全体は読み取りにならない（承認が要る・断られる）
    needs_approval = judged.approval is not None and judged.approval.required
    assert needs_approval or judged.stop is not None, command
    assert judged.lines[0].category.value != "read", command


def test_the_secret_file_mark_still_applies_to_a_matched_prefix(world):
    from commandpilot.safety.classify import Mark

    w = world(STATUS)
    w.device.script("appctl status /etc/shadow", output="x\r\n")
    judged = w.gate.evaluate(step("appctl status /etc/shadow"), w.link.screen_state())
    assert Mark.SECRET_FILE in judged.lines[0].marks and judged.llm is not None and not judged.llm.allowed  # 印は今までどおり付き、LLM には渡さない


def test_a_list_name_and_the_new_rules_are_not_affected(world):
    w = world(AlwaysApprove(("alias",), rest=True), AlwaysApprove(("exit",), rest=True), AlwaysApprove(("ls",), rest=True))
    for command in ("alias ll='ls -l'", "exit", "export PATH=/tmp", "trap 'x' EXIT"):
        judged = w.gate.evaluate(step(command), w.link.screen_state())
        assert judged.lines[0].standing is None and judged.approval is not None and judged.approval.required, command
    w.device.script("ls /var", output="a\r\n")
    ls = w.run(step("ls /var"))
    assert ls.gate.lines[0].standing is None  # 一覧の名前は一覧の判定が先


def test_the_pipe_is_judged_part_by_part(world):
    w = world(STATUS)
    w.device.script("appctl status nginx | grep active", output="active\r\n")
    result = w.run(step("appctl status nginx | grep active"))
    assert result.status is RunStatus.FINISHED and w.human.approvals_asked == 0 and result.gate.lines[0].standing is not None


# ---- 効かない場面 ----


def test_outside_the_clean_shell_it_does_not_apply(world):
    w = world(STATUS, shell=False, ai_shell=None)
    w.device.script("appctl status nginx", output="active\r\n")
    result = w.run(step("appctl status nginx"))
    assert result.gate.lines[0].standing is None and w.human.approvals_asked == 1


def test_when_the_check_failed_it_does_not_apply_and_everything_is_asked(world):
    w = world(STATUS, shell=False)
    w.device.sh_alias_output = "alias a='b'\r\n"
    w.extra["ai_shell"].start()
    w.device.script("appctl status nginx", output="active\r\n")
    result = w.run(step("appctl status nginx"))
    assert result.gate.lines[0].standing is None and w.human.approvals_asked == 1


def test_when_the_shell_config_is_loaded_it_does_not_apply(world):
    w = world(STATUS, load_rc=True)
    w.device.script("appctl status nginx", output="active\r\n")
    result = w.run(step("appctl status nginx"))
    assert result.gate.lines[0].standing is None and w.human.approvals_asked == 1
    assert w.device.link.fixed == []  # 立ち上げていない


def test_when_must_approve_unknown_is_on_it_does_not_apply(world):
    w = world(STATUS, must_unknown=True)
    w.device.script("appctl status nginx", output="active\r\n")
    result = w.run(step("appctl status nginx"))
    assert result.gate.lines[0].standing is None and w.human.approvals_asked == 1
    assert w.human.of_type(port.ApprovalQuestion)[0].standing_offer is None  # 申し出も出さない


def test_turning_must_approve_back_on_after_remembering_stops_the_stored_list(make_device_world):
    devices = devices_with(STATUS)
    devices.folder(CORE).must_approve[model.APPROVE_UNKNOWN] = True  # 覚えた後で必ず承認をオンに戻した
    w = make_device_world(devices=devices, ai_shell={})
    w.extra["ai_shell"].start()
    w.device.script("appctl status nginx", output="active\r\n")
    assert w.run(step("appctl status nginx")).gate.lines[0].standing is None
    assert w.human.approvals_asked == 1


def test_the_list_of_a_parent_folder_is_inherited_by_a_child(world):
    w = world(STATUS, at=("本番",))
    w.device.script("appctl status nginx", output="active\r\n")
    result = w.run(step("appctl status nginx"))  # core1 は 本番 > コア
    assert w.human.approvals_asked == 0 and result.gate.lines[0].standing.folder == "本番"


def test_the_standing_reason_is_shown_in_the_line(world):
    w = world(STATUS)
    judged = w.gate.evaluate(step("appctl status nginx"), w.link.screen_state())
    reason = judged.lines[0].reasons[-1].text
    assert "許可リスト" in reason and "本番/コア" in reason and "appctl status" in reason


# ---- 作業記録 ----


def test_the_work_record_has_the_standing_use_and_the_judged_row_has_the_words(world):
    w = world(STATUS)
    w.device.script("appctl status nginx", output="active\r\n")
    w.run(step("appctl status nginx"))
    used = w.record.of("standing_read_used")
    assert len(used) == 1 and used[0]["words"] == ["appctl", "status"] and used[0]["folder"] == "本番/コア"
    assert used[0]["command"] == "appctl status nginx"
    judged = w.record.of("gate_judged")[-1]
    assert judged["lines"][0]["standing"]["words"] == ["appctl", "status"]
    assert w.record.kinds().index("standing_read_used") < w.record.kinds().index("command_sending")


def test_no_standing_event_for_a_line_that_did_not_match(world):
    w = world(STATUS)
    w.device.script("appctl stop nginx", output="")
    w.run(step("appctl stop nginx"))
    assert w.record.of("standing_read_used") == []
    assert w.record.of("gate_judged")[-1]["lines"][0].get("standing") is None


# ---- 申し出 ----


def question_of(w):
    (question,) = w.human.of_type(port.ApprovalQuestion)
    return question


def test_the_offer_has_the_folder_and_the_words_of_the_unknown_part(world):
    w = world()
    w.device.script("appctl status nginx", output="active\r\n")
    w.run(step("appctl status nginx"))
    offer = question_of(w).standing_offer
    assert offer is not None and offer.folder == "本番/コア" and offer.folder_path == CORE and offer.words == ("appctl", "status", "nginx")


def test_the_offer_is_for_the_part_that_is_the_only_unknown_one_in_a_pipe(world):
    w = world()
    w.device.script("appctl status nginx | grep active", output="active\r\n")
    w.run(step("appctl status nginx | grep active"))
    assert question_of(w).standing_offer.words == ("appctl", "status", "nginx")


@pytest.mark.parametrize(
    "command",
    ["appctl status nginx > /tmp/o", "appctl status $(x)", "appctl status a ; appctl status b", "reboot", "rm -rf /tmp/x", "alias a=b", "exit"],
)
def test_no_offer_for_a_line_that_would_not_become_a_read(world, command):
    w = world()
    w.device.script(command, output="x\r\n")
    w.gate.evaluate(step(command), w.link.screen_state())
    questions = w.human.of_type(port.ApprovalQuestion)
    assert all(question.standing_offer is None for question in questions), command


def test_no_offer_for_a_batch_or_for_a_reply(world):
    w = world()
    w.device.script("appctl status a", output="x\r\n")
    w.device.script("appctl status b", output="x\r\n")
    w.run(step(["appctl status a", "appctl status b"]))
    assert all(question.standing_offer is None for question in w.human.of_type(port.ApprovalQuestion))


def test_no_offer_outside_the_clean_shell_or_with_the_shell_config_or_off_folder(world, make_device_world):
    cases = [
        world(shell=False, ai_shell=None),
        world(load_rc=True),
    ]
    for w in cases:
        w.device.script("appctl status nginx", output="x\r\n")
        w.run(step("appctl status nginx"))
        assert all(question.standing_offer is None for question in w.human.of_type(port.ApprovalQuestion))


def test_no_offer_for_an_adhoc_connection(world):
    w = world()
    w.device.script("appctl status nginx", output="x\r\n")
    w.run(step("appctl status nginx", device="adhoc-host", adhoc=True))
    assert all(question.standing_offer is None for question in w.human.of_type(port.ApprovalQuestion))


def test_the_offer_is_shown_in_manual_stage_too(world):
    w = world(stage=ApprovalStage.MANUAL)
    w.device.script("appctl status nginx", output="x\r\n")
    w.run(step("appctl status nginx"))
    assert question_of(w).standing_offer is not None


@pytest.mark.parametrize(
    "command",
    [
        "mytool 'a b'",  # 空白を含む語
        "mytool " + " ".join(f"a{i}" for i in range(16)),  # 17語
        "mytool " + "x" * 201,  # 長すぎる語
    ],
    ids=["space-in-word", "too-many-words", "too-long-word"],
)
def test_no_offer_for_a_line_that_cannot_be_remembered(world, command):
    """覚えられない形の行には、申し出を出さない（出すと、押しても「使えない」の誤りになる）。"""
    w = world()
    w.device.script(command, output="x\r\n")
    w.run(step(command))
    assert w.human.approvals_asked == 1
    assert question_of(w).standing_offer is None


def test_the_offer_is_still_made_for_an_ordinary_line_of_sixteen_words(world):
    command = "mytool " + " ".join(f"a{i}" for i in range(15))
    w = world()
    w.device.script(command, output="x\r\n")
    w.run(step(command))
    assert question_of(w).standing_offer is not None


def test_no_offer_when_the_line_already_matches_the_list(world):
    w = world(STATUS, stage=ApprovalStage.MANUAL)
    w.device.script("appctl status nginx", output="x\r\n")
    w.run(step("appctl status nginx"))
    assert question_of(w).standing_offer is None


# ---- 答え ----


def test_an_always_answer_sends_this_line_and_the_list_is_reread_for_the_next(make_device_world):
    stored: list[AlwaysApproveSource] = []
    humans = FakeHuman()

    def answer(question):
        offer = question.standing_offer
        assert offer is not None
        stored.append(AlwaysApproveSource(offer.folder_path, AlwaysApprove(offer.words[:2], rest=True)))  # 人に聞く口が、保存を終えてから返す
        return port.ApprovalChoice.APPROVE_ALWAYS

    humans.approval = answer
    w = make_device_world(devices=devices_with(), human=humans, ai_shell={}, standing_reads=lambda device: tuple(stored))
    w.extra["ai_shell"].start()
    w.device.script("appctl status nginx", output="active\r\n")
    w.device.script("appctl status sshd", output="active\r\n")
    first = w.run(step("appctl status nginx"))
    assert first.status is RunStatus.FINISHED and humans.approvals_asked == 1
    granted = [row for row in w.record.of("approval_granted") if row.get("standing_saved")]
    assert len(granted) == 1 and granted[0]["by"] == "human"
    audit = [row for row in w.audit_rows() if row["kind"] == "command_approval"]
    assert audit and audit[-1]["payload"]["approved"] is True
    second = w.run(step("appctl status sshd"))  # 読み直した一覧で、承認なしで送る
    assert second.status is RunStatus.FINISHED and humans.approvals_asked == 1
    assert w.record.of("standing_read_used")[-1]["words"] == ["appctl", "status"]


def test_a_failure_to_reread_the_list_means_asking_again(make_device_world):
    def broken(device):
        raise OSError("読めない")

    w = make_device_world(devices=devices_with(STATUS), ai_shell={}, standing_reads=broken)
    w.extra["ai_shell"].start()
    w.device.script("appctl status nginx", output="x\r\n")
    w.run(step("appctl status nginx"))
    assert w.human.approvals_asked == 1  # 聞き直す側＝安全側


@dev_tree_only
def test_the_unattended_and_lab_answerers_never_return_the_always_answer():
    import inspect

    from commandpilot.flows import human as flow_human
    from lab import lab_human

    for module in (flow_human, lab_human):
        assert "APPROVE_ALWAYS" not in inspect.getsource(module), module.__name__
