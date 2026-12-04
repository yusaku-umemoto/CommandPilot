"""ホスト鍵を受け入れる口を、AI・CLI の引数・依頼のファイルから呼べないことの確かめ（REQ-17・REQ-34。ADR-0013 決定1・ADR-0006・ADR-0015）。

受け入れる口（`commandpilot.terminal.host_key_accept`）は、人の操作から呼ぶためのもの。REQ-34 で、CLI も「人が TTY で確かめたあと」だけ呼べるようにしたが、
呼ぶ道は1本にした：ホスト鍵の中核（`commandpilot.safety.hostkeys.operations`。人が確かめた印が要る）を通す。次を見張る。

- `cli`・`flows`・`parts`・`tools`・`pilot_call` の下で、受け入れる口のモジュールを import したら失敗（相対の import・`from … import` も見る）
- 受け入れる口のモジュールを import してよいのは、ホスト鍵の中核と、取り込みの中核（safety/transfer/importing.py）だけ（画面もホスト鍵の中核を通す）。
  `terminal`・`settings`・`safety` などが受け入れる口を出していると、そこを経由して遠回りに呼べてしまうため。名前（`accept_host_key`）を取り込むのも同じ
- ホスト鍵の中核を import してよいのは、画面（`gui/`）と cli/hostkeys_cmd.py だけ。ほかの CLI のファイル・flows・parts・tools・pilot_call は import しない
- 文字列でモジュールの名前を組み立てて読み込む（`importlib.import_module("…host_key_accept")`）のも見つける
- 実際のパッケージが、受け入れる口の名前を出していない
- CLI の hostkeys の受け入れ・受け入れ直し・消すに、指紋・名前・yes を渡す引数が無く、TTY でなければ、つながず・書かずに終了コード 2 になる
- 見つけられることを、一時のフォルダで確かめる

`tests/test_import_rules.py`（依存の向きの検査）は触らない。
"""

from __future__ import annotations

import ast
import importlib
import re
from dataclasses import dataclass
from pathlib import Path

import pytest

from tests.test_import_rules import PACKAGE, SRC_ROOT, _imported_modules, _is_or_under

ACCEPT_MODULE = f"{PACKAGE}.terminal.host_key_accept"
ACCEPT_FILE = ("commandpilot", "terminal", "host_key_accept.py")
ACCEPT_NAME = "accept_host_key"
REPLACE_NAME = "replace_host_key"  # REQ-25：受け入れ直す口。受け入れの口と同じ縛り
IMPORT_NAME = "add_imported_host_keys"  # REQ-32：取り込みで手元に無い記録だけを足す口。違う鍵は書き換えない。受け入れの口と同じ縛り
REMOVE_NAME = "remove_host_key"  # REQ-34：記録を消す口（人が機器の名前を打って確かめたあと）。受け入れの口と同じ縛り
DOOR_NAMES = (ACCEPT_NAME, REPLACE_NAME, REMOVE_NAME, IMPORT_NAME)
# 取り込みの中核（safety/transfer/importing.py）と、ホスト鍵の中核（safety/hostkeys/operations.py。REQ-34）だけが、受け入れる口のモジュールを使ってよい。
# 取り込みの中核を呼べるのは画面と cli/config_cmd.py だけ（tests/test_protected_rules.py が縛る）。ホスト鍵の中核を呼べるのは画面と cli/hostkeys_cmd.py だけ（下で縛る）
IMPORT_CORE_FILE = ("commandpilot", "safety", "transfer", "importing.py")
HOSTKEYS_CORE_FILE = ("commandpilot", "safety", "hostkeys", "operations.py")
HOSTKEYS_CORE_MODULE = f"{PACKAGE}.safety.hostkeys.operations"
HOSTKEYS_CORE_USERS = (("commandpilot", "cli", "hostkeys_cmd.py"),)
HOSTKEYS_CORE_WORD = re.compile(r"hostkeys[./]operations")
# モジュールの名前（host_key_accept）。監査ログの kind の名前 host_key_accepted（REQ-24）は別の名前なので数えない
ACCEPT_MODULE_WORD = re.compile(r"host_key_accept(?!ed)")
AI_AND_CLI_PACKAGES = ("cli", "flows", "parts", "tools", "pilot_call")
SCREEN_PACKAGE = "gui"  # 人の操作の確認の画面（REQ-19・20）。ここだけは、この口を使ってよい

