"""バグ調査の直し（2026-12-09）の回帰の試験のうち、乗り込みの世界を使うもの。

REQ-65 の偽の端末・偽の LLM・偽の人を使う（tests/flows/test_investigate_hop.py の道具）。値はすべて架空。
"""

from __future__ import annotations

import re

import pytest

from commandpilot.flows import investigate as flow
from commandpilot.flows.hop_support import HopSecretsUnavailable, HopSupport
from commandpilot.safety.classify import load_rules
from commandpilot.safety.gate.hop import HopLogin
from tests.flows.investigate_support import Brain, plan, sufficient
from tests.flows.test_investigate_hop import worlds  # noqa: F401  (fixture)
from tests.flows.test_req66_hop_masking_and_notes import leaking_world, secret_support


def test_the_summary_is_kept_for_a_command_typed_on_the_destination(worlds):  # noqa: F811
    """コマンドの理由は「打ったコマンド」と同じ札（乗り込み中は「[行き先] コマンド」）で覚える。前は素のコマンドで覚えて、要約が空になった。"""
    brain = Brain(plans=[plan("ssh db01"), plan("uptime"), plan("df -h"), sufficient(1, 2)])
    w, _ = leaking_world(worlds, brain=brain)
    w.device.script("uptime", output=" 10:00:00 up 3 days\r\n")
    w.run(hop=secret_support())
    memo = brain.of("next_step")[-1]["調査メモ"]
    assert re.search(r"手順\d+：uptime を調べる／原文：\[db01\] uptime", memo), memo


def test_the_in_session_hop_is_called_off_when_the_destination_secrets_cannot_be_read(worlds):  # noqa: F811
    """行き先の認証情報の秘密を読めないときは、ログインせずに乗り込みを取り消して止める（伏せ字の一覧に行き先のパスワードが入らないまま進まない）。"""

    def unreadable(device):  # noqa: ANN001, ANN202
        raise HopSecretsUnavailable("認証情報の秘密を読めません")

    support = HopSupport(
        rules_for=lambda device: load_rules(device.platform),
        login_for=lambda device: HopLogin(username=device.username, read_password=lambda: pytest.fail("パスワードを読みに行った")),
        username_for=lambda device: device.username, secrets_for=unreadable, can_type=False,
    )
    brain = Brain(plans=[plan("ssh db01"), plan("uptime"), sufficient(1, 2)])
    w, _ = leaking_world(worlds, brain=brain)
    outcome = w.run(hop=support)
    assert outcome.exit_code == flow.EXIT_NEEDS_HUMAN and outcome.stop_reason == flow.STOP_HOP_FAILED
    assert w.of("hop_secrets_unavailable")
    assert not brain.of("read_output")  # 行き先の出力は LLM へ渡していない
