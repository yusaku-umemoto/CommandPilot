"""製品の部品 read_output（REQ-06）：偽の LLM で5件のケースが合格し、根拠の確かめが働き、長い出力・事実の数・伏せ字が決めどおり動く。

偽の LLM・127.0.0.1 だけを使う（本物の LLM・外のネットワークには接続しない）。値はすべて架空。
製品の部品のテストは、ADR-0020 の図の「部品のフォルダの test_part.py」ではなく、この場所（tests/parts/）に置く。
"""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

import pytest

from commandpilot.llm.gateway import HEAD_CHARS, TAIL_CHARS, UserChoice, cut_middle
from commandpilot.llm.gateway.fake import FAKE_PROFILE_ID, FakeClient, fake_gateway, fixed_response
from commandpilot.parts.loader import load_part_by_name, run_part
from commandpilot.parts.runtime import PartDone
from commandpilot.parts.spec import PRODUCT_FRAGMENTS_DIR, PRODUCT_PARTS_DIR, PartPlaces
from commandpilot.safety.masking import mask_text
from commandpilot.tasks.record import TaskRecord
from tests.parts.helpers import read_json, run_cli

PART = "read_output"
PRODUCT = PartPlaces()
CASES_DIR = PRODUCT_PARTS_DIR / PART / "cases"
CASE_NAMES = [
    "case01_nginx_upstream_refused",
    "case02_df_var_full",
    "case03_journalctl_restart_loop",
    "case04_ss_port_not_listening",
    "case05_long_output",
]
TASK_ID = "T20261115-093012-a1b2"
OUTPUT_BLOCK = re.compile(r'<device_output source="出力">\n(.*)\n</device_output>', re.DOTALL)
OMITTED_NOTE = "事実が20件を超えたため残りを省いた"


@pytest.fixture
def root(tmp_path: Path) -> Path:
    return tmp_path / "root"


def load_case(name: str) -> dict:
    return json.loads((CASES_DIR / f"{name}.json").read_text(encoding="utf-8"))


def copy_product(tmp_path: Path) -> PartPlaces:
    """製品の部品・断片・ロックを一時フォルダへ写す（ケースを書き換えて採点するテスト用）。"""
    ignore = shutil.ignore_patterns("__pycache__")
    parts = tmp_path / "copy" / "parts"
    fragments = tmp_path / "copy" / "fragments"
    shutil.copytree(PRODUCT_PARTS_DIR, parts, ignore=ignore)
    shutil.copytree(PRODUCT_FRAGMENTS_DIR, fragments, ignore=ignore)
    return PartPlaces(parts, fragments, parts / "versions.lock")


def edit_case(places: PartPlaces, name: str, change) -> None:
    path = places.parts_dir / PART / "cases" / f"{name}.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    change(data)
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def dry_run_prompt(root: Path, name: str) -> str:
    """ケースの入力を中身を見るだけで流し、伏せ字・切り取りの後に送る文の全体を返す。"""
    argv = ["part", "run", PART, "--input", str(CASES_DIR / f"{name}.json"), "--dry-run", "--json"]
    code, out, err = run_cli(argv, root, PRODUCT)
    assert code == 0, err
    return read_json(out)["prompt"]


def sent_output_block(prompt: str) -> str:
    match = OUTPUT_BLOCK.search(prompt)
    assert match is not None
    return match.group(1)


def run_with_fake(tmp_path: Path, response, input_data: dict):
    part = load_part_by_name(PRODUCT, PART)
    client = FakeClient(fixed_response(response))
    gateway = fake_gateway(tmp_path, client)
    task = TaskRecord(tmp_path / "data", TASK_ID)

    def send(request):
        return gateway.ask(request, profile_id=FAKE_PROFILE_ID, permission=UserChoice(FAKE_PROFILE_ID), task=task)

    result = run_part(part, part.input_model.model_validate(input_data), send)
    return result, client


def input_with(output: str) -> dict:
    return {"question": "異常はあるか。", "command": "tail -n 200 /var/log/app.log", "output": output}


