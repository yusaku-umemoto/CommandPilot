"""一覧のデータの形（ADR-0014 決定5。REQ-36）：読み込むときに形を確かめ、知らない項目や形の違いは起動時の誤りにする。"""

from __future__ import annotations

import ast
import json
import os
import shutil
import subprocess
import sys
from dataclasses import FrozenInstanceError
from pathlib import Path

import pytest

from commandpilot.safety.classify import Category, Mark, RuleFormatError, load_rules
from commandpilot.safety.classify.loader import RULES_DIR
from tests.safety.classify.support import default_rules, run

ROOT = Path(__file__).resolve().parents[3]


def copy_defaults(tmp_path: Path, **edits: tuple[str, str]) -> Path:
    """既定の一覧を tmp にコピーして、ファイルごとに ``(前, 後)`` の置き換えをする。"""
    target = tmp_path / "rules"
    target.mkdir()
    for name in ("common.yaml", "linux.yaml"):
        shutil.copy(RULES_DIR / name, target / name)
    for name, (old, new) in edits.items():
        path = target / name.replace("_yaml", ".yaml")
        text = path.read_text(encoding="utf-8")
        assert old in text, (name, old)
        path.write_text(text.replace(old, new, 1), encoding="utf-8")
    return target


def test_the_default_lists_are_read():
    rules = default_rules()
    assert rules.os_kind == "linux"
    assert rules.read and rules.danger and rules.change and rules.pipe_filters and rules.never_ends
    assert rules.external_send and rules.secret_paths and rules.heavy_read and rules.connection_loss and rules.url_schemes
    assert rules.user_errors == ()
    assert {entry.source for entry in rules.read} == {"linux.yaml"}
    assert {entry.source for entry in rules.pipe_filters} == {"common.yaml"}


def test_the_copy_in_tmp_is_read_the_same_way(tmp_path):
    rules = load_rules("linux", defaults_dir=copy_defaults(tmp_path))
    assert len(rules.read) == len(default_rules().read)


@pytest.mark.parametrize(
    ("edit", "where", "message"),
    [
        (("linux_yaml", ("{command: file, without: [-C, --compile], note", "{command: file, oops: 1, without: [-C, --compile], note")), "read の", "知らない項目"),
        (("linux_yaml", ("{command: file, without: [-C, --compile]", "{command: file, without: [-C, --compile], max_args: x")), "max_args", "0以上の整数"),
        (("linux_yaml", ("{command: file, without: [-C, --compile]", "{command: file, without: [-C, --compile], max_args: true")), "max_args", "0以上の整数"),
        (("linux_yaml", ("{command: file, without: [-C, --compile]", "{command: file, without: [C, --compile]")), "without", "オプションの形"),
        (("linux_yaml", ("{command: file, without: [-C, --compile]", "{command: file, without: []")), "without", "空の並び"),
        (("linux_yaml", ("{command: file, without: [-C, --compile]", "{command: file, without: -C")), "without", "並びではありません"),
        (("linux_yaml", ("{command: file, without: [-C, --compile]", "{command: file, check: no_such_check, without: [-C]")), "check", "知らない判定の名前"),
        (("linux_yaml", ("{command: file, without: [-C, --compile]", "{command: file, without: [-C, 5]")), "without の2番目", "文字列でない値"),
        (("linux_yaml", ("{command: file, without: [-C, --compile]", "{command: [], without: [-C]")), "command", "空の並び"),
        (("linux_yaml", ("{command: file, without: [-C, --compile]", "{without: [-C]")), "read の", "command がありません"),
        (("linux_yaml", ("{command: file, without: [-C, --compile]", "{command: file, when: always, without: [-C]")), "when", "この区分では when は使えません"),
        (("linux_yaml", ("note: \"ファイルの種類を調べる\"", "note: \"\"")), "note", "空でない文字列"),
        (("linux_yaml", ("redirect_danger_targets:\n  - /etc/*", "redirect_danger_targets: /etc/*")), "redirect_danger_targets", "並びではありません"),
        (("linux_yaml", ("\nversion: 1\n", "\nversion: 2\n")), "version", "version: 1"),
        (("linux_yaml", ("\nread:\n", "\nrread:\n")), "rread", "知らない項目"),
        (("linux_yaml", ("  external_send:\n    # bash", "  external_send:\n    oops: 1\n    # bash")), "marks.external_send", "知らない項目"),
        (("linux_yaml", ("\n    - {command: tail, with_any: [-f, -F, \"--follow*\"], example: [{before: \"tail -f x\", after: \"tail -n 200 x\"}, {before: \"tail -F /var/log/syslog\", after: \"tail -n 200 /var/log/syslog\"}], note: \"追いかけ続ける\"}",
                         "\n    - {command: tail, with_any: [-f, -F, \"--follow*\"], note: \"追いかけ続ける\"}")), "tail", "example"),
        (("linux_yaml", ("example: [{before: \"watch df -h\", after: \"df -h\"}]", "example: [{before: \"watch df -h\"}]")), "example の1番目", "before と after"),
        (("common_yaml", ("  - {command: wc,", "  - {command: wc, nope: 1,")), "pipe_filters", "知らない項目"),
        (("common_yaml", ("    - \"ftp:\"", "    - \"ftp\"")), "url_schemes", ": で終わる"),
        (("common_yaml", ("unisonpilot:\n", "unisonpilot:\n  extra: [a]\n")), "unisonpilot", "知らない項目"),
    ],
)
def test_a_wrong_shape_is_a_startup_error_with_the_place(tmp_path, edit, where, message):
    name, change = edit
    directory = copy_defaults(tmp_path, **{name: change})
    with pytest.raises(RuleFormatError) as caught:
        load_rules("linux", defaults_dir=directory)
    text = str(caught.value)
    assert where in text and message in text, text
    assert caught.value.file in ("linux.yaml", "common.yaml")


