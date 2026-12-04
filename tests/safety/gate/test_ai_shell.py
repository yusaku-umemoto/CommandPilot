"""AI 用のシェル（まっさらな sh）：立ち上げ・確かめ・外へ出た・人が打った後・終わり（REQ-63）。値は架空。偽の機器は sh のまねで答える。"""

from __future__ import annotations

import inspect
import re

import pytest

from commandpilot.safety.gate import ai_shell, port, reasons
from commandpilot.safety.gate.ai_shell import AiShell, launch_text, parse_check
from commandpilot.safety.gate.run_result import RunStatus
from commandpilot.settings.config import ApprovalStage
from tests.safety.gate.support import FakeHuman, step
from tests.terminal.fakes import wait_until

NONCE = "0a1b2c3d"


def shell_world(make_device_world, **options):
    options.setdefault("ai_shell", {})
    return make_device_world(**options)


def shell_of(w) -> AiShell:
    return w.extra["ai_shell"]


# ---- 文の形 ----


def test_every_word_of_the_launch_line_is_quoted():
    text = launch_text(NONCE)
    assert text == (
        "'/usr/bin/env' '-i' \"HOME=$HOME\" \"TERM=$TERM\" 'LANG=C.UTF-8' 'PAGER=cat' 'SYSTEMD_PAGER=cat' "
        f"'PATH=/usr/sbin:/usr/bin:/sbin:/bin' 'CP_NONCE={NONCE}' 'PS1=CPSH{NONCE}$ ' '/bin/sh' '-i'"
    )
    # 語（空白で区切った並び。PS1 の値の中の空白は引用符の中）はすべて引用符で始まる
    words = re.findall(r"""(?:'[^']*'|"[^"]*")""", text)
    assert " ".join(words) == text


def test_the_exec_form_quotes_exec_too_and_the_inherit_form_has_no_env_i():
    assert launch_text(NONCE, exec_form=True).startswith("'exec' '/usr/bin/env' '-i'")
    inherited = launch_text(NONCE, inherit_env=True)
    assert "'-i' \"HOME" not in inherited and "'PATH=" not in inherited and "'-u' 'ENV' '-u' 'BASH_ENV'" in inherited
    assert inherited.endswith(f"'CP_NONCE={NONCE}' 'PS1=CPSH{NONCE}$ ' '/bin/sh' '-i'")
    assert launch_text(NONCE, program="/bin/env").startswith("'/bin/env' '-i'")


@pytest.mark.parametrize("nonce", ["", "abc", "0a1b2c3dd", "0a1b2c3'", "0a1b2c3 ", "GGGGGGGG"])
def test_the_launch_line_takes_only_an_eight_digit_hex_number(nonce):
    with pytest.raises(ValueError):
        launch_text(nonce)


def test_only_the_two_env_places_are_allowed():
    with pytest.raises(ValueError):
        launch_text(NONCE, program="/tmp/env")


def test_the_public_surface_takes_no_string_from_outside():
    """公開の口（作るときを除く）に、文字列の引数は無い。送る文は、このファイルの決まった形だけから作る。"""
    for name in ("start", "before_step", "close", "report", "left_outside"):
        for parameter in list(inspect.signature(getattr(AiShell, name)).parameters.values())[1:]:
            assert "str" not in str(parameter.annotation), (name, parameter)
    public = {name for name, member in inspect.getmembers(AiShell) if not name.startswith("_") and callable(member)}
    assert public == {"start", "before_step", "close", "report", "left_outside"}


def test_the_fixed_sentences_are_only_the_four_forms():
    assert ai_shell.EXIT_TEXT == "'exit'"
    assert ai_shell.CHECK_TEXT == "printf '%s%s %s\\n' CP_ OK \"$CP_NONCE $(readlink /proc/$$/exe 2>/dev/null)\"; alias"


def test_the_nonce_is_different_every_time_by_default():
    from commandpilot.terminal.completion.marker import new_marker_id

    assert len({new_marker_id() for _ in range(50)}) == 50


