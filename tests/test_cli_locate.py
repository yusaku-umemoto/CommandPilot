"""CLI の場所の探し方と版の確かめ（REQ-81 件14・27。llm/cli_locate.py）。偽の CLI（tmp_path の小さなスクリプト）で確かめる。値は架空。

見る：探す順（欄の場所 → PATH → よくある入れ場所）／欄に入っていればその場所だけ／よくある入れ場所の一覧／
よくある入れ場所で見つけたときだけ子の PATH に足す／偽の CLI で版が取れる／時間切れ・0以外の終了・出力の掃除と長さの上限／
キーの環境変数を渡さない／接続の部品を作る処理（build_client）が PATH に無い CLI を入れ場所で見つける。
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

from commandpilot.llm import cli_locate
from commandpilot.llm.cli_env import cli_env
from commandpilot.llm.gateway import connect
from commandpilot.settings.llm_profiles import LlmProfile, WireSetting
from tests.conftest import FakeCli

CLAUDE = "claude-code-cli"
REAL_COMMON_DIRS = cli_locate.common_dirs  # conftest の自動の準備は、テストごとに入れ場所を空にする。ここは本物の一覧を見る


def program_in(folder: Path, name: str = "claude") -> Path:
    """folder に、動く（実行できる）小さな CLI を置く。名前は name。"""
    cli = FakeCli(folder)
    cli.set(stdout="9.9.9 (Fake Code)\n")
    target = folder / (name + (".cmd" if os.name == "nt" else ""))
    target.write_bytes(cli.path.read_bytes())
    target.chmod(0o755)
    return target


def test_the_field_is_looked_at_alone_and_a_missing_place_is_not_searched_elsewhere(tmp_path: Path):
    on_path = tmp_path / "bin"
    program_in(on_path)
    env = {"PATH": str(on_path)}
    missing = cli_locate.locate_cli(CLAUDE, str(tmp_path / "nowhere" / "claude"), env, common=[on_path])
    assert missing.path is None and missing.source is None  # PATH にも入れ場所にもあるが、欄の場所だけを見る
    kept = program_in(tmp_path / "mine")
    found = cli_locate.locate_cli(CLAUDE, str(kept), env, common=[])
    assert found.path == os.path.abspath(kept) and found.source == cli_locate.SOURCE_FIELD


def test_an_empty_field_searches_path_first_then_the_common_places_in_order(tmp_path: Path):
    first, second = tmp_path / "first", tmp_path / "second"
    program_in(first)
    program_in(second)
    env_with = {"PATH": str(first)}
    on_path = cli_locate.locate_cli(CLAUDE, None, env_with, common=[second])
    assert on_path.source == cli_locate.SOURCE_PATH and Path(on_path.path).parent == first
    common = cli_locate.locate_cli(CLAUDE, "", {"PATH": str(tmp_path / "empty")}, common=[tmp_path / "none", first, second])
    assert common.source == cli_locate.SOURCE_COMMON and Path(common.path).parent == first  # 先に並んだ方
    assert common.common_dir == str(first)
    assert common.searched == ("PATH", str(tmp_path / "none"), str(first), str(second))
    nothing = cli_locate.locate_cli(CLAUDE, None, {"PATH": str(tmp_path / "empty")}, common=[tmp_path / "none"])
    assert nothing.path is None and nothing.searched == ("PATH", str(tmp_path / "none"))


def test_the_program_name_follows_the_cli_kind(tmp_path: Path):
    program_in(tmp_path / "bin", "codex")
    env = {"PATH": str(tmp_path / "bin")}
    assert cli_locate.locate_cli("codex-cli", None, env, common=[]).path is not None
    assert cli_locate.locate_cli(CLAUDE, None, env, common=[]).path is None


def test_the_common_places_cover_the_usual_install_folders():
    unix = [str(p) for p in REAL_COMMON_DIRS({"HOME": "/home/tester"}, "darwin")]
    assert unix == ["/home/tester/.local/bin", "/opt/homebrew/bin", "/usr/local/bin", "/home/tester/.npm-global/bin", "/home/tester/.claude/local"]
    windows = [str(p) for p in REAL_COMMON_DIRS({"APPDATA": r"C:\Users\t\AppData\Roaming", "USERPROFILE": r"C:\Users\t"}, "win32")]
    assert len(windows) == 2 and windows[0].endswith("npm") and windows[1].endswith(".local" + os.sep + "bin") or windows[1].endswith(".local\\bin")


def test_the_child_path_gets_the_folder_only_when_it_was_found_in_a_common_place(tmp_path: Path):
    folder = tmp_path / "usr-bin"
    program_in(folder)
    common = cli_locate.locate_cli(CLAUDE, None, {"PATH": "/usr/bin"}, common=[folder])
    env = cli_locate.with_common_dir({"PATH": "/usr/bin", "HOME": "/h"}, common)
    assert env["PATH"].split(os.pathsep) == [str(folder), "/usr/bin"] and env["HOME"] == "/h"
    plain = cli_locate.locate_cli(CLAUDE, None, {"PATH": str(folder)}, common=[])
    assert cli_locate.with_common_dir({"PATH": str(folder)}, plain) == {"PATH": str(folder)}
    assert cli_locate.with_common_dir({"A": "1"}, common)["PATH"] == str(folder)  # PATH が無い環境でも作る


def test_a_fake_cli_gives_its_first_version_line(tmp_path: Path):
    cli = FakeCli(tmp_path / "cli")
    cli.set(stdout="\n1.2.3 (Fake Code)\nsecond line\n")
    got = cli_locate.cli_version(str(cli.path), dict(os.environ))
    assert got.version == "1.2.3 (Fake Code)" and got.problem is None
    assert cli.record()["args"] == ["--version"] and cli.record()["stdin"] == ""  # 標準入力は空


def test_the_version_is_cleaned_and_cut_to_200_characters(tmp_path: Path):
    cli = FakeCli(tmp_path / "cli")
    cli.set(stdout="\x1b[31mv1\x07" + "x" * 500 + "\n")
    got = cli_locate.cli_version(str(cli.path), dict(os.environ))
    assert got.version is not None and len(got.version) == 200 and "\x1b" not in got.version and "\x07" not in got.version


def test_a_nonzero_exit_an_empty_output_and_a_missing_file_are_told_in_words(tmp_path: Path):
    cli = FakeCli(tmp_path / "cli")
    cli.set(stdout="boom", exit=3)
    failed = cli_locate.cli_version(str(cli.path), dict(os.environ))
    assert failed.version is None and "3" in (failed.problem or "")
    cli.set(stdout="")
    empty = cli_locate.cli_version(str(cli.path), dict(os.environ))
    assert empty.version is None and "空" in (empty.problem or "")
    gone = cli_locate.cli_version(str(tmp_path / "nothing"), dict(os.environ))
    assert gone.version is None and gone.problem


def test_a_cli_that_does_not_answer_is_stopped_with_its_children_after_the_time_limit(tmp_path: Path):
    cli = FakeCli(tmp_path / "cli")
    cli.set(kind="sleep")
    got = cli_locate.cli_version(str(cli.path), dict(os.environ), timeout=1.0)
    assert got.version is None and "応答しません" in (got.problem or "")
    before = cli.ticks()
    import time

    time.sleep(0.3)
    assert cli.ticks() == before  # 孫のプロセスも止まっている


def test_the_key_environment_variables_are_not_passed_when_the_env_is_made_by_cli_env(tmp_path: Path):
    cli = FakeCli(tmp_path / "cli")
    cli.set(stdout="1.0\n")
    env = cli_env({**os.environ, "OPENAI_API_KEY": "sk-TEST-1", "ANTHROPIC_API_KEY": "sk-TEST-2", "DRIFTPILOT_LLM_API_KEY_X": "sk-TEST-3"})
    assert cli_locate.cli_version(str(cli.path), env).version == "1.0"
    assert cli.record()["keys"] == []


def profile(cli_path: str | None) -> LlmProfile:
    return LlmProfile(id="p", name="CLI", api_format=CLAUDE, model=None, base_url=None, cli_path=cli_path, wire=WireSetting())


def test_the_connection_finds_a_cli_that_is_not_on_path_in_a_common_place_and_adds_the_folder_to_the_child_path(tmp_path: Path, monkeypatch):
    folder = tmp_path / "local-bin"
    program_in(folder)
    monkeypatch.setattr(cli_locate, "common_dirs", lambda environ=None, platform=None: [folder])
    client = connect.build_client(profile(None), connect.wire_options(WireSetting()), None, None, {"PATH": "/usr/bin", "OPENAI_API_KEY": "sk-TEST-9"})
    assert Path(client._program).parent == folder  # noqa: SLF001 - 見つけた場所を確かめる
    assert client._env["PATH"].split(os.pathsep)[0] == str(folder)  # noqa: SLF001
    assert "OPENAI_API_KEY" not in client._env  # noqa: SLF001


def test_the_connection_reports_unavailable_when_nothing_is_found_anywhere(tmp_path: Path):
    from commandpilot.llm.clients import LLMClientUnavailable

    with pytest.raises(LLMClientUnavailable):
        connect.build_client(profile(None), connect.wire_options(WireSetting()), None, None, {"PATH": str(tmp_path / "empty")})
    with pytest.raises(LLMClientUnavailable):
        connect.build_client(profile(str(tmp_path / "no" / "claude")), connect.wire_options(WireSetting()), None, None, {"PATH": "/usr/bin"})


def test_the_report_and_the_cli_output_say_it_in_words_not_as_client_unavailable():
    """件27：レポートの理由に「client_unavailable」と内部の印のまま出ない。人の言葉と直し方（CLI のパスと［確認］）にする。"""
    from commandpilot.cli import render_flow
    from commandpilot.flows import investigate as flow
    from commandpilot.gui import ai_view
    from commandpilot.llm import check as llm_check

    outcome = flow.InvestigateOutcome(
        flow.EXIT_FAILED, flow.REASON_INTAKE_FAILED, flow.END_FAILED, stop_reason=flow.REASON_INTAKE_FAILED, detail="client_unavailable"
    )
    shown = ai_view.outcome_view(outcome)["detail"]
    assert "client_unavailable" not in shown and "CLI のパス" in shown and "［確認］" in shown
    assert "client_unavailable" not in render_flow.error_message(outcome) and "［確認］" in render_flow.error_message(outcome)
    text = ai_view.report_text(device="srv", ask="x", state=None, steps=[], approvals=[], questions=[], outcome=ai_view.outcome_view(outcome))
    assert "client_unavailable" not in text and "CLI のパス" in text
    assert llm_check.human_detail("中止されました") == "中止されました"  # 理由の名前でない文はそのまま
    assert "client_unavailable" not in llm_check.reason_text("client_unavailable", True)


def test_this_module_does_not_import_the_clients_and_runs_without_a_shell():
    source = Path(cli_locate.__file__).read_text(encoding="utf-8")
    assert "llm.clients" not in source and "shell=False" in source and sys.modules[cli_locate.__name__] is cli_locate
