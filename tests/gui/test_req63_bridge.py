"""REQ-63 の画面の Python 側：承認の画面の「常に承認」（口・照合・保存の順）・フォルダの設定の窓の口・印と帯・タブごとの乱数の覚え。

画面は開かない。機器は偽の端末、LLM は偽の接続。値はすべて架空（アドレスは 192.0.2.0/24）。
"""

from __future__ import annotations

import inspect
import threading

import pytest

from commandpilot.flows import progress as pg
from commandpilot.gui import ai_view, bridge
from commandpilot.gui.ai_asker import CODE_BAD_ANSWER, CODE_CHANGED, CODE_NO_QUESTION, CODE_NOT_SAVED, AiAsker
from commandpilot.gui.ai_pane import AiPane
from commandpilot.gui.bridge import PUBLIC_NAMES
from commandpilot.gui.title import lowered_marks, lowered_text, make_title
from commandpilot.safety.gate import port
from commandpilot.safety.protected import describe, guard, values
from commandpilot.safety.audit import read_audit_log
from commandpilot.settings.devices import model
from tests.gui.test_ai_asker import HASH, FakeClock, Rig, approval
from tests.gui.test_bridge_ai import world  # noqa: F401  (fixture)
from tests.terminal.fakes import wait_until

OFFER = port.StandingOffer("本番/コア", ("本番", "コア"), ("systemctl", "status", "nginx"))


def with_offer(offer: port.StandingOffer | None = OFFER, **extra) -> port.ApprovalQuestion:
    from dataclasses import replace

    return replace(approval(), standing_offer=offer, **extra)


@pytest.fixture
def rig():
    made = Rig()
    yield made
    made.finish()


# ---- 承認の画面の中身 ----


def test_the_approval_view_without_an_offer_is_the_same_as_before():
    view = ai_view.approval_view(approval())
    assert view["standing_offer"] is None and view["ai_shell_note"] == ""
    assert view["choices"] == [{"value": "approve", "label": "承認"}, {"value": "decline", "label": "拒否"}]


def test_the_approval_view_with_an_offer_has_three_buttons_and_the_words():
    view = ai_view.approval_view(with_offer(ai_shell_note="AI 用シェルにエイリアスがあります"))
    assert [choice["label"] for choice in view["choices"]] == ["今回のみ承認", "今後も許可（許可リストに追加）", "拒否"]
    assert [choice["value"] for choice in view["choices"]] == ["approve", "approve_always", "decline"]
    assert view["standing_offer"] == {"folder": "本番/コア", "words": ["systemctl", "status", "nginx"]}
    assert view["ai_shell_note"] == "AI 用シェルにエイリアスがあります"


def test_a_step_carries_the_standing_mark_and_the_report_text_shows_it():
    step = pg.StepProgress(1, "investigate", "systemctl status nginx", standing="常に承認（フォルダ「本番/コア」）の「systemctl status …」")
    view = ai_view.step_view(step)
    assert view["standing"].startswith("常に承認（フォルダ「本番/コア」）")
    text = ai_view.report_text(device="core1", ask="x", state=None, steps=[{**view, "marks": [], "opaque": False, "llm_judgment": "", "result_text": "", "reason": ""}],
                               approvals=[], questions=[], outcome=None)
    assert "常に承認（フォルダ「本番/コア」）の「systemctl status …」" in text


def test_the_ai_shell_progress_becomes_a_separate_band_notice_not_the_state():
    view = ai_view.progress_view(pg.AiShellProgress(phase="end", form="clean", problem="AI 用シェルにエイリアスがあります", stuck=True,
                                                    banner="AI 用シェルを実行中です。exit で元のシェルに戻ります", nonce="0a1b2c3d", inherit_env=True))
    assert view["section"] == "ai_shell" and view["kind"] == "ai_shell" and view["nonce"] == "0a1b2c3d"
    assert view["lines"][0] == "AI 用シェルを使用できません：AI 用シェルにエイリアスがあります（すべてのコマンドを承認必須にしました）"
    assert "AI 用シェルを実行中です。exit で元のシェルに戻ります" in view["lines"]
    assert any("環境変数を引き継いでいます" in line for line in view["lines"])
    clean = ai_view.progress_view(pg.AiShellProgress(phase="start", form="clean", started=True, nonce="ffffffff"))
    assert clean["lines"] == [] and clean["nonce"] == ""  # 抜けられたときは乱数を渡さない
    rc = ai_view.progress_view(pg.AiShellProgress(phase="start", form="rc", load_rc=True))
    assert any("シェル設定を読み込んでいます" in line for line in rc["lines"])