# ---- 確かめの読み方 ----


@pytest.mark.parametrize(
    ("output", "problem", "executable"),
    [
        (f"CP_OK {NONCE} /usr/bin/dash\r\n", None, "dash"),
        (f"CP_OK {NONCE} /bin/busybox\r\n", None, "busybox"),
        (f"CP_OK {NONCE} \r\n", None, None),  # /proc が無い
        (f"CP_OK {NONCE}\r\n", None, None),
        (f"CP_OK ffffffff /usr/bin/dash\r\n", ai_shell.PROBLEM_NONCE, None),
        (f"CP_OK {NONCE} /usr/bin/dash\r\nalias ls='ls --color'\r\n", ai_shell.PROBLEM_ALIAS, "dash"),
        (f"CP_OK {NONCE} /usr/bin/zsh\r\n", ai_shell.PROBLEM_SHELL, "zsh"),
        (f"CP_OK {NONCE} /bin/csh\r\n", ai_shell.PROBLEM_SHELL, "csh"),
        ("", ai_shell.PROBLEM_NO_ANSWER, None),
        ("sh: 1: readlink: not found\r\n", ai_shell.PROBLEM_NO_ANSWER, None),
    ],
)
def test_reading_the_check_output(output, problem, executable):
    assert parse_check(output, NONCE) == (problem, executable)


# ---- 立ち上げと確かめ ----


def test_the_shell_is_launched_and_checked_before_the_first_step(make_device_world):
    w = shell_world(make_device_world)
    report = shell_of(w).start()
    assert report.started and report.problem is None and report.form == ai_shell.FORM_CLEAN
    assert w.device.prompt.startswith("CPSH") and w.device.prompt.endswith("$ ")
    launch, check = w.device.link.fixed
    assert launch == launch_text(w.device.sh_nonces[0]) and "CP_ OK" in check
    state = shell_of(w).state
    assert state.active and state.nonce == w.device.sh_nonces[0] and w.link.prompt.base == f"CPSH{state.nonce}"
    assert w.link.has_turn is False  # 番は返してある
    started, checked = w.record.of("ai_shell_started"), w.record.of("ai_shell_checked")
    assert len(started) == 1 and started[0]["text"] == launch and started[0]["nonce"] == state.nonce
    assert len(checked) == 1 and checked[0]["passed"] is True


def test_the_fixed_sentences_are_not_gate_events_and_not_counted_as_sends(make_device_world):
    w = shell_world(make_device_world)
    shell_of(w).start()
    assert w.record.of("command_sending") == [] and w.record.of("command_sent") == [] and w.record.of("command_proposed") == []
    w.device.script("uname -a", output="Linux\r\n")
    result = w.run(step("uname -a"))
    assert result.status is RunStatus.FINISHED
    assert len(w.record.of("command_sent")) == 1  # AI の1手だけ
    assert w.device.link.lines == ["uname -a ; printf '\\033]7701;commandpilot-end;00000001;%d\\007' $?"]


def test_the_fixed_sentences_stay_in_the_terminal_log(make_device_world):
    w = shell_world(make_device_world)
    before = w.link.log_position()[1]
    shell_of(w).start()
    assert w.link.log_position()[1] >= before  # 端末ログ（受け取った文字）は進む。AI の送信の口を通って、そのまま残る
    sent = "".join(w.device.link.raw)
    assert "'/usr/bin/env' '-i'" in sent and "CP_ OK" in sent


def test_the_steps_run_inside_the_shell_and_a_read_needs_no_approval_in_semi_auto(make_device_world):
    w = shell_world(make_device_world)
    shell_of(w).start()
    w.device.script("ls /var/log", output="syslog\r\n")
    result = w.run(step("ls /var/log"))
    assert result.status is RunStatus.FINISHED and "syslog" in result.output
    assert w.human.approvals_asked == 0
    assert result.target_after is not None and result.target_after.status == "match"  # 中にいる間も、接続先の確認は「合わない」にならない


