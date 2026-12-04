"""設定の画面の CLI のパスの［確認］（gui/bridge.py の ``llm_cli_check``。中身は gui/llm_settings.py。REQ-81 件14・27）。画面は開かない。値は架空。

見る：偽の CLI の場所で版を出す／空欄なら PATH から探す／PATH に無くよくある入れ場所にあれば、その旨を添えて版を出す／
無い場所では人の言葉の案内（探した場所・直し方）／版が取れないとき／CLI でない形式は断る／プロファイルのファイルを書かない／
キーの環境変数を CLI に渡さない。
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from commandpilot.gui.ai_pane import AiHooks
from commandpilot.gui.bridge import PUBLIC_NAMES, Api
from commandpilot.llm import cli_locate
from commandpilot.settings.paths import Locations
from tests.conftest import FakeCli
from tests.gui.helpers import Rig

CLAUDE = "claude-code-cli"


def make_rig(tmp_path: Path, environ: dict[str, str]) -> tuple[Rig, Path]:
    root = tmp_path / "settings"
    locations = Locations(root, root / "config.toml", tmp_path / "data")
    rig = Rig(
        tmp_path, locations=locations, config_file=locations.config_file, profiles_file=root / "llm-profiles.json",
        ai_hooks=AiHooks(environ=environ, start_thread=False),
    )
    return rig, root


def named(folder: Path, name: str, *, stdout: str = "2.0.1 (Fake Code)\n", exit: int = 0) -> FakeCli:  # noqa: A002
    cli = FakeCli(folder)
    cli.set(stdout=stdout, exit=exit)
    target = folder / (name + (".cmd" if os.name == "nt" else ""))
    target.write_bytes(cli.path.read_bytes())
    target.chmod(0o755)
    return cli


def test_the_door_is_public_and_reached_from_the_api(tmp_path: Path):
    assert "llm_cli_check" in PUBLIC_NAMES and callable(Api.llm_cli_check)


def test_a_typed_place_gives_the_version_and_the_place(tmp_path: Path):
    rig, _ = make_rig(tmp_path, {"PATH": "/usr/bin"})
    try:
        cli = named(tmp_path / "tools", "claude")
        got = rig.api.llm_cli_check(CLAUDE, str(tmp_path / "tools" / "claude"))
        assert got["ok"] and got["cli_ok"] is True
        assert "使えます" in got["cli_line"] and "2.0.1 (Fake Code)" in got["cli_line"] and "claude" in got["cli_line"]
        assert cli.record()["args"] == ["--version"]
    finally:
        rig.close()


def test_an_empty_field_searches_path_and_says_so(tmp_path: Path):
    folder = tmp_path / "on-path"
    named(folder, "claude")
    rig, _ = make_rig(tmp_path, {"PATH": str(folder)})
    try:
        got = rig.api.llm_cli_check(CLAUDE, "")
        assert got["cli_ok"] is True and "2.0.1" in got["cli_line"] and "PATH にあります" in got["cli_line"]
    finally:
        rig.close()


def test_a_cli_only_in_a_common_place_is_found_and_the_line_says_it_is_not_on_path(tmp_path: Path, monkeypatch):
    folder = tmp_path / "local-bin"
    named(folder, "codex")
    monkeypatch.setattr(cli_locate, "common_dirs", lambda environ=None, platform=None: [folder])
    rig, _ = make_rig(tmp_path, {"PATH": "/usr/bin"})
    try:
        got = rig.api.llm_cli_check("codex-cli", "")
        assert got["cli_ok"] is True and "よくある入れ場所" in got["cli_line"] and "PATH には無く" in got["cli_line"]
    finally:
        rig.close()


def test_a_missing_cli_gets_a_plain_sentence_with_the_places_searched_and_what_to_do(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(cli_locate, "common_dirs", lambda environ=None, platform=None: [tmp_path / "a", tmp_path / "b"])
    rig, _ = make_rig(tmp_path, {"PATH": str(tmp_path / "empty")})
    try:
        got = rig.api.llm_cli_check(CLAUDE, "")
        assert got["ok"] and got["cli_ok"] is False
        line = got["cli_line"]
        assert "Claude Code CLI が見つかりません" in line and "PATH" in line and str(tmp_path / "a") in line and "［参照…］" in line
        assert "client_unavailable" not in line
        typed = rig.api.llm_cli_check(CLAUDE, str(tmp_path / "nowhere" / "claude"))
        assert typed["cli_ok"] is False and "入れた場所に Claude Code CLI が見つかりません" in typed["cli_line"] and "［参照…］" in typed["cli_line"]
    finally:
        rig.close()


def test_a_cli_whose_version_cannot_be_taken_says_so_and_why(tmp_path: Path):
    rig, _ = make_rig(tmp_path, {"PATH": "/usr/bin"})
    try:
        named(tmp_path / "broken", "claude", exit=2)
        got = rig.api.llm_cli_check(CLAUDE, str(tmp_path / "broken" / "claude"))
        assert got["cli_ok"] is False and "見つかりましたが、版を取得できませんでした" in got["cli_line"] and "2" in got["cli_line"]
    finally:
        rig.close()


def test_formats_other_than_the_cli_ones_and_odd_values_are_refused(tmp_path: Path):
    rig, _ = make_rig(tmp_path, {"PATH": "/usr/bin"})
    try:
        for fmt in ("chat-completions", "anthropic-messages", "custom-http-json", "", None, 3):
            got = rig.api.llm_cli_check(fmt, "/x/claude")
            assert got["ok"] is False and got["code"] == "not_cli", fmt
        odd = rig.api.llm_cli_check(CLAUDE, "/x/\nclaude")
        assert odd["cli_ok"] is False and "使えない文字" in odd["cli_line"]
        assert rig.api.llm_cli_check(CLAUDE, "x" * 5000)["cli_ok"] is False
        assert rig.api.llm_cli_check(CLAUDE, None)["ok"] is True  # 空欄と同じ扱い
    finally:
        rig.close()


def test_the_check_writes_no_profile_file_and_passes_no_key_to_the_cli(tmp_path: Path):
    environ = {"PATH": "/usr/bin", "OPENAI_API_KEY": "sk-TEST-1", "ANTHROPIC_API_KEY": "sk-TEST-2"}
    rig, root = make_rig(tmp_path, environ)
    try:
        cli = named(tmp_path / "tools", "claude")
        rig.api.llm_cli_check(CLAUDE, str(tmp_path / "tools" / "claude"))
        assert cli.record()["keys"] == []
        assert not (root / "llm-profiles.json").exists() and not (root / "llm-usage.toml").exists()
    finally:
        rig.close()


@pytest.mark.parametrize("name", ["claude"])
def test_the_home_folder_is_shortened_to_a_tilde_in_the_line(tmp_path: Path, monkeypatch, name: str):
    home = tmp_path / "home"
    named(home / ".local" / "bin", name)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    rig, _ = make_rig(tmp_path, {"PATH": "/usr/bin"})
    try:
        got = rig.api.llm_cli_check(CLAUDE, str(home / ".local" / "bin" / name))
        assert "~" + os.sep + ".local" in got["cli_line"] and str(home) not in got["cli_line"]
    finally:
        rig.close()