# ---- 人に聞く口：「常に承認」は保存が済んでから ----


def test_always_is_refused_when_the_question_has_no_offer(rig):
    event = rig.ask(rig.asker.ask_approval, approval())
    assert rig.asker.standing_offer_of(event["id"]) is None
    refused = rig.asker.answer(event["id"], "approve_always", HASH)
    assert refused["ok"] is False and refused["code"] == CODE_BAD_ANSWER
    assert rig.asker.mark_standing_saved(event["id"]) is False


def test_always_is_refused_until_the_save_is_known_and_then_accepted(rig):
    event = rig.ask(rig.asker.ask_approval, with_offer())
    assert event["standing_offer"]["words"] == ["systemctl", "status", "nginx"]
    assert rig.asker.standing_offer_of(event["id"]) == OFFER and rig.asker.standing_offer_of("zzz") is None
    refused = rig.asker.answer(event["id"], "approve_always", HASH)  # 保存が済んでいない：受けない（問いは残る）
    assert refused["ok"] is False and refused["code"] == CODE_NOT_SAVED
    assert rig.results == [] and rig.asker.pending_kind == "approval"
    assert rig.asker.mark_standing_saved("wrong-id") is False  # 別の問いの ID では、保存が済んだことにならない
    assert rig.asker.answer(event["id"], "approve_always", HASH)["code"] == CODE_NOT_SAVED
    assert rig.asker.mark_standing_saved(event["id"]) is True
    assert rig.asker.answer(event["id"], "approve_always", HASH) == {"ok": True}
    assert wait_until(lambda: rig.results) and rig.results == [port.ApprovalChoice.APPROVE_ALWAYS]


def test_always_still_needs_the_binding_hash_and_the_reissued_question_forgets_the_save(rig):
    event = rig.ask(rig.asker.ask_approval, with_offer())
    assert rig.asker.mark_standing_saved(event["id"]) is True
    changed = rig.asker.answer(event["id"], "approve_always", "b" * 64)  # 照合値が違う：断って、新しい ID で出し直す
    assert changed["ok"] is False and changed["code"] == CODE_CHANGED
    assert rig.asker.answer(changed["id"], "approve_always", HASH)["code"] == CODE_NOT_SAVED  # 前の保存は、出し直した問いの答えに使わない
    assert rig.results == []


def test_once_and_decline_work_as_before_with_an_offer(rig):
    event = rig.ask(rig.asker.ask_approval, with_offer())
    assert rig.asker.answer(event["id"], "approve", HASH) == {"ok": True}
    assert wait_until(lambda: rig.results) and rig.results == [port.ApprovalChoice.APPROVE]


def test_a_question_that_is_not_an_approval_cannot_be_saved_as_always(rig):
    event = rig.ask(rig.asker.ask_long_stall, port.LongStallQuestion("core1", "sleep 9", 31.0))
    assert rig.asker.mark_standing_saved(event["id"]) is False
    assert rig.asker.answer(event["id"], "approve_always")["code"] == CODE_BAD_ANSWER


# ---- ブリッジ：境目の番号だけ受け、確認 → 監査ログ → 機器一覧 → 答え ----


def _ask_in_pane(w, gen: int):
    """そのタブの欄に、「常に承認」の申し出つきの承認の問いを出す（別のスレッドで。答えるまで戻らない）。"""
    pane = AiPane(gen, w.rig.api._notifier.event)
    pane.asker = AiAsker(w.rig.api._notifier.event, gen, FakeClock())
    w.api._ai._panes[gen] = pane
    results: list = []
    thread = threading.Thread(target=lambda: results.append(pane.asker.ask_approval(with_offer())), daemon=True)
    thread.start()
    assert wait_until(lambda: pane.asker.pending_id)
    return pane, results, thread


def _effective_always(w, device: str = "core1"):
    effective = guard.load_effective(w.api._paths)
    return effective.device(effective.devices.find_device(device)).always_approve


