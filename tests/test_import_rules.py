"""依存の向き（ADR-0004 決定2・6）を、import 文を読んで確かめるテスト。

今の src は中身がほぼ無いので、規則のテストの枠として作る。
"""

from __future__ import annotations

import ast
import sys
from dataclasses import dataclass
from pathlib import Path

import pytest

SRC_ROOT = Path(__file__).resolve().parent.parent / "src"
PACKAGE = "commandpilot"

RULE_LAB = "src は lab を import しない"
RULE_PARTS = "parts は terminal・tasks・safety を import しない"
RULE_CLIENTS = "llm/clients を import してよいのは llm の関所だけ"
RULE_NET_LIBS = "paramiko・serial（pyserial）を import してよいのは terminal/link/ だけ"
RULE_PYTE = "pyte を import してよいのは terminal/screen/ だけ"
RULE_COMPLETION = "terminal/completion/ が import してよいのは、標準ライブラリと terminal.normalize・terminal.prompts・terminal.completion だけ"
RULE_CLASSIFY = "safety/classify/ が import してよいのは、標準ライブラリと yaml と commandpilot.safety.classify だけ"
RULE_GATE = "safety/gate/ は画面・CLI・流れ・LLM・部品・道具・シリーズの呼び出しを import しない"
RULE_SEND_AI = "AI の送信の口（send_ai）を呼んでよいのは、terminal と safety/gate だけ"
RULE_AI_TURN = "AI の番を始める口・終える口（begin_ai_turn・end_ai_turn）を呼んでよいのは、terminal と safety/gate だけ"
NET_LIBS = ("paramiko", "serial")
# 送信ゲート（REQ-37）が import してはいけない場所（ADR-0004：ゲートは入口・流れ・部品・道具より下の層。LLM は関所の向こう）
GATE_FORBIDDEN = tuple(
    f"{PACKAGE}.{name}" for name in ("gui", "cli", "flows", "llm", "parts", "tools", "pilot_call")
)
# コマンドの終わりの判定の部品（REQ-35）が読み込んでよい commandpilot の中（端末の送信・セッション・画面・LLM・流れ・伏せ字などは読み込まない）
COMPLETION_ALLOWED = (
    f"{PACKAGE}.terminal.normalize",
    f"{PACKAGE}.terminal.prompts",
    f"{PACKAGE}.terminal.completion",
)
STDLIB = set(sys.stdlib_module_names)


@dataclass(frozen=True)
class Violation:
    rule: str
    file: str
    line: int
    module: str


def _imported_modules(tree: ast.AST, package_parts: list[str]):
    """(行, 絶対の名前) を返す。``from X import a`` は X と X.a の両方（a がサブモジュールの場合）。"""
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield node.lineno, alias.name
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                keep = len(package_parts) - (node.level - 1)
                base = package_parts[: max(keep, 0)]
                module = ".".join([*base, *([node.module] if node.module else [])])
            else:
                module = node.module or ""
            if module:
                yield node.lineno, module
            for alias in node.names:
                yield node.lineno, f"{module}.{alias.name}" if module else alias.name


def _is_or_under(name: str, prefix: str) -> bool:
    return name == prefix or name.startswith(prefix + ".")


def _is_gateway_file(parts: tuple[str, ...]) -> bool:
    """llm の関所（llm/gateway.py・llm/gateway/）と clients の中。例外は無い（llm/check.py も関所経由。REQ-04）。"""
    if len(parts) < 3 or parts[:2] != (PACKAGE, "llm"):
        return False
    return parts[2] in ("clients", "gateway", "gateway.py")


def _completion_may_import(module: str) -> bool:
    """コマンドの終わりの判定の部品が読み込んでよい名前か：標準ライブラリか、決まった3つの commandpilot の中だけ。"""
    top = module.split(".")[0]
    if top == PACKAGE:
        return any(_is_or_under(module, allowed) for allowed in COMPLETION_ALLOWED)
    return top in STDLIB


def _classify_may_import(module: str) -> bool:
    """コマンドの分類の部品（REQ-36）が読み込んでよい名前か：標準ライブラリか、yaml か、自分自身（commandpilot.safety.classify）だけ。"""
    top = module.split(".")[0]
    if top == PACKAGE:
        return _is_or_under(module, f"{PACKAGE}.safety.classify")
    return top == "yaml" or top in STDLIB


def _send_ai_calls(tree: ast.AST):
    """``send_ai`` を呼んでいる行。``x.send_ai(...)``・``send_ai(...)``・``getattr(x, "send_ai")`` を見つける（定義は呼びではない）。"""
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if isinstance(func, ast.Attribute) and func.attr == "send_ai":
            yield node.lineno
        elif isinstance(func, ast.Name) and func.id == "send_ai":
            yield node.lineno
        elif isinstance(func, ast.Name) and func.id == "getattr" and len(node.args) >= 2:
            name = node.args[1]
            if isinstance(name, ast.Constant) and name.value == "send_ai":
                yield node.lineno


AI_TURN_NAMES = ("begin_ai_turn", "end_ai_turn")
RULE_LINK_SEND = "ゲートのつなぎの送る口（send_line・send_chars）を呼んでよいのは、safety/gate だけ"
RULE_LINK_TURN = "ゲートのつなぎの番の口（take_turn・give_back_turn）を呼んでよいのは、safety/gate と tools/run_step.py だけ"
LINK_SEND_NAMES = ("send_line", "send_chars")
LINK_TURN_NAMES = ("take_turn", "give_back_turn")