def test_the_target_check_uses_the_result_before_the_launch_while_inside(make_device_world):
    w = shell_world(make_device_world)
    shell_of(w).start()
    w.device.script("ls", output="a\r\n")
    judged = w.gate.evaluate(step("ls"), w.link.screen_state())
    assert judged.ready and judged.target is not None and judged.target.status == "match"
    assert w.human.of_type(port.TargetMismatchQuestion) == []


def test_the_env_program_falls_back_to_bin_env_once(make_device_world):
    w = shell_world(make_device_world)
    w.device.sh_env_paths = {"/bin/env"}
    report = shell_of(w).start()
    assert report.started
    assert [line.split(" ", 1)[0] for line in w.device.link.fixed[:2]] == ["'/usr/bin/env'", "'/bin/env'"]
    assert w.record.of("ai_shell_started")[0]["result"] == "finished" and w.record.of("ai_shell_started")[1]["result"] == "shell_changed"


def test_when_env_is_missing_in_both_places_it_stops_after_two_tries(make_device_world):
    w = shell_world(make_device_world)
    w.device.sh_env_paths = set()
    report = shell_of(w).start()
    assert not report.started and report.problem == ai_shell.PROBLEM_LAUNCH
    assert len(w.device.link.fixed) == 2  # それ以上は送らない
    assert w.device.prompt == "core-sw01# "


@pytest.mark.parametrize(
    ("setup", "problem"),
    [
        (lambda d: setattr(d, "sh_nonce_override", "deadbeef"), ai_shell.PROBLEM_NONCE),
        (lambda d: setattr(d, "sh_alias_output", "alias ll='ls -l'\r\n"), ai_shell.PROBLEM_ALIAS),
        (lambda d: setattr(d, "sh_exe", "/usr/bin/zsh"), ai_shell.PROBLEM_SHELL),
        (lambda d: setattr(d, "sh_no_check_answer", True), ai_shell.PROBLEM_NO_ANSWER),
    ],
    ids=["nonce", "alias", "unknown-shell", "no-answer"],
)
def test_a_failed_check_makes_every_step_a_human_approval_even_for_reads(make_device_world, setup, problem):
    w = shell_world(make_device_world)
    setup(w.device)
    report = shell_of(w).start()
    assert not report.started and report.problem == problem and not shell_of(w).state.active
    checked = w.record.of("ai_shell_checked")
    assert checked and checked[-1]["passed"] is False and checked[-1]["reason"] == problem
    w.device.script("ls", output="a\r\n")
    result = w.run(step("ls"))
    assert result.status is RunStatus.FINISHED and w.human.approvals_asked == 1  # 読み取りでも承認を聞く。止めはしない
    question = w.human.of_type(port.ApprovalQuestion)[0]
    assert problem in question.ai_shell_note and any("すべてのコマンドが承認必須" in reason for reason in question.need_reasons)


def test_a_shell_without_proc_passes_with_an_empty_name(make_device_world):
    w = shell_world(make_device_world)
    w.device.sh_exe = ""
    assert shell_of(w).start().started


def test_the_semi_auto_stop_covers_only_this_task(make_device_world):
    w = shell_world(make_device_world)
    w.device.sh_alias_output = "alias x='y'\r\n"
    shell_of(w).start()
    assert shell_of(w).state.manual_reason is not None
    w.device.sh_alias_output = ""
    again = AiShell(w.link, record_sink=w.record, waiting=w.gate._waiting, stall_seconds=0.05)
    w.device.script("exit", output="")
    # 次の作業（別の AiShell）は、もう一度立ち上げて確かめる
    assert again.state.manual_reason is None


def test_a_mismatched_host_does_not_launch_and_all_steps_need_approval(make_device_world):
    w = shell_world(make_device_world, prompt="other-sw99# ")
    report = shell_of(w).start()
    assert not report.started and report.problem == ai_shell.PROBLEM_TARGET
    assert w.device.link.fixed == [] and w.device.prompt == "other-sw99# "