def test_the_two_new_doors_are_public_and_the_javascript_calls_them():
    assert "ai_always_plan" in PUBLIC_NAMES and "folder_always_remove" in PUBLIC_NAMES
    source = (bridge.__file__.rsplit("/", 1)[0] + "/static/terminal.js")
    with open(source, encoding="utf-8") as handle:
        text = handle.read()
    assert "api().ai_always_plan(" in text and "api().folder_always_remove(" in text
    for name in ("ai_always_plan", "folder_always_remove"):
        parameters = inspect.signature(getattr(bridge.Api, name)).parameters
        assert "answer" not in parameters and "binding_hash" not in parameters and "words" not in parameters  # 語の文字を受ける引数は無い


def test_always_plan_takes_only_the_boundary_number_builds_the_entry_from_the_offer_and_saves_after_the_confirmation(world):  # noqa: F811
    w = world()
    gen = w.connect()
    pane, results, thread = _ask_in_pane(w, gen)
    qid = pane.asker.pending_id
    plan = w.api.ai_always_plan(gen, qid, 2)  # 「systemctl status」まで
    assert plan["ok"] is True and plan["confirm"] is True and plan["applied"] is False and plan["token"]
    assert plan["folder"] == "本番/コア" and plan["entry"] == "systemctl status …"
    assert plan["lowerings"] and "systemctl status" in "".join(example for item in plan["lowerings"] for example in item["examples"])
    assert _effective_always(w) == ()  # 確認の前には、何も書いていない
    assert w.api.ai_answer(gen, qid, "approve_always", HASH)["code"] == CODE_NOT_SAVED  # 保存の前の「常に承認」は受けない
    applied = w.api.protected_apply(plan["token"])
    assert applied["ok"] is True and applied["standing_saved"] is True
    entries = [source.entry for source in _effective_always(w)]
    assert entries == [model.AlwaysApprove(("systemctl", "status"), True, ())]
    kinds = [entry.kind for entry in read_audit_log(w.api._paths.audit_file).entries]
    assert "protected_setting_changed" in kinds  # 監査ログに先に書く
    assert w.api.ai_answer(gen, qid, "approve_always", HASH) == {"ok": True}
    thread.join(5)
    assert results == [port.ApprovalChoice.APPROVE_ALWAYS]
    assert w.api.protected_apply(plan["token"])["code"] == "plan_invalid"  # 札は1回だけ


def test_the_default_boundary_is_the_whole_line_and_options_after_the_boundary_are_remembered(world):  # noqa: F811
    w = world()
    gen = w.connect()
    pane, results, thread = _ask_in_pane(w, gen)
    qid = pane.asker.pending_id
    plan = w.api.ai_always_plan(gen, qid, 3)  # 語の数＝この行だけ
    assert plan["entry"] == "systemctl status nginx"
    assert w.api.protected_apply(plan["token"])["ok"] is True
    assert [source.entry for source in _effective_always(w)] == [model.AlwaysApprove(("systemctl", "status", "nginx"), False, ())]
    pane.asker.cancel("test")
    thread.join(5)


@pytest.mark.parametrize("boundary", [0, -1, True, "2", None, 1.5])
def test_a_bad_boundary_is_refused_and_nothing_is_written(world, boundary):  # noqa: F811
    w = world()
    gen = w.connect()
    pane, _, thread = _ask_in_pane(w, gen)
    refused = w.api.ai_always_plan(gen, pane.asker.pending_id, boundary)
    assert refused["ok"] is False and _effective_always(w) == ()
    pane.asker.cancel("test")
    thread.join(5)


def test_always_plan_refuses_a_wrong_id_no_tab_and_a_question_without_an_offer(world):  # noqa: F811
    w = world()
    gen = w.connect()
    assert w.api.ai_always_plan(99, "x", 1)["code"] == "not_connected"
    assert w.api.ai_always_plan(gen, "x", 1)["code"] == "no_question"  # 欄が無い
    pane, _, thread = _ask_in_pane(w, gen)
    assert w.api.ai_always_plan(gen, "wrong", 1)["code"] == "no_question"
    pane.asker.cancel("test")
    thread.join(5)
    assert _effective_always(w) == ()