def _named_calls(tree: ast.AST, names: tuple[str, ...]):
    """``names`` の名前の関数・メソッドを呼んでいる行。``x.name()``・``name()``・``getattr(x, "name")`` を見つける（定義は呼びではない）。"""
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if isinstance(func, ast.Attribute) and func.attr in names:
            yield node.lineno
        elif isinstance(func, ast.Name) and func.id in names:
            yield node.lineno
        elif isinstance(func, ast.Name) and func.id == "getattr" and len(node.args) >= 2:
            name = node.args[1]
            if isinstance(name, ast.Constant) and name.value in names:
                yield node.lineno


def _ai_turn_calls(tree: ast.AST):
    """AI の番を始める口・終える口を呼んでいる行。"""
    yield from _named_calls(tree, AI_TURN_NAMES)


def find_violations(src_root: Path) -> list[Violation]:
    found: list[Violation] = []
    for path in sorted((src_root / PACKAGE).rglob("*.py")):
        rel = path.relative_to(src_root)
        parts = rel.parts
        package_parts = list(parts[:-1])
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        if parts[:2] != (PACKAGE, "terminal") and parts[:3] != (PACKAGE, "safety", "gate"):
            for line in _send_ai_calls(tree):
                found.append(Violation(RULE_SEND_AI, rel.as_posix(), line, "send_ai"))
            for line in _ai_turn_calls(tree):
                found.append(Violation(RULE_AI_TURN, rel.as_posix(), line, "ai_turn"))
        if parts[:3] != (PACKAGE, "safety", "gate"):
            for line in _named_calls(tree, LINK_SEND_NAMES):
                found.append(Violation(RULE_LINK_SEND, rel.as_posix(), line, "link_send"))
            if parts != (PACKAGE, "tools", "run_step.py"):
                for line in _named_calls(tree, LINK_TURN_NAMES):
                    found.append(Violation(RULE_LINK_TURN, rel.as_posix(), line, "link_turn"))
        for line, module in _imported_modules(tree, package_parts):

            def add(rule: str) -> None:
                found.append(Violation(rule, rel.as_posix(), line, module))

            if _is_or_under(module, "lab"):
                add(RULE_LAB)
            if parts[:2] == (PACKAGE, "parts") and any(
                _is_or_under(module, f"{PACKAGE}.{name}") for name in ("terminal", "tasks", "safety")
            ):
                add(RULE_PARTS)
            if _is_or_under(module, f"{PACKAGE}.llm.clients") and not _is_gateway_file(parts):
                add(RULE_CLIENTS)
            if parts[:3] != (PACKAGE, "terminal", "link") and any(_is_or_under(module, lib) for lib in NET_LIBS):
                add(RULE_NET_LIBS)
            if parts[:3] != (PACKAGE, "terminal", "screen") and _is_or_under(module, "pyte"):
                add(RULE_PYTE)
            if parts[:3] == (PACKAGE, "terminal", "completion") and not _completion_may_import(module):
                add(RULE_COMPLETION)
            if parts[:3] == (PACKAGE, "safety", "classify") and not _classify_may_import(module):
                add(RULE_CLASSIFY)
            if parts[:3] == (PACKAGE, "safety", "gate") and (
                any(_is_or_under(module, forbidden) for forbidden in GATE_FORBIDDEN) or _is_or_under(module, "lab")
            ):
                add(RULE_GATE)
    # from X import a, b は X も X.a も同じ行で拾うので、同じ行・同じ規則の違反は1つ（短い名前）にする
    unique: dict[tuple[str, int, str], Violation] = {}
    for v in sorted(found, key=lambda v: (len(v.module), v.module)):
        unique.setdefault((v.file, v.line, v.rule), v)
    return sorted(unique.values(), key=lambda v: (v.file, v.line, v.rule))


def test_current_source_has_no_violations():
    assert find_violations(SRC_ROOT) == []


def _make(root: Path, relpath: str, text: str) -> None:
    path = root / PACKAGE / relpath
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


@pytest.mark.parametrize(
    "text",
    ["import lab\n", "import lab.tools\n", "from lab import x\n", "from lab.tools import x\n"],
)
def test_detects_lab_import(tmp_path: Path, text: str):
    _make(tmp_path, "tools/bad.py", text)
    assert {v.rule for v in find_violations(tmp_path)} == {RULE_LAB}


@pytest.mark.parametrize("target", ["terminal", "tasks", "safety"])
@pytest.mark.parametrize(
    "template",
    [
        "import commandpilot.{t}\n",
        "from commandpilot.{t} import x\n",
        "from commandpilot.{t}.sub import x\n",
        "from commandpilot import {t}\n",
        "from .. import {t}\n",
        "from ..{t} import x\n",
    ],
)
def test_detects_parts_importing_forbidden(tmp_path: Path, target: str, template: str):
    _make(tmp_path, "parts/bad.py", template.format(t=target))
    violations = find_violations(tmp_path)
    assert {v.rule for v in violations} == {RULE_PARTS}
    assert violations[0].file == "commandpilot/parts/bad.py"


def test_parts_rule_applies_in_subfolders_only_to_parts(tmp_path: Path):
    _make(tmp_path, "parts/one/part.py", "from commandpilot.safety import gate\n")
    _make(tmp_path, "flows/ok.py", "from commandpilot.safety import gate\n")
    assert [v.file for v in find_violations(tmp_path)] == ["commandpilot/parts/one/part.py"]


