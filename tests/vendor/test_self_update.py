"""写した新しい版の取ってくる・署名・入れ替え（DriftPilot 29bd154 の src/driftpilot/update/ の apply・download・keys・prepare・verify・errors と、
packaging/gui_main.py の --apply-update の入口。vendor.toml の driftpilot-self-update）の契約の試験。

見るのは「写しであること」：先頭に写し元とコミットがある・写し元の名前（関数・型・定数）が残っている・verify.py のロジックが写し元のまま・値が CommandPilot のもの・
DriftPilot の鍵・名前が入っていない。動きの試験は tests/test_update_req90.py・tests/test_update_apply_req90.py・tests/test_entry_req90.py。
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from commandpilot import __version__
from commandpilot.update import apply, download, keys, prepare, verify

ROOT = Path(__file__).resolve().parents[2]
MATERIAL = ROOT / "third_party_src" / "driftpilot-29bd154" / "src" / "driftpilot" / "update"
UPDATE = ROOT / "src" / "commandpilot" / "update"
COPIED = ("apply", "download", "keys", "prepare", "verify", "errors")


def top_names(path: Path) -> set[str]:
    names: set[str] = set()
    for node in ast.parse(path.read_text(encoding="utf-8")).body:
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
            names.add(node.name)
        elif isinstance(node, ast.Assign):
            names.update(target.id for target in node.targets if isinstance(target, ast.Name))
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            names.add(node.target.id)
    return names


def body_without_docstring(text: str) -> str:
    tree = ast.parse(text)
    if tree.body and isinstance(tree.body[0], ast.Expr) and isinstance(tree.body[0].value, ast.Constant):
        tree.body = tree.body[1:]
    return ast.dump(tree)


def code_strings(path: Path) -> list[str]:
    """docstring を除く文字列の定数。"""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    skipped: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and node.body:
            first = node.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) and isinstance(first.value.value, str):
                skipped.add(id(first.value))
    return [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in skipped]


@pytest.mark.parametrize("name", COPIED)
def test_each_copied_file_says_where_it_came_from_and_the_commit(name: str):
    head = "\n".join((UPDATE / f"{name}.py").read_text(encoding="utf-8").splitlines()[:12])
    assert "DriftPilot" in head and "29bd154" in head and f"src/driftpilot/update/{name}.py" in head, name


def test_the_entry_file_says_where_the_apply_entry_came_from():
    text = (ROOT / "packaging" / "entry_gui.py").read_text(encoding="utf-8")
    assert "--apply-update" in text and "commandpilot.update.apply" in text


@pytest.mark.parametrize("name", COPIED)
def test_every_name_of_the_source_is_still_there(name: str):
    """写し元の関数・型・定数の名前は残っている（errors.py は、文の定数と TEXTS が足されている）。"""
    source, copy = top_names(MATERIAL / f"{name}.py"), top_names(UPDATE / f"{name}.py")
    assert source <= copy, sorted(source - copy)
    if name != "errors":
        assert copy - ADDED_BY_COMMANDPILOT.get(name, set()) == source, sorted(copy - source)


# CommandPilot が足した名前（写し元に無い。バグ調査の直し。vendor.toml の「直した点」に書く）
ADDED_BY_COMMANDPILOT = {
    "apply": {"PS", "_other_running_in", "_other_instance_running"},  # Mac で別の CommandPilot が動いている間は入れ替えない
    "download": {"TOTAL_BASE_SECONDS", "MIN_BYTES_PER_SECOND", "deadline_seconds", "_WIN_RESERVED"},  # 全体の締め切り・Windows の予約名
    "prepare": {"OWNER_PID_NAME", "_process_alive", "_owner_pids", "_owner_running",  # 掃除が動いている準備を消さない
                "check_signed_version"},  # 2026-12-09：署名の後の一覧の名前の版で、古い版への巻き戻しを防ぐ
}


def test_verify_keeps_the_logic_of_the_source():
    """verify.py は、先頭の説明のほか、写し元とロジックが同じ（import の名前だけ CommandPilot のもの）。"""
    source = (MATERIAL / "verify.py").read_text(encoding="utf-8").replace("driftpilot", "commandpilot")
    copy = (UPDATE / "verify.py").read_text(encoding="utf-8")
    assert body_without_docstring(source) == body_without_docstring(copy)


def test_the_values_are_commandpilot_ones():
    assert download.DOWNLOAD_PREFIX == "https://github.com/yusaku-umemoto/CommandPilot/releases/download/"
    assert download.ASSET_NAMES == {"windows_zip": "CommandPilot-{version}-windows-x64.zip", "mac_app": "CommandPilot-{version}-macos-arm64.dmg"}
    assert (download.ZIP_ROOT, download.ZIP_EXE, download.APP_NAME) == ("CommandPilot", "CommandPilot/CommandPilot.exe", "CommandPilot.app")
    assert download.APP_BINARY == ("Contents", "MacOS", "CommandPilot")
    assert download.ZIP_FORBIDDEN_TOP == ("settings", "data", "_update")
    assert prepare.MAC_CACHE_PARTS == ("Library", "Caches", "CommandPilot", "update")
    assert prepare.MAC_BACKUP_APP.fullmatch(".CommandPilot-0.1.0-backup.app") and not prepare.MAC_BACKUP_APP.fullmatch(".DriftPilot-0.1.0-backup.app")
    assert download.request_headers()["User-Agent"] == f"CommandPilot/{__version__}"
    assert apply.OLD_EXIT_WAIT_SECONDS == 60 and apply.NEW_START_WAIT_SECONDS == 120 and apply.RETRY_TIMES == 10 and apply.RETRY_PAUSE_SECONDS == 0.5
    assert (download.SUMS_MAX_BYTES, download.SIG_MAX_BYTES, download.ASSET_MAX_BYTES) == (64 * 1024, 1024, 1024**3)


def test_the_keys_are_the_ones_from_the_decider_and_driftpilot_ones_are_not_anywhere():
    assert {key.name: key.mark for key in keys.KEYS} == {"main": "27b32e3e13cac46a", "backup": "28773d3a84b344cc"}
    for path in sorted(UPDATE.glob("*.py")):
        text = path.read_text(encoding="utf-8")
        for mark in ("5c50466f5b7455a6", "80db1dccd1059a79", "87mdqqFmD6/FrWg08mCph6qAOzlIJYCWGd50E0WL6rE=", "tYTvYvSD5Si7CqWYvFy1RvKfDo2jCJd1ts11pc7mZPo="):
            assert mark not in text, (path.name, mark)


def test_no_driftpilot_import_or_name_is_left_in_the_code():
    for path in sorted(UPDATE.glob("*.py")):
        text = path.read_text(encoding="utf-8")
        assert "import driftpilot" not in text and "from driftpilot" not in text, path.name
        for text_value in code_strings(path):
            assert "driftpilot" not in text_value.lower().replace("commandpilot", ""), (path.name, text_value)
    entry = (ROOT / "packaging" / "entry_gui.py").read_text(encoding="utf-8")
    assert "driftpilot" not in entry.lower()


def test_the_verify_order_is_signature_then_name_then_size_then_digest():
    """署名が合わなければ、一覧を読む前に断る（写し元の決まり）。"""
    from commandpilot.update.errors import SignatureError

    with pytest.raises(SignatureError):
        verify.verify_listing(b"x", b"x", "CommandPilot-0.1.0-windows-x64.zip")
