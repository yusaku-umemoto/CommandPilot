"""REQ-99：使い方の説明（guide）の事実がコードと合っていること・配る形（spec・check_dist）が guide を入れること・guide の無い配る物は check_dist が止まること。

新しい ``guide/ja/basics.md`` の値（変数・端末ログの保存先とファイル名の形式・表示・接続の既定値）は、コードの値から書いた。コードの値を変えたら、ここが落ちて気づく。
値はすべて架空。偽の ZIP は一時フォルダに作る。
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

from commandpilot.parts import app_ops
from commandpilot.settings import config
from commandpilot.settings.paths import LOG_DIR_NAME
from commandpilot.settings.registered import model as registered_model
from commandpilot.terminal.logs import naming
from tests.packaging_support import ROOT, load
from tests.test_packaging_req68 import APP, mac_files, run_check, windows_files

rc = load("release_common.py", "release_common")
check_dist = load("check_dist.py")

GUIDE = ROOT / "guide" / "ja"
BASICS = (GUIDE / "basics.md").read_text(encoding="utf-8")
SETTINGS = (GUIDE / "settings.md").read_text(encoding="utf-8")


def section(text: str, heading: str) -> str:
    """見出し（## ...）から次の ## の手前まで。"""
    match = re.search(rf"^## {re.escape(heading)}\n(.*?)(?=^## |\Z)", text, re.DOTALL | re.MULTILINE)
    assert match is not None, heading
    return match.group(1)


# ---- guide の事実（コードの値と同じ） ----


def test_the_registered_command_variables_and_limits_match_the_code():
    part = section(BASICS, "登録コマンド")
    assert registered_model.VAR_DEVICE in part and registered_model.VAR_HOST in part
    assert "`{{host}}` は、機器一覧に登録した機器のホスト" in part  # {{host}} は機器のホストに置き換わる、と書いてある
    assert f"{registered_model.MAX_NAME_CHARS} 文字" in part and f"{registered_model.MAX_BODY_LINES} 行" in part
    for mode in registered_model.MODES:
        assert f"`{mode}`" in part, mode
    assert "commands.toml" in part and "devices.json" in part


def test_the_log_facts_match_the_code():
    part = section(BASICS, "端末ログ")
    assert LOG_DIR_NAME == "logs" and f"`{LOG_DIR_NAME}` フォルダ" in part
    assert f"`{naming.DEFAULT_NAME_FORMAT}`" in part
    for mark in naming.NAME_PLACEHOLDERS:
        assert f"`{mark}`" in part, mark
    assert f"{naming.MAX_FORMAT_CHARS} 文字" in part
    assert naming.RAW_SUFFIX in part and naming.EVENTS_SUFFIX in part
    assert config.Comfort().terminal_log_name_format == naming.DEFAULT_NAME_FORMAT
    assert "次の接続から" in part


def test_the_example_of_the_file_name_format_is_what_the_code_makes():
    from datetime import datetime

    now = datetime(2026, 12, 7, 9, 15, 30)
    assert naming.log_stem(now, "core-sw01", "192.0.2.11", "ssh") == "20261207-091530_core-sw01_ssh"  # basics.md の例
    assert naming.log_stem(now, "core-sw01", "192.0.2.11", "ssh", "%Y%m%d_{device}") == "20261207_core-sw01"


def test_the_display_facts_match_the_code():
    part = section(BASICS, "表示")
    assert "8〜48" in part and f"初めは {config.DEFAULT_FONT_SIZE}" in part
    assert config.check_font_size(8) == 8 and config.check_font_size(48) == 48
    for bad in (7, 49):
        with pytest.raises(config.ConfigError):
            config.check_font_size(bad)
    for scheme in app_ops.COLOR_SCHEME_VALUES:
        assert f"`{scheme}`" in part, scheme


def test_the_connect_default_facts_match_the_code():
    part = section(BASICS, "接続の既定値")
    for value in (*config.CONNECT_ENCODINGS, *config.CONNECT_ENTERS, *config.CONNECT_BACKSPACES):
        assert f"`{value}`" in part, value
    defaults = config.Comfort()
    for default in (defaults.default_encoding, defaults.default_enter, defaults.default_backspace):
        assert f"`{default}`（初め）" in part, default
    assert "次の新しい機器・次の接続から" in part and "AI からは変えられません" in part
    assert defaults.default_legacy_ssh is False


