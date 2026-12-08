"""AI の欄から頼む、登録コマンド・表示・接続とログの既定値の変更を、画面の側で行う（REQ-99。ADR-0046 決定1・2（区分 C）・4・6）。
案・値の確かめ・行ごとの確かめは ``flows/app_settings.py``（画面を知らない）、ここは「見せて、行う所」。``gui/app_actions.py`` の流れが呼ぶ。

流れ（どれも、人が押すまで先へ進まない。押すまで、config.toml・commands.toml・devices.json に何も書かない）：

1. 案を作る（``build_plan``）：登録コマンドの中身（body）・保存先は、利用者が依頼の文に書いた文字そのままだけ（外れたら理由を出して終わる。表も出さない）
2. **確かめの表**（会話の中のカード ``edit_table``。REQ-98 と同じカード。新しいカードは作らない）：設定の欄ごとに1行「今の値 → 新しい値」。登録コマンドは1つを1行（名前・説明・送り方・中身の行）。
   置き場所とフォントは選べる欄。行ごとにチェックを外せる。**戻せない**ので、「設定の変更は［元に戻す］で戻せません。今の値を見て、頼み直せます」を添える（``undo_note`` は空）。
   チェック・置き場所・フォントを選び直したら、本体が表を作り直して出し直す（LLM は呼ばない）
3. ［実行］：設定を読み直し、表を出したときと違えば断って出し直す（REQ-97・98 と同じ）。監査ログ（``ai_app_action``。「行う前」。操作の名前と設定の名前だけで、値は入れない）を書けたときだけ、
   画面の保存と同じ口（登録コマンドは ``commands_save``、表示は ``comfort_save``、接続の既定値・ログは ``comfort_extra_save``。値の確かめも同じ）で保存する。
   保存できたら、知らせ ``ai_app_settings`` を画面へ送る（画面が表示・接続の既定値をすぐ入れ替え、会話に変えた行と「戻せません」を出す）
4. 作業記録に結果を書く（``settings_saved``・``cancelled``・``refused``・``stale`` など）

設定の変更は戻さない（ADR-0046 決定2：1回戻すは機器一覧の変更だけ）。AI は機器へ何も送らない（登録コマンドは、人が後で機器へ送る定型のコマンドを足すだけ）。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Final

from commandpilot.flows import app_action as app_flow
from commandpilot.flows import app_settings as st
from commandpilot.gui import ai_view
from commandpilot.gui.ai_asker import EditAnswer
from commandpilot.gui.app_register import (
    STOP_CANCELLED,
    STOP_DONE,
    STOP_FAILED,
    STOP_INTERRUPTED,
    STOP_REFUSED,
    RegisterContext,
)
from commandpilot.parts import app_ops

PHASE_BEFORE: Final = "before"

TEXT_STOPPED: Final = "中止しました。何も変更していません"
TEXT_CANCELLED: Final = "やめました。何も変更していません"
TEXT_CHANGED: Final = "設定が確認した後に変わりました。確認の表を作り直しました"
TEXT_AUDIT_FAILED: Final = "監査ログに書けないため、行いません。何も変更していません"
TEXT_NO_SAVER: Final = "設定を保存する口を使えません。何も変更していません"
TEXT_UNDO_NOTE: Final = "設定の変更は［元に戻す］で戻せません。今の値を見て、頼み直せます"
TEXT_TABLE_NOTE: Final = "変わる所を確認してください。チェックを付けた行だけを行います（［実行］を押すまで、設定は変わりません）"
TEXT_UNDO_NOTE_AFTER: Final = "この変更は［元に戻す］で戻せません。今の値は設定の画面で見られます。頼み直すこともできます"

DONE_LINES: Final = {
    app_ops.ADD_COMMAND: "登録コマンドを追加しました",
    app_ops.EDIT_COMMAND: "登録コマンドを編集しました",
    app_ops.SET_DISPLAY: "表示を変更しました",
    app_ops.SET_CONNECT_DEFAULTS: "接続の既定値を変更しました",
    app_ops.SET_LOG_DEFAULTS: "端末ログの既定を変更しました",
}


def is_settings_op(op: str) -> bool:
    """この依頼の流れで行う区分 C の設定の操作か。"""
    return op in app_ops.SETTINGS_OPS


def _view(plan: st.Plan, ev: st.Evaluation, dest: int | None, note: str) -> dict[str, Any]:
    selected = set(ev.selected)
    rows = [
        ai_view.edit_row_item(index=row.index, title=row.title, lines=row.lines, details=row.details, note=row.note, error=row.error, mark="",
                              checked=row.index in selected)
        for row in ev.rows
    ]
    notes = [*plan.notes]
    if plan.next_note:
        notes.append(plan.next_note)
    notes.append(TEXT_UNDO_NOTE)
    return ai_view.edit_table_view(
        op=plan.op, title=st.TITLES.get(plan.op, "設定の変更の確認"), note=note or TEXT_TABLE_NOTE, rows=rows, exclusive=plan.exclusive, dests=list(plan.dests),
        dest_label=plan.dest_label, dest_chosen=dest, problem=ev.problem, run_label=st.execute_label(plan), confirm_note="", undo_note="", whole_delete=False,
        notes=notes)


@dataclass(frozen=True)
class _Again:
    """［実行］を行わず、表を出し直す。note は表の上に出す理由、rebuild は設定が変わったので案から作り直すか。"""

    note: str
    rebuild: bool = False


def _refuse(ctx: RegisterContext, text: str, level: str = "warning", outcome: str = "refused") -> str:
    ctx.line(text, level)
    ctx.journal.register_result(outcome)
    return STOP_REFUSED


def run_settings(ctx: RegisterContext, item: app_flow.Resolved) -> str:
    """案から、確かめの表・［実行］まで。終わった理由（``STOP_*``）を返す。人に見せる文は ``ctx.line`` で出す。"""
    state = ctx.host.settings_state()
    plan = st.build_plan(item, ctx.values_text or ctx.request, state)
    if isinstance(plan, str):
        return _refuse(ctx, plan)
    assert state is not None
    dest: int | None = plan.dest_chosen
    selected = st.initial_selection(plan, state, dest)
    note = ""
    while True:
        shown = ctx.host.settings_state()
        if shown is None:
            return _refuse(ctx, st.TEXT_NO_STATE, "error")
        ev = st.evaluate(plan, shown, selected, dest)
        view = _view(plan, ev, dest, note)
        note = ""
        answer = ctx.pane.asker.ask_edit_table(view, len(plan.rows), len(plan.dests), exclusive=plan.exclusive)
        if answer is None:
            ctx.line(TEXT_STOPPED, "warning")
            ctx.journal.register_result("interrupted")
            return STOP_INTERRUPTED
        if answer.action == "cancel":
            ctx.line(TEXT_CANCELLED, "info")
            ctx.journal.register_result("cancelled")
            return STOP_CANCELLED
        selected, dest = answer.rows, answer.dest
        if answer.action == "select":
            continue
        outcome = _run(ctx, plan, shown, answer)
        if isinstance(outcome, _Again):
            note = outcome.note
            if outcome.rebuild:  # 設定が確認の後に変わった：案から作り直して、初めの選び方で出し直す
                fresh = ctx.host.settings_state()
                rebuilt = st.build_plan(item, ctx.values_text or ctx.request, fresh) if fresh is not None else None
                if isinstance(rebuilt, st.Plan) and fresh is not None:
                    plan, dest = rebuilt, rebuilt.dest_chosen
                    selected = st.initial_selection(plan, fresh, dest)
            continue
        return outcome


def _run(ctx: RegisterContext, plan: st.Plan, shown: st.SettingsState, answer: EditAnswer) -> str | _Again:
    """［実行］：設定が表のときと同じで、選んだ行を行えるなら、監査ログ → 画面の保存と同じ口へ。変わっていた・行えない行があるときは、理由を付けて出し直す。"""
    now = ctx.host.settings_state()
    if now is None:
        return _refuse(ctx, st.TEXT_NO_STATE, "error")
    if st.snapshot_of(plan, now) != st.snapshot_of(plan, shown):
        ctx.journal.register_result("stale")
        return _Again(TEXT_CHANGED, rebuild=True)
    ev = st.evaluate(plan, now, answer.rows, answer.dest)
    if not ev.can_run or ev.save is None:
        return _Again(ev.problem or st.TEXT_BAD_ROWS)
    step = ev.save
    saver = {st.KIND_COMMANDS: ctx.host.commands_save, st.KIND_DISPLAY: ctx.host.comfort_save, st.KIND_EXTRA: ctx.host.comfort_extra_save}.get(step.kind)
    if saver is None:
        return _refuse(ctx, TEXT_NO_SAVER, "error")
    if not ctx.audit(plan.op, PHASE_BEFORE, "planned", st.audit_target(plan, ev), ()):  # 値は入れない。書けなければ行わない
        ctx.line(TEXT_AUDIT_FAILED, "error")
        ctx.journal.register_result("refused")
        return STOP_REFUSED
    if step.kind == st.KIND_COMMANDS:
        result = ctx.host.commands_save(step.place, step.original, step.mapping())
    elif step.kind == st.KIND_DISPLAY:
        result = ctx.host.comfort_save(step.mapping())
    else:
        result = ctx.host.comfort_extra_save(step.mapping())
    if not result.get("ok"):
        ctx.line(f"行えませんでした：{ai_view.shown(str(result.get('message') or '不明なエラー'), 300)}。何も変更していません", "error")
        ctx.journal.register_result("failed")
        return STOP_FAILED
    summary = st.summary_lines(plan, ev)
    text = DONE_LINES.get(plan.op, "設定を変更しました")
    ctx.journal.register_result("settings_saved", len(ev.selected))
    ctx.journal.result(plan.op, True, text)
    event: dict[str, Any] = {"type": "ai_app_settings", "op": plan.op, "text": ai_view.shown(text, 200),
                             "lines": [ai_view.shown(line, 400) for line in summary[:50]], "undo_available": False, "undo_note": TEXT_UNDO_NOTE_AFTER}
    if step.kind == st.KIND_DISPLAY and isinstance(result.get("display"), dict):
        event["display"] = result["display"]
    if step.kind == st.KIND_EXTRA and isinstance(result.get("comfort_extra"), dict):
        event["comfort_extra"] = result["comfort_extra"]
    ctx.send(event)
    return STOP_DONE


__all__ = ["DONE_LINES", "PHASE_BEFORE", "is_settings_op", "run_settings"]