def test_an_unquoted_yes_is_a_wrong_shape_because_yaml_reads_it_as_a_boolean(tmp_path):
    directory = copy_defaults(tmp_path, linux_yaml=("{command: \"yes\",", "{command: yes,"))
    with pytest.raises(RuleFormatError) as caught:
        load_rules("linux", defaults_dir=directory)
    assert "引用符" in str(caught.value) and "真偽値" in str(caught.value) and "command" in str(caught.value)
    # 引用符で書けば、yes は終わらない形として働く
    assert Mark.NEVER_ENDS in run("yes").marks


@pytest.mark.parametrize("text", ["version: 1\n  bad: [", "- a\n- b\n", "just a string", "", "version: 1\nread: [\n"])
def test_broken_yaml_and_a_top_level_that_is_not_a_mapping_are_startup_errors(tmp_path, text):
    directory = copy_defaults(tmp_path)
    (directory / "linux.yaml").write_text(text, encoding="utf-8")
    with pytest.raises(RuleFormatError):
        load_rules("linux", defaults_dir=directory)


def test_a_missing_default_file_is_a_startup_error(tmp_path):
    directory = copy_defaults(tmp_path)
    (directory / "linux.yaml").unlink()
    with pytest.raises(RuleFormatError) as caught:
        load_rules("linux", defaults_dir=directory)
    assert "読めません" in str(caught.value)


def test_an_os_without_a_list_yet_is_an_error():
    with pytest.raises(RuleFormatError) as caught:
        load_rules("nx-os")
    assert "この OS の一覧はまだありません" in str(caught.value)


