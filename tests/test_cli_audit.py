"""audit verify / audit list の CLI（REQ-24。ADR-0006・ADR-0022 決定2）。値はすべて架空。COMMANDPILOT_DATA は一時フォルダー。"""

from __future__ import annotations

import io
import json
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from commandpilot.cli.main import _build_parser, main
from commandpilot.safety.audit import AuditLog
from commandpilot.settings.paths import ENV_DATA, audit_log_path, resolve_locations

ROOT = Path(__file__).resolve().parent.parent
JST = timezone(timedelta(hours=9))
FP = "SHA256:" + "E" * 43


@pytest.fixture
def environ(tmp_path: Path) -> dict[str, str]:
    return {ENV_DATA: str(tmp_path)}


@pytest.fixture
def path(environ) -> Path:
    return audit_log_path(resolve_locations(environ=environ))


def run(argv: list[str], environ) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    code = main(argv, environ=environ, stdout=out, stderr=err)
    return code, out.getvalue(), err.getvalue()


def write_five(path: Path) -> None:
    tick = [datetime(2026, 11, 16, 10, 0, 0, tzinfo=JST)]

    def now() -> datetime:
        tick[0] += timedelta(seconds=1)
        return tick[0]

    log = AuditLog(path, entrance="gui", now=now, os_user=lambda: "operator")
    for i in range(5):
        log.record("host_key_accepted", target=f"192.0.2.{i + 1}:22", key_type="ssh-ed25519", fingerprint=FP,
                   device=f"sw-{i + 1}")


def lines(path: Path) -> list[str]:
    return path.read_bytes().decode("utf-8").split("\n")[:-1]


def put(path: Path, items: list[str], final_newline: bool = True) -> None:
    path.write_bytes(("\n".join(items) + ("\n" if final_newline else "")).encode("utf-8"))


# ---- verify ----


def test_the_audit_log_lives_under_the_data_folder(path: Path, tmp_path: Path):
    assert path == tmp_path / "data" / "audit" / "audit.jsonl"


def test_verify_returns_0_for_a_good_chain(path, environ):
    write_five(path)
    code, out, err = run(["audit", "verify"], environ)
    assert code == 0 and "5 行" in out and str(path) in out and err == ""


def test_verify_json_for_a_good_chain(path, environ):
    write_five(path)
    code, out, _ = run(["audit", "verify", "--json"], environ)
    assert code == 0
    assert json.loads(out) == {"path": str(path), "status": "ok", "records": 5, "broken_line": None, "reason": None}
    code2, out2, _ = run(["--json", "audit", "verify"], environ)  # コマンドの前に付けても同じ
    assert code2 == 0 and json.loads(out2)["status"] == "ok"


def test_verify_a_one_character_rewrite_names_the_line_and_returns_1(path, environ):
    write_five(path)
    items = lines(path)
    items[2] = items[2].replace("sw-3", "sw-8")
    put(path, items)
    code, out, _ = run(["audit", "verify"], environ)
    assert code == 1 and "3 行目" in out and str(path) in out
    code, out, _ = run(["audit", "verify", "--json"], environ)
    data = json.loads(out)
    assert code == 1 and data["status"] == "broken" and data["broken_line"] == 3 and data["reason"] == "hash_mismatch"
    assert data["records"] == 5