def test_parts_may_use_llm_gateway(tmp_path: Path):
    _make(tmp_path, "parts/ok.py", "from commandpilot.llm import gateway\nfrom commandpilot.llm.gateway import ask\n")
    assert find_violations(tmp_path) == []


@pytest.mark.parametrize(
    "text",
    [
        "import commandpilot.llm.clients\n",
        "from commandpilot.llm.clients import x\n",
        "from commandpilot.llm import clients\n",
        "from commandpilot.llm.clients.anthropic import x\n",
    ],
)
@pytest.mark.parametrize("where", ["parts/bad.py", "flows/bad.py", "llm/other.py", "llm/__init__.py"])
def test_detects_clients_import_outside_gateway(tmp_path: Path, text: str, where: str):
    _make(tmp_path, where, text)
    assert RULE_CLIENTS in {v.rule for v in find_violations(tmp_path)}


@pytest.mark.parametrize("text", ["from . import clients\n", "from .clients import x\n"])
def test_detects_relative_clients_import_in_llm_root(tmp_path: Path, text: str):
    _make(tmp_path, "llm/other.py", text)
    assert {v.rule for v in find_violations(tmp_path)} == {RULE_CLIENTS}


@pytest.mark.parametrize(
    ("where", "text"),
    [
        ("llm/gateway/core.py", "from commandpilot.llm.clients import x\n"),
        ("llm/gateway/core.py", "from commandpilot.llm import clients\n"),
        ("llm/gateway/sub/deep.py", "import commandpilot.llm.clients.anthropic\n"),
        ("llm/gateway.py", "from commandpilot.llm.clients import x\n"),
        ("llm/clients/anthropic.py", "from commandpilot.llm.clients import base\n"),
        ("llm/clients/anthropic.py", "from . import base\n"),
        ("llm/gateway/core.py", "from ..clients import x\n"),
    ],
)
def test_allows_gateway_and_clients_themselves(tmp_path: Path, where: str, text: str):
    _make(tmp_path, where, text)
    assert find_violations(tmp_path) == []


# --- llm/check.py も関所の内側へ移した（REQ-04）。一時の例外は無い ---


@pytest.mark.parametrize(
    "text",
    [
        "from commandpilot.llm.clients import CliClient\n",
        "import commandpilot.llm.clients.cli_client\n",
        "from commandpilot.llm import clients\n",
        "from .clients import CliClient\n",
    ],
)
def test_llm_check_importing_the_clients_is_a_violation(tmp_path: Path, text: str):
    _make(tmp_path, "llm/check.py", text)
    assert {v.rule for v in find_violations(tmp_path)} == {RULE_CLIENTS}


@pytest.mark.parametrize("where", ["cli/check.py", "flows/check.py", "parts/check.py", "settings/check.py", "llm/check_other.py", "llm/sub/check.py", "llm/cli_env.py"])
def test_same_name_elsewhere_is_still_a_violation(tmp_path: Path, where: str):
    _make(tmp_path, where, "from commandpilot.llm.clients import CliClient\n")
    assert RULE_CLIENTS in {v.rule for v in find_violations(tmp_path)}


def test_in_real_source_only_the_gateway_and_the_clients_import_the_clients():
    """実際のソースで、接続の部品を import しているのは、関所（llm/gateway/）と接続自身（llm/clients/）だけ。"""
    users = set()
    for path in sorted((SRC_ROOT / PACKAGE).rglob("*.py")):
        rel = path.relative_to(SRC_ROOT)
        if rel.parts[:3] == (PACKAGE, "llm", "clients"):
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        package_parts = list(rel.parts[:-1])
        if any(_is_or_under(module, f"{PACKAGE}.llm.clients") for _, module in _imported_modules(tree, package_parts)):
            users.add(rel.as_posix())
    assert users, "関所が接続の部品を使っていない"
    assert all(user.startswith("commandpilot/llm/gateway/") for user in users), sorted(users)
    assert "commandpilot/llm/check.py" not in users


def test_violation_reports_file_and_line(tmp_path: Path):
    _make(tmp_path, "flows/bad.py", "import os\n\nimport lab\n")
    assert find_violations(tmp_path) == [Violation(RULE_LAB, "commandpilot/flows/bad.py", 3, "lab")]


# --- paramiko・serial（pyserial）を import してよいのは terminal/link/ だけ（REQ-11。ConvoyPilot の決まり。ADR-0004 決定2）---


@pytest.mark.parametrize("lib", ["paramiko", "serial"])
@pytest.mark.parametrize(
    "template",
    [
        "import {lib}\n",
        "import {lib}.sub\n",
        "from {lib} import x\n",
        "from {lib}.sub import x\n",
        "def f():\n    import {lib}\n",
        "def f():\n    from {lib} import x\n",
        "if True:\n    import os, {lib}\n",
    ],
)
@pytest.mark.parametrize(
    "where",
    [
        "tools/bad.py",
        "terminal/bad.py",
        "terminal/__init__.py",
        "terminal/linker/bad.py",
        "terminal/link_extra/bad.py",
        "terminal/link.py",
        "terminal/sub/link/bad.py",
        "flows/bad.py",
        "llm/bad.py",
        "bad.py",
    ],
)
def test_detects_net_libs_import_outside_terminal_link(tmp_path: Path, lib: str, template: str, where: str):
    _make(tmp_path, where, template.format(lib=lib))
    assert {v.rule for v in find_violations(tmp_path)} == {RULE_NET_LIBS}


