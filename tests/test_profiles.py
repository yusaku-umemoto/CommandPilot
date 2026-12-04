"""profiles（ADR-0021 決定1。REQ-38）：profiles/linux.toml の値と、profiles/loader.py の読み込み・誤り。

値はすべて架空。流れ・部品を import しないこと、配布物に toml が入ることも確かめる。
"""

from __future__ import annotations

import ast
import tomllib
from pathlib import Path

import pytest

from commandpilot.profiles import loader
from commandpilot.profiles.loader import KEYS, MAX_BATCH_SIZE, Profile, ProfileError, load_profile, parse_profile
from commandpilot.safety.classify import Category, classify, load_rules

ROOT = Path(__file__).resolve().parent.parent
PROFILES_DIR = ROOT / "src" / "commandpilot" / "profiles"
GOOD = 'batch_size = 3\nmax_rounds = 15\nsend_mode = "prompt"\nbase_info = ["hostname", "uname -a"]\n'


def good(**replace: str) -> str:
    """GOOD の1項目を差し替えた TOML（値は TOML の書き方のまま）。"""
    lines = {line.split(" = ")[0]: line for line in GOOD.splitlines()}
    for key, value in replace.items():
        lines[key] = f"{key} = {value}"
    return "\n".join(lines.values()) + "\n"


# --- linux.toml の値 ---


def test_linux_profile_values():
    profile = load_profile("linux")
    assert profile == Profile(
        name="linux", batch_size=3, max_rounds=15, send_mode="prompt",
        base_info=("hostname", "uname -a", "cat /etc/os-release"),  # REQ-77：機器を見分ける情報だけ
    )


def test_linux_toml_has_only_the_four_known_keys():
    assert sorted(tomllib.loads((PROFILES_DIR / "linux.toml").read_text(encoding="utf-8"))) == sorted(KEYS)
    assert KEYS == ("batch_size", "max_rounds", "send_mode", "base_info")


def test_every_base_info_command_is_a_plain_read_without_marks_or_opaque():
    rules = load_rules("linux")
    for command in load_profile("linux").base_info:
        result = classify(command, rules=rules)
        assert result.category is Category.READ, command
        assert result.marks == () and result.opaque is False and result.judge_eligible is False, command


# --- cisco-ios.toml の値（REQ-48）---


def test_cisco_ios_profile_values_and_the_other_values_are_the_same_as_linux():
    cisco, linux = load_profile("cisco-ios"), load_profile("linux")
    assert cisco == Profile(
        name="cisco-ios", batch_size=3, max_rounds=15, send_mode="prompt",
        base_info=("terminal length 0", "show version"),  # REQ-77：機器を見分ける情報だけ
    )
    assert (cisco.batch_size, cisco.max_rounds, cisco.send_mode) == (linux.batch_size, linux.max_rounds, linux.send_mode)


def test_cisco_ios_toml_has_only_the_four_known_keys():
    assert sorted(tomllib.loads((PROFILES_DIR / "cisco-ios.toml").read_text(encoding="utf-8"))) == sorted(KEYS)


def test_every_cisco_ios_base_info_command_is_a_plain_read_without_marks_or_opaque():
    rules = load_rules("cisco-ios")
    for command in load_profile("cisco-ios").base_info:
        result = classify(command, rules=rules)
        assert result.category is Category.READ, command
        assert result.marks == () and result.opaque is False and result.judge_eligible is False, command


def test_every_machine_the_settings_know_has_a_profile_and_a_list():
    from commandpilot.settings.devices import model

    for platform in model.PLATFORMS:
        assert load_profile(platform).name == platform
        assert load_rules(platform).os_kind == platform


def test_base_info_fits_the_batch_and_round_rules():
    profile = load_profile("linux")
    assert 1 <= profile.batch_size <= MAX_BATCH_SIZE and profile.max_rounds >= 1
    assert len(set(profile.base_info)) == len(profile.base_info)


# --- 読み込み ---


def test_parse_profile_reads_a_good_text_and_strips_the_commands():
    profile = parse_profile("linux", good(base_info='["  hostname  ", "uptime"]'))
    assert profile.base_info == ("hostname", "uptime") and profile.name == "linux"


def test_load_profile_reads_a_file_from_a_given_directory(tmp_path: Path):
    (tmp_path / "other.toml").write_text(GOOD, encoding="utf-8")
    assert load_profile("other", directory=tmp_path).base_info == ("hostname", "uname -a")


# --- 誤り（場所つき） ---


def error_of(text: str) -> ProfileError:
    with pytest.raises(ProfileError) as caught:
        parse_profile("linux", text)
    return caught.value


def test_an_unknown_key_is_an_error_with_its_place():
    exc = error_of(GOOD + "fragments_extra = []\n")
    assert exc.file == "linux.toml" and exc.location == "fragments_extra" and "知らない項目" in exc.message
    assert "linux.toml: fragments_extra:" in str(exc)


