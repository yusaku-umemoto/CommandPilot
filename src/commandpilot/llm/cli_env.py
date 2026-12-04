"""CLI の LLM（Claude Code・Codex）に渡す環境変数を作る（DriftPilot の ``llm_settings.cli_env`` と同じ考え）。

キーの環境変数を除き、ほかはそのまま引き継ぐ（CLI 自身のログイン情報が環境に入っているため）。
名前は大文字・小文字を区別せずに比べる（Windows の環境変数は区別しない）。
"""

from __future__ import annotations

import os
from collections.abc import Mapping

# CLI に渡さないキーの環境変数の名前（DriftPilot の CLI_KEY_ENV_NAMES と同じ3つ）
CLI_KEY_ENV_NAMES = ("DRIFTPILOT_LLM_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY")
# DriftPilot がプロファイルごとのキーに使う名前の頭（DRIFTPILOT_LLM_API_KEY_<env_suffix>）。漏れない側に、同じく除く
CLI_KEY_ENV_PREFIX = "DRIFTPILOT_LLM_API_KEY_"


def _is_key_name(name: str) -> bool:
    upper = name.upper()
    return upper in CLI_KEY_ENV_NAMES or upper.startswith(CLI_KEY_ENV_PREFIX)


def cli_env(environ: Mapping[str, str] | None = None) -> dict[str, str]:
    """今の環境変数（または ``environ``）から、キーの環境変数を除いたものを返す。"""
    source = os.environ if environ is None else environ
    return {name: value for name, value in source.items() if not _is_key_name(name)}