def test_net_libs_violation_reports_file_line_and_name(tmp_path: Path):
    _make(tmp_path, "terminal/bad.py", "import os\n\nimport paramiko\n")
    assert find_violations(tmp_path) == [Violation(RULE_NET_LIBS, "commandpilot/terminal/bad.py", 3, "paramiko")]


@pytest.mark.parametrize("lib", ["paramiko", "serial"])
@pytest.mark.parametrize(
    "text",
    ["import {lib}\n", "from {lib} import x\n", "from {lib}.tools.list_ports import comports\n", "def f():\n    import {lib}\n"],
)
@pytest.mark.parametrize("where", ["terminal/link/ssh.py", "terminal/link/__init__.py", "terminal/link/sub/deep.py"])
def test_allows_net_libs_inside_terminal_link(tmp_path: Path, lib: str, text: str, where: str):
    _make(tmp_path, where, text.format(lib=lib))
    assert find_violations(tmp_path) == []


@pytest.mark.parametrize(
    "text",
    [
        "from commandpilot.terminal.link import serial_link\n",
        "from commandpilot.terminal.link.serial_link import SerialLink\n",
        "import commandpilot.terminal.link.serial_device\n",
        "from commandpilot.terminal.link import paramiko_like\n",
        "import serial_link\n",
        "import serialize\n",
        "import paramiko_extra\n",
        "from serializers import x\n",
        "from commandpilot.terminal import link\n",
    ],
)
def test_names_that_only_look_like_the_net_libs_are_not_flagged(tmp_path: Path, text: str):
    _make(tmp_path, "flows/ok.py", text)
    assert find_violations(tmp_path) == []


def test_in_real_source_only_terminal_link_imports_the_net_libs():
    """実際のソースで、paramiko・serial を import しているのは terminal/link/ だけ。"""
    users = set()
    for path in sorted((SRC_ROOT / PACKAGE).rglob("*.py")):
        rel = path.relative_to(SRC_ROOT)
        tree = ast.parse(path.read_text(encoding="utf-8"))
        if any(_is_or_under(module, lib) for _, module in _imported_modules(tree, list(rel.parts[:-1])) for lib in NET_LIBS):
            users.add(rel.as_posix())
    assert users, "接続の部品が paramiko・serial を使っていない"
    assert all(user.startswith("commandpilot/terminal/link/") for user in users), sorted(users)


# --- pyte を import してよいのは terminal/screen/ だけ（REQ-21） ---


@pytest.mark.parametrize(
    "text",
    [
        "import pyte\n",
        "import pyte.screens\n",
        "from pyte import Screen\n",
        "from pyte.screens import Screen\n",
        "def f():\n    import pyte\n",
        "try:\n    import pyte\nexcept ImportError:\n    pass\n",
    ],
)
@pytest.mark.parametrize(
    "where",
    [
        "terminal/session.py",
        "terminal/screen_other.py",
        "terminal/link/pyte_user.py",
        "gui/bridge.py",
        "flows/x.py",
        "cli/main.py",
        "terminal/logs/writer.py",
        "terminal/screens/model.py",
        "terminal/sub/screen/model.py",
    ],
)
def test_detects_pyte_import_outside_terminal_screen(tmp_path: Path, text: str, where: str):
    _make(tmp_path, where, text)
    assert {v.rule for v in find_violations(tmp_path)} == {RULE_PYTE}


@pytest.mark.parametrize("where", ["terminal/screen/model.py", "terminal/screen/__init__.py", "terminal/screen/deep/x.py"])
def test_pyte_import_is_allowed_inside_terminal_screen(tmp_path: Path, where: str):
    _make(tmp_path, where, "import pyte\nfrom pyte import Screen\nfrom pyte.screens import Char\n")
    assert find_violations(tmp_path) == []


@pytest.mark.parametrize("text", ["import pytest\n", "from pytest import fixture\n", "import pyteal\n", "import mypyte\n"])
def test_names_similar_to_pyte_are_not_flagged(tmp_path: Path, text: str):
    _make(tmp_path, "terminal/session.py", text)
    assert find_violations(tmp_path) == []


def test_in_the_real_source_only_terminal_screen_imports_pyte():
    users = set()
    for path in sorted((SRC_ROOT / PACKAGE).rglob("*.py")):
        rel = path.relative_to(SRC_ROOT)
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        if any(_is_or_under(module, "pyte") for _, module in _imported_modules(tree, list(rel.parts[:-1]))):
            users.add(rel.as_posix())
    assert users == {"commandpilot/terminal/screen/model.py"}


# --- コマンドの終わりの判定の部品（terminal/completion/）は、端末の送信・画面・LLM・流れ・伏せ字を import しない（REQ-35。ADR-0011 決定7） ---


@pytest.mark.parametrize(
    "text",
    [
        "from commandpilot.terminal.sendport import SendPort\n",
        "from commandpilot.terminal.session import Session\n",
        "from commandpilot.terminal.screen import ScreenModel\n",
        "from commandpilot.terminal.screen.model import ScreenModel\n",
        "from commandpilot.terminal.link.ssh import SshLink\n",
        "from commandpilot.terminal.logs import writer\n",
        "from commandpilot.terminal.registered_run import x\n",
        "from commandpilot.terminal import session\n",
        "from commandpilot.llm import gateway\n",
        "from commandpilot.llm.clients import x\n",
        "from commandpilot.flows import x\n",
        "from commandpilot.safety.masking import mask_text\n",
        "from commandpilot.safety import gate\n",
        "from commandpilot.settings import config\n",
        "from commandpilot import terminal\n",
        "from ..sendport import SendPort\n",
        "from .. import session\n",
        "import commandpilot.terminal.session\n",
        "def f():\n    from commandpilot.safety.masking import mask_text\n",
        "import pyte\n",
        "import paramiko\n",
        "import serial\n",
        "import yaml\n",
        "import keyring\n",
    ],
)
def test_completion_importing_anything_else_is_a_violation(tmp_path: Path, text: str):
    _make(tmp_path, "terminal/completion/bad.py", text)
    assert RULE_COMPLETION in {v.rule for v in find_violations(tmp_path)}