@pytest.mark.parametrize("name, line, reason", [
    ("deleted-line", 3, "seq_gap"),
    ("space-added", 3, "not_canonical"),
    ("hash-only", 3, "hash_mismatch"),
    ("prev-hash-only", 3, "hash_mismatch"),
    ("swapped", 2, "seq_gap"),
    ("no-final-newline", 5, "incomplete"),
    ("garbage", 3, "unreadable"),
])
def test_verify_other_damage_names_the_line_and_returns_1(path, environ, name, line, reason):
    write_five(path)
    items = lines(path)
    final_newline = True
    if name == "deleted-line":
        del items[2]
    elif name == "space-added":
        items[2] = items[2].replace('{"', '{ "', 1)
    elif name == "hash-only":
        items[2] = items[2].replace(json.loads(items[2])["hash"], "0" * 64)
    elif name == "prev-hash-only":
        items[2] = items[2].replace(json.loads(items[2])["prev_hash"], "1" * 64)
    elif name == "swapped":
        items[1], items[2] = items[2], items[1]
    elif name == "no-final-newline":
        final_newline = False
    else:
        items[2] = "{こわれた行"
    put(path, items, final_newline)
    code, out, _ = run(["audit", "verify"], environ)
    assert code == 1 and f"{line} 行目" in out, out
    code, out, _ = run(["audit", "verify", "--json"], environ)
    data = json.loads(out)
    assert code == 1 and data["broken_line"] == line and data["reason"] == reason


def test_verify_without_a_file_returns_0(path, environ):
    assert not path.exists()
    code, out, _ = run(["audit", "verify"], environ)
    assert code == 0 and "まだありません" in out and str(path) in out
    code, out, _ = run(["audit", "verify", "--json"], environ)
    assert code == 0 and json.loads(out)["status"] == "missing" and json.loads(out)["records"] == 0
    assert not path.exists() and not path.parent.exists()  # 読むだけで、何も作らない


def test_verify_returns_1_when_the_file_cannot_be_read(path, environ):
    path.mkdir(parents=True)  # ファイルの場所にフォルダーがある
    code, out, err = run(["audit", "verify"], environ)
    assert code == 1 and str(path) in err
    code, out, _ = run(["audit", "verify", "--json"], environ)
    assert code == 1 and json.loads(out)["status"] == "read_failed"


def test_deleting_the_last_line_is_not_found_and_the_help_says_so(path, environ, capsys):
    """限界：最後の行を消されても鎖は正しいまま。help にその限界を書いてある。"""
    write_five(path)
    put(path, lines(path)[:4])
    assert run(["audit", "verify"], environ)[0] == 0
    code, _, _ = run(["audit", "verify", "--help"], environ)
    help_text = capsys.readouterr().out
    assert code == 0 and "最後の行を消された場合" in help_text


# ---- list ----


def test_list_shows_one_line_per_record(path, environ):
    write_five(path)
    code, out, err = run(["audit", "list"], environ)
    rows = out.splitlines()
    assert code == 0 and err == "" and len(rows) == 5
    first = rows[0].split()
    assert first[:5] == ["1", "2026-11-16T10:00:01.000+09:00", "host_key_accepted", "gui", "operator"]
    assert "target=192.0.2.1:22" in rows[0] and f"fingerprint={FP}" in rows[0] and "device=sw-1" in rows[0]


def test_list_filters_by_kind_and_takes_the_last_n(path, environ):
    write_five(path)
    AuditLog(path, entrance="gui").record("protected_setting_changed", place="config.toml", setting="x",
                                          before="all", after=["a", "b"])
    code, out, _ = run(["audit", "list", "--kind", "protected_setting_changed"], environ)
    rows = out.splitlines()
    assert code == 0 and len(rows) == 1 and "before=all" in rows[0] and "after=[a, b]" in rows[0]
    code, out, _ = run(["audit", "list", "--kind", "host_key_accepted", "--last", "2"], environ)
    assert [row.split()[0] for row in out.splitlines()] == ["4", "5"]
    code, out, _ = run(["audit", "list", "--last", "2"], environ)
    assert [row.split()[0] for row in out.splitlines()] == ["5", "6"]  # 絞らないときは、全体の最後の2件
    code, out, _ = run(["audit", "list", "--kind", "host_key_replaced"], environ)
    assert code == 0 and "該当する記録はありません" in out


def test_list_json(path, environ):
    write_five(path)
    code, out, _ = run(["audit", "list", "--json", "--last", "2"], environ)
    data = json.loads(out)
    assert code == 0 and data["path"] == str(path) and [r["seq"] for r in data["records"]] == ["4", "5"]
    record = data["records"][1]
    assert record["line"] == 5 and record["kind"] == "host_key_accepted"
    assert record["actor"] == {"os_user": "operator", "entrance": "gui"} and record["task_id"] is None
    assert record["payload"]["device"] == "sw-5" and "hash" not in record