RULE_AI_CLI = "cli・flows・parts・tools・pilot_call は、ホスト鍵を受け入れる口を import しない"
RULE_OUTSIDE_SCREEN = "ホスト鍵の中核と取り込みの中核以外は、ホスト鍵を受け入れる口を import しない（遠回りに呼べてしまう）"
RULE_NAME = "ホスト鍵の中核と取り込みの中核以外は、ホスト鍵を受け入れる口の関数の名前を取り込まない"
RULE_DYNAMIC = "ホスト鍵を受け入れる口を、文字列の名前で読み込まない"
RULE_CORE = "ホスト鍵の中核を import してよいのは、画面（gui）と cli/hostkeys_cmd.py だけ"
RULE_CORE_DYNAMIC = "ホスト鍵の中核を、文字列の名前で読み込まない"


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
        if parts == ACCEPT_FILE:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        in_screen = parts in (IMPORT_CORE_FILE, HOSTKEYS_CORE_FILE)  # 画面もホスト鍵の中核を通す（受け入れる口を直接 import しない。REQ-34）
        in_ai_cli = len(parts) > 2 and parts[1] in AI_AND_CLI_PACKAGES
        for line, module in _imported_modules(tree, list(parts[:-1])):
            if not _is_or_under(module, ACCEPT_MODULE):
                continue
            if in_ai_cli:
                found.add(Violation(RULE_AI_CLI, rel.as_posix(), line))
            if not in_screen:
                found.add(Violation(RULE_OUTSIDE_SCREEN, rel.as_posix(), line))
        if in_screen:
            continue
        docstrings = _docstring_nodes(tree)
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and any(alias.name in DOOR_NAMES for alias in node.names):
                found.add(Violation(RULE_NAME, rel.as_posix(), node.lineno))
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docstrings:
                if ACCEPT_MODULE_WORD.search(node.value):
                    found.add(Violation(RULE_DYNAMIC, rel.as_posix(), node.lineno))
    return sorted(found, key=lambda v: (v.file, v.line, v.rule))


def find_core_violations(src_root: Path) -> list[Violation]:
    """ホスト鍵の中核（safety/hostkeys/operations.py）を import してよいのは、画面（gui）と cli/hostkeys_cmd.py だけ。
    flows・parts・tools・pilot_call・ほかの cli のファイル・ほかの層は import しない。文字列の名前での読み込みも見つける。"""
    found: set[Violation] = set()
    for path in sorted((src_root / PACKAGE).rglob("*.py")):
        rel = path.relative_to(src_root)
        parts = rel.parts
        if parts == HOSTKEYS_CORE_FILE:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        allowed = parts[:2] == (PACKAGE, SCREEN_PACKAGE) or parts in HOSTKEYS_CORE_USERS
        for line, module in _imported_modules(tree, list(parts[:-1])):
            if _is_or_under(module, HOSTKEYS_CORE_MODULE) and not allowed:
                found.add(Violation(RULE_CORE, rel.as_posix(), line))
        if allowed:
            continue
        docstrings = _docstring_nodes(tree)
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docstrings:
                if HOSTKEYS_CORE_WORD.search(node.value):
                    found.add(Violation(RULE_CORE_DYNAMIC, rel.as_posix(), node.lineno))
    return sorted(found, key=lambda v: (v.file, v.line, v.rule))


def test_current_source_does_not_reach_the_accept_module_from_ai_or_cli():
    assert find_violations(SRC_ROOT) == []
    assert find_core_violations(SRC_ROOT) == []


def test_the_accept_module_exists_and_has_the_four_doors():
    path = SRC_ROOT.joinpath(*ACCEPT_FILE)
    tree = ast.parse(path.read_text(encoding="utf-8"))
    public = [n.name for n in tree.body if isinstance(n, ast.FunctionDef) and not n.name.startswith("_")]
    # 公開の口は、受け入れ（初めての鍵）・差し替え（違う鍵を人が確かめたあと。REQ-25）・記録を消す（人が機器の名前を打ったあと。REQ-34）・
    # 取り込みで手元に無い記録を足す（REQ-32）の4つだけ。違う鍵を書き換える取り込みの口は無い
    assert public == [ACCEPT_NAME, REPLACE_NAME, REMOVE_NAME, IMPORT_NAME]


