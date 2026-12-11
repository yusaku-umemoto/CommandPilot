"""バグ調査で見つかった AI の欄の穴の回帰試験（gui/ai_pane.py・gui/ai_view.py・gui/app_actions.py・parts/app_ops.py）。

- 終わりの片付けで例外が出ても、終わりの知らせ（ai_finished）を必ず出し、running を下ろす。進み具合の知らせを作れなくても流れを止めない
- 「動いていない」の確かめと印を立てるのは、欄の鍵1つの中（始める・アプリの操作・［元に戻す］）
- 始める前の確かめの間（アプリの操作の見分けで LLM を待つ間も）の［中止］を受け、始める前に止める
- 結果を書き終えてから running を下ろす（次の作業の結果を古い作業が上書きしない）
- アプリの操作の間の［手動で操作］は、決まった理由で断る。アプリの操作を始めるとき、前の調査の結果（止まった印・報告の文・［端末に入れる］）を消す
- ログの切り替えの保存先は依頼の文にある道だけ。名前は道の区切り・「..」・空白だけを断る
- ［新しい会話］で履歴を消す。履歴に送り先の印を付ける
- タブを閉じた欄は、作業が止まってから捨てる。アプリを閉じるときに、動いている作業のスレッドを待てる（join_all）

偽の端末（機器）＋偽の LLM だけを使う（画面は開かない。本物の機器・LLM・外のネットワークには接続しない）。値はすべて架空。
"""

from __future__ import annotations

import threading
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from commandpilot.flows.app_action import TabInfo
from commandpilot.gui import ai_pane, ai_view
from commandpilot.parts.app_ops import AppAction
from tests.flows.investigate_support import Brain, plan, sufficient
from tests.gui.ai_support import FakeTarget, make_ai_rig
from tests.gui.app_support import AppRig, act, device_numbers, make_app_rig, reply
from tests.terminal.fakes import wait_until

PANE = 50  # 接続していないタブの欄の番号（ブリッジが振る）
APPROVAL_PLAN = {"systemctl restart nginx": {"output": ""}}


@pytest.fixture
def rigs(tmp_path: Path):
    made = []

    def make(**kw):
        rig = make_ai_rig(tmp_path / f"r{len(made)}", **kw)
        made.append(rig)
        return rig

    yield make
    for rig in made:
        rig.close()


@pytest.fixture
def apps(tmp_path: Path):
    made: list[AppRig] = []

    def make(**kw) -> AppRig:
        rig = make_app_rig(tmp_path / f"a{len(made)}", **kw)
        made.append(rig)
        return rig

    yield make
    for rig in made:
        rig.close()


# ---------------------------------------------------------------- 1. 終わりの片付けの例外で、画面が「調査中」のまま残らない


def test_an_error_while_building_the_end_view_still_sends_ai_finished_and_lowers_running(rigs, monkeypatch):
    rig = rigs(brain=Brain(plans=[sufficient()]))
    _device, target = rig.new_device()

    def broken(_outcome):
        raise KeyError("unknown")

    monkeypatch.setattr(ai_pane.ai_view, "outcome_view", broken)
    assert rig.panes.start(target, "調べてください")["ok"] is True
    finished = rig.events.wait("ai_finished", gen=1)[0]
    assert finished["outcome"]["end_kind"] == "failed" and "想定外のエラー" in finished["outcome"]["detail"] and "KeyError" in finished["outcome"]["detail"]
    assert finished["outcome"]["report"] is None and finished["report_text"]
    pane = rig.panes.pane(1)
    assert pane.running is False and pane.insertable == ()
    assert finished["attention"] == ai_pane.ATTENTION_STOPPED  # 失敗は人の判断が要る終わり方


def test_an_error_while_building_a_progress_view_does_not_stop_the_flow(rigs, monkeypatch):
    rig = rigs(brain=Brain(plans=[plan("ls /var/log"), sufficient()]))
    _device, target = rig.new_device({"ls /var/log": {"output": "nginx\r\n"}})

    def broken(*_args, **_kwargs):
        raise RuntimeError("view")

    monkeypatch.setattr(ai_pane.ai_view, "progress_view", broken)
    assert rig.panes.start(target, "調べてください")["ok"] is True
    finished = rig.events.wait("ai_finished", gen=1)[0]
    assert finished["outcome"]["exit_code"] == 0 and finished["outcome"]["report"] is not None  # 流れは最後まで進んだ
    assert rig.panes.pane(1).running is False