def test_list_without_a_file(path, environ):
    code, out, _ = run(["audit", "list"], environ)
    assert code == 0 and "まだありません" in out
    code, out, _ = run(["audit", "list", "--json"], environ)
    assert code == 0 and json.loads(out) == {"path": str(path), "records": []}
    assert not path.parent.exists()


@pytest.mark.parametrize("argv", [
    ["audit", "list", "--kind", "approval_granted"],
    ["audit", "list", "--last", "0"],
    ["audit", "list", "--last", "-1"],
    ["audit", "list", "--last", "many"],
    ["audit"],
    ["audit", "erase"],
    ["audit", "verify", "--last", "1"],
])
def test_list_with_a_wrong_argument_returns_2(path, environ, argv):
    write_five(path)
    code, out, err = run(argv, environ)
    assert code == 2 and out == "" and err


def test_list_does_not_check_hashes_and_says_where_verify_is(path, environ, capsys):
    write_five(path)
    items = lines(path)
    items[1] = items[1].replace("sw-2", "sw-7")  # 書き換えられていても、list は読める（確かめは verify）
    put(path, items)
    code, out, _ = run(["audit", "list"], environ)
    assert code == 0 and "device=sw-7" in out
    run(["audit", "list", "--help"], environ)
    assert "audit verify" in capsys.readouterr().out


def test_list_reports_unreadable_lines_on_stderr_and_returns_1(path, environ):
    write_five(path)
    items = lines(path)
    items[3] = "{こわれた行"
    put(path, items)
    code, out, err = run(["audit", "list"], environ)
    assert code == 1 and len(out.splitlines()) == 4 and "4 行目" in err and str(path) in err


def test_list_shows_control_characters_as_x_escapes(path, environ):
    log = AuditLog(path, entrance="gui", os_user=lambda: "op\x1b[31m")
    log.record("host_key_accepted", target="192.0.2.1:22", key_type="ssh-ed25519", fingerprint=FP,
               device="sw\n\x1b]0;evil\x07-1 ")
    code, out, _ = run(["audit", "list"], environ)
    assert code == 0 and len(out.splitlines()) == 1
    assert "\x1b" not in out and "\x07" not in out and " " not in out
    assert "\\x1b" in out and "\\x0a" in out and "\\x07" in out and "\\u2028" in out
    code, out, _ = run(["audit", "list", "--json"], environ)  # JSON は文字をそのまま（JSON のエスケープ）
    assert json.loads(out)["records"][0]["payload"]["device"].startswith("sw\n\x1b]0;evil")


# ---- 読むだけ ----


@pytest.mark.parametrize("argv", [
    ["audit", "verify"], ["audit", "verify", "--json"], ["audit", "list"], ["audit", "list", "--json", "--last", "3"],
])
def test_verify_and_list_do_not_change_the_file(path, environ, argv):
    write_five(path)
    before = path.read_bytes()
    run(argv, environ)
    assert path.read_bytes() == before
    put(path, lines(path)[:3])  # 壊れているときも変えない
    broken = path.read_bytes()
    run(argv, environ)
    assert path.read_bytes() == broken


def test_the_audit_commands_do_not_load_the_audit_package_until_used():
    code = ("import sys\nimport commandpilot.cli.main\n"
            "assert 'commandpilot.safety.audit' not in sys.modules, 'audit'\nprint('clean')")
    result = subprocess.run([sys.executable, "-I", "-c", code], cwd=ROOT, capture_output=True, text=True,
                            env={"PYTHONPATH": str(ROOT / "src"), "PATH": ""}, timeout=60)
    assert result.returncode == 0 and "clean" in result.stdout, result.stderr


