"""画面の AI の欄へ送る中身（REQ-45。gui/ai_view.py）：承認の中身の全項目・CLI と同じ見せ方・見えない文字と長い文・報告のテキスト・再起動の後の記録。

値はすべて架空（アドレスは 192.0.2.0/24）。
"""

from __future__ import annotations

from commandpilot.cli import render_gate
from commandpilot.flows import progress as pg
from commandpilot.flows.investigate import CriterionResult, EvidenceItem, InvestigateOutcome, Report, StepRecord
from commandpilot.gui import ai_view
from commandpilot.safety.gate import port
from commandpilot.tasks.unfinished import SENDING_ONLY, UNKNOWN, SentItem, UnfinishedTask

EVIL = "rm -rf /‮/tmp​\x1b[31m\x07"


def full_question(**more) -> port.ApprovalQuestion:  # noqa: ANN003
    fields = dict(
        device="core1", hostname="core-sw01.example.local", stage="semi_auto", stage_label="半自動", unit_configured="per_plan",
        unit_effective="per_step", unit_note="設定は「計画を1回」ですが、この依頼では1手ごとに承認します",
        commands=("systemctl restart nginx", "df -h"), send_texts=("systemctl restart nginx; printf end1", "df -h; printf end2"),
        lines=(
            port.LineView("systemctl restart nginx", "change", "設定を変える", ("再起動",), ("一覧に当たった",), opaque=True,
                          danger_words=("rm",), llm_judgment="LLM は「読み取り」と判定（モデル fake-llm）"),
            port.LineView("df -h", "read", "読み取り", (), ()),
        ),
        need_reasons=("設定を変えるため",), heavy_read=True, must_off=("危険", "外への送信"), batch=True, binding_hash="c" * 64,
    )
    fields.update(more)
    return port.ApprovalQuestion(**fields)


def test_the_approval_view_has_every_item_the_adr_asks_for():
    view = ai_view.approval_view(full_question())
    assert view["kind"] == "approval" and view["device"] == "core1" and view["hostname"] == "core-sw01.example.local"
    assert view["stage_label"] == "半自動" and view["unit"] == "ステップごと" and "計画を1回" in view["unit_note"]
    assert view["commands"] == ["systemctl restart nginx", "df -h"]  # 素のコマンド
    assert view["send_texts"] == ["systemctl restart nginx; printf end1", "df -h; printf end2"]  # 実際に送る文字
    first, second = view["lines"]
    assert first["label"] == "設定を変える" and first["marks"] == ["再起動"] and first["reasons"] == ["一覧に当たった"]  # 分類と理由・印
    assert first["opaque"] is True and first["danger_words"] == ["rm"] and "LLM は" in first["llm_judgment"]  # 「LLM の判定」・中身の見えない実行
    assert second["label"] == "読み取り" and second["opaque"] is False and second["llm_judgment"] == ""
    assert view["heavy_read"] is True and view["need_reasons"] == ["設定を変えるため"] and view["must_off"] == ["危険", "外への送信"]
    assert view["binding_hash"] == "c" * 64 and view["batch"] is True
    assert [c["value"] for c in view["choices"]] == ["approve", "decline"]


def test_the_answer_to_a_confirm_question_shows_the_question_and_the_reply():
    view = ai_view.approval_view(full_question(reply_to="Are you sure? [y/N]", reply="y", commands=("reboot",), send_texts=("y",)))
    assert "機器の確認プロンプトへの応答" in view["title"] and view["reply_to"] == "Are you sure? [y/N]" and view["reply"] == "y"


def test_the_texts_are_the_same_as_the_cli_shows_for_every_question_kind():
    question = full_question(commands=(EVIL,), send_texts=(EVIL,), device=EVIL)
    view = ai_view.approval_view(question)
    cli = render_gate.render_approval(question)
    assert view["commands"] == [render_gate.safe(EVIL)] and view["device"] == render_gate.safe(EVIL)
    assert f"    {view['commands'][0]}" in cli  # CLI の承認の文にも、同じ直し方で入っている
    for scene in port.SEND_UNKNOWN_SCENES:
        shown = ai_view.send_unknown_view(port.SendUnknownQuestion("core1", "ls", scene))["scene"]
        assert shown in render_gate.render_send_unknown(port.SendUnknownQuestion("core1", "ls", scene))
    for kind in port.HANDOVER_KINDS:
        text = ai_view.handover_view(port.HandoverQuestion("core1", kind))["text"]
        assert text in render_gate.render_handover(port.HandoverQuestion("core1", kind))


