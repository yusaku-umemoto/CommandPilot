"""画面の人に聞く口（REQ-45。gui/ai_asker.py）：問いの ID と答えの照合・承認の照合値・取り消し・待てない上限・操作を渡す知らせ・上限の案内。

画面は開かない（知らせは偽の口に集める）。値はすべて架空（アドレスは 192.0.2.0/24）。
"""

from __future__ import annotations

import threading

import pytest

from commandpilot.flows.human import ContinueQuestion, LimitQuestion
from commandpilot.gui.ai_asker import CODE_BAD_ANSWER, CODE_CHANGED, CODE_NO_QUESTION, CODE_STALE, CODE_TOO_SOON, AiAsker
from commandpilot.safety.gate import port
from tests.terminal.fakes import wait_until

HASH = "a" * 64


def approval(binding_hash: str = HASH) -> port.ApprovalQuestion:
    return port.ApprovalQuestion(
        device="core1", hostname="core-sw01.example.local", stage="semi_auto", stage_label="半自動", unit_configured="per_step",
        unit_effective="per_step", unit_note="", commands=("systemctl restart nginx",), send_texts=("systemctl restart nginx; printf end",),
        lines=(port.LineView("systemctl restart nginx", "change", "設定を変える", ("再起動",), ("理由",)),), need_reasons=("設定を変えるため",),
        binding_hash=binding_hash,
    )


class FakeClock:
    """差し替える時計（REQ-46：窓を出してから 1 秒は答えにならない）。

    ふだん（``auto`` が真）は、呼ぶたびに 1 秒進む：問いを出した時刻のあとに答えると、ちょうど 1 秒たっている（1.0 秒は答えになる）。
    時刻を決めて確かめるときは、``auto`` を偽にして ``now`` を直接動かす。
    """

    def __init__(self) -> None:
        self.now = 0.0
        self.auto = True

    def __call__(self) -> float:
        if self.auto:
            self.now += 1.0
        return self.now


class Rig:
    def __init__(self) -> None:
        self.events: list[dict] = []
        self._lock = threading.Lock()
        self.clock = FakeClock()
        self.asker = AiAsker(self._notify, gen=7, clock=self.clock)
        self.results: list = []
        self.threads: list[threading.Thread] = []

    def _notify(self, event: dict) -> None:
        if event["type"] == "ai_ask":  # 画面の代わりに、描き終えた合図を返す（2026-12-09。合図の無い問いは答えにならない）。知らせを並べる前に返す
            self.asker.drawn(event["id"])
        with self._lock:
            self.events.append(event)

    def of(self, kind: str) -> list[dict]:
        with self._lock:
            return [e for e in self.events if e["type"] == kind]

    def ask(self, method, question):  # noqa: ANN001, ANN201
        """問いを別のスレッドで出す（答えるまで戻らない）。出た知らせを返す。"""
        count = len(self.of("ai_ask"))
        thread = threading.Thread(target=lambda: self.results.append(method(question)), daemon=True)
        thread.start()
        self.threads.append(thread)
        assert wait_until(lambda: len(self.of("ai_ask")) > count)
        return self.of("ai_ask")[-1]

    def finish(self) -> None:
        self.asker.cancel("test")
        for thread in self.threads:
            thread.join(5)
            assert not thread.is_alive()


@pytest.fixture
def rig():
    made = Rig()
    yield made
    made.finish()


def test_an_approval_is_not_answered_until_the_person_answers_and_the_ask_has_every_field(rig):
    event = rig.ask(rig.asker.ask_approval, approval())
    assert event["kind"] == "approval" and event["gen"] == 7 and event["id"] and event["binding_hash"] == HASH
    assert event["commands"] == ["systemctl restart nginx"] and event["send_texts"] == ["systemctl restart nginx; printf end"]
    assert event["device"] == "core1" and event["stage_label"] == "半自動" and event["unit"] == "ステップごと"
    assert rig.results == [] and rig.asker.pending_kind == "approval"  # 答えるまで返らない（時間切れも無い）
    assert rig.asker.answer(event["id"], "approve", HASH) == {"ok": True}
    assert wait_until(lambda: rig.results)
    assert rig.results == [port.ApprovalChoice.APPROVE]
    assert rig.asker.pending_kind == ""
    assert any(e["type"] == "ai_ask_close" and e["id"] == event["id"] and e["reason"] == "answered" for e in rig.events)


