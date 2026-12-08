"""AI の欄から頼む、今ある機器の編集・複製・移動・削除と、フォルダの作成・名前変更・移動・削除を、画面の側で行う（REQ-98。ADR-0046 決定1・2（区分 C）・4・6、ADR-0005・0017・0018・0038）。
対象の選び方・新しい値の確かめ・変更の案・行ごとの確かめ・戻す計算は ``flows/device_edit.py``（画面を知らない）、ここは「見せて、行う所」。``gui/app_actions.py`` の流れが呼ぶ。

流れ（どれも、人が押すまで先へ進まない。押すまで、devices.json に何も書かない）：

1. 変更の案を作る（``flows/device_edit.build_plan``）：新しい値は、利用者が依頼の文に書いた文字そのままだけ（無ければ「依頼の文に書いてください」と答えて終わる。表も出さない）。
   機器・フォルダは AI が選んだ番号か、依頼の文の言葉で手元が探した候補（許可していないフォルダの名前は AI に送らない）。見つけた1つにすぐ決めるのは、依頼の文が名前をそのまま書いているときだけ
2. **確かめの表**（会話の中のカード ``edit_table``）：変わる所（編集は「今 → 新」、複製は元と新しい機器、移動は「今のフォルダ → 新しいフォルダ」、削除は消す機器、フォルダの削除は中身を全部、
   フォルダの名前変更・移動は前と後の道と中の機器の数）。1台ずつチェックを外せる。［実行］には、何をするかの文を添える（例：［3 台を移動］）。チェック・移す先・候補を選び直したら、
   本体が計画と印を作り直して出し直す（LLM は呼ばない）。移す・名前を変える・消すで LLM の許可・承認の決まりが実際に変わる行には印を付け、［実行］の後に今の保護された設定の確認の窓も出す
3. ［実行］：機器一覧を読み直し、表を出したときと違えば断って出し直す（REQ-97 と同じ）。選んだ行だけで処理を作り直し、監査ログ（``ai_app_action``。「行う前」）を書けたときだけ、
   共通の流れ（監査ログが先 → devices.json。``requested_by`` は ai）へ渡す。確認の窓が要る計画は、今の確認の窓（``ai_app_protected_confirm``）へ渡す（通らなければ何も書かれない）
4. 直前の変更は、メモリの中だけに持つ（``flows/device_edit.ListChange``。アプリを終えると消える。戻せるのは1回だけ）。［元に戻す］・「さっきの変更を戻して」は、戻す物を見せるカード
   （``undo_confirm``）を出し、人が押してから、戻す物をまとめた1回の直しとして共通の流れへ渡す（移す・保護された設定が戻るときは、今の確認の窓も出す）

パスワード・鍵は、AI は変えない（見分けの部品が「できない」と返す）。機器を消しても、保管庫（keyring）と認証情報（credentials.toml）には触らない（戻した機器が同じパスワードで使える）。
つないでいる機器を消す・名前を変えるときは、画面の操作と同じ知らせがそのタブに出る（接続は切らない）。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Final

from commandpilot.flows import app_action as app_flow
from commandpilot.flows import device_edit as de
from commandpilot.gui import ai_view
from commandpilot.gui.ai_asker import EditAnswer
from commandpilot.gui.app_register import (
    STOP_CANCELLED,
    STOP_CONFIRM,
    STOP_DONE,
    STOP_FAILED,
    STOP_INTERRUPTED,
    STOP_REFUSED,
    STOP_UNDONE,
    RegisterContext,
)
from commandpilot.parts import app_ops
from commandpilot.settings.devices.model import DeviceList

PHASE_BEFORE: Final = "before"
PHASE_UNDO: Final = "undo_before"

TEXT_STOPPED: Final = "中止しました。何も変更していません"
TEXT_CANCELLED: Final = "やめました。何も変更していません"
TEXT_DEVICES_UNREADABLE: Final = "機器一覧を読めないため、行いません。何も変更していません"
TEXT_CHANGED: Final = "機器一覧が確認した後に変わりました。確認の表を作り直しました"
TEXT_CANNOT_RUN: Final = "行えない行が選ばれています。チェックを確認してください"
TEXT_AUDIT_FAILED: Final = "監査ログに書けないため、行いません。何も変更していません"
TEXT_PROTECTED: Final = ("保護された設定の確認が要ります。確認ダイアログで押すと実行されます（押さなければ、何も変更されません）。"
                         "実行した後は、「さっきの変更を戻して」で戻せます")
TEXT_NO_EDITOR: Final = "機器一覧を直す口を使えません。何も変更していません"
TEXT_LIVE: Final = "接続中のセッションは切断されません"
TEXT_UNDO_NOTHING: Final = "戻せる変更がありません（アプリを終えると戻せなくなります。戻せるのは直前の1回だけです）"
TEXT_UNDO_EMPTY: Final = "戻す物がありません"
TEXT_UNDO_CANCELLED: Final = "戻すのをやめました。何も変更していません"
TEXT_UNDO_CHANGED: Final = "機器一覧が確認の後に変わったため、戻しません。もう一度頼んでください"
TEXT_UNDO_PROTECTED: Final = "保護された設定の確認が要ります。確認ダイアログで押すと、戻されます（押さなければ、何も変更されません）"
TEXT_UNDO_TITLE: Final = "さっきの変更を元に戻します"
TEXT_UNDO_NOTE: Final = "アプリを終えると戻せません"
TEXT_UNDO_UNREADABLE: Final = "変更の後に機器一覧を読み直せなかったため、この変更は［元に戻す］では戻せません"
TEXT_TABLE_UNDO_NOTE: Final = "実行した後、［元に戻す］で1回だけ戻せます（アプリを終えると戻せません）"
TEXT_TABLE_NOTE: Final = "変わる所を確認してください。チェックを付けた行だけを行います（［実行］を押すまで、機器一覧は変わりません）"

TITLES: Final = {
    app_ops.EDIT_DEVICE: "機器の編集の確認",
    app_ops.DUPLICATE_DEVICE: "機器の複製の確認",
    app_ops.MOVE_DEVICES: "機器の移動の確認",
    app_ops.DELETE_DEVICES: "機器の削除の確認",
    app_ops.ADD_FOLDER: "フォルダの作成の確認",
    app_ops.RENAME_FOLDER: "フォルダの名前の変更の確認",
    app_ops.MOVE_FOLDER: "フォルダの移動の確認",
    app_ops.DELETE_FOLDER: "フォルダの削除の確認",
}
DONE_LINES: Final = {
    app_ops.EDIT_DEVICE: "{count} 台を編集しました",
    app_ops.DUPLICATE_DEVICE: "機器を複製しました",
    app_ops.MOVE_DEVICES: "{count} 台を移動しました",
    app_ops.DELETE_DEVICES: "{count} 台を削除しました",
    app_ops.ADD_FOLDER: "フォルダを作成しました",
    app_ops.RENAME_FOLDER: "フォルダの名前を変更しました",
    app_ops.MOVE_FOLDER: "フォルダを移動しました",
    app_ops.DELETE_FOLDER: "フォルダを削除しました",
}


def is_edit_op(op: str) -> bool:
    """この依頼の流れで行う区分 C の操作か（登録・戻すは含まない）。"""
    return op in app_ops.LIST_CHANGE_OPS and op not in (app_ops.REGISTER_DEVICES, app_ops.UNDO_REGISTRATION)


# ---------------------------------------------------------------- 表を出して、行う


def _marks(ctx: RegisterContext, ev: de.Evaluation) -> tuple[dict[str, Any] | None, str]:
    """選んだ行で、共通の流れの「試しの計画」を作る（何も書かない）。確認の窓が出るか・決まりが変わる機器・誤りの理由を返す（作れなければ None と理由）。"""
    preview = ctx.host.preview_edit
    if preview is None or ev.operate is None or not ev.can_run:
        return None, ""
    result = preview(ev.operate)
    if not result.get("ok"):
        return None, str(result.get("message") or "計画を作れませんでした")
    return result, ""


def _table_view(ctx: RegisterContext, plan: de.Plan, ev: de.Evaluation, base: DeviceList, preview: dict[str, Any] | None, problem: str, note: str) -> dict[str, Any]:
    changed = set(preview.get("changed_devices", ())) if preview is not None else set()
    selected = set(ev.selected)
    rows = []
    for row in ev.rows:
        mark = ""
        if row.index in selected:
            if row.settings_lost and preview is not None:
                mark = de.MARK_FOLDER_SETTINGS
            elif changed & set(row.names):
                mark = de.MARK_RULES
        rows.append(ai_view.edit_row_item(index=row.index, title=row.title, lines=row.lines, details=row.details, note=row.note, error=row.error, mark=mark,
                                          checked=row.index in selected))
    notes: list[str] = []
    if plan.local_names:
        notes.append("手元で見つけた機器（許可していないフォルダ。AI には名前を送っていません）：" + "、".join(plan.local_names))
    confirm_note = de.NOTE_CONFIRM if preview is not None and preview.get("confirm") else ""
    return ai_view.edit_table_view(
        op=plan.op, title=TITLES.get(plan.op, "機器一覧の変更の確認"), note=note or TEXT_TABLE_NOTE, rows=rows, exclusive=plan.exclusive,
        dests=[view.label for view in ev.dests], dest_label=plan.dest_label, dest_chosen=_dest_index(plan, ev), problem=problem or ev.problem,
        run_label=de.execute_label(plan, ev, base), confirm_note=confirm_note, undo_note=TEXT_TABLE_UNDO_NOTE, whole_delete=ev.contents_deleted, notes=notes)


def _dest_index(plan: de.Plan, ev: de.Evaluation) -> int | None:
    if ev.dest is None:
        return None
    return plan.dest_candidates.index(ev.dest) if ev.dest in plan.dest_candidates else None


def run_edit(ctx: RegisterContext, item: app_flow.Resolved) -> str:
    """変更の案から、確かめの表・［実行］まで。終わった理由（``STOP_*``）を返す。人に見せる文は ``ctx.line`` で出す。"""
    base = ctx.host.device_list()
    if base is None:
        ctx.line(TEXT_DEVICES_UNREADABLE, "error")
        ctx.journal.register_result("refused")
        return STOP_REFUSED
    plan = _plan(ctx, item, base)
    if isinstance(plan, str):
        ctx.line(plan, "warning")
        ctx.journal.register_result("refused")
        return STOP_REFUSED
    dest: int | None = plan.dest_chosen
    selected: tuple[int, ...] = de.initial_selection(plan, base, dest)  # 初めに選ぶのは、行える行だけ（今と同じ値の行などは外しておく）
    note = ""
    while True:
        base = ctx.host.device_list()
        if base is None:
            ctx.line(TEXT_DEVICES_UNREADABLE, "error")
            ctx.journal.register_result("refused")
            return STOP_REFUSED
        ev = de.evaluate(plan, base, selected, dest)
        preview, preview_problem = _marks(ctx, ev)
        view = _table_view(ctx, plan, ev, base, preview, preview_problem, note)
        note = ""
        answer = ctx.pane.asker.ask_edit_table(view, len(plan.rows), len(plan.dest_candidates), exclusive=plan.exclusive)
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
        outcome = _run(ctx, plan, base, answer)
        if isinstance(outcome, _Again):
            note = outcome.note
            if outcome.rebuild:  # 機器一覧が確認の後に変わった：計画から作り直して、初めの選び方で出し直す
                fresh = ctx.host.device_list()
                rebuilt = _plan(ctx, item, fresh) if fresh is not None else None
                if isinstance(rebuilt, de.Plan) and fresh is not None:
                    plan, dest = rebuilt, rebuilt.dest_chosen
                    selected = de.initial_selection(plan, fresh, dest)
            continue  # 行えない行が選ばれていたとき（機器一覧は変わっていない）は、選び方をそのままに、理由を付けて出し直す
        return outcome


def _plan(ctx: RegisterContext, item: app_flow.Resolved, base: DeviceList) -> de.Plan | str:
    return de.build_plan(item, ctx.values_text or ctx.request, base, known_credentials=ctx.host.known_credentials(), folder_allowed=ctx.folder_allowed)


@dataclass(frozen=True)
class _Again:
    """［実行］を行わず、表を出し直す。note は表の上に出す理由、rebuild は機器一覧が変わったので計画から作り直すか（行えない行が選ばれていただけなら偽）。"""

    note: str
    rebuild: bool = False


def _run(ctx: RegisterContext, plan: de.Plan, shown: DeviceList, answer: EditAnswer) -> str | _Again:
    """［実行］：機器一覧が表のときと同じで、選んだ行を行えるなら、監査ログ → 共通の流れへ。変わっていた・行えない行があるときは、理由を付けて出し直す（``_Again``）。"""
    current = ctx.host.device_list()
    if current is None:
        ctx.line(TEXT_DEVICES_UNREADABLE, "error")
        ctx.journal.register_result("refused")
        return STOP_REFUSED
    if current != shown:
        return _Again(TEXT_CHANGED, rebuild=True)
    ev = de.evaluate(plan, current, answer.rows, answer.dest)
    if not ev.can_run or ev.operate is None:
        return _Again(ev.problem or TEXT_CANNOT_RUN)
    edit = ctx.host.edit_devices
    if edit is None:
        ctx.line(TEXT_NO_EDITOR, "error")
        ctx.journal.register_result("refused")
        return STOP_REFUSED
    lookup = ctx.host.saved_lookup()
    touched = de.capture(plan, ev, current, lookup if lookup is not None else (lambda place, setting: None))
    names = _names(ev)
    if not ctx.audit(plan.op, PHASE_BEFORE, "planned", f"rows={len(ev.selected)}", names):
        ctx.line(TEXT_AUDIT_FAILED, "error")
        ctx.journal.register_result("refused")
        return STOP_REFUSED
    count = len(ev.selected)
    summary = _summary(plan, ev)
    result = edit(ev.operate)
    if result.get("ok") and result.get("applied"):
        if result.get("changed") is False:
            ctx.line("変わる所がありませんでした。何も変更していません", "info")
            ctx.journal.register_result("refused")
            return STOP_REFUSED
        _remember(ctx, plan.op, touched, summary, count, announce=True, notified=int(result.get("notified") or 0))
        return STOP_DONE
    if result.get("ok") and result.get("confirm"):
        token = str(result.get("token") or "")
        ctx.host.after_confirm(token, lambda _result: _remember(ctx, plan.op, touched, summary, count, announce=False, notified=0))
        ctx.send({"type": "ai_app_protected_confirm", "result": result})
        ctx.line(TEXT_PROTECTED, "warning")
        ctx.journal.register_result("needs_protected_confirm", count)
        return STOP_CONFIRM
    if result.get("code") == "stale":
        return _Again(TEXT_CHANGED, rebuild=True)
    ctx.line(f"行えませんでした：{ai_view.shown(str(result.get('message') or '不明なエラー'), 300)}。何も変更していません", "error")
    ctx.journal.register_result("failed")
    return STOP_FAILED


def _names(ev: de.Evaluation) -> list[str]:
    found: list[str] = []
    for index in ev.selected:
        for name in ev.rows[index].names:
            if name not in found:
                found.append(name)
    return found[:200]


def _summary(plan: de.Plan, ev: de.Evaluation) -> list[str]:
    """会話に出す、行った変更の行（題：変わる欄の今 → 新）。文字は呼ぶ側が ``shown`` を通す。"""
    lines: list[str] = []
    for index in ev.selected:
        row = ev.rows[index]
        if row.lines:
            for label, before, after in row.lines:
                if before and after:
                    lines.append(f"{row.title}：{label} {before} → {after}")
                else:  # 片方だけ：新しく付く値（前が空）・変わらない値（後が空。例：フォルダの名前の変更の「中の機器 4 台」）は、矢印を出さない
                    lines.append(f"{row.title}：{label} {before or after}")
        else:
            lines.append(f"{row.title}（{row.note}）" if row.note else row.title)
    return lines


def _remember(ctx: RegisterContext, op: str, touched: Sequence[de.Touched], summary: Sequence[str], count: int, *, announce: bool, notified: int) -> None:
    """行えた：直前の変更を覚え（メモリの中だけ。前の変更・登録と入れ替わる）、会話に出す。"""
    current = ctx.host.device_list()
    if current is None:  # 書けたが、読み直せない：変更は知らせる（戻せないことも）。前は何も出さずに戻っていた（公開前のレビューで見つけた）
        if announce:
            text = DONE_LINES.get(op, "変更しました").format(count=count)
            ctx.journal.register_result("edited", count)
            ctx.journal.result(op, True, text)
            ctx.send({"type": "ai_app_changed", "op": op, "count": count, "text": ai_view.shown(text, 200), "lines": [ai_view.shown(line, 400) for line in summary[:50]],
                      "undo_available": False, "undo_label": "", "undo_note": TEXT_UNDO_UNREADABLE, "live_note": TEXT_LIVE if notified else ""})
        return
    ctx.store.set(de.ListChange(op, de.complete(touched, current), ctx.journal.task.task_id))
    if announce:  # 確認ダイアログで押した後（依頼はもう終わっている）は、作業記録に書き足さない
        text = DONE_LINES.get(op, "変更しました").format(count=count)
        ctx.journal.register_result("edited", count)
        ctx.journal.result(op, True, text)
        ctx.send({"type": "ai_app_changed", "op": op, "count": count, "text": ai_view.shown(text, 200), "lines": [ai_view.shown(line, 400) for line in summary[:50]],
                  "undo_available": True, "undo_label": "元に戻す", "undo_note": TEXT_UNDO_NOTE,
                  "live_note": TEXT_LIVE if notified else ""})
        if notified:
            ctx.line(TEXT_LIVE, "info")


# ---------------------------------------------------------------- 戻す


def run_undo(ctx: RegisterContext, change: de.ListChange) -> str:
    """直前の AI からの変更を戻す：戻す物を見せるカードを出し、人が［元に戻す］を押してから、戻す物をまとめた1回の直しとして共通の流れへ渡す。"""
    current = ctx.host.device_list()
    if current is None:
        ctx.line(TEXT_DEVICES_UNREADABLE, "error")
        return STOP_REFUSED
    plan = de.plan_list_undo(change, current)
    if plan.empty:
        ctx.line(TEXT_UNDO_EMPTY, "warning")
        for text in plan.keep:
            ctx.line(text, "info")
        ctx.store.clear()  # 戻す物が1つも残っていない：もう戻せない
        ctx.journal.register_result("undo_empty")
        return STOP_REFUSED
    view = ai_view.undo_confirm_view(devices=(), folders=(), keep=plan.keep, lines=plan.lines, title=TEXT_UNDO_TITLE)
    answer = ctx.pane.asker.ask_undo_confirm(view)
    if answer is None:
        ctx.line(TEXT_STOPPED, "warning")
        ctx.journal.register_result("interrupted")
        return STOP_INTERRUPTED
    if answer.action != "undo":
        ctx.line(TEXT_UNDO_CANCELLED, "info")
        ctx.journal.register_result("undo_cancelled")
        return STOP_CANCELLED
    again = ctx.host.device_list()
    if again is None or de.plan_list_undo(change, again) != plan:
        ctx.line(TEXT_UNDO_CHANGED, "warning")
        ctx.journal.register_result("undo_changed")
        return STOP_REFUSED
    names = [step.touched.after_name or step.touched.before_name for step in plan.steps if step.touched.kind == "device"]
    if not ctx.audit(app_ops.UNDO_REGISTRATION, PHASE_UNDO, "planned", f"steps={len(plan.steps)}", names):
        ctx.line(TEXT_AUDIT_FAILED, "error")
        ctx.journal.register_result("undo_audit_failed")
        return STOP_REFUSED
    edit = ctx.host.edit_devices
    if edit is None:
        ctx.line(TEXT_NO_EDITOR, "error")
        ctx.journal.register_result("undo_no_editor")
        return STOP_REFUSED
    result = edit(de.undo_operate(plan))
    if result.get("ok") and result.get("applied"):
        _undone(ctx, plan, result)
        return STOP_UNDONE
    if result.get("ok") and result.get("confirm"):
        ctx.host.after_confirm(str(result.get("token") or ""), lambda _result: ctx.store.clear_if(change))
        ctx.send({"type": "ai_app_protected_confirm", "result": result})
        ctx.line(TEXT_UNDO_PROTECTED, "warning")
        ctx.journal.register_result("undo_needs_protected_confirm")
        return STOP_CONFIRM
    ctx.line(f"戻せませんでした：{ai_view.shown(str(result.get('message') or '不明なエラー'), 300)}。何も変更していません", "error")
    ctx.journal.register_result("undo_failed")
    return STOP_FAILED


def _undone(ctx: RegisterContext, plan: de.ListUndoPlan, result: dict[str, Any]) -> None:
    ctx.store.clear()  # 戻せるのは1回だけ
    ctx.journal.register_result("undone", len(plan.steps))
    ctx.journal.result(app_ops.UNDO_REGISTRATION, True, app_ops.line_of(app_ops.UNDO_REGISTRATION))
    ctx.line(f"さっきの変更を戻しました（{len(plan.steps)} 件）", "info")
    for text in plan.lines:
        ctx.line(text, "info")
    for text in plan.keep:
        ctx.line(text, "info")
    if result.get("notified"):
        ctx.line(TEXT_LIVE, "info")


__all__ = [
    "PHASE_BEFORE",
    "PHASE_UNDO",
    "is_edit_op",
    "run_edit",
    "run_undo",
]