def test_the_new_names_do_not_use_the_accept_words():
    """audit のコマンドの中だけを見る（REQ-34：受け入れ・差し替えの名前は hostkeys のコマンドが持つ。監査ログを見るコマンドには無い）。"""
    import argparse

    from tests.test_host_key_accept_rules import _all_names

    top = next(a for a in _build_parser()._actions if isinstance(a, argparse._SubParsersAction))
    names = {"audit"} | {name.lower() for name in _all_names(top.choices["audit"])}
    assert {"audit", "verify", "--kind", "--last"} <= names
    for name in names:
        for word in ("accept", "known", "host-key", "hostkey", "fingerprint", "trust"):
            assert word not in name, name


# ---- わざと書き換えられた行でも、行の番号を出して終わる（例外で落ちない）----


def _evil(kind: str, good_line: str) -> bytes:
    def dump(obj: dict) -> bytes:
        return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")

    obj = json.loads(good_line)
    if kind == "huge-seq":
        return dump({**obj, "seq": "9" * 5000})
    if kind == "deep-nesting":
        return b"[" * 200_000 + b"]" * 200_000
    return dump({**obj, "payload": {**obj["payload"], "device": "\ud800"}})  # 対になっていないサロゲート


EVIL_CASES = [("huge-seq", "unreadable"), ("deep-nesting", "unreadable"), ("lone-surrogate", "not_canonical")]


def _write_evil(path: Path, kind: str, position: int = 3) -> None:
    write_five(path)
    items = path.read_bytes().split(b"\n")[:-1]
    items[position - 1] = _evil(kind, items[position - 1].decode("utf-8"))
    path.write_bytes(b"\n".join(items) + b"\n")


@pytest.mark.parametrize("kind, reason", EVIL_CASES)
def test_verify_names_the_line_of_an_evil_line_and_returns_1(path, environ, kind, reason):
    _write_evil(path, kind)
    code, out, err = run(["audit", "verify"], environ)
    assert code == 1 and "3 行目" in out and "Traceback" not in out + err
    code, out, err = run(["audit", "verify", "--json"], environ)
    data = json.loads(out)  # 正しい JSON
    assert code == 1 and data["status"] == "broken" and data["broken_line"] == 3 and data["reason"] == reason
    assert "Traceback" not in err


@pytest.mark.parametrize("kind, reason", EVIL_CASES)
def test_verify_finds_an_evil_last_line_too(path, environ, kind, reason):
    _write_evil(path, kind, position=5)
    code, out, _ = run(["audit", "verify", "--json"], environ)
    data = json.loads(out)
    assert code == 1 and data["broken_line"] == 5 and data["reason"] == reason


@pytest.mark.parametrize("kind, reason", EVIL_CASES)
def test_list_reports_the_evil_line_on_stderr_and_returns_1(path, environ, kind, reason):
    _write_evil(path, kind)
    code, out, err = run(["audit", "list"], environ)
    assert code == 1 and len(out.splitlines()) == 4 and "3 行目" in err and "Traceback" not in out + err
    out.encode("utf-8")  # 端末に書ける文字だけ
    code, out, err = run(["audit", "list", "--json"], environ)
    data = json.loads(out)  # 正しい JSON（サロゲートも入らない）
    out.encode("utf-8")
    assert code == 1 and [r["line"] for r in data["records"]] == [1, 2, 4, 5] and "3 行目" in err


def test_list_and_verify_do_not_crash_through_the_real_entry_point(path, environ):
    """本物の入口（python -m commandpilot.cli）でも、例外で落ちない。"""
    _write_evil(path, "lone-surrogate")
    env = {"PYTHONPATH": str(ROOT / "src"), "PATH": "", ENV_DATA: environ[ENV_DATA]}
    for argv, expected in ((["audit", "list"], 1), (["audit", "verify"], 1), (["audit", "list", "--json"], 1)):
        result = subprocess.run([sys.executable, "-I", "-m", "commandpilot.cli", *argv], cwd=ROOT, capture_output=True,
                                env=env, timeout=60)
        assert result.returncode == expected and b"Traceback" not in result.stderr, result.stderr.decode("utf-8", "replace")