def test_a_decline_is_a_decline(rig):
    event = rig.ask(rig.asker.ask_approval, approval())
    assert rig.asker.answer(event["id"], "decline", HASH) == {"ok": True}
    assert wait_until(lambda: rig.results) and rig.results == [port.ApprovalChoice.DECLINE]


def test_a_wrong_id_and_an_old_id_are_refused_and_the_question_stays(rig):
    event = rig.ask(rig.asker.ask_approval, approval())
    wrong = rig.asker.answer("zzz", "approve", HASH)
    assert wrong["ok"] is False and wrong["code"] == CODE_STALE
    assert rig.results == [] and rig.asker.pending_kind == "approval"
    assert rig.asker.answer(event["id"], "decline", HASH) == {"ok": True}
    wait_until(lambda: rig.results)
    again = rig.asker.answer(event["id"], "approve", HASH)  # 答えた後の同じ ID（古い ID）
    assert again["ok"] is False and again["code"] == CODE_NO_QUESTION
    event2 = rig.ask(rig.asker.ask_approval, approval())
    assert event2["id"] != event["id"]  # 問いごとに、推測できない新しい ID
    old = rig.asker.answer(event["id"], "approve", HASH)  # 前の問いの ID は、新しい問いには通らない
    assert old["ok"] is False and old["code"] == CODE_STALE
    assert rig.results == [port.ApprovalChoice.DECLINE]


def test_answers_that_are_not_text_or_not_in_the_choices_are_refused(rig):
    event = rig.ask(rig.asker.ask_approval, approval())
    for bad in (None, 1, ["approve"], "OK", "sent", "APPROVE", True):
        refused = rig.asker.answer(event["id"], bad, HASH)
        assert refused["ok"] is False and refused["code"] == CODE_BAD_ANSWER
    for bad_id in (None, 1, ["x"], b"x"):
        assert rig.asker.answer(bad_id, "approve", HASH)["ok"] is False
    assert rig.results == []


def test_an_approval_with_a_wrong_or_missing_hash_is_refused_and_asked_again_with_a_new_id(rig):
    event = rig.ask(rig.asker.ask_approval, approval())
    first_id = event["id"]
    for wrong in ("b" * 64, "", None, 5):
        asked_before = len(rig.of("ai_ask"))
        refused = rig.asker.answer(rig.asker.pending_id, "approve", wrong)
        assert refused["ok"] is False and refused["code"] == CODE_CHANGED and refused["id"] != first_id
        assert wait_until(lambda: len(rig.of("ai_ask")) == asked_before + 1)  # 同じ問いを新しい ID で出し直した
        again = rig.of("ai_ask")[-1]
        assert again["id"] == refused["id"] and again["binding_hash"] == HASH and again["commands"] == event["commands"]
        stale = rig.asker.answer(first_id, "approve", HASH)  # 前の画面は使えない
        assert stale["ok"] is False and stale["code"] == CODE_STALE
        first_id = again["id"]
    assert rig.results == []  # どれも承認になっていない
    assert any(e["type"] == "ai_ask_close" and e["reason"] == "changed" for e in rig.events)
    assert rig.asker.answer(first_id, "approve", HASH) == {"ok": True}  # 正しい照合値なら通る
    assert wait_until(lambda: rig.results) and rig.results == [port.ApprovalChoice.APPROVE]


def test_an_approval_question_without_a_hash_is_never_shown_and_stops_as_awaiting_approval(rig):
    answer = rig.asker.ask_approval(approval(binding_hash=""))
    assert answer == port.NoAnswer(port.StopKind.AWAITING_APPROVAL)
    assert rig.of("ai_ask") == []  # 人に見せない（照合できない承認は作らない）