@pytest.mark.parametrize("key", list(KEYS))
def test_a_missing_key_is_an_error_with_its_place(key: str):
    text = "\n".join(line for line in GOOD.splitlines() if not line.startswith(key)) + "\n"
    exc = error_of(text)
    assert exc.location == key and "ありません" in exc.message


@pytest.mark.parametrize(
    ("replace", "place"),
    [
        ({"batch_size": '"3"'}, "batch_size"),
        ({"batch_size": "true"}, "batch_size"),
        ({"batch_size": "2.5"}, "batch_size"),
        ({"batch_size": "0"}, "batch_size"),
        ({"batch_size": "-1"}, "batch_size"),
        ({"batch_size": str(MAX_BATCH_SIZE + 1)}, "batch_size"),
        ({"max_rounds": '"15"'}, "max_rounds"),
        ({"max_rounds": "false"}, "max_rounds"),
        ({"max_rounds": "0"}, "max_rounds"),
        ({"max_rounds": "-5"}, "max_rounds"),
        ({"send_mode": '"wait"'}, "send_mode"),
        ({"send_mode": '"continuous"'}, "send_mode"),
        ({"send_mode": "1"}, "send_mode"),
        ({"base_info": "[]"}, "base_info"),
        ({"base_info": '"hostname"'}, "base_info"),
        ({"base_info": "[1]"}, "base_info の1番目"),
        ({"base_info": '["hostname", ""]'}, "base_info の2番目"),
        ({"base_info": '["hostname", "   "]'}, "base_info の2番目"),
        ({"base_info": '["ls\\nrm -rf /"]'}, "base_info の1番目"),
        ({"base_info": '["ls\\r"]'}, "base_info の1番目"),
        ({"base_info": '["ls\\u001b[0m"]'}, "base_info の1番目"),
    ],
)
def test_a_bad_value_is_an_error_with_its_place(replace: dict[str, str], place: str):
    assert error_of(good(**replace)).location == place


@pytest.mark.parametrize("value", [1, MAX_BATCH_SIZE])
def test_the_edges_of_batch_size_are_accepted(value: int):
    assert parse_profile("linux", good(batch_size=str(value))).batch_size == value


def test_a_text_that_is_not_toml_is_an_error():
    exc = error_of("batch_size = = 3\n")
    assert exc.location == "" and "TOML" in exc.message


@pytest.mark.parametrize("name", ["../x", "a/b", "Linux", "", "linux.toml", "a b"])
def test_a_name_that_breaks_the_rule_is_refused_without_reading(name: str, tmp_path: Path):
    with pytest.raises(ProfileError) as caught:
        load_profile(name, directory=tmp_path)
    assert "英小文字" in caught.value.message


def test_a_missing_file_is_an_error(tmp_path: Path):
    with pytest.raises(ProfileError) as caught:
        load_profile("nothing", directory=tmp_path)
    assert caught.value.file == "nothing.toml" and "ありません" in caught.value.message


def test_a_file_that_is_not_utf8_is_an_error(tmp_path: Path):
    (tmp_path / "bad.toml").write_bytes(b"\xff\xfe\x00")
    with pytest.raises(ProfileError):
        load_profile("bad", directory=tmp_path)


def test_a_profile_cannot_be_read_from_a_name_with_a_path_even_if_the_file_exists(tmp_path: Path):
    (tmp_path / "outside.toml").write_text(GOOD, encoding="utf-8")
    inner = tmp_path / "inner"
    inner.mkdir()
    with pytest.raises(ProfileError):
        load_profile("../outside", directory=inner)


# --- 配布物・依存の向き ---


def test_the_profile_toml_is_inside_the_package_like_the_other_data_files():
    """配布物への含め方：pyproject.toml に package-data は置かない（tests/test_project.py が見張る）。profiles/*.toml は、分類の一覧（safety/rules/*.yaml）・
    部品の指示文と同じく、パッケージ（src/commandpilot）の中の読み物として置く。凍結する配布物への取り込みは、それらと同じ1か所（ADR-0005）で決める。"""
    data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert "package-data" not in data.get("tool", {}).get("setuptools", {})
    package = ROOT / "src" / "commandpilot"
    assert (package / "profiles" / "linux.toml").is_file() and (package / "safety" / "rules" / "linux.yaml").is_file()


def test_the_profiles_folder_has_the_toml_the_loader_reads():
    assert loader.PROFILES_DIR == PROFILES_DIR and (PROFILES_DIR / "linux.toml").is_file()


def test_profiles_do_not_import_flows_parts_or_other_layers():
    forbidden = ("flows", "parts", "tools", "llm", "safety", "terminal", "tasks", "gui", "cli", "settings", "pilot_call")
    for path in sorted(PROFILES_DIR.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            names: list[str] = []
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [node.module or ""]
                if node.level:
                    names = [f"commandpilot.{node.module or ''}"]
            for name in names:
                parts = name.split(".")
                assert not (parts[0] == "commandpilot" and len(parts) > 1 and parts[1] in forbidden), f"{path.name}: {name}"
