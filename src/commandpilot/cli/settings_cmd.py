"""``commandpilot-cli config show`` / ``set`` / ``adopt`` / ``revert``：画面の設定の窓でできることを CLI でもできるようにする（REQ-34。
ADR-0006 決定4 の注記「画面でできることは CLI でもできる。安全に関わる操作も TTY のときだけ、画面と同じ確認をその場で求めて行う」）。
中身は画面（gui/bridge.py）と同じ中核の口（safety/protected/operations.py・settings/comfort_edit.py）を呼ぶだけで、CLI に別の処理は書かない。

- ``show [--json]``：安全の設定（今効いている値・ファイルの値・最後に確かめて保存した値・確かめ待ち）・手での書き換えの一覧・監査ログの問題・使い勝手の設定を出す。
  読むだけ（何も書かない。TTY は要らない）
- ``set <項目> <値>``
  - 使い勝手の項目（表示とキー・接続・端末ログ・機器一覧の幅。画面の保存と同じ欄の名前）は、TTY なしでそのまま書く（保護された設定ではない）
  - 保護された設定（``safety.approval_stage``・``safety.host_key_auto_accept``・``safety.llm_profiles_default``。最後は REQ-70 の
    全体の既定の LLM プロファイルで、値は none・all・ID,ID）は、**上げる変更も下げる変更も TTY が要る**。
    TTY でなければ、何も変えずに終了コード 2。TTY では、画面の確認の窓と同じ中身（前後で何が変わるか・何が承認なしで送られるようになるかの例・警告）を出し、
    **人が yes と打ったときだけ**変える。監査ログには画面と同じ記録を入口 ``cli`` で残す
  - ``llm_local:<LLM プロファイルの id> on|off``（REQ-72）：そのプロファイルを「PC 内の LLM」として扱う印。保護された設定なので、同じく TTY が要り、
    付ける（on）ときは、資料の既定が原文になる旨の確認を出す。置き場所は llm-usage.toml（``[profiles."<id>"]`` の ``local_llm``）
- ``adopt <場所> <名前>`` / ``revert <場所> <名前>``：手での書き換え（ファイルを手で書き換えた値）を「この値を使う」「元に戻す」。保護された設定の変更と同じく TTY が要る
- 値を引数・環境変数・ファイル・標準入力のパイプから受けて、確認を飛ばす口は無い（``--yes`` などは作らない）。環境変数は読まない

終了コード：0 完了（変えるものが無かったときも）／1 ファイル・監査ログを読み書きできなかった／2 受け付けなかった（TTY でない・入力の誤り・確かめる文字の誤り・取りやめ・
確認のあとにファイルが変わった）。
"""

from __future__ import annotations

import json
from typing import Any, TextIO

from commandpilot.cli import confirm_tty, edit_common
from commandpilot.cli.exit_codes import ExitCode
from commandpilot.cli.render import _dump
from commandpilot.cli.render_audit import safe
from commandpilot.llm.limits_view import limits_report
from commandpilot.safety.protected import describe, operations, values
from commandpilot.settings import comfort_edit
from commandpilot.settings.config import ApprovalStage
from commandpilot.settings.llm_profiles import is_profile_id, profiles_path

# 保護された設定の項目（画面の「安全」の欄と同じ）。値の読み方：承認の段階は列挙、あとは真偽
SAFETY_ITEMS = values.CONFIG_SETTINGS
LOCAL_ITEM_PREFIX = "llm_local:"  # REQ-72：config set llm_local:<プロファイルの id> on|off
_TRUE = frozenset({"true", "on", "yes", "1"})
_FALSE = frozenset({"false", "off", "no", "0"})

WHAT_SAFETY = "保護された設定を変えること"
WHAT_ADOPT = "手での書き換えを確かめること"