def test_cancel_makes_every_question_no_answer_and_never_an_approval(rig):
    event = rig.ask(rig.asker.ask_approval, approval())
    rig.asker.cancel("stop")
    assert wait_until(lambda: rig.results)
    assert rig.results == [port.NoAnswer(port.StopKind.AWAITING_APPROVAL)]
    assert any(e["type"] == "ai_ask_close" and e["id"] == event["id"] and e["reason"] == "stop" for e in rig.events)
    late = rig.asker.answer(event["id"], "approve", HASH)  # 取り消した後の答えは受けない
    assert late["ok"] is False
    # 取り消した後の問いは、聞かずに同じ止め方にする
    assert rig.asker.ask_approval(approval()) == port.NoAnswer(port.StopKind.AWAITING_APPROVAL)
    assert rig.asker.ask_send_unknown(port.SendUnknownQuestion("core1", "ls", port.SCENE_TICKET_UNKNOWN)) == port.NoAnswer(port.StopKind.SEND_UNKNOWN)
    assert rig.asker.ask_target_mismatch(port.TargetMismatchQuestion("core1", "x", "core-sw01", "x#")) == port.NoAnswer(port.StopKind.NEEDS_HUMAN)
    assert rig.asker.ask_long_stall(port.LongStallQuestion("core1", "ls", 30.0)) == port.NoAnswer(port.StopKind.NEEDS_HUMAN)
    assert rig.asker.ask_continue(ContinueQuestion("no_new_facts", 2, "x")) is False
    assert rig.asker.ask_limit(LimitQuestion("per_minute", 5, 5, True, 60)) is False
    assert len(rig.of("ai_ask")) == 1  # 新しい問いは画面に出ていない


@pytest.mark.parametrize(
    "method, question, expected",
    [
        ("ask_send_unknown", port.SendUnknownQuestion("core1", "reboot", port.SCENE_DISCONNECT_WHILE_SENDING), port.NoAnswer(port.StopKind.SEND_UNKNOWN)),
        ("ask_target_mismatch", port.TargetMismatchQuestion("core1", "x", "core-sw01", "x#"), port.NoAnswer(port.StopKind.NEEDS_HUMAN)),
        ("ask_long_stall", port.LongStallQuestion("core1", "ls", 30.0), port.NoAnswer(port.StopKind.NEEDS_HUMAN)),
        ("ask_continue", ContinueQuestion("round_limit", 15, "回数の上限"), False),
        ("ask_limit", LimitQuestion("per_minute", 5, 5, True, 60), False),
    ],
)
def test_a_cancel_stops_the_other_questions_too_continue_and_limit_become_stop(rig, method, question, expected):
    rig.ask(getattr(rig.asker, method), question)
    rig.asker.cancel("manual")
    assert wait_until(lambda: rig.results)
    assert rig.results == [expected]


def test_the_five_gate_questions_take_their_choices_and_nothing_else(rig):
    cases = [
        ("ask_send_unknown", port.SendUnknownQuestion("core1", "reboot", port.SCENE_TICKET_UNKNOWN), "not_sent", port.SendUnknownChoice.NOT_SENT, "wait"),
        ("ask_target_mismatch", port.TargetMismatchQuestion("core1", "x", "core-sw01", "x#"), "continue", port.TargetChoice.CONTINUE, "approve"),
        ("ask_long_stall", port.LongStallQuestion("core1", "ls", 30.0), "human_operates", port.StallChoice.HUMAN_OPERATES, "sent"),
    ]
    for method, question, good, expected, bad in cases:
        rig.results.clear()
        event = rig.ask(getattr(rig.asker, method), question)
        refused = rig.asker.answer(event["id"], bad, None)
        assert refused["ok"] is False and refused["code"] == CODE_BAD_ANSWER
        assert rig.asker.answer(event["id"], good, None) == {"ok": True}  # 承認以外は、照合値は要らない
        assert wait_until(lambda: rig.results) and rig.results == [expected]


