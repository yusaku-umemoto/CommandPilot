"""``commands list`` の出力を書き出す。表と JSON の形だけを持ち、一覧を決める処理は持たない（REQ-26）。"""

from __future__ import annotations

from typing import Any

from commandpilot.cli.render import _dump, _pad, _width
from commandpilot.settings.registered.available import Available, AvailableCommand
from commandpilot.settings.registered.model import MODE_LABELS, RegisteredCommand

_HEADER = ("名前", "送り方", "出どころ", "説明")


def _mode_text(command: RegisteredCommand) -> str:
    return MODE_LABELS[command.mode]


def _command_json(command: RegisteredCommand) -> dict[str, Any]:
    return {
        "name": command.name,
        "description": command.description,
        "mode": command.mode,
        "wait_seconds": command.wait_seconds,
        "line_interval_ms": command.effective_line_interval_ms,
        "prompt_timeout_seconds": command.effective_prompt_timeout,
        "body": command.body,
    }


def render_global(commands: tuple[RegisteredCommand, ...]) -> str:
    """機器を指定しないとき：全体の一覧だけ。"""
    if not commands:
        return "登録コマンドはありません"
    return _table([(c.name, _mode_text(c), "全体", c.description) for c in commands])


def render_available(available: Available) -> str:
    """機器を指定したとき：その機器で使える一覧を出どころ付きで。隠れた件は表に出さず、件数を最後に書く。"""
    if not available.visible:
        text = "登録コマンドはありません"
    else:
        text = _table([(i.command.name, _mode_text(i.command), i.origin, i.command.description) for i in available.visible])
    if available.hidden:
        text += f"\n（同じ名前の近い登録コマンドに隠れた件が {len(available.hidden)} 件あります。--json で見られます）"
    return text


def _table(rows: list[tuple[str, str, str, str]]) -> str:
    table = [_HEADER, *rows]
    widths = [max(_width(line[i]) for line in table) for i in range(3)]
    return "\n".join("  ".join([*(_pad(line[i], widths[i]) for i in range(3)), line[3]]).rstrip() for line in table)


def render_global_json(commands: tuple[RegisteredCommand, ...]) -> str:
    return _dump({"device": None,
                  "commands": [{**_command_json(c), "origin": "全体", "hidden_by": None} for c in commands]})


def _available_json(item: AvailableCommand) -> dict[str, Any]:
    return {**_command_json(item.command), "origin": item.origin, "hidden_by": item.hidden_by}


def render_available_json(available: Available, device: str) -> str:
    return _dump({"device": device, "commands": [_available_json(i) for i in available.visible],
                  "hidden": [_available_json(i) for i in available.hidden]})
