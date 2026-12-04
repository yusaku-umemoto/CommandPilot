"""部品の枠のテストの共通の道具。見本の部品（tests/fixtures/parts/echo_summary）の置き場所と、一時フォルダへの写し。

見本はテスト専用で、製品の部品の置き場所（src/commandpilot/parts/）には置かない。値はすべて架空。
"""

from __future__ import annotations

import io
import json
import shutil
from pathlib import Path

from commandpilot.cli.main import main
from commandpilot.parts.spec import PartPlaces
from commandpilot.settings.paths import ENV_DATA

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
FIXTURE_PARTS = FIXTURES / "parts"
FIXTURE_FRAGMENTS = FIXTURES / "fragments"
FIXTURE_LOCK = FIXTURE_PARTS / "versions.lock"
PART = "echo_summary"
PART_FOLDER = FIXTURE_PARTS / PART
CASE01 = PART_FOLDER / "cases" / "case01.json"


def fixture_places() -> PartPlaces:
    """見本の置き場所（元のまま。書き換えない）。"""
    return PartPlaces(FIXTURE_PARTS, FIXTURE_FRAGMENTS, FIXTURE_LOCK)


def copy_places(root: Path) -> PartPlaces:
    """見本を一時フォルダへ写す（書き換えるテスト用）。ロックは部品のフォルダの隣（元と同じ並び）。"""
    ignore = shutil.ignore_patterns("__pycache__")
    parts = root / "parts"
    fragments = root / "fragments"
    shutil.copytree(FIXTURE_PARTS, parts, ignore=ignore)
    shutil.copytree(FIXTURE_FRAGMENTS, fragments, ignore=ignore)
    return PartPlaces(parts, fragments, parts / "versions.lock")


def run_cli(argv: list[str], data_root: Path, places: PartPlaces | None = None, *, environ: dict[str, str] | None = None):
    """commandpilot-cli を呼ぶ。(終了コード, 標準出力, 標準エラー)。データのフォルダは data_root（COMMANDPILOT_DATA）。"""
    out, err = io.StringIO(), io.StringIO()
    env = {ENV_DATA: str(data_root), **(environ or {})}
    code = main(argv, environ=env, stdout=out, stderr=err, part_places=places if places is not None else fixture_places())
    return code, out.getvalue(), err.getvalue()


def read_json(text: str) -> dict:
    return json.loads(text)
