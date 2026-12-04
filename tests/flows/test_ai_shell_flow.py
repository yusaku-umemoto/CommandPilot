"""調査の流れと AI 用のシェル（REQ-63）：立ち上げの位置・終わりの閉じ方・知らせ・設定による違い。偽の端末（sh のまね）＋偽の LLM だけを使う。値は架空。"""

from __future__ import annotations

import pytest

from commandpilot.flows import investigate as flow
from commandpilot.flows import progress as pg
from commandpilot.profiles.loader import load_profile
from commandpilot.safety.gate import ai_shell
from commandpilot.settings.devices import model
from tests.flows.investigate_support import Brain, make_devices, make_flow_world, plan, sent_commands, sufficient
from tests.safety.gate.support import FakeHuman, make_world

SCRIPTS = {
    "hostname": {"output": "web01\r\n"},
    "uname -a": {"output": "Linux web01 6.1.0\r\n"},
    "df -h": {"output": "Filesystem Size\r\n"},
}


@pytest.fixture
def worlds(tmp_path):
    made = []

    def make(*, folder_flags: dict | None = None, **kw):
        kw.setdefault("scripts", SCRIPTS)
        kw.setdefault("brain", Brain(plans=[plan("df -h"), sufficient(1, 2)]))
        world = make_flow_world(tmp_path / f"w{len(made)}", **kw)
        if folder_flags:  # フォルダの設定を足した機器一覧で、効く値を作り直す
            devices = make_devices(platform=kw.get("platform", "linux"), hostname=kw.get("hostname", "core-sw01.example.local"))
            for name, value in folder_flags.items():
                setattr(devices.folder(("本番",)), name, value)
            world.protected, _ = make_world(stage=world.config.safety.approval_stage, devices=devices)
        made.append(world)
        return world

    yield make
    for world in made:
        world.device.close()


def ai_shell_items(w, phase: str | None = None):
    items = w.progress.of(pg.AiShellProgress)
    return [item for item in items if phase is None or item.phase == phase]


def test_the_shell_is_launched_before_the_base_info_and_closed_before_the_report(worlds):
    w = worlds()
    outcome = w.run()
    assert outcome.exit_code == 0 and outcome.end_kind == flow.END_COMPLETED
    kinds = w.kinds()
    order = ["request_received", "ai_shell_started", "ai_shell_checked", "device_info_collected", "plan_made", "ai_shell_exit", "report_issued", "task_finished"]
    positions = [kinds.index(kind) for kind in order]
    assert positions == sorted(positions) and kinds[-1] == "task_finished"
    assert len(w.device.link.fixed) == 3 and w.device.link.fixed[0].startswith("'/usr/bin/env' '-i'") and w.device.link.fixed[-1] == "'exit'"
    assert sent_commands(w.device) == ["hostname", "uname -a", "df -h"]  # 固定の文は、送った手に数えない
    assert w.device.prompt == "core-sw01# " and w.device.sh_stack == []  # 作業の終わりに、元のプロンプトへ戻っている


def test_the_fixed_sentences_are_not_counted_as_hands_or_llm_calls(worlds):
    w = worlds()
    w.run()
    sent = [row["command"] for row in w.of("command_sent")]
    assert sent == ["hostname", "uname -a", "df -h"]  # command_sent は AI の手だけ
    assert len(w.of("command_proposed")) == 3
    assert all("env" not in row["command"] for row in w.of("command_sent"))
    parts = w.brain.parts()
    assert parts.count("read_judge") == 0 and parts.count("intake") == 1  # LLM の呼び出しに、立ち上げ・確かめは入らない
    assert w.of("ai_shell_started")[0]["form"] == "clean" and w.of("ai_shell_checked")[0]["passed"] is True


def test_the_progress_tells_the_start_and_the_end(worlds):
    w = worlds()
    w.run()
    start, end = ai_shell_items(w, "start")[0], ai_shell_items(w, "end")[0]
    assert start.started and start.form == "clean" and start.problem == "" and not start.inherit_env and not start.load_rc
    assert not end.stuck and end.banner == "" and pg.section_of(start) == pg.SECTION_STATE
    assert pg.section_of(w.progress.items[-1]) == pg.SECTION_REPORT  # 進み具合の最後は報告のまま


def test_a_failed_check_makes_every_step_a_human_approval_and_the_flow_still_finishes(worlds):
    w = worlds()
    w.device.sh_alias_output = "alias x='y'\r\n"
    outcome = w.run()
    assert outcome.exit_code == 0
    start = ai_shell_items(w, "start")[0]
    assert not start.started and start.problem == ai_shell.PROBLEM_ALIAS
    assert w.human.approvals_asked >= 3  # 基本情報の2つと案の1つ。読み取りでも承認
    assert w.of("ai_shell_checked")[0]["passed"] is False


def test_a_cisco_device_never_launches_the_shell(worlds):
    w = worlds(platform="cisco-ios", prompt="R1# ", hostname="R1.example.net", profile=load_profile("cisco-ios"),
               scripts={"terminal length 0": {}, "show version": {"output": "Cisco IOS\r\n"}, "show ip interface brief": {"output": "x\r\n"}, "show clock": {"output": "t\r\n"}},
               brain=Brain(plans=[sufficient(1, 2)]))
    w.run()
    assert w.device.link.fixed == [] and w.of("ai_shell_started") == [] and ai_shell_items(w) == []


def test_loading_the_shell_config_does_not_launch_and_is_told(worlds):
    w = worlds(folder_flags={"ai_shell_load_rc": True})
    outcome = w.run()
    assert outcome.exit_code == 0 and w.device.link.fixed == []
    start = ai_shell_items(w, "start")[0]
    assert start.form == ai_shell.FORM_RC and start.load_rc and not start.started and start.problem == ""
    assert w.of("ai_shell_started") == []