def test_the_guide_values_in_the_operation_table_are_the_ones_in_the_code():
    assert app_ops.ENCODING_VALUES == config.CONNECT_ENCODINGS and app_ops.ENTER_VALUES == config.CONNECT_ENTERS and app_ops.BACKSPACE_VALUES == config.CONNECT_BACKSPACES
    assert app_ops.MODE_VALUES == registered_model.MODES


def test_the_two_example_questions_have_their_answer_in_the_guide():
    """依頼書の例：「ログはどこに保存される？」「登録コマンドの {{host}} って何？」。答えになる文が、guide の文書にある（事前の質問の決定者の答え 2）。"""
    assert "データのフォルダの下の `logs` フォルダ" in BASICS
    assert "`{{host}}` は、機器一覧に登録した機器のホスト" in BASICS


def test_the_settings_guide_describes_the_new_operations_and_no_longer_says_they_cannot_be_asked():
    ai = section(SETTINGS, "AI の欄から頼めるアプリの操作")
    for word in ("設定の変更を頼む", "画面を開く案内", "使い方の質問", "［元に戻す］で戻せません", "依頼の文に書いた文字そのまま", "古い SSH の方式", "書かれていません"):
        assert word in ai, word
    assert "頼めない操作（切断・機器の登録や編集・設定やフォルダの変更" not in ai  # 古い「頼めない操作」の文は直した
    assert "機器の一覧・機器の出力・設定の値は送りません" in ai
    for name in app_ops.SCREENS.values():
        assert name.title  # 画面の一覧の名前は、表にある（文は ``tests/test_app_ops_req99.py`` が見る）


# ---- 配る形が guide を入れる ----


def test_the_guide_file_names_in_the_shared_values_are_the_files_in_the_repository():
    assert sorted(rc.GUIDE_FILES) == sorted(path.name for path in GUIDE.glob("*.md"))
    assert rc.GUIDE_PACKAGE_PATH == "commandpilot/guide/ja"


def test_the_spec_puts_the_guide_files_under_the_package_guide_folder():
    text = (ROOT / "packaging" / "commandpilot.spec").read_text(encoding="utf-8")
    ast.parse(text)
    assert 'ROOT / "guide" / "ja"' in text and "glob(\"*.md\")" in text and "rc.GUIDE_PACKAGE_PATH" in text


def test_the_guide_folder_the_app_reads_is_where_the_spec_puts_it():
    from commandpilot.flows import usage_guide

    assert usage_guide.package_guide_dir().as_posix().endswith(rc.GUIDE_PACKAGE_PATH)  # アプリは commandpilot/guide/ja から読む（spec が入れる所）


@pytest.mark.parametrize("platform, files", [("mac", mac_files), ("windows", windows_files)])
def test_a_distribution_with_the_guide_passes(tmp_path: Path, platform: str, files):
    assert run_check(tmp_path, platform, files()) == []


@pytest.mark.parametrize("platform, files, prefix", [
    ("mac", mac_files, f"{APP}.app/Contents/Resources/{rc.GUIDE_PACKAGE_PATH}/"),
    ("windows", windows_files, f"{APP}/_internal/{rc.GUIDE_PACKAGE_PATH}/"),
])
@pytest.mark.parametrize("name", rc.GUIDE_FILES)
def test_a_distribution_without_a_guide_file_stops_the_check(tmp_path: Path, platform: str, files, prefix: str, name: str):
    body = files()
    del body[f"{prefix}{name}"]
    problems = run_check(tmp_path, platform, body)
    assert any(name in problem and "使い方の説明" in problem for problem in problems), problems


@pytest.mark.parametrize("platform, files", [("mac", mac_files), ("windows", windows_files)])
def test_a_distribution_without_any_guide_stops_the_check_for_every_file(tmp_path: Path, platform: str, files):
    body = {name: value for name, value in files().items() if rc.GUIDE_PACKAGE_PATH not in name}
    problems = [problem for problem in run_check(tmp_path, platform, body) if "使い方の説明" in problem]
    assert len(problems) == len(rc.GUIDE_FILES)


def test_a_guide_in_the_wrong_folder_does_not_count(tmp_path: Path):
    body = {name.replace(rc.GUIDE_PACKAGE_PATH, "commandpilot/other"): value for name, value in windows_files().items()}
    assert any("使い方の説明" in problem for problem in run_check(tmp_path, "windows", body))
