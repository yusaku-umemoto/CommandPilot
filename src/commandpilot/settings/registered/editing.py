"""登録コマンドの場所ごとの編集：全体（commands.toml）とフォルダ（devices.json）の一覧を、足す・直す・消す（REQ-26・REQ-34）。
画面（gui/bridge.py の ``commands_save``・``commands_remove``）と CLI（``commands add``・``edit``・``remove``）が、同じこの口を呼ぶ。

- 場所は「」（全体）か、フォルダのパス（``東京/本社``）。フォルダの一覧は devices.json の ``commands`` だけを書き換える（ほかの欄は値を変えない）
- 読んで書く間に別の保存が入らないよう、鍵の中で順に書く（全体は専用の鍵、devices.json は config.toml と同じ鍵 ``CONFIG_FILE_LOCK``。
  保護された設定の書き込み・資格情報の名前の変更と同じ鍵）
- 保護された設定ではないので、TTY の確認も監査ログも要らない。**機器へ送る口は無い**（送るのは画面の確認を通したものだけ）
- 誤りは ``CommandsEditError``（``code`` は invalid_input・commands_error・devices_error・not_found）。文に値は入れない
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from commandpilot.settings.config import CONFIG_FILE_LOCK
from commandpilot.settings.devices import model as devices_model
from commandpilot.settings.devices.store import DevicesFileError, FolderNotFoundError, load_devices, update_folder_commands
from commandpilot.settings.registered import model as registered_model
from commandpilot.settings.registered.model import CommandError, RegisteredCommand
from commandpilot.settings.registered.store import RegisteredFileError, load_commands, save_commands

GLOBAL_LABEL: Final = "全体"
_EDIT_LOCK = threading.Lock()  # 登録コマンドの保存・消すを1度に1つにする（読んで書く間に別の保存が入らない）

Items = tuple[RegisteredCommand, ...]


class CommandsEditError(Exception):
    """登録コマンドの一覧を決められない・書けない。"""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        self.message = message
        super().__init__(message)


@dataclass(frozen=True)
class Place:
    """場所1つ（全体かフォルダ）の登録コマンドの一覧。"""

    place: str  # 「」（全体）かフォルダのパス
    label: str
    commands: Items


def replace_command(items: Items, original: str | None, new: RegisteredCommand) -> Items:
    """足す（original が無い）か、original の件を new に置き換える。"""
    if original is None:
        return registered_model.check_commands((*items, new))  # 名前の重なりはここで断る（入力の誤りとして返す）
    key = registered_model.name_key(original)
    if not any(registered_model.name_key(item.name) == key for item in items):
        raise CommandError("command", "の直す元の登録コマンドが見つかりません（一覧を開き直してください）")
    return registered_model.check_commands(tuple(new if registered_model.name_key(item.name) == key else item for item in items))


def remove_command(items: Items, name: str) -> Items:
    key = registered_model.name_key(name)
    kept = tuple(item for item in items if registered_model.name_key(item.name) != key)
    if len(kept) == len(items):
        raise CommandError("command", "の消す登録コマンドが見つかりません（一覧を開き直してください）")
    return kept


def list_places(commands_file: Path | None, devices_file: Path | None) -> list[Place]:
    """場所ごとの一覧（全体と、機器一覧の全フォルダ）。"""
    if commands_file is None:
        raise CommandsEditError("commands_error", "登録コマンドの場所が決まっていません")
    try:
        global_commands = load_commands(commands_file)
        devices = load_devices(devices_file) if devices_file is not None else devices_model.DeviceList()
    except RegisteredFileError as exc:
        raise CommandsEditError("commands_error", f"登録コマンドを読めません：{exc}") from None
    except DevicesFileError as exc:
        raise CommandsEditError("devices_error", f"機器一覧を読めません：{exc}") from None
    places = [Place("", GLOBAL_LABEL, tuple(global_commands))]
    for path in devices.folder_paths():
        folder = devices.folder(path)
        assert folder is not None
        text = devices_model.folder_text(path)
        places.append(Place(text, text, tuple(folder.commands)))
    return places


def edit_commands(commands_file: Path | None, devices_file: Path | None, place: str,
                  change_items: Callable[[Items], Items]) -> str:
    """全体（place が空）かフォルダの一覧を読み、change_items で変えて書く。devices.json のほかの欄はそのまま残る。書いた場所（全体は「」）を返す。"""
    if commands_file is None:
        raise CommandsEditError("commands_error", "登録コマンドの場所が決まっていません")
    try:
        if not place.strip():
            with _EDIT_LOCK:
                save_commands(commands_file, change_items(load_commands(commands_file)))
            return ""
        if devices_file is None:
            raise CommandsEditError("devices_error", "機器一覧の場所が決まっていません")
        try:
            path = devices_model.parse_folder_path(place)
        except devices_model.FieldError as exc:
            raise CommandsEditError("invalid_input", str(exc)) from None
        with CONFIG_FILE_LOCK:  # devices.json は、保護された設定の書き込みと同じ鍵の中で書く（REQ-28）
            try:
                update_folder_commands(devices_file, path, change_items)  # 登録コマンドだけを書き換える口。ほかの欄は値を変えない
            except FolderNotFoundError:
                raise CommandsEditError("not_found", "そのフォルダが機器一覧にありません") from None
        return devices_model.folder_text(path)
    except CommandError as exc:
        raise CommandsEditError("invalid_input", str(exc)) from None
    except RegisteredFileError as exc:
        raise CommandsEditError("commands_error", f"登録コマンドを書けません：{exc}") from None
    except DevicesFileError as exc:
        raise CommandsEditError("devices_error", f"機器一覧を読めない・書けません：{exc}") from None


def save_command(commands_file: Path | None, devices_file: Path | None, place: str, original: str | None,
                 command: RegisteredCommand) -> str:
    """登録コマンドを足す（original が無い）か直す。"""
    return edit_commands(commands_file, devices_file, place, lambda items: replace_command(items, original or None, command))


def delete_command(commands_file: Path | None, devices_file: Path | None, place: str, name: str) -> str:
    """登録コマンドを消す。"""
    return edit_commands(commands_file, devices_file, place, lambda items: remove_command(items, name))