def test_inheriting_the_environment_launches_without_env_i_and_is_told(worlds):
    w = worlds(folder_flags={"ai_shell_inherit_env": True})
    w.run()
    start = ai_shell_items(w, "start")[0]
    assert start.started and start.form == ai_shell.FORM_INHERIT_ENV and start.inherit_env
    assert "'-u' 'ENV'" in w.device.link.fixed[0] and "'-i' \"HOME" not in w.device.link.fixed[0]
    assert w.of("ai_shell_started")[0]["inherit_env"] is True and w.of("ai_shell_started")[0]["form"] == "inherit_env"


def test_a_stopped_task_still_closes_the_shell(worlds):
    w = worlds()
    outcome = w.run(should_stop=lambda: bool(w.of("ai_shell_started")))  # シェルに入った後に中止（始める前の中止は、何も送らずに終わる。REQ-93）
    assert outcome.end_kind == flow.END_INTERRUPTED
    assert w.of("ai_shell_exit")[0]["result"] == "exited" and w.device.prompt == "core-sw01# "
    assert w.kinds()[-1] == "task_finished"


def test_a_shell_that_cannot_be_left_is_told_with_the_banner_and_the_nonce(worlds):
    w = worlds()
    w.device.sh_exit_stuck = True
    outcome = w.run()
    assert outcome.exit_code == 0
    end = ai_shell_items(w, "end")[0]
    assert end.stuck and end.banner == "AI 用シェルを実行中です。exit で元のシェルに戻ります" and end.nonce == w.device.sh_nonces[0]
    assert w.of("ai_shell_exit")[0]["result"] == "stuck" and w.device.prompt.startswith("CPSH")


def test_the_next_task_replaces_a_left_over_shell_with_exec_only_for_the_same_nonce(worlds):
    w = worlds(brain=Brain(plans=[plan("df -h"), sufficient(1, 2), plan("df -h"), sufficient(1, 2)]))
    w.device.sh_exit_stuck = True
    w.run()
    nonce = ai_shell_items(w, "end")[0].nonce
    w.device.sh_exit_stuck = False
    w.device.say(w.device.prompt)  # 止まっていたコマンドが終わって、AI 用のシェルのプロンプトが戻った
    w.device.settle()
    before = len(w.device.link.fixed)
    w.run(leftover_ai_shell=nonce)
    assert w.device.link.fixed[before].startswith("'exec' '/usr/bin/env'")
    assert w.device.sh_stack == [] or w.device.sh_stack == ["core-sw01# "]
    assert ai_shell_items(w, "start")[-1].started


def test_a_left_over_nonce_that_does_not_match_the_screen_is_not_used(worlds):
    w = worlds()
    w.run(leftover_ai_shell="0a0a0a0a")  # 画面は元のプロンプト：exec は使わない
    assert not w.device.link.fixed[0].startswith("'exec'")


def test_the_standing_mark_is_in_the_progress_of_the_step(tmp_path):
    from commandpilot.settings.devices.model import AlwaysApprove

    sub = tmp_path / "standing"
    scripts = {**SCRIPTS, "appctl status web": {"output": "ok\r\n"}}
    brain = Brain(plans=[plan("appctl status web"), sufficient(1, 2)], judge={})
    w = make_flow_world(sub, scripts=scripts, brain=brain)
    try:
        devices = make_devices()
        devices.folder(("本番", "コア")).always_approve = (AlwaysApprove(("appctl", "status"), rest=True),)
        devices.folder(("本番", "コア")).must_approve[model.APPROVE_UNKNOWN] = False
        w.protected, _ = make_world(stage=w.config.safety.approval_stage, devices=devices)
        w.run()
        steps = [item for item in w.progress.of(pg.StepProgress) if item.command == "appctl status web"]
        assert steps and "許可リスト" in steps[0].standing and "appctl status" in steps[0].standing
        assert w.human.approvals_asked == 0
        assert ai_shell_items(w, "start")[0].standing_count == 1
        assert w.of("standing_read_used")
    finally:
        w.device.close()


def test_leaving_the_shell_in_the_middle_is_told_to_the_status_band_before_the_end(worlds):
    w = worlds(scripts={**SCRIPTS, "df -h": {"output": "Filesystem\r\n", "prompt": "user@other:~$ "}})
    w.run()
    phases = [item.phase for item in ai_shell_items(w)]
    assert phases[0] == "start" and "left" in phases and phases[-1] == "end" and phases.index("left") < phases.index("end")
    left = ai_shell_items(w, "left")[0]
    assert left.problem == ai_shell.LEFT_OUTSIDE and not left.started and left.form == "clean"
    assert len(w.of("ai_shell_left")) == 1


def test_the_cli_renders_the_left_and_restart_notices():
    import io

    from commandpilot.cli import render_flow

    out = io.StringIO()
    sink = render_flow.CliProgress(out)
    sink.notify(pg.AiShellProgress(phase="left", form="clean", problem=ai_shell.LEFT_OUTSIDE))
    sink.notify(pg.AiShellProgress(phase="restart", form="clean", started=True))
    text = out.getvalue()
    assert "全部人の承認" in text and ai_shell.LEFT_OUTSIDE in text and "立ち上げ直しました（確かめが通りました）" in text


def test_the_screen_view_keeps_the_problem_for_the_left_notice():
    from commandpilot.gui import ai_view

    view = ai_view.progress_view(pg.AiShellProgress(phase="left", form="clean", problem=ai_shell.LEFT_OUTSIDE))
    assert view["phase"] == "left" and view["problem"] == ai_shell.LEFT_OUTSIDE
    assert any(ai_shell.LEFT_OUTSIDE in line for line in view["lines"])