def test_no_other_module_writes_known_hosts_json():
    """known_hosts.json に書くのは受け入れる口だけ（ほかの src のファイルは、記録のファイルの名前で書き込みをしない）。"""
    writers: list[str] = []
    for path in sorted((SRC_ROOT / PACKAGE).rglob("*.py")):
        rel = path.relative_to(SRC_ROOT)
        if rel.parts == ACCEPT_FILE:
            continue
        text = path.read_text(encoding="utf-8")
        if "os.replace" in text and "known_hosts" in text:
            writers.append(rel.as_posix())
    assert writers == []


@pytest.mark.parametrize("name", [
    "commandpilot.terminal",
    "commandpilot.terminal.link",
    "commandpilot.terminal.session",
    "commandpilot.terminal.ssh_open",
    "commandpilot.terminal.ssh_errors",
    "commandpilot.terminal.known_hosts",
    "commandpilot.settings.paths",
    "commandpilot.safety.audit",
    "commandpilot.safety.audit.audit",
    "commandpilot.safety.audit.kinds",
    "commandpilot.settings.devices.jumps",
    "commandpilot.cli.main",
    "commandpilot.cli.hostkeys_cmd",
    "commandpilot.safety.hostkeys",
    "commandpilot.safety.connect",
    "commandpilot.safety.connect.device_target",
])
def test_no_package_or_module_exports_the_accept_door(name: str):
    module = importlib.import_module(name)
    for door in DOOR_NAMES:
        assert not hasattr(module, door), (name, door)
        assert door not in getattr(module, "__all__", ())


def test_only_the_hostkeys_core_and_the_import_core_use_the_accept_module():
    users = []
    for path in sorted((SRC_ROOT / PACKAGE).rglob("*.py")):
        rel = path.relative_to(SRC_ROOT)
        if rel.parts == ACCEPT_FILE:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        if any(_is_or_under(module, ACCEPT_MODULE) for _, module in _imported_modules(tree, list(rel.parts[:-1]))):
            users.append(rel.as_posix())
    assert users == ["commandpilot/safety/hostkeys/operations.py", "commandpilot/safety/transfer/importing.py"]


def test_only_the_screen_and_the_hostkeys_command_use_the_hostkeys_core():
    users = []
    for path in sorted((SRC_ROOT / PACKAGE).rglob("*.py")):
        rel = path.relative_to(SRC_ROOT)
        if rel.parts == HOSTKEYS_CORE_FILE:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        if any(_is_or_under(module, HOSTKEYS_CORE_MODULE) for _, module in _imported_modules(tree, list(rel.parts[:-1]))):
            users.append(rel.as_posix())
    assert users == ["commandpilot/cli/hostkeys_cmd.py", "commandpilot/gui/bridge.py"]


def test_the_hostkeys_core_writes_only_with_the_human_mark():
    """ホスト鍵の中核の、記録を書く・消す口（受け入れ・差し替え・消す）は、人が確かめた印を受ける。印を作る口は、この中核の中で呼ばない。"""
    text = SRC_ROOT.joinpath(*HOSTKEYS_CORE_FILE).read_text(encoding="utf-8")
    tree = ast.parse(text)
    functions = {n.name: n for n in tree.body if isinstance(n, ast.FunctionDef)}
    for name in ("accept", "replace", "remove"):
        args = functions[name].args
        assert "confirmed" in [a.arg for a in args.kwonlyargs], name
    # 印を作るのは画面と cli/confirm_tty.py だけ（この中核は、作る口を呼ばない）
    calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call) and getattr(n.func, "id", getattr(n.func, "attr", "")) == "human_confirmed"]
    assert calls == []
    # 人の確かめの要らない書く口は、自動許可（人が前もって決めた設定。違う鍵の差し替えだけ）だけ
    writers = [n for n, f in functions.items() if not n.startswith("_") and n not in ("list_records", "probe")]
    assert [n for n in writers if "confirmed" not in [a.arg for a in functions[n].args.kwonlyargs]] == ["auto_accept_changed"]


@pytest.mark.parametrize("package", AI_AND_CLI_PACKAGES)
@pytest.mark.parametrize("text", [
    "import commandpilot.safety.hostkeys.operations\n",
    "from commandpilot.safety.hostkeys import operations\n",
    "from commandpilot.safety.hostkeys.operations import accept\n",
    "from ..safety.hostkeys import operations\n",
    "from ..safety.hostkeys.operations import remove\n",
])
def test_detects_an_import_of_the_hostkeys_core_in_the_ai_and_cli_packages(tmp_path: Path, package: str, text: str):
    _make(tmp_path, f"{package}/bad.py", text)
    violations = find_core_violations(tmp_path)
    assert RULE_CORE in {v.rule for v in violations}
    assert {v.file for v in violations} == {f"commandpilot/{package}/bad.py"}


