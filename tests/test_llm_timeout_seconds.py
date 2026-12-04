"""プロファイルの timeout_seconds は、API の形式でも時間の上限として使う（無ければ 60 秒。実験室 L2 の EXP-0025）。値は架空。"""

from __future__ import annotations

import pytest

from commandpilot.llm.clients import WireOptions
from commandpilot.llm.gateway import connect
from commandpilot.settings.llm_profiles import ANTHROPIC_MESSAGES, AUTH_API_KEY, CHAT_COMPLETIONS, RESPONSES, LlmProfile

KEY = "EXAMPLEONLYkey0000000000"


class _Spy:
    calls: list[dict] = []

    def __init__(self, **kwargs: object) -> None:
        _Spy.calls.append(kwargs)


@pytest.fixture(autouse=True)
def _spy(monkeypatch: pytest.MonkeyPatch) -> None:
    _Spy.calls = []
    for name in ("OpenAICompatibleClient", "OpenAIResponsesClient", "OpenAIApiKeyClient", "AnthropicMessagesClient"):
        monkeypatch.setattr(connect, name, _Spy)


def _profile(fmt: str, timeout: int | None, auth: str = "bearer") -> LlmProfile:
    return LlmProfile(id="default", name="x", api_format=fmt, model="m", base_url="http://127.0.0.1:18081/v1", timeout_seconds=timeout,
                      auth_header=auth)


@pytest.mark.parametrize(("fmt", "auth"), [(CHAT_COMPLETIONS, "bearer"), (RESPONSES, "bearer"), (CHAT_COMPLETIONS, AUTH_API_KEY), (ANTHROPIC_MESSAGES, "bearer")])
def test_timeout_seconds_is_used_for_api_formats(fmt: str, auth: str) -> None:
    connect.build_client(_profile(fmt, 300, auth), WireOptions(), None, KEY, None)
    assert _Spy.calls[-1]["timeout"] == 300.0


def test_without_timeout_seconds_the_default_stays_60() -> None:
    connect.build_client(_profile(CHAT_COMPLETIONS, None), WireOptions(), None, KEY, None)
    assert _Spy.calls[-1]["timeout"] == connect.DEFAULT_TIMEOUT_SECONDS == 60.0