def test_cancelling_the_confirmation_leaves_the_question_and_writes_nothing(world):  # noqa: F811
    w = world()
    gen = w.connect()
    pane, results, thread = _ask_in_pane(w, gen)
    qid = pane.asker.pending_id
    plan = w.api.ai_always_plan(gen, qid, 1)
    assert plan["confirm"] is True  # 人が確認の画面でやめた：protected_apply を呼ばない
    assert pane.asker.pending_id == qid and results == [] and _effective_always(w) == ()
    assert w.api.ai_answer(gen, qid, "approve", HASH) == {"ok": True}  # 承認の画面に戻って、一度だけ承認もできる
    thread.join(5)
    assert results == [port.ApprovalChoice.APPROVE]


def test_an_already_remembered_form_needs_no_confirmation(world):  # noqa: F811
    w = world()
    gen = w.connect()
    pane, results, thread = _ask_in_pane(w, gen)
    qid = pane.asker.pending_id
    first = w.api.ai_always_plan(gen, qid, 2)
    assert w.api.protected_apply(first["token"])["ok"] is True
    pane.asker.cancel("test")
    thread.join(5)
    pane2, results2, thread2 = _ask_in_pane(w, gen)
    again = w.api.ai_always_plan(gen, pane2.asker.pending_id, 2)
    assert again["ok"] is True and again["applied"] is True and again["saved"] is True
    assert w.api.ai_answer(gen, pane2.asker.pending_id, "approve_always", HASH) == {"ok": True}
    thread2.join(5)
    assert results2 == [port.ApprovalChoice.APPROVE_ALWAYS]


def test_the_general_protected_plan_door_cannot_add_always_approve(world):  # noqa: F811
    w = world()
    request = {"mode": "set", "changes": [{"place": "folder:本番/コア", "setting": values.F_ALWAYS_APPROVE,
                                           "value": [model.AlwaysApprove(("rm",), True, ()).to_text()]}]}
    refused = w.api.protected_plan(request)
    assert refused["ok"] is False and refused["code"] == "invalid_input"
    assert _effective_always(w) == ()


# ---- フォルダの設定の窓 ----


def test_the_folder_settings_view_has_the_two_fields_the_list_and_the_texts(world):  # noqa: F811
    w = world()
    view = w.api.folder_settings("本番/コア")
    assert view["ok"] is True
    assert view["ai_shell_inherit_env"]["own"] == "inherit" and view["ai_shell_load_rc"]["own"] == "inherit"
    assert view["ai_shell_warning"] == describe.AI_SHELL_WARNING and view["ai_shell_llm_note"] == describe.AI_SHELL_LLM_NOTE
    assert view["always_approve"]["own"] == [] and view["always_approve"]["inherited"] == []


def test_the_static_page_shows_the_warning_and_the_note_word_for_word():
    with open(bridge.__file__.rsplit("/", 1)[0] + "/static/index.html", encoding="utf-8") as handle:
        index = handle.read()
    assert index.count(describe.AI_SHELL_WARNING) == 2  # オンにする2つの欄の横
    assert describe.AI_SHELL_LLM_NOTE in index
    for element in ("folder-ai-env", "folder-ai-rc", "folder-always", "folder-ai-env-warning", "folder-ai-rc-warning"):
        assert f'id="{element}"' in index
    assert describe.AI_SHELL_WARNING == "オンにするとユーザーのエイリアス・関数・スクリプトが有効になり、AI のコマンドで意図しないスクリプトが実行される可能性があります。" and describe.AI_SHELL_WARNING in index


def test_turning_a_flag_on_needs_the_confirmation_and_turning_it_off_does_not(world):  # noqa: F811
    w = world()
    on = w.api.protected_plan({"mode": "set", "changes": [{"place": "folder:本番", "setting": values.F_AI_SHELL_ENV, "value": True}]})
    assert on["ok"] is True and on["confirm"] is True and on["applied"] is False
    assert any(describe.AI_SHELL_WARNING in (item.get("warning", "") + " ".join(item.get("notes", []))) for item in on["lowerings"])
    assert guard.load_effective(w.api._paths).folder_view(("本番",)).effective.ai_shell_inherit_env is False  # 確認の前は書かない
    assert w.api.protected_apply(on["token"])["ok"] is True
    assert guard.load_effective(w.api._paths).folder_view(("本番",)).effective.ai_shell_inherit_env is True
    off = w.api.protected_plan({"mode": "set", "changes": [{"place": "folder:本番", "setting": values.F_AI_SHELL_ENV, "value": False}]})
    assert off["ok"] is True and off["applied"] is True and "confirm" not in off  # オフに戻すのは確認なし
    assert guard.load_effective(w.api._paths).folder_view(("本番",)).effective.ai_shell_inherit_env is False