def _safety_value(item: str, text: str) -> Any:
    """CLI の文字を、保護された設定の値にする。読めなければ ``ValueError``（文に値は入れない）。"""
    if item == values.S_APPROVAL_STAGE:
        try:
            return ApprovalStage(text.strip()).value
        except ValueError:
            raise ValueError("承認の段階は manual・semi_auto・auto のどれかにしてください") from None
    if item == values.S_LLM_DEFAULT:  # REQ-70：none・all・ID,ID（「親から継承」は無い）
        folded = text.strip().lower()
        if folded in ("none", "all"):
            return folded
        ids = [part.strip() for part in text.split(",") if part.strip()]
        if not ids or folded in ("inherit",):
            raise ValueError("全体の既定の LLM プロファイルは none（許可しない）・all（すべてのプロファイル）・プロファイルの ID をコンマで区切った並びのどれかにしてください")
        return ids
    folded = text.strip().lower()
    if folded in _TRUE:
        return True
    if folded in _FALSE:
        return False
    raise ValueError(f"{item} は true か false（on・off も使えます）で渡してください")


def _local_value(text: str) -> bool:
    folded = text.strip().lower()
    if folded in _TRUE:
        return True
    if folded in _FALSE:
        return False
    raise ValueError("llm_local は on か off（true・false も使えます）で渡してください")


def run(args, locations, out: TextIO, err: TextIO, *, term: confirm_tty.Terminal) -> int:  # noqa: ANN001
    """``config`` のうち show・set・adopt・revert。"""
    paths = edit_common.protected_paths(locations)
    command = args.config_command
    if command == "show":
        return _show(args, paths, out, err, locations)
    if command == "set":
        return _set(args, paths, out, err, term)
    if command == "rule-override":
        return _rule_override(args, paths, out, err, term)
    return _pick(args, paths, out, err, term)


# ---- show ----
def _show(args, paths, out: TextIO, err: TextIO, locations) -> int:  # noqa: ANN001
    try:
        state = operations.safety_state(paths)
    except operations.ChangeError as exc:
        return edit_common.report(exc, err)
    comfort = comfort_edit.comfort_fields(state["config"].comfort)
    gui = comfort_edit.gui_fields(state["config"].gui)  # REQ-76：[gui]（キャラクター）
    llm_limits = limits_report(locations)  # 読めないときは problem に1行の文を入れる（コマンドは失敗にしない）
    choices = operations.profile_choices(profiles_path(locations))
    local = operations.llm_local_state(paths, [choice["id"] for choice in choices])
    names = {choice["id"]: choice["name"] for choice in choices}
    if args.json:
        data = {"config_file": str(paths.config_file), "safety": state["safety"], "manual_edits": state["manual_edits"],
                "audit_problem": state["audit_problem"], "comfort": comfort, "gui": gui, "llm_limits": llm_limits,
                "llm_local": [{"id": pid, "name": names[pid], **row} for pid, row in local.items()]}
        print(_dump(data), file=out)
    else:
        print(_render_show(paths, state, comfort, llm_limits, local, names, gui), file=out)
    return int(ExitCode.OK)


def _render_llm_limits(report: dict[str, Any]) -> list[str]:
    """「LLM の上限（プロファイルごと）」の欄。"""
    lines = ["", "LLM の上限（プロファイルごと。変えるのは設定画面の AI タブ。llm-usage.toml を手で書いてもよい）："]
    if report["problem"]:
        lines.append(f"  問題：{safe(str(report['problem']))}")
    for view in report["profiles"]:
        model = view["model"] or "モデル未設定"
        choices = view["choices"]
        usable = "・".join(c["label"] for c in choices if c["available"])
        value = view["limit_value"]
        cap = "" if value is None else f"・月の上限 {_show_number(value)}"
        kind = view["limit_kind_label"] + ("" if view["limit_kind_written"] else "（既定）")
        lines.append(f"  {safe(view['profile_name'])}（{safe(model)}）：縛り方 {kind}{cap}／{safe(view['usage']['line'])}")
        lines.append(f"    {safe(view['tokens']['text'])}／{safe(view['price_text'])}／選べる縛り方：{usable}")
        lines.append(f"    {safe(view['context']['text'])}")
        if view["problem"]:
            lines.append(f"    問題：{safe(view['problem'])}")
    if report["yen_per_usd"] is not None:
        lines.append(f"  為替：1ドル = {_show_number(report['yen_per_usd'])}円（全部のプロファイルに効きます）")
    if report["pc_line"]:
        lines.append(f"  {safe(report['pc_line'])}")
    return lines


