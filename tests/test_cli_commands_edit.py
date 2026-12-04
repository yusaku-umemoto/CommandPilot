"""commands add / edit / remove の CLI（REQ-34）。値はすべて架空。

- 全体（commands.toml）とフォルダ（devices.json の commands）の足す・直す・消すが、画面の口（commands_save・commands_remove）と同じ結果になる
- TTY は要らない（登録コマンドは保護された設定ではない）。ただし機器へ送る口は無い
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import pytest

from commandpilot.cli.main import _build_parser
from commandpilot.settings.devices.store import load_devices
from commandpilot.settings.registered.store import load_commands
from tests.cli_edit_support import new_home, run, snapshot
from tests.gui.helpers import Rig
from tests.transfer_support import Home


@pytest.fixture
def home(tmp_path: Path) -> Home:
    return new_home(tmp_path / "cli")


@pytest.fixture
def screen(tmp_path: Path):
    twin = new_home(tmp_path / "screen")
    rig = Rig(tmp_path / "rigdir", config_file=twin.world.config_file, devices_file=twin.world.devices_file,
              audit_file=twin.world.audit_file, commands_file=twin.commands_file)
    yield twin, rig
    rig.close()


def files_of(home: Home) -> tuple[bytes, bytes]:
    return home.commands_file.read_bytes(), home.world.devices_file.read_bytes()


# ---- 全体 ----
def test_add_edit_and_remove_a_global_command_match_the_screen(home: Home, screen):
    twin, rig = screen
    code, out, err = run(["commands", "add", "ifを見る", "--body", "show interfaces\nshow ip route", "--description", "確認用",
                          "--mode", "continuous", "--line-interval-ms", "200"], home, tty=False)
    assert code == 0, err
    assert rig.api.commands_save("", None, {"name": "ifを見る", "body": "show interfaces\nshow ip route", "description": "確認用",
                                           "mode": "continuous", "line_interval_ms": 200})["ok"]
    assert files_of(home) == files_of(twin)
    saved = {c.name: c for c in load_commands(home.commands_file)}["ifを見る"]
    assert saved.mode == "continuous" and saved.line_interval_ms == 200 and saved.description == "確認用"

    # 直す：渡した欄だけを上書きする
    code, out, err = run(["commands", "edit", "ifを見る", "--body", "show version", "--rename", "版"], home, tty=False)
    assert code == 0, err
    assert rig.api.commands_save("", "ifを見る", {"name": "版", "body": "show version", "description": "確認用",
                                                 "mode": "continuous", "line_interval_ms": 200})["ok"]
    assert files_of(home) == files_of(twin)
    edited = {c.name: c for c in load_commands(home.commands_file)}["版"]
    assert edited.description == "確認用" and edited.mode == "continuous" and edited.body == "show version"

    code, out, err = run(["commands", "remove", "版"], home, tty=False)
    assert code == 0, err
    assert rig.api.commands_remove("", "版")["ok"]
    assert files_of(home) == files_of(twin)
    assert "版" not in {c.name for c in load_commands(home.commands_file)}


def test_the_body_can_come_from_a_file(home: Home, tmp_path: Path):
    body = tmp_path / "body.txt"
    body.write_text("show clock\nshow users\n", encoding="utf-8")
    code, out, err = run(["commands", "add", "ファイルから", "--body-file", str(body)], home, tty=False)
    assert code == 0, err
    assert {c.name: c for c in load_commands(home.commands_file)}["ファイルから"].body == "show clock\nshow users\n"


def test_edit_keeps_the_fields_it_was_not_given(home: Home):
    code, out, err = run(["commands", "edit", "時刻", "--description", "いまの時刻"], home, tty=False)
    assert code == 0, err
    item = {c.name: c for c in load_commands(home.commands_file)}["時刻"]
    assert item.description == "いまの時刻" and item.body == "show clock\n"


# ---- フォルダ ----
def test_a_folder_command_matches_the_screen_and_keeps_the_other_fields(home: Home, screen):
    twin, rig = screen
    code, out, err = run(["commands", "add", "経路", "--folder", "東京/本社", "--body", "show ip route"], home, tty=False)
    assert code == 0, err
    assert rig.api.commands_save("東京/本社", None, {"name": "経路", "body": "show ip route"})["ok"]
    assert files_of(home) == files_of(twin)
    folder = load_devices(home.world.devices_file).folder(("東京", "本社"))
    assert {c.name for c in folder.commands} == {"本社の確認", "経路"}
    assert folder.llm_profiles.profile_ids == ("a" * 32,)  # ほかの欄（保護された設定）は値を変えない

    assert run(["commands", "edit", "経路", "--folder", "東京/本社", "--body", "show ip route summary"], home, tty=False)[0] == 0
    assert rig.api.commands_save("東京/本社", "経路", {"name": "経路", "body": "show ip route summary"})["ok"]
    assert run(["commands", "remove", "本社の確認", "--folder", "東京/本社"], home, tty=False)[0] == 0
    assert rig.api.commands_remove("東京/本社", "本社の確認")["ok"]
    assert files_of(home) == files_of(twin)


def test_a_folder_command_never_touches_the_audit_log_or_the_known_hosts(home: Home):
    before = snapshot(home)
    assert run(["commands", "add", "x", "--folder", "大阪", "--body", "show x"], home, tty=False)[0] == 0
    after = snapshot(home)
    assert after["audit.jsonl"] == before["audit.jsonl"] and after["known_hosts.json"] == before["known_hosts.json"]


# ---- 誤り ----
@pytest.mark.parametrize("argv", [
    ["commands", "add", "版を見る", "--body", "show version"],  # 同じ名前
    ["commands", "add", "新"],  # 中身が無い
    ["commands", "add", "新", "--body", "a", "--body-file", "/nonexistent/x"],  # 中身を2つ渡した
    ["commands", "add", "新", "--body-file", "/nonexistent/x"],  # 読めないファイル
    ["commands", "add", "新", "--body", "a", "--folder", "ない/フォルダ"],
    ["commands", "edit", "ない名前", "--body", "x"],
    ["commands", "remove", "ない名前"],
    ["commands", "remove", "時刻", "--folder", "ない/フォルダ"],
    ["commands", "add", "新", "--body", "x", "--mode", "teleport"],
    ["commands", "add", "新", "--body", "x", "--wait-seconds", "-1"],
])
def test_bad_input_is_refused_and_nothing_changes(home: Home, argv: list[str]):
    before = snapshot(home)
    code, out, err = run(argv, home, tty=False)
    assert code == 2, err
    assert snapshot(home) == before


def test_modes_two_and_three_refuse_these_commands_too(home: Home):
    from commandpilot.settings.config import STORAGE_MEMORY, save_storage

    save_storage(home.world.config_file, STORAGE_MEMORY, "")
    for argv in (["commands", "add", "x", "--body", "y"], ["commands", "remove", "時刻"], ["commands", "edit", "時刻", "--body", "y"]):
        code, out, err = run(argv, home, tty=False)
        assert code == 2 and "画面で操作してください" in err


def test_list_still_works_and_shows_the_added_command(home: Home):
    assert run(["commands", "add", "追加", "--body", "show a"], home, tty=False)[0] == 0
    code, out, err = run(["commands", "list", "--json"], home, tty=False)
    assert code == 0 and "追加" in [c["name"] for c in json.loads(out)["commands"]]


# ---- 送る口は無い ----
def _all_names(parser: argparse.ArgumentParser) -> set[str]:
    names: set[str] = set()
    for action in parser._actions:
        names.update(action.option_strings)
        if action.dest and action.dest != "help":
            names.add(action.dest)
        if isinstance(action, argparse._SubParsersAction):
            for name, sub in action.choices.items():
                names.add(name)
                names |= _all_names(sub)
    return names


def test_there_is_no_way_to_send_a_registered_command_from_the_cli():
    commands = next(a for a in _build_parser()._actions if isinstance(a, argparse._SubParsersAction)).choices["commands"]
    names = {n.lower() for n in _all_names(commands)}
    assert {"list", "add", "edit", "remove"} <= names
    for name in names:
        for word in ("send", "run", "exec", "execute", "prepare", "device-name", "connect"):
            assert word not in name, name
    from commandpilot.cli import commands_edit_cmd

    text = Path(commands_edit_cmd.__file__).read_text(encoding="utf-8")
    for word in ("sendport", "open_terminal", "terminal.session", "RegisteredRun", "send_text"):
        assert word not in text