@pytest.mark.parametrize("relpath", ["cli/main.py", "cli/settings_cmd.py", "cli/devices_edit_cmd.py", "cli/config_cmd.py", "cli/confirm_tty.py",
                                     "terminal/x.py", "settings/x.py", "safety/transfer/importing.py", "safety/x.py", "llm/x.py"])
def test_detects_other_files_that_would_use_the_hostkeys_core(tmp_path: Path, relpath: str):
    _make(tmp_path, relpath, "from commandpilot.safety.hostkeys import operations\n")
    assert RULE_CORE in {v.rule for v in find_core_violations(tmp_path)}


def test_the_hostkeys_core_users_and_the_core_itself_are_allowed(tmp_path: Path):
    _make(tmp_path, "gui/bridge.py", "from commandpilot.safety.hostkeys import operations\n")
    _make(tmp_path, "cli/hostkeys_cmd.py", "from commandpilot.safety.hostkeys import operations\n")
    _make(tmp_path, "safety/hostkeys/operations.py", "from commandpilot.terminal.host_key_accept import accept_host_key\n")
    assert find_core_violations(tmp_path) == []
    assert find_violations(tmp_path) == []  # ホスト鍵の中核は、受け入れる口を使ってよい（ほかの safety のファイルは使えない）


def test_detects_loading_the_hostkeys_core_by_a_string_name(tmp_path: Path):
    _make(tmp_path, "flows/bad.py", 'import importlib\nimportlib.import_module("commandpilot.safety.hostkeys.operations")\n')
    assert RULE_CORE_DYNAMIC in {v.rule for v in find_core_violations(tmp_path)}


def test_a_docstring_that_names_the_hostkeys_core_is_not_a_violation(tmp_path: Path):
    _make(tmp_path, "cli/ok.py", '"""safety/hostkeys/operations.py は画面と hostkeys_cmd.py だけが使う。"""\n')
    assert find_core_violations(tmp_path) == []


def test_the_import_core_and_the_hostkeys_core_are_allowed_but_other_safety_modules_are_not(tmp_path: Path):
    _make(tmp_path, "safety/transfer/importing.py", "from commandpilot.terminal.host_key_accept import add_imported_host_keys\n")
    _make(tmp_path, "safety/hostkeys/operations.py", "from commandpilot.terminal.host_key_accept import accept_host_key, remove_host_key\n")
    assert find_violations(tmp_path) == []
    _make(tmp_path, "safety/transfer/exporting.py", "from commandpilot.terminal.host_key_accept import add_imported_host_keys\n")
    rules = {v.rule for v in find_violations(tmp_path)}
    assert RULE_OUTSIDE_SCREEN in rules and RULE_NAME in rules


def test_the_import_door_name_is_found_in_the_ai_and_cli_packages(tmp_path: Path):
    _make(tmp_path, "cli/bad.py", "from commandpilot.terminal.host_key_accept import add_imported_host_keys\n")
    assert RULE_AI_CLI in {v.rule for v in find_violations(tmp_path)}
    _make(tmp_path, "tools/bad.py", "from commandpilot.terminal import add_imported_host_keys\n")
    assert RULE_NAME in {v.rule for v in find_violations(tmp_path)}


def _all_names(parser) -> set[str]:
    import argparse

    names: set[str] = set()
    for action in parser._actions:
        names.update(action.option_strings)
        if isinstance(action, argparse._SubParsersAction):
            for name, sub in action.choices.items():
                names.add(name)
                names |= _all_names(sub)
    return names


def _hostkeys_parser(parser):
    import argparse

    top = next(a for a in parser._actions if isinstance(a, argparse._SubParsersAction))
    return top.choices["hostkeys"]


def _other_parsers_names(parser) -> set[str]:
    """hostkeys 以外のコマンドの、命令・引数の名前。"""
    import argparse

    names: set[str] = set()
    top = next(a for a in parser._actions if isinstance(a, argparse._SubParsersAction))
    for name, sub in top.choices.items():
        if name != "hostkeys":
            names.add(name)
            names |= _all_names(sub)
    return names