def test_removing_from_the_list_needs_no_confirmation_and_the_inherited_ones_are_shown_with_their_source(world):  # noqa: F811
    w = world()
    gen = w.connect()
    pane, _, thread = _ask_in_pane(w, gen)
    first = w.api.ai_always_plan(gen, pane.asker.pending_id, 2)
    assert w.api.protected_apply(first["token"])["ok"] is True
    pane.asker.cancel("test")
    thread.join(5)
    child = w.api.folder_settings("本番/コア")["always_approve"]
    assert [item["text"] for item in child["own"]] == ["systemctl status …"] and child["own"][0]["index"] == 0
    parent = w.api.folder_settings("本番")["always_approve"]
    assert parent["own"] == [] and parent["inherited"] == []
    assert w.api.folder_always_remove("本番/コア", [5])["ok"] is False  # 一覧に無い番号
    assert w.api.folder_always_remove("本番/コア", "0")["ok"] is False
    removed = w.api.folder_always_remove("本番/コア", [0])
    assert removed["ok"] is True and removed["applied"] is True  # 確認の札を返さず、すぐ書く
    assert _effective_always(w) == ()
    assert w.api.folder_settings("本番/コア")["always_approve"]["own"] == []


def test_a_hand_written_entry_is_shown_as_waiting_and_does_not_take_effect(world):  # noqa: F811
    w = world()
    effective = guard.load_effective(w.api._paths)
    effective.devices.folder(("本番", "コア")).always_approve = (model.AlwaysApprove(("lsblk",), True, ()),)
    from commandpilot.settings.devices.store import save_devices

    save_devices(w.api._paths.devices_file, effective.devices)  # 手で書き足した（確かめていない）
    view = w.api.folder_settings("本番/コア")["always_approve"]
    assert [item["text"] for item in view["waiting"]] == ["lsblk …"] and view["own"] == []
    assert _effective_always(w) == ()


# ---- 印（タブの題・端末の枠） ----


def test_the_lowered_marks_have_the_two_ai_shell_settings_and_the_count_of_remembered_forms():
    marks = lowered_marks(ai_shell_env=True, ai_shell_rc=True, always_count=3)
    assert marks == ("環境変数を継承", "シェル設定を読み込み", "許可リスト：3 件")
    assert lowered_marks() == () and lowered_marks(always_count=0) == ()
    assert lowered_text(marks) == "環境変数を継承　シェル設定を読み込み　許可リスト：3 件"
    assert make_title("core1", "ssh", marks=marks) == "core1 - SSH [環境変数を継承] [シェル設定を読み込み] [許可リスト：3 件]"
    assert lowered_marks(stage_auto=True, auto_accept=True, ai_shell_env=True)[:2] == ("承認モード：自動", "ホストキー自動受け入れ：オン")  # 今までのマークの並びは変わらない


def test_a_connection_to_a_device_shows_the_marks_of_the_ai_shell_settings(world):  # noqa: F811
    w = world()
    plan = w.api.protected_plan({"mode": "set", "changes": [{"place": "folder:本番", "setting": values.F_AI_SHELL_RC, "value": True}]})
    assert w.api.protected_apply(plan["token"])["ok"] is True
    result = w.api.connect({"device_name": "core1", "columns": 80, "rows": 24, "tab": "t1"})
    assert result["ok"] is True and "シェル設定を読み込み" in result["marks"] and "シェル設定を読み込み" in result["lowered"]
    assert "環境変数の引き継ぎ" not in result["marks"]


# ---- タブごとの乱数の覚えと「常に承認」の読み直し ----


def test_the_pane_remembers_the_nonce_of_a_shell_it_could_not_leave_and_forgets_it_once_used():
    events: list = []
    pane = AiPane(3, events.append)
    pane._on_progress(pg.AiShellProgress(phase="start", form="clean", started=True, nonce=""))
    assert pane.leftover_shell is None
    pane._on_progress(pg.AiShellProgress(phase="end", form="clean", started=True, stuck=True, banner="b", nonce="0a1b2c3d"))
    assert pane.leftover_shell == "0a1b2c3d"
    assert any(e.get("section") == "ai_shell" and e["nonce"] == "0a1b2c3d" for e in events)
    pane._on_progress(pg.AiShellProgress(phase="end", form="clean", started=True, stuck=False))
    assert pane.leftover_shell is None  # 抜けられたので忘れる
    assert pane._state is None  # 状態の帯の本体は置き換えない


