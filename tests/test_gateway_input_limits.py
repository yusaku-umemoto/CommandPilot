"""1回の入力の上限を、モデルの読める量に合わせる（REQ-62）。偽の接続だけを使う。値は架空。

見る：読める量の決め方の順（人の値 → サーバーの値 → 表 → 60,000文字）／上限が読める量の半分になり、先頭と末尾が 1:2 で広がる／
データごとの上限（cut_over）が同じ比で伸び縮みする／表に無いモデルは今と同じ 60,000文字／普通の文の入口も同じ上限／送らずに見る口に上限を渡せる。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from commandpilot.llm.gateway import Answered, DataBlock, GatewayRequest, NotSent, Preview, TextRequest, TextAnswered, preview_request, reasons
from commandpilot.llm.gateway.length import cut_middle
from commandpilot.settings.llm_limits import InputLimits, input_limits_for
from commandpilot.settings.llm_usage import ProfileLimit
from tests.test_gateway import CHOICE, Env, Verdict, ask, lines, request


@pytest.fixture
def env(tmp_path: Path) -> Env:
    return Env(tmp_path / "root")


def context(tokens: int | None = None, server: int | None = None) -> dict:
    return {"default": ProfileLimit(context_tokens=tokens, server_context_tokens=server)}


def cut_sources(env: Env) -> list[dict]:
    return env.task().read()[0]["truncated_data"]


def test_a_model_not_in_the_table_keeps_the_60000_char_limit(env: Env):
    # 70,000 文字：今の上限（60,000）を超えるので、切って送る
    result = ask(env, request(DataBlock("long", lines(700))))
    assert isinstance(result, Answered)
    assert [c["source"] for c in cut_sources(env)] == ["long"]
    assert len(env.client.prompts[0]) <= 60_000


def test_a_person_value_widens_the_limit_to_half_of_the_context(env: Env):
    gateway = env.gateway(profile_limits=context(tokens=200_000))  # 上限は 100,000 文字
    result = ask(env, request(DataBlock("long", lines(700))), gateway=gateway)  # 70,000 文字は切らずに送る
    assert isinstance(result, Answered) and cut_sources(env) == []
    assert len(env.client.prompts[0]) > 70_000


def test_the_head_and_the_tail_grow_with_the_limit_in_the_ratio_one_to_two(env: Env):
    gateway = env.gateway(profile_limits=context(tokens=60_000))  # 上限 30,000 文字。先頭 2,000・末尾 4,000
    content = lines(1000)  # 100,000 文字
    result = ask(env, request(DataBlock("long", content)), gateway=gateway)
    assert isinstance(result, Answered)
    prompt = env.client.prompts[0]
    limits = input_limits_for(60_000)
    assert (limits.max_chars, limits.head_chars, limits.tail_chars) == (30_000, 2_000, 4_000)
    expected = cut_middle(content, 2_000, 4_000)
    assert expected is not None and expected[0].rstrip("\n") in prompt
    assert len(prompt) <= 30_000


def test_a_small_context_makes_the_limit_shorter_than_60000(env: Env):
    gateway = env.gateway(profile_limits=context(tokens=10_000))  # 上限 5,000 文字
    result = ask(env, request(DataBlock("mid", lines(100))), gateway=gateway)  # 10,000 文字
    assert isinstance(result, Answered) and [c["source"] for c in cut_sources(env)] == ["mid"]
    assert len(env.client.prompts[0]) <= 5_000


def test_the_server_value_is_used_when_the_person_wrote_nothing_and_the_person_wins(env: Env):
    server_only = env.gateway(profile_limits=context(server=10_000))
    result = ask(env, request(DataBlock("mid", lines(100))), gateway=server_only)
    assert isinstance(result, Answered) and [c["source"] for c in cut_sources(env)] == ["mid"]
    person_wins = env.gateway(profile_limits=context(tokens=500_000, server=10_000))
    env.task("T20261115-093012-c3d4")
    result = ask(env, request(DataBlock("mid", lines(100))), gateway=person_wins, task=env.task("T20261115-093012-c3d4"))
    assert isinstance(result, Answered) and env.task("T20261115-093012-c3d4").read()[0]["truncated_data"] == []


def test_the_table_value_applies_to_a_known_model_and_a_date_suffixed_name(env: Env):
    for model, task_id in (("gpt-4o-mini", "T20261115-093012-a1b2"), ("gpt-4o-mini-2024-07-18", "T20261115-093012-b2c3")):  # 128K → 上限 64,000 文字
        env.write_profiles({"id": "default", "name": "既定", "api_format": "chat-completions", "model": model, "base_url": None})
        task = env.task(task_id)
        result = ask(env, request(DataBlock("long", lines(630))), task=task)  # 63,000 文字は今の上限を超えるが、64,000 以下
        assert isinstance(result, Answered) and task.read()[0]["truncated_data"] == []
    env.write_profiles({"id": "default", "name": "既定", "api_format": "chat-completions", "model": "gpt-4o-mini-fake", "base_url": None})
    result = ask(env, request(DataBlock("long", lines(630))), task=env.task("T20261115-093012-d4d4"))  # 表に無い（似た架空の名前）は 60,000
    assert isinstance(result, Answered) and len(env.task("T20261115-093012-d4d4").read()[0]["truncated_data"]) == 1


def test_if_it_still_exceeds_the_widened_limit_after_cutting_it_is_not_sent(env: Env):
    gateway = env.gateway(profile_limits=context(tokens=4_000))  # 上限 2,000 文字
    blocks = [DataBlock(f"b{i}", lines(60, prefix=str(i))) for i in range(6)]
    result = ask(env, request(*blocks), gateway=gateway)
    assert isinstance(result, NotSent) and result.reason == reasons.TOO_LONG and env.client.prompts == []


def test_cut_over_of_a_block_grows_and_shrinks_with_the_limit(env: Env):
    content = lines(220)  # 22,000 文字（cut_over 12,000 を超える）
    # 既定（60,000）：cut_over 12,000 で切る
    default = ask(env, request(DataBlock("out", content, cut_over=12_000)))
    assert isinstance(default, Answered) and [c["source"] for c in cut_sources(env)] == ["out"]
    # 上限が 2 倍（読める量 240,000 → 120,000 文字）：cut_over は 24,000 になり、22,000 文字は切らない
    wide_task = env.task("T20261115-093012-e5e5")
    wide = ask(env, request(DataBlock("out", content, cut_over=12_000)), gateway=env.gateway(profile_limits=context(tokens=240_000)), task=wide_task)
    assert isinstance(wide, Answered) and wide_task.read()[0]["truncated_data"] == []
    # 上限が半分（読める量 60,000 → 30,000 文字）：cut_over は 6,000 になる
    narrow_task = env.task("T20261115-093012-f6f6")
    ask(env, request(DataBlock("out", lines(100), cut_over=12_000)), gateway=env.gateway(profile_limits=context(tokens=60_000)), task=narrow_task)
    assert [c["source"] for c in narrow_task.read()[0]["truncated_data"]] == ["out"]  # 10,000 文字は 6,000 を超える


def test_the_plain_text_entry_uses_the_same_limit(env: Env):
    long_text = "あ" * 70_000
    messages = (("user", long_text),)

    def text(gateway=None, task=None):
        gw = gateway or env.gateway()
        req = TextRequest("p", "1", "voice-correct", "v1", messages)
        return gw.ask_text(req, profile_id="default", permission=CHOICE, task=task or env.task())

    refused = text()
    assert isinstance(refused, NotSent) and refused.reason == reasons.TOO_LONG  # 今の上限（60,000）を超える
    widened = text(env.gateway(profile_limits=context(tokens=200_000)), env.task("T20261115-093012-a7a7"))
    assert isinstance(widened, TextAnswered)


def test_preview_request_takes_a_limit_and_defaults_to_the_old_values():
    req = GatewayRequest("p", "1", "", "指示", (DataBlock("out", lines(700)),), Verdict)
    old = preview_request(req, typed_api=True)
    assert isinstance(old, Preview) and len(old.truncated_data) == 1  # 70,000 文字は切る
    wide = preview_request(req, typed_api=True, limits=InputLimits(200_000, 13_000, 26_000))
    assert isinstance(wide, Preview) and wide.truncated_data == ()
    tiny = preview_request(req, typed_api=True, limits=InputLimits(100, 10, 20))  # 関所が足す決まった文だけで上限を超える
    assert isinstance(tiny, NotSent) and tiny.reason == reasons.TOO_LONG