def test_the_send_unknown_ask_says_it_will_not_resend_and_has_the_three_choices(rig):
    event = rig.ask(rig.asker.ask_send_unknown, port.SendUnknownQuestion("core1", "reboot", port.SCENE_DISCONNECT_AFTER_SENT, after_sent=True))
    assert event["title"] == "送信されましたか？" and "再送信しません" in event["note"] and event["after_sent"] is True
    assert [c["value"] for c in event["choices"]] == ["sent", "not_sent", "unsure"]
    assert "送信した後" in event["scene"]


def test_the_limit_that_can_wait_has_continue_and_a_limit_that_cannot_wait_refuses_continue(rig):
    waiting = rig.ask(rig.asker.ask_limit, LimitQuestion("per_hour", 30, 30, True, 3600))
    assert [c["value"] for c in waiting["choices"]] == ["continue", "stop"] and waiting["can_wait"] is True
    assert rig.asker.answer(waiting["id"], "continue") == {"ok": True}
    assert wait_until(lambda: rig.results) and rig.results == [True]
    rig.results.clear()
    fixed = rig.ask(rig.asker.ask_limit, LimitQuestion("per_task", 30, 30, False, None))
    assert [c["value"] for c in fixed["choices"]] == ["stop"] and fixed["can_wait"] is False
    refused = rig.asker.answer(fixed["id"], "continue")  # 待てない上限で「続ける」は受けない
    assert refused["ok"] is False and refused["code"] == CODE_BAD_ANSWER and rig.results == []
    assert rig.asker.answer(fixed["id"], "stop") == {"ok": True}
    assert wait_until(lambda: rig.results) and rig.results == [False]


def test_the_limit_ask_has_a_guide_for_raising_the_limit_that_only_names_the_file_and_the_item(rig):
    for limit in ("per_minute", "per_hour", "per_day", "per_task", "monthly_yen", "monthly_tokens", "monthly_calls"):
        rig.results.clear()
        event = rig.ask(rig.asker.ask_limit, LimitQuestion(limit, 5, 5, limit.startswith("per_m") or limit in ("per_hour", "per_day"), 60))
        guide = event["guidance"]
        # 月の上限（費用・トークン・回数）は、設定の窓の AI タブでプロファイルごとに直す（REQ-62）。回数の上限は今までどおり [limits]
        expected_item = "[profiles]" if limit.startswith("monthly_") else f"[limits] {limit}"
        assert guide["file"] == "llm-usage.toml" and guide["item"] == expected_item
        if limit.startswith("monthly_"):
            assert "AI タブ" in guide["text"]
        assert "次回の調査から" in guide["text"] and "実行中の作業には影響しません" in guide["text"]
        assert event["limit"] == limit and event["limit_text"]
        rig.asker.answer(event["id"], "stop")
        wait_until(lambda: rig.results)


def test_the_continue_question_has_continue_and_stop(rig):
    event = rig.ask(rig.asker.ask_continue, ContinueQuestion("replan_again", 3, "同じ理由での計画のやり直しが2回目になりました"))
    assert event["kind"] == "continue" and [c["value"] for c in event["choices"]] == ["continue", "stop"] and event["rounds"] == 3
    assert rig.asker.answer(event["id"], "continue") == {"ok": True}
    assert wait_until(lambda: rig.results) and rig.results == [True]


def test_handing_over_only_shows_a_notice_and_does_not_wait(rig):
    answer = rig.asker.hand_over(port.HandoverQuestion("core1", port.HANDOVER_PASSWORD, command="ls", detail="d", notes=("n",)))
    assert answer is port.HandoverAck.SHOWN
    (event,) = rig.of("ai_handover")
    assert event["handover"] == "password" and "パスワード" in event["text"] and event["command"] == "ls" and event["notes"] == ["n"]
    assert rig.asker.pending_kind == ""  # 待たない


