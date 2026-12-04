"""pyproject.toml の設定を確かめる。"""

from __future__ import annotations

import tomllib
from pathlib import Path

import commandpilot
from tests.dev_tree import dev_tree_only

ROOT = Path(__file__).resolve().parent.parent
PYPROJECT = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))


def test_only_commandpilot_cli_entry_point():
    assert PYPROJECT["project"]["scripts"] == {"commandpilot-cli": "commandpilot.cli.main:main"}


def test_testpaths_are_the_tests_folder_only():
    assert PYPROJECT["tool"]["pytest"]["ini_options"]["testpaths"] == ["tests"]


@dev_tree_only
def test_the_prototype_folder_is_kept_apart_from_the_tests():
    assert (ROOT / "prototype" / "README.md").is_file()
    assert (ROOT / "prototype" / "src" / "commandpilot").is_dir()
    assert (ROOT / "prototype" / "tests").is_dir()


def test_version_matches_code():
    # REQ-89：版は src/commandpilot/__init__.py の1か所だけ。pyproject は dynamic で読む（tests/test_update_req89.py も確かめる）
    assert "version" not in PYPROJECT["project"] and "version" in PYPROJECT["project"]["dynamic"]
    assert PYPROJECT["tool"]["setuptools"]["dynamic"]["version"]["attr"] == "commandpilot.__version__"


def test_llm_dependencies_are_declared():
    """REQ-02：openai（bearer 認証の接続）と keyring（API キーの保管庫）は必須の依存。truststore は足さない。"""
    names = [dep.split(">")[0].split("=")[0].split("<")[0].strip() for dep in PYPROJECT["project"]["dependencies"]]
    assert "openai" in names and "keyring" in names
    assert "truststore" not in names
    # openai の版の範囲は、写し元の DriftPilot の pyproject と同じ（決定者の指示）。Responses 非対応の古い版は許さない
    spec = next(dep for dep in PYPROJECT["project"]["dependencies"] if dep.startswith("openai"))
    assert spec.replace(" ", "") == "openai>=3.31,<4"
    assert not any("truststore" in dep for group in PYPROJECT["project"].get("optional-dependencies", {}).values() for dep in group)


def test_pydantic_is_a_declared_dependency():
    """REQ-04：部品の入出力の型と関所の答えの型を、同じ1つの正本（pydantic のモデル）にする。"""
    spec = next(dep for dep in PYPROJECT["project"]["dependencies"] if dep.startswith("pydantic"))
    assert spec.replace(" ", "") == "pydantic>=2.10,<3"


def test_pyte_is_a_declared_dependency_pinned_to_the_tested_version():
    """REQ-12：見えない画面の pyte は改造せず、試しで確かめた版（0.8.2）に固定する（ADR-0009、ADR-0002 決定4）。"""
    specs = [dep for dep in PYPROJECT["project"]["dependencies"] if dep.split("=")[0].split(">")[0].split("<")[0].strip() == "pyte"]
    assert [spec.replace(" ", "") for spec in specs] == ["pyte==0.8.2"]


def test_openpyxl_is_a_declared_dependency():
    """REQ-16：機器一覧の取り込みで Excel（.xlsx）を読むために openpyxl を使う。"""
    specs = [dep for dep in PYPROJECT["project"]["dependencies"] if dep.split("=")[0].split(">")[0].split("<")[0].strip() == "openpyxl"]
    assert [spec.replace(" ", "") for spec in specs] == ["openpyxl>=3.1,<4"]


def test_prototype_package_data_removed():
    assert "package-data" not in PYPROJECT.get("tool", {}).get("setuptools", {})
