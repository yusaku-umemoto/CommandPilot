"""全体の登録コマンドの一覧 commands.toml を読む・書く（REQ-26。ADR-0027 決定3）。

置き場所は設定のフォルダの直下。ファイルが無ければ空の一覧として動く（読むだけではファイルを作らない）。形::

    schema_version = "1"

    [[command]]
    name = "版を見る"
    description = "ソフトの版"        # 省ける
    body = "show version\\nshow clock\\n"
    mode = "prompt"                   # prompt（既定）・wait・continuous
    prompt_timeout_seconds = 30       # prompt のときだけ。省ければ 30
    # wait_seconds = 2                # wait のときだけ。必須（既定値は無い）
    # line_interval_ms = 200          # continuous のときだけ。省ければ 0

書くときは同じフォルダの一時ファイルに書いて fsync し、置き換える。誤りの文は場所だけで、中身の値は入れない。
"""

from __future__ import annotations

import json
import os
import tempfile
import tomllib
from collections.abc import Iterable
from pathlib import Path
from typing import Any, Final

from commandpilot.settings.paths import Locations
from commandpilot.settings.storage import memory
from commandpilot.settings.registered.model import (
    CommandError,
    RegisteredCommand,
    check_commands,
    command_to_mapping,
    commands_from_list,
)

COMMANDS_NAME: Final = "commands.toml"
SCHEMA_VERSION: Final = "1"
_TOP_KEYS: Final = {"schema_version", "command"}


class RegisteredFileError(Exception):
    """commands.toml が読めない・書けない・形が違う。文は場所だけで、ファイルの中の値は入れない。"""


def commands_path(locations: Locations) -> Path:
    """commands.toml の場所（設定のフォルダの直下。フォルダは作らない）。"""
    return locations.settings_dir / COMMANDS_NAME


def load_commands(path: Path) -> tuple[RegisteredCommand, ...]:
    """commands.toml を読む。ファイルが無ければ空。読めない・形が違うときは ``RegisteredFileError``。"""
    if memory.is_placed(path):  # モード②③（REQ-33）：メモリの置き場所
        raw = memory.read(path)
        if raw is None:
            return ()
    else:
        try:
            raw = path.read_bytes()
        except FileNotFoundError:
            return ()
        except OSError as exc:
            raise RegisteredFileError(f"{path}: 読めません（{exc.strerror or type(exc).__name__}）") from None
    try:
        data = tomllib.loads(raw.decode("utf-8-sig"))
    except UnicodeDecodeError:
        raise RegisteredFileError(f"{path}: UTF-8 の文字として読めません") from None
    except tomllib.TOMLDecodeError:
        raise RegisteredFileError(f"{path}: TOML として読めません") from None
    return _from_data(data, path)


def _from_data(data: dict[str, Any], path: Path) -> tuple[RegisteredCommand, ...]:
    for key in data:
        if key not in _TOP_KEYS:
            raise RegisteredFileError(f"{path}: {key} は知らない項目です")
    version = data.get("schema_version")
    if not isinstance(version, str) or version != SCHEMA_VERSION:
        raise RegisteredFileError(f'{path}: schema_version は文字の "{SCHEMA_VERSION}" にしてください')
    items = data.get("command", [])
    try:
        return commands_from_list(items, "command")
    except CommandError as exc:
        raise RegisteredFileError(f"{path}: {exc}") from None


def _toml_string(value: str) -> str:
    return json.dumps(value, ensure_ascii=False).replace("\x7f", "\\u007f")


def _toml_number(value: float) -> str:
    return repr(value) if isinstance(value, float) else str(value)


def render_commands(items: Iterable[RegisteredCommand]) -> str:
    """commands.toml の中身。"""
    lines = [f'schema_version = "{SCHEMA_VERSION}"']
    for item in items:
        lines += ["", "[[command]]"]
        for key, value in command_to_mapping(item).items():
            lines.append(f"{key} = {_toml_string(value) if isinstance(value, str) else _toml_number(value)}")
    return "\n".join(lines) + "\n"


def save_commands(path: Path, items: Iterable[RegisteredCommand]) -> None:
    """一覧を commands.toml に書く。確かめ（名前の重なりを含む）、同じフォルダの一時ファイルに書いて fsync し、置き換える。"""
    try:
        checked = check_commands(items)
    except CommandError as exc:
        raise RegisteredFileError(f"{path}: 書けません（{exc}）") from None
    text = render_commands(checked)
    tmp_name: str | None = None
    try:
        if memory.is_placed(path):
            memory.write(path, text.encode("utf-8"))
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
    except OSError as exc:
        if tmp_name is not None:
            Path(tmp_name).unlink(missing_ok=True)
        raise RegisteredFileError(f"{path}: 書けません（{exc.strerror or type(exc).__name__}）") from None
    except BaseException:
        if tmp_name is not None:
            Path(tmp_name).unlink(missing_ok=True)
        raise
