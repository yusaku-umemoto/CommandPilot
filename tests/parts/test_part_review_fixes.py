"""レビューの指摘（3件）の回帰テスト。

1. 部品が関所へ渡した既知の秘密の語を、CLI の出力と採点の伏せ字にも当てる
2. 送ったあとに止まった（型の直しを送れなかった・部品が誤った出力型を返した）ときも、送った履歴（sent・calls・作業の ID）を残す
3. 型が違う versions.lock は、例外で終わらず読み込みエラーとして扱う（run・eval は警告つきで動く）

偽の LLM・偽の CLI だけを使う。値はすべて架空。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from commandpilot.llm.gateway import NotSent, UserChoice, preview_request, reasons
from commandpilot.llm.gateway.fake import FAKE_PROFILE_ID, FakeClient, fake_gateway, fixed_response
from commandpilot.parts import lock as lock_mod
from commandpilot.parts.lock import KIND_LOCK_BROKEN, LockFileError, check_lock, read_lock, update_lock
from commandpilot.parts.spec import PartPlaces
from commandpilot.safety.masking import mask_text
from commandpilot.tasks.record import TaskRecord
from tests.parts.helpers import CASE01, PART, copy_places, read_json, run_cli
from tests.parts.test_part_cli import (
    ANSWER,
    BASE_INPUT,
    TASK_ID_PATTERN,
    answer_with,
    cli_profile,
    edit_case,
    input_file,
    write_profiles,
)
from tests.test_gateway import request

SECRET = "SECRETWORD-Zq9x"
MASK_MARK = "<既知の秘密>"
TASK_ID = "T20261115-093012-a1b2"


@pytest.fixture
def root(tmp_path: Path) -> Path:
    return tmp_path / "root"


@pytest.fixture
def places(tmp_path: Path) -> PartPlaces:
    return copy_places(tmp_path / "copy")


# --- 1. 既知の秘密の語を、出力にも伏せる ---


def test_run_hides_the_known_secret_the_part_passed_to_the_gateway_in_the_output(root: Path, fake_cli, tmp_path: Path):
    write_profiles(root, cli_profile(fake_cli))
    answer_with(fake_cli, {**ANSWER, "summary": f"{SECRET} が見つかった", "quotes": [f"鍵は {SECRET}"]})
    path = input_file(tmp_path, {**BASE_INPUT, "known_secrets": [SECRET]})
    code, out, err = run_cli(["part", "run", PART, "--input", str(path), "--profile", "default", "--confirm", "--json"], root)
    result = read_json(out)
    assert code == 0, err
    assert SECRET not in out + err  # 標準出力・標準エラーのどこにも原文が無い
    assert MASK_MARK in result["output"]["summary"] and MASK_MARK in result["output"]["evidence"][0]
    assert SECRET not in fake_cli.record()["stdin"]  # 送った文でも伏せてある（従来どおり）
    records = (root / "data" / "tasks" / f"{result['task_id']}.jsonl").read_text("utf-8")
    assert SECRET not in records  # 作業記録でも伏せてある（従来どおり）


def test_run_table_output_hides_the_known_secret_too(root: Path, fake_cli, tmp_path: Path):
    write_profiles(root, cli_profile(fake_cli))
    answer_with(fake_cli, {**ANSWER, "summary": f"{SECRET} が見つかった"})
    path = input_file(tmp_path, {**BASE_INPUT, "known_secrets": [SECRET]})
    code, out, err = run_cli(["part", "run", PART, "--input", str(path), "--profile", "default", "--confirm"], root)
    assert code == 0 and SECRET not in out + err and MASK_MARK in out


def test_the_secret_is_hidden_even_when_it_is_the_whole_answer_value(root: Path, fake_cli, tmp_path: Path):
    """単独の秘密語（行の形が何でもない語）を LLM が返しても、出力に残らない。"""
    write_profiles(root, cli_profile(fake_cli))
    answer_with(fake_cli, {**ANSWER, "summary": SECRET})
    path = input_file(tmp_path, {**BASE_INPUT, "known_secrets": [SECRET]})
    code, out, _ = run_cli(["part", "run", PART, "--input", str(path), "--profile", "default", "--confirm", "--json"], root)
    assert code == 0 and SECRET not in out and MASK_MARK in read_json(out)["output"]["summary"]


def test_a_value_that_is_not_a_known_secret_is_left_alone(root: Path, fake_cli):
    write_profiles(root, cli_profile(fake_cli))
    answer_with(fake_cli, {**ANSWER, "summary": "ふつうの要約"})
    code, out, _ = run_cli(["part", "run", PART, "--input", str(CASE01), "--profile", "default", "--confirm", "--json"], root)
    assert code == 0 and read_json(out)["output"]["summary"] == "ふつうの要約"


def test_eval_scores_evidence_against_the_input_masked_with_the_known_secret(root: Path, places: PartPlaces):
    """本物の LLM は伏せ字の後の文を見ている。既知の秘密を伏せた文からの引用も、入力にある文として合格にする。"""

    text = f"web01 {SECRET} ens3 は up です。\nログに link flap はありません。"
    masked_first_line = mask_text(text, (SECRET,)).text.splitlines()[0]  # 本物の LLM が見る、1行目
    assert SECRET not in masked_first_line and masked_first_line != text.splitlines()[0]

    def change(data: dict) -> None:
        data["input"]["text"] = text
        data["input"]["known_secrets"] = [SECRET]
        data["fake_response"]["quotes"] = [masked_first_line]

    edit_case(places, "case01", change)
    code, out, _ = run_cli(["part", "eval", PART, "--json"], root, places)
    assert code == 0 and read_json(out)["cases"][0]["status"] == "passed"

    edit_case(places, "case01", lambda d: d["fake_response"].update(quotes=["web01 ens3 は up です。"]))  # どちらでもない文
    code, out, _ = run_cli(["part", "eval", PART, "--json"], root, places)
    assert code == 1 and read_json(out)["cases"][0]["status"] == "failed"


def test_dry_run_hides_the_known_secret_in_the_prompt(root: Path, tmp_path: Path):
    path = input_file(tmp_path, {**BASE_INPUT, "text": f"web01 {SECRET} up", "known_secrets": [SECRET]})
    code, out, _ = run_cli(["part", "run", PART, "--input", str(path), "--dry-run", "--json"], root)
    assert code == 0 and SECRET not in out and MASK_MARK in read_json(out)["prompt"]


# --- 2. 送ったあとに止まっても、送った履歴を残す ---


def pad_prompt_to(places: PartPlaces, root: Path, profile_args: list[str], target: int = 59_990) -> int:
    """prompt.md を、組み立てた最初の送信文が target 文字になるまで長くする。長さを返す。"""
    path = places.parts_dir / PART / "prompt.md"
    base = path.read_text(encoding="utf-8")

    def length(n: int) -> int:
        path.write_text(base + "あ" * n + "\n", encoding="utf-8")
        _code, out, _err = run_cli(["part", "run", PART, "--input", str(CASE01), "--dry-run", "--json", *profile_args], root, places)
        return len(read_json(out)["prompt"])

    first = length(1000)
    n = 1000 + target - first
    assert length(n) == target
    return target


def test_gateway_reports_the_first_send_when_the_repair_request_is_too_long(tmp_path: Path):
    """最初の送信文が上限ぎりぎりで、型を直す依頼が長さの上限を超える。1回目は送ってあるので calls=1。"""
    client = FakeClient(fixed_response({"status": "ok"}))  # count が無い＝型に合わない
    gateway = fake_gateway(tmp_path, client)
    task = TaskRecord(tmp_path / "data", TASK_ID)

    def make(n: int):
        return request(instruction="あ" * n)

    n = 1000
    n += 59_990 - len(preview_request(make(n), typed_api=False).prompt)  # CLI の形式（例を足す）
    assert len(preview_request(make(n), typed_api=False).prompt) == 59_990
    result = gateway.ask(make(n), profile_id=FAKE_PROFILE_ID, permission=UserChoice(FAKE_PROFILE_ID), task=task)
    assert result == NotSent(reasons.TOO_LONG, profile=result.profile, calls=1)
    assert len(client.prompts) == 1  # 偽の接続は1回呼ばれている
    assert [r["type"] for r in task.read()] == ["part_called", "part_answered"]


def test_a_not_sent_without_any_send_has_zero_calls(tmp_path: Path):
    gateway = fake_gateway(tmp_path, FakeClient(fixed_response("x")))
    task = TaskRecord(tmp_path / "data", TASK_ID)
    result = gateway.ask(request(instruction="x"), profile_id="nope", permission=UserChoice("nope"), task=task)
    assert isinstance(result, NotSent) and result.calls == 0 and result.reason == reasons.PROFILE_NOT_FOUND


def test_run_reports_sent_true_and_the_task_id_when_the_repair_request_is_too_long(root: Path, fake_cli, places: PartPlaces):
    write_profiles(root, cli_profile(fake_cli))
    pad_prompt_to(places, root, ["--profile", "default"])
    answer_with(fake_cli, {"summary": "x"})  # 型に合わない答え
    argv = ["part", "run", PART, "--input", str(CASE01), "--profile", "default", "--confirm", "--json"]
    code, out, err = run_cli(argv, root, places)
    result = read_json(out)
    assert code == 1 and result["ok"] is False
    assert result["sent"] is True and result["calls"] == 1 and result["reason"] == "too_long"
    assert TASK_ID_PATTERN.fullmatch(result["task_id"])
    assert "送りましたが" in err
    assert len(fake_cli.record()["stdin"]) == 59_990  # 実際に1回だけ送った
    records = [json.loads(line) for line in (root / "data" / "tasks" / f"{result['task_id']}.jsonl").read_text("utf-8").splitlines()]
    assert [r["type"] for r in records] == ["part_called", "part_answered"]


def test_eval_fake_marks_the_case_failed_when_the_repair_request_is_too_long(root: Path, fake_cli, places: PartPlaces):
    write_profiles(root, cli_profile(fake_cli))  # 偽の LLM も claude-code-cli の扱い。長さはその形式（例を足す）で合わせる
    pad_prompt_to(places, root, ["--profile", "default"])
    prompt_path = places.parts_dir / PART / "prompt.md"
    assert prompt_path.stat().st_size > 100_000
    edit_case(places, "case01", lambda d: d.update(fake_response={"summary": "x"}))
    code, out, _ = run_cli(["part", "eval", PART, "--json"], root, places)
    result = read_json(out)
    case01, case02 = result["cases"]
    assert code == 1 and case01["status"] == "failed" and "型の直しを送れませんでした" in case01["reasons"][0]
    assert case01["runs"] == 1 and case02["status"] == "passed"  # 次のケースへ進む
    assert result["calls"] == 2  # 送った分（case01 の1回目と case02）が数えられている


def break_the_return_type(places: PartPlaces) -> None:
    """LLM を呼んだあと、出力の型ではない値を返す部品にする。"""
    path = places.parts_dir / PART / "part.py"
    text = path.read_text(encoding="utf-8")
    start = text.index("def run(")
    path.write_text(text[:start] + "def run(llm, value):\n    llm.ask(EchoReply)\n    return {'summary': 'x'}\n", encoding="utf-8")


def test_run_reports_the_send_when_the_part_returns_a_wrong_output_type(root: Path, fake_cli, places: PartPlaces):
    break_the_return_type(places)
    write_profiles(root, cli_profile(fake_cli))
    answer_with(fake_cli, ANSWER)
    code, out, err = run_cli(["part", "run", PART, "--input", str(CASE01), "--profile", "default", "--confirm", "--json"], root, places)
    result = read_json(out)
    assert code == 1 and result["sent"] is True and result["reason"] == "part_error" and result["calls"] == 1
    assert TASK_ID_PATTERN.fullmatch(result["task_id"])  # 作業の ID を失わない
    assert (root / "data" / "tasks" / f"{result['task_id']}.jsonl").is_file()
    assert "出力の型" in err and fake_cli.has_record()


def test_eval_reports_the_send_when_the_part_returns_a_wrong_output_type(root: Path, fake_cli, places: PartPlaces):
    break_the_return_type(places)
    write_profiles(root, cli_profile(fake_cli))
    answer_with(fake_cli, ANSWER)
    code, out, _ = run_cli(["part", "eval", PART, "--profile", "default", "--confirm", "--json"], root, places)
    result = read_json(out)
    assert code == 1 and result["reason"] == "part_error" and result["calls"] == 1
    assert TASK_ID_PATTERN.fullmatch(result["task_id"]) and [c["status"] for c in result["cases"]] == ["not_run", "not_run"]


def test_a_part_error_before_any_send_still_exits_2_and_reports_not_sent(root: Path, fake_cli, places: PartPlaces):
    """LLM を呼ぶ前に部品が止まる（呼ばずに返す）なら、送っていない。"""
    path = places.parts_dir / PART / "part.py"
    text = path.read_text(encoding="utf-8")
    path.write_text(text[: text.index("def run(")] + "def run(llm, value):\n    return {'summary': 'x'}\n", encoding="utf-8")
    write_profiles(root, cli_profile(fake_cli))
    code, out, _ = run_cli(["part", "run", PART, "--input", str(CASE01), "--profile", "default", "--confirm", "--json"], root, places)
    result = read_json(out)
    assert code == 2 and result["sent"] is False and result["calls"] == 0 and not fake_cli.has_record()


# --- 3. 型が違う versions.lock ---

BAD_LOCKS = {
    "parts-is-a-number": "parts = 1\n",
    "parts-is-a-string": 'parts = "bad"\n',
    "parts-is-an-empty-array": "parts = []\n",
    "parts-is-zero": "parts = 0\n",
    "fragments-is-a-string": 'fragments = "bad"\n',
    "fragments-is-a-number": "fragments = 1\n",
    "fragments-is-an-empty-array": "fragments = []\n",
    "part-name-is-a-number": "[parts]\necho_summary = 1\n",
    "version-entry-is-a-string": '[parts.echo_summary]\n"1" = "bad"\n',
    "entry-fragments-is-a-string": '[parts.echo_summary."1"]\nprompt_sha256 = "x"\nfragments = "bad"\n',
    "entry-digest-is-a-number": '[parts.echo_summary."1"]\nprompt_sha256 = 1\nfragments = {}\n',
    "entry-fragment-version-is-a-number": '[parts.echo_summary."1"]\nprompt_sha256 = "x"\nfragments = { sample_rule = 1 }\n',
    "entry-has-an-unknown-item": '[parts.echo_summary."1"]\nprompt_sha256 = "x"\nfragments = {}\nextra = 1\n',
    "fragment-versions-is-a-string": '[fragments]\nsample_rule = "bad"\n',
    "fragment-hash-is-a-number": "[fragments.sample_rule]\nv1 = 1\n",
    "fragment-version-key-is-not-a-version": '[fragments.sample_rule]\nlatest = "x"\n',
    "unknown-top-level-item": "other = 1\n",
}


@pytest.mark.parametrize("text", list(BAD_LOCKS.values()), ids=list(BAD_LOCKS))
def test_a_lock_with_wrong_types_is_a_read_error_not_an_exception(places: PartPlaces, text: str):
    places.lock_file.write_text(text, encoding="utf-8")
    with pytest.raises(LockFileError):
        read_lock(places.lock_file)
    assert {p.kind for p in check_lock(places)} == {KIND_LOCK_BROKEN}
    result = update_lock(places)
    assert not result.written and [p.kind for p in result.refused] == [KIND_LOCK_BROKEN]
    assert places.lock_file.read_text(encoding="utf-8") == text  # 壊れたロックは書き換えない


@pytest.mark.parametrize("text", list(BAD_LOCKS.values()), ids=list(BAD_LOCKS))
def test_run_and_eval_still_work_with_a_wrongly_typed_lock_and_warn(root: Path, places: PartPlaces, text: str):
    places.lock_file.write_text(text, encoding="utf-8")
    code, out, err = run_cli(["part", "run", PART, "--input", str(CASE01), "--dry-run", "--json"], root, places)
    assert code == 0 and read_json(out)["lock_matches"] is False and "警告" in err and "versions.lock" in err
    code, out, err = run_cli(["part", "eval", PART, "--json"], root, places)
    assert code == 0 and read_json(out)["lock_matches"] is False and "警告" in err


def test_the_dev_module_reports_a_wrongly_typed_lock(places: PartPlaces, capsys):
    places.lock_file.write_text("parts = 1\n", encoding="utf-8")
    args = ["--parts-dir", str(places.parts_dir), "--fragments-dir", str(places.fragments_dir), "--lock-file", str(places.lock_file)]
    assert lock_mod.main(["check", *args]) == 1 and "versions.lock" in capsys.readouterr().err
    assert lock_mod.main(["update", *args]) == 1


def test_a_correct_lock_is_still_read(places: PartPlaces):
    lock = read_lock(places.lock_file)
    assert set(lock.parts) == {PART} and set(lock.fragments["sample_rule"]) == {"v1", "v2"}


# --- 4. 停止の理由・採点の理由にも、既知の秘密語を伏せる ---

SECRET_NUMBER = 73469821  # 条件番号として返されても、原文を出さない（数字だけの秘密語）


def secret_input(tmp_path: Path) -> Path:
    return input_file(tmp_path, {**BASE_INPUT, "known_secrets": [str(SECRET_NUMBER)]})


@pytest.mark.parametrize("extra", [["--json"], []], ids=["json", "table"])
def test_run_hides_a_known_secret_returned_as_a_condition_number(root: Path, fake_cli, tmp_path: Path, extra: list[str]):
    write_profiles(root, cli_profile(fake_cli))
    answer_with(fake_cli, {**ANSWER, "condition_numbers": [SECRET_NUMBER]})
    code, out, err = run_cli(
        ["part", "run", PART, "--input", str(secret_input(tmp_path)), "--profile", "default", "--confirm", *extra], root
    )
    assert code == 1 and "番号" in out + err and "一覧" in out + err  # 理由は出る
    assert str(SECRET_NUMBER) not in out + err
    assert MASK_MARK in out + err


def test_eval_hides_a_known_secret_returned_as_a_condition_number(root: Path, places: PartPlaces):
    def change(data: dict) -> None:
        data["input"]["known_secrets"] = [str(SECRET_NUMBER)]
        data["fake_response"]["condition_numbers"] = [SECRET_NUMBER]

    edit_case(places, "case01", change)
    for extra in (["--json"], []):
        code, out, err = run_cli(["part", "eval", PART, *extra], root, places)
        assert code == 1 and "番号が一覧に無い" in out
        assert str(SECRET_NUMBER) not in out + err


@pytest.mark.parametrize("extra", [["--json"], []], ids=["json", "table"])
def test_eval_hides_a_known_secret_written_in_the_decisive_string_when_the_case_fails(
    root: Path, places: PartPlaces, extra: list[str]
):
    def change(data: dict) -> None:
        data["input"]["known_secrets"] = [str(SECRET_NUMBER)]
        data["expect"] = {"all": [f"鍵は{SECRET_NUMBER}です", "C-link"]}  # 出力に無いので不合格になる

    edit_case(places, "case01", change)
    code, out, err = run_cli(["part", "eval", PART, *extra], root, places)
    assert code == 1 and "決め手が出力にありません" in out  # 不合格の理由は出る
    assert str(SECRET_NUMBER) not in out + err


def test_eval_hides_a_known_secret_in_the_failure_reason_with_the_real_path(root: Path, fake_cli, places: PartPlaces):
    def change(data: dict) -> None:
        data["input"]["known_secrets"] = [str(SECRET_NUMBER)]
        data["expect"] = {"any": [str(SECRET_NUMBER)]}

    edit_case(places, "case01", change)
    write_profiles(root, cli_profile(fake_cli))
    answer_with(fake_cli, ANSWER)
    code, out, err = run_cli(["part", "eval", PART, "--profile", "default", "--confirm", "--json"], root, places)
    assert code == 1 and read_json(out)["cases"][0]["status"] == "failed"
    assert str(SECRET_NUMBER) not in out + err


def test_without_a_known_secret_the_reasons_keep_the_plain_numbers(root: Path, fake_cli, tmp_path: Path):
    """秘密語として渡されていない番号は、これまでどおり理由に出る。"""
    write_profiles(root, cli_profile(fake_cli))
    answer_with(fake_cli, {**ANSWER, "condition_numbers": [SECRET_NUMBER]})
    code, _out, err = run_cli(["part", "run", PART, "--input", str(CASE01), "--profile", "default", "--confirm"], root)
    assert code == 1 and f"番号 {SECRET_NUMBER} は一覧（1〜2）にありません" in err
