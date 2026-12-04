"""UnisonPilot（bc5574b）の read-common.yaml から写したデータが、写し元と同じ値であること（ADR-0003・ADR-0030 決定6。REQ-47）。

写したのは words・pipe_words・session_lines・heavy の4つの並びだけ。コードは写していない。縮めた形の当て方は CommandPilot の照らし方（network.py）に書いた。
"""

from __future__ import annotations

import hashlib
import tomllib
from pathlib import Path

import pytest
import yaml

from commandpilot.safety.classify import load_rules
from tests.dev_tree import dev_tree_only

ROOT = Path(__file__).resolve().parents[3]
MATERIAL = ROOT / "third_party_src" / "unisonpilot-bc5574b"
SOURCE = MATERIAL / "src" / "unisonpilot" / "core" / "approval" / "read-common.yaml"
DEST = ROOT / "src" / "commandpilot" / "safety" / "rules" / "cisco-ios.yaml"
MANIFEST = tomllib.loads((ROOT / "vendor.toml").read_text(encoding="utf-8"))
PART = next(part for part in MANIFEST["part"] if part["name"] == "unisonpilot-read-common")
# bc5574b の src/unisonpilot/core/approval/read-common.yaml の SHA-256（git show bc5574b:<パス> の内容）
SOURCE_SHA256 = "d3f4587049a2a9a94e5fa9e454714dbe97d8240c6834cf6282808736e1c7bcb6"
KEYS = ("words", "pipe_words", "session_lines", "heavy")


def _source() -> dict:
    return yaml.safe_load(SOURCE.read_text(encoding="utf-8"))


def _copied() -> dict:
    return yaml.safe_load(DEST.read_text(encoding="utf-8"))["unisonpilot_read"]


@dev_tree_only
@pytest.mark.parametrize("key", KEYS)
def test_each_copied_list_has_the_same_values_as_the_source(key):
    """写し元は読み込むと各並びを重複を除いて昇順にする。写し先は並びのまま持つので、同じ値（並べ替えて同じ）であることを確かめる。"""
    source, copied = _source()[key], _copied()[key]
    assert sorted(set(source)) == sorted(copied)
    assert len(copied) == len(set(copied))
    assert copied, key


@dev_tree_only
def test_the_source_and_the_copy_have_only_the_four_lists():
    assert set(_source()) == set(KEYS)
    assert set(_copied()) == set(KEYS)


def test_the_values_the_request_names_are_there():
    copied = _copied()
    assert set(copied["words"]) == {"display", "show"}
    assert set(copied["pipe_words"]) == {"begin", "exclude", "include", "section"}
    assert "terminal length 0" in copied["session_lines"]
    assert set(copied["heavy"]) == {"show tech", "show tech-support"}


@dev_tree_only
def test_the_loaded_rules_hold_the_copied_values():
    network = load_rules("cisco-ios").network
    assert network is not None
    source = _source()
    assert sorted(network.read_words) == sorted(source["words"])
    assert sorted(network.read_pipe_words) == sorted(source["pipe_words"])
    assert sorted(network.session_lines) == sorted(source["session_lines"])
    assert sorted(network.heavy) == sorted(source["heavy"])


@dev_tree_only
def test_the_material_is_the_same_file_as_bc5574b_so_the_source_was_not_edited():
    assert hashlib.sha256(SOURCE.read_bytes()).hexdigest() == SOURCE_SHA256


@dev_tree_only
def test_the_material_has_the_license_and_notice_and_a_readme():
    assert "Apache License" in (MATERIAL / "LICENSE").read_text(encoding="utf-8")
    assert "UnisonPilot" in (MATERIAL / "NOTICE").read_text(encoding="utf-8")
    readme = (MATERIAL / "README.md").read_text(encoding="utf-8")
    for word in ("bc5574b", "直さない", "import しない", "置き換え"):
        assert word in readme, word


@dev_tree_only
def test_the_source_copy_has_nothing_the_destination_added():
    text = SOURCE.read_text(encoding="utf-8")
    assert "commandpilot" not in text.lower()
    assert "version:" not in text and "unisonpilot_read" not in text
    assert "danger" not in text and "change" not in text


def test_the_part_is_recorded_in_vendor_toml_and_notice():
    assert PART["owner"] == "UnisonPilot" and PART["commit"] == "bc5574b" and PART["license"] == "Apache-2.0"
    assert PART["dest"] == "src/commandpilot/safety/rules/"
    assert "read-common.yaml" in PART["source"]
    text = "\n".join(PART["local_changes"])
    for word in ("データだけ", "unisonpilot_read", "説明の文を書き直した", "昇順のまま", "当て方を縮めた形にも広げた（決定者の決定 2026-11-18）",
                 "network.py", "照らし方のコードは写していない"):
        assert word in text, word
    assert PART["contract_tests"] == ["tests/vendor/unisonpilot_read_common/test_read_common.py"]
    notice = (ROOT / "NOTICE").read_text(encoding="utf-8")
    assert "cisco-ios.yaml" in notice and "read-common.yaml" in notice and "bc5574b" in notice
