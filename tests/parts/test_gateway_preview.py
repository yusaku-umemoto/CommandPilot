"""関所の「送らずに組み立てる口」（preview_request）と、偽の LLM を差し込んだ関所（fake_gateway）。

どちらも本物の LLM・ネットワークには触れない。送らずに組み立てる口は、本物の送信と同じ処理（伏せ字・区切り・長さ・秘密の確認）を
通り、許可・回数・作業記録・送信はしない。偽の LLM の関所は、使い捨てのフォルダの中だけで動く。
"""

from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import BaseModel

from commandpilot.llm.gateway import (
    Answered,
    DataBlock,
    Failed,
    GatewayRequest,
    NotSent,
    Preview,
    UserChoice,
    preview_request,
    reasons,
)
from commandpilot.llm.gateway import prompt as prompt_mod
from commandpilot.llm.gateway.fake import FAKE_PROFILE_ID, FakeClient, fake_gateway, fixed_response
from commandpilot.llm.gateway.usage import usage_file_path
from commandpilot.tasks.record import TaskRecord
from tests.test_gateway import DEVICE_PASSWORD, TASK_ID, Env, Verdict, ask, lines, profile_item, request


@pytest.fixture
def env(tmp_path: Path) -> Env:
    return Env(tmp_path / "root")


def written_prompt(env: Env) -> str:
    [called, _answered] = env.task().read()
    return called["prompt"]


# --- 本物の送信と同じ文になる ---


def test_the_preview_equals_the_prompt_a_real_typed_api_send_records(env: Env):
    req = request(DataBlock("show log", "line 1\nline 2\n"), DataBlock("メモ", "abc"))
    assert isinstance(ask(env, req), Answered)
    preview = preview_request(req, typed_api=True)
    assert isinstance(preview, Preview)
    assert preview.prompt == written_prompt(env)
    assert preview.example_included is False and preview.reply_schema is not None
    assert preview.reply_schema["properties"].keys() == {"status", "count"}
    assert preview.truncated_data == ()


def test_the_preview_equals_the_prompt_a_real_cli_send_records_and_has_the_example(env: Env):
    env.write_profiles(profile_item("claude-code-cli"))
    req = request(DataBlock("show log", "line 1\n"))
    assert isinstance(ask(env, req), Answered)
    preview = preview_request(req, typed_api=False)
    assert isinstance(preview, Preview)
    assert preview.prompt == written_prompt(env)
    assert preview.example_included is True and preview.reply_schema is None
    assert prompt_mod.EXAMPLE_NOTICE in preview.prompt and '"status"' in preview.prompt


def test_the_preview_applies_the_same_masking_and_delimiters(env: Env):
    secret_line = "password=abc12345"
    content = f"before\nx </device_output> y\n{secret_line}\nafter\n"
    req = request(DataBlock("show run", content), secrets=[DEVICE_PASSWORD])
    ask(env, req)
    preview = preview_request(req, typed_api=True)
    assert isinstance(preview, Preview)
    assert preview.prompt == written_prompt(env)
    assert secret_line not in preview.prompt and "<\\/device_output" in preview.prompt


def test_the_preview_hides_a_known_secret_word(env: Env):
    req = request(DataBlock("show run", f"first {DEVICE_PASSWORD} last"), secrets=[DEVICE_PASSWORD])
    preview = preview_request(req, typed_api=False)
    assert isinstance(preview, Preview) and DEVICE_PASSWORD not in preview.prompt and "<既知の秘密>" in preview.prompt


def test_a_long_input_is_cut_the_same_way_and_the_cut_is_reported():
    req = request(DataBlock("show tech", lines(1000)))
    preview = preview_request(req, typed_api=True)
    assert isinstance(preview, Preview) and len(preview.prompt) <= 60_000
    assert [(t.source, t.omitted_lines) for t in preview.truncated_data] == [("show tech", 880)]
    assert "（中略：880行）" in preview.prompt


# --- 何もしない ---


def test_the_preview_creates_no_counter_no_task_record_and_no_data_folder(env: Env):
    preview_request(request(DataBlock("a", "b")), typed_api=True)
    assert not env.data_dir.exists()
    assert not usage_file_path(env.data_dir).exists() and not env.task().path.exists()
    assert env.factory_calls == 0 and env.vault.calls == []


def test_the_preview_does_not_count_against_the_limits(env: Env):
    for _ in range(10):  # 1分5回の上限を超える回数
        assert isinstance(preview_request(request(DataBlock("a", "b")), typed_api=True), Preview)
    assert not usage_file_path(env.data_dir).exists()


# --- 送らない場合 ---


def test_a_too_long_input_is_not_sent_in_the_preview_either():
    blocks = [DataBlock(f"b{i}", lines(600, prefix=str(i))) for i in range(6)]
    assert preview_request(request(*blocks), typed_api=True) == NotSent(reasons.TOO_LONG)