def test_load_rc_on_does_not_launch_or_check(make_device_world):
    w = shell_world(make_device_world, ai_shell={"load_rc": True})
    report = shell_of(w).start()
    assert report.form == ai_shell.FORM_RC and not report.started and report.problem is None and report.load_rc
    assert w.device.link.fixed == [] and not shell_of(w).state.active
    w.device.script("ls", output="a\r\n")
    result = w.run(step("ls"))
    assert result.status is RunStatus.FINISHED and w.human.approvals_asked == 0  # シェルの設定を読み込むだけでは、全部人の承認にはならない


def test_the_inherit_env_form_checks_in_the_same_three_ways(make_device_world):
    w = shell_world(make_device_world, ai_shell={"inherit_env": True})
    report = shell_of(w).start()
    assert report.started and report.form == ai_shell.FORM_INHERIT_ENV and report.inherit_env
    assert "'-i' \"HOME" not in w.device.link.fixed[0] and "'-u' 'ENV'" in w.device.link.fixed[0]
    w2 = shell_world(make_device_world, ai_shell={"inherit_env": True})
    w2.device.sh_alias_output = "alias a='b'\r\n"
    assert not shell_of(w2).start().started


def test_a_network_device_does_not_launch():
    from commandpilot.settings.devices import model
    from tests.safety.gate.support import make_device

    cisco = make_device("r1", ("本番",), platform="cisco-ios", shell="other")
    linux_other = make_device("l1", ("本番",), shell="other")
    linux = make_device("l2", ("本番",))
    assert not ai_shell.shell_applies(cisco) and not ai_shell.shell_applies(linux_other) and ai_shell.shell_applies(linux)
    assert model.effective_shell(cisco) == "other"
    for shell in ("bash", "zsh", "sh", "busybox"):
        assert ai_shell.shell_applies(make_device("x", ("本番",), shell=shell))


def test_the_launch_waits_for_the_new_prompt_before_the_check(make_device_world):
    w = shell_world(make_device_world)
    shell_of(w).start()
    assert w.device.link.all_lines[0].startswith("'/usr/bin/env'") and "CP_ OK" in w.device.link.all_lines[1]


# ---- 調査の間：外へ出た ----


def test_leaving_the_shell_stops_semi_auto_for_the_rest_of_the_task(make_device_world):
    w = shell_world(make_device_world)
    shell_of(w).start()
    w.device.script("ssh other", handler=lambda d, line, marker: d.say(line + "\r\nlogin\r\nuser@other:~$ "))
    w.device.script("ls", output="a\r\n")
    # シェルが変わるコマンドは、まず承認が要る
    result = w.run(step("ls"))
    assert result.status is RunStatus.FINISHED and w.human.approvals_asked == 0
    w.device.script("pwd", prompt="user@other:~$ ", output="/\r\n")
    shell_of(w).state.mark_left("手で外へ出た")  # 外へ出たとみなした後
    answered = w.run(step("pwd"))
    assert w.human.approvals_asked == 1 and answered.status in (RunStatus.FINISHED, RunStatus.CHANGED, RunStatus.UNCERTAIN)


def test_a_prompt_that_is_not_the_shell_prompt_after_a_step_is_outside(make_device_world):
    w = shell_world(make_device_world)
    shell_of(w).start()
    w.device.script("uname", output="Linux\r\n", prompt="user@other:~$ ")  # 送った後に、プロンプトが別のものになった
    w.run(step("uname"))
    state = shell_of(w).state
    assert not state.inside and not state.active and state.manual_reason == ai_shell.LEFT_OUTSIDE
    assert len(w.record.of("ai_shell_left")) == 1
    w.device.script("pwd", output="/\r\n")
    again = w.run(step("pwd"))
    assert again.status is RunStatus.STOPPED and again.stop is not None and again.stop.code == reasons.NOT_AT_PROMPT  # 別のプロンプトなので、人に渡す
    assert w.device.link.lines[-1].startswith("uname")  # pwd は送っていない


