"""``commandpilot-cli commands add`` / ``edit`` / ``remove``：登録コマンド（全体とフォルダ）の編集を CLI でもできるようにする（REQ-34）。
画面の登録コマンドの編集（gui/bridge.py の ``commands_save``・``commands_remove``）と同じ中核の口（settings/registered/editing.py）を呼ぶだけで、
CLI に別の処理は書かない。今の ``commands list`` は変えない（cli/main.py）。

- ``add <名前> [--folder <パス>] (--body-file <ファイル> | --body <文>) [--description …] [--mode prompt|wait|continuous] [--wait-seconds N]
  [--line-interval-ms N] [--prompt-timeout-seconds N]``
- ``edit <名前> [--folder <パス>] [--rename <新しい名前>]`` と、上と同じ欄：渡した欄だけを上書きする
- ``remove <名前> [--folder <パス>]``
- ``--folder`` を省くと全体（commands.toml）、指定するとそのフォルダ（devices.json の ``commands``。ほかの欄は値を変えない）

**TTY は要りません**（登録コマンドは保護された設定ではない。依頼書の対象外）。ただし**機器へ送る口は無い**：登録コマンドを機器へ送るのは、
画面の確認（変数を置き換えた中身を見せて人が「送る」を押す）を通したものだけ。ここは一覧のファイルを書き換えるだけで、機器へつながない。

終了コード：0 完了／1 ファイルを読み書きできなかった／2 受け付けなかった（入力の誤り・見つからない・同じ名前）。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, TextIO

from commandpilot.cli import edit_common
from commandpilot.cli.exit_codes import ExitCode
from commandpilot.cli.render import _dump
from commandpilot.cli.render_audit import safe
from commandpilot.settings.devices import model as devices_model
from commandpilot.settings.devices.store import devices_path
from commandpilot.settings.registered import editing as commands_editing
from commandpilot.settings.registered import model as registered_model
from commandpilot.settings.registered.model import CommandError
from commandpilot.settings.registered.store import commands_path

EDIT_COMMANDS = frozenset({"add", "edit", "remove"})
MAX_BODY_FILE_BYTES = 64 * 1024  # 中身のファイルの大きさの上限（登録コマンドの中身は 20,000 文字まで）


def run(args, locations, out: TextIO, err: TextIO) -> int:  # noqa: ANN001
    commands_file, devices_file = commands_path(locations), devices_path(locations)
    place = (args.folder or "").strip()
    try:
        if args.commands_command == "remove":
            written = commands_editing.delete_command(commands_file, devices_file, place, args.name)
            return _done(args, out, "消しました", args.name, written)
        mapping = _mapping(args, commands_file, devices_file, place)
        item = registered_model.command_from_mapping(mapping, "command")
        original = None if args.commands_command == "add" else args.name
        written = commands_editing.save_command(commands_file, devices_file, place, original, item)
    except ValueError as exc:  # 入力の誤り（CommandError もこの子）。文に値は入れない
        print(safe(str(exc)), file=err)
        return int(ExitCode.REJECTED)
    except commands_editing.CommandsEditError as exc:
        print(safe(exc.message), file=err)
        return edit_common.exit_of(exc.code)
    return _done(args, out, "足しました" if args.commands_command == "add" else "直しました", item.name, written)


def _done(args, out: TextIO, verb: str, name: str, place: str) -> int:  # noqa: ANN001
    where = place or "全体"
    if args.json:
        print(_dump({"name": name, "place": place, "applied": True}), file=out)
    else:
        print(f"登録コマンド「{safe(name)}」（{safe(where)}）を{verb}", file=out)
    return int(ExitCode.OK)


def _body(args) -> str | None:  # noqa: ANN001
    if args.body is not None and args.body_file is not None:
        raise ValueError("--body と --body-file は、どちらか1つだけ渡してください")
    if args.body is not None:
        return args.body
    if args.body_file is None:
        return None
    path = Path(args.body_file)
    try:
        with path.open("rb") as handle:
            data = handle.read(MAX_BODY_FILE_BYTES + 1)
        if len(data) > MAX_BODY_FILE_BYTES:
            raise ValueError("--body-file のファイルが大きすぎます")
        return data.decode("utf-8")
    except OSError as exc:
        raise ValueError(f"--body-file のファイルを読めません（{exc.strerror or type(exc).__name__}）") from None
    except UnicodeDecodeError:
        raise ValueError("--body-file のファイルが UTF-8 の文字ではありません") from None


def _given(args) -> dict[str, Any]:  # noqa: ANN001
    """渡された欄（渡さなかった欄は入れない）。"""
    given: dict[str, Any] = {}
    body = _body(args)
    if body is not None:
        given["body"] = body
    for key in ("description", "mode", "wait_seconds", "line_interval_ms", "prompt_timeout_seconds"):
        value = getattr(args, key, None)
        if value is not None:
            given[key] = value
    return given


def _mapping(args, commands_file: Path, devices_file: Path, place: str) -> dict[str, Any]:  # noqa: ANN001
    """登録コマンドの欄の表。add は渡した欄に名前を足す。edit は今の欄に、渡した欄を重ねる（--rename で名前を変える）。"""
    given = _given(args)
    if args.commands_command == "add":
        if "body" not in given:
            raise CommandError("command.body", "がありません（--body か --body-file で渡してください）")
        return {"name": args.name, **given}
    places = commands_editing.list_places(commands_file, devices_file)
    if place:
        try:
            wanted = devices_model.folder_text(devices_model.parse_folder_path(place))
        except devices_model.FieldError as exc:
            raise ValueError(str(exc)) from None
        found = next((item for item in places if item.place == wanted), None)
    else:
        found = places[0]
    key = registered_model.name_key(args.name)
    current = next((c for c in found.commands if registered_model.name_key(c.name) == key), None) if found is not None else None
    if current is None:
        raise ValueError("直す登録コマンドが見つかりません（commands list で名前を確かめてください）")
    mapping = registered_model.command_to_mapping(current)
    mapping.update(given)
    if args.rename is not None:
        mapping["name"] = args.rename
    return mapping