def test_hidden_characters_become_escapes_in_every_view_and_nothing_raw_is_left():
    views = [
        ai_view.approval_view(full_question(commands=(EVIL,), send_texts=(EVIL,), device=EVIL, hostname=EVIL, unit_note=EVIL)),
        ai_view.send_unknown_view(port.SendUnknownQuestion(EVIL, EVIL, port.SCENE_TICKET_UNKNOWN)),
        ai_view.target_mismatch_view(port.TargetMismatchQuestion(EVIL, EVIL, EVIL, EVIL)),
        ai_view.long_stall_view(port.LongStallQuestion(EVIL, EVIL, 10.0)),
        ai_view.handover_view(port.HandoverQuestion(EVIL, port.HANDOVER_FULLSCREEN, command=EVIL, detail=EVIL, notes=(EVIL,))),
        ai_view.step_view(pg.StepProgress(1, "investigate", EVIL, reason=EVIL, llm_judgment=EVIL, marks=(EVIL,), log_file=EVIL)),
    ]
    for view in views:
        text = str(view)
        for raw in ("‮", "​", "\x1b", "\x07"):
            assert raw not in text, (view.get("kind"), raw)
        assert "\\u202e" in text
    assert "\\x1b" in str(views[0])


def test_what_the_person_judges_is_never_cut_however_long_it_is():
    """承認は全文に結び付く。素のコマンド・実際に送る文字・機器の質問・送る答え・「送られましたか？」のコマンドは、切らずに全文を出す（見えない文字は直す）。"""
    long = "echo " + "x" * 10_000 + " ; rm -rf /tmp/last-part"
    view = ai_view.approval_view(full_question(commands=(long,), send_texts=(long + "; printf end",), reply_to=long, reply=long))
    assert view["commands"] == [long] and view["send_texts"] == [long + "; printf end"]
    assert view["reply_to"] == long and view["reply"] == long
    assert view["commands"][0].endswith("rm -rf /tmp/last-part") and "…" not in view["commands"][0]
    assert ai_view.send_unknown_view(port.SendUnknownQuestion("core1", long, port.SCENE_TICKET_UNKNOWN))["command"] == long
    assert ai_view.long_stall_view(port.LongStallQuestion("core1", long, 5.0))["command"] == long
    hidden = ai_view.approval_view(full_question(commands=(long + "‮",)))
    assert hidden["commands"][0].endswith("\\u202e")  # 長くても、見えない文字は直す


def test_a_long_text_that_is_not_for_judging_is_still_cut():
    assert len(ai_view.shown("x" * 10_000)) <= ai_view.MAX_TEXT_CHARS + 1


def test_the_step_view_has_the_command_the_class_the_marks_the_llm_judgment_the_sent_state_and_the_log_position():
    view = ai_view.step_view(pg.StepProgress(
        3, "investigate", "ls /var/log", category="read", category_label="読み取り", marks=("LLM の判定",), llm_judgment="読み取りと判定", sent=pg.UNKNOWN,
        result=pg.RESULT_NONE, reason="送れたか不明", log_file="log-core1.raw.log", log_chars=1234))
    assert view["command"] == "ls /var/log" and view["category_label"] == "読み取り" and view["marks"] == ["LLM の判定"]
    assert view["llm_judgment"] == "読み取りと判定" and view["sent_text"] == "送信結果不明" and view["log_chars"] == 1234
    assert view["log_file"] == "log-core1.raw.log" and view["phase_text"] == "調査"
    refused = ai_view.step_view(pg.StepProgress(4, "investigate", "rm x", sent=pg.REFUSED, category_label=""))
    assert refused["sent_text"] == "拒否（未送信）" and refused["category_label"] == "分類なし"
    waiting = ai_view.step_view(pg.StepProgress(5, "investigate", "touch x", sent=pg.AWAITING_APPROVAL))
    assert "承認待ち" in waiting["sent_text"]


