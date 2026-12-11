"""バグ調査（2026-12-09）：「送信中」のまま残った LLM の呼び出しを、人が CLI で確かめて精算する（llm usage）。"""

from __future__ import annotations

import io
import json
from pathlib import Path

from commandpilot.cli.main import main
from commandpilot.llm.gateway import usage as usage_module
from commandpilot.llm.gateway.usage import UsageStore, usage_file_path
from commandpilot.settings.llm_usage import Limits
from commandpilot.settings.paths import ENV_DATA
from tests.cli_edit_support import FakeTty


def leave_a_stuck_mark(root: Path, usage_id: str = "stuck") -> UsageStore:
    store = UsageStore(usage_file_path(root / "data"))
    assert store.reserve(Limits(), check_money=True, usage_id=usage_id, profile_id="default", limit_kind="yen", limit_value=3000) is None
    usage_module._live_remove(usage_id)
    return store


def run(root: Path, *argv: str, typed: str | None = None):
    out, err = (FakeTty(), FakeTty()) if typed is not None else (io.StringIO(), io.StringIO())
    stdin = FakeTty(typed) if typed is not None else io.StringIO("yes\n")
    code = main(["llm", "usage", *argv], environ={ENV_DATA: str(root)}, stdout=out, stderr=err, stdin=stdin)
    return code, out.getvalue(), err.getvalue()


def inflight(root: Path) -> dict:
    return json.loads(usage_file_path(root / "data").read_text(encoding="utf-8"))["inflight"]


def test_list_shows_the_stuck_call_and_changes_nothing(tmp_path: Path):
    leave_a_stuck_mark(tmp_path)
    code, out, err = run(tmp_path, "list")
    assert code == 0 and "stuck" in out and "default" in out and "ほかの CommandPilot" in err
    assert "stuck" in inflight(tmp_path)
    code, out, _ = run(tmp_path, "list", "--json")
    assert code == 0 and [c["usage_id"] for c in json.loads(out)["calls"]] == ["stuck"]


def test_list_says_when_nothing_is_left(tmp_path: Path):
    code, out, err = run(tmp_path, "list")
    assert code == 0 and "ありません" in out and err == ""


def test_settle_and_release_need_a_person_at_a_terminal(tmp_path: Path):
    leave_a_stuck_mark(tmp_path)
    for command in ("settle", "release"):
        code, out, err = run(tmp_path, command, "stuck")  # TTY でない：yes が流れてきても行わない
        assert code == 2 and out == "" and "stuck" in inflight(tmp_path)


def test_anything_but_yes_changes_nothing(tmp_path: Path):
    leave_a_stuck_mark(tmp_path)
    code, _, err = run(tmp_path, "release", "stuck", typed="y\n")
    assert code == 2 and "何も変えていません" in err and "stuck" in inflight(tmp_path)


def test_settle_with_the_checked_amount_adds_it_to_the_month(tmp_path: Path):
    store = leave_a_stuck_mark(tmp_path)
    code, out, _ = run(tmp_path, "settle", "stuck", "--input-tokens", "100", "--output-tokens", "50", "--cost-yen", "2.5", typed="yes\n")
    assert code == 0 and "精算しました" in out and inflight(tmp_path) == {}
    totals = store.month_totals(profile_id="default")
    assert (totals.input_tokens, totals.output_tokens, totals.cost_yen) == (100, 50, 2.5)


def test_settle_without_an_amount_warns_that_the_month_counts_as_at_the_limit(tmp_path: Path):
    leave_a_stuck_mark(tmp_path)
    code, _, err = run(tmp_path, "settle", "stuck", typed="yes\n")
    assert code == 0 and "上限に達したとみなします" in err and inflight(tmp_path) == {}


def test_release_adds_nothing(tmp_path: Path):
    store = leave_a_stuck_mark(tmp_path)
    code, out, _ = run(tmp_path, "release", "stuck", typed="yes\n")
    assert code == 0 and "外しました" in out and inflight(tmp_path) == {}
    assert store.month_totals().cost_yen == 0.0


def test_an_unknown_mark_and_a_negative_amount_are_refused(tmp_path: Path):
    leave_a_stuck_mark(tmp_path)
    assert run(tmp_path, "settle", "other", typed="yes\n")[0] == 2
    assert run(tmp_path, "settle", "stuck", "--cost-yen", "-1", typed="yes\n")[0] == 2
    assert "stuck" in inflight(tmp_path)


def test_the_usage_error_lists_the_subcommands(tmp_path: Path):
    out, err = io.StringIO(), io.StringIO()
    assert main(["llm", "usage"], environ={ENV_DATA: str(tmp_path)}, stdout=out, stderr=err) == 2
    assert "list・settle・release" in err.getvalue()