def test_the_shell_prompt_is_remembered_as_the_prompt(make_device_world):
    w = shell_world(make_device_world)
    shell_of(w).start()
    prompt = w.link.prompt
    assert prompt.base == f"CPSH{shell_of(w).state.nonce}" and "$" in prompt.terminators


# ---- 人が打った後 ----


def test_after_the_human_typed_inside_the_shell_it_is_relaunched_with_exec(make_device_world):
    w = shell_world(make_device_world)
    shell_of(w).start()
    first = shell_of(w).state.nonce
    w.device.script("ls", output="a\r\n")
    w.run(step("ls"))
    w.device.script("echo hi", output="hi\r\n")
    w.session_keys = w.device.session.send_keys("echo hi\r")
    w.device.settle()
    assert wait_until(lambda: w.link.human_sends >= 1, 3)
    # 機器の答え（人が打った行への出力とプロンプト）が画面に届き終わってから、次の1手へ進む（途中だと、答えの一部が立ち上げ直しの待ちに混ざる）
    assert wait_until(lambda: any(line.strip() == "hi" for line in w.device.screen.snapshot(1).lines), 3)
    w.device.settle()
    before = len(w.device.link.fixed)
    result = w.run(step("ls"))
    assert result.status is RunStatus.FINISHED
    fixed = w.device.link.fixed[before:]
    assert fixed[0].startswith("'exec' '/usr/bin/env'") and "CP_ OK" in fixed[1]
    state = shell_of(w).state
    assert state.nonce != first and state.active
    assert w.device.sh_stack == ["core-sw01# "]  # 入れ子にならない
    assert w.human.approvals_asked == 0


def test_without_human_typing_the_shell_is_not_relaunched(make_device_world):
    w = shell_world(make_device_world)
    shell_of(w).start()
    w.device.script("ls", output="a\r\n")
    w.run(step("ls"))
    w.run(step("ls"))
    assert len(w.device.link.fixed) == 2


def test_after_the_human_left_the_shell_and_came_back_to_the_original_prompt_it_starts_over(make_device_world):
    w = shell_world(make_device_world)
    shell_of(w).start()
    first = shell_of(w).state.nonce

    def human_exit(device, line, marker):  # noqa: ANN001
        device.prompt = device.sh_stack.pop()
        device.say(line + "\r\n" + device.prompt)

    w.device.script("exit", handler=human_exit)
    w.device.script("ls", output="a\r\n")
    w.device.session.send_keys("exit\r")
    w.device.settle()
    assert wait_until(lambda: w.link.human_sends >= 1 and w.device.prompt == "core-sw01# ", 3)
    w.device.settle()
    result = w.run(step("ls"))
    assert result.status is RunStatus.FINISHED
    state = shell_of(w).state
    assert state.active and state.nonce != first
    assert w.device.link.fixed[2].startswith("'/usr/bin/env'")  # exec ではなく、最初からのやり直し
    assert w.device.sh_stack == ["core-sw01# "]


def test_when_the_human_entered_another_shell_the_screen_check_hands_over(make_device_world):
    w = shell_world(make_device_world)
    shell_of(w).start()
    w.device.script("su", handler=lambda d, line, marker: d.say(line + "\r\nroot@other:~# "))
    w.device.session.send_keys("su\r")
    w.device.settle()
    assert wait_until(lambda: w.link.human_sends >= 1 and "root@other" in w.device.screen.snapshot(1).lines[w.device.screen.snapshot(1).cursor_row], 3)
    before = len(w.device.link.fixed)
    result = w.run(step("ls"))
    assert len(w.device.link.fixed) == before  # 立ち上げ直さない（人に渡す）
    assert result.status is RunStatus.STOPPED and result.stop is not None


# ---- 作業の終わり ----


