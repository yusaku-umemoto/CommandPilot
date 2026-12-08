"""安全の設定を保存した後、開いているタブの「下げた設定」の印（題と枠）を作り直す（2026-12-08。つなぎ直すまで古い印のままだった）。

AI の判定は、もとから作業ごとに今の値を読む。ここでは題と枠の印だけを見る。偽の機器・偽の LLM。アドレスは 192.0.2.0/24 だけ。
"""

from __future__ import annotations

from commandpilot.gui.title import AI_SHELL_ENV_MARK
from commandpilot.safety.protected import values
from tests.gui.test_bridge_ai import world  # noqa: F401  (fixture)
from tests.terminal.fakes import wait_until


def titles(w, gen: int) -> list[dict]:
    return [event for event in w.events("title") if event.get("gen") == gen and "lowered" in event]


def test_lowering_a_folder_setting_updates_the_marks_of_an_open_tab_and_raising_it_takes_them_away(world):  # noqa: F811
    w = world()
    gen = w.connect()
    assert AI_SHELL_ENV_MARK not in w.api._live_of(gen).marks
    on = w.api.protected_plan({"mode": "set", "changes": [{"place": "folder:本番", "setting": values.F_AI_SHELL_ENV, "value": True}]})
    assert on["confirm"] is True and titles(w, gen) == []  # 確認の前は、何も変わらない
    assert w.api.protected_apply(on["token"])["ok"] is True
    assert wait_until(lambda: len(titles(w, gen)) == 1)
    event = titles(w, gen)[-1]
    assert AI_SHELL_ENV_MARK in event["lowered"] and AI_SHELL_ENV_MARK in event["title"]
    assert AI_SHELL_ENV_MARK in w.api._live_of(gen).marks
    off = w.api.protected_plan({"mode": "set", "changes": [{"place": "folder:本番", "setting": values.F_AI_SHELL_ENV, "value": False}]})
    assert off["applied"] is True
    assert wait_until(lambda: len(titles(w, gen)) == 2)
    assert AI_SHELL_ENV_MARK not in titles(w, gen)[-1]["lowered"] and AI_SHELL_ENV_MARK not in w.api._live_of(gen).marks


def test_a_change_that_does_not_touch_the_marks_sends_no_title(world):  # noqa: F811
    w = world()
    gen = w.connect()
    other = w.api.protected_plan({"mode": "set", "changes": [{"place": "folder:本番", "setting": values.F_AI_SHELL_ENV, "value": False}]})
    assert other["ok"] is True
    assert titles(w, gen) == []  # 印が変わらなければ、題を送り直さない