def _show_number(value: float | int) -> str:
    return f"{int(value):,}" if float(value).is_integer() else str(value)


def _render_local(local: dict[str, dict[str, Any]], names: dict[str, str]) -> list[str]:
    """「機密情報を送付可能な LLM」の印の欄（REQ-72。REQ-75 で名前を変えた）。"""
    if not local:
        return []
    lines = ["", "「機密情報を送付可能な LLM」の印（付けたプロファイルだけが送り先のとき、資料を伏せずに送る。保護された設定。変えるには config set llm_local:<id> on|off。人が端末で打つときだけ）："]
    for pid, row in local.items():
        mark = "　← 確かめ待ち（ファイルは「機密情報を送付可能な LLM」にしてありますが、確かめるまで外部として扱います。config adopt・revert で確かめます）" if row["pending"] else ""
        state = "機密情報を送付可能な LLM" if row["effective"] else "外部（既定）"
        lines.append(f"  {safe(names.get(pid, pid))}（{safe(pid)}）：今効いている値 {state}{mark}")
    return lines


def _render_show(paths, state: dict[str, Any], comfort: dict[str, Any], llm_limits: dict[str, Any],  # noqa: ANN001
                 local: dict[str, dict[str, Any]] | None = None, names: dict[str, str] | None = None,
                 gui: dict[str, Any] | None = None) -> str:
    lines = [f"設定ファイル：{safe(str(paths.config_file))}", "", "安全の設定（保護された設定。変えるには config set。人が端末で打つときだけ）："]
    for row in state["safety"]:
        label = safe(str(row["label"]))
        value = describe.value_text(row["setting"], row["value"])
        mark = "　← 確かめ待ち（ファイルの値は下げてあります。画面か config adopt・revert で確かめるまで効きません）" if row["pending"] else ""
        lines.append(f"  {label}：今効いている値 {safe(value)}／ファイル {safe(describe.value_text(row['setting'], row['file']))}"
                     f"／最後に確かめて保存した値 {safe(describe.value_text(row['setting'], row['saved']))}{mark}")
    if state["manual_edits"]:
        lines.append("")
        lines.append("手での書き換え（ファイルを手で書き換えた値。確かめるまで、下げた値は効きません）：")
        for edit in state["manual_edits"]:
            lines.append(f"  {safe(str(edit['label']))}：{safe(str(edit['saved_text']))} → {safe(str(edit['found_text']))}"
                         f"（config adopt {safe(edit['place'])} {safe(edit['setting'])} か config revert）")
    if state["audit_problem"]:
        lines.append("")
        lines.append(f"監査ログの問題：{safe(str(state['audit_problem']))}")
    lines.append("")
    lines.append("使い勝手の設定（config set <項目> <値>。TTY は要りません）：")
    for name, value in comfort.items():
        shown = json.dumps(value, ensure_ascii=False) if not isinstance(value, str) else value
        lines.append(f"  {name} = {safe(shown) if shown != '' else '（空）'}")
    if gui:  # REQ-76：表示（キャラクター）
        lines.append("")
        lines.append("表示（config set character|auto_update_check on|off。TTY は要りません）：")
        for name, value in gui.items():
            lines.append(f"  {name} = {json.dumps(value)}")
    lines += _render_llm_limits(llm_limits)
    lines += _render_local(local or {}, names or {})
    return "\n".join(lines)