def test_closing_sends_exit_and_remembers_the_original_prompt_again(make_device_world):
    w = shell_world(make_device_world)
    shell_of(w).start()
    original = shell_of(w).state.original_prompt
    report = shell_of(w).close()
    assert not report.stuck and report.banner is None and w.device.prompt == "core-sw01# "
    assert w.device.link.fixed[-1] == "'exit'"
    assert w.link.prompt.base == original.base == "core-sw01"
    exits = w.record.of("ai_shell_exit")
    assert len(exits) == 1 and exits[0]["result"] == "exited" and exits[0]["sent"] is True
    assert not shell_of(w).state.inside


def test_closing_without_a_shell_sends_nothing(make_device_world):
    w = shell_world(make_device_world, ai_shell={"load_rc": True})
    shell_of(w).start()
    report = shell_of(w).close()
    assert w.device.link.all_lines == [] and not report.stuck


def test_closing_does_not_send_exit_after_a_manual_switch(make_device_world):
    w = shell_world(make_device_world)
    shell_of(w).start()
    assert w.link.take_turn()
    w.link.switch_to_manual()  # 人が手動に切り替えた
    report = shell_of(w).close()
    assert report.stuck and report.banner == ai_shell.BANNER_STUCK == "AI 用シェルを実行中です。exit で元のシェルに戻ります"
    assert w.device.link.fixed[-1] != "'exit'" and report.nonce == shell_of(w).state.nonce
    exits = w.record.of("ai_shell_exit")
    assert exits[-1]["result"] == "stuck" and exits[-1]["sent"] is False


def test_closing_does_not_send_exit_while_the_human_has_unsent_typing(make_device_world):
    w = shell_world(make_device_world)
    shell_of(w).start()
    w.device.session.send_keys("ech")  # 打ちかけ
    w.device.settle()
    assert wait_until(lambda: w.device.session.has_unsent_typing or "ech" in w.device.screen.snapshot(1).lines[w.device.screen.snapshot(1).cursor_row], 3)
    report = shell_of(w).close()
    assert report.stuck and w.device.link.fixed[-1] != "'exit'"


def test_closing_when_the_command_never_ends_leaves_a_banner(make_device_world):
    w = shell_world(make_device_world)
    shell_of(w).start()
    w.device.script("sleep 999", chunks=["sleep 999\r\n"])  # 終わらない（プロンプトに戻らない）
    w.run(step("sleep 999", mode=None) if False else step("sleep 999"))  # 待たずに終わらせるため、人が長い停止で「人が操作する」を選ぶ（既定）
    report = shell_of(w).close()
    assert report.stuck and report.banner == ai_shell.BANNER_STUCK


def test_a_leftover_shell_is_replaced_with_exec_only_when_the_screen_has_that_prompt(make_device_world):
    first = shell_world(make_device_world)
    shell_of(first).start()
    nonce = shell_of(first).state.nonce
    # 抜けられずに残った（画面は CPSH<乱数>$）。次の作業（新しい GateLink・AiShell）は、同じ乱数のときだけ exec の形にする
    from commandpilot.safety.gate.link import GateLink

    first.device.gate_link.close()  # 受け手は1つだけ：前の作業のつなぎを外してから、次の作業のつなぎを作る
    link = GateLink(first.device.session, screen=first.device.screen, log=first.device.log, snapshot_seconds=2.0)
    again = AiShell(link, record_sink=first.record, waiting=first.gate._waiting, stall_seconds=0.05, device="core1",
                    hostname="core-sw01.example.local", leftover=nonce, nonce_factory=lambda: "b1b2b3b4")
    assert again.start().started
    assert first.device.link.fixed[-2].startswith("'exec' '/usr/bin/env'")
    assert first.device.sh_stack == ["core-sw01# "]
    link.close()