def test_hidden_characters_and_long_texts_from_the_device_are_made_visible_and_cut(rig):
    evil = "rm -rf /‮/tmp​\x1b[31m"
    question = port.ApprovalQuestion(
        device="core‮1", hostname="h⁦", stage="semi_auto", stage_label="半自動", unit_configured="per_step", unit_effective="per_step",
        unit_note="", commands=(evil,), send_texts=(evil,), lines=(port.LineView(evil, "change", "変更", (), (evil,), llm_judgment=evil),),
        need_reasons=("理由",), binding_hash=HASH,
    )
    event = rig.ask(rig.asker.ask_approval, question)
    flat = str(event)
    for raw in ("‮", "​", "\x1b", "⁦"):
        assert raw not in flat
    assert "\\u202e" in event["commands"][0] and "\\u200b" in event["commands"][0] and "\\x1b" in event["commands"][0]
    assert event["device"] == "core\\u202e1" and event["lines"][0]["llm_judgment"].count("\\u202e") == 1
    rig.asker.cancel("test")
    rig.threads[-1].join(5)
    from commandpilot.gui import ai_view

    assert len(ai_view.shown("x" * 5000)) <= ai_view.MAX_TEXT_CHARS + 1  # 長すぎる文は切る


def test_two_questions_are_never_pending_at_once_the_gate_waits_for_the_first(rig):
    rig.ask(rig.asker.ask_continue, ContinueQuestion("no_new_facts", 2, "x"))
    assert rig.asker.pending_kind == "continue"
    assert len(rig.of("ai_ask")) == 1


# ---------------------------------------------------------------- REQ-46：窓を出してから 1 秒は答えにならない


def at(rig: Rig, seconds: float) -> None:
    """時計を決めた時刻にする（以後は自動で進めない）。"""
    rig.clock.auto = False
    rig.clock.now = seconds


def test_an_answer_less_than_one_second_after_the_window_was_shown_is_refused_and_the_question_stays_with_the_same_id(rig):
    at(rig, 10.0)
    event = rig.ask(rig.asker.ask_approval, approval())
    for early in (10.0, 10.5, 10.999):
        at(rig, early)
        refused = rig.asker.answer(event["id"], "approve", HASH)
        assert refused["ok"] is False and refused["code"] == CODE_TOO_SOON
        assert "1秒間は操作できません" in refused["message"] and "もう一度押してください" in refused["message"]
        assert rig.asker.pending_id == event["id"] and rig.asker.pending_kind == "approval"  # 問いは同じ ID のまま残る
    assert rig.results == [] and len(rig.of("ai_ask")) == 1  # 出し直していない
    assert not any(e["type"] == "ai_ask_close" for e in rig.events)
    at(rig, 11.0)  # ちょうど 1.0 秒は答えになる
    assert rig.asker.answer(event["id"], "approve", HASH) == {"ok": True}
    assert wait_until(lambda: rig.results) and rig.results == [port.ApprovalChoice.APPROVE]


def test_a_decline_is_also_held_for_one_second(rig):
    at(rig, 0.0)
    event = rig.ask(rig.asker.ask_approval, approval())
    at(rig, 0.4)
    assert rig.asker.answer(event["id"], "decline", HASH)["code"] == CODE_TOO_SOON
    at(rig, 1.5)
    assert rig.asker.answer(event["id"], "decline", HASH) == {"ok": True}
    assert wait_until(lambda: rig.results) and rig.results == [port.ApprovalChoice.DECLINE]


def test_the_next_window_shown_right_after_an_answer_is_also_held_for_one_second(rig):
    at(rig, 10.0)
    first = rig.ask(rig.asker.ask_approval, approval())
    at(rig, 11.0)
    assert rig.asker.answer(first["id"], "approve", HASH) == {"ok": True}
    assert wait_until(lambda: rig.results)
    at(rig, 11.2)  # 答えた直後に次の承認が出た
    second = rig.ask(rig.asker.ask_approval, approval())
    assert second["id"] != first["id"]
    at(rig, 11.7)  # ダブルクリックの2回目・押しっぱなしの繰り返しは、新しい窓に入らない
    refused = rig.asker.answer(second["id"], "approve", HASH)
    assert refused["ok"] is False and refused["code"] == CODE_TOO_SOON
    assert rig.results == [port.ApprovalChoice.APPROVE] and rig.asker.pending_id == second["id"]
    at(rig, 12.2)
    assert rig.asker.answer(second["id"], "approve", HASH) == {"ok": True}
    assert wait_until(lambda: len(rig.results) == 2)