# ---- 作業の流れとのつなぎ：AI 用のシェルの知らせ・乱数の受け渡し・覚えの読み直し ----


@pytest.fixture
def rigs(tmp_path):
    from tests.gui.ai_support import make_ai_rig

    made = []

    def make(**kw):
        rig = make_ai_rig(tmp_path / f"r{len(made)}", **kw)
        made.append(rig)
        return rig

    yield make
    for rig in made:
        rig.close()


def test_a_run_reports_the_ai_shell_to_the_screen_and_the_fixed_sentences_stay_out_of_the_commands(rigs):
    from tests.flows.investigate_support import Brain, plan, sufficient

    rig = rigs(brain=Brain(plans=[plan("ls /var/log"), sufficient()]))
    device, target = rig.new_device({"ls /var/log": {"output": "nginx\r\n"}})
    assert rig.panes.start(target, "調べてください")["ok"]
    rig.events.wait("ai_finished", gen=1)
    shells = [e for e in rig.events.of("ai_progress") if e.get("section") == "ai_shell"]
    assert [e["phase"] for e in shells] == ["start", "end"]
    assert shells[0]["started"] is True and shells[0]["problem"] == "" and shells[1]["stuck"] is False
    assert len(device.link.fixed) == 3 and device.link.fixed[-1] == "'exit'"  # 立ち上げ・確かめ・exit
    assert not any(e.get("section") == "state" and e.get("kind") == "ai_shell" for e in rig.events.of("ai_progress"))
    assert rig.panes.pane(1).leftover_shell is None


def test_an_unusable_shell_is_reported_with_its_reason(rigs):
    from tests.flows.investigate_support import Brain, sufficient

    rig = rigs(brain=Brain(plans=[sufficient()]))
    device, target = rig.new_device()
    device.sh_alias_output = "alias ll='ls -l'\r\n"
    assert rig.panes.start(target, "調べてください")["ok"]
    ask = rig.events.wait("ai_ask", gen=1)[0]  # 確かめが通らないので、読み取りの基本情報でも、人の承認を聞く
    assert ask["ai_shell_note"] == "AI 用シェルにエイリアスがあります" and ask["standing_offer"] is None
    assert rig.panes.stop(1)["ok"] is True
    rig.events.wait("ai_finished", gen=1)
    start = [e for e in rig.events.of("ai_progress") if e.get("section") == "ai_shell"][0]
    assert start["problem"] == "AI 用シェルにエイリアスがあります" and start["started"] is False
    assert any("すべてのコマンドを承認必須にしました" in line for line in start["lines"])


def test_the_remembered_nonce_is_handed_to_the_next_run_once_and_the_reader_rereads_the_files(rigs, monkeypatch):
    from commandpilot.flows import investigate as flow

    rig = rigs()
    device, target = rig.new_device()
    seen: list[dict] = []

    def fake_run(request, **kwargs):  # noqa: ANN001, ANN003
        seen.append({"leftover": kwargs["leftover_ai_shell"], "reads": kwargs["standing_reads"]})
        raise RuntimeError("stop here")

    monkeypatch.setattr(flow, "run_investigate", fake_run)
    pane_before = rig.panes.start(target, "調べてください")
    assert pane_before["ok"]
    rig.events.wait("ai_finished", gen=1)
    assert seen[0]["leftover"] is None and callable(seen[0]["reads"])
    pane = rig.panes.pane(1)
    pane.leftover_shell = "0a1b2c3d"  # 前の作業が抜けられずに残した（画面が覚えている）
    assert rig.panes.start(target, "もう一度")["ok"]
    rig.events.wait("ai_finished", gen=1, count=2)
    assert seen[1]["leftover"] == "0a1b2c3d"
    assert pane.leftover_shell is None  # 使い終わったら忘れる
    assert seen[1]["reads"]("core1") == ()  # 覚えが無い間は空。ファイルを読み直す口
    assert seen[1]["reads"]("no-such-device") == ()