def test_an_unknown_prompt_that_only_looks_alike_never_uses_exec(make_device_world):
    w = shell_world(make_device_world, prompt="CPSHffffffff$ ")
    from commandpilot.safety.gate.link import GateLink

    w.device.gate_link.close()
    link = GateLink(w.device.session, screen=w.device.screen, log=w.device.log, snapshot_seconds=2.0)
    shell = AiShell(link, record_sink=w.record, waiting=w.gate._waiting, stall_seconds=0.05, device="core1", hostname=None, leftover="0a0a0a0a",
                    nonce_factory=lambda: "c1c2c3c4")
    shell.start()
    assert w.device.link.fixed and not w.device.link.fixed[0].startswith("'exec'")
    link.close()


# ---- 承認の表（全部人の承認） ----


@pytest.mark.parametrize("stage", [ApprovalStage.SEMI_AUTO, ApprovalStage.AUTO])
def test_the_manual_reason_asks_in_every_stage(make_device_world, stage):
    w = shell_world(make_device_world, stage=stage)
    w.device.sh_alias_output = "alias a='b'\r\n"
    shell_of(w).start()
    w.device.script("ls", output="a\r\n")
    w.run(step("ls"))
    assert w.human.approvals_asked == 1
    assert w.human.of_type(port.ApprovalQuestion)[0].need_reasons[0].startswith("AI 用シェルを使えないため")


def test_a_declined_approval_still_stops_when_the_shell_is_unusable(make_device_world):
    w = shell_world(make_device_world, human=FakeHuman(approval=port.ApprovalChoice.DECLINE))
    w.device.sh_alias_output = "alias a='b'\r\n"
    shell_of(w).start()
    result = w.run(step("ls"))
    assert result.stop is not None and result.stop.code == reasons.DECLINED and w.device.link.lines == []


def test_closing_after_leaving_the_shell_sends_no_exit_and_leaves_the_banner(make_device_world):
    w = shell_world(make_device_world)
    shell_of(w).start()
    w.device.script("uname", output="Linux\r\n", prompt="user@other:~$ ")  # 外へ出た
    w.run(step("uname"))
    assert not shell_of(w).state.inside
    before = len(w.device.link.all_lines)
    report = shell_of(w).close()
    assert report.stuck and report.banner == ai_shell.BANNER_STUCK and report.nonce == shell_of(w).state.nonce
    assert len(w.device.link.all_lines) == before  # 外のシェルへは何も送らない


def _human_exit(device, line, marker):  # noqa: ANN001
    device.prompt = device.sh_stack.pop()
    device.say(line + "\r\n" + device.prompt)


def test_closing_after_the_human_exited_between_steps_shows_no_banner_and_sends_nothing(make_device_world):
    w = shell_world(make_device_world)
    shell_of(w).start()
    w.device.script("exit", handler=_human_exit)
    w.device.session.send_keys("exit\r")
    w.device.settle()
    assert wait_until(lambda: w.link.human_sends >= 1 and w.device.prompt == "core-sw01# ", 3)
    w.device.settle()
    before = len(w.device.link.all_lines)
    report = shell_of(w).close()
    assert not report.stuck and report.banner is None and report.nonce is None
    assert len(w.device.link.all_lines) == before  # 自分のログインのシェルへ exit を送らない
    assert w.link.prompt.base == "core-sw01" and not shell_of(w).state.inside
    exits = w.record.of("ai_shell_exit")
    assert exits[-1]["result"] == "already_outside" and exits[-1]["sent"] is False


def test_closing_after_an_approved_exit_step_shows_no_banner(make_device_world):
    w = shell_world(make_device_world, stage=ApprovalStage.SEMI_AUTO)
    shell_of(w).start()
    w.device.script("exit", handler=_human_exit)
    w.run(step("exit"))  # 人が承認して、元のシェルへ戻った
    assert w.human.approvals_asked == 1 and w.device.prompt == "core-sw01# "
    assert not shell_of(w).state.inside and shell_of(w).state.left_reason is not None
    before = len(w.device.link.all_lines)
    report = shell_of(w).close()
    assert not report.stuck and report.banner is None
    assert len(w.device.link.all_lines) == before and w.link.prompt.base == "core-sw01"
    assert shell_of(w).state.left_reason is None