def lines_of(count: int, width: int = 100) -> str:
    """1行が width 文字（改行を含む）の、中身の違う行を count 行。伏せ字が当たらない文面。"""
    rows = []
    for i in range(count):
        head = f"{i:04d} web01 app: status ok, nothing to report for job"
        rows.append(head + " ok" * ((width - 1 - len(head)) // 3) + "." * ((width - 1 - len(head)) % 3) + "\n")
    assert all(len(row) == width for row in rows)
    return "".join(rows)


def facts_of(count: int) -> dict:
    return {
        "facts": [{"statement": f"事実 {i}", "evidence": f"0001 web01 app: status ok {i}"} for i in range(count)],
        "unknowns": ["最初のわからないこと"],
    }


# --- 部品の登録 ---


def test_part_list_shows_read_output_with_version_fragment_and_model_kind(root: Path):
    code, out, _ = run_cli(["part", "list", "--json"], root, PRODUCT)
    parts = {p["name"]: p for p in read_json(out)["parts"]}
    assert code == 0 and list(parts) == ["app_action", "device_list", "intake", "log_name_rule", "next_step", "read_judge", PART, "report", "usage_answer"]  # 製品の部品は REQ-06・REQ-08・REQ-38 の5件
    assert parts[PART]["version"] == 1 and parts[PART]["model"] == "fast"
    assert parts[PART]["fragments"] == {"evidence_rule": "v1"}


def test_the_product_has_the_five_cases():
    assert sorted(p.stem for p in CASES_DIR.glob("*.json")) == CASE_NAMES


# --- part eval（偽の LLM）---


def test_eval_with_the_fake_llm_passes_all_five_cases(root: Path):
    code, out, err = run_cli(["part", "eval", PART, "--json"], root, PRODUCT)
    result = read_json(out)
    assert code == 0, err
    assert result["ok"] is True and result["llm"] == "fake" and result["lock_matches"] is True
    assert [(c["name"], c["status"]) for c in result["cases"]] == [(name, "passed") for name in CASE_NAMES]
    assert result["total"] == {"passed": 5, "failed": 0, "not_run": 0}
    assert not root.exists()  # 本物のデータのフォルダには何もできない


@pytest.mark.parametrize("name", CASE_NAMES)
def test_every_case_has_decisive_strings_evidence_check_and_a_correct_example_answer(name: str):
    case = load_case(name)
    assert case["check_evidence"] is True
    assert case["expect"]["all"], "決め手の文字列がありません"
    reply = case["fake_response"]
    assert reply["facts"] and all(fact["statement"] and fact["evidence"] for fact in reply["facts"])
    assert reply["unknowns"]
    shown = json.dumps(reply, ensure_ascii=False)
    assert all(text in shown for text in case["expect"]["all"])
    assert set(case["input"]) == {"question", "command", "output"}


@pytest.mark.parametrize("name", CASE_NAMES)
def test_the_cases_use_only_example_addresses_and_host_names(name: str):
    text = json.dumps(load_case(name), ensure_ascii=False)
    for address in re.findall(r"\b\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}\b", text):
        assert address.startswith(("192.0.2.", "198.51.100.", "203.0.113.", "0.0.0.0")), address


# --- 採点の確かめ：根拠が入力に無い応答は不合格 ---


def test_eval_fails_when_the_evidence_is_a_sentence_that_is_not_in_the_input(root: Path, tmp_path: Path):
    places = copy_product(tmp_path)
    edit_case(places, CASE_NAMES[0], lambda d: d["fake_response"]["facts"][0].update(evidence="upstream は落ちている"))
    code, out, _ = run_cli(["part", "eval", PART, "--json"], root, places)
    result = read_json(out)
    by_name = {c["name"]: c for c in result["cases"]}
    assert code == 1 and result["ok"] is False and result["reason"] == "failed_cases"
    assert by_name[CASE_NAMES[0]]["status"] == "failed"
    assert by_name[CASE_NAMES[0]]["reasons"] == ["facts[0].evidence: 根拠の文が入力に文字どおりありません"]
    assert all(by_name[name]["status"] == "passed" for name in CASE_NAMES[1:])
    assert result["total"] == {"passed": 4, "failed": 1, "not_run": 0}


def test_eval_fails_when_the_evidence_is_reworded(root: Path, tmp_path: Path):
    places = copy_product(tmp_path)
    reworded = "/var is 95 percent full"  # 出力の「/var」「95%」を言い換えた文
    edit_case(places, CASE_NAMES[1], lambda d: d["fake_response"]["facts"][0].update(evidence=reworded))
    code, out, _ = run_cli(["part", "eval", PART, "--json"], root, places)
    case = next(c for c in read_json(out)["cases"] if c["name"] == CASE_NAMES[1])
    assert code == 1 and case["status"] == "failed"
    assert case["reasons"] == ["facts[0].evidence: 根拠の文が入力に文字どおりありません"]


def test_eval_fails_when_the_evidence_is_empty(root: Path, tmp_path: Path):
    places = copy_product(tmp_path)
    edit_case(places, CASE_NAMES[3], lambda d: d["fake_response"]["facts"][1].update(evidence=""))
    code, out, _ = run_cli(["part", "eval", PART, "--json"], root, places)
    case = next(c for c in read_json(out)["cases"] if c["name"] == CASE_NAMES[3])
    assert code == 1 and case["status"] == "failed"
    assert case["reasons"] == ["facts[1].evidence: 根拠が空です"]


def test_eval_fails_when_an_evidence_quote_joins_two_lines(root: Path, tmp_path: Path):
    places = copy_product(tmp_path)
    joined = "Nov 15 09:12:15 web01 systemd[1]: app-worker.service: Scheduled restart job, restart counter is at 5. Started"
    edit_case(places, CASE_NAMES[2], lambda d: d["fake_response"]["facts"][1].update(evidence=joined))
    code, out, _ = run_cli(["part", "eval", PART, "--json"], root, places)
    case = next(c for c in read_json(out)["cases"] if c["name"] == CASE_NAMES[2])
    assert code == 1 and case["reasons"] == ["facts[1].evidence: 根拠の文が入力に文字どおりありません"]


# --- 根拠が、実際に LLM へ届く文（伏せ字・切り取りの後）にある ---


@pytest.mark.parametrize("name", CASE_NAMES)
def test_every_evidence_quote_is_in_the_text_the_llm_actually_receives(root: Path, name: str):
    """長い出力の真ん中から引いた根拠は、採点では通ってしまう（切る前の入力と比べるため）。ここで、そういう根拠が無いことを守る。"""
    case = load_case(name)
    received = sent_output_block(dry_run_prompt(root, name))
    for fact in case["fake_response"]["facts"]:
        assert fact["evidence"] in received, fact["evidence"]


def test_dry_run_sends_the_question_the_command_and_the_output_as_three_untrusted_blocks(root: Path):
    case = load_case(CASE_NAMES[0])
    prompt = dry_run_prompt(root, CASE_NAMES[0])
    for source, key in (("知りたいこと", "question"), ("コマンド", "command"), ("出力", "output")):
        assert f'<device_output source="{source}">\n{case["input"][key].rstrip(chr(10))}\n</device_output>' in prompt
    assert prompt.index('source="知りたいこと"') < prompt.index('source="コマンド"') < prompt.index('source="出力"')
    assert case["input"]["question"] not in prompt.split("<device_output", 1)[0]  # 指示文には入っていない


# --- 長い出力の切り方 ---


def test_an_output_of_exactly_12000_chars_is_not_cut(tmp_path: Path):
    output = lines_of(120)
    assert len(output) == HEAD_CHARS + TAIL_CHARS
    _result, client = run_with_fake(tmp_path, facts_of(1), input_with(output))
    assert sent_output_block(client.prompts[0]) == output.rstrip("\n")  # 中略の印も入らない


def test_an_output_over_12000_chars_is_cut_exactly_like_the_gateway_rule(tmp_path: Path):
    output = lines_of(150)
    expected = cut_middle(output)
    assert expected is not None
    cut_text, omitted_lines = expected
    _result, client = run_with_fake(tmp_path, facts_of(1), input_with(output))
    assert sent_output_block(client.prompts[0]) == cut_text.rstrip("\n")
    assert f"\n（中略：{omitted_lines:,}行）\n" in sent_output_block(client.prompts[0])
    assert len(cut_text) <= HEAD_CHARS + TAIL_CHARS + 20  # 先頭4,000＋印＋末尾8,000


def test_a_cut_keeps_the_head_the_marker_and_the_tail(tmp_path: Path):
    output = lines_of(150)
    _result, client = run_with_fake(tmp_path, facts_of(1), input_with(output))
    block = sent_output_block(client.prompts[0])
    assert block.startswith(output[:HEAD_CHARS]) and block.endswith(output[-TAIL_CHARS:].rstrip("\n"))
    assert re.search(r"^（中略：\d+行）$", block, re.MULTILINE)
    assert "0045 web01" not in block  # 真ん中は省かれる


def test_a_slightly_long_output_that_would_not_get_shorter_is_not_cut(tmp_path: Path):
    output = "x" * 12_005  # 1行だけ。切っても印の分で短くならない（12,001〜12,009文字）ので、関所の決まりどおり切らない
    assert cut_middle(output) is None
    _result, client = run_with_fake(tmp_path, facts_of(1), input_with(output))
    assert sent_output_block(client.prompts[0]) == output


def test_case05_is_over_12000_chars_and_what_the_llm_receives_has_head_marker_and_tail(root: Path):
    case = load_case("case05_long_output")
    output = case["input"]["output"]
    assert len(output) > HEAD_CHARS + TAIL_CHARS
    received = sent_output_block(dry_run_prompt(root, "case05_long_output"))
    assert received.startswith(output[:HEAD_CHARS].rstrip("\n").splitlines()[0])
    assert re.search(r"^（中略：\d+行）$", received, re.MULTILINE)
    assert received.endswith(output.rstrip("\n").splitlines()[-1])
    assert "Link is Down" in received and len(received) < len(output)
    assert any("中略" in text for text in case["fake_response"]["unknowns"])  # わからないことに、省いた部分の話が入っている


def test_an_empty_output_is_accepted(tmp_path: Path):
    result, _client = run_with_fake(tmp_path, {"facts": [], "unknowns": ["出力が空なので、何もわからない"]}, input_with(""))
    assert isinstance(result, PartDone) and result.output.model_dump()["facts"] == []


# --- 事実の上限 ---


def test_more_than_20_facts_are_cut_to_the_first_20_and_the_note_is_added_last(tmp_path: Path):
    result, client = run_with_fake(tmp_path, facts_of(25), input_with(lines_of(3)))
    assert isinstance(result, PartDone)
    output = result.output.model_dump()
    assert [fact["statement"] for fact in output["facts"]] == [f"事実 {i}" for i in range(20)]
    assert output["unknowns"] == ["最初のわからないこと", OMITTED_NOTE]
    assert result.answered.calls == 1 and len(client.prompts) == 1  # 型の不一致で関所に直させない


def test_21_facts_are_also_cut(tmp_path: Path):
    result, _client = run_with_fake(tmp_path, facts_of(21), input_with(lines_of(3)))
    assert isinstance(result, PartDone) and len(result.output.facts) == 20
    assert result.output.unknowns[-1] == OMITTED_NOTE


def test_exactly_20_facts_get_no_note(tmp_path: Path):
    result, _client = run_with_fake(tmp_path, facts_of(20), input_with(lines_of(3)))
    assert isinstance(result, PartDone) and len(result.output.facts) == 20
    assert result.output.unknowns == ["最初のわからないこと"]


# --- 旧版の失敗の教訓：伏せ字の印があっても、パスは壊れていない前提で読める ---


def test_case03_keeps_the_path_intact_next_to_the_masked_marks_in_what_the_llm_receives(root: Path):
    case = load_case("case03_journalctl_restart_loop")
    assert "password=abc12345" in case["input"]["output"]
    received = sent_output_block(dry_run_prompt(root, "case03_journalctl_restart_loop"))
    assert "abc12345" not in received  # 秘密の値は送らない
    # 伏せ字の印がある（2026-12-09：形の印は、値になりうる語を `…` にする。数と秘密語は残る）
    assert "[top] … <num> … password …" in received
    assert "config service answered, continuing" in received  # 次の行はログの新しい記録なので巻き込まない（DriftPilot 7921456・REQ-375）
    assert "failed to read /etc/os-release: permission denied" in received  # パスは壊れていない
    assert received.count("/etc/os-release") == 5
    facts = case["fake_response"]["facts"]
    assert any("/etc/os-release" in fact["statement"] and "/etc/os-release" in fact["evidence"] for fact in facts)


def test_the_prompt_tells_the_llm_that_unmasked_paths_are_not_broken():
    part = load_part_by_name(PRODUCT, PART)
    assert "/etc/os-release" in part.spec.instruction and "パスが壊れているとは考えない" in part.spec.instruction


# --- 指示文と断片 ---


def test_the_instruction_has_the_evidence_fragment_first_and_the_main_points_of_prompt_md():
    part = load_part_by_name(PRODUCT, PART)
    instruction = part.spec.instruction
    assert part.spec.fragments == (("evidence_rule", "v1"),) and part.spec.model == "fast" and part.spec.version == 1
    assert instruction.startswith("【根拠の書き方の決まり】")
    assert "文字どおり" in instruction and "言い換え・要約・行のつなぎ合わせ・記号の補いはしない" in instruction  # 断片
    assert "伏せ字の印" in instruction and "根拠を写せない事柄は、事実に入れない" in instruction
    assert "20件まで" in instruction  # prompt.md
    assert "推測や原因の見立ては、事実に入れない" in instruction
    assert "わからないこととして" in instruction
    assert "（中略：N行）" in instruction and "省いた部分に何があったか" in instruction
    assert "出力の一覧に無い" in instruction
    assert instruction.index("【根拠の書き方の決まり】") < instruction.index("20件まで")


def test_the_instruction_has_no_json_of_the_reply_type():
    instruction = load_part_by_name(PRODUCT, PART).spec.instruction
    assert "{" not in instruction and "```" not in instruction


def test_the_input_and_output_field_names_are_the_ones_the_later_requests_read():
    part = load_part_by_name(PRODUCT, PART)
    assert list(part.input_model.model_fields) == ["question", "command", "output"]
    assert list(part.output_model.model_fields) == ["facts", "unknowns"]
    fact = part.output_model.model_json_schema()["$defs"]["Fact"]
    assert list(fact["properties"]) == ["statement", "evidence"]
    assert "maxItems" not in part.output_model.model_json_schema()["properties"]["facts"]  # 上限は型でなくコードで守る


# --- 伏せ字は全文に当ててから切る（秘密鍵の開始行が省かれても、本文が送られない） ---

KEY_BODY = "EXAMPLEONLYKEYBODY"  # 架空の鍵の本文の目印


def output_with_private_key_across_the_cut() -> str:
    """鍵の開始行は省かれる区間に、本文の後ろ半分は末尾に残る位置に置いた、約22,000文字の架空ログ。"""
    before = lines_of(60)  # 6,000文字。先頭の4,000文字より後ろ
    key = ["-----BEGIN RSA PRIVATE KEY-----\n"]
    key += [f"{KEY_BODY}{i:03d}abcDEF123456/+xyzPQR987654abcDEF123456/+xyzPQR9876\n" for i in range(120)]
    key.append("-----END RSA PRIVATE KEY-----\n")
    after = lines_of(70)  # 7,000文字。末尾の8,000文字に、鍵の本文の終わりの部分が入る
    return before + "".join(key) + after


def test_the_scenario_would_leak_if_the_output_were_cut_before_masking():
    """シナリオの確かめ：先に切ると、開始行が省かれて本文が末尾に残り、伏せ字が当たらない。"""
    output = output_with_private_key_across_the_cut()
    cut = cut_middle(output)
    assert cut is not None
    cut_text, _omitted = cut
    assert "BEGIN RSA PRIVATE KEY" not in cut_text and KEY_BODY in cut_text  # 開始行は省かれ、本文が末尾に残る
    # 先に切ると、開始行の判定（PEM のブロック）は当たらない。2026-12-09 からは、長い base64 だけの行を伏せる足しの規則が本文を伏せる
    assert KEY_BODY not in mask_text(cut_text, ()).text
    assert KEY_BODY not in mask_text(output, ()).text  # 全文なら伏せられる


def test_a_private_key_is_masked_even_when_its_begin_line_falls_in_the_omitted_part(tmp_path: Path):
    output = output_with_private_key_across_the_cut()
    assert len(output) > 20_000
    _result, client = run_with_fake(tmp_path, facts_of(1), input_with(output))
    [sent] = client.prompts
    assert KEY_BODY not in sent
    block = sent_output_block(sent)
    assert block.startswith(output[:HEAD_CHARS].splitlines()[0]) and re.search(r"^（中略：[\d,]+行）$", block, re.MULTILINE)
    assert len(block) < len(output)  # 伏せ字の後でも長いので、切られている


def test_a_private_key_is_masked_in_the_dry_run_prompt_too(root: Path, tmp_path: Path):
    path = tmp_path / "input.json"
    path.write_text(json.dumps(input_with(output_with_private_key_across_the_cut()), ensure_ascii=False), encoding="utf-8")
    code, out, err = run_cli(["part", "run", PART, "--input", str(path), "--dry-run", "--json"], root, PRODUCT)
    assert code == 0, err
    result = read_json(out)
    assert KEY_BODY not in result["prompt"] and KEY_BODY not in out
    assert [t["source"] for t in result["truncated_data"]] == ["出力"]  # 切ったことが、切ったデータの記録に出る