# ---- set ----
def _set(args, paths, out: TextIO, err: TextIO, term: confirm_tty.Terminal) -> int:  # noqa: ANN001
    item = args.item.strip()
    if item.startswith(LOCAL_ITEM_PREFIX):  # REQ-72：「PC 内の LLM」の印（保護された設定。TTY が要る）
        if not term.tty:
            return confirm_tty.refuse_without_tty(WHAT_SAFETY, err)
        try:
            flag = _local_value(args.value)
            profile_id = item[len(LOCAL_ITEM_PREFIX):].strip()
            if not is_profile_id(profile_id):
                raise ValueError("llm_local:<LLM プロファイルの id>（default か32桁の16進数）の形で指定してください")
            plan = operations.plan_llm_local(paths, profile_id, flag)
        except ValueError as exc:
            print(exc, file=err)
            return int(ExitCode.REJECTED)
        except operations.ChangeError as exc:
            return edit_common.report(exc, err)
        return _confirm_and_write(args, paths, plan, out, err, term)
    if item in SAFETY_ITEMS:
        if not term.tty:  # 何も変えない・ファイルも読まない（引数・環境変数・パイプの値では通さない）
            return confirm_tty.refuse_without_tty(WHAT_SAFETY, err)
        try:
            value = _safety_value(item, args.value)
        except ValueError as exc:
            print(exc, file=err)
            return int(ExitCode.REJECTED)
        try:
            plan = operations.plan_setting(paths, values.CONFIG_PLACE, item, value)
        except operations.ChangeError as exc:
            return edit_common.report(exc, err)
        return _confirm_and_write(args, paths, plan, out, err, term)
    try:  # 使い勝手の項目：保護された設定ではないので TTY なしでそのまま書く
        value = comfort_edit.from_text(item, args.value)
        updated, parsed = comfort_edit.save_fields(paths.config_file, {item: value})
    except comfort_edit.ComfortEditError as exc:
        print(safe(exc.message), file=err)
        return edit_common.exit_of(exc.code)
    shown = {**comfort_edit.comfort_fields(updated.comfort), **comfort_edit.gui_fields(updated.gui)}[item]
    if args.json:
        print(_dump({"item": item, "value": shown, "applied": True}), file=out)
    else:
        print(f"設定しました：{item} = {safe(json.dumps(shown, ensure_ascii=False) if not isinstance(shown, str) else shown)}", file=out)
    return int(ExitCode.OK)


# ---- rule-override（REQ-84）----
def _rule_override(args, paths, out: TextIO, err: TextIO, term: confirm_tty.Terminal) -> int:  # noqa: ANN001
    """``config rule-override <機種> <識別子> <分類>``：コマンドの分類の1項目を上書きする（画面の分類ルールの窓と同じ中核の口）。
    重くする向きも、人が端末で打つとき（TTY）だけ。TTY でなければ、何も書かずに終了コード 2。画面と同じ確認の中身を出し、yes と打ったときだけ書く。"""
    if not term.tty:
        return confirm_tty.refuse_without_tty(WHAT_SAFETY, err)
    try:
        plan = operations.plan_rule_override(paths, args.os.strip(), args.ident.strip(), args.category.strip())
    except operations.ChangeError as exc:
        return edit_common.report(exc, err)
    return _confirm_and_write(args, paths, plan, out, err, term)


# ---- adopt・revert ----
def _pick(args, paths, out: TextIO, err: TextIO, term: confirm_tty.Terminal) -> int:  # noqa: ANN001
    if not term.tty:
        return confirm_tty.refuse_without_tty(WHAT_ADOPT, err)
    picks = [(args.place, args.name)]
    try:
        plan = (operations.plan_adopt if args.config_command == "adopt" else operations.plan_revert)(paths, picks)
    except operations.ChangeError as exc:
        return edit_common.report(exc, err)
    return _confirm_and_write(args, paths, plan, out, err, term)


def _confirm_and_write(args, paths, plan, out: TextIO, err: TextIO, term: confirm_tty.Terminal) -> int:  # noqa: ANN001
    """確認の中身を端末に出し、人が yes と打ったときだけ書く（先に監査ログ。入口は cli）。"""
    if operations.is_noop(plan):
        print("変わりません（何も書いていません）", file=out)
        return int(ExitCode.OK)
    confirm_tty.show_confirmation(operations.protected_confirm_view(plan), err)
    print("", file=err)
    mark = confirm_tty.confirm_yes(term, "この変更を行いますか？ yes と打つと変更します：")
    if mark is None:
        print("変更しませんでした。何も変えていません", file=err)
        return int(ExitCode.REJECTED)
    try:
        applied = operations.write_plan(paths, plan, edit_common.cli_audit(paths), confirmed=mark, entrance="cli")
    except operations.ChangeError as exc:
        return edit_common.report(exc, err)
    if args.json:
        print(_dump({"applied": True, "items": applied.items}), file=out)
    else:
        print(f"変更しました（{applied.items} 件。監査ログに残しました）", file=out)
    return int(ExitCode.OK)