def test_closing_inside_a_nested_clean_shell_that_returns_to_a_shell_prompt_keeps_the_banner(make_device_world):
    w = shell_world(make_device_world)
    shell_of(w).start()
    nonce = shell_of(w).state.nonce

    def nested(device, line, marker):  # noqa: ANN001  人が入れ子の sh を起動した（PS1 を引き継いで、同じプロンプトのまま）
        device.sh_stack.append(device.prompt)
        device.say(line + "\r\n" + device.prompt)

    w.device.script("sh", handler=nested)
    w.device.session.send_keys("sh\r")
    w.device.settle()
    assert wait_until(lambda: w.link.human_sends >= 1 and len(w.device.sh_stack) == 2, 3)
    w.device.settle()
    report = shell_of(w).close()
    assert w.device.link.fixed[-1] == "'exit'"  # 1回 exit を送った
    assert report.stuck and report.banner == ai_shell.BANNER_STUCK and report.nonce == nonce  # まだ AI 用のシェルの中（入れ子の外側）
    assert w.record.of("ai_shell_exit")[-1]["result"] == "stuck" and w.record.of("ai_shell_exit")[-1]["sent"] is True


def test_after_an_exec_relaunch_inside_a_nested_shell_exit_returning_to_another_shell_prompt_is_not_a_success(make_device_world):
    w = shell_world(make_device_world)
    shell_of(w).start()
    first = shell_of(w).state.nonce

    def nested(device, line, marker):  # noqa: ANN001
        device.sh_stack.append(device.prompt)
        device.say(line + "\r\n" + device.prompt)

    w.device.script("sh", handler=nested)
    w.device.script("ls", output="a\r\n")
    w.device.session.send_keys("sh\r")
    w.device.settle()
    assert wait_until(lambda: w.link.human_sends >= 1 and len(w.device.sh_stack) == 2, 3)
    w.device.settle()
    assert w.run(step("ls")).status is RunStatus.FINISHED  # 人が打った後なので、exec で立ち上げ直す
    second = shell_of(w).state.nonce
    assert second != first and w.device.link.fixed[-2].startswith("'exec'")
    report = shell_of(w).close()  # exit で、外側の別の CPSH のプロンプトに戻る
    assert report.stuck and report.banner == ai_shell.BANNER_STUCK and report.nonce == first


def test_a_change_in_the_middle_of_the_task_is_told_through_the_callback(make_device_world):
    # 外へ出たとみなしたとき・人が打った後に立ち上げ直したときは、段階の名前（left・restart）と様子を知らせる
    told: list[tuple[str, ai_shell.AiShellReport]] = []
    w = shell_world(make_device_world, ai_shell={"on_change": lambda phase, report: told.append((phase, report))})
    shell_of(w).start()
    assert told == []  # 始めの知らせは、start の戻り値で受ける
    w.device.script("ls", output="a\r\n")
    w.device.session.send_keys("echo hi\r")
    w.device.settle()
    assert wait_until(lambda: w.link.human_sends >= 1, 3)
    w.run(step("ls"))
    assert [phase for phase, _ in told] == ["restart"] and told[0][1].started
    w.device.script("uname", output="Linux\r\n", prompt="user@other:~$ ")
    w.run(step("uname"))
    assert [phase for phase, _ in told] == ["restart", "left"]
    assert told[1][1].problem == ai_shell.LEFT_OUTSIDE and not told[1][1].started


def test_a_failed_callback_does_not_stop_the_task(make_device_world):
    def broken(phase, report):  # noqa: ANN001
        raise RuntimeError("画面の知らせが失敗")

    w = shell_world(make_device_world, ai_shell={"on_change": broken})
    shell_of(w).start()
    w.device.script("uname", output="Linux\r\n", prompt="user@other:~$ ")
    w.run(step("uname"))
    assert not shell_of(w).state.inside and shell_of(w).state.manual_reason == ai_shell.LEFT_OUTSIDE
