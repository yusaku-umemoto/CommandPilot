"""``config show`` の「LLM の上限（プロファイルごと）」の欄と、``--json`` の llm_limits（REQ-62）。画面の AI タブと同じ内容。値は架空。

見る：プロファイルごとの縛り方・上限・今月の使用量・トークン数・単価・読める量・1回の入力の上限／為替／PC 全体の今月の合計／
ファイルが読めない・選べない縛り方が書いてあるときは問題の1行を出し、コマンドは失敗にしない／読むだけで何も書かない。
CLI から上限を書き換える口は無い（表示だけ）。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from commandpilot.llm.gateway.usage import UsageStore, usage_file_path
from commandpilot.settings.llm_usage import Limits
from tests.cli_edit_support import new_home, run, snapshot
from tests.transfer_support import Home

OTHER = "1" * 32


@pytest.fixture
def home(tmp_path: Path) -> Home:
    return new_home(tmp_path)


def write_profiles(home: Home, *items: dict) -> None:
    (home.root / "llm-profiles.json").write_text(
        json.dumps({"schema_version": 1, "active": items[0]["id"], "profiles": list(items)}, ensure_ascii=False), encoding="utf-8"
    )


def api(profile_id: str = "default", model: str = "gpt-4o-mini", **more) -> dict:
    return {"id": profile_id, "name": "API の接続", "api_format": "chat-completions", "model": model, "base_url": None, **more}


def cli(profile_id: str = OTHER) -> dict:
    return {"id": profile_id, "name": "CLI の接続", "api_format": "claude-code-cli", "model": "", "base_url": None, "cli_path": "/nonexistent/c"}


def report(home: Home) -> dict:
    code, out, err = run(["config", "show", "--json"], home, tty=False)
    assert code == 0, err
    return json.loads(out)["llm_limits"]


def test_show_has_an_llm_limits_section_with_each_profile(home: Home):
    write_profiles(home, api(), cli())
    code, out, err = run(["config", "show"], home, tty=False)
    assert code == 0, err
    assert "LLM の上限（プロファイルごと" in out
    assert "API の接続（gpt-4o-mini）：縛り方 費用（既定）・月の上限 3,000／今月 0円／3,000円" in out
    assert "CLI の接続（モデル未設定）：縛り方 呼び出し回数（既定）・月の上限 3,000／今月 0回／3,000回" in out
    assert "トークン数：返る（形式から推した）" in out and "トークン数：取得できない（形式から推した）" in out
    assert "選べる縛り方：費用・トークン数・呼び出し回数・上限なし" in out and "選べる縛り方：呼び出し回数・上限なし" in out
    assert "為替：1ドル = 150円（全部のプロファイルに効きます）" in out and "PC 全体：今月 0回・0トークン・0円" in out


def test_show_json_has_the_same_content_as_the_screen(home: Home):
    write_profiles(home, api(), cli())
    data = report(home)
    assert data["problem"] is None and data["yen_per_usd"] == 150.0
    by_id = {item["profile_id"]: item for item in data["profiles"]}
    mine, other = by_id["default"], by_id[OTHER]
    assert mine["limit_kind"] == "yen" and mine["tokens"]["reported"] is True and mine["price"]["source"] == "table"
    assert mine["context"]["tokens"] == 128_000 and mine["context"]["max_input_chars"] == 64_000
    assert other["limit_kind"] == "calls" and other["tokens"] == {**other["tokens"], "reported": False} and other["price"] is None
    assert [c["kind"] for c in other["choices"] if c["available"]] == ["calls", "none"]
    assert [c["reason"] for c in other["choices"] if not c["available"]] == ["トークン数が応答に含まれないため"] * 2
    assert data["pc"] == {"calls": 0, "tokens": 0, "cost_yen": 0.0} and "PC 全体" in data["pc_line"]


def test_show_reflects_what_is_written_and_what_was_used(home: Home):
    write_profiles(home, api())
    (home.root / "llm-usage.toml").write_text(
        'schema_version = "1"\n[pricing]\nyen_per_usd = 160\n[profiles."default"]\nlimit_kind = "tokens"\nmonthly_tokens = 5000000\ncontext_tokens = 10000\n',
        encoding="utf-8",
    )
    store = UsageStore(usage_file_path(home.root / "data"))
    store.reserve(Limits(), check_money=False, profile_id="default")
    store.add_usage(900_000, 300_000, 1.0, profile_id="default")
    data = report(home)
    item = data["profiles"][0]
    assert (item["limit_kind"], item["limit_kind_written"], item["limit_value"]) == ("tokens", True, 5_000_000)
    assert item["usage"]["line"] == "今月 120万トークン／500万トークン" and item["usage"]["profile"]["calls"] == 1
    assert item["context"]["source"] == "user" and item["context"]["max_input_chars"] == 5_000
    assert data["yen_per_usd"] == 160.0 and data["pc"]["calls"] == 1 and data["pc"]["tokens"] == 1_200_000


def test_a_kind_that_cannot_be_used_is_one_problem_line_and_the_command_still_succeeds(home: Home):
    write_profiles(home, cli())
    (home.root / "llm-usage.toml").write_text('schema_version = "1"\n[profiles."' + OTHER + '"]\nlimit_kind = "yen"\n', encoding="utf-8")
    code, out, err = run(["config", "show"], home, tty=False)
    assert code == 0, err
    assert "問題：" in out and "選んだ上限の種類は使用できません（費用：トークン数が応答に含まれないため）" in out
    data = report(home)
    assert data["problem"] and data["profiles"][0]["problem"]


def test_an_unreadable_usage_file_is_a_problem_line_and_not_a_failure(home: Home):
    write_profiles(home, api())
    (home.root / "llm-usage.toml").write_text("not = = toml", encoding="utf-8")
    code, out, err = run(["config", "show"], home, tty=False)
    assert code == 0, err
    assert "LLM の上限（プロファイルごと" in out and "llm-usage.toml を読み込めません" in out
    data = report(home)
    assert data["profiles"] == [] and "llm-usage.toml を読み込めません" in data["problem"]


def test_unreadable_profiles_are_a_problem_line_too(home: Home):
    (home.root / "llm-profiles.json").write_text("{broken", encoding="utf-8")
    code, out, _ = run(["config", "show"], home, tty=False)
    assert code == 0 and "llm-profiles.json を読み込めません" in out


def test_without_any_llm_files_the_section_is_there_with_the_rate_only(home: Home):
    data = report(home)
    assert data["profiles"] == [] and data["problem"] is None and data["yen_per_usd"] == 150.0


def test_show_writes_nothing_even_with_llm_files(home: Home):
    write_profiles(home, api(), cli())
    before = snapshot(home)
    run(["config", "show"], home, tty=False)
    run(["config", "show", "--json"], home, tty=False)
    assert snapshot(home) == before
    assert not (home.root / "llm-usage.toml").exists() and not usage_file_path(home.root / "data").exists()


def test_there_is_no_cli_command_that_writes_the_limits(home: Home):
    code, _out, _err = run(["config", "set", "llm_limits.limit_kind", "calls"], home, tty=False)
    assert code != 0 and not (home.root / "llm-usage.toml").exists()  # CLI は表示だけ（書き換えは画面から）
