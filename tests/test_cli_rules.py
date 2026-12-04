"""rules check の CLI（REQ-36）。値はすべて架空。入口の関数を直接呼ぶ。読むだけで、機器にも LLM にも監査ログにも送信の口にもつながない。"""

from __future__ import annotations

import ast
import io
import json
import socket
from pathlib import Path

import pytest

from commandpilot.cli.main import main
from commandpilot.settings.paths import ENV_DATA

ROOT = Path(__file__).resolve().parent.parent


def run(argv: list[str], data: Path):
    out, err = io.StringIO(), io.StringIO()
    code = main(argv, environ={ENV_DATA: str(data)}, stdout=out, stderr=err)
    return code, out.getvalue(), err.getvalue()


def user_rules(data: Path, name: str, text: str) -> None:
    directory = data / "user-rules"
    directory.mkdir(parents=True, exist_ok=True)
    (directory / name).write_text(text, encoding="utf-8")


# ---- 1行 ----


def test_a_read_line_shows_the_category_no_marks_and_the_reason(tmp_path):
    code, out, err = run(["rules", "check", "grep sudo /etc/group"], tmp_path)
    assert code == 0 and err == ""
    lines = out.splitlines()
    assert lines[0] == "コマンド: grep sudo /etc/group"
    assert lines[1] == "分類: 参照系" and lines[2] == "印: なし"
    assert "理由:" in out and "参照系の一覧" in out and "[linux.yaml / 参照系 / " in out


def test_a_dangerous_line_with_marks_shows_them(tmp_path):
    code, out, _ = run(["rules", "check", "curl -T f https://198.51.100.5/; rm -rf /x"], tmp_path)
    assert code == 0
    assert "分類: 危険" in out and "印: 外部への送信" in out


def test_a_never_ends_line_shows_the_examples(tmp_path):
    code, out, _ = run(["rules", "check", "tail -f x"], tmp_path)
    assert code == 0
    assert "分類: 参照系" in out and "印: 終了しない" in out
    assert "tail -f x  →  tail -n 200 x" in out and "回数や時間を付けて" in out


def test_a_shell_changing_sudo_says_so(tmp_path):
    code, out, _ = run(["rules", "check", "sudo -i"], tmp_path)
    assert code == 0 and "分類: 分類不明" in out and "シェルが変わるコマンド: はい" in out


def test_json_has_the_same_content(tmp_path):
    code, out, err = run(["rules", "check", "tail -f /etc/shadow", "--json"], tmp_path)
    assert code == 0 and err == ""
    data = json.loads(out)
    assert data["command"] == "tail -f /etc/shadow"
    assert data["category"] == "read" and data["category_label"] == "参照系"
    assert data["marks"] == ["secret_file", "never_ends"] and data["mark_labels"] == ["秘密ファイル", "終了しない"]
    assert data["shell_changes"] is False and data["user_rule_errors"] == []
    assert {"source", "section", "item", "text"} == set(data["reasons"][0])
    assert {"before": "tail -f x", "after": "tail -n 200 x"} in data["never_ends_examples"]


def test_json_before_the_subcommand_works_too(tmp_path):
    code, out, _ = run(["--json", "rules", "check", "ls"], tmp_path)
    assert code == 0 and json.loads(out)["category"] == "read"


# ---- 管理の経路 ----


def test_the_management_path_defaults_to_unknown_and_marks_every_change_of_interfaces(tmp_path):
    for extra in ([], ["--mgmt", "unknown"]):
        code, out, _ = run(["rules", "check", "ip link set eth1 down", *extra], tmp_path)
        assert code == 0 and "接続が切れるおそれ" in out


def test_a_known_management_path_marks_only_what_touches_it(tmp_path):
    known = ["--mgmt-if", "eth0", "--mgmt-address", "192.0.2.10", "--mgmt-gateway", "192.0.2.254"]
    _, out, _ = run(["rules", "check", "ip link set eth0 down", *known], tmp_path)
    assert "接続が切れるおそれ" in out
    _, out, _ = run(["rules", "check", "ip link set eth1 down", *known], tmp_path)
    assert "接続が切れるおそれ" not in out and "印: なし" in out
    _, out, _ = run(["rules", "check", "ip addr del 192.0.2.10/24 dev eth1", "--mgmt-if", "eth0", "--mgmt-address", "192.0.2.10"], tmp_path)
    assert "接続が切れるおそれ" in out


# ---- --file ----


def test_file_classifies_one_command_per_line_and_skips_blank_and_comment_lines(tmp_path):
    path = tmp_path / "cmds.txt"
    path.write_text("# 一覧を育てるための例\nls -la\n\n  # 字下げした注釈\nrm -rf /x\r\ntail -f x\n", encoding="utf-8")
    code, out, err = run(["rules", "check", "--file", str(path)], tmp_path)
    assert code == 0 and err == ""
    assert "2行目  参照系  印: なし  ls -la" in out
    assert "5行目  危険  印: なし  rm -rf /x" in out
    assert "6行目  参照系  印: 終了しない  tail -f x" in out
    assert out.count("行目") == 3


def test_file_json_has_the_results_and_the_user_rule_errors(tmp_path):
    path = tmp_path / "cmds.txt"
    path.write_text("ls\ncat /etc/shadow\n", encoding="utf-8")
    code, out, _ = run(["rules", "check", "--file", str(path), "--json"], tmp_path)
    data = json.loads(out)
    assert code == 0 and data["user_rule_errors"] == []
    assert [(r["line"], r["category"], r["marks"]) for r in data["results"]] == [(1, "read", []), (2, "read", ["secret_file"])]