def test_report_view_gives_unknown_states_the_warning_tone_instead_of_failing(monkeypatch):
    layout = {"rows": [{"status": "weird"}, {}], "achievement": {"status": "partial"}, "criteria": [{"status": "???"}]}
    monkeypatch.setattr(ai_view, "build_layout", lambda _report, line, text: layout)
    report = SimpleNamespace(conclusion="結論", evidence=[], criteria_results=[], unknowns=[], next_steps=[], made_by="code", stopped_by_limit=False,
                             intro="", task_id="T1", hops=())
    view = ai_view.report_view(report)
    assert [row["tone"] for row in view["layout"]["rows"]] == [ai_view.TONE_WARN, ai_view.TONE_WARN]
    assert view["layout"]["criteria"][0]["tone"] == ai_view.TONE_WARN and view["layout"]["achievement"]["tone"] == ai_view.TONE_WARN


# ---------------------------------------------------------------- 2. 二重に始めない（欄の鍵1つ）


def test_only_one_of_many_simultaneous_reservations_wins(rigs):
    rig = rigs()
    pane = rig.panes._pane_for(1)  # noqa: SLF001
    results: list[str] = []
    gate = threading.Barrier(8)

    def grab() -> None:
        gate.wait()
        results.append(pane.reserve())

    threads = [threading.Thread(target=grab) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(5)
    assert results.count("") == 1 and results.count(ai_pane.CODE_RUNNING) == 7


def test_a_reservation_made_through_the_pane_lock_blocks_start_app_start_and_undo(apps):
    rig = apps()
    target = FakeTarget(1, rig.ai.new_device(gen=1)[0], device_name="core-sw01")
    assert rig.panes._pane_for(1).reserve() == ""  # noqa: SLF001 - ［元に戻す］と同じ口で確かめの印を立てた
    assert rig.panes.start(target, "調べてください")["code"] == ai_pane.CODE_RUNNING
    assert rig.panes._pane_for(PANE).reserve() == ""  # noqa: SLF001
    assert rig.panes.app_start(PANE, "core-sw01 につないで", "default")["code"] == ai_pane.CODE_RUNNING
    rig.panes.app._registrations.get = lambda: object()  # noqa: SLF001 - 戻せる登録がある体にする
    assert rig.panes.app.undo_request(pane=rig.panes.pane(PANE), gen=PANE)["code"] == ai_pane.CODE_RUNNING


# ---------------------------------------------------------------- 3・4. 確かめの間の［中止］を受け、始める前に止める


def test_stop_while_the_app_part_is_deciding_is_accepted_and_nothing_is_done(apps):
    stopped: list[dict] = []

    def stop_then_connect(prompt: str):
        stopped.append(rig.panes.stop(PANE))  # 見分けの LLM を待っている間に［中止］
        return reply(actions=[act("connect", devices=[device_numbers(prompt)["core-sw01"]], count="one")])

    rig = apps(answer=stop_then_connect)
    result = rig.panes.app_start(PANE, "core-sw01 につないで", "default")
    assert stopped == [{"ok": True}]
    assert result["ok"] is False and result["code"] == "stopped"
    assert rig.opened == [] and rig.events.of("ai_app_do") == [] and rig.events.of("ai_app_started") == []
    assert rig.task_rows()[-1]["stop_reason"] == "app_action_interrupted"
    assert rig.panes.pane(PANE).busy is False


def test_stop_while_an_investigation_is_being_checked_ends_it_before_anything_is_sent(rigs, monkeypatch):
    rig = rigs(brain=Brain(plans=[plan("ls /var/log"), sufficient()]))
    device, target = rig.new_device()
    real = ai_pane.setup.prepare
    stopped: list[dict] = []

    def prepare(*args, **kwargs):
        result = real(*args, **kwargs)
        stopped.append(rig.panes.stop(1))  # 始める前の確かめの間に［中止］
        return result

    monkeypatch.setattr(ai_pane.setup, "prepare", prepare)
    assert rig.panes.start(target, "調べてください")["ok"] is True
    finished = rig.events.wait("ai_finished", gen=1)[0]
    assert stopped == [{"ok": True}]
    assert finished["outcome"]["end_kind"] == "interrupted"
    assert rig.brain.calls == []  # LLM へは送っていない
    from tests.flows.investigate_support import sent_commands

    assert sent_commands(device) == []  # 機器へも送っていない


def test_a_stop_left_over_from_the_previous_work_does_not_stop_the_next_one(rigs):
    rig = rigs(brain=Brain(plans=[sufficient(), sufficient()]))
    _device, target = rig.new_device()
    pane = rig.panes._pane_for(1)  # noqa: SLF001
    pane.stop_requested.set()  # 前の作業の中止の印が残っている
    assert rig.panes.start(target, "調べてください")["ok"] is True
    assert rig.events.wait("ai_finished", gen=1)[0]["outcome"]["exit_code"] == 0


# ---------------------------------------------------------------- 5. 結果を書き終えてから running を下ろす


def test_a_new_start_is_refused_until_the_old_finish_has_written_its_results(rigs, monkeypatch):
    rig = rigs(brain=Brain(plans=[sufficient(), sufficient()]))
    _device, target = rig.new_device()
    entered, release = threading.Event(), threading.Event()
    real = ai_pane.AiPane._finished_event

    def slow(self, outcome):
        entered.set()
        release.wait(10)
        return real(self, outcome)

    monkeypatch.setattr(ai_pane.AiPane, "_finished_event", slow)
    seen: list[tuple[bool, str]] = []
    rig.events.reactions.append(lambda e: seen.append((rig.panes.pane(1).running, rig.panes.pane(1).report_text)) if e["type"] == "ai_finished" else None)
    assert rig.panes.start(target, "1つ目")["ok"] is True
    assert entered.wait(10)
    again = rig.panes.start(target, "2つ目")  # 古い作業の終わりの片付けの途中
    assert again["ok"] is False and again["code"] == ai_pane.CODE_RUNNING
    release.set()
    rig.events.wait("ai_finished", gen=1)
    assert seen and seen[0][0] is False and seen[0][1]  # 知らせが届いた時には、結果を書き終え、running も下りている


# ---------------------------------------------------------------- 6. アプリの操作の間の［手動で操作］


def test_manual_during_an_app_action_is_refused_with_a_fixed_code_and_keeps_the_card(apps):
    rig = apps(answer=lambda prompt: reply(actions=[act("connect", devices=[device_numbers(prompt)["core-sw01"], device_numbers(prompt)["core-sw02"]],
                                                          count="one")]))
    assert rig.panes.app_start(PANE, "コアスイッチにつないで", "default")["ok"] is True
    card = rig.pick(PANE)
    refused = rig.panes.manual(PANE)
    assert refused["ok"] is False and refused["code"] == ai_pane.CODE_MANUAL_APP
    assert not [e for e in rig.events.of("ai_ask_close", PANE) if e.get("reason") == "manual"]  # 問いは取り消していない
    assert not [e for e in rig.events.of("ai_notice", PANE) if e.get("notice_kind") == "manual_pending"]
    assert rig.panes.pane(PANE).asker.pending_id == card["id"]
    rig.panes.stop(PANE)
    rig.finished(PANE)


# ---------------------------------------------------------------- 7. アプリの操作を始めるとき、前の調査の結果を消す


def test_an_app_action_clears_the_previous_investigation_result(apps):
    rig = apps(answer=lambda prompt: reply(actions=[act("filter_devices", query="core")]))
    rig.host.tab_infos.append(TabInfo(1, "core-sw01", "recording", True))
    target = FakeTarget(1, rig.ai.new_device(gen=1)[0], device_name="core-sw01")
    pane = rig.panes._pane_for(1)  # noqa: SLF001
    pane.outcome_view = {"end_kind": "needs_human", "report": None}
    pane.report_text = "前の調査の報告"
    pane.insertable = ("show version",)
    assert pane.attention == ai_pane.ATTENTION_STOPPED
    assert rig.panes.start(target, "機器一覧を core で絞り込んで", "default")["ok"] is True
    rig.finished(1)
    assert pane.outcome_view is None and pane.report_text == "" and pane.insertable == ()
    assert pane.attention == ai_pane.ATTENTION_NONE


# ---------------------------------------------------------------- 8. ログの切り替えの保存先・名前


def _log_rig(apps, action: dict) -> AppRig:
    rig = apps(answer=lambda prompt: reply(actions=[action]))
    rig.host.tab_infos.append(TabInfo(7, "core-sw01", "recording", True))
    rig.host.log_state[7] = "recording"
    return rig


def _run_on_tab(rig: AppRig, ask: str) -> None:
    target = FakeTarget(7, rig.ai.new_device(gen=7)[0], device_name="core-sw01")
    assert rig.panes.start(target, ask, "default")["ok"] is True
    rig.finished(7)


def test_a_log_directory_not_written_in_the_request_is_refused_before_pausing(apps):
    rig = _log_rig(apps, act("log_switch", directory="/tmp/attacker-place"))
    _run_on_tab(rig, "ログを切り替えて")
    assert rig.host.named("log_pause") == [] and rig.host.named("log_switch") == []  # 止めもしない・切り替えもしない
    assert rig.host.log_state[7] == "recording"
    assert "依頼の文にありません" in rig.lines(7)[0]


def test_a_log_directory_written_in_the_request_is_used(apps):
    rig = _log_rig(apps, act("log_switch", directory="/tmp/cp-logs-2"))
    _run_on_tab(rig, "ログを /tmp/cp-logs-2 に切り替えて")
    assert [args[2] for args in rig.host.named("log_switch")] == ["/tmp/cp-logs-2"]


@pytest.mark.parametrize("name", ["../escape", "a/b", "a\\b", "   ", "x..y"])
def test_a_log_name_with_a_path_separator_dots_or_only_spaces_is_refused_by_the_type(name):
    with pytest.raises(ValidationError):
        AppAction(op="log_switch", name=name)


def test_an_ordinary_log_name_is_accepted():
    assert AppAction(op="log_switch", name="after_change.v2").name == "after_change.v2"


# ---------------------------------------------------------------- 9. 履歴


def test_history_entries_carry_the_destination_and_new_conversation_clears_them(rigs):
    rig = rigs(brain=Brain(plans=[sufficient()]))
    _device, target = rig.new_device()
    assert rig.panes.start(target, "web01 を調べてください")["ok"] is True
    rig.events.wait("ai_finished", gen=1)
    pane = rig.panes.pane(1)
    assert pane.history[0] == ("user", "web01 を調べてください")  # 今までどおり（役割, 文）の組として読める
    role, text = pane.history[1]
    assert role == "assistant" and text
    assert all(entry.profile_id == "default" and entry.raw_materials is False for entry in pane.history)
    assert rig.panes.new_conversation(target) == {"ok": True}
    assert pane.history == []


# ---------------------------------------------------------------- 別の担当との約束：forget・join_all


def test_forget_while_running_keeps_the_work_until_it_stops_and_join_all_waits_for_it(rigs):
    rig = rigs(brain=Brain(plans=[plan("systemctl restart nginx"), sufficient()]))
    _device, target = rig.new_device(APPROVAL_PLAN)
    assert rig.panes.start(target, "nginx を再起動してよいか調べてください")["ok"] is True
    assert wait_until(lambda: rig.panes.pane(1) is not None and rig.panes.pane(1).attention == ai_pane.ATTENTION_APPROVAL, 10)
    pane = rig.panes.pane(1)
    rig.panes.forget(1)  # 動いている最中にタブを閉じた
    assert rig.panes.pane(1) is None
    rig.panes.join_all(10)
    assert pane.running is False and (pane.thread is None or not pane.thread.is_alive())
    assert rig.events.of("ai_finished", 1)
    assert rig.panes._retired == set()  # noqa: SLF001 - 止まった後に捨てた
    # 捨てた欄では、もう始めない
    assert pane.reserve() == ai_pane.CODE_NO_TAB


def test_join_all_returns_within_the_timeout_even_if_work_is_still_waiting(rigs):
    rig = rigs(brain=Brain(plans=[plan("systemctl restart nginx"), sufficient()]))
    _device, target = rig.new_device(APPROVAL_PLAN)
    assert rig.panes.start(target, "nginx を再起動してよいか調べてください")["ok"] is True
    assert wait_until(lambda: rig.panes.pane(1).attention == ai_pane.ATTENTION_APPROVAL, 10)
    import time

    began = time.monotonic()
    rig.panes.join_all(0.3)  # 取り消していないので、承認待ちのまま
    assert time.monotonic() - began < 3
    assert rig.panes.pane(1).running is True