def test_a_window_asked_again_after_a_changed_hash_is_held_for_one_second_again(rig):
    at(rig, 10.0)
    event = rig.ask(rig.asker.ask_approval, approval())
    at(rig, 11.0)
    changed = rig.asker.answer(event["id"], "approve", "b" * 64)  # 照合値が合わない：出し直す（この時刻から数え直す）
    assert changed["ok"] is False and changed["code"] == CODE_CHANGED
    assert wait_until(lambda: len(rig.of("ai_ask")) == 2)
    at(rig, 11.5)
    refused = rig.asker.answer(changed["id"], "approve", HASH)
    assert refused["ok"] is False and refused["code"] == CODE_TOO_SOON and rig.asker.pending_id == changed["id"]
    at(rig, 12.0)
    assert rig.asker.answer(changed["id"], "approve", HASH) == {"ok": True}
    assert wait_until(lambda: rig.results) and rig.results == [port.ApprovalChoice.APPROVE]


def test_an_answer_that_is_too_soon_never_causes_a_reissue_even_with_a_wrong_hash(rig):
    at(rig, 10.0)
    event = rig.ask(rig.asker.ask_approval, approval())
    at(rig, 10.3)
    refused = rig.asker.answer(event["id"], "approve", "b" * 64)  # 1秒未満は、照合値を見る前に断る（出し直さない）
    assert refused["ok"] is False and refused["code"] == CODE_TOO_SOON and "id" not in refused
    assert rig.asker.pending_id == event["id"] and len(rig.of("ai_ask")) == 1
    assert not any(e["type"] == "ai_ask_close" for e in rig.events)
    at(rig, 11.0)
    assert rig.asker.answer(event["id"], "approve", "b" * 64)["code"] == CODE_CHANGED  # 1秒たてば、今までどおり照合値を見る


def test_a_wrong_id_and_a_choice_that_is_not_allowed_are_refused_for_their_own_reasons_before_the_wait(rig):
    at(rig, 10.0)
    event = rig.ask(rig.asker.ask_approval, approval())
    at(rig, 10.1)
    assert rig.asker.answer("zzz", "approve", HASH)["code"] == CODE_STALE
    assert rig.asker.answer(event["id"], "sent", HASH)["code"] == CODE_BAD_ANSWER


@pytest.mark.parametrize(
    "method, question, good, expected",
    [
        ("ask_send_unknown", port.SendUnknownQuestion("core1", "reboot", port.SCENE_TICKET_UNKNOWN), "not_sent", port.SendUnknownChoice.NOT_SENT),
        ("ask_target_mismatch", port.TargetMismatchQuestion("core1", "x", "core-sw01", "x#"), "continue", port.TargetChoice.CONTINUE),
        ("ask_long_stall", port.LongStallQuestion("core1", "ls", 30.0), "human_operates", port.StallChoice.HUMAN_OPERATES),
        ("ask_continue", ContinueQuestion("round_limit", 15, "回数の上限"), "continue", True),
        ("ask_limit", LimitQuestion("per_hour", 30, 30, True, 3600), "continue", True),
    ],
)
def test_the_other_questions_are_held_for_one_second_too(rig, method, question, good, expected):
    at(rig, 100.0)
    event = rig.ask(getattr(rig.asker, method), question)
    at(rig, 100.5)
    refused = rig.asker.answer(event["id"], good)
    assert refused["ok"] is False and refused["code"] == CODE_TOO_SOON and rig.results == []
    at(rig, 101.0)
    assert rig.asker.answer(event["id"], good) == {"ok": True}
    assert wait_until(lambda: rig.results) and rig.results == [expected]


def test_the_default_clock_does_not_go_back_when_the_wall_clock_is_set_back():
    import time

    from commandpilot.gui.ai_pane import AiHooks

    assert AiAsker(lambda event: None, gen=1)._clock is time.monotonic  # noqa: SLF001
    assert AiHooks().ask_clock is time.monotonic
