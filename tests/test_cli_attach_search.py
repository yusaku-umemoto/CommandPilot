"""``commandpilot-cli attach search``（REQ-74）：案件の一覧・索引の更新・検索。偽の PartsPilot の CLI（tests/fixtures/partspilot_rag）だけを使う。

PartsPilot の CLI の場所は、音声入力と同じ設定（config.toml の comfort.voice_partspilot_cli）。LLM には何も送らない。値はすべて架空。
終了コード：0 できた／1 PartsPilot で失敗した／2 受け付けなかった（引数・CLI が無い・検索が入っていない・一覧に無い案件）。
"""

from __future__ import annotations

import io
import json
from dataclasses import replace
from pathlib import Path

import pytest

from commandpilot.cli.main import main
from commandpilot.settings.config import Config, save_config
from commandpilot.settings.paths import ENV_DATA
from tests.fixtures.partspilot_rag.fake_cli import requests_of
from tests.pilot_call.rag_support import CASE, CASE_B, default_scenario, make_cli

SECRETS = ("SECRET-PW-1234", "SECRET-KV-5678", "SECRET-KV-TAIL")


def configure(root: Path, cli: Path | None) -> None:
    config = Config()
    if cli is not None:
        config = replace(config, comfort=replace(config.comfort, voice_partspilot_cli=str(cli)))
    save_config(config, root / "config.toml")


def run(argv: list[str], root: Path):
    out, err = io.StringIO(), io.StringIO()
    code = main(argv, environ={ENV_DATA: str(root)}, stdout=out, stderr=err)
    return code, out.getvalue(), err.getvalue()


@pytest.fixture
def setup(tmp_path):
    root = tmp_path / "root"

    def make(scenario=None, *, with_cli: bool = True):
        cli = make_cli(tmp_path / "cli", scenario or default_scenario()) if with_cli else None
        configure(root, cli)
        return root, cli

    return make


def test_cases_human_and_json(setup):
    root, _cli = setup(default_scenario(cases=[
        {"case": CASE, "indexed": True, "stale_files": ["a.xlsx"], "unreadable": []},
        {"case": CASE_B, "indexed": False},
        {"case": "架空案件C", "indexed": True, "stale_files": [], "unreadable": ["x.xlsx"]},
        {"case": "_hidden", "indexed": True},
    ]))
    code, out, err = run(["attach", "search", "cases"], root)
    assert code == 0 and err == ""
    assert f"{CASE}　［索引が古い］" in out and f"{CASE_B}　［未索引］" in out and "架空案件C　［読めない資料あり］" in out
    assert "名前が使えない案件 1 件は、一覧から除きました" in out and "_hidden" not in out.replace("名前が使えない", "")
    code, out, _err = run(["attach", "search", "cases", "--json"], root)
    data = json.loads(out)
    assert code == 0 and data["ok"] is True and data["skipped"] == 1
    assert {row["name"]: (row["indexed"], row["stale"], row["unreadable"]) for row in data["cases"]} == {
        CASE: (True, True, False), CASE_B: (False, False, False), "架空案件C": (True, False, True)}


def test_index_updates_a_listed_case_only(setup):
    root, cli = setup()
    code, out, _err = run(["attach", "search", "index", "--case", CASE], root)
    assert code == 0 and CASE in out
    assert [row["operation"] for row in requests_of(cli)] == ["rag-status", "rag-index"]
    assert requests_of(cli)[1]["params"] == {"case": CASE}
    code, out, _err = run(["attach", "search", "index", "--case", CASE, "--json"], root)
    assert code == 0 and json.loads(out) == {"ok": True, "case": CASE, "review": False}


def test_index_review_is_exit_zero_with_a_notice(setup):
    root, _cli = setup(default_scenario(index_outcome="review"))
    code, out, err = run(["attach", "search", "index", "--case", CASE], root)
    assert code == 0 and "読めない資料がありました" in err
    assert json.loads(run(["attach", "search", "index", "--case", CASE, "--json"], root)[1])["review"] is True


def test_a_case_not_in_the_list_is_refused_without_asking_partspilot_to_use_it(setup):
    root, cli = setup()
    for sub in (["index"], ["query", "--text", "x"]):
        code, out, err = run(["attach", "search", *sub, "--case", "架空案件X", "--json"], root)
        assert code == 2 and "一覧にありません" in err
        assert json.loads(out) == {"ok": False, "code": "unknown_case", "message": "その案件は一覧にありません。案件の一覧を読み直してください", "exit_code": 2}
    assert {row["operation"] for row in requests_of(cli)} == {"rag-status"}  # 検索・索引の更新は呼んでいない
    for case in ("../etc", "a/b", ".hidden", "ctl\x1b[31m"):
        code, _out, err = run(["attach", "search", "query", "--case", case, "--text", "x"], root)
        assert code == 2 and "\x1b" not in err