def test_the_state_view_has_the_stage_the_unit_the_must_off_items_the_profile_the_destination_the_calls_and_the_cost():
    state = pg.StateProgress(stage="semi_auto", unit="per_step", must_off=("危険",), llm_profile="p1", calls=4, rounds=2, max_rounds=15, cost_yen=1.5, unpriced_calls=1)
    view = ai_view.state_view(state, profile_name="偽の LLM", destination="192.0.2.11:22")
    assert view["stage_label"] == "半自動" and view["unit"] == "ステップごと" and view["must_off"] == ["危険"]
    assert view["profile"] == "偽の LLM" and view["destination"] == "192.0.2.11:22" and view["calls"] == 4
    assert "1.50 円" in view["cost_text"] and "1 回" in view["cost_text"]
    assert ai_view.cost_text(0.0, 0) == "約 0.00 円"


def test_the_state_view_has_the_usage_line_of_the_main_profile_in_the_four_forms():
    """REQ-62：状態の帯に、縛り方に合わせた今月の使用量の1行を出す。取れなかったときは空（今までの表示のまま）。"""
    base = dict(stage="semi_auto", unit="per_step", llm_profile="p1", calls=1, rounds=1, max_rounds=15)

    def line(usage):  # noqa: ANN001, ANN202
        return ai_view.state_view(pg.StateProgress(**base, usage=usage))["usage_text"]

    assert line(pg.LlmUsage("yen", 3000, 5, 1000, 1234.4)) == "今月 1,234円／3,000円"
    assert line(pg.LlmUsage("tokens", 20_000_000, 5, 1_200_000, 0.0)) == "今月 120万トークン／2,000万トークン"
    assert line(pg.LlmUsage("calls", 3000, 42, 0, 0.0, False)) == "今月 42回／3,000回"
    assert line(pg.LlmUsage("none", None, 42, 0, 0.0, False)) == "上限なし（今月 42回・トークン不明）"
    assert line(None) == "" and ai_view.state_view(pg.StateProgress(**base))["usage_text"] == ""
    state = ai_view.state_view(pg.StateProgress(**base, usage=pg.LlmUsage("calls", 3000, 42, 0, 0.0, False)))
    text = ai_view.report_text(device="core1", ask="x", state=state, steps=[], approvals=[], questions=[], outcome=None)
    assert "使用量：今月 42回／3,000回" in text  # 報告のテキスト（コピー・書き出し）にも入る


def test_the_limit_names_include_the_monthly_token_and_call_limits():
    for limit in ("monthly_tokens", "monthly_calls"):
        assert ai_view.LIMIT_NAMES[limit] and ai_view.limit_guidance(limit)["item"] == "[profiles]"


def test_the_limit_guide_names_the_usage_file_and_the_item():
    guide = ai_view.limit_guidance("per_minute")
    assert guide["file"] == "llm-usage.toml" and guide["item"] == "[limits] per_minute" and "実行中の作業には影響しません" in guide["text"]
    # 月の上限は、設定の窓の AI タブでプロファイルごとに直す（REQ-62）
    monthly = ai_view.limit_guidance("monthly_yen")
    assert monthly["file"] == "llm-usage.toml" and monthly["item"] == "[profiles]" and "AI タブ" in monthly["text"]
    assert "実行中の作業には影響しません" in monthly["text"]


def outcome(report: Report | None, **more) -> InvestigateOutcome:  # noqa: ANN003
    steps = (StepRecord(1, "base_info", "hostname", "read", "読み取り", (), False, "", pg.SENT, pg.RESULT_DONE),)
    fields = dict(exit_code=0, reason="sufficient", end_kind="completed", device="core1", report=report, steps=steps, task_id="T20261117-090000-ab12")
    fields.update(more)
    return InvestigateOutcome(**fields)


