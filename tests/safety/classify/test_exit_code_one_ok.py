"""終了コード1を想定どおりとする一覧（ADR-0013 決定2。REQ-37）：機種の一覧に ``exit_code_one_ok`` として置く。読み込みの形と、利用者は足せないこと。"""

from __future__ import annotations

import pytest

from commandpilot.safety.classify import RuleFormatError, exit_one_is_expected, load_rules
from tests.safety.classify.support import default_rules, write_user_rules
from tests.safety.classify.test_rules_format import copy_defaults


def test_the_linux_list_has_the_five_commands():
    rules = default_rules()
    names = [command for entry in rules.exit_code_one_ok for command in entry.commands]
    assert sorted(names) == sorted(["grep", "diff", "test", "[", "cmp"])
    assert {entry.section for entry in rules.exit_code_one_ok} == {"exit_code_one_ok"}


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ("grep x f", True), ("diff a b", True), ("test -f x", True), ("[ -f x ]", True), ("cmp a b", True),
        ("ls", False), ("egrep x f", False), ("zgrep x f", False), ("[[ -f x ]]", False), ("grep x f ; ls", False),
    ],
)
def test_exit_one_is_expected_for_the_listed_commands_only(line, expected):
    assert exit_one_is_expected(line, rules=default_rules()) is expected


def test_without_the_list_nothing_is_expected():
    from dataclasses import replace

    assert exit_one_is_expected("grep x f", rules=replace(default_rules(), exit_code_one_ok=())) is False


def test_the_list_is_read_from_a_copy_in_tmp_and_can_be_edited_there(tmp_path):
    directory = copy_defaults(tmp_path)
    assert load_rules("linux", defaults_dir=directory).exit_code_one_ok  # 読める
    (tmp_path / "b").mkdir()
    broken = copy_defaults(tmp_path / "b", linux_yaml=("  - {command: grep, note", "  - {command: grep, oops: 1, note"))
    with pytest.raises(RuleFormatError) as caught:
        load_rules("linux", defaults_dir=broken)
    assert "exit_code_one_ok" in str(caught.value) and "知らない項目" in str(caught.value)


def test_a_wrong_shape_in_the_list_is_a_startup_error(tmp_path):
    directory = copy_defaults(tmp_path, linux_yaml=("exit_code_one_ok:\n  - {command: grep", "exit_code_one_ok:\n  - {commandx: grep"))
    with pytest.raises(RuleFormatError) as caught:
        load_rules("linux", defaults_dir=directory)
    assert "exit_code_one_ok" in str(caught.value)


def test_the_common_file_does_not_know_this_item(tmp_path):
    directory = copy_defaults(tmp_path, common_yaml=("version: 1\n", "version: 1\nexit_code_one_ok:\n  - {command: grep}\n"))
    with pytest.raises(RuleFormatError) as caught:
        load_rules("linux", defaults_dir=directory)
    assert caught.value.file == "common.yaml" and "知らない項目" in str(caught.value) and "exit_code_one_ok" in str(caught.value)


@pytest.mark.parametrize("name", ["linux.yaml", "common.yaml"])
def test_a_user_file_cannot_add_to_the_list_and_has_no_effect(tmp_path, name):
    directory = tmp_path / "user-rules"
    write_user_rules(directory, name, "version: 1\nexit_code_one_ok:\n  - {command: ls}\n")
    rules = load_rules("linux", user_rules_dir=directory)
    assert len(rules.user_errors) == 1
    error = rules.user_errors[0]
    assert error.file == f"user-rules/{name}" and "exit_code_one_ok" in error.location and "追加できません" in error.message
    assert exit_one_is_expected("ls", rules=rules) is False  # 効かない
    assert rules.exit_code_one_ok == default_rules().exit_code_one_ok  # 既定の一覧は効いたまま
    assert exit_one_is_expected("grep x f", rules=rules) is True


def test_a_user_file_with_both_a_valid_danger_entry_and_the_list_is_rejected_as_a_whole(tmp_path):
    directory = tmp_path / "user-rules"
    write_user_rules(directory, "linux.yaml", "version: 1\ndanger:\n  - {command: wipe-tool}\nexit_code_one_ok:\n  - {command: ls}\n")
    rules = load_rules("linux", user_rules_dir=directory)
    assert rules.user_errors and not any("wipe-tool" in entry.label for entry in rules.danger)