@pytest.mark.parametrize("where", ["terminal/completion/deep/bad.py", "terminal/completion/__init__.py"])
def test_completion_rule_applies_in_subfolders_and_the_init(tmp_path: Path, where: str):
    _make(tmp_path, where, "from commandpilot.terminal.sendport import SendPort\n")
    assert RULE_COMPLETION in {v.rule for v in find_violations(tmp_path)}


@pytest.mark.parametrize(
    "text",
    [
        "import re\nimport secrets\nimport shlex\n",
        "from __future__ import annotations\nfrom dataclasses import dataclass\nfrom pathlib import PurePosixPath\n",
        "from commandpilot.terminal.normalize import last_line, matching_copy\n",
        "from commandpilot.terminal.prompts import is_password_prompt\n",
        "from commandpilot.terminal.completion import defaults\n",
        "from commandpilot.terminal.completion.marker import prepare\n",
        "from . import defaults\n",
        "from .marker import prepare\n",
        "import commandpilot.terminal.completion.watch\n",
    ],
)
def test_completion_may_import_the_standard_library_and_the_three_allowed_places(tmp_path: Path, text: str):
    _make(tmp_path, "terminal/completion/ok.py", text)
    assert find_violations(tmp_path) == []


def test_the_completion_rule_does_not_apply_elsewhere_in_terminal(tmp_path: Path):
    _make(tmp_path, "terminal/other.py", "from commandpilot.terminal.sendport import SendPort\nimport yaml\n")
    _make(tmp_path, "terminal/completion_other/ok.py", "from commandpilot.safety import gate\n")
    assert find_violations(tmp_path) == []


def test_in_the_real_source_the_completion_folder_imports_only_the_allowed_places():
    folder = SRC_ROOT / PACKAGE / "terminal" / "completion"
    assert sorted(path.name for path in folder.glob("*.py"))
    found: set[str] = set()
    for path in sorted(folder.rglob("*.py")):
        rel = path.relative_to(SRC_ROOT)
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for _, module in _imported_modules(tree, list(rel.parts[:-1])):
            assert _completion_may_import(module), f"{rel.as_posix()}: {module}"
            if module.split(".")[0] == PACKAGE:
                found.add(module)
    # 照合の写し（terminal/normalize.py）と、形の一覧（terminal/prompts.py）を使っている
    assert f"{PACKAGE}.terminal.normalize" in found and f"{PACKAGE}.terminal.prompts" in found


def test_the_completion_folder_does_not_read_the_masking_part_at_all():
    """照合は伏せ字の前の写しで行う（ADR-0017）。伏せ字の部品の名前が、import にも本文にも出てこない。"""
    folder = SRC_ROOT / PACKAGE / "terminal" / "completion"
    for path in sorted(folder.rglob("*.py")):
        text = path.read_text(encoding="utf-8")
        assert "safety.masking" not in text and "mask_text" not in text, path.name


# --- コマンドの分類の部品（safety/classify/）は、端末・送信の口・画面・LLM・流れ・設定を import しない（REQ-36。ADR-0004） ---


@pytest.mark.parametrize(
    "text",
    [
        "from commandpilot.terminal.sendport import SendPort\n",
        "from commandpilot.terminal.session import Session\n",
        "from commandpilot.terminal.completion import classify\n",
        "from commandpilot.llm import gateway\n",
        "from commandpilot.llm.clients import x\n",
        "from commandpilot.flows import x\n",
        "from commandpilot.gui import bridge\n",
        "from commandpilot.cli import main\n",
        "from commandpilot.safety.masking import mask_text\n",
        "from commandpilot.safety.audit import AuditLog\n",
        "from commandpilot.safety import gate\n",
        "from commandpilot.settings import config\n",
        "from commandpilot.settings.paths import resolve_locations\n",
        "from commandpilot import terminal\n",
        "from .. import masking\n",
        "import commandpilot.terminal.session\n",
        "def f():\n    from commandpilot.llm import gateway\n",
        "import paramiko\n",
        "import serial\n",
        "import pyte\n",
        "import keyring\n",
        "import openai\n",
        "import pydantic\n",
    ],
)
def test_classify_importing_anything_else_is_a_violation(tmp_path: Path, text: str):
    _make(tmp_path, "safety/classify/bad.py", text)
    assert RULE_CLASSIFY in {v.rule for v in find_violations(tmp_path)}


@pytest.mark.parametrize("where", ["safety/classify/deep/bad.py", "safety/classify/__init__.py"])
def test_classify_rule_applies_in_subfolders_and_the_init(tmp_path: Path, where: str):
    _make(tmp_path, where, "from commandpilot.terminal.sendport import SendPort\n")
    assert RULE_CLASSIFY in {v.rule for v in find_violations(tmp_path)}