def test_the_host_key_words_appear_only_in_the_hostkeys_command():
    """REQ-34（旧「CLI に受け入れの命令が無い」を置き換えた）：受け入れ・差し替えを思わせる名前は、hostkeys のコマンドの中だけ。ほかのコマンドには無い。"""
    from commandpilot.cli.main import _build_parser

    # フォルダの設定の「ホスト鍵の自動許可」（devices folder-settings。保護された設定なので TTY が要る）だけは、設定の名前としてこの言葉を持つ
    settings_names = {"--host-key-auto-accept"}
    names = {name.lower() for name in _other_parsers_names(_build_parser())} - settings_names
    assert names  # コマンドと引数を実際に読めている
    for name in names:
        for word in ("accept", "known", "host-key", "hostkey", "fingerprint", "trust", "replace"):
            assert word not in name, name


def test_the_hostkeys_commands_have_no_argument_that_carries_a_fingerprint_a_name_or_a_yes():
    """hostkeys の受け入れ・受け入れ直し・消すに渡せるのは、機器（かホスト:ポート）だけ。指紋・機器の名前の確かめ・yes を渡す引数は無い。"""
    import argparse

    from commandpilot.cli.main import _build_parser

    hostkeys = _hostkeys_parser(_build_parser())
    sub = next(a for a in hostkeys._actions if isinstance(a, argparse._SubParsersAction))
    assert set(sub.choices) == {"list", "accept", "replace", "remove"}
    for name in ("accept", "replace", "remove"):
        options = [opt for a in sub.choices[name]._actions for opt in (*a.option_strings, a.dest) if opt not in ("help", "-h", "--help")]
        assert len(options) == 1, (name, options)  # 機器（か ref）の1つだけ
        for word in ("yes", "force", "confirm", "token", "fingerprint", "passcode", "typed", "answer", "password"):
            assert word not in options[0].lower()


def test_without_a_tty_the_hostkeys_commands_refuse_before_connecting_and_write_nothing(tmp_path: Path):
    """TTY でなければ、つながず・書かずに終了コード 2（環境変数・標準入力のパイプに yes・機器の名前を置いても同じ）。"""
    import io

    from commandpilot.cli.main import main
    from commandpilot.settings.devices.model import Device, DeviceList, Folder
    from commandpilot.settings.devices.store import save_devices
    from commandpilot.settings.paths import ENV_DATA
    from tests.terminal.fake_ssh_hosts import FakeSshHost

    server = FakeSshHost()
    try:
        save_devices(tmp_path / "devices.json", DeviceList(roots=[Folder("検証")], devices=[
            Device("solo", "127.0.0.1", "ssh", server.port, "testuser", "utf-8", None, ("検証",))]))
        for argv in (["hostkeys", "accept", "solo"], ["hostkeys", "replace", "solo"], ["hostkeys", "remove", "solo"],
                     ["hostkeys", "remove", f"127.0.0.1:{server.port}"]):
            out, err = io.StringIO(), io.StringIO()
            code = main(argv, environ={ENV_DATA: str(tmp_path), "COMMANDPILOT_YES": "yes", "COMMANDPILOT_CONFIRM": "yes"},
                        stdout=out, stderr=err, stdin=io.StringIO("yes\nsolo\nsolo\nsolo\n"))
            assert code == 2 and out.getvalue() == "", argv
        assert server.connections == 0
        assert not (tmp_path / "data" / "known_hosts.json").exists() and not (tmp_path / "data" / "audit").exists()
    finally:
        server.close()


# ---- 見つけられること（一時のフォルダ） ----


def _make(root: Path, relpath: str, text: str) -> None:
    path = root / PACKAGE / relpath
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


@pytest.mark.parametrize("package", AI_AND_CLI_PACKAGES)
@pytest.mark.parametrize("text", [
    "import commandpilot.terminal.host_key_accept\n",
    "import commandpilot.terminal.host_key_accept as a\n",
    "from commandpilot.terminal.host_key_accept import accept_host_key\n",
    "from commandpilot.terminal import host_key_accept\n",
    "from commandpilot.terminal import host_key_accept as a\n",
    "from ..terminal import host_key_accept\n",
    "from ..terminal.host_key_accept import accept_host_key\n",
    "from .. import terminal\nfrom ..terminal import host_key_accept as h\n",
])
def test_detects_an_import_of_the_accept_module_in_ai_and_cli_packages(tmp_path: Path, package: str, text: str):
    _make(tmp_path, f"{package}/bad.py", text)
    violations = find_violations(tmp_path)
    assert RULE_AI_CLI in {v.rule for v in violations}
    assert {v.file for v in violations} == {f"commandpilot/{package}/bad.py"}


