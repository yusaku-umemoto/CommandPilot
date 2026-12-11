"""CLI の LLM（Claude Code・Codex）に渡す環境変数を作る（DriftPilot の ``llm_settings.cli_env`` と同じ考え）。

キーの環境変数を除き、ほかはそのまま引き継ぐ（CLI 自身のログイン情報が環境に入っているため）。
名前は大文字・小文字を区別せずに比べる（Windows の環境変数は区別しない）。

除くもの（2026-12-09 に広げた。CLI はキーを持たず、CLI 自身のログインで送る：ADR-0018 決定4・cli_client.py）：
- DriftPilot と同じ3つと頭（OpenAI・Anthropic の API キー。CLI が API の課金で送らないように）
- 名前が ``_API_KEY``・``_AUTH_TOKEN`` で終わるもの（ANTHROPIC_AUTH_TOKEN・AZURE_OPENAI_API_KEY・GEMINI_API_KEY・GOOGLE_API_KEY など。
  どちらの CLI も、自分のログインにこれらを使わない）
- クラウドの秘密（AWS_SECRET_ACCESS_KEY・AWS_SESSION_TOKEN）。ただし Claude Code を Bedrock で使う指定
  （CLAUDE_CODE_USE_BEDROCK）があるときは、それが CLI 自身の認証なので残す
- 残すもの：CLI 自身のログイン（CLAUDE_CODE_OAUTH_TOKEN など。名前が ``_OAUTH_TOKEN`` で終わるものは上の規則に当たらない）

Pilot の子のプロセス（pilot-call）には、CLI の認証も要らないので ``env_without_keys`` で、キー・トークン・秘密の類を全部除いた環境を渡す。
"""

from __future__ import annotations

import os
from collections.abc import Mapping

# CLI に渡さないキーの環境変数の名前（DriftPilot の CLI_KEY_ENV_NAMES と同じ3つ）
CLI_KEY_ENV_NAMES = ("DRIFTPILOT_LLM_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY")
# DriftPilot がプロファイルごとのキーに使う名前の頭（DRIFTPILOT_LLM_API_KEY_<env_suffix>）。漏れない側に、同じく除く
CLI_KEY_ENV_PREFIX = "DRIFTPILOT_LLM_API_KEY_"
# CLI に渡さない名前の終わり（他社の LLM の API キーやトークン。CLI 自身のログインには使わない）
CLI_KEY_ENV_SUFFIXES = ("_API_KEY", "_AUTH_TOKEN")
# クラウドの秘密（Claude Code を Bedrock で使う指定があるときだけ残す）
CLOUD_SECRET_ENV_NAMES = ("AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN")
BEDROCK_SWITCH = "CLAUDE_CODE_USE_BEDROCK"
# Pilot の子のプロセスに渡さない名前に含まれる語（キー・トークン・秘密・パスワード・資格情報の類を全部）
SECRET_NAME_WORDS = ("API_KEY", "APIKEY", "TOKEN", "SECRET", "PASSWORD", "PASSWD", "CREDENTIAL", "PRIVATE_KEY", "ACCESS_KEY")


def _is_key_name(name: str) -> bool:
    upper = name.upper()
    return upper in CLI_KEY_ENV_NAMES or upper.startswith(CLI_KEY_ENV_PREFIX) or upper.endswith(CLI_KEY_ENV_SUFFIXES)


def _switch_on(source: Mapping[str, str], name: str) -> bool:
    value = next((v for k, v in source.items() if k.upper() == name), "")
    return value.strip().lower() not in ("", "0", "false", "no", "off")


def cli_env(environ: Mapping[str, str] | None = None) -> dict[str, str]:
    """今の環境変数（または ``environ``）から、キーの環境変数を除いたものを返す（CLI の LLM に渡す）。"""
    source = os.environ if environ is None else environ
    keep_cloud = _switch_on(source, BEDROCK_SWITCH)
    return {
        name: value
        for name, value in source.items()
        if not _is_key_name(name) and (keep_cloud or name.upper() not in CLOUD_SECRET_ENV_NAMES)
    }


def env_without_keys(environ: Mapping[str, str] | None = None) -> dict[str, str]:
    """今の環境変数（または ``environ``）から、キー・トークン・秘密・パスワード・資格情報の類を全部除いたものを返す。

    Pilot の子のプロセス（pilot-call）など、LLM の CLI のログインも要らない子に渡す。cli_env より広く除く
    （名前に SECRET_NAME_WORDS のどれかを含むもの、cli_env が除くもの、クラウドの秘密は Bedrock の指定があっても除く）。
    """
    source = os.environ if environ is None else environ
    return {
        name: value
        for name, value in source.items()
        if not _is_key_name(name)
        and name.upper() not in CLOUD_SECRET_ENV_NAMES
        and not any(word in name.upper() for word in SECRET_NAME_WORDS)
    }
