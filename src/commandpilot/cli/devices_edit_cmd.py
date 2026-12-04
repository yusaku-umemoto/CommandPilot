"""``commandpilot-cli devices`` のうち、機器一覧を直すコマンド（REQ-34。画面の機器一覧の編集でできることを CLI でもできるようにする。
ADR-0006 決定4 の注記）。中身は画面（gui/bridge.py）と同じ中核の口（safety/protected/operations.py・settings/devices/editing.py）を呼ぶだけで、
CLI に別の処理は書かない。

- ``add <名前> --set 欄=値 …`` / ``edit <機器> --set 欄=値 …``：欄の名前は devices.json と同じ。edit は渡した欄だけを上書きする（画面の保存と同じ処理）。
  folder を変えると「移動」、聞く形の欄（login_username・login_password）を足す・変えると「聞く形の変更」になる（どちらも TTY が要る）
- ``remove <機器>`` / ``copy <機器> <新しい名前>`` / ``move <機器> <フォルダ>``（move は TTY が要る）
- ``folder add <親> <名前>`` / ``folder rename <パス> <新しい名前>`` / ``folder remove <パス>`` / ``folder move <パス> <新しい親>``（move は TTY が要る）。
  親・新しい親は、最上位なら空の文字（``""``）
- ``folder-settings <フォルダ> [--llm-profiles …] [--must-approve 項目=on|off|inherit] [--host-key-auto-accept on|off|inherit]
  [--inherit-env on|off|inherit] [--load-shell-rc on|off|inherit] [--always-remove 番号]…``：指定が無ければ見るだけ（REQ-63：AI 用のシェルの2つの設定と、
  番号付きの「常に承認」の一覧も出す）。変えるときは TTY が要る（保護された設定）。``--always-remove`` は覚えた「常に承認」を外す（外すのは厳しくする向きだが、
  今の folder-settings と同じく yes を打たせる。ほかの変更と同時には指定できない）。**CLI から「常に承認」を足す口は作らない**（足せるのは、人に聞く口の承認の問いの always からだけ。
  その保存は ``make_always_saver`` が作る関数が行う）
- ``login-prompts <機器>`` / ``login-prompts --folder <パス>``、続けて ``[--username 形]… [--password 形]… [--clear]``：指定が無ければ見るだけ。
  変えるときは TTY が要る（聞く形はパスワードを送る形なので保護された設定）。フォルダの聞く形は、画面では直せない新しい操作（機器の ``--clear`` は聞く形を空に、
  フォルダの ``--clear`` は「親を引き継ぐ」に戻す）

**TTY が要るのは**、機器一覧の直しの計画（何も書かない）を作ったあと、その計画が「確認が要る変更（移す・効く値が下がる・聞く形を足す）」か
「保護された設定の変更」か「聞く形の変更」に当たるときだけ。TTY でなければ、何も書かず、終了コード 2 で断る。TTY では、画面の確認の窓と同じ中身を端末に出し、
**人が yes と打ったときだけ**書く。機器・フォルダを足す・消す・名前を変えるだけ（効いている安全の値を変えない記録だけ）は、TTY なしで書く（今の ``devices import`` と同じ）。
確認を飛ばす引数・環境変数・ファイル・パイプの口は無い（``--yes`` などは作らない）。

終了コード：0 完了（変えるものが無かったときも）／1 ファイル・監査ログを読み書きできなかった／2 受け付けなかった。
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any, TextIO

from commandpilot.cli import confirm_tty, edit_common
from commandpilot.cli.exit_codes import ExitCode
from commandpilot.cli.render import _dump
from commandpilot.cli.render_audit import safe
from commandpilot.safety.protected import describe, operations, values
from commandpilot.settings.devices import editing
from commandpilot.settings.devices import model as devices_model
from commandpilot.settings.devices.store import DevicesFileError, load_devices

AI_SHELL_SETTINGS = (("inherit_env", values.F_AI_SHELL_ENV, "--inherit-env"), ("load_shell_rc", values.F_AI_SHELL_RC, "--load-shell-rc"))

WHAT_SAFETY = "機器やフォルダの保護された設定（許可・必ず承認・ホスト鍵の自動許可・聞く形・移動）を変えること"
EDIT_COMMANDS = frozenset({"add", "edit", "remove", "copy", "move", "folder", "folder-settings", "login-prompts"})


def run(args, locations, out: TextIO, err: TextIO, *, term: confirm_tty.Terminal) -> int:  # noqa: ANN001
    paths = edit_common.protected_paths(locations)
    command = args.devices_command
    if command == "folder-settings":
        return _folder_settings(args, paths, out, err, term)
    if command == "login-prompts":
        return _login_prompts(args, paths, out, err, term)
    try:
        operate = _operation(args, paths)
    except ValueError as exc:
        print(safe(str(exc)), file=err)
        return int(ExitCode.REJECTED)
    except operations.ChangeError as exc:  # 設定ファイルが読めない（新しい機器の最初の値を読むとき）
        return edit_common.report(exc, err)
    return _run_edit(args, paths, operate, out, err, term)


def make_always_saver(locations, term: confirm_tty.Terminal, err: TextIO) -> Callable[[Any, int | None], bool]:  # noqa: ANN001
    """承認の問い（cli/ask_tty.py）の always が呼ぶ、「常に承認」の保存の関数を作る（REQ-63）。

    返す関数は (申し出（port.StandingOffer）, 境目の番号 or None) -> 保存できたか。覚える中身は、ゲートが作った申し出の語の並びと、人が選んだ境目の番号
    だけから作る（人が打った文字は受けない。AlwaysApprove.from_boundary）。保護された設定の変更（安全を下げる向き）として、確認の表示
    （次から承認なしで送られるようになる例・覚えるフォルダ）を出し、**もう一度 yes と打たせてから**、監査ログ → 機器一覧の順に書く。
    確認で yes でない・書けない・TTY でないときは、何も書かず偽を返す（呼ぶ側は承認の問いに戻る）。
    """

    def save(offer, boundary: int | None) -> bool:  # noqa: ANN001
        if not term.tty:
            print("常に承認は、人が端末で打つときだけできます。何も変えていません", file=err)
            return False
        paths = edit_common.protected_paths(locations)
        try:
            entry = devices_model.AlwaysApprove.from_boundary(tuple(offer.words), boundary)
            plan = operations.plan_always_add(paths, offer.folder, entry)
        except (devices_model.FieldError, operations.ChangeError) as exc:
            print(safe(str(getattr(exc, "message", exc))), file=err)
            return False
        if operations.is_noop(plan):  # すでに覚えている
            return True
        confirm_tty.show_confirmation(operations.protected_confirm_view(plan), err)
        print("", file=err)
        mark = confirm_tty.confirm_yes(term, "「常に承認」を覚えますか？ yes と打つと覚えます：")
        if mark is None:
            print("覚えませんでした。何も変えていません", file=err)
            return False
        try:
            operations.write_plan(paths, plan, edit_common.cli_audit(paths), confirmed=mark, entrance="cli")
        except operations.ChangeError as exc:
            edit_common.report(exc, err)
            return False
        print("「常に承認」を覚えました（監査ログに残しました）。次の1手から効きます", file=err)
        return True

    return save


def import_defaults(locations, err: TextIO) -> editing.NewDeviceDefaults | int:  # noqa: ANN001
    """``devices import`` の空の欄に入れる最初の値（``devices add`` と同じ全体の既定）。設定ファイルが読めなければ終了コード。"""
    try:
        return operations.new_device_defaults(edit_common.protected_paths(locations))
    except operations.ChangeError as exc:
        return edit_common.report(exc, err)


def _operation(args, paths) -> Callable[[devices_model.DeviceList], editing.EditResult]:  # noqa: ANN001
    command = args.devices_command
    if command == "add":
        raw = _fields(args.set, name=args.name)
        defaults = operations.new_device_defaults(paths)  # REQ-60：--set に無い欄の最初の値は、全体の既定（config.toml の [comfort] default_*）
        return lambda devices: editing.add_device(devices, raw, defaults)
    if command == "edit":
        raw = _fields(args.set)
        return lambda devices: editing.update_device(devices, args.device, raw)
    if command == "remove":
        return lambda devices: editing.remove_device(devices, args.device)
    if command == "copy":
        return lambda devices: editing.duplicate_device(devices, args.device, args.new_name)
    if command == "move":
        return lambda devices: editing.update_device(devices, args.device, {"folder": args.folder})
    sub = args.folder_command
    if sub == "add":
        parent = _folder(args.parent)
        return lambda devices: editing.add_folder(devices, parent, args.name)
    if sub == "rename":
        path = _folder(args.path, required=True)
        return lambda devices: editing.rename_folder(devices, path, args.new_name)
    if sub == "remove":
        path = _folder(args.path, required=True)
        return lambda devices: editing.remove_folder(devices, path)
    path, parent = _folder(args.path, required=True), _folder(args.new_parent)
    return lambda devices: editing.move_folder(devices, path, parent)


def _fields(items: Sequence[str] | None, **fixed: str) -> dict[str, Any]:
    pairs = edit_common.parse_pairs(items, "--set")
    for key, value in fixed.items():
        if key in pairs:
            raise ValueError(f"--set の {key} は、引数で渡した名前と重なります")
        pairs[key] = value
    return dict(pairs)


def _folder(text: str, *, required: bool = False) -> tuple[str, ...]:
    """フォルダのパス（``東京/本社``）。空は最上位（``required`` のときは誤り）。"""
    if not text.strip():
        if required:
            raise ValueError("フォルダのパスを渡してください")
        return ()
    try:
        return devices_model.parse_folder_path(text)
    except devices_model.FieldError as exc:
        raise ValueError(str(exc)) from None


# ---- 機器一覧の直し ----
def _run_edit(args, paths, operate, out: TextIO, err: TextIO, term: confirm_tty.Terminal) -> int:  # noqa: ANN001
    try:
        plan = operations.plan_edit(paths, operate)  # 何も書かない
    except operations.ChangeError as exc:
        return edit_common.report(exc, err)
    if operations.is_noop(plan):
        print("変わりません（何も書いていません）", file=out)
        return int(ExitCode.OK)
    mark = None
    if operations.tty_required(plan):
        if not term.tty:  # 何も書かない
            return confirm_tty.refuse_without_tty(WHAT_SAFETY, err)
        confirm_tty.show_confirmation(operations.edit_confirm_view(plan, all_prompts=True), err)
        print("", file=err)
        mark = confirm_tty.confirm_yes(term, "この変更を行いますか？ yes と打つと変更します：")
        if mark is None:
            print("変更しませんでした。何も変えていません", file=err)
            return int(ExitCode.REJECTED)
    try:
        applied = operations.write_plan(paths, plan, edit_common.cli_audit(paths), confirmed=mark, entrance="cli")
    except operations.ChangeError as exc:
        return edit_common.report(exc, err)
    result = operations.edit_result(plan.edit) if plan.edit is not None else {}
    result = {**result, "applied": True, "items": applied.items}
    print(_dump(result) if args.json else _render_result(result), file=out)
    return int(ExitCode.OK)


def _render_result(result: dict[str, Any]) -> str:
    lines: list[str] = []
    for title, key in (("足した機器", "added"), ("消した機器", "removed"), ("足したフォルダ", "folders_added"),
                       ("消したフォルダ", "folders_removed")):
        if result.get(key):
            lines.append(f"{title}：" + "、".join(safe(str(name)) for name in result[key]))
    for old, new in result.get("renamed", []):
        lines.append(f"機器の名前を変えました：{safe(old)} → {safe(new)}")
    for move in result.get("moved", []):
        lines.append(f"機器を移しました：{safe(move['device'])}（{safe(move['from'])} → {safe(move['to'])}）")
    for old, new in result.get("folders_renamed", []):
        lines.append(f"フォルダの名前を変えました：{safe(old)} → {safe(new)}")
    for old, new in result.get("folders_moved", [])[:1]:
        lines.append(f"フォルダを移しました：{safe(old)} → {safe(new)}")
    return "\n".join(lines) if lines else "変更しました"


# ---- フォルダの安全の設定 ----
def _tri(text: str, what: str) -> Any:
    folded = text.strip().lower()
    if folded in ("on", "true"):
        return True
    if folded in ("off", "false"):
        return False
    if folded == devices_model.INHERIT:
        return devices_model.INHERIT
    raise ValueError(f"{what} は on・off・inherit のどれかにしてください")


def _folder_changes(args, place: str) -> list[tuple[str, str, Any]]:  # noqa: ANN001
    changes: list[tuple[str, str, Any]] = []
    if args.llm_profiles is not None:
        text = args.llm_profiles.strip()
        if text in (devices_model.INHERIT, devices_model.NO_PERMISSION, devices_model.ALL_MODE):
            changes.append((place, values.F_LLM, text))
        else:
            ids = [item.strip() for item in text.split(",") if item.strip()]
            if not ids:
                raise ValueError("--llm-profiles は inherit・none・all（すべてのプロファイル）・プロファイルの ID（, で区切る）のどれかにしてください")
            changes.append((place, values.F_LLM, ids))
    for item in args.must_approve or ():
        key, sep, state = item.partition("=")
        key = key.strip()
        if not sep or key not in devices_model.MUST_APPROVE_ITEMS:
            raise ValueError(f"--must-approve は 項目=on|off|inherit の形です（項目：{'・'.join(devices_model.MUST_APPROVE_ITEMS)}）")
        changes.append((place, f"{values.F_MUST_PREFIX}{key}", _tri(state, "--must-approve")))
    if args.host_key_auto_accept is not None:
        changes.append((place, values.F_AUTO_ACCEPT, _tri(args.host_key_auto_accept, "--host-key-auto-accept")))
    for attribute, setting, flag in AI_SHELL_SETTINGS:  # REQ-63：AI 用のシェルの2つの設定（オンにするのは確認の画面。オフ・引き継ぐは確認なし）
        value = getattr(args, attribute, None)
        if value is not None:
            changes.append((place, setting, _tri(value, flag)))
    return changes


def _changing(args) -> bool:  # noqa: ANN001
    """folder-settings が何かを変えるか（指定が1つでもあれば変える。無ければ見るだけ）。main.py が TTY の入り方を決めるときにも使う。"""
    return (args.llm_profiles is not None or bool(args.must_approve) or args.host_key_auto_accept is not None
            or getattr(args, "inherit_env", None) is not None or getattr(args, "load_shell_rc", None) is not None
            or bool(getattr(args, "always_remove", None)))


def _folder_settings(args, paths, out: TextIO, err: TextIO, term: confirm_tty.Terminal) -> int:  # noqa: ANN001
    changing = _changing(args)
    if changing and not term.tty:  # 何も書かない（ファイルも読まない）
        return confirm_tty.refuse_without_tty(WHAT_SAFETY, err)
    removing = list(getattr(args, "always_remove", None) or ())
    try:
        path = _folder(args.folder, required=True)
        if removing and (args.llm_profiles is not None or args.must_approve or args.host_key_auto_accept is not None
                         or getattr(args, "inherit_env", None) is not None or getattr(args, "load_shell_rc", None) is not None):
            raise ValueError("--always-remove は、ほかの変更と同時には指定できません（1回ずつ実行してください）")
        changes = _folder_changes(args, values.folder_place(path)) if changing and not removing else []
    except ValueError as exc:
        print(safe(str(exc)), file=err)
        return int(ExitCode.REJECTED)
    if not changing:
        try:
            view = operations.folder_settings_view(paths, None, args.folder)
        except operations.ChangeError as exc:
            return edit_common.report(exc, err)
        print(_dump(view) if args.json else _render_folder_settings(view), file=out)
        return int(ExitCode.OK)
    try:
        if removing:
            # 番号は、見るだけのときに出す「このフォルダの件」の番号（1から）。内部の番号は 0 から
            plan = operations.plan_always_remove(paths, args.folder, [number - 1 for number in removing])
        else:
            plan = operations.plan_settings(paths, changes)
    except operations.ChangeError as exc:
        return edit_common.report(exc, err)
    return _confirm_and_write(args, paths, plan, out, err, term)


def _render_folder_settings(view: dict[str, Any]) -> str:
    lines = [f"フォルダ：{safe(str(view['path']))}"]

    def row(label: str, setting: str, item: dict[str, Any], effective: Any) -> str:
        own = describe.value_text(setting, item["own"])
        shown = describe.value_text(setting, effective)
        source = f"（{safe(str(item['source_label']))}から）" if item["own"] == "inherit" else ""
        mark = "　← 確かめ待ち（効いているのは安全なほうの値）" if item["pending"] else ""
        return f"  {safe(label)}：このフォルダの値 {safe(own)}／今効いている値 {safe(shown)}{source}{mark}"

    llm = view["llm_profiles"]
    lines.append(row(describe.SETTING_LABELS[values.F_LLM], values.F_LLM, llm, llm["effective"]))
    for item in view["must_approve"]:
        lines.append(row(f"必ず承認「{item['label']}」", item["setting"], item, item["effective"]))
    auto = view["host_key_auto_accept"]
    lines.append(row(describe.SETTING_LABELS[values.F_AUTO_ACCEPT], values.F_AUTO_ACCEPT, auto, auto["effective"]))
    if "always_approve" in view:
        lines.extend(_render_ai_shell(view, row))
    return "\n".join(lines)


def _render_ai_shell(view: dict[str, Any], row) -> list[str]:  # noqa: ANN001
    """「AI 用のシェル」の区分（REQ-63）：2つの設定（引き継ぎ元つき）・注意の文・説明の1行・「常に承認」の番号付きの一覧（引き継ぎ元つき）。"""
    lines = ["AI 用のシェル："]
    for key, setting, flag in (("ai_shell_inherit_env", values.F_AI_SHELL_ENV, "--inherit-env"),
                               ("ai_shell_load_rc", values.F_AI_SHELL_RC, "--load-shell-rc")):
        item = view[key]
        lines.append(row(describe.SETTING_LABELS[setting], setting, item, item["effective"]) + f"　（変えるとき：{flag}）")
    lines.append(f"  注意：{safe(str(view['ai_shell_warning']))}")
    lines.append(f"  {safe(str(view['ai_shell_llm_note']))}")
    always = view["always_approve"]
    lines.append(f"  {describe.SETTING_LABELS[values.F_ALWAYS_APPROVE]}：")
    own, inherited = always["own"], always["inherited"]
    if not own and not inherited:
        lines.append("    （覚えているものはありません）")
    for item in own:
        number = item["index"] + 1
        lines.append(f"    {number}. {safe(str(item['text']))}（このフォルダ。外すとき：--always-remove {number}）")
    for item in inherited:
        lines.append(f"    - {safe(str(item['text']))}（{safe(str(item['source']))}から引き継ぎ。外すのは、そのフォルダの設定から）")
    for item in always["waiting"]:
        lines.append(f"    - {safe(str(item['text']))}　← 確かめ待ち（まだ効いていません）")
    return lines


def _confirm_and_write(args, paths, plan, out: TextIO, err: TextIO, term: confirm_tty.Terminal) -> int:  # noqa: ANN001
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
    print(_dump({"applied": True, "items": applied.items}) if args.json else f"変更しました（{applied.items} 件。監査ログに残しました）",
          file=out)
    return int(ExitCode.OK)


# ---- 自動ログインの聞く形 ----
def _login_prompts(args, paths, out: TextIO, err: TextIO, term: confirm_tty.Terminal) -> int:  # noqa: ANN001
    if (args.device is None) == (args.folder is None):
        print("機器の名前か --folder <パス> のどちらか1つを渡してください", file=err)
        return int(ExitCode.REJECTED)
    changing = bool(args.username or args.password or args.clear)
    if changing and (args.clear and (args.username or args.password)):
        print("--clear は --username・--password と一緒に使えません", file=err)
        return int(ExitCode.REJECTED)
    if changing and not term.tty:
        return confirm_tty.refuse_without_tty(WHAT_SAFETY, err)
    try:
        devices = load_devices(paths.devices_file)
    except DevicesFileError as exc:
        print(safe(str(exc)), file=err)
        return int(ExitCode.ANOMALY)
    try:
        folder_path = _folder(args.folder, required=True) if args.folder is not None else None
    except ValueError as exc:
        print(safe(str(exc)), file=err)
        return int(ExitCode.REJECTED)
    if folder_path is not None:
        folder = devices.folder(folder_path)
        if folder is None:
            print("そのフォルダが機器一覧にありません", file=err)
            return int(ExitCode.REJECTED)
        current: devices_model.LoginPrompts | None = folder.login_prompts
        label = f"フォルダ {devices_model.folder_text(folder_path)}"
    else:
        device = devices.find_device(args.device)
        if device is None:
            print("その機器が機器一覧にありません", file=err)
            return int(ExitCode.REJECTED)
        current = device.login_prompts
        label = f"機器 {device.name}"
    if not changing:
        print(_render_prompts(label, current, folder_path is not None, args.json), file=out)
        return int(ExitCode.OK)
    if folder_path is not None:
        after = None if args.clear else devices_model.LoginPrompts(
            tuple(args.username) if args.username else (current.username if current else ()),
            tuple(args.password) if args.password else (current.password if current else ()))
        operate = lambda devices: editing.set_folder_prompts(devices, folder_path, after)  # noqa: E731
    else:
        raw: dict[str, Any] = {}
        if args.clear:
            raw = {"login_username": [], "login_password": []}
        else:
            if args.username:
                raw["login_username"] = list(args.username)
            if args.password:
                raw["login_password"] = list(args.password)
        operate = lambda devices: editing.update_device(devices, args.device, raw)  # noqa: E731
    return _run_edit(args, paths, operate, out, err, term)


def _render_prompts(label: str, prompts: devices_model.LoginPrompts | None, is_folder: bool, as_json: bool) -> str:
    if as_json:
        return _dump({"target": label, "inherit": prompts is None,
                      "username": list(prompts.username) if prompts else [], "password": list(prompts.password) if prompts else []})
    if prompts is None:
        return f"{safe(label)}：自動ログインの聞く形は、親を引き継ぎます" if is_folder else f"{safe(label)}：自動ログインの聞く形はありません"
    lines = [f"{safe(label)}：自動ログインの聞く形"]
    lines.append("  ユーザー名：" + (" | ".join(safe(p) for p in prompts.username) or "（なし）"))
    lines.append("  パスワード：" + (" | ".join(safe(p) for p in prompts.password) or "（なし）"))
    return "\n".join(lines)
