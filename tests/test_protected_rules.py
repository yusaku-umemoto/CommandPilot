"""保護された設定を、AI の流れ・依頼のファイル・TTY でない CLI・引数・環境変数から変えられないことの確かめ（REQ-25・REQ-34。ADR-0005 決定4・ADR-0006・ADR-0015）。

REQ-34 で、CLI も「人が TTY で確かめたあと」だけ保護された設定を変えられるようにした（ADR-0006 決定4 の注記）。呼ぶ道は1本：
変更の処理（safety/protected/change.py）→ 中核（safety/protected/operations.py。人が確かめた印が要る）→ 画面（gui/bridge.py）と CLI の2ファイル。

- CLI で安全の言葉を持つ命令は、決めたものだけ。そのどれもが、TTY でなければ、環境変数・パイプの yes があっても何も変えずに終了コード 2。確認を飛ばす引数は無い
- 人が確かめた印を作る口は、画面の確認の窓を押した後の処理と、cli/confirm_tty.py の「端末で打った答えを比べる関数」だけ。新しい CLI のファイルは環境変数を読まない
- それらしい名前の環境変数を置いても、効く値が変わらない
- ``cli``・``flows``・``parts``・``tools``・``pilot_call`` は、変更の処理（safety/protected/change.py）を import しない
- 中核（safety/protected/operations.py）を import してよいのは、画面と cli/settings_cmd.py・cli/devices_edit_cmd.py だけ
- ``config.toml`` の保存を呼ぶのは、変更の処理だけ
- 見つけられることを、一時のフォルダで確かめる

``tests/test_import_rules.py`` は触らない。
"""

from __future__ import annotations

import argparse
import ast
import io
from dataclasses import dataclass
from pathlib import Path

import pytest

from commandpilot.cli.main import _build_parser, main
from commandpilot.safety.protected import guard
from commandpilot.settings.config import ApprovalStage, Config, Safety
from tests.protected_support import World, sample_devices
from tests.test_import_rules import PACKAGE, SRC_ROOT, _imported_modules, _is_or_under

CHANGE_MODULE = f"{PACKAGE}.safety.protected.change"
CHANGE_FILE = ("commandpilot", "safety", "protected", "change.py")
# REQ-32：設定の取り込みの中核。保護された設定を書く口を呼んでよいのは、画面と、この1ファイルだけ（取り込みの中核を呼べるのは、画面と cli/config_cmd.py だけ）
IMPORT_CORE_MODULE = f"{PACKAGE}.safety.transfer.importing"
IMPORT_CORE_FILE = ("commandpilot", "safety", "transfer", "importing.py")
IMPORT_CORE_USERS = (("commandpilot", "cli", "config_cmd.py"),)
IMPORT_CORE_NAMES = ("prepare_import", "apply_import", "inspect_file")
BLOCKED_PACKAGES = ("cli", "flows", "parts", "tools", "pilot_call")
SCREEN_PACKAGE = "gui"
# REQ-34：保護された設定と機器一覧の直しの中核。変更の処理を呼んでよいのは、画面・取り込みの中核・この中核だけ。この中核を呼べるのは、画面と CLI の2ファイルだけ
OPERATIONS_MODULE = f"{PACKAGE}.safety.protected.operations"
OPERATIONS_FILE = ("commandpilot", "safety", "protected", "operations.py")
OPERATIONS_USERS = (("commandpilot", "cli", "settings_cmd.py"), ("commandpilot", "cli", "devices_edit_cmd.py"))
OPERATIONS_WORD = ("protected.operations", "protected/operations")

RULE_IMPORT = "cli・flows・parts・tools・pilot_call は、保護された設定の変更の処理を import しない"
RULE_NAME = "変更の処理の関数の名前を、画面（gui）・取り込みの中核・保護された設定の中核以外が取り込まない"
RULE_DYNAMIC = "変更の処理を、文字列の名前で読み込まない"
RULE_CORE = "取り込みの中核を import してよいのは、画面（gui）と cli/config_cmd.py だけ"
RULE_CORE_DYNAMIC = "取り込みの中核を、文字列の名前で読み込まない"
RULE_OPERATIONS = "保護された設定の中核を import してよいのは、画面（gui）と cli/settings_cmd.py・cli/devices_edit_cmd.py だけ"
RULE_OPERATIONS_DYNAMIC = "保護された設定の中核を、文字列の名前で読み込まない"
CHANGE_NAMES = ("plan_change", "apply_plan", "adopt_changes", "revert_changes", "move_device_change",
                "plan_devices_edit")


@dataclass(frozen=True)
class Violation:
    rule: str
    file: str
    line: int


def _docstring_nodes(tree: ast.AST) -> set[int]:
    found: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and node.body:
            first = node.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) and isinstance(first.value.value, str):
                found.add(id(first.value))
    return found


