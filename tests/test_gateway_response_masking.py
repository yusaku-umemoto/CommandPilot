"""LLM の応答への伏せ字（関所の mask_response）：JSON として読めるかどうかに頼らず、記録・失敗の結果・型の直しの再送文に秘密を残さない。

偽の LLM だけを使う。値はすべて架空。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from commandpilot.llm.gateway import Failed, UserChoice
from commandpilot.llm.gateway.fake import FakeClient, fake_gateway
from commandpilot.llm.gateway.gateway import mask_response
from commandpilot.parts.loader import load_part_by_name, run_part
from commandpilot.parts.runtime import STOP_FAILED, PartHalted
from commandpilot.parts.spec import PartPlaces
from commandpilot.tasks.record import TaskRecord

VALUE = "REVIEW_SYNTHETIC_VALUE_123"
SECRET = f"API_KEY={VALUE}"

# JSON として読めない・読めても形が変わる応答。どれも秘密が文字列の中ほど・欄名・上書きされる値にある
BAD_RESPONSES = {
    "trailing comma": f'{{"facts": [{{"statement": "{SECRET}", "evidence": "x"}},], "unknowns": [],}}',
    "cut off inside a value": f'{{"facts": [{{"statement": "{SECRET}", "evidence": "x"',
    "cut off inside the secret string": f'{{"facts": [{{"statement": "{SECRET}',
    "top-level string": f'"{SECRET}"',
    "duplicate key overwritten later": f'{{"unknowns": ["{SECRET}"], "unknowns": [], "facts": []}}',
    "secret in a key": f'{{"{SECRET}": 1, "facts": [], "unknowns": []}}',
    "fenced and broken": f'```json\n{{"facts": ["{SECRET}"],\n```',
    "escaped quote": '{"facts": [{"statement": "API_KEY=' + VALUE + ' \\"x\\"", "evidence": "y"}], "unknowns": [',
    "invalid escape": '{"facts": [{"statement": "API_KEY=' + VALUE + '\\q"}',
    "unicode escape": '{"facts": [{"statement": "API_KEY=' + VALUE + '\\u3042"',
    # 不完全・混在するエスケープ
    "trailing lone backslash": '{"facts": [{"statement": "API_KEY=' + VALUE + "\\",
    "trailing lone backslash after a closed key": '{"unknowns": ["x"], "facts": "API_KEY=' + VALUE + "\\",
    "valid and invalid escapes mixed": '{"facts": [{"statement": "API\\u005fKEY=' + VALUE + '\\q"}',
    "escaped underscore in the name": '"API\\u005fKEY=' + VALUE + '"',
    "escaped equals sign": '{"facts": ["API_KEY\\u003d' + VALUE + '\\q", "ok"',
    "surrogate pair before the secret": '{"x": "\\ud83d\\ude00\\nAPI_KEY=' + VALUE + '\\q"',
    "lone surrogate": '{"x": "API_KEY=' + VALUE + ' \\ud800 \\q"',
    "incomplete unicode escape": '{"x": "API_KEY=' + VALUE + ' \\u12"',
}


VALID_JSON = {"duplicate key overwritten later", "secret in a key"}  # 読めて、型にも合う（答えとして受け取られる）


@pytest.mark.parametrize("name", list(BAD_RESPONSES))
def test_mask_response_hides_a_secret_whether_or_not_the_json_parses(name: str):
    masked = mask_response(BAD_RESPONSES[name], ())
    assert VALUE not in masked
    masked.encode("utf-8")  # 記録に書ける文字だけ（対の無いサロゲートを作らない）


def test_mask_response_keeps_other_text_readable():
    masked = mask_response('{"x": "日本語", "y": "' + SECRET + '", "z": 1', ())
    assert "日本語" in masked and '"z": 1' in masked and VALUE not in masked


@pytest.mark.parametrize("text", ["OK-FROM-FAKE-SERVER", '{"status": "ok",  "count": 3}', '{"a": "b",}', "引用符 \" だけ"])
def test_mask_response_leaves_text_without_secrets_as_it_is(text: str):
    assert mask_response(text, ()) == text


def test_mask_response_keeps_hiding_known_secrets():
    assert "KNOWNPASS99" not in mask_response('{"a": "ログインは KNOWNPASS99 です"', ("KNOWNPASS99",))


@pytest.mark.parametrize("name", list(BAD_RESPONSES))
def test_the_record_the_failed_result_and_the_repair_prompt_hold_no_secret(tmp_path: Path, name: str):
    bad = BAD_RESPONSES[name]
    part = load_part_by_name(PartPlaces(), "read_output")
    client = FakeClient(lambda _prompt: bad)  # 1回目も直しの後も、読めない応答（型に合わず、失敗になる）
    gateway = fake_gateway(tmp_path, client)
    task = TaskRecord(tmp_path / "data", "T20261115-093012-a1b2")
    value = part.input_model(question="状態", command="show", output="up")
    result = run_part(
        part, value, lambda request: gateway.ask(request, profile_id="default", permission=UserChoice("default"), task=task)
    )
    records = task.read()
    if name in VALID_JSON:  # JSON として読め、型にも合う（答えとして受け取る）。記録だけを確かめる
        assert not isinstance(result, PartHalted)
        assert [r["type"] for r in records] == ["part_called", "part_answered"]
    else:
        assert isinstance(result, PartHalted) and result.reason == STOP_FAILED
        failed = result.result
        assert isinstance(failed, Failed) and failed.calls == 2
        # 失敗の結果
        assert VALUE not in (failed.raw_response or "") and VALUE not in (failed.first_response or "")
        assert failed.raw_response and failed.first_response
        # 型を直させるための再送文（2回目に送った文）
        assert len(client.prompts) == 2 and all(VALUE not in prompt for prompt in client.prompts)
        assert [r["type"] for r in records] == ["part_called", "part_answered", "part_called", "part_answered"]
    # 作業記録の全行
    assert all(VALUE not in str(record) for record in records)
    assert VALUE not in task.path.read_text(encoding="utf-8")