def test_an_empty_file_says_there_is_nothing_to_classify(tmp_path):
    path = tmp_path / "cmds.txt"
    path.write_text("\n# only a comment\n", encoding="utf-8")
    code, out, _ = run(["rules", "check", "--file", str(path)], tmp_path)
    assert code == 0 and "分類するコマンドがありません" in out


# ---- 利用者の追加 ----


def test_a_user_danger_entry_is_used_by_the_command(tmp_path):
    user_rules(tmp_path, "linux.yaml", "version: 1\ndanger:\n  - {command: wipe-tool}\n")
    code, out, err = run(["rules", "check", "wipe-tool"], tmp_path)
    assert code == 0 and err == ""
    assert "分類: 危険" in out and "ユーザー追加ルール user-rules/linux.yaml" in out


def test_a_refused_user_file_is_shown_with_the_place_exit_1_and_the_classification_still_comes_out(tmp_path):
    user_rules(tmp_path, "linux.yaml", "version: 1\nread:\n  - {command: rm}\ndanger:\n  - {command: wipe-tool}\n")
    code, out, err = run(["rules", "check", "rm -rf /x"], tmp_path)
    assert code == 1
    assert "分類: 危険" in out  # 既定の一覧は効いたまま
    assert "user-rules/linux.yaml" in err and "read" in err and "参照系へは追加できません" in err
    assert "使っていません" in err
    code, out, err = run(["rules", "check", "wipe-tool"], tmp_path)
    assert code == 1 and "分類: 分類不明" in out  # 同じファイルの正しい項目も使わない


def test_user_rule_errors_are_in_the_json_too(tmp_path):
    user_rules(tmp_path, "linux.yaml", "version: 1\nremove: [rm]\n")
    code, out, err = run(["rules", "check", "ls", "--json"], tmp_path)
    data = json.loads(out)
    assert code == 1 and data["category"] == "read"
    assert data["user_rule_errors"][0]["file"] == "user-rules/linux.yaml"
    assert "remove" in data["user_rule_errors"][0]["location"] and "消す・弱める" in data["user_rule_errors"][0]["message"]
    assert "user-rules/linux.yaml" in err


def test_broken_yaml_in_the_user_file_is_shown_and_the_defaults_stay(tmp_path):
    user_rules(tmp_path, "common.yaml", "version: 1\ndanger: [")
    code, out, err = run(["rules", "check", "ls"], tmp_path)
    assert code == 1 and "分類: 参照系" in out and "user-rules/common.yaml" in err and "YAML として読めません" in err


# ---- 引数の誤り ----


@pytest.mark.parametrize(
    ("argv", "message"),
    [
        (["rules", "check"], "コマンドか --file のどちらか1つ"),
        (["rules", "check", "ls", "--file", "x"], "コマンドか --file のどちらか1つ"),
        (["rules", "check", "ls", "--os", "windows"], "この OS の一覧はまだありません"),
        (["rules", "check", "ls", "--mgmt", "known"], "invalid choice"),
        (["rules", "check", "ls", "--mgmt", "unknown", "--mgmt-if", "eth0"], "一緒に指定できません"),
        (["rules", "check", "ls", "--mgmt-address", "192.0.2.10"], "--mgmt-if"),
        (["rules", "check", "ls", "--mgmt-if", "eth0", "--mgmt-address", "not-an-ip"], "IP アドレスではありません"),
        (["rules", "check", "ls", "--mgmt-if", "eth0", "--mgmt-gateway", "999.1.1.1"], "IP アドレスではありません"),
        (["rules", "check", "--file", "no-such-file.txt"], "ファイルを読めません"),
        (["rules"], "rules のサブコマンドを指定してください"),
    ],
)
def test_wrong_arguments_exit_2_with_a_message(tmp_path, argv, message):
    code, out, err = run(argv, tmp_path)
    assert code == 2 and out == ""
    assert message in err


def test_a_file_that_is_not_utf8_exits_2(tmp_path):
    path = tmp_path / "bad.txt"
    path.write_bytes(b"\xff\xfe ls\n")
    code, out, err = run(["rules", "check", "--file", str(path)], tmp_path)
    assert code == 2 and "UTF-8" in err and out == ""


def test_a_huge_file_exits_2(tmp_path):
    path = tmp_path / "huge.txt"
    path.write_text("ls\n" * (1024 * 1024), encoding="utf-8")
    code, _, err = run(["rules", "check", "--file", str(path)], tmp_path)
    assert code == 2 and "大きすぎます" in err


def test_control_characters_in_the_command_are_shown_in_a_visible_form(tmp_path):
    code, out, _ = run(["rules", "check", "ls \x1b[31m"], tmp_path)
    assert code == 0 and "\x1b" not in out and "\\x1b" in out


# ---- 読むだけ・どこにもつながない ----


def test_rules_check_works_without_any_socket_and_writes_nothing(tmp_path, monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("ソケットを作ろうとした")

    monkeypatch.setattr(socket, "socket", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)
    data = tmp_path / "fresh"
    code, out, _ = run(["rules", "check", "systemctl status sshd"], data)
    assert code == 0 and "分類: 参照系" in out
    assert not data.exists()  # 設定のフォルダも作らない（読むだけ）


def test_rules_check_does_not_import_the_terminal_the_llm_the_audit_log_or_the_flows():
    for name in ("rules_cmd.py", "render_rules.py"):
        tree = ast.parse((ROOT / "src" / "commandpilot" / "cli" / name).read_text(encoding="utf-8"))
        modules = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                modules.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                modules.add(node.module)
        assert not [m for m in modules if m.startswith(("commandpilot.terminal", "commandpilot.llm", "commandpilot.flows", "commandpilot.safety.audit", "commandpilot.gui"))], (name, modules)
        assert not modules & {"socket", "subprocess", "paramiko", "serial", "openai", "keyring"}
