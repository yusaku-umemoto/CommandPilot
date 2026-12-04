"""承認モードを AI の欄の入力欄のそばで切り替える（REQ-86。ADR-0042 決定3。gui/bridge.py・gui/ai_pane.py）。

切り替えは今の保護された設定の口（``protected_plan`` → 下げる側は確認の札 → ``protected_apply``）をそのまま使い、新しい口は無い。
- 下げる側は確認の札が返る。確認するまで、実行中の作業は前のモードのまま。確認すると、監査ログが先に残り、次のコマンドから新しいモードになる
- 上げる側は確認なしですぐ書かれ、監査ログに残る。実行中の作業にも次のコマンドから効く
- 変わったら、開いている全部のタブへ ``ai_stage_changed`` が届く（枠とタイトルの印を直す）

偽の機器・偽の LLM だけを使う。値はすべて架空（アドレスは 192.0.2.0/24）。
"""

from __future__ import annotations

import json

import pytest

from commandpilot.settings.config import ApprovalStage
from commandpilot.settings.config import load_config
from tests.flows.investigate_support import Brain, plan, sent_commands, sufficient
from tests.gui.test_bridge_ai import World
from tests.safety.gate.fake_device import signal

STAGE = {"place": "config.toml", "setting": "safety.approval_stage"}
CHANGE = "systemctl restart nginx"


@pytest.fixture
def world(tmp_path):
    made: list[World] = []

    def make(**options):
        item = World(tmp_path / f"w{len(made)}", **options)
        made.append(item)
        return item

    yield make
    for item in made:
        item.close()


def set_stage(w: World, value: str) -> dict:
    return w.api.protected_plan({"mode": "set", "changes": [{**STAGE, "value": value}]})


def audit_kinds(w: World) -> list[str]:
    lines = (w.ai.root / "data" / "audit" / "audit.jsonl").read_text("utf-8").splitlines()
    return [json.loads(line)["kind"] for line in lines if line.strip()]


def saved_stage(w: World) -> str:
    return load_config(w.ai.root / "config.toml").safety.approval_stage.value


def during_listing(w: World, gen: int, action) -> None:  # noqa: ANN001
    """ls /var/log を機器が受け取った最中に action を行う（結果はふつうに返す）。"""
    device = w.device_of(gen)
    device.script("ls /var/log", output="nginx\r\n")
    behavior = device.behaviors["ls /var/log"]
    original = behavior.output

    def in_flight(dev, line, marker):  # noqa: ANN001
        action()
        dev.say(line + "\r\n" + original + signal(marker, 0) + dev.prompt)

    behavior.handler = in_flight


def test_lowering_returns_a_confirmation_and_nothing_changes_until_it_is_confirmed(world):
    w = world()
    before = audit_kinds(w)
    plan_result = set_stage(w, "auto")
    assert plan_result["ok"] is True and plan_result["applied"] is False and plan_result["confirm"] is True and plan_result["token"]
    assert saved_stage(w) == "semi_auto" and audit_kinds(w) == before  # 確認するまで、何も書かない
    assert w.events("ai_stage_changed") == []
    applied = w.api.protected_apply(plan_result["token"])
    assert applied["ok"] is True and applied["applied"] is True
    assert saved_stage(w) == "auto"
    kinds = audit_kinds(w)
    assert kinds[len(before):].count("protected_setting_changed") == 1  # 監査ログに「保護された設定を変えた」が残る
    event = w.wait_event("ai_stage_changed")[0]
    assert event["stage"] == "auto" and event["label"] == "自動" and "gen" not in event  # 全タブへ（gen なし）


def test_raising_is_applied_at_once_without_a_confirmation_and_is_in_the_audit_log(world):
    w = world()
    before = audit_kinds(w)
    result = set_stage(w, "manual")
    assert result["ok"] is True and result["applied"] is True and "confirm" not in result
    assert saved_stage(w) == "manual"
    assert audit_kinds(w)[len(before):].count("protected_setting_changed") == 1
    event = w.wait_event("ai_stage_changed")[0]
    assert event["stage"] == "manual" and event["label"].startswith("手動")