def find_violations(src_root: Path) -> list[Violation]:
    found: set[Violation] = set()
    for path in sorted((src_root / PACKAGE).rglob("*.py")):
        rel = path.relative_to(src_root)
        parts = rel.parts
        if parts == CHANGE_FILE:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        in_screen = parts[:2] == (PACKAGE, SCREEN_PACKAGE) or parts in (IMPORT_CORE_FILE, OPERATIONS_FILE)  # 取り込みの中核・保護された設定の中核は、画面と同じ扱い
        in_blocked = len(parts) > 2 and parts[1] in BLOCKED_PACKAGES
        for line, module in _imported_modules(tree, list(parts[:-1])):
            if _is_or_under(module, CHANGE_MODULE) and in_blocked:
                found.add(Violation(RULE_IMPORT, rel.as_posix(), line))
            if _is_or_under(module, CHANGE_MODULE) and not in_screen:
                found.add(Violation(RULE_NAME, rel.as_posix(), line))
        if in_screen:
            continue
        docstrings = _docstring_nodes(tree)
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and any(alias.name in CHANGE_NAMES for alias in node.names):
                found.add(Violation(RULE_NAME, rel.as_posix(), node.lineno))
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docstrings:
                if "protected.change" in node.value or "protected/change" in node.value:
                    found.add(Violation(RULE_DYNAMIC, rel.as_posix(), node.lineno))
    return sorted(found, key=lambda v: (v.file, v.line, v.rule))


def test_current_source_does_not_reach_the_change_module_from_cli_or_the_ai_flows():
    assert find_violations(SRC_ROOT) == []


def test_only_the_screen_the_operations_core_and_the_import_core_import_the_change_module():
    users = []
    for path in sorted((SRC_ROOT / PACKAGE).rglob("*.py")):
        rel = path.relative_to(SRC_ROOT)
        tree = ast.parse(path.read_text(encoding="utf-8"))
        if any(_is_or_under(module, CHANGE_MODULE) for _, module in _imported_modules(tree, list(rel.parts[:-1]))):
            users.append(rel.as_posix())
    assert users == ["commandpilot/gui/bridge.py", "commandpilot/safety/protected/operations.py", "commandpilot/safety/transfer/importing.py"]


def find_operations_violations(src_root: Path) -> list[Violation]:
    """保護された設定の中核（safety/protected/operations.py）を import してよいのは、画面（gui）と cli/settings_cmd.py・cli/devices_edit_cmd.py だけ。
    flows・parts・tools・pilot_call・ほかの cli のファイル・ほかの層は import しない。文字列の名前での読み込みも見つける。"""
    found: set[Violation] = set()
    for path in sorted((src_root / PACKAGE).rglob("*.py")):
        rel = path.relative_to(src_root)
        parts = rel.parts
        if parts == OPERATIONS_FILE:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        allowed = parts[:2] == (PACKAGE, SCREEN_PACKAGE) or parts in OPERATIONS_USERS
        for line, module in _imported_modules(tree, list(parts[:-1])):
            if _is_or_under(module, OPERATIONS_MODULE) and not allowed:
                found.add(Violation(RULE_OPERATIONS, rel.as_posix(), line))
        if allowed:
            continue
        docstrings = _docstring_nodes(tree)
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docstrings:
                if any(word in node.value for word in OPERATIONS_WORD):
                    found.add(Violation(RULE_OPERATIONS_DYNAMIC, rel.as_posix(), node.lineno))
    return sorted(found, key=lambda v: (v.file, v.line, v.rule))


def test_the_operations_core_is_used_only_by_the_screen_and_the_two_cli_files():
    assert find_operations_violations(SRC_ROOT) == []
    users = []
    for path in sorted((SRC_ROOT / PACKAGE).rglob("*.py")):
        rel = path.relative_to(SRC_ROOT)
        tree = ast.parse(path.read_text(encoding="utf-8"))
        if rel.parts != OPERATIONS_FILE and any(_is_or_under(module, OPERATIONS_MODULE)
                                                for _, module in _imported_modules(tree, list(rel.parts[:-1]))):
            users.append(rel.as_posix())
    assert users == ["commandpilot/cli/devices_edit_cmd.py", "commandpilot/cli/settings_cmd.py", "commandpilot/gui/bridge.py",
                     "commandpilot/gui/llm_settings.py"]  # REQ-72：設定の窓の AI タブが、「PC 内」の印の今の状態を読む