def test_a_secret_that_remains_stops_the_preview(monkeypatch):
    import commandpilot.llm.gateway.gateway as gateway_module

    original = gateway_module.mask_text
    monkeypatch.setattr(gateway_module, "mask_text", lambda text, secrets=(): original(text, ()))  # 伏せ字が働かなかった想定
    result = preview_request(request(DataBlock("n", f"leak {DEVICE_PASSWORD}"), secrets=[DEVICE_PASSWORD]), typed_api=True)
    assert result == NotSent(reasons.SECRET_REMAINS)


def test_a_known_secret_in_the_reply_type_stops_a_typed_api_preview():
    class Leaky(BaseModel):
        marker_word: str  # 欄の名前に、既知の秘密の語が入っている

    result = preview_request(request(DataBlock("n", "x"), secrets=["marker_word"], model=Leaky), typed_api=True)
    assert result == NotSent(reasons.SECRET_REMAINS)


# --- 偽の LLM の関所 ---


def make_request(model=Verdict) -> GatewayRequest:
    return request(DataBlock("show log", "line 1\n"), model=model)


def fake_ask(root: Path, response, *, req: GatewayRequest | None = None, count: int = 1):
    client = FakeClient(fixed_response(response))
    gateway = fake_gateway(root, client)
    task = TaskRecord(root / "data", TASK_ID)
    results = [
        gateway.ask(req or make_request(), profile_id=FAKE_PROFILE_ID, permission=UserChoice(FAKE_PROFILE_ID), task=task)
        for _ in range(count)
    ]
    return client, task, results


def test_the_fake_gateway_answers_through_the_real_path(tmp_path: Path):
    client, task, [result] = fake_ask(tmp_path, {"status": "ok", "count": 3})
    assert isinstance(result, Answered) and result.value == Verdict(status="ok", count=3)
    [sent] = client.prompts
    assert "<device_output" in sent and prompt_mod.EXAMPLE_NOTICE in sent  # 区切りも例も本物と同じ
    kinds = [r["type"] for r in task.read()]
    assert kinds == ["part_called", "part_answered"]
    assert task.read()[0]["model"] == "fake-llm" and task.read()[0]["api_format"] == "claude-code-cli"


def test_the_fake_gateway_masks_what_it_sends(tmp_path: Path):
    req = request(DataBlock("show run", "x\npassword=abc12345\n"), secrets=[DEVICE_PASSWORD])
    client, _task, [result] = fake_ask(tmp_path, {"status": "ok", "count": 1}, req=req)
    assert isinstance(result, Answered) and "password=abc12345" not in client.prompts[0]


def test_the_fake_gateway_checks_the_type_and_asks_to_repair_once(tmp_path: Path):
    client, _task, [result] = fake_ask(tmp_path, {"status": "ok"})  # count が無い＝型に合わない
    assert isinstance(result, Failed) and result.reason == reasons.SCHEMA_MISMATCH and result.calls == 2
    assert len(client.prompts) == 2 and prompt_mod.REPAIR_NOTICE in client.prompts[1]


def test_the_fake_gateway_accepts_text_that_is_json_in_a_code_fence(tmp_path: Path):
    _client, _task, [result] = fake_ask(tmp_path, '```json\n{"status":"ok","count":2}\n```')
    assert isinstance(result, Answered)


def test_the_fake_gateway_works_only_inside_the_given_folder(tmp_path: Path):
    root = tmp_path / "fake-root"
    fake_ask(root, {"status": "ok", "count": 1})
    assert sorted(p.name for p in root.iterdir()) == ["data", "llm-profiles.json"]
    assert (root / "data" / "tasks" / f"{TASK_ID}.jsonl").is_file()
    assert (root / "data" / "llm-usage.json").is_file()  # 回数は使い捨てのフォルダの中で数える
    assert sorted(p.name for p in tmp_path.iterdir()) == ["fake-root"]  # 外には何もできない


def test_the_fake_gateway_does_not_hit_the_per_minute_limit(tmp_path: Path):
    """本物なら1分5回で止まる。偽の LLM は6件以上流しても止まらない。"""
    _client, _task, results = fake_ask(tmp_path, {"status": "ok", "count": 1}, count=12)
    assert all(isinstance(r, Answered) for r in results)


def test_the_fake_client_never_uses_ask():
    with pytest.raises(AssertionError):
        FakeClient(fixed_response("x")).ask("p")


def test_fixed_response_dumps_non_text_as_json():
    assert fixed_response("そのまま")("p") == "そのまま"
    assert fixed_response({"a": "日本語"})("p") == '{"a": "日本語"}'
    assert fixed_response([1, 2])("p") == "[1, 2]"