def test_the_report_text_has_the_cli_headings_and_what_the_screen_showed():
    report = Report(
        conclusion="app が止まっていた", evidence=(EvidenceItem("F1", "systemctl status app", "inactive"),),
        criteria_results=(CriterionResult("C1", "原因が分かる", True),), unknowns=("原因は不明",), next_steps=("ログを見る",),
        task_id="T20261117-090000-ab12", made_by="llm",
    )
    out = ai_view.outcome_view(outcome(report))
    state = ai_view.state_view(pg.StateProgress(stage="semi_auto", unit="per_step", calls=2, rounds=1, max_rounds=15, cost_yen=0.0), profile_name="偽の LLM", destination="192.0.2.11:22")
    step = ai_view.step_view(pg.StepProgress(1, "base_info", "hostname", category_label="読み取り", sent=pg.SENT, result=pg.RESULT_DONE))
    approval = ai_view.progress_view(pg.ApprovalProgress("touch x", True, "decline"))
    question = ai_view.progress_view(pg.QuestionProgress("continue", "2周続けて新しい事実が出ません", "stop"))
    text = ai_view.report_text(device="core1", ask="nginx を調べて", state=state, steps=[step], approvals=[approval], questions=[question], outcome=out)
    for heading in ("【依頼】", "【レポート】", "【ステータス】", "【進捗】", "【承認】", "【質問】"):
        assert heading in text
    # REQ-77：報告を先に（依頼 → レポート → ステータス → 進捗 → 承認 → 質問）。レポートの中は 結論 → 確かめた項目 → 未解明の点 → 推奨する次の対応 → 詳しい根拠
    assert text.index("【依頼】") < text.index("【レポート】") < text.index("【ステータス】") < text.index("【進捗】") < text.index("【承認】") < text.index("【質問】")
    assert text.index("【結論】") < text.index("【確かめた項目】") < text.index("【未解明の点】") < text.index("【推奨する次の対応】") < text.index("【詳しい根拠】") < text.index("【ステータス】")
    for word in ("nginx を調べて", "半自動", "192.0.2.11:22", "hostname", "拒否されました", "中止してレポートを作成します", "app が止まっていた", "systemctl status app", "原因が分かる", "ログを見る"):
        assert word in text, word


def test_an_always_approval_is_shown_as_approved_in_the_list_and_the_report_text():
    """REQ-63：「常に承認」で答えた行が、「聞ける人がいないので、止めました」にならない。"""
    approval = ai_view.progress_view(pg.ApprovalProgress("mytool show", True, "approve_always"))
    assert approval["answer"] == "approve_always" and approval["text"].startswith("今後も許可されました")
    assert "止めました" not in approval["text"]
    text = ai_view.report_text(device="core1", ask="x", state=None, steps=[], approvals=[approval], questions=[], outcome=None)
    assert "mytool show：今後も許可されました" in text and "聞ける人がいない" not in text


def test_the_report_text_when_nothing_ended_or_when_stopped_without_a_report():
    text = ai_view.report_text(device="core1", ask="x", state=None, steps=[], approvals=[], questions=[], outcome=None)
    assert "（まだ終了していません）" in text and text.count("（なし）") >= 4
    stopped = ai_view.outcome_view(outcome(None, exit_code=130, end_kind="interrupted", stop_reason="interrupted", detail="中止されました"))
    text = ai_view.report_text(device="core1", ask="x", state=None, steps=stopped["steps"], approvals=[], questions=[], outcome=stopped)
    assert "中止しました（終了コード 130）" in text and "理由：中止されました" in text


def test_the_unfinished_view_makes_the_unknown_ones_stand_out_and_has_nothing_to_resume():
    task = UnfinishedTask(
        task_id="T20261117-090000-ab12", device="core1", ask="nginx を調べて", started_at="2026-11-17T09:00:00+09:00", last_at="2026-11-17T09:05:00+09:00",
        entrance="gui", sent=(SentItem("hostname", "sent"), SentItem("reboot", UNKNOWN, "ticket_unknown"), SentItem("ls", SENDING_ONLY)), memo=("ホスト名は web01",),
    )
    view = ai_view.unfinished_view(task)
    assert view["has_unknown"] is True and view["readable"] is True and "CLI で実行中の作業の可能性があります" in view["notice"] and "作業は再開しません" in view["notice"]
    assert [(entry["command"], entry["unknown"]) for entry in view["sent"]] == [("hostname", False), ("reboot", True), ("ls", True)]
    assert "送信します" in view["sent"][2]["text"] and view["memo"] == ["ホスト名は web01"]
    assert view["started_at"] and view["last_at"] and view["ask"] == "nginx を調べて"
    forbidden = ("resume", "continue", "run_", "restart")
    assert not [key for key in view if any(word in key for word in forbidden)]  # 続きから動かすための欄は持たない
    clean = ai_view.unfinished_view(UnfinishedTask("T20261117-090001-cd34", device="core1", sent=(SentItem("hostname", "sent"),)))
    assert clean["has_unknown"] is False


