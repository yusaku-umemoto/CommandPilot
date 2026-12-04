"""AI 用のシェル：端末ログが一時停止中のとき、起動の確かめを「決められなかった」として出す（REQ-79）。値は架空。偽の機器は sh のまねで答える。

「AI 用シェルを使用できません（env が使えない…）」と出すと、原因が分からない。端末ログの一時停止で確かめられなかったときは、その理由だけを出す。
起動の前に一時停止と分かったときは何も送らない。送った文が一時停止で断られたときも同じ。
"""

from __future__ import annotations

from commandpilot.safety.gate import ai_shell
from commandpilot.safety.gate.ai_shell import AiShell
from tests.safety.gate.test_ai_shell import shell_of, shell_world


def test_a_paused_terminal_log_before_the_launch_sends_nothing_and_says_it_could_not_check(make_device_world):
    w = shell_world(make_device_world)
    w.device.log.state = "paused"
    report = shell_of(w).start()
    assert not report.started and report.problem == ai_shell.PROBLEM_LOG_PAUSED and report.log_paused is True
    assert w.device.link.fixed == [] and w.device.link.lines == []  # 何も送っていない
    assert w.device.prompt == "core-sw01# "


def test_the_paused_reason_text_says_it_cannot_be_checked_and_how_to_check():
    assert ai_shell.PROBLEM_LOG_PAUSED == "端末ログが一時停止中のため、AI 用シェルの起動を確かめられません（再開すると確かめられます）"
    assert "起動できません" not in ai_shell.PROBLEM_LOG_PAUSED  # 「起動できない」とは言わない


def test_the_paused_mark_is_only_for_that_reason(make_device_world):
    w = shell_world(make_device_world)
    w.device.sh_alias_output = "alias a='b'\r\n"
    report = shell_of(w).start()
    assert not report.started and report.problem == ai_shell.PROBLEM_ALIAS and report.log_paused is False


def test_a_send_refused_because_the_log_was_paused_gives_the_paused_reason(make_device_world, monkeypatch):
    w = shell_world(make_device_world)

    class Dropped:
        def wait(self, timeout):  # noqa: ANN001, ANN202
            return "log_paused"

    def refuse(text):  # noqa: ANN001, ANN202
        w.device.log.state = "paused"  # 送る口が、一時停止を理由に断る
        return Dropped()

    monkeypatch.setattr(w.link, "send_line", refuse)
    report = shell_of(w).start()
    assert not report.started and report.problem == ai_shell.PROBLEM_LOG_PAUSED and report.log_paused is True
    started = w.record.of("ai_shell_started")[0]
    assert started["result"] == "no_verdict" and started["reason"] == ai_shell.PROBLEM_LOG_PAUSED  # 「起動できない」ではなく「確かめられない」


def test_a_send_refused_for_another_reason_keeps_the_launch_failed_reason(make_device_world, monkeypatch):
    w = shell_world(make_device_world)

    class Dropped:
        def wait(self, timeout):  # noqa: ANN001, ANN202
            return "dropped"

    monkeypatch.setattr(w.link, "send_line", lambda text: Dropped())
    report = shell_of(w).start()
    assert report.problem == ai_shell.PROBLEM_LAUNCH and report.log_paused is False


def test_after_resuming_the_shell_can_be_checked(make_device_world):
    w = shell_world(make_device_world)
    w.device.log.state = "paused"
    assert not shell_of(w).start().started
    w.device.log.state = "recording"
    again = AiShell(w.link, record_sink=w.record, waiting=w.gate._waiting, stall_seconds=0.05)
    assert again.start().started


def test_the_flow_progress_marks_the_paused_reason(tmp_path):
    """画面の帯・CLI は、この印があるとき「使用できません：…」の代わりに、確かめられない旨の文だけを出す。"""
    from commandpilot.cli import render_flow
    from commandpilot.flows import progress as pg
    from commandpilot.gui import ai_view

    item = pg.AiShellProgress("start", "clean", started=False, problem=ai_shell.PROBLEM_LOG_PAUSED, log_paused=True)
    view = ai_view.ai_shell_view(item)
    assert view["lines"] == [ai_shell.PROBLEM_LOG_PAUSED] and view["log_paused"] is True
    other = ai_view.ai_shell_view(pg.AiShellProgress("start", "clean", started=False, problem=ai_shell.PROBLEM_LAUNCH))
    assert other["lines"][0].startswith("AI 用シェルを使用できません：") and other["log_paused"] is False
    lines = render_flow.ai_shell_lines(item, "")
    assert any(ai_shell.PROBLEM_LOG_PAUSED in line for line in lines) and not any("使えません" in line for line in lines)