def test_query_shows_hits_with_keys_and_never_shows_the_cell_values_marked_secret(setup):
    root, _cli = setup()
    code, out, err = run(["attach", "search", "query", "--case", CASE, "--text", "コアスイッチ", "--text", "ネットワーク"], root)
    assert code == 0, err
    assert out.count("箇所の番号：") == 3 and "出典：net.xlsx / Net / A1:C3" in out
    assert "［伏せた：秘密の印］" in out and "秘密の印のセル：1 件" in out and "常に伏せます" in out
    for secret in SECRETS:
        assert secret not in out + err
    code, out, _err = run(["attach", "search", "query", "--case", CASE, "--text", "x", "--json"], root)
    data = json.loads(out)
    assert code == 0 and data["review"] is False and len(data["hits"]) == 3 and all(len(hit["key"]) == 16 for hit in data["hits"])
    assert data["hits"][0]["secret_cells"] == 1 and data["hits"][0]["selectable"] is True
    for secret in SECRETS:
        assert secret not in out
    first = [hit["key"] for hit in data["hits"]]
    again = json.loads(run(["attach", "search", "query", "--case", CASE, "--text", "別の語", "--json"], root)[1])
    assert [hit["key"] for hit in again["hits"]] == first  # 同じ箇所の番号は、検索語が違っても変わらない


def test_a_broken_hit_is_listed_with_a_reason_and_cannot_be_chosen(setup):
    root, _cli = setup(default_scenario(hits={CASE: [
        {"source": {"file": "broken.md"}, "display": "<table><tr><td>閉じていない"},
        {"source": {"file": "ok.md"}, "display": "本文"},
    ]}))
    data = json.loads(run(["attach", "search", "query", "--case", CASE, "--text", "x", "--json"], root)[1])
    broken, ok = data["hits"]
    assert broken["selectable"] is False and broken["problem"] == "broken_table" and broken["problem_text"] and broken["text"] == ""
    assert ok["selectable"] is True
    code, out, _err = run(["attach", "search", "query", "--case", CASE, "--text", "x"], root)
    assert code == 0 and "選べません：表の形が壊れている" in out


def test_a_long_hit_is_cut_for_the_screen_and_review_gives_a_notice(setup):
    root, _cli = setup(default_scenario(outcome="review", hits={CASE: [{"source": {"file": "long.md"}, "display": "あ" * 9000}]}))
    code, out, _err = run(["attach", "search", "query", "--case", CASE, "--text", "x"], root)
    assert code == 0 and "索引が古い可能性があります" in out and "先頭 4,000 文字だけ" in out and "あ" * 4001 not in out


def test_control_characters_in_the_result_do_not_reach_the_terminal(setup):
    root, _cli = setup(default_scenario(hits={CASE: [{"source": {"file": "a\x1b[31m.md", "heading": "見出\x07し"}, "display": "本文\x1b[2J\x00だけ"}]}))
    code, out, err = run(["attach", "search", "query", "--case", CASE, "--text", "x"], root)
    assert code == 0 and "\x1b" not in out + err and "\x07" not in out and "\x00" not in out and "本文" in out


@pytest.mark.parametrize("extra", [[], ["--text", ""], ["--text", "a\nb"], *[["--text", str(n)] * 1 + ["--text", "b"] * 5 for n in (1,)]])
def test_bad_terms_are_refused(setup, extra):
    root, cli = setup()
    code, _out, err = run(["attach", "search", "query", "--case", CASE, *extra], root)
    assert code == 2 and err
    assert "rag-query" not in {row["operation"] for row in requests_of(cli)}


def test_exit_codes_for_partspilot_failures(setup):
    expected = {"bad_json": 1, "error:internal_error": 1, "error:index_not_found": 1, "error:input_not_found": 2, "wrong_cid": 1}
    for mode, code_expected in expected.items():
        root, _cli = setup(default_scenario(mode={"rag-query": mode}))
        code, out, err = run(["attach", "search", "query", "--case", CASE, "--text", "x", "--json"], root)
        assert code == code_expected, mode
        data = json.loads(out)
        assert data["ok"] is False and data["exit_code"] == code_expected and data["message"] and err.strip() == data["message"]


def test_no_cli_or_no_search_part_is_refused_with_exit_two(setup, tmp_path):
    root, _cli = setup(with_cli=False)
    code, out, err = run(["attach", "search", "cases", "--json"], root)
    assert code == 2 and "PartsPilot の CLI のパス" in err and json.loads(out)["code"] == "not_found"
    root, _cli = setup(default_scenario(operations=["rag-status", "rag-query"]))
    code, _out, err = run(["attach", "search", "cases"], root)
    assert code == 2 and "PartsPilot-rag" in err


def test_an_unreadable_config_is_refused(tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    (root / "config.toml").write_text("this is [not toml", encoding="utf-8")
    code, _out, err = run(["attach", "search", "cases"], root)
    assert code == 2 and "設定を読めません" in err


def test_the_command_tree_needs_a_sub_command_and_an_operation(setup):
    root, _cli = setup()
    assert run(["attach"], root)[0] == 2
    assert run(["attach", "search"], root)[0] == 2
    assert run(["attach", "search", "query", "--case", CASE], root)[0] == 2  # --text が要る
    assert run(["attach", "search", "index"], root)[0] == 2  # --case が要る


def test_nothing_is_sent_to_an_llm_and_no_task_or_audit_is_written(setup):
    root, _cli = setup()
    run(["attach", "search", "cases"], root)
    run(["attach", "search", "query", "--case", CASE, "--text", "x"], root)
    assert not (root / "data" / "tasks").exists() and not (root / "data" / "audit").exists()
