"""関所の「普通の文を返す入口」（``Gateway.ask_text``。REQ-59）。偽のクライアントと 127.0.0.1 の偽のサーバーだけを使う。値はすべて架空。

新しい入口でも、許可の確かめ・伏せ字・長さの確認・上限・作業記録が、今の入口（``ask``）と同じ順で当たることを確かめる。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from commandpilot.llm.clients import LLMConnectionError, Reply
from commandpilot.llm.gateway import (
    FolderGrant,
    Gateway,
    LimitReached,
    NotSent,
    TextAnswered,
    TextRequest,
    UserChoice,
    reasons,
)
from commandpilot.llm.gateway.length import MAX_INPUT_CHARS
from commandpilot.settings.llm_usage import Limits
from tests.fake_llm_server import ANSWER_TEXT, anthropic_body, chat_body, responses_body
from tests.test_gateway import DEVICE_PASSWORD, KEY, MODEL, Env, FakeClient, Folder, ask, profile_item, request
from commandpilot.llm.gateway import DataBlock

CHOICE = UserChoice("default")
MESSAGES = (("system", "機器用語を直してください（架空の指示文）"), ("user", "ショイントステータス の結果を見て"))


def text_request(*messages: tuple[str, str], secrets=(), **more) -> TextRequest:
    return TextRequest(
        part_name="partspilot-voice", part_version="0.1.0", purpose="voice-correct", prompt_version="voice-correct-1",
        messages=tuple(messages or MESSAGES), known_secrets=tuple(secrets), **more,
    )


def ask_text(env: Env, req: TextRequest | None = None, *, gateway: Gateway | None = None, permission=CHOICE, task=None, profile_id="default"):
    gw = gateway or env.gateway()
    return gw.ask_text(req or text_request(), profile_id=profile_id, permission=permission, task=task or env.task())


class MessagesClient(FakeClient):
    """ask_messages を持つ偽の接続（API の形式の動き）。受け取った messages を残す。"""

    def __init__(self, *replies) -> None:
        super().__init__(*replies)
        self.messages: list[list[dict[str, str]]] = []

    def ask_messages(self, messages):
        self.messages.append(messages)
        reply = self.replies.pop(0) if self.replies else Reply("直した文", 10, 5, "stop", False)
        if isinstance(reply, Exception):
            raise reply
        return reply


@pytest.fixture
def env(tmp_path: Path) -> Env:
    return Env(tmp_path / "root")


# --- 1：送ってよいかの確認（今の入口と同じ） ---


def test_without_a_permission_source_nothing_is_sent(env: Env):
    assert ask_text(env, permission=None) == NotSent(reasons.NO_PERMISSION)
    assert env.client.prompts == [] and env.factory_calls == 0 and env.vault.calls == [] and not env.task().path.exists()


def test_a_different_profile_than_the_permitted_one_is_not_sent(env: Env):
    assert ask_text(env, permission=UserChoice("other")) == NotSent(reasons.PROFILE_MISMATCH)
    assert env.client.prompts == []


def test_a_folder_grant_is_refused_without_a_checker_and_when_the_folder_does_not_allow(env: Env):
    grant = FolderGrant("sw-1", "default")
    assert ask_text(env, permission=grant) == NotSent(reasons.FOLDER_PERMISSION_UNAVAILABLE)
    refuse, allow = Folder(False), Folder(True)
    assert ask_text(env, gateway=env.gateway(folder_permission=refuse), permission=grant) == NotSent(reasons.FOLDER_NOT_ALLOWED)
    assert env.client.prompts == []
    result = ask_text(env, gateway=env.gateway(folder_permission=allow), permission=grant)
    assert isinstance(result, TextAnswered) and allow.asked == [("sw-1", "default")]


def test_the_profile_problems_are_refused_before_anything_is_written(env: Env):
    env.write_profiles(profile_item(model=""))
    result = ask_text(env)
    assert isinstance(result, NotSent) and result.reason == reasons.MODEL_MISSING
    assert env.client.prompts == [] and not env.task().path.exists()


@pytest.mark.parametrize(
    "messages",
    [(), (("tool", "x"),), (("user", 5),), (("", "x"),)],
)
def test_a_wrongly_shaped_messages_is_not_sent(env: Env, messages):
    result = ask_text(env, TextRequest("p", "1", "voice-correct", "v1", messages))
    assert isinstance(result, NotSent) and result.reason == reasons.BAD_REQUEST
    assert env.client.prompts == [] and not env.task().path.exists()


# --- 2：伏せ字 ---


def test_a_known_secret_word_and_the_api_key_are_masked_in_what_is_sent_and_recorded(env: Env):
    env.client = MessagesClient(Reply(f"{KEY} と {DEVICE_PASSWORD} を入れました", 10, 5, "stop", False))
    req = text_request(("system", f"指示 {KEY}"), ("user", f"パスワードは {DEVICE_PASSWORD} です"), secrets=[DEVICE_PASSWORD])
    result = ask_text(env, req)
    [sent] = env.client.messages
    text = json.dumps(sent, ensure_ascii=False)
    assert DEVICE_PASSWORD not in text and KEY not in text
    assert isinstance(result, TextAnswered)
    assert DEVICE_PASSWORD not in result.text and KEY not in result.text  # 戻す返事も、伏せ字の後の文
    recorded = env.task().path.read_text(encoding="utf-8")
    assert DEVICE_PASSWORD not in recorded and KEY not in recorded


def test_a_secret_in_the_assembled_text_stops_the_send(env: Env, monkeypatch):
    import commandpilot.llm.gateway.gateway as gateway_module

    original = gateway_module.mask_text
    monkeypatch.setattr(gateway_module, "mask_text", lambda text, secrets=(): original(text, ()))  # 伏せ字が働かなかった想定
    result = ask_text(env, text_request(("user", f"leak {DEVICE_PASSWORD}"), secrets=[DEVICE_PASSWORD]))
    assert isinstance(result, NotSent) and result.reason == reasons.SECRET_REMAINS
    assert env.client.prompts == [] and not env.task().path.exists()


# --- 4：長さ ---


def test_a_too_long_text_is_not_sent_and_not_cut(env: Env):
    result = ask_text(env, text_request(("user", "あ" * (MAX_INPUT_CHARS + 1))))
    assert isinstance(result, NotSent) and result.reason == reasons.TOO_LONG
    assert env.client.prompts == [] and not env.task().path.exists()
    exact = ask_text(env, text_request(("user", "あ" * MAX_INPUT_CHARS)))
    assert isinstance(exact, TextAnswered)
    assert env.client.prompts[0] == "あ" * MAX_INPUT_CHARS  # 切らずに、そのまま送る


# --- 5：上限 ---


def test_the_per_task_limit_counts_the_called_lines_of_that_task(env: Env):
    gateway = env.gateway(limits=Limits(per_minute=100, per_hour=100, per_day=100, per_task=2))
    assert isinstance(ask_text(env, gateway=gateway), TextAnswered)
    assert isinstance(ask_text(env, gateway=gateway), TextAnswered)
    result = ask_text(env, gateway=gateway)
    assert isinstance(result, LimitReached) and (result.limit, result.value, result.current) == (reasons.LIMIT_PER_TASK, 2, 2)
    assert len(env.client.prompts) == 2
    other_task = ask_text(env, gateway=gateway, task=env.task("T20261115-093012-c3d4"))
    assert isinstance(other_task, TextAnswered)  # 別の作業は数えない


def test_the_pc_wide_limit_is_shared_with_the_ordinary_entrance(env: Env):
    gateway = env.gateway(limits=Limits(per_minute=2, per_hour=100, per_day=100, per_task=100))
    assert not isinstance(ask(env, gateway=gateway), LimitReached)  # 今の入口の1回
    assert isinstance(ask_text(env, gateway=gateway, task=env.task("T20261115-093012-c3d4")), TextAnswered)
    result = ask_text(env, gateway=gateway, task=env.task("T20261115-093012-e5f6"))
    assert isinstance(result, LimitReached) and result.limit == reasons.LIMIT_PER_MINUTE


# --- 7・9：記録 ---


def test_the_task_record_has_purpose_prompt_version_and_the_masked_text(env: Env):
    req = text_request(*MESSAGES, temperature=0.0, max_tokens=500)
    result = ask_text(env, req)
    assert isinstance(result, TextAnswered)
    called, answered = env.task().read()
    assert called["type"] == "part_called" and answered["type"] == "part_answered"
    assert called["purpose"] == "voice-correct" and called["prompt_version"] == "voice-correct-1"
    assert called["requested_temperature"] == 0.0 and called["requested_max_tokens"] == 500
    assert called["part"] == {"name": "partspilot-voice", "version": "0.1.0"}
    assert called["profile"] == {"id": "default", "name": "既定"} and called["model"] == MODEL
    assert called["prompt"] == "機器用語を直してください（架空の指示文）\n\nショイントステータス の結果を見て"
    assert called["message_roles"] == ["system", "user"] and called["call_index"] == 1
    assert answered["result"] == "text" and answered["failure"] is None and answered["call_index"] == 1


def test_the_old_entrance_and_the_new_one_write_the_same_kind_of_called_line(env: Env):
    """今の入口と同じ材料（同じ秘密・同じ送り先）で比べる：伏せ字の指紋・接続先・形式・関所の文の版が同じ。"""
    ask(env, request(DataBlock("n", f"x {DEVICE_PASSWORD}"), secrets=[DEVICE_PASSWORD]), task=env.task("T20261115-093012-c3d4"))
    ask_text(env, text_request(("user", f"x {DEVICE_PASSWORD}"), secrets=[DEVICE_PASSWORD]))
    [old_called, _old_answered] = env.task("T20261115-093012-c3d4").read()
    [new_called, _new_answered] = env.task().read()
    for key in ("endpoint", "api_format", "gateway_text_version", "model", "profile", "role", "attempt"):
        assert new_called[key] == old_called[key], key
    assert new_called["masking_fingerprint"] == old_called["masking_fingerprint"]
    assert DEVICE_PASSWORD not in json.dumps([new_called, old_called], ensure_ascii=False)


def test_the_same_secret_is_masked_with_the_same_mark_as_in_the_old_entrance(env: Env):
    ask(env, request(DataBlock("n", f"x {DEVICE_PASSWORD} y"), secrets=[DEVICE_PASSWORD]))
    ask_text(env, text_request(("user", f"x {DEVICE_PASSWORD} y"), secrets=[DEVICE_PASSWORD]))
    old_sent, new_sent = env.client.prompts
    assert DEVICE_PASSWORD not in old_sent and DEVICE_PASSWORD not in new_sent
    assert "<既知の秘密>" in old_sent and "<既知の秘密>" in new_sent  # 同じ伏せ字の印（同じ mask_text を、文ごとに当てる）


# --- 6：送り方（形式ごと） ---


def test_an_api_format_keeps_the_roles_when_the_connection_has_the_messages_door(env: Env):
    env.client = MessagesClient()
    result = ask_text(env)
    assert isinstance(result, TextAnswered) and result.text == "直した文"
    assert env.client.messages == [[{"role": "system", "content": MESSAGES[0][1]}, {"role": "user", "content": MESSAGES[1][1]}]]
    assert env.client.prompts == []


def test_a_cli_format_gets_one_text_joined_by_a_blank_line(env: Env):
    env.write_profiles(profile_item("claude-code-cli"))
    result = ask_text(env)
    assert isinstance(result, TextAnswered)
    assert env.client.prompts == ["機器用語を直してください（架空の指示文）\n\nショイントステータス の結果を見て"]
    assert env.client.shapes == [None]  # 型は渡さない


def test_custom_http_json_gets_the_joined_text_and_no_shape(env: Env):
    env.write_profiles(profile_item("custom-http-json"))
    result = ask_text(env)
    assert isinstance(result, TextAnswered) and env.client.shapes == [None]
    assert env.client.prompts == ["機器用語を直してください（架空の指示文）\n\nショイントステータス の結果を見て"]


def test_a_connection_without_the_messages_door_gets_the_joined_text_even_for_an_api_format(env: Env):
    assert not hasattr(env.client, "ask_messages")
    assert isinstance(ask_text(env), TextAnswered)
    assert env.client.prompts == ["機器用語を直してください（架空の指示文）\n\nショイントステータス の結果を見て"]


# --- 結果 ---


def test_a_truncated_or_empty_answer_is_a_failure(env: Env):
    env.client = FakeClient(Reply("途中まで", 10, 5, "length", True), Reply("", 10, 5, "stop", False, has_text=False))
    truncated = ask_text(env)
    assert truncated.reason == reasons.TRUNCATED and truncated.calls == 1
    empty = ask_text(env)
    assert empty.reason == reasons.BAD_RESPONSE
    results = [row["result"] for row in env.task().read() if row["type"] == "part_answered"]
    assert results == ["truncated", "no_answer"]


def test_a_send_failure_is_recorded_and_returned(env: Env):
    env.client = FakeClient(LLMConnectionError())
    result = ask_text(env)
    assert result.reason == reasons.CONNECTION_ERROR
    [called, answered] = env.task().read()
    assert answered["result"] == "send_failed" and answered["failure"]["kind"] == reasons.CONNECTION_ERROR
    assert env.client.prompts == ["機器用語を直してください（架空の指示文）\n\nショイントステータス の結果を見て"]


def test_it_is_not_retried_and_a_type_check_is_not_made(env: Env):
    env.client = FakeClient(Reply("これは JSON ではない普通の文", 10, 5, "stop", False))
    result = ask_text(env)
    assert isinstance(result, TextAnswered) and result.calls == 1 and result.text == "これは JSON ではない普通の文"
    assert len(env.client.prompts) == 1


def test_tokens_and_cost_are_counted_like_the_old_entrance(env: Env):
    result = ask_text(env, gateway=env.gateway(prices={MODEL: __import__("commandpilot.settings.llm_usage", fromlist=["Price"]).Price(1_000_000, 1_000_000)}))
    assert isinstance(result, TextAnswered)
    assert (result.input_tokens, result.output_tokens) == (10, 5)
    assert result.cost_yen == pytest.approx(15.0)
    assert env.gateway().month_totals().input_tokens == 10


# --- 接続の口：127.0.0.1 の偽のサーバーで、送る本文を見る ---


def use(env: Env, case: str, server) -> None:
    base = {
        "chat-api-key": dict(api_format="chat-completions", auth_header="api-key", base_url=f"{server.url}/v1"),
        "responses-api-key": dict(api_format="responses", auth_header="api-key", base_url=f"{server.url}/v1"),
        "chat-bearer": dict(api_format="chat-completions", base_url=f"{server.url}/v1"),
        "responses-bearer": dict(api_format="responses", base_url=f"{server.url}/v1"),
        "anthropic": dict(api_format="anthropic-messages", base_url=server.url),
    }[case]
    fmt = base.pop("api_format")
    env.write_profiles(profile_item(fmt, **base))


CASES = ["chat-api-key", "responses-api-key", "chat-bearer", "responses-bearer", "anthropic"]


@pytest.mark.parametrize("case", CASES)
def test_the_real_connections_send_the_roles_and_no_type_and_read_the_answer(case, env: Env, llm_server):
    use(env, case, llm_server)
    if case.startswith("chat"):
        llm_server.reply(200, chat_body("直した文", usage=(100, 20)))
    elif case.startswith("responses"):
        llm_server.reply(200, responses_body("直した文", usage=(100, 20)))
    else:
        llm_server.reply(200, anthropic_body("直した文", usage=(100, 20)))
    result = ask_text(env, gateway=env.gateway(client_factory="real"))
    assert isinstance(result, TextAnswered) and result.text == "直した文" and (result.input_tokens, result.output_tokens) == (100, 20)
    [received] = llm_server.requests
    payload = received.json
    system, user = MESSAGES[0][1], MESSAGES[1][1]
    if case.startswith("chat"):
        assert payload["messages"] == [{"role": "system", "content": system}, {"role": "user", "content": user}]
        assert "response_format" not in payload
    elif case.startswith("responses"):
        assert payload["input"] == [{"role": "system", "content": system}, {"role": "user", "content": user}]
        assert "text" not in payload
    else:
        assert payload["system"] == system and payload["messages"] == [{"role": "user", "content": user}]  # system は分ける
        assert "output_config" not in payload
    assert payload["model"] == MODEL


def test_the_anthropic_body_has_no_system_when_there_is_none(env: Env, llm_server):
    use(env, "anthropic", llm_server)
    llm_server.reply(200, anthropic_body("返事"))
    result = ask_text(env, text_request(("user", "こんにちは")), gateway=env.gateway(client_factory="real"))
    assert isinstance(result, TextAnswered)
    assert "system" not in llm_server.requests[0].json


@pytest.mark.parametrize("case", ["chat-bearer", "responses-api-key", "anthropic"])
def test_a_truncated_reply_from_a_real_connection_is_a_failure(case, env: Env, llm_server):
    use(env, case, llm_server)
    if case.startswith("chat"):
        llm_server.reply(200, chat_body("途中", finish="length"))
    elif case.startswith("responses"):
        llm_server.reply(200, responses_body("途中", incomplete="max_output_tokens"))
    else:
        llm_server.reply(200, anthropic_body("途中", stop="max_tokens"))
    result = ask_text(env, gateway=env.gateway(client_factory="real"))
    assert result.reason == reasons.TRUNCATED


def test_a_secret_is_masked_before_it_reaches_the_server(env: Env, llm_server):
    use(env, "chat-api-key", llm_server)
    llm_server.reply(200, chat_body(f"返事 {DEVICE_PASSWORD}"))
    result = ask_text(env, text_request(("user", f"パスワード {DEVICE_PASSWORD}"), secrets=[DEVICE_PASSWORD]), gateway=env.gateway(client_factory="real"))
    assert DEVICE_PASSWORD.encode() not in llm_server.requests[0].body and KEY.encode() in llm_server.requests[0].headers["api-key"].encode()
    assert isinstance(result, TextAnswered) and DEVICE_PASSWORD not in result.text


def test_unused_answer_constant_is_the_fake_servers_default():
    assert ANSWER_TEXT == "OK-FROM-FAKE-SERVER"