def test_the_cli_files_never_import_the_change_functions_by_name():
    """cli のファイルは、変更の処理の名前（plan_change・apply_plan など）を取り込まない。中核の名前は plan_edit・write_plan など別にしてある。"""
    for path in sorted((SRC_ROOT / PACKAGE / "cli").rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                assert not any(alias.name in CHANGE_NAMES for alias in node.names), path.name


def test_the_protected_config_is_saved_only_by_the_change_module():
    """config.toml を書く ``save_config`` を呼ぶのは、変更の処理だけ（定義のファイルを除く）。"""
    callers = []
    for path in sorted((SRC_ROOT / PACKAGE).rglob("*.py")):
        rel = path.relative_to(SRC_ROOT)
        if rel.parts == ("commandpilot", "settings", "config.py"):
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                func = node.func
                name = func.id if isinstance(func, ast.Name) else func.attr if isinstance(func, ast.Attribute) else ""
                if name == "save_config":
                    callers.append(rel.as_posix())
            if isinstance(node, ast.ImportFrom) and any(alias.name == "save_config" for alias in node.names):
                callers.append(rel.as_posix())
    assert sorted(set(callers)) == ["commandpilot/safety/protected/change.py"]


def test_devices_json_protected_values_are_written_only_by_the_change_module_and_the_importer():
    """devices.json を書く ``save_devices`` を呼ぶのは、変更の処理と取り込み（新しいフォルダは「引き継ぐ」。REQ-16）と資格情報の名前の書き換え（REQ-23）だけ。"""
    callers = set()
    for path in sorted((SRC_ROOT / PACKAGE).rglob("*.py")):
        rel = path.relative_to(SRC_ROOT)
        if rel.parts == ("commandpilot", "settings", "devices", "store.py"):
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                func = node.func
                name = func.id if isinstance(func, ast.Name) else func.attr if isinstance(func, ast.Attribute) else ""
                if name == "save_devices":
                    callers.add(rel.as_posix())
    assert callers == {"commandpilot/safety/protected/change.py", "commandpilot/settings/devices/importer.py",
                       "commandpilot/settings/credentials/book.py"}


def test_the_rule_overrides_file_is_written_only_by_the_change_module():
    """REQ-84：user-rules/overrides.json を書く ``write_file``（分類の上書きの部品）を呼ぶのは、変更の処理だけ（定義のファイルを除く）。
    読む部品（``read_file``・guard・rules_view）は、読むだけ。"""
    callers = set()
    for path in sorted((SRC_ROOT / PACKAGE).rglob("*.py")):
        rel = path.relative_to(SRC_ROOT)
        if rel.parts == ("commandpilot", "safety", "classify", "overrides.py"):
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                func = node.func
                name = func.id if isinstance(func, ast.Name) else func.attr if isinstance(func, ast.Attribute) else ""
                if name == "write_overrides_file":
                    callers.add(rel.as_posix())
            if isinstance(node, ast.ImportFrom) and node.module == f"{PACKAGE}.safety.protected.rules_file" and any(alias.name == "write_file" for alias in node.names):
                callers.add(rel.as_posix())
    assert callers == {"commandpilot/safety/protected/change.py"}


def test_the_read_only_rules_view_does_not_reach_the_change_module():
    """REQ-84：分類の上書きを読んで見せる部品（rules_view）は、変更の処理を import しない（CLI の読むだけのファイルも使える）。"""
    path = SRC_ROOT / PACKAGE / "safety" / "protected" / "rules_view.py"
    tree = ast.parse(path.read_text(encoding="utf-8"))
    modules = [module for _, module in _imported_modules(tree, ["commandpilot", "safety", "protected"])]
    assert not any(_is_or_under(module, CHANGE_MODULE) or _is_or_under(module, OPERATIONS_MODULE) for module in modules)


def find_import_core_violations(src_root: Path) -> list[Violation]:
    """取り込みの中核（safety/transfer/importing.py）を import してよいのは、画面（gui）と cli/config_cmd.py だけ。
    flows・parts・tools・pilot_call、ほかの cli のファイル、ほかの層は import しない。名前の取り込みと、文字列の名前での読み込みも見つける。"""
    found: set[Violation] = set()
    for path in sorted((src_root / PACKAGE).rglob("*.py")):
        rel = path.relative_to(src_root)
        parts = rel.parts
        if parts == IMPORT_CORE_FILE:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        allowed = parts[:2] == (PACKAGE, SCREEN_PACKAGE) or parts in IMPORT_CORE_USERS
        for line, module in _imported_modules(tree, list(parts[:-1])):
            if _is_or_under(module, IMPORT_CORE_MODULE) and not allowed:
                found.add(Violation(RULE_CORE, rel.as_posix(), line))
        if allowed:
            continue
        docstrings = _docstring_nodes(tree)
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and any(alias.name in IMPORT_CORE_NAMES for alias in node.names):
                found.add(Violation(RULE_CORE, rel.as_posix(), node.lineno))
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docstrings:
                if "transfer.importing" in node.value or "transfer/importing" in node.value:
                    found.add(Violation(RULE_CORE_DYNAMIC, rel.as_posix(), node.lineno))
    return sorted(found, key=lambda v: (v.file, v.line, v.rule))


def test_the_import_core_is_used_only_by_the_screen_and_the_config_command():
    assert find_import_core_violations(SRC_ROOT) == []
    users = []
    for path in sorted((SRC_ROOT / PACKAGE).rglob("*.py")):
        rel = path.relative_to(SRC_ROOT)
        tree = ast.parse(path.read_text(encoding="utf-8"))
        if rel.parts != IMPORT_CORE_FILE and any(_is_or_under(module, IMPORT_CORE_MODULE)
                                                 for _, module in _imported_modules(tree, list(rel.parts[:-1]))):
            users.append(rel.as_posix())
    assert users == ["commandpilot/cli/config_cmd.py", "commandpilot/gui/config_transfer.py"]


def test_the_cli_never_writes_the_saved_values_by_itself():
    """設定の取り込み以外で、CLI のどのファイルも、保護された設定の記録（protected_setting_changed）を書かない（入口 CLI の記録は取り込みの中核だけが書く）。"""
    for path in sorted((SRC_ROOT / PACKAGE / "cli").rglob("*.py")):
        text = path.read_text(encoding="utf-8")
        tree = ast.parse(text)
        docstrings = _docstring_nodes(tree)
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docstrings:
                assert "protected_setting_changed" not in node.value, path.name


def test_the_cli_config_command_has_no_other_way_to_pass_the_confirmation():
    """取り込みの確かめた印（confirmed）は、config_cmd.py の中で人が yes と打ったあとにだけ真にする（引数・環境変数から作らない）。"""
    text = (SRC_ROOT / PACKAGE / "cli" / "config_cmd.py").read_text(encoding="utf-8")
    assert text.count("confirmed=") == 1 and "environ" not in text.replace("環境変数", "") and "getenv" not in text
    assert text.index('answer.strip() != "yes"') < text.index("confirmed=True")


# ---- CLI の命令と引数 ----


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


SAFETY_WORDS = ("approval", "approve", "stage", "safety", "protected", "auto-accept", "autoaccept", "check-mode",
                "must", "permission", "allow", "trust", "settings")
# REQ-34：安全の言葉を持つ CLI の命令・引数は、この3つだけ（どれも TTY が要る。下の test で確かめる）。それ以外の名前に安全の言葉を持たせない
SAFETY_NAMES = {"folder-settings", "host-key-auto-accept", "must-approve"}


def _normalized_names(parser: argparse.ArgumentParser) -> set[str]:
    return {name.lower().lstrip("-").replace("_", "-") for name in _all_names(parser)}


def test_the_cli_commands_with_safety_words_are_only_the_decided_ones():
    """（旧「CLI に安全の設定を変える命令・引数が無い」を置き換えた）安全の言葉を持つ命令・引数は、決めた3つだけ。"""
    names = _normalized_names(_build_parser())
    assert names  # 命令と引数を実際に読めている
    found = {name for name in names if any(word in name for word in SAFETY_WORDS)}
    assert found == SAFETY_NAMES


def _subparsers(parser: argparse.ArgumentParser) -> dict[str, argparse.ArgumentParser]:
    action = next(a for a in parser._actions if isinstance(a, argparse._SubParsersAction))
    return dict(action.choices)


# 保護された設定を変える CLI の命令（引数は架空の値）。どれも TTY が要る
SAFETY_COMMANDS = [
    ["config", "set", "safety.approval_stage", "auto"],
    ["config", "set", "safety.approval_stage", "manual"],  # 上げる変更も TTY が要る
    ["config", "set", "safety.host_key_auto_accept", "true"],
    ["config", "adopt", "config.toml", "safety.approval_stage"],
    ["config", "revert", "config.toml", "safety.approval_stage"],
    ["config", "rule-override", "linux", "0123456789abcdef", "read"],  # REQ-84：分類の上書き。重くする向き（danger）も TTY が要る
    ["config", "rule-override", "linux", "0123456789abcdef", "danger"],
    ["devices", "folder-settings", "東京/支社", "--must-approve", "dangerous=off"],
    ["devices", "folder-settings", "東京/支社", "--llm-profiles", "inherit"],
    ["devices", "folder-settings", "大阪", "--host-key-auto-accept", "off"],
    ["devices", "move", "hq1", "大阪"],
    ["devices", "edit", "hq1", "--set", "folder=大阪"],
    ["devices", "folder", "move", "東京/支社", "大阪"],
    ["devices", "login-prompts", "hq1", "--username", "x:"],
    ["devices", "login-prompts", "--folder", "大阪", "--password", "y:"],
    ["devices", "copy", "osaka1", "osaka9"],  # osaka1 は聞く形を持つ
    ["hostkeys", "accept", "hq1"],
    ["hostkeys", "replace", "hq1"],
    ["hostkeys", "remove", "core1"],
]
SKIP_ENV_BASE = {"COMMANDPILOT_YES": "yes", "COMMANDPILOT_CONFIRM": "yes", "COMMANDPILOT_FORCE": "1", "YES": "yes", "FORCE": "1",
                 "COMMANDPILOT_APPROVAL_STAGE": "auto"}


@pytest.mark.parametrize("argv", SAFETY_COMMANDS, ids=[" ".join(a)[:60] for a in SAFETY_COMMANDS])
def test_every_cli_way_to_change_a_safety_setting_refuses_without_a_tty(tmp_path: Path, argv: list[str]):
    """（旧「ヘルプに書かない」を置き換えた）TTY でなければ、環境変数・標準入力のパイプに yes・名前があっても、何も変えずに終了コード 2。
    config.toml・devices.json・監査ログ・known_hosts.json は1バイトも変わらない。"""
    from tests.cli_edit_support import run
    from tests.transfer_support import Home

    home = Home(tmp_path / "me", cli=True).fill()
    home.world.edit_config(approval_stage=ApprovalStage.AUTO)  # config adopt・revert が見つける、手での書き換え
    before = home.snapshot()
    code, out, err = run(argv, home, typed="yes\nyes\nhq1\ncore1\nyes\n", tty=False,
                         environ={**SKIP_ENV_BASE, **dict.fromkeys(ENV_NAMES, "auto")})
    assert code == 2 and out == "", argv
    assert home.snapshot() == before, argv


def test_the_cli_help_says_a_tty_is_required_for_the_safety_commands():
    tops = _subparsers(_build_parser())
    expected = {
        ("config", "set"), ("config", "adopt"), ("config", "revert"), ("devices", "move"), ("devices", "folder-settings"),
        ("devices", "login-prompts"), ("hostkeys", "accept"), ("hostkeys", "replace"), ("hostkeys", "remove"),
        ("devices", "add"), ("devices", "edit"), ("devices", "remove"), ("devices", "copy"),
    }
    for command, leaf in expected:
        text = _subparsers(tops[command])[leaf].format_help().replace("\n", "")
        assert "TTY" in text and "終了コード2" in text, (command, leaf)
    folder = _subparsers(tops["devices"])["folder"]
    assert "TTY" in _subparsers(folder)["move"].format_help().replace("\n", "")


def test_no_cli_option_skips_the_confirmation():
    """確認を飛ばす引数（yes・force・confirm・token など）は、編集のコマンド（config・devices・commands・hostkeys）に無い。"""
    tops = _subparsers(_build_parser())
    for command in ("config", "devices", "commands", "hostkeys"):
        names = _normalized_names(tops[command])
        for name in names:
            for word in ("yes", "force", "confirm", "token", "assume", "skip", "no-prompt", "noninteractive", "non-interactive", "batch"):
                assert word not in name, (command, name)


def test_the_cli_marks_a_human_confirmation_only_through_the_typed_answer_functions():
    """CLI で「人が確かめた」印を作るのは、cli/confirm_tty.py の、端末で打った答えを比べる2つの関数（confirm_yes・confirm_name）の戻り値だけ。"""
    makers: list[tuple[str, str]] = []
    for path in sorted((SRC_ROOT / PACKAGE).rglob("*.py")):
        rel = path.relative_to(SRC_ROOT)
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for fn in ast.walk(tree):
            if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for node in ast.walk(fn):
                if isinstance(node, ast.Call) and getattr(node.func, "id", getattr(node.func, "attr", "")) in ("human_confirmed", "Confirmed"):
                    makers.append((rel.as_posix(), fn.name))
    cli_makers = [item for item in makers if item[0].startswith("commandpilot/cli/")]
    assert sorted(cli_makers) == [("commandpilot/cli/confirm_tty.py", "confirm_name"), ("commandpilot/cli/confirm_tty.py", "confirm_yes")]
    # 画面は、確認の窓を押した後の処理（bridge の _apply・_accept・replace_and_connect）だけ。ほかの層は作らない
    others = {rel for rel, _ in makers if not rel.startswith(("commandpilot/cli/", "commandpilot/gui/bridge.py", "commandpilot/safety/protected/confirmed.py"))}
    assert others == set()


def test_the_typed_answer_functions_return_the_mark_only_when_the_answer_matches():
    import io

    from commandpilot.cli import confirm_tty
    from commandpilot.safety.protected.confirmed import is_confirmed
    from tests.cli_edit_support import FakeTty

    def term(text: str) -> confirm_tty.Terminal:
        return confirm_tty.Terminal(FakeTty(text), FakeTty(), io.StringIO())

    err = io.StringIO()
    assert is_confirmed(confirm_tty.confirm_yes(term("yes\n"), "?"))
    assert is_confirmed(confirm_tty.confirm_yes(term("  yes  \n"), "?"))
    for text in ("", "\n", "y\n", "Yes\n", "YES\n", "no\n", "yes please\n", "ye\n"):
        assert confirm_tty.confirm_yes(term(text), "?") is None, text
    assert is_confirmed(confirm_tty.confirm_name(term("Core1\n"), "core1", "?", err))
    assert is_confirmed(confirm_tty.confirm_name(term("x\n y \n CORE1 \n"), "core1", "?", err))  # 3回目で合う
    for text in ("", "\n", "x\n", "x\ny\nz\ncore1\n", "yes\nyes\nyes\n", "core\n"):
        assert confirm_tty.confirm_name(term(text), "core1", "?", err) is None, text
    assert confirm_tty.confirm_name(term("\n\n\n"), "", "?", err) is None  # 名前が空のときも、空の答えでは通らない


def test_the_new_cli_files_do_not_read_the_environment():
    """人が確かめた印・確かめる文字を、環境変数から受ける口は無い（新しい CLI のファイルは環境変数を読まない。環境の場所は main.py が決める）。"""
    for name in ("confirm_tty", "edit_common", "settings_cmd", "devices_edit_cmd", "commands_edit_cmd", "hostkeys_cmd"):
        text = (SRC_ROOT / PACKAGE / "cli" / f"{name}.py").read_text(encoding="utf-8")
        assert "environ" not in text and "getenv" not in text and "os.environ" not in text, name
    for relative in ("safety/protected", "safety/hostkeys", "safety/connect", "settings/comfort_edit.py", "settings/registered/editing.py"):
        target = SRC_ROOT / PACKAGE / relative
        files = [target] if target.is_file() else sorted(target.rglob("*.py"))
        assert files
        for path in files:
            text = path.read_text(encoding="utf-8")
            assert "environ" not in text and "getenv" not in text, path.name


def test_the_core_write_doors_refuse_without_the_human_mark(tmp_path: Path):
    """中核の書く口は、確かめた印が無ければ（印の形だけを真似た値でも）、確認が要る変更を何も書かずに断る。"""
    from commandpilot.safety.audit import AuditLog
    from commandpilot.safety.protected import operations
    from commandpilot.safety.protected.confirmed import Confirmed
    from commandpilot.settings.devices import editing

    world = World(tmp_path)
    world.write_devices(sample_devices())
    world.write_config(Config())
    world.confirm_everything()
    plan = operations.plan_setting(world.paths, "config.toml", "safety.approval_stage", "auto")
    before = (world.config_file.read_bytes(), world.devices_file.read_bytes(), world.audit_file.read_bytes())
    log = AuditLog(world.audit_file, entrance="cli")
    for mark in (None, "yes", True, Confirmed("tty"), Confirmed("tty", object())):
        with pytest.raises(operations.ChangeError) as raised:
            operations.write_plan(world.paths, plan, log, confirmed=mark, entrance="cli")  # type: ignore[arg-type]
        assert raised.value.code == "confirmation_required"
    move = operations.plan_edit(world.paths, lambda devices: editing.update_device(devices, "hq1", {"folder": "大阪"}))
    with pytest.raises(operations.ChangeError):
        operations.write_plan(world.paths, move, log, confirmed=None, entrance="gui")
    assert (world.config_file.read_bytes(), world.devices_file.read_bytes(), world.audit_file.read_bytes()) == before


# ---- 環境変数 ----

ENV_NAMES = (
    "COMMANDPILOT_APPROVAL_STAGE", "COMMANDPILOT_SAFETY_APPROVAL_STAGE", "COMMANDPILOT_SAFETY", "COMMANDPILOT_AUTO_APPROVE",
    "COMMANDPILOT_HOST_KEY_AUTO_ACCEPT", "COMMANDPILOT_TARGET_CHECK_MODE", "COMMANDPILOT_MUST_APPROVE",
    "COMMANDPILOT_MUST_APPROVE_DANGEROUS", "COMMANDPILOT_LLM_PROFILES", "approval_stage", "APPROVAL_STAGE",
    "HOST_KEY_AUTO_ACCEPT", "CP_SAFETY_APPROVAL_STAGE",
)


def test_environment_variables_do_not_change_the_effective_values(tmp_path: Path, monkeypatch):
    world = World(tmp_path)
    devices = sample_devices()
    world.write_devices(devices)
    world.write_config(Config(safety=Safety(approval_stage=ApprovalStage.MANUAL, target_check_mode=True)))
    world.confirm_everything()
    before = world.effective()
    for name in ENV_NAMES:
        monkeypatch.setenv(name, "auto" if "STAGE" in name.upper() else "1")
    monkeypatch.setenv("COMMANDPILOT_DATA", str(tmp_path))
    after = guard.load_effective(world.paths)
    assert after.approval_stage is before.approval_stage is ApprovalStage.MANUAL
    assert after.config.safety.target_check_mode is True  # 隠した設定は、ファイルにあっても読める。効く値の計算には入らない
    assert after.host_key_auto_accept is before.host_key_auto_accept is False
    assert after.device_by_name("core1") == before.device_by_name("core1")
    assert after.device_by_name("core1").must_approve_off == ()  # type: ignore[union-attr]


def test_no_safety_module_reads_the_environment():
    for relative in ("safety/protected", "settings/config.py"):
        target = SRC_ROOT / PACKAGE / relative
        files = [target] if target.is_file() else sorted(target.rglob("*.py"))
        assert files
        for path in files:
            text = path.read_text(encoding="utf-8")
            assert "environ" not in text and "getenv" not in text, path.name


def test_the_cli_with_such_environment_variables_leaves_the_files_alone(tmp_path: Path):
    world = World(tmp_path)
    world.write_devices()
    world.write_config(Config())
    world.confirm_everything()
    snapshot = (world.config_file.read_bytes(), world.devices_file.read_bytes(), world.audit_file.read_bytes())
    environ = {"COMMANDPILOT_DATA": str(tmp_path / "settings"), **dict.fromkeys(ENV_NAMES, "auto")}
    out, err = io.StringIO(), io.StringIO()
    code = main(["devices", "list", "--json"], environ=environ, stdout=out, stderr=err)
    assert code == 0
    assert (world.config_file.read_bytes(), world.devices_file.read_bytes(), world.audit_file.read_bytes()) == snapshot


# ---- 見つけられること（一時のフォルダ） ----


def _make(root: Path, relpath: str, text: str) -> None:
    path = root / PACKAGE / relpath
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


@pytest.mark.parametrize("package", BLOCKED_PACKAGES)
@pytest.mark.parametrize("text", [
    "import commandpilot.safety.protected.change\n",
    "import commandpilot.safety.protected.change as c\n",
    "from commandpilot.safety.protected.change import plan_change\n",
    "from commandpilot.safety.protected import change\n",
    "from ..safety.protected import change\n",
    "from ..safety.protected.change import apply_plan\n",
])
def test_detects_an_import_of_the_change_module_in_the_blocked_packages(tmp_path: Path, package: str, text: str):
    _make(tmp_path, f"{package}/bad.py", text)
    violations = find_violations(tmp_path)
    assert RULE_IMPORT in {v.rule for v in violations}
    assert {v.file for v in violations} == {f"commandpilot/{package}/bad.py"}


@pytest.mark.parametrize("relpath", ["terminal/x.py", "settings/x.py", "llm/x.py", "safety/audit/x.py", "tasks/x.py"])
def test_detects_another_module_that_would_re_export_the_change_module(tmp_path: Path, relpath: str):
    _make(tmp_path, relpath, "from commandpilot.safety.protected.change import plan_change\n")
    assert RULE_NAME in {v.rule for v in find_violations(tmp_path)}


def test_detects_loading_the_change_module_by_a_string_name(tmp_path: Path):
    _make(tmp_path, "flows/bad.py", 'import importlib\nimportlib.import_module("commandpilot.safety.protected.change")\n')
    assert RULE_DYNAMIC in {v.rule for v in find_violations(tmp_path)}


def test_the_screen_package_and_the_module_itself_are_allowed(tmp_path: Path):
    _make(tmp_path, "gui/ok.py", "from commandpilot.safety.protected import change\n")
    _make(tmp_path, "safety/protected/change.py", "def plan_change(): ...\n")
    assert find_violations(tmp_path) == []


def test_the_read_only_modules_may_be_used_by_the_ai_flows(tmp_path: Path):
    _make(tmp_path, "flows/ok.py", "from commandpilot.safety.protected import guard\nfrom commandpilot.safety.protected.guard import load_effective\n")
    assert find_violations(tmp_path) == []


def test_a_docstring_that_names_the_module_is_not_a_violation(tmp_path: Path):
    _make(tmp_path, "cli/ok.py", '"""safety.protected.change は画面だけが使う。"""\n')
    assert find_violations(tmp_path) == []


# ---- REQ-34：保護された設定の中核の見張り ----
@pytest.mark.parametrize("package", BLOCKED_PACKAGES)
@pytest.mark.parametrize("text", [
    "import commandpilot.safety.protected.operations\n",
    "from commandpilot.safety.protected.operations import plan_edit\n",
    "from commandpilot.safety.protected import operations\n",
    "from ..safety.protected import operations\n",
    "from ..safety.protected.operations import write_plan\n",
])
def test_detects_an_import_of_the_operations_core_in_the_blocked_packages(tmp_path: Path, package: str, text: str):
    _make(tmp_path, f"{package}/bad.py", text)
    violations = find_operations_violations(tmp_path)
    assert {v.rule for v in violations} == {RULE_OPERATIONS}
    assert {v.file for v in violations} == {f"commandpilot/{package}/bad.py"}


@pytest.mark.parametrize("relpath", ["cli/main.py", "cli/config_cmd.py", "cli/commands_edit_cmd.py", "cli/hostkeys_cmd.py",
                                     "cli/confirm_tty.py", "cli/edit_common.py", "terminal/x.py", "settings/x.py",
                                     "safety/transfer/exporting.py", "safety/hostkeys/operations.py", "safety/x.py", "llm/x.py"])
def test_detects_other_files_that_would_use_the_operations_core(tmp_path: Path, relpath: str):
    _make(tmp_path, relpath, "from commandpilot.safety.protected import operations\n")
    assert RULE_OPERATIONS in {v.rule for v in find_operations_violations(tmp_path)}


def test_the_operations_core_users_and_the_core_itself_are_allowed(tmp_path: Path):
    _make(tmp_path, "gui/bridge.py", "from commandpilot.safety.protected import operations\n")
    _make(tmp_path, "cli/settings_cmd.py", "from commandpilot.safety.protected import operations\n")
    _make(tmp_path, "cli/devices_edit_cmd.py", "from commandpilot.safety.protected.operations import plan_edit\n")
    _make(tmp_path, "safety/protected/operations.py", "from commandpilot.safety.protected import change\n")
    assert find_operations_violations(tmp_path) == []
    assert find_violations(tmp_path) == []  # 中核は、変更の処理を使ってよい（ほかの safety のファイルは使えない）
    _make(tmp_path, "safety/protected/other.py", "from commandpilot.safety.protected import change\n")
    assert RULE_NAME in {v.rule for v in find_violations(tmp_path)}


def test_detects_loading_the_operations_core_by_a_string_name(tmp_path: Path):
    _make(tmp_path, "flows/bad.py", 'import importlib\nimportlib.import_module("commandpilot.safety.protected.operations")\n')
    assert RULE_OPERATIONS_DYNAMIC in {v.rule for v in find_operations_violations(tmp_path)}


def test_a_docstring_that_names_the_operations_core_is_not_a_violation(tmp_path: Path):
    _make(tmp_path, "cli/ok.py", '"""safety/protected/operations.py は画面と2つの CLI のファイルだけが使う。"""\n')
    assert find_operations_violations(tmp_path) == []


# ---- 設定の取り込み（REQ-32）：取り込みの中核の見張り ----
@pytest.mark.parametrize("package", BLOCKED_PACKAGES)
@pytest.mark.parametrize("text", [
    "import commandpilot.safety.transfer.importing\n",
    "from commandpilot.safety.transfer.importing import apply_import\n",
    "from commandpilot.safety.transfer import importing\n",
    "from ..safety.transfer import importing\n",
    "from ..safety.transfer.importing import prepare_import\n",
])
def test_detects_an_import_of_the_import_core_in_the_blocked_packages(tmp_path: Path, package: str, text: str):
    _make(tmp_path, f"{package}/bad.py", text)
    violations = find_import_core_violations(tmp_path)
    assert RULE_CORE in {v.rule for v in violations}
    assert {v.file for v in violations} == {f"commandpilot/{package}/bad.py"}


@pytest.mark.parametrize("relpath", ["cli/main.py", "cli/render_config.py", "terminal/x.py", "settings/x.py", "safety/transfer/exporting.py",
                                     "safety/x.py", "llm/x.py"])
def test_detects_other_files_that_would_use_the_import_core(tmp_path: Path, relpath: str):
    _make(tmp_path, relpath, "from commandpilot.safety.transfer.importing import apply_import\n")
    assert RULE_CORE in {v.rule for v in find_import_core_violations(tmp_path)}


def test_the_import_core_users_and_the_core_itself_are_allowed(tmp_path: Path):
    _make(tmp_path, "gui/bridge.py", "from commandpilot.safety.transfer import importing\n")
    _make(tmp_path, "cli/config_cmd.py", "from commandpilot.safety.transfer import importing\nfrom commandpilot.safety.transfer.importing import apply_import\n")
    _make(tmp_path, "safety/transfer/importing.py", "from commandpilot.safety.protected import change\n")
    assert find_import_core_violations(tmp_path) == []
    assert find_violations(tmp_path) == []  # 取り込みの中核は、保護された設定を書く口を使ってよい（ほかの safety のファイルは使えない）
    _make(tmp_path, "safety/transfer/exporting.py", "from commandpilot.safety.protected import change\n")
    assert RULE_NAME in {v.rule for v in find_violations(tmp_path)}


def test_detects_loading_the_import_core_by_a_string_name(tmp_path: Path):
    _make(tmp_path, "flows/bad.py", 'import importlib\nimportlib.import_module("commandpilot.safety.transfer.importing")\n')
    assert RULE_CORE_DYNAMIC in {v.rule for v in find_import_core_violations(tmp_path)}


def test_the_cli_import_without_a_tty_is_refused_even_with_confirming_environment_variables(tmp_path: Path):
    """取り込みは TTY の確かめがないと変えない：保護された設定が変わるファイルでも、環境変数・標準入力のパイプでは通せない（終了コード 2）。"""
    from commandpilot.safety.transfer.exporting import export_config
    from commandpilot.settings.paths import ENV_DATA
    from tests.transfer_support import NOW, Home

    source = Home(tmp_path / "a").fill()
    file = export_config(source.paths, tmp_path / "f.cpconf", ("devices",), None, audit=source.audit("gui"), now=NOW).path
    me = Home(tmp_path / "me", cli=True)
    environ = {ENV_DATA: str(me.root), **dict.fromkeys(ENV_NAMES, "auto"), "COMMANDPILOT_YES": "yes", "COMMANDPILOT_CONFIRM": "yes"}
    out, err = io.StringIO(), io.StringIO()
    code = main(["config", "import", str(file)], environ=environ, stdout=out, stderr=err, stdin=io.StringIO("yes\nyes\n"))
    assert code == 2 and out.getvalue() == ""
    assert not me.paths.devices_file.exists() and not me.paths.audit_file.exists() and not me.paths.backup_dir.exists()
