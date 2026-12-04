"""UnisonPilot（ConvoyPilot の写し 2e09088）の danger-common.yaml から写したデータが、写し元と同じ値であること（ADR-0003・ADR-0014 決定5。REQ-36）。

写したのは words（危険の語）・pipe_words（パイプの右の語）・url_schemes（外への送信の URL の形）の3つの並びだけ。コードは写していない。
words は、共通・Linux の分類には使わない（決定者の決定 2026-11-17。ネットワーク機器の一覧の依頼書で使う）。
"""

from __future__ import annotations

import tomllib
from pathlib import Path

import pytest
import yaml

from commandpilot.safety.classify import load_rules
from tests.dev_tree import dev_tree_only
from tests.safety.classify.support import EXTERNAL, R, default_rules, run

ROOT = Path(__file__).resolve().parents[3]
SOURCE = ROOT / "third_party_src" / "convoypilot-2e09088" / "src" / "convoypilot" / "core" / "approval" / "danger-common.yaml"
DEST = ROOT / "src" / "commandpilot" / "safety" / "rules" / "common.yaml"
MANIFEST = tomllib.loads((ROOT / "vendor.toml").read_text(encoding="utf-8"))
PART = next(part for part in MANIFEST["part"] if part["name"] == "convoypilot-danger-common")


def _source() -> dict:
    return yaml.safe_load(SOURCE.read_text(encoding="utf-8"))


def _copied() -> dict:
    return yaml.safe_load(DEST.read_text(encoding="utf-8"))["unisonpilot"]


@dev_tree_only
@pytest.mark.parametrize("key", ["words", "pipe_words", "url_schemes"])
def test_each_copied_list_has_the_same_values_as_the_source(key):
    """写し元は読み込むと各並びを重複を除いて昇順にする。写し先は並びのまま持つので、同じ値（並べ替えて同じ）であることを確かめる。"""
    source, copied = _source()[key], _copied()[key]
    assert sorted(set(source)) == sorted(copied)
    assert len(copied) == len(set(copied))
    assert copied, key


@dev_tree_only
def test_the_source_has_only_the_three_lists():
    assert set(_source()) == {"words", "pipe_words", "url_schemes"}
    assert set(_copied()) == {"words", "pipe_words", "url_schemes"}


def test_the_values_the_request_names_are_there():
    copied = _copied()
    assert set(copied["url_schemes"]) == {"ftp:", "http:", "https:", "rcp:", "scp:", "sftp:", "tftp:"}
    assert set(copied["pipe_words"]) == {"append", "redirect", "tee"}
    assert {"clear", "copy", "write", "delete"} <= set(copied["words"])


@dev_tree_only
def test_the_loaded_rules_hold_the_copied_values():
    rules = default_rules()
    assert sorted({scheme for scheme, _ in rules.url_schemes}) == sorted(_source()["url_schemes"])
    assert sorted(rules.pipe_words) == sorted(_source()["pipe_words"])
    assert sorted(rules.unisonpilot_words) == sorted(_source()["words"])
    assert {source for _, source in rules.url_schemes} == {"common.yaml"}


@dev_tree_only
def test_the_danger_words_are_not_used_by_common_or_linux():
    """決定者の決定1：clear・copy・write などの語は、ネットワーク機器の一覧にだけ入れる（Linux では clear や copy を含むパスを誤って止めるため）。"""
    rules = default_rules()
    words = set(_source()["words"])
    # 語をそのままコマンド名にした危険の項目（条件なし）が無い。install は coreutils のコマンドで、書き先が危険なときだけ当たる（条件つき）
    plain = [entry for entry in rules.danger if not (entry.check or entry.with_any or entry.without or entry.subcommands or entry.args_any)]
    assert not {name for entry in plain for name in entry.commands} & words
    for line in ("ls /opt/clear-cache /usr/share/copy", "cat /var/log/delete.log", "grep write /var/log/syslog", "echo clear copy write delete erase format install reload configure debug",
                 "grep -r reload /etc/nginx"):
        result = run(line)
        assert result.category is R, (line, [r.text for r in result.reasons])
        assert result.marks == (), line


@dev_tree_only
def test_the_source_copy_in_third_party_src_is_untouched():
    text = SOURCE.read_text(encoding="utf-8")
    assert "commandpilot" not in text.lower()
    assert "version:" not in text  # 写し先に足した version などが写し元に混じっていない
    assert "pipe_filters" not in text


def test_the_part_is_recorded_in_vendor_toml_and_notice():
    assert PART["owner"] == "ConvoyPilot" and PART["commit"] == "2e09088" and PART["license"] == "Apache-2.0"
    assert PART["dest"] == "src/commandpilot/safety/rules/"
    assert "danger-common.yaml" in PART["source"]
    text = "\n".join(PART["local_changes"])
    for word in ("データだけ", "words", "pipe_words", "url_schemes", "version: 1", "pipe_filters", "決定者の決定", "ネットワーク機器の一覧", "説明の文は書き直した"):
        assert word in text, word
    assert PART["contract_tests"] == ["tests/vendor/convoypilot_danger_common/test_danger_common.py"]
    notice = (ROOT / "NOTICE").read_text(encoding="utf-8")
    assert "src/commandpilot/safety/rules/common.yaml" in notice and "danger-common.yaml" in notice and "2e09088" in notice


@dev_tree_only
def test_the_url_forms_work_through_the_copied_data():
    for scheme in _source()["url_schemes"]:
        assert EXTERNAL in run(f"echo {scheme}//192.0.2.1/").marks


def test_the_copied_values_are_read_with_the_default_loader(tmp_path):
    import shutil

    rules_dir = tmp_path / "rules"
    rules_dir.mkdir()
    for name in ("common.yaml", "linux.yaml"):
        shutil.copy(DEST.parent / name, rules_dir / name)
    assert load_rules("linux", defaults_dir=rules_dir).url_schemes == default_rules().url_schemes