def test_an_unchanged_value_sends_no_notice(world):
    w = world()
    result = set_stage(w, "semi_auto")
    assert result["ok"] is True
    assert w.events("ai_stage_changed") == []


def test_a_lowering_that_was_planned_but_not_confirmed_leaves_the_running_work_in_the_old_mode(world):
    w = world(brain=Brain(plans=[plan("ls /var/log"), plan(CHANGE), sufficient()]))
    gen = w.connect()
    during_listing(w, gen, lambda: set_stage(w, "auto"))  # 計画を作るだけ（確認の札が返る。確認しない）
    assert w.api.ai_start(gen, "調べて")["ok"]
    ask = w.wait_event("ai_ask")[-1]
    assert ask["kind"] == "approval" and ask["commands"] == [CHANGE]  # 半自動のまま：変更のコマンドは承認が要る
    assert CHANGE not in sent_commands(w.device_of(gen))
    assert w.events("ai_stage_changed") == [] and saved_stage(w) == "semi_auto"
    w.api.ai_stop(gen)
    w.wait_event("ai_finished")


def test_a_confirmed_lowering_takes_effect_from_the_next_command_of_the_running_work(world):
    w = world(brain=Brain(plans=[plan("ls /var/log"), plan(CHANGE), sufficient()]))
    gen = w.connect()

    def lower() -> None:
        planned = set_stage(w, "auto")
        assert planned["confirm"] is True
        assert w.api.protected_apply(planned["token"])["ok"] is True  # 人が確認の窓で「変更する」を押した

    during_listing(w, gen, lower)
    assert w.api.ai_start(gen, "調べて")["ok"]
    finished = w.wait_event("ai_finished")[0]
    assert finished["outcome"]["exit_code"] == 0
    assert w.events("ai_ask") == []  # 自動になったので、変更のコマンドも承認なしで送られた
    assert CHANGE in sent_commands(w.device_of(gen))
    rows = [json.loads(line) for line in next((w.ai.root / "data" / "tasks").glob("T*.jsonl")).read_text("utf-8").splitlines()]
    changed = [row for row in rows if row["type"] == "approval_stage_changed"]
    assert len(changed) == 1 and changed[0]["before"] == "semi_auto" and changed[0]["after"] == "auto"  # 作業記録に「承認モードが変わった」
    notices = [event["text"] for event in w.events("ai_notice")]
    assert any("承認モード" in text and "手動" not in text and "自動" in text for text in notices)  # 会話の欄の知らせ


def test_raising_during_the_work_makes_the_next_read_command_need_an_approval(world):
    w = world(brain=Brain(plans=[plan("ls /var/log"), plan("df -h"), sufficient()]))
    gen = w.connect()
    during_listing(w, gen, lambda: set_stage(w, "manual"))
    assert w.api.ai_start(gen, "調べて")["ok"]
    ask = w.wait_event("ai_ask")[-1]
    assert ask["kind"] == "approval" and ask["commands"] == ["df -h"]  # 半自動なら承認なしで送る参照系も、手動にした後は承認が要る
    w.api.ai_stop(gen)
    w.wait_event("ai_finished")


def test_the_value_is_read_again_for_every_start(world):
    w = world(brain=Brain(plans=[sufficient()]))
    gen = w.connect()
    assert set_stage(w, "manual")["applied"] is True
    assert w.api.ai_start(gen, "調べて")["ok"]
    w.wait_event("ai_ask")  # 手動なら、基本情報の参照系のコマンドも承認が要る
    state = [e for e in w.events("ai_progress") if e["section"] == "state"][-1]
    assert state["stage"] == "manual" and ApprovalStage(state["stage"]) is ApprovalStage.MANUAL
    w.api.ai_stop(gen)
    w.wait_event("ai_finished")


def test_there_is_no_new_door_for_the_approval_stage():
    from commandpilot.gui.bridge import PUBLIC_NAMES

    assert not [name for name in PUBLIC_NAMES if "stage" in name]  # 切り替えは、今の保護された設定の口（protected_plan・protected_apply）だけ