TARGETS = (
    pg.LlmTarget("strong", "考えるほう", "https://api.example.invalid/v1", False),
    pg.LlmTarget("fast", "主のプロファイル", "/opt/lab/claude", True),
)


def test_the_state_view_lists_every_destination_when_one_differs_and_marks_the_replaced_one():
    """REQ-57：主と違う送り先を使う役割・部品があるときは、使う先を全部出す。代わりに呼ぶ先には「（代わり）」。"""
    state = pg.StateProgress(stage="semi_auto", unit="per_step", llm_profile="主", llm_targets=TARGETS, calls=1, rounds=1, max_rounds=15)
    view = ai_view.state_view(state, profile_name="主のプロファイル", destination="192.0.2.11:22")
    assert [t["label"] for t in view["targets"]] == ["strong", "fast"]
    assert view["targets"][1]["substituted"] is True and view["targets"][0]["substituted"] is False
    assert view["targets_text"] == "strong 考えるほう（https://api.example.invalid/v1）／fast 主のプロファイル（代わり）（/opt/lab/claude）"
    plain = ai_view.state_view(pg.StateProgress(stage="semi_auto", unit="per_step", llm_profile="主"))
    assert plain["targets"] == [] and plain["targets_text"] == ""  # 主だけなら、今までの表示のまま


def test_a_substitution_notice_is_a_progress_item_but_not_a_step():
    item = pg.SubstitutionProgress("read_output", "fast", "速いほう", "主", "folder_not_allowed", "fast（出力の読み取り）は「速いほう」の許可が無いので、「主」で代わりに呼びました")
    view = ai_view.progress_view(item)
    assert view["section"] == pg.SECTION_PROGRESS and view["kind"] == ai_view.KIND_SUBSTITUTED and "number" not in view
    assert view["text"].startswith("fast（出力の読み取り）は「速いほう」の許可が無いので")
    assert pg.section_of(item) == pg.SECTION_PROGRESS


def test_the_report_text_has_every_destination_and_the_replacement_notices():
    state = ai_view.state_view(pg.StateProgress(stage="semi_auto", unit="per_step", llm_targets=TARGETS, calls=2, rounds=1, max_rounds=15), profile_name="主", destination="192.0.2.11:22")
    notice = ai_view.progress_view(pg.SubstitutionProgress("report", "strong", "高いほう", "主", "key_missing", "strong（報告）は「高いほう」のキーが使えないので、「主」で代わりに呼びました"))
    text = ai_view.report_text(device="core1", ask="x", state=state, steps=[], approvals=[], questions=[], outcome=None, substitutions=[notice])
    assert "LLM：strong 考えるほう（https://api.example.invalid/v1）／fast 主のプロファイル（代わり）（/opt/lab/claude）　接続先の機器：192.0.2.11:22" in text  # 接続先の機器も残す
    assert "strong（報告）は「高いほう」のキーが使えないので、「主」で代わりに呼びました" in text
    progress_part = text.split("【進捗】")[1].split("【承認】")[0]
    assert "代わりに呼びました" in progress_part  # 進み具合の欄に出る
    assert "（なし）" in progress_part or "代わりに呼びました" in progress_part


def test_an_old_state_without_targets_still_makes_the_report_text():
    state = ai_view.state_view(pg.StateProgress(stage="semi_auto", unit="per_step", llm_profile="主"), profile_name="主", destination="192.0.2.11:22")
    text = ai_view.report_text(device="core1", ask="x", state=state, steps=[], approvals=[], questions=[], outcome=None)
    assert "LLM：主　接続先：192.0.2.11:22" in text


def test_an_unreadable_record_is_shown_with_the_problem_only():
    view = ai_view.unfinished_view(UnfinishedTask("T20261117-090006-ffff", readable=False, problem="記録を読めません（T20261117-090006-ffff.jsonl：TaskRecordError）"))
    assert view["readable"] is False and "読めません" in view["problem"] and view["sent"] == [] and view["has_unknown"] is False