@pytest.mark.parametrize(
    "text",
    [
        "import re\nimport shlex\nimport fnmatch\nimport ipaddress\n",
        "from __future__ import annotations\nfrom dataclasses import dataclass\nfrom pathlib import Path\n",
        "import yaml\n",
        "def f():\n    import yaml\n    return yaml.safe_load('a: 1')\n",
        "from commandpilot.safety.classify import classify\n",
        "from commandpilot.safety.classify.types import Category\n",
        "import commandpilot.safety.classify.lexer\n",
    ],
)
def test_classify_may_import_the_standard_library_yaml_and_itself(tmp_path: Path, text: str):
    _make(tmp_path, "safety/classify/ok.py", text)
    assert find_violations(tmp_path) == []


def test_the_classify_rule_does_not_apply_elsewhere_in_safety(tmp_path: Path):
    _make(tmp_path, "safety/other.py", "from commandpilot.terminal.sendport import SendPort\nimport yaml\n")
    _make(tmp_path, "safety/classify_other/ok.py", "from commandpilot.terminal import session\n")
    assert find_violations(tmp_path) == []


def test_in_the_real_source_the_classify_folder_imports_only_the_allowed_places():
    folder = SRC_ROOT / PACKAGE / "safety" / "classify"
    assert sorted(path.name for path in folder.glob("*.py"))
    for path in sorted(folder.rglob("*.py")):
        rel = path.relative_to(SRC_ROOT)
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for _, module in _imported_modules(tree, list(rel.parts[:-1])):
            assert _classify_may_import(module), f"{rel.as_posix()}: {module}"


