"""``commandpilot-cli part run`` / ``part eval`` / ``part list``。偽の LLM・偽の CLI（Claude Code の代わり）・127.0.0.1 だけを使う。

実機・本物の LLM・外のネットワークには触れない。値はすべて架空。
"""

from __future__ import annotations

import json
import re
import socket
from pathlib import Path

import pytest

from commandpilot.llm.gateway import CUSTOM_COST_NOTICE
from commandpilot.parts.spec import PartPlaces
from tests.parts.helpers import CASE01, PART, copy_places, fixture_places, read_json, run_cli

SECRET_VALUE = "abc12345"
ANSWER = {"summary": "web01 の ens3 は up", "quotes": ["ens3 は 192.0.2.10/24 で up です。"], "condition_numbers": [1, 2]}
TASK_ID_PATTERN = re.compile(r"T\d{8}-\d{6}-[a-z0-9]{4}")


@pytest.fixture
def root(tmp_path: Path) -> Path:
    """データの置き場所（COMMANDPILOT_DATA）。設定のフォルダと同じ場所で、データは root/data。"""
    return tmp_path / "root"


@pytest.fixture
def places(tmp_path: Path) -> PartPlaces:
    return copy_places(tmp_path / "copy")


def write_profiles(root: Path, *profiles: dict, active: str = "default") -> None:
    root.mkdir(parents=True, exist_ok=True)
    data = {"schema_version": 1, "active": active, "profiles": list(profiles)}
    (root / "llm-profiles.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def cli_profile(fake_cli, **more) -> dict:
    return {
        "id": "default",
        "name": "偽の CLI",
        "api_format": "claude-code-cli",
        "model": "",
        "base_url": None,
        "cli_path": str(fake_cli.path),
        **more,
    }


def write_usage(root: Path, **limits: int) -> None:
    lines = "".join(f"{k} = {v}\n" for k, v in limits.items())
    (root / "llm-usage.toml").write_text(f'schema_version = "1"\n[limits]\n{lines}', encoding="utf-8")


def answer_with(fake_cli, value) -> None:
    fake_cli.set(stdout=value if isinstance(value, str) else json.dumps(value, ensure_ascii=False))


def input_file(tmp_path: Path, data: dict | str, name: str = "input.json") -> Path:
    path = tmp_path / name
    path.write_text(data if isinstance(data, str) else json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return path


BASE_INPUT = {
    "text": "web01 の ens3 は 192.0.2.10/24 で up です。\nログに link flap はありません。",
    "conditions": [{"id": "C-link", "text": "ens3 が up である"}, {"id": "C-flap", "text": "link flap が起きていない"}],
}


def no_data_dir(root: Path) -> bool:
    return not (root / "data").exists()


# --- part list ---


def test_list_json_has_name_version_fragment_versions_and_model_kind(root: Path):
    code, out, err = run_cli(["part", "list", "--json"], root)
    data = read_json(out)
    assert code == 0 and err == ""
    assert list(data)[:3] == ["product", "version", "ok"] and data["ok"] is True
    assert data["parts"] == [{"name": PART, "version": 1, "fragments": {"sample_rule": "v1"}, "model": "fast"}]


def test_list_table(root: Path):
    code, out, _ = run_cli(["part", "list"], root)
    assert code == 0 and PART in out and "sample_rule=v1" in out and "fast" in out and out.startswith("名前")


def test_list_json_also_after_the_global_flag(root: Path):
    code, out, _ = run_cli(["--json", "part", "list"], root)
    assert code == 0 and read_json(out)["ok"] is True


def test_list_with_no_parts_says_so_and_exits_0(root: Path, tmp_path: Path):
    empty = PartPlaces(tmp_path / "none", tmp_path / "none-f", tmp_path / "none.lock")
    code, out, _ = run_cli(["part", "list"], root, empty)
    assert code == 0 and "ありません" in out
    assert read_json(run_cli(["part", "list", "--json"], root, empty)[1])["parts"] == []


def test_list_shows_an_unreadable_part_with_its_reason_and_exits_1(root: Path, places: PartPlaces):
    broken = places.parts_dir / "broken_part"
    broken.mkdir()
    (broken / "part.toml").write_text('name = "broken_part"\n', encoding="utf-8")
    code, out, err = run_cli(["part", "list", "--json"], root, places)
    parts = {p["name"]: p for p in read_json(out)["parts"]}
    assert code == 1 and read_json(out)["ok"] is False
    assert parts[PART]["version"] == 1 and "error" in parts["broken_part"] and parts["broken_part"]["version"] is None
    assert "broken_part" in err


def test_the_product_lists_only_its_own_parts_not_the_fixture(root: Path):
    """製品の部品は、REQ-06（read_output）・REQ-08（intake・report）・REQ-38（next_step・read_judge）の5件。見本（echo_summary）は製品の一覧に出ない。"""
    code, out, _ = run_cli(["part", "list", "--json"], root, PartPlaces())
    assert code == 0 and [p["name"] for p in read_json(out)["parts"]] == ["app_action", "device_list", "intake", "log_name_rule", "next_step", "read_judge", "read_output", "report", "usage_answer"]  # REQ-99 で usage_answer を足した。REQ-96 で app_action（アプリの操作）、REQ-97 で device_list（機器一覧の読み方）を足した


# --- part run --dry-run ---


def test_dry_run_prints_the_masked_prompt_and_writes_nothing(root: Path, tmp_path: Path):
    data = {**BASE_INPUT, "text": f"web01 の確認\npassword={SECRET_VALUE}\n"}
    path = input_file(tmp_path, data)
    code, out, err = run_cli(["part", "run", PART, "--input", str(path), "--dry-run", "--json"], root)
    result = read_json(out)
    assert code == 0, err
    assert list(result)[:3] == ["product", "version", "ok"]
    assert result["dry_run"] is True and result["sent"] is False and result["reason"] == "dry_run"
    assert SECRET_VALUE not in out and "password …" in result["prompt"]  # 伏せ字が当たった中身
    assert "web01 の確認" in result["prompt"] and "1. ens3 が up である" in result["prompt"]
    assert result["prompt"].startswith("【見本の決まり】")
    assert result["part"] == {"name": PART, "version": 1, "fragments": {"sample_rule": "v1"}, "model": "fast"}
    assert result["reply_schema"] is not None and result["example_included"] is False and result["truncated_data"] == []
    assert result["example_note"] and "例が1つ足されます" in result["example_note"]
    assert not root.exists()  # データのフォルダ（COMMANDPILOT_DATA）に何もできない


def test_dry_run_table_prints_the_prompt_as_it_would_be_sent(root: Path):
    code, out, _ = run_cli(["part", "run", PART, "--input", str(CASE01), "--dry-run"], root)
    assert code == 0 and "送っていません" in out and "しない（--dry-run）" in out
    assert "<device_output" in out and "【見本の決まり】" in out and not root.exists()


def test_dry_run_with_a_profile_decides_the_example_by_its_format_and_reads_only_the_settings(root: Path, fake_cli):
    write_profiles(root, cli_profile(fake_cli))
    code, out, _ = run_cli(["part", "run", PART, "--input", str(CASE01), "--dry-run", "--profile", "default", "--json"], root)
    result = read_json(out)
    assert code == 0 and result["example_included"] is True and result["reply_schema"] is None and result["example_note"] is None
    assert result["profile"]["id"] == "default" and result["profile"]["api_format"] == "claude-code-cli"
    assert "次の例と同じ形の JSON" in result["prompt"]
    assert not fake_cli.has_record() and no_data_dir(root)

    write_profiles(root, {"id": "default", "name": "API", "api_format": "chat-completions", "model": "m1", "base_url": None})
    code, out, _ = run_cli(["part", "run", PART, "--input", str(CASE01), "--dry-run", "--profile", "default", "--json"], root)
    result = read_json(out)
    assert code == 0 and result["example_included"] is False and result["reply_schema"] is not None
    assert no_data_dir(root)  # キーの保管庫は読まない・データのフォルダは作らない


def test_dry_run_uses_the_input_limit_of_the_profile_and_an_unreadable_usage_file_gives_the_old_limit(root: Path):
    """--dry-run は本物の送信と同じ1回の入力の上限（読める量の半分）を使う。llm-usage.toml が読めないときは今の 60,000 文字（REQ-62）。"""
    write_profiles(root, {"id": "default", "name": "API", "api_format": "chat-completions", "model": "m1", "base_url": None})
    (root / "llm-usage.toml").write_text(
        'schema_version = "1"\n[profiles."default"]\ncontext_tokens = 400\n', encoding="utf-8"  # 上限 200 文字
    )
    code, out, _ = run_cli(["part", "run", PART, "--input", str(CASE01), "--dry-run", "--profile", "default", "--json"], root)
    assert code == 2 and read_json(out)["reason"] == "too_long"  # 部品の決まった文だけで 200 文字を超える
    (root / "llm-usage.toml").write_text("not = = toml", encoding="utf-8")
    code, out, _ = run_cli(["part", "run", PART, "--input", str(CASE01), "--dry-run", "--profile", "default", "--json"], root)
    assert code == 0 and read_json(out)["reason"] == "dry_run"  # 読めないときは今の値。中身は見られる


def test_dry_run_with_an_unknown_profile_exits_2(root: Path, fake_cli):
    write_profiles(root, cli_profile(fake_cli))
    code, out, _ = run_cli(["part", "run", PART, "--input", str(CASE01), "--dry-run", "--profile", "nope", "--json"], root)
    assert code == 2 and read_json(out)["reason"] == "profile_not_found" and no_data_dir(root)


def test_dry_run_without_profiles_file_and_with_a_profile_exits_2(root: Path):
    code, out, _ = run_cli(["part", "run", PART, "--input", str(CASE01), "--dry-run", "--profile", "default", "--json"], root)
    assert code == 2 and read_json(out)["reason"] == "profiles_missing"


def test_dry_run_does_not_count_calls_even_when_repeated(root: Path):
    for _ in range(8):
        assert run_cli(["part", "run", PART, "--input", str(CASE01), "--dry-run"], root)[0] == 0
    assert not root.exists()


# --- part run：送るには --profile と --confirm の両方が要る ---


@pytest.mark.parametrize(
    "extra",
    [[], ["--profile", "default"], ["--confirm"]],
    ids=["neither", "profile-only", "confirm-only"],
)
def test_run_without_both_profile_and_confirm_exits_2_and_sends_nothing(root: Path, fake_cli, extra: list[str]):
    write_profiles(root, cli_profile(fake_cli))
    answer_with(fake_cli, ANSWER)
    code, out, err = run_cli(["part", "run", PART, "--input", str(CASE01), "--json", *extra], root)
    result = read_json(out)
    assert code == 2 and result["ok"] is False and result["sent"] is False and result["reason"] == "needs_profile_and_confirm"
    assert "--profile と --confirm" in err and "--dry-run" in err
    assert not fake_cli.has_record() and no_data_dir(root)


# --- part run：入力・部品の誤り ---


@pytest.mark.parametrize("name", ["no_such_part", "../x", "Echo", "echo-summary"])
def test_run_with_an_unknown_or_bad_part_name_exits_2(root: Path, name: str):
    code, out, err = run_cli(["part", "run", name, "--input", str(CASE01), "--dry-run", "--json"], root)
    assert code == 2 and read_json(out)["reason"] == "part_error" and err and not root.exists()


def test_run_without_input_exits_2(root: Path):
    code, out, _ = run_cli(["part", "run", PART, "--dry-run", "--json"], root)
    assert code == 2 and read_json(out)["reason"] == "bad_input"


def test_run_with_a_missing_or_broken_input_file_exits_2(root: Path, tmp_path: Path):
    code, _, err = run_cli(["part", "run", PART, "--input", str(tmp_path / "none.json"), "--dry-run"], root)
    assert code == 2 and "ファイルがありません" in err
    code, _, err = run_cli(["part", "run", PART, "--input", str(input_file(tmp_path, "{not json")), "--dry-run"], root)
    assert code == 2 and "JSON として読めません" in err


def test_run_with_input_that_does_not_fit_the_type_exits_2_and_names_fields_without_values(root: Path, tmp_path: Path):
    path = input_file(tmp_path, {"text": 5, "conditions": [{"id": "a"}], "secret_looking": SECRET_VALUE})
    code, out, err = run_cli(["part", "run", PART, "--input", str(path), "--dry-run", "--json"], root)
    assert code == 2 and read_json(out)["reason"] == "bad_input"
    assert "text" in err and "conditions.0.text" in err
    assert SECRET_VALUE not in out + err  # 入力の値は誤りの文に入れない


def test_a_case_file_can_be_given_as_the_input(root: Path):
    """ADR-0020 の例 ``--input case01.json`` に合わせ、ケースのファイルを渡したら、その input を使う。"""
    code, out, _ = run_cli(["part", "run", PART, "--input", str(CASE01), "--dry-run", "--json"], root)
    assert code == 0 and "web01" in read_json(out)["prompt"]


def test_no_argument_lets_the_user_choose_where_parts_are_read_from(root: Path):
    for option in ("--parts-dir", "--fragments-dir", "--lock-file", "--places"):
        code, _, err = run_cli(["part", "run", PART, "--input", str(CASE01), "--dry-run", option, "/tmp/x"], root)
        assert code == 2 and "エラー" in err
    code, _, _ = run_cli(["part", "list", "--parts-dir", "/tmp/x"], root)
    assert code == 2


def test_part_without_a_subcommand_exits_2(root: Path):
    code, _, err = run_cli(["part"], root)
    assert code == 2 and "run・eval・list" in err
    assert run_cli(["part", "run"], root)[0] == 2 and run_cli(["part", "eval"], root)[0] == 2


# --- versions.lock と合わないときは、警告だけで動かす ---


def test_a_lock_mismatch_only_warns_for_run_and_eval(root: Path, places: PartPlaces, tmp_path: Path):
    path = places.parts_dir / PART / "prompt.md"
    path.write_text(path.read_text(encoding="utf-8").replace("1文で要約", "2文で要約"), encoding="utf-8")
    code, out, err = run_cli(["part", "run", PART, "--input", str(CASE01), "--dry-run", "--json"], root, places)
    result = read_json(out)
    assert code == 0 and result["lock_matches"] is False and "2文で要約" in result["prompt"]
    assert "警告" in err and "versions.lock" in err and "版" in err
    code, out, err = run_cli(["part", "eval", PART, "--json"], root, places)
    assert code == 0 and read_json(out)["lock_matches"] is False and "警告" in err


def test_a_matching_lock_gives_no_warning(root: Path):
    code, out, err = run_cli(["part", "run", PART, "--input", str(CASE01), "--dry-run", "--json"], root)
    assert code == 0 and read_json(out)["lock_matches"] is True and err == ""


# --- part run：本物の道を、偽の CLI で ---


def test_run_with_profile_and_confirm_sends_through_the_gateway(root: Path, fake_cli):
    write_profiles(root, cli_profile(fake_cli))
    answer_with(fake_cli, {**ANSWER, "summary": f"password={SECRET_VALUE}"})
    code, out, err = run_cli(["part", "run", PART, "--input", str(CASE01), "--profile", "default", "--confirm", "--json"], root)
    result = read_json(out)
    assert code == 0, err
    assert result["ok"] is True and result["sent"] is True and result["reason"] == "ok" and result["dry_run"] is False
    assert result["output"]["matched_condition_ids"] == ["C-link", "C-flap"]
    assert result["output"]["evidence"] == ANSWER["quotes"]
    # 出力の文字には伏せ字を当ててから出す
    assert SECRET_VALUE not in out and result["output"]["summary"] != f"password={SECRET_VALUE}"
    assert result["calls"] == 1 and result["profile"]["id"] == "default" and result["lock_matches"] is True
    assert TASK_ID_PATTERN.fullmatch(result["task_id"])

    # 本物のデータのフォルダの関所を使う：PC 全体の回数と作業記録
    assert (root / "data" / "llm-usage.json").is_file()
    records = [json.loads(line) for line in (root / "data" / "tasks" / f"{result['task_id']}.jsonl").read_text("utf-8").splitlines()]
    called = next(r for r in records if r["type"] == "part_called")
    assert called["part"] == {"name": PART, "version": "1"} and called["fragment_version"] == "sample_rule=v1"
    assert [r["type"] for r in records] == ["part_called", "part_answered"]
    # CLI に渡った文は、組み立てた指示文（断片＋prompt.md）と区切られたデータ
    sent = fake_cli.record()["stdin"]
    assert sent.startswith("【見本の決まり】") and "1. ens3 が up である" in sent and "C-link" not in sent


def test_run_table_output_shows_the_output_and_the_task_id(root: Path, fake_cli):
    write_profiles(root, cli_profile(fake_cli))
    answer_with(fake_cli, ANSWER)
    code, out, _ = run_cli(["part", "run", PART, "--input", str(CASE01), "--profile", "default", "--confirm"], root)
    assert code == 0 and "作業の ID" in out and "matched_condition_ids" in out and "C-flap" in out


def test_run_exits_1_when_the_answer_does_not_fit_the_type(root: Path, fake_cli):
    write_profiles(root, cli_profile(fake_cli))
    answer_with(fake_cli, {"summary": "x"})
    code, out, err = run_cli(["part", "run", PART, "--input", str(CASE01), "--profile", "default", "--confirm", "--json"], root)
    result = read_json(out)
    assert code == 1 and result["sent"] is True and result["reason"] == "schema_mismatch" and result["output"] is None
    assert result["calls"] == 2 and {f["field"] for f in result["fields"]} == {"quotes", "condition_numbers"}
    assert "送りましたが" in err and TASK_ID_PATTERN.fullmatch(result["task_id"])


def test_run_exits_1_when_a_number_is_not_in_the_list(root: Path, fake_cli):
    write_profiles(root, cli_profile(fake_cli))
    answer_with(fake_cli, {**ANSWER, "condition_numbers": [9]})
    code, out, err = run_cli(["part", "run", PART, "--input", str(CASE01), "--profile", "default", "--confirm", "--json"], root)
    result = read_json(out)
    assert code == 1 and result["sent"] is True and result["reason"] == "number_not_in_list" and result["calls"] == 1
    assert "番号 9 は一覧（1〜2）にありません" in err


def test_run_exits_1_when_the_cli_fails(root: Path, fake_cli):
    write_profiles(root, cli_profile(fake_cli))
    fake_cli.set(stdout="", stderr="boom", exit=3)
    code, out, _ = run_cli(["part", "run", PART, "--input", str(CASE01), "--profile", "default", "--confirm", "--json"], root)
    assert code == 1 and read_json(out)["sent"] is True and read_json(out)["reason"] in {"bad_response", "connection_error"}


def test_run_with_an_unknown_profile_exits_2_and_sends_nothing(root: Path, fake_cli):
    write_profiles(root, cli_profile(fake_cli))
    code, out, _ = run_cli(["part", "run", PART, "--input", str(CASE01), "--profile", "nope", "--confirm", "--json"], root)
    result = read_json(out)
    assert code == 2 and result["sent"] is False and result["reason"] == "profile_not_found" and not fake_cli.has_record()


def test_run_without_a_profiles_file_exits_2(root: Path):
    code, out, _ = run_cli(["part", "run", PART, "--input", str(CASE01), "--profile", "default", "--confirm", "--json"], root)
    assert code == 2 and read_json(out)["reason"] == "profiles_missing"


def test_run_exits_2_when_the_limit_is_reached(root: Path, fake_cli):
    write_profiles(root, cli_profile(fake_cli))
    write_usage(root, per_minute=1)
    answer_with(fake_cli, ANSWER)
    argv = ["part", "run", PART, "--input", str(CASE01), "--profile", "default", "--confirm", "--json"]
    assert run_cli(argv, root)[0] == 0
    code, out, err = run_cli(argv, root)
    result = read_json(out)
    assert code == 2 and result["sent"] is False and result["reason"] == "limit_reached"
    assert result["limit"] == {"name": "per_minute", "value": 1, "current": 1} and "上限" in err


def test_run_with_a_broken_usage_settings_file_exits_2(root: Path, fake_cli):
    write_profiles(root, cli_profile(fake_cli))
    (root / "llm-usage.toml").write_text("not = [valid", encoding="utf-8")
    code, out, _ = run_cli(["part", "run", PART, "--input", str(CASE01), "--profile", "default", "--confirm", "--json"], root)
    assert code == 2 and read_json(out)["reason"] == "usage_settings_invalid" and not fake_cli.has_record()


def test_run_with_custom_http_json_tells_that_cost_is_not_counted(root: Path):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]  # 何も待ち受けていないポート
    custom = {
        "url": f"http://127.0.0.1:{port}/ask",
        "auth": "none",
        "headers": {},
        "body": {"model": "{{model}}", "input": "{{prompt}}"},
        "answer_path": "result.text",
    }
    write_profiles(root, {"id": "default", "name": "custom", "api_format": "custom-http-json", "model": "m1", "base_url": None, "custom": custom})
    code, _, err = run_cli(["part", "run", PART, "--input", str(CASE01), "--profile", "default", "--confirm"], root, environ={"NO_PROXY": "127.0.0.1"})
    assert code == 1 and CUSTOM_COST_NOTICE in err  # つながらない（失敗）が、料金を数えない知らせは出る


# --- part eval：偽の LLM ---


def test_eval_with_the_fake_llm_passes_all_cases_and_touches_nothing(root: Path, fake_cli):
    write_profiles(root, cli_profile(fake_cli))
    code, out, err = run_cli(["part", "eval", PART, "--json"], root)
    result = read_json(out)
    assert code == 0 and err == ""
    assert list(result)[:3] == ["product", "version", "ok"] and result["ok"] is True
    assert result["llm"] == "fake" and result["repeat"] == 1 and result["task_id"] is None
    assert [(c["name"], c["status"], c["runs"], c["passed_runs"]) for c in result["cases"]] == [
        ("case01", "passed", 1, 1),
        ("case02", "passed", 1, 1),
    ]
    assert result["total"] == {"passed": 2, "failed": 0, "not_run": 0}
    assert result["calls"] == 2 and result["lock_matches"] is True
    assert no_data_dir(root) and not fake_cli.has_record()  # 本物のデータにも CLI にも触れない
    assert sorted(p.name for p in root.iterdir()) == ["llm-profiles.json"]


def test_eval_table_lists_each_case_and_the_total(root: Path):
    code, out, _ = run_cli(["part", "eval", PART], root)
    assert code == 0 and "case01" in out and "case02" in out and "合格" in out and "合計：合格 2・不合格 0・未実施 0" in out
    assert "偽の LLM" in out and not root.exists()


def test_eval_repeat_runs_each_case_n_times(root: Path):
    code, out, _ = run_cli(["part", "eval", PART, "--repeat", "3", "--json"], root)
    result = read_json(out)
    assert code == 0 and result["repeat"] == 3 and result["calls"] == 6
    assert all(c["runs"] == 3 and c["passed_runs"] == 3 for c in result["cases"])


def test_eval_does_not_hit_the_limits_with_the_fake_llm(root: Path):
    """本物なら1分5回で止まる。偽の LLM は6件以上（3 × 繰り返し 4 = 8 回）流しても止まらない。"""
    code, out, _ = run_cli(["part", "eval", PART, "--repeat", "4", "--json"], root)
    assert code == 0 and read_json(out)["calls"] == 8


def edit_case(places: PartPlaces, name: str, change) -> None:
    path = places.parts_dir / PART / "cases" / f"{name}.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    change(data)
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def test_eval_exits_1_with_the_reason_when_evidence_is_not_in_the_input(root: Path, places: PartPlaces):
    edit_case(places, "case01", lambda d: d["fake_response"].update(quotes=["入力にない文"]))
    code, out, err = run_cli(["part", "eval", PART, "--json"], root, places)
    result = read_json(out)
    assert code == 1 and result["ok"] is False and result["reason"] == "failed_cases"
    by_name = {c["name"]: c for c in result["cases"]}
    assert by_name["case01"]["status"] == "failed" and by_name["case02"]["status"] == "passed"
    assert by_name["case01"]["reasons"] == ["evidence: 根拠の文が入力に文字どおりありません"]
    assert result["total"] == {"passed": 1, "failed": 1, "not_run": 0}
    code, out, _ = run_cli(["part", "eval", PART], root, places)  # 表にも理由が出る
    assert code == 1 and "不合格" in out and "根拠の文が入力に文字どおりありません" in out


def test_eval_exits_1_when_the_decisive_string_is_missing(root: Path, places: PartPlaces):
    edit_case(places, "case02", lambda d: d.update(expect={"all": ["C-oom", "C-nothing"]}))
    code, out, _ = run_cli(["part", "eval", PART, "--json"], root, places)
    case = next(c for c in read_json(out)["cases"] if c["name"] == "case02")
    assert code == 1 and case["status"] == "failed" and "C-nothing" in case["reasons"][0] and "C-oom" not in case["reasons"][0]


def test_eval_marks_a_case_failed_when_the_fake_answer_does_not_fit_the_type(root: Path, places: PartPlaces):
    edit_case(places, "case01", lambda d: d.update(fake_response={"summary": "x"}))
    code, out, _ = run_cli(["part", "eval", PART, "--json"], root, places)
    result = read_json(out)
    case01 = result["cases"][0]
    assert code == 1 and case01["status"] == "failed" and case01["reasons"][0].startswith("失敗: schema_mismatch")
    assert result["cases"][1]["status"] == "passed"  # 次のケースへ進む


def test_eval_marks_a_case_failed_when_a_number_is_not_in_the_list(root: Path, places: PartPlaces):
    edit_case(places, "case01", lambda d: d["fake_response"].update(condition_numbers=[7]))
    code, out, _ = run_cli(["part", "eval", PART, "--json"], root, places)
    case01 = read_json(out)["cases"][0]
    assert code == 1 and case01["status"] == "failed" and "番号が一覧に無い" in case01["reasons"][0]


def test_eval_repeat_fails_a_case_that_fails_even_once(root: Path, places: PartPlaces):
    """N 回すべて合格したときだけ合格。最初の不合格で、そのケースの繰り返しをやめる。"""
    edit_case(places, "case01", lambda d: d.update(expect={"all": ["C-nothing"]}))
    code, out, _ = run_cli(["part", "eval", PART, "--repeat", "5", "--json"], root, places)
    case01 = read_json(out)["cases"][0]
    assert code == 1 and case01["status"] == "failed" and case01["runs"] == 1 and case01["passed_runs"] == 0


def test_eval_with_a_bad_case_runs_nothing_and_exits_2(root: Path, places: PartPlaces):
    edit_case(places, "case02", lambda d: d.update(unknown_item=1))
    code, out, err = run_cli(["part", "eval", PART, "--json"], root, places)
    result = read_json(out)
    assert code == 2 and result["reason"] == "bad_cases" and result["cases"] == [] and result["calls"] == 0
    assert "case02" in err and "知らない項目" in err


def test_eval_with_a_case_input_that_does_not_fit_the_input_type_exits_2(root: Path, places: PartPlaces):
    edit_case(places, "case02", lambda d: d["input"].update(text=1))
    code, out, err = run_cli(["part", "eval", PART, "--json"], root, places)
    assert code == 2 and read_json(out)["reason"] == "bad_cases" and "case02" in err and "text" in err


def test_eval_with_evidence_check_but_no_evidence_field_in_the_type_exits_2(root: Path, places: PartPlaces):
    path = places.parts_dir / PART / "part.py"
    text = path.read_text(encoding="utf-8").replace("evidence: list[str]", "proof: list[str]").replace("evidence=reply.quotes", "proof=reply.quotes")
    path.write_text(text, encoding="utf-8")
    code, out, err = run_cli(["part", "eval", PART, "--json"], root, places)
    assert code == 2 and read_json(out)["reason"] == "bad_cases" and read_json(out)["cases"] == []
    assert "evidence の欄がありません" in err and not root.exists()


@pytest.mark.parametrize("repeat", ["0", "21", "-1"])
def test_eval_repeat_out_of_range_exits_2(root: Path, repeat: str):
    code, out, _ = run_cli(["part", "eval", PART, "--repeat", repeat, "--json"], root)
    assert code == 2 and read_json(out)["reason"] == "bad_repeat"


def test_eval_repeat_that_is_not_a_number_exits_2(root: Path):
    assert run_cli(["part", "eval", PART, "--repeat", "many"], root)[0] == 2


def test_eval_repeat_limits_are_1_and_20(root: Path):
    assert run_cli(["part", "eval", PART, "--repeat", "1"], root)[0] == 0
    assert run_cli(["part", "eval", PART, "--repeat", "20"], root)[0] == 0


@pytest.mark.parametrize("extra", [["--profile", "default"], ["--confirm"]], ids=["profile-only", "confirm-only"])
def test_eval_with_only_one_of_profile_and_confirm_exits_2(root: Path, fake_cli, extra: list[str]):
    write_profiles(root, cli_profile(fake_cli))
    code, out, _ = run_cli(["part", "eval", PART, "--json", *extra], root)
    assert code == 2 and read_json(out)["reason"] == "needs_profile_and_confirm" and not fake_cli.has_record()


def test_eval_with_an_unknown_part_exits_2(root: Path):
    code, out, _ = run_cli(["part", "eval", "no_such_part", "--json"], root)
    assert code == 2 and read_json(out)["reason"] == "part_error"


# --- part eval：本物の道を、偽の CLI で ---


def single_case(places: PartPlaces) -> None:
    (places.parts_dir / PART / "cases" / "case02.json").unlink()


def test_eval_with_profile_and_confirm_runs_the_real_path_as_one_task(root: Path, fake_cli, places: PartPlaces):
    single_case(places)
    write_profiles(root, cli_profile(fake_cli))
    answer_with(fake_cli, ANSWER)
    code, out, err = run_cli(["part", "eval", PART, "--profile", "default", "--confirm", "--json"], root, places)
    result = read_json(out)
    assert code == 0, err
    assert result["llm"] == "profile" and result["profile"]["id"] == "default" and result["calls"] == 1
    assert [c["status"] for c in result["cases"]] == ["passed"]
    assert TASK_ID_PATTERN.fullmatch(result["task_id"])
    records = [json.loads(line) for line in (root / "data" / "tasks" / f"{result['task_id']}.jsonl").read_text("utf-8").splitlines()]
    called = [r for r in records if r["type"] == "part_called"]
    assert len(called) == 1 and called[0]["part"] == {"name": PART, "version": "1"} and called[0]["fragment_version"] == "sample_rule=v1"
    assert (root / "data" / "llm-usage.json").is_file()  # PC 全体の回数に数える


def test_eval_real_run_uses_one_task_for_all_cases_and_repeats(root: Path, fake_cli, places: PartPlaces):
    single_case(places)
    write_profiles(root, cli_profile(fake_cli))
    answer_with(fake_cli, ANSWER)
    code, out, _ = run_cli(["part", "eval", PART, "--profile", "default", "--confirm", "--repeat", "3", "--json"], root, places)
    result = read_json(out)
    assert code == 0 and result["calls"] == 3
    assert len(list((root / "data" / "tasks").glob("*.jsonl"))) == 1


def test_eval_real_run_stops_at_the_limit_and_reports_the_rest_as_not_run(root: Path, fake_cli):
    write_profiles(root, cli_profile(fake_cli))
    write_usage(root, per_minute=1)
    answer_with(fake_cli, ANSWER)  # case01 には合格する答え
    code, out, err = run_cli(["part", "eval", PART, "--profile", "default", "--confirm", "--json"], root)
    result = read_json(out)
    assert code == 4 and result["ok"] is False and result["reason"] == "incomplete"
    assert [c["status"] for c in result["cases"]] == ["passed", "not_run"]
    assert result["total"] == {"passed": 1, "failed": 0, "not_run": 1}
    assert result["limit"]["name"] == "per_minute" and "上限" in err


def test_eval_real_run_with_an_unknown_profile_exits_2_and_runs_nothing(root: Path, fake_cli):
    write_profiles(root, cli_profile(fake_cli))
    code, out, _ = run_cli(["part", "eval", PART, "--profile", "nope", "--confirm", "--json"], root)
    result = read_json(out)
    assert code == 2 and result["reason"] == "profile_not_found"
    assert [c["status"] for c in result["cases"]] == ["not_run", "not_run"] and not fake_cli.has_record()


def test_eval_real_run_exits_1_when_every_case_fails(root: Path, fake_cli, places: PartPlaces):
    """送れて、番号の誤りで不合格になったときは 1。"""
    write_profiles(root, cli_profile(fake_cli))
    answer_with(fake_cli, {**ANSWER, "condition_numbers": [9]})  # case01 は不合格になる
    code, out, _ = run_cli(["part", "eval", PART, "--profile", "default", "--confirm", "--json"], root, places)
    assert code == 1 and [c["status"] for c in read_json(out)["cases"]] == ["failed", "failed"]


def test_eval_real_run_counts_failed_attempts_in_the_task_record(root: Path, fake_cli):
    write_profiles(root, cli_profile(fake_cli))
    answer_with(fake_cli, "これは JSON ではありません")
    code, out, _ = run_cli(["part", "eval", PART, "--profile", "default", "--confirm", "--json"], root)
    result = read_json(out)
    assert code == 1 and result["calls"] == 4  # 2ケース × （1回目＋直し1回）
    assert all(c["status"] == "failed" for c in result["cases"])
