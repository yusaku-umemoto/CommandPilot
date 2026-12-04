"""REQ-65 の画面と CLI の出力：承認の画面の乗り込みの欄・状態の帯の文・CLI の出力。画面は開かない。値はすべて架空。"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from commandpilot.cli import render_flow, render_gate
from commandpilot.flows import progress as pg
from commandpilot.gui import ai_view
from commandpilot.gui.ai_pane import AiPane
from commandpilot.safety.gate import port
from tests.gui.test_ai_asker import approval

STATIC = Path(__file__).resolve().parents[2] / "src" / "commandpilot" / "gui" / "static"
HOP = port.HopView("core1", "db01", "本番/DB", "ssh db01", True)


def hop_question(**kw) -> port.ApprovalQuestion:
    return replace(approval(), hop=HOP, commands=("ssh -l dbadmin 192.0.2.30",), send_texts=("ssh -l dbadmin 192.0.2.30",), **kw)


def test_the_approval_view_has_the_hop_box_only_for_a_hop():
    plain = ai_view.approval_view(approval())
    assert plain["hop"] is None
    view = ai_view.approval_view(hop_question())
    assert view["hop"] == {"source": "core1", "dest": "db01", "dest_folder": "本番/DB", "ai_proposal": "ssh db01", "user_added": True, "host_replaced": "",
                           "route_order": "", "route_a": "", "hostkey_note": "", "added": [], "skipped": []}  # REQ-67 の欄は、道を選ぶ部品が無ければ空
    assert view["commands"] == ["ssh -l dbadmin 192.0.2.30"] and view["send_texts"] == ["ssh -l dbadmin 192.0.2.30"]
    assert [choice["value"] for choice in view["choices"]] == ["approve", "decline"]  # 「常に許可」は出ない


def test_the_band_shows_the_hop_state_waiting_failure_and_the_stuck_banner():
    entered = ai_view.progress_view(pg.HopProgress("entered", "core1", "db01", "乗り込み中：db01（元：core1）"))
    assert entered["section"] == "ai_hop" and entered["kind"] == "hop"
    assert entered["lines"] == ["乗り込み中：db01（元：core1）"] and entered["active"] is True and entered["warning"] is False
    waiting = ai_view.progress_view(pg.HopProgress("waiting", "core1", "db01", "パスワードの入力を待っています", wait="password"))
    assert waiting["lines"] == ["パスワードの入力を待っています"] and waiting["wait"] == "password"
    confirm = ai_view.progress_view(pg.HopProgress("waiting", "core1", "db01", "乗り込み先の確認の質問に、端末で答えてください", wait="confirm"))
    assert confirm["lines"] == ["乗り込み先の確認の質問に、端末で答えてください"]
    failed = ai_view.progress_view(pg.HopProgress("failed", "core1", "db01", "db01 へ乗り込めませんでした：ログインできませんでした"))
    assert failed["warning"] is True and failed["active"] is False
    stuck = ai_view.progress_view(pg.HopProgress("stuck", "core1", "db01", banner="db01 に乗り込んだままです。exit で戻ります"))
    assert stuck["lines"] == ["db01 に乗り込んだままです。exit で戻ります"] and stuck["warning"] is True and stuck["active"] is True
    left = ai_view.progress_view(pg.HopProgress("left", "core1", "db01", "core1 に戻りました"))
    assert left["active"] is False


def test_the_hop_progress_is_a_state_section_and_keeps_the_pane_state():
    assert pg.section_of(pg.HopProgress("entered", "a", "b")) == pg.SECTION_STATE
    pane = AiPane.__new__(AiPane)  # 画面の動き：乗り込みの様子は、状態の帯の本体を置き換えず、別に覚える
    pane.profile_name, pane.destination = "p", "d"
    pane.shell_view = pane.hop_view = None
    pane._state, pane._steps, pane._approvals, pane._questions, pane._substitutions = {"stage_label": "半自動"}, [], [], [], []
    pane.leftover_shell = None
    pane.gen = 1
    sent: list[dict] = []
    pane._notify = sent.append
    pane._on_progress(pg.HopProgress("entered", "core1", "db01", "乗り込み中：db01（元：core1）"))
    assert pane.hop_view["lines"] == ["乗り込み中：db01（元：core1）"]
    assert pane._state == {"stage_label": "半自動"}
    assert sent[-1]["type"] == "ai_progress" and sent[-1]["section"] == "ai_hop"


def test_the_static_script_draws_the_hop_notes_and_the_approval_box():
    script = (STATIC / "terminal.js").read_text("utf-8")
    assert "event.section === 'ai_hop'" in script and "ai.hop.lines" in script  # 状態の帯に出す
    assert "a.hop.dest_folder" in script and "a.hop.ai_proposal" in script  # 承認の画面の乗り込みの欄
    assert "乗り込み：${a.hop.source} → ${a.hop.dest}" in script


def test_the_cli_approval_text_shows_source_destination_folder_and_the_ai_proposal():
    text = render_gate.render_approval(hop_question())
    assert "乗り込み：core1 → db01（行き先のフォルダ：本番/DB）" in text
    assert "AI の案（ユーザーを足す前）：ssh db01" in text
    assert "ssh -l dbadmin 192.0.2.30" in text
    plain = render_gate.render_approval(approval())
    assert "乗り込み：" not in plain


def test_the_cli_progress_lines_for_the_hop():
    head = "【ステータス】"
    assert render_flow.CliProgress.lines(pg.HopProgress("entered", "core1", "db01")) == [f"{head}乗り込み中：db01（元：core1）"]
    assert render_flow.CliProgress.lines(pg.HopProgress("stuck", "core1", "db01", banner="db01 に乗り込んだままです。exit で戻ります")) == [
        f"{head}db01 に乗り込んだままです。exit で戻ります"
    ]
    assert render_flow.CliProgress.lines(pg.HopProgress("failed", "core1", "db01", "乗り込めませんでした")) == [f"{head}乗り込めませんでした"]
    assert render_flow.CliProgress.lines(pg.HopProgress("left", "core1", "db01", "")) == []