def test_the_classify_folder_does_not_use_the_llm_network_or_subprocess():
    """分類は端末にも送信の経路にも LLM にもつながない。ソケット・サブプロセス・環境変数も使わない（同じ入力に同じ結果を返すため）。"""
    folder = SRC_ROOT / PACKAGE / "safety" / "classify"
    for path in sorted(folder.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        names = {module.split(".")[0] for _, module in _imported_modules(tree, list(path.relative_to(SRC_ROOT).parts[:-1]))}
        assert not names & {"socket", "subprocess", "os", "random", "time", "datetime", "urllib", "http", "ssl", "asyncio", "threading"}, path.name


# --- 送信ゲート（safety/gate/）は、画面・CLI・流れ・LLM・部品・道具・シリーズの呼び出しを import しない（REQ-37。ADR-0004） ---


@pytest.mark.parametrize(
    "text",
    [
        "from commandpilot.gui import bridge\n",
        "from commandpilot.cli import main\n",
        "from commandpilot.cli.ask_tty import TtyHuman\n",
        "from commandpilot.flows.human import HumanPort\n",
        "from commandpilot.llm import gateway\n",
        "from commandpilot.llm.clients import x\n",
        "from commandpilot.parts import runtime\n",
        "from commandpilot.tools import secret_files\n",
        "from commandpilot.pilot_call import request\n",
        "from commandpilot import flows\n",
        "from commandpilot import cli\n",
        "from ... import flows\n",
        "import commandpilot.cli.main\n",
        "def f():\n    from commandpilot.flows import human\n",
        "import lab\n",
    ],
)
def test_gate_importing_upper_layers_is_a_violation(tmp_path: Path, text: str):
    _make(tmp_path, "safety/gate/bad.py", text)
    assert RULE_GATE in {v.rule for v in find_violations(tmp_path)}


@pytest.mark.parametrize("where", ["safety/gate/deep/bad.py", "safety/gate/__init__.py"])
def test_gate_rule_applies_in_subfolders_and_the_init(tmp_path: Path, where: str):
    _make(tmp_path, where, "from commandpilot.flows import human\n")
    assert RULE_GATE in {v.rule for v in find_violations(tmp_path)}


@pytest.mark.parametrize(
    "text",
    [
        "from commandpilot.safety.classify import classify\n",
        "from commandpilot.safety.gate.mask_symbols import find_mask_symbols\n",
        "from commandpilot.safety.protected.guard import Effective\n",
        "from commandpilot.settings.config import Config\n",
        "from commandpilot.terminal.completion.marker import prepare\n",
        "from commandpilot.safety.gate import port\n",
        "from . import port\n",
        "import re\nimport hashlib\n",
    ],
)
def test_gate_may_import_the_lower_layers(tmp_path: Path, text: str):
    _make(tmp_path, "safety/gate/ok.py", text)
    assert find_violations(tmp_path) == []


def test_the_gate_rule_does_not_apply_elsewhere(tmp_path: Path):
    _make(tmp_path, "flows/ok.py", "from commandpilot.cli import main\nfrom commandpilot.safety.gate import port\n")
    _make(tmp_path, "safety/gate_other/ok.py", "from commandpilot.flows import human\n")
    assert find_violations(tmp_path) == []


def test_in_the_real_source_the_gate_folder_imports_no_upper_layer():
    folder = SRC_ROOT / PACKAGE / "safety" / "gate"
    assert sorted(path.name for path in folder.glob("*.py"))
    for path in sorted(folder.rglob("*.py")):
        rel = path.relative_to(SRC_ROOT)
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for _, module in _imported_modules(tree, list(rel.parts[:-1])):
            assert not any(_is_or_under(module, forbidden) for forbidden in GATE_FORBIDDEN), f"{rel.as_posix()}: {module}"


def test_the_gate_folder_does_not_read_environment_variables_or_start_processes():
    """承認を環境変数・外のプロセスから通す口を作らない（ADR-0006・0015）。ゲートは環境変数を読まず、サブプロセスも使わない。"""
    folder = SRC_ROOT / PACKAGE / "safety" / "gate"
    for path in sorted(folder.rglob("*.py")):
        text = path.read_text(encoding="utf-8")
        tree = ast.parse(text, filename=str(path))
        names = {module.split(".")[0] for _, module in _imported_modules(tree, list(path.relative_to(SRC_ROOT).parts[:-1]))}
        assert not names & {"os", "subprocess", "socket", "sys"}, path.name
        assert "environ" not in text and "getenv" not in text, path.name


# --- AI の送信の口（send_ai）を呼んでよいのは、terminal と safety/gate だけ（REQ-37。ADR-0004 決定2） ---


@pytest.mark.parametrize(
    "text",
    [
        "def f(session):\n    session.send_ai('t', 'ls')\n",
        "def f(session):\n    return session.send_ai(token, text)\n",
        "send_ai('t', 'ls')\n",
        "def f(session):\n    return getattr(session, 'send_ai')('t', 'ls')\n",
        "class A:\n    def g(self):\n        self._session.send_ai('t', 'x')\n",
    ],
)
@pytest.mark.parametrize(
    "where",
    ["flows/bad.py", "tools/bad.py", "parts/bad.py", "cli/bad.py", "gui/bad.py", "llm/bad.py", "settings/bad.py", "safety/other.py", "safety/classify/bad.py", "safety/gate_other/bad.py", "tasks/bad.py"],
)
def test_send_ai_call_outside_terminal_and_gate_is_a_violation(tmp_path: Path, text: str, where: str):
    _make(tmp_path, where, text)
    assert RULE_SEND_AI in {v.rule for v in find_violations(tmp_path)}


@pytest.mark.parametrize("where", ["terminal/session.py", "terminal/sub/x.py", "safety/gate/gate.py", "safety/gate/deep/x.py"])
def test_send_ai_call_in_terminal_and_gate_is_allowed(tmp_path: Path, where: str):
    _make(tmp_path, where, "def f(session):\n    return session.send_ai('t', 'ls')\n")
    assert RULE_SEND_AI not in {v.rule for v in find_violations(tmp_path)}


def test_defining_or_naming_send_ai_is_not_a_call(tmp_path: Path):
    _make(tmp_path, "flows/ok.py", "class A:\n    def send_ai(self, token, text):\n        return None\n\nname = 'send_ai'\n")
    assert find_violations(tmp_path) == []


def test_send_ai_violation_reports_file_and_line(tmp_path: Path):
    _make(tmp_path, "flows/bad.py", "import os\n\ndef f(s):\n    s.send_ai('t', 'x')\n")
    assert find_violations(tmp_path) == [Violation(RULE_SEND_AI, "commandpilot/flows/bad.py", 4, "send_ai")]


def test_in_the_real_source_only_terminal_and_the_gate_call_send_ai():
    users = set()
    for path in sorted((SRC_ROOT / PACKAGE).rglob("*.py")):
        rel = path.relative_to(SRC_ROOT)
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        if any(True for _ in _send_ai_calls(tree)):
            users.add(rel.as_posix())
    assert all(user.startswith(("commandpilot/terminal/", "commandpilot/safety/gate/")) for user in users), sorted(users)


# --- AI の番を始める口・終える口（begin_ai_turn・end_ai_turn）を呼んでよいのは、terminal と safety/gate だけ（REQ-42。ADR-0004 決定2。合言葉はつなぎの中だけに持つ） ---


@pytest.mark.parametrize(
    "text",
    [
        "def f(session):\n    return session.begin_ai_turn()\n",
        "def f(session, token):\n    session.end_ai_turn(token)\n",
        "begin_ai_turn()\n",
        "def f(session):\n    return getattr(session, 'begin_ai_turn')()\n",
        "def f(session):\n    return getattr(session, 'end_ai_turn')('t')\n",
        "class A:\n    def g(self):\n        self._session.begin_ai_turn()\n",
    ],
)
@pytest.mark.parametrize(
    "where",
    ["flows/bad.py", "tools/bad.py", "tools/run_step.py", "parts/bad.py", "cli/bad.py", "gui/bad.py", "llm/bad.py", "settings/bad.py", "safety/other.py", "safety/classify/bad.py", "safety/gate_other/bad.py", "tasks/bad.py"],
)
def test_ai_turn_call_outside_terminal_and_gate_is_a_violation(tmp_path: Path, text: str, where: str):
    _make(tmp_path, where, text)
    assert RULE_AI_TURN in {v.rule for v in find_violations(tmp_path)}


@pytest.mark.parametrize("where", ["terminal/session.py", "terminal/sub/x.py", "safety/gate/link.py", "safety/gate/deep/x.py"])
def test_ai_turn_call_in_terminal_and_gate_is_allowed(tmp_path: Path, where: str):
    _make(tmp_path, where, "def f(session, token):\n    session.begin_ai_turn()\n    return session.end_ai_turn(token)\n")
    assert RULE_AI_TURN not in {v.rule for v in find_violations(tmp_path)}


def test_defining_or_naming_the_ai_turn_functions_is_not_a_call(tmp_path: Path):
    _make(tmp_path, "flows/ok.py", "class A:\n    def begin_ai_turn(self):\n        return 't'\n\n    def end_ai_turn(self, token):\n        return True\n\nname = 'begin_ai_turn'\n")
    assert find_violations(tmp_path) == []


def test_switching_to_manual_is_not_part_of_the_rule_because_it_is_a_human_action(tmp_path: Path):
    _make(tmp_path, "gui/ok.py", "def f(session):\n    return session.switch_to_manual()\n")
    assert find_violations(tmp_path) == []


def test_ai_turn_violation_reports_file_and_line(tmp_path: Path):
    _make(tmp_path, "tools/bad.py", "import os\n\ndef f(s):\n    s.begin_ai_turn()\n")
    assert find_violations(tmp_path) == [Violation(RULE_AI_TURN, "commandpilot/tools/bad.py", 4, "ai_turn")]


def test_in_the_real_source_only_terminal_and_the_gate_call_the_ai_turn_functions():
    users = set()
    for path in sorted((SRC_ROOT / PACKAGE).rglob("*.py")):
        rel = path.relative_to(SRC_ROOT)
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        if any(True for _ in _ai_turn_calls(tree)):
            users.add(rel.as_posix())
    assert users and all(user.startswith(("commandpilot/terminal/", "commandpilot/safety/gate/")) for user in users), sorted(users)
    assert "commandpilot/safety/gate/link.py" in users  # 番を取る・返す口は、つなぎの中だけ。1手を実行（tools）は、つなぎの口を呼ぶだけ


# --- ゲートのつなぎ（GateLink）の送る口・番の口は、ゲートの外から呼ばせない（REQ-42 のレビュー。つなぎを持った別の層が、ゲートを通さずに送らないため） ---

OUTSIDE = ["flows/bad.py", "tools/bad.py", "parts/bad.py", "cli/bad.py", "gui/bad.py", "llm/bad.py", "settings/bad.py", "safety/other.py", "tasks/bad.py", "terminal/bad.py", "pilot_call/bad.py"]


@pytest.mark.parametrize(
    "text",
    [
        "def f(link):\n    return link.send_line('ls')\n",
        "def f(link):\n    return link.send_chars(' ')\n",
        "send_line('ls')\n",
        "def f(link):\n    return getattr(link, 'send_line')('ls')\n",
        "class A:\n    def g(self):\n        self._link.send_chars('q')\n",
    ],
)
@pytest.mark.parametrize("where", [*OUTSIDE, "tools/run_step.py"])
def test_link_send_call_outside_the_gate_is_a_violation(tmp_path: Path, text: str, where: str):
    _make(tmp_path, where, text)
    assert RULE_LINK_SEND in {v.rule for v in find_violations(tmp_path)}


@pytest.mark.parametrize("text", ["def f(link):\n    link.take_turn()\n    link.give_back_turn()\n", "def f(link):\n    return getattr(link, 'take_turn')()\n"])
@pytest.mark.parametrize("where", OUTSIDE)
def test_link_turn_call_outside_the_gate_and_run_step_is_a_violation(tmp_path: Path, text: str, where: str):
    _make(tmp_path, where, text)
    assert RULE_LINK_TURN in {v.rule for v in find_violations(tmp_path)}


@pytest.mark.parametrize("where", ["safety/gate/gate.py", "safety/gate/link.py", "safety/gate/deep/x.py"])
def test_the_gate_may_call_the_link_send_and_turn_functions(tmp_path: Path, where: str):
    _make(tmp_path, where, "def f(link):\n    link.send_line('ls')\n    link.send_chars('q')\n    link.take_turn()\n    link.give_back_turn()\n")
    rules = {v.rule for v in find_violations(tmp_path)}
    assert RULE_LINK_SEND not in rules and RULE_LINK_TURN not in rules


def test_run_step_may_take_and_give_back_the_turn_but_not_send(tmp_path: Path):
    _make(tmp_path, "tools/run_step.py", "def f(link):\n    link.take_turn()\n    link.give_back_turn()\n")
    assert find_violations(tmp_path) == []
    _make(tmp_path, "tools/run_step.py", "def f(link):\n    link.take_turn()\n    link.send_line('ls')\n")
    assert {v.rule for v in find_violations(tmp_path)} == {RULE_LINK_SEND}


def test_defining_or_naming_the_link_functions_is_not_a_call(tmp_path: Path):
    _make(tmp_path, "flows/ok.py", "class A:\n    def send_line(self, text):\n        return None\n\n    def take_turn(self):\n        return True\n\nname = 'send_chars'\n")
    assert find_violations(tmp_path) == []


def test_link_violation_reports_file_and_line(tmp_path: Path):
    _make(tmp_path, "flows/bad.py", "import os\n\ndef f(l):\n    l.take_turn()\n    l.send_line('x')\n")
    assert find_violations(tmp_path) == [
        Violation(RULE_LINK_TURN, "commandpilot/flows/bad.py", 4, "link_turn"),
        Violation(RULE_LINK_SEND, "commandpilot/flows/bad.py", 5, "link_send"),
    ]


def test_in_the_real_source_only_the_gate_and_run_step_use_the_link_send_and_turn_functions():
    send_users, turn_users = set(), set()
    for path in sorted((SRC_ROOT / PACKAGE).rglob("*.py")):
        rel = path.relative_to(SRC_ROOT).as_posix()
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        if any(True for _ in _named_calls(tree, LINK_SEND_NAMES)):
            send_users.add(rel)
        if any(True for _ in _named_calls(tree, LINK_TURN_NAMES)):
            turn_users.add(rel)
    assert send_users and all(user.startswith("commandpilot/safety/gate/") for user in send_users), sorted(send_users)
    assert turn_users and all(user.startswith("commandpilot/safety/gate/") or user == "commandpilot/tools/run_step.py" for user in turn_users), sorted(turn_users)
    assert "commandpilot/tools/run_step.py" in turn_users
