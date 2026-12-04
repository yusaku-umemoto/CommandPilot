"""基本情報を集める間の承認の問いで［手動で操作］が押されたとき（REQ-86。ADR-0042 決定4。flows/investigate.py の基本情報の手順）。

調べる手順の中と同じに、人の番に入って待ち、［AI に戻す］で戻ったら、同じ基本情報のコマンドの承認の問いを出し直して続ける。
「確認できる人がいません」（終了コード 5・承認待ち）で終わらない。偽の端末・偽の LLM・偽の人の番の口。値は架空。

- 作業の始めの基本情報（承認モード「手動」では、最初の hostname から承認の問いが出る）
- 後回しにした基本情報（別の機器を調べる依頼で、最初の調べるコマンドの直前に取る基本情報）
- 人の番のまま中止したときは、中断で終える（承認待ちの止まりにしない）
"""

from __future__ import annotations

import pytest

from commandpilot.flows import investigate as flow
from commandpilot.safety.gate import port
from commandpilot.settings.config import ApprovalStage
from tests.flows import test_investigate_human_turn_req86 as base
from tests.flows import test_req79_hop_devices as req79
from tests.flows.investigate_support import Brain, make_flow_world, plan, sent_commands, sufficient
from tests.safety.gate.support import FakeHuman

worlds = base.worlds  # 同じ部品（偽の端末の世界を作って、終わりに閉じる）


def asked_once_then_manual_pressed(p):
    """最初の承認の問いで［手動で操作］が押される（問いは取り消され、答えは無い）。2回目からは承認する。出た問いの一覧も残す。"""
    seen: list[tuple[str, ...]] = []

    def approval(question):
        seen.append(tuple(question.commands))
        if len(seen) == 1:
            p.flag = True
            return None
        return port.ApprovalChoice.APPROVE

    return approval, seen


def test_pressing_manual_on_the_first_base_info_approval_enters_the_human_turn_and_asks_it_again_after_returning(worlds, monkeypatch, tmp_path):
    p = base.FakePort()
    approval, seen = asked_once_then_manual_pressed(p)
    w, _logs = base.setup(worlds, monkeypatch, tmp_path, stage=ApprovalStage.MANUAL, human=FakeHuman(approval=approval))
    w.brain.plans[:] = [plan("df -h"), sufficient(1, 2)]
    outcome = w.run(human_turn=p)
    assert outcome.exit_code == 0 and outcome.end_kind == flow.END_COMPLETED  # 「確認できる人がいません」（5）で終わらない
    assert len(p.entered) == 1 and w.of("human_turn_started") and w.of("human_turn_ended") and not w.of("human_turn_aborted")
    assert seen[0] == ("hostname",) and seen[1] == ("hostname",)  # 同じ基本情報のコマンドの承認の問いを、戻ったあとに出し直した
    assert sent_commands(w.device)[:2] == ["hostname", "uname -a"]  # 取り消した承認は使い回さず、新しい承認で送った


def test_stopping_in_the_human_turn_after_pressing_manual_on_a_base_info_approval_ends_as_an_interruption(worlds, monkeypatch, tmp_path):
    p = base.FakePort(answer="abort")
    approval, seen = asked_once_then_manual_pressed(p)
    w, _logs = base.setup(worlds, monkeypatch, tmp_path, stage=ApprovalStage.MANUAL, human=FakeHuman(approval=approval))
    outcome = w.run(human_turn=p)
    assert outcome.end_kind == flow.END_INTERRUPTED and outcome.exit_code == 130  # 承認待ち（5）ではなく中断
    assert w.of("human_turn_aborted") and "hostname" not in sent_commands(w.device)


def test_pressing_manual_on_the_deferred_base_info_approval_enters_the_human_turn_and_asks_it_again(tmp_path, monkeypatch):
    """別の機器を調べる依頼で、乗り込まずに元の機器で調べるとき：最初の調べるコマンドの直前に、元の機器の基本情報を取る。その承認の問いで押された。"""
    p = base.FakePort()
    approval, seen = asked_once_then_manual_pressed(p)
    HOLDER = req79.HOLDER
    HOLDER.clear()
    monkeypatch.setattr(
        req79.support, "make_devices", lambda profile_id=req79.support.FAKE_PROFILE_ID, **kw: HOLDER.get("make", req79.default_devices)(profile_id)
    )
    kw = {"platform": "cisco-ios", "prompt": "C1000# ", "hostname": "C1000", "profile": req79.load_profile("cisco-ios"),
          "scripts": {**req79.NET_BASE}, "stage": ApprovalStage.MANUAL, "human": FakeHuman(approval=approval),
          "brain": Brain(plans=[plan("show logging"), sufficient(1, 2)], respond={"intake": req79.intake_ubuntu()})}
    w = make_flow_world(tmp_path / "w", **kw)
    try:
        outcome = w.run(req79.ASK, device="C1000", hop=req79.support_for(), human_turn=p)
        assert outcome.exit_code == 0 and w.of("device_info_deferred")  # 後回しにした
        assert len(p.entered) == 1 and w.of("human_turn_started") and w.of("human_turn_ended")
        assert seen[0] == ("terminal length 0",) and seen[1] == ("terminal length 0",)  # 同じ基本情報のコマンドの承認の問いを出し直した
        assert [row["device"] for row in w.of("device_info_collected")] == ["C1000"]
        assert sent_commands(w.device)[:2] == list(req79.NET_BASE_COMMANDS)
    finally:
        w.device.close()