def test_detects_an_import_in_a_subfolder_of_the_ai_and_cli_packages(tmp_path: Path):
    _make(tmp_path, "parts/one/part.py", "from commandpilot.terminal.host_key_accept import accept_host_key\n")
    _make(tmp_path, "tools/logs/x.py", "from ...terminal import host_key_accept\n")
    assert {v.file for v in find_violations(tmp_path)} == {
        "commandpilot/parts/one/part.py", "commandpilot/tools/logs/x.py"}


@pytest.mark.parametrize("relpath", ["terminal/__init__.py", "terminal/link/__init__.py", "settings/paths.py",
                                     "safety/x.py", "llm/x.py", "tasks/x.py"])
def test_detects_another_module_that_would_re_export_it(tmp_path: Path, relpath: str):
    _make(tmp_path, relpath, "from commandpilot.terminal.host_key_accept import accept_host_key\n")
    rules = {v.rule for v in find_violations(tmp_path)}
    assert RULE_OUTSIDE_SCREEN in rules and RULE_NAME in rules


def test_detects_a_relative_re_export_in_the_terminal_package(tmp_path: Path):
    _make(tmp_path, "terminal/__init__.py", "from .host_key_accept import accept_host_key\n")
    assert RULE_OUTSIDE_SCREEN in {v.rule for v in find_violations(tmp_path)}


def test_detects_the_name_taken_from_a_re_export(tmp_path: Path):
    _make(tmp_path, "cli/bad.py", "from commandpilot.terminal import accept_host_key\n")
    assert RULE_NAME in {v.rule for v in find_violations(tmp_path)}


@pytest.mark.parametrize("text", [
    'import importlib\nimportlib.import_module("commandpilot.terminal.host_key_accept")\n',
    '__import__("commandpilot.terminal." + "host_key_accept")\nx = "host_key_accept"\n',
])
def test_detects_loading_by_a_string_name(tmp_path: Path, text: str):
    _make(tmp_path, "flows/bad.py", text)
    assert RULE_DYNAMIC in {v.rule for v in find_violations(tmp_path)}


def test_the_screen_package_must_go_through_the_hostkeys_core_and_the_module_itself_is_not_checked(tmp_path: Path):
    """REQ-34：画面も、受け入れる口を直接 import せず、ホスト鍵の中核を通す（人が確かめた印を要る道を1本にするため）。"""
    _make(tmp_path, "terminal/host_key_accept.py", "def accept_host_key(): ...\n")
    assert find_violations(tmp_path) == []
    _make(tmp_path, "gui/dialog.py", "from commandpilot.terminal.host_key_accept import accept_host_key\n")
    rules = {v.rule for v in find_violations(tmp_path)}
    assert RULE_OUTSIDE_SCREEN in rules and RULE_NAME in rules


@pytest.mark.parametrize("text", [
    'KIND = "host_key_accepted"\n',
    'KINDS = ("host_key_accepted", "host_key_auto_accepted")\n',
])
def test_the_audit_kind_name_is_not_the_module_name(tmp_path: Path, text: str):
    """監査ログの kind の名前（host_key_accepted）は、受け入れるモジュールの名前（host_key_accept）とは別。モジュールの名前そのものは今までどおり見つける。"""
    _make(tmp_path, "safety/audit/kinds.py", text)
    assert find_violations(tmp_path) == []


@pytest.mark.parametrize("text", [
    'x = "host_key_accept"\n',
    'x = "commandpilot.terminal.host_key_accept"\n',
    'x = "host_key_accept.py"\n',
    'x = "host_key_accept_more"\n',
])
def test_the_module_name_is_still_found_next_to_the_audit_kind_name(tmp_path: Path, text: str):
    _make(tmp_path, "safety/audit/kinds.py", text + 'KIND = "host_key_accepted"\n')
    assert RULE_DYNAMIC in {v.rule for v in find_violations(tmp_path)}


def test_a_docstring_that_names_the_module_is_not_a_violation(tmp_path: Path):
    _make(tmp_path, "terminal/ssh_open.py", '"""人が受け入れる口（host_key_accept.accept_host_key）を通してから開き直す。"""\n')
    assert find_violations(tmp_path) == []


def test_other_imports_are_not_violations(tmp_path: Path):
    _make(tmp_path, "cli/ok.py", "from commandpilot.terminal import known_hosts\nfrom commandpilot.terminal.ssh_errors import UnknownHostKey\n")
    assert find_violations(tmp_path) == []
