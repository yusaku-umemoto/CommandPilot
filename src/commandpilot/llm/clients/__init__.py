"""LLM への接続の部品。DriftPilot（73f3faf）からの写し（vendor.toml・ADR-0003）。直接呼んでよいのは関所だけ（ADR-0004）。

このファイルは CommandPilot が書いた（写し元の __init__ は写しに入っていない）。写したテストが使う名前を並べて出すだけ。
"""

from commandpilot.llm.clients import cli_client
from commandpilot.llm.clients.anthropic_client import DEFAULT_ANTHROPIC_BASE_URL, AnthropicMessagesClient
from commandpilot.llm.clients.cli_client import CLI_DEFAULT_MODEL, CliClient, LLMLoginRequired
from commandpilot.llm.clients.client import (
    LLMClient,
    LLMClientUnavailable,
    LLMConnectionError,
    LLMError,
    LLMResponseError,
)
from commandpilot.llm.clients.custom_http_client import CustomHttpJsonClient
from commandpilot.llm.clients.openai_client import OpenAICompatibleClient, OpenAIResponsesClient
from commandpilot.llm.clients.openai_http_client import OpenAIApiKeyClient
from commandpilot.llm.clients.reply import ImageInput, Reply, ReplyShape, TypedLLMClient
from commandpilot.llm.clients.wire import ThinkingParam, WireOptions

__all__ = [
    "CLI_DEFAULT_MODEL",
    "DEFAULT_ANTHROPIC_BASE_URL",
    "AnthropicMessagesClient",
    "CliClient",
    "CustomHttpJsonClient",
    "ImageInput",
    "LLMClient",
    "LLMClientUnavailable",
    "LLMConnectionError",
    "LLMError",
    "LLMLoginRequired",
    "LLMResponseError",
    "OpenAIApiKeyClient",
    "OpenAICompatibleClient",
    "OpenAIResponsesClient",
    "Reply",
    "ReplyShape",
    "ThinkingParam",
    "TypedLLMClient",
    "WireOptions",
    "cli_client",
]
