"""調査の流れを通して、端末ログが一時停止中のときの AI 用シェルの知らせ（REQ-79 第4節）を確かめる。偽の端末（sh のまね）＋偽の LLM だけを使う。値は架空。

AI 用シェルの単体では印が立つが、流れから画面・CLI への知らせに渡す所で落ちていた。流れの知らせ（AiShellProgress）の印と、画面の帯・CLI の文を見る。
"""

from __future__ import annotations

from commandpilot.cli import render_flow
from commandpilot.flows import progress as pg
from commandpilot.gui import ai_view
from commandpilot.safety.gate import ai_shell
from tests.flows.investigate_support import Brain, make_flow_world, plan, sufficient

SCRIPTS = {
    "hostname": {"output": "web01\r\n"},
    "uname -a": {"output": "Linux web01 6.1.0\r\n"},
    "df -h": {"output": "Filesystem Size\r\n"},
}


def test_a_paused_terminal_log_reaches_the_progress_the_band_and_the_cli_as_could_not_check(tmp_path):
    world = make_flow_world(tmp_path, scripts=SCRIPTS, brain=Brain(plans=[plan("df -h"), sufficient(1, 2)]))
    try:
        world.device.log.state = "paused"
        world.run()
        shells = world.progress.of(pg.AiShellProgress)
        paused = [item for item in shells if item.problem == ai_shell.PROBLEM_LOG_PAUSED]
        assert paused and all(item.log_paused is True for item in paused)  # 流れの知らせに印が渡る
        for item in paused:
            view = ai_view.ai_shell_view(item)
            assert view["log_paused"] is True and ai_shell.PROBLEM_LOG_PAUSED in view["lines"]
            assert not any("使用できません" in line for line in view["lines"])
            lines = render_flow.ai_shell_lines(item, "")
            assert not any("使えません" in line for line in lines)
            if item.phase != "end":  # 作業の終わりの知らせは、CLI では問題の文を出さない（今までどおり）
                assert any(ai_shell.PROBLEM_LOG_PAUSED in line for line in lines)
        assert any(item.phase == "start" for item in paused)
    finally:
        world.device.close()