def test_the_loader_reads_with_safe_load_only_and_imports_yaml_lazily():
    source = (ROOT / "src" / "commandpilot" / "safety" / "classify" / "loader.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    assert "yaml.safe_load" in source
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "yaml":
            assert node.attr == "safe_load", node.attr
    top_level_imports = [n for n in tree.body if isinstance(n, (ast.Import, ast.ImportFrom))]
    assert not any(
        (isinstance(n, ast.Import) and any(a.name.split(".")[0] == "yaml" for a in n.names))
        or (isinstance(n, ast.ImportFrom) and (n.module or "").split(".")[0] == "yaml")
        for n in top_level_imports
    )


def test_a_yaml_tag_that_would_build_an_object_is_refused(tmp_path):
    directory = copy_defaults(tmp_path)
    (directory / "linux.yaml").write_text("version: 1\nread: !!python/object/apply:os.system ['id']\n", encoding="utf-8")
    with pytest.raises(RuleFormatError):
        load_rules("linux", defaults_dir=directory)


def test_the_results_are_frozen_values():
    result = run("ls")
    with pytest.raises(FrozenInstanceError):
        result.category = Category.DANGER  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        default_rules().os_kind = "x"  # type: ignore[misc]
    assert isinstance(result.marks, tuple) and isinstance(result.reasons, tuple)
    hash(result)  # 凍った dataclass（中身も tuple）なので、ハッシュできる
    with pytest.raises(FrozenInstanceError):
        default_rules().read[0].note = "x"  # type: ignore[misc]


def test_the_same_input_gives_the_same_result():
    for line in ("ls; reboot", "cat /etc/shadow | head", "tail -f x", "ip link set eth0 down", "ls $(id)"):
        assert run(line) == run(line)
        assert load_rules("linux") == load_rules("linux")


_PROGRAM = """
import json, sys
sys.path.insert(0, "src")
from commandpilot.safety.classify import classify, load_rules, ManagementPath
rules = load_rules("linux")
lines = json.loads(sys.argv[1])
known = ManagementPath(known=True, interface="eth0", addresses=("192.0.2.10",), gateway="192.0.2.254")
print(json.dumps([[classify(l, rules=rules).to_dict(), classify(l, rules=rules, management=known).to_dict()] for l in lines], ensure_ascii=False, sort_keys=True))
"""
_LINES = [
    "ls; reboot", "cat /etc/shadow | head", "tail -f x", "ip link set eth0 down", "ls $(id)", "curl -T f https://192.0.2.5/",
    "sudo -n systemctl restart sshd", "find / -exec rm {} \\;", "kubectl config view --raw", "vmstat 1", "docker stats",
    "awk '$3 > 5' f", "sed -n 'w x' f", "cat /etc/{shadow,passwd}", "timeout 5 tcpdump -c 5", "journalctl -f",
]


def test_the_result_is_the_same_in_two_processes_with_different_hash_seeds():
    outputs = []
    for seed in ("1", "2", "random"):
        env = {**os.environ, "PYTHONHASHSEED": seed}
        done = subprocess.run([sys.executable, "-c", _PROGRAM, json.dumps(_LINES)], cwd=ROOT, env=env, capture_output=True, text=True, timeout=120)
        assert done.returncode == 0, done.stderr
        outputs.append(done.stdout)
    assert outputs[0] == outputs[1] == outputs[2]
    assert len(json.loads(outputs[0])) == len(_LINES)


def test_every_reason_names_a_source_a_section_and_a_text():
    for line in ("ls", "rm -rf /", "tail -f x", "cat /etc/shadow", "curl https://192.0.2.1/", "ip link set eth0 down", "foo"):
        result = run(line)
        assert result.reasons, line
        for reason in result.reasons:
            assert reason.source and reason.section and reason.item and reason.text


def test_the_reason_of_a_list_hit_names_the_list_and_the_entry():
    result = run("sed -n '1p' f")
    reason = next(r for r in result.reasons if r.section == "参照系")
    assert reason.source == "linux.yaml" and reason.item == "sed" and "参照系の一覧" in reason.text
    result = run("rm -rf /tmp/x")
    reason = next(r for r in result.reasons if r.section == "危険")
    assert reason.source == "linux.yaml" and reason.item == "rm"
    result = run("df -h | grep x")
    assert any(r.section == "パイプの右に許す道具" and r.source == "common.yaml" and r.item == "grep・egrep・fgrep" for r in result.reasons)
