"""見本の部品 echo_summary（テスト専用。製品の流れでは使わない）：偽の LLM で動き、番号が ID に直る。

製品の部品のテストは、ADR-0020 の図の「部品のフォルダの test_part.py」ではなく、tests/parts/test_<部品名>.py に置く
（pytest と crewpilot.toml の対象を変えないため）。この見本もその置き方に合わせる。
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from commandpilot.llm.gateway import LimitReached, NotSent, Preview, UserChoice, preview_request
from commandpilot.llm.gateway.fake import FAKE_PROFILE_ID, FakeClient, fake_gateway, fixed_response
from commandpilot.parts.loader import load_part_by_name, run_part
from commandpilot.parts.runtime import (
    STOP_BAD_NUMBER,
    STOP_DRY_RUN,
    STOP_FAILED,
    LlmPort,
    PartDone,
    PartHalted,
    PartStopped,
)
from commandpilot.parts.spec import PartError
from commandpilot.tasks.record import TaskRecord
from tests.parts.helpers import PART, PART_FOLDER, copy_places, fixture_places

TASK_ID = "T20261115-093012-a1b2"
INPUT = {
    "text": "web01 の ens3 は up です。\nログに link flap はありません。",
    "conditions": [{"id": "C-link", "text": "ens3 が up である"}, {"id": "C-flap", "text": "link flap が起きていない"}],
}
GOOD = {"summary": "web01 の ens3 は up", "quotes": ["ens3 は up です。"], "condition_numbers": [2, 1]}


def run_with_fake(tmp_path: Path, response, input_data=None, places=None):
    places = places or fixture_places()
    part = load_part_by_name(places, PART)
    client = FakeClient(fixed_response(response))
    gateway = fake_gateway(tmp_path, client)
    task = TaskRecord(tmp_path / "data", TASK_ID)

    def send(request):
        return gateway.ask(request, profile_id=FAKE_PROFILE_ID, permission=UserChoice(FAKE_PROFILE_ID), task=task)

    result = run_part(part, part.input_model.model_validate(input_data or INPUT), send)
    return result, client, task


def test_the_part_runs_with_a_fake_llm_and_numbers_become_ids(tmp_path: Path):
    result, _client, _task = run_with_fake(tmp_path, GOOD)
    assert isinstance(result, PartDone)
    output = result.output.model_dump()
    assert output == {
        "summary": "web01 の ens3 は up",
        "evidence": ["ens3 は up です。"],
        "matched_condition_ids": ["C-flap", "C-link"],  # 答えの番号 [2, 1] を、コードが ID に直した
    }
    assert result.answered.calls == 1


def test_the_llm_sees_numbers_not_ids_inside_an_untrusted_data_block(tmp_path: Path):
    _result, client, _task = run_with_fake(tmp_path, GOOD)
    [sent] = client.prompts
    assert '<device_output source="完了の条件">\n1. ens3 が up である\n2. link flap が起きていない\n</device_output>' in sent
    assert "C-link" not in sent and "C-flap" not in sent  # ID は LLM に見せない
    assert sent.startswith("【見本の決まり】")  # 指示文は断片 → prompt.md の順


def test_the_work_record_has_the_part_name_version_and_fragment_versions(tmp_path: Path):
    _result, _client, task = run_with_fake(tmp_path, GOOD)
    called = task.read()[0]
    assert called["part"] == {"name": PART, "version": "1"} and called["fragment_version"] == "sample_rule=v1"


def test_a_number_that_is_not_in_the_list_stops_the_part(tmp_path: Path):
    result, _client, _task = run_with_fake(tmp_path, {**GOOD, "condition_numbers": [1, 5]})
    assert isinstance(result, PartHalted) and result.reason == STOP_BAD_NUMBER
    assert result.detail == "番号 5 は一覧（1〜2）にありません"
    assert result.answered is not None and result.answered.calls == 1  # 関所は答えた（回数は数える）


def test_zero_and_negative_numbers_stop_the_part(tmp_path: Path):
    for bad in (0, -1):
        result, _client, _task = run_with_fake(tmp_path / str(bad), {**GOOD, "condition_numbers": [bad]})
        assert isinstance(result, PartHalted) and result.reason == STOP_BAD_NUMBER


def test_an_answer_that_does_not_fit_the_type_is_a_failure(tmp_path: Path):
    result, _client, _task = run_with_fake(tmp_path, {"summary": "x"})
    assert isinstance(result, PartHalted) and result.reason == STOP_FAILED


def test_an_empty_list_of_numbers_is_fine(tmp_path: Path):
    result, _client, _task = run_with_fake(tmp_path, {**GOOD, "condition_numbers": []})
    assert isinstance(result, PartDone) and result.output.matched_condition_ids == []


# --- 口の決まり ---


def test_the_port_allows_one_call_only():
    part = load_part_by_name(fixture_places(), PART)
    reply_model = part.run.__globals__["EchoReply"]  # LLM の答えの型（part.py の中）
    port = LlmPort(part.spec, lambda request: preview_request(request, typed_api=True))
    with pytest.raises(PartStopped) as first:
        port.ask(reply_model, ())  # 1回目：送り口は dry-run なので、中身を見るだけで止まる
    assert first.value.reason == STOP_DRY_RUN and isinstance(first.value.preview, Preview)
    with pytest.raises(RuntimeError, match="1回だけ"):
        port.ask(reply_model, ())


def test_dry_run_stops_the_part_with_the_preview():
    part = load_part_by_name(fixture_places(), PART)
    result = run_part(part, part.input_model.model_validate(INPUT), lambda request: preview_request(request, typed_api=False))
    assert isinstance(result, PartHalted) and result.reason == STOP_DRY_RUN
    assert result.preview is not None and result.preview.example_included is True and result.answered is None


def test_a_refusal_from_the_gateway_stops_the_part_as_not_sent():
    part = load_part_by_name(fixture_places(), PART)
    result = run_part(part, part.input_model.model_validate(INPUT), lambda request: NotSent("no_permission"))
    assert isinstance(result, PartHalted) and result.reason == "not_sent" and result.result == NotSent("no_permission")


def test_a_limit_from_the_gateway_stops_the_part_as_limit_reached():
    part = load_part_by_name(fixture_places(), PART)
    limit = LimitReached("per_minute", 5, 5)
    result = run_part(part, part.input_model.model_validate(INPUT), lambda request: limit)
    assert isinstance(result, PartHalted) and result.reason == "limit_reached" and result.result == limit


def test_a_part_that_never_calls_the_llm_is_a_part_error(tmp_path: Path):
    places = copy_places(tmp_path)
    path = places.parts_dir / PART / "part.py"
    text = path.read_text(encoding="utf-8")
    start = text.index("def run(")
    path.write_text(
        text[:start] + "def run(llm, value):\n    return EchoOutput(summary='x', evidence=[], matched_condition_ids=[])\n",
        encoding="utf-8",
    )
    with pytest.raises(PartError, match="呼びませんでした"):
        run_with_fake(tmp_path / "work", GOOD, places=places)


def test_a_part_that_returns_the_wrong_type_is_a_part_error(tmp_path: Path):
    places = copy_places(tmp_path)
    path = places.parts_dir / PART / "part.py"
    text = path.read_text(encoding="utf-8")
    start = text.index("def run(")
    path.write_text(
        text[:start] + "def run(llm, value):\n    llm.ask(EchoReply)\n    return {'summary': 'x'}\n", encoding="utf-8"
    )
    with pytest.raises(PartError, match="出力の型"):
        run_with_fake(tmp_path / "work", GOOD, places=places)


# --- 部品は関所だけを通る ---


def test_the_sample_part_imports_only_the_allowed_modules():
    """部品は端末・作業記録・伏せ字・接続の部品を import しない（関所と部品の枠だけを使う）。"""
    tree = ast.parse((PART_FOLDER / "part.py").read_text(encoding="utf-8"))
    modules = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            modules.add(node.module or "")
    forbidden = ("terminal", "tasks", "safety", "llm.clients", "flows", "cli", "settings")
    assert not [m for m in modules if any(m.startswith(f"commandpilot.{name}") for name in forbidden)]
    assert {"commandpilot.llm.gateway", "commandpilot.parts.runtime", "commandpilot.parts.numbering"} <= modules
