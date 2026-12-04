"""偽の LLM（REQ-05。``part eval`` と部品のテストが、本物の LLM を呼ばずに関所の道を通るためのもの）。

偽の接続（``FakeClient``）は、決めた答えを返すだけ。偽の接続を差し込んだ関所（``fake_gateway``）は、本物と同じ道（許可の確認・
伏せ字・区切り・長さの確認・型の確認と1回の直し・作業記録）を通る。違いは次の3つだけ。

- 接続は偽（ネットワークにも CLI にもつながらない）
- 設定・回数を数えるファイル・作業記録は、呼ぶ側が渡す使い捨てのフォルダの中だけに作る。PC 全体の回数や本物の作業記録には触れない
- 回数の上限は十分に大きくする（ケースが多くても止まらない）

プロファイルは使い捨てのフォルダに書く偽の1件で、形式は ``claude-code-cli``（キーも単価も要らず、型は例と手元の検査で確かめる）。
接続の部品を import してよいのは関所だけ（ADR-0004）なので、偽の接続もこのフォルダに置く。
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Sequence
from pathlib import Path

from commandpilot.llm.clients import ImageInput, Reply, ReplyShape
from commandpilot.llm.gateway.gateway import Gateway
from commandpilot.settings.llm_usage import LIMIT_NONE, Limits, LlmUsageSettings, ProfileLimit

FAKE_PROFILE_ID = "default"
FAKE_MODEL_NAME = "fake-llm"
FAKE_API_FORMAT = "claude-code-cli"
FAKE_LIMIT = 1_000_000  # 偽の LLM では事実上、上限に来ない
FAKE_IMAGE_API_FORMAT = "anthropic-messages"  # 画像を送れる形式の偽のプロファイル（REQ-72）。偽の接続を差し込むので、どこへも送らない
FAKE_API_KEY = "fake-api-key-for-tests"


class FakeClient:
    """決めた答えを返す偽の接続。respond は送られた文から答えの文を作る。送られた文は prompts に、
    送られた画像（REQ-72。1回の呼び出しごとの並び）は images に残る。"""

    model_name = FAKE_MODEL_NAME

    def __init__(self, respond: Callable[[str], str]) -> None:
        self._respond = respond
        self.prompts: list[str] = []
        self.images: list[tuple[ImageInput, ...]] = []

    def ask(self, prompt: str) -> str:
        raise AssertionError("関所は ask を使わない（llm check だけが使う）")

    def ask_typed(self, prompt: str, shape: ReplyShape | None = None, *, images: Sequence[ImageInput] = ()) -> Reply:
        self.prompts.append(prompt)
        self.images.append(tuple(images))
        return Reply(self._respond(prompt), None, None, "stop", None)


def fixed_response(response: object) -> Callable[[str], str]:
    """毎回同じ答えを返す。文字はそのまま、それ以外（辞書・一覧など）は JSON の文字にする。"""
    text = response if isinstance(response, str) else json.dumps(response, ensure_ascii=False)
    return lambda _prompt: text


def write_fake_profiles(path: Path, api_format: str = FAKE_API_FORMAT) -> None:
    """偽の1件のプロファイルを書く（既定は claude-code-cli の扱い。偽の接続を差し込むので CLI は呼ばれない）。

    api_format に API の形式（anthropic-messages・chat-completions・responses）を渡すと、画像を送れる形式の偽になる
    （モデルを入れる。キーは fake_gateway が偽の保管庫で返す。どこへも送らない）。
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    is_cli = api_format == FAKE_API_FORMAT
    data = {
        "schema_version": 1,
        "active": FAKE_PROFILE_ID,
        "profiles": [
            {
                "id": FAKE_PROFILE_ID,
                "name": "偽の LLM",
                "api_format": api_format,
                "model": "" if is_cli else FAKE_MODEL_NAME,
                "base_url": None,
                "cli_path": "/nonexistent/fake-llm" if is_cli else None,
            }
        ],
    }
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def fake_settings() -> LlmUsageSettings:
    """偽の LLM の設定。偽のプロファイルは「縛らない」（今の「上限に来ない」という趣旨を保つ）。"""
    limits = Limits(
        per_minute=FAKE_LIMIT, per_hour=FAKE_LIMIT, per_day=FAKE_LIMIT, per_task=FAKE_LIMIT, monthly_yen=FAKE_LIMIT
    )
    return LlmUsageSettings(limits, profiles={FAKE_PROFILE_ID: ProfileLimit(limit_kind=LIMIT_NONE)})


class _FakeKeyring:
    """偽の保管庫（API の形式の偽のプロファイルのキーを返す。本物の保管庫には触れない）。"""

    @staticmethod
    def get_password(service: str, username: str) -> str:
        return FAKE_API_KEY


def fake_gateway(
    root: Path, client: FakeClient, *, clock: Callable[[], float] = time.time, api_format: str = FAKE_API_FORMAT
) -> Gateway:
    """偽の接続を差し込んだ関所。設定・回数・作業記録はすべて root（使い捨てのフォルダ）の中。

    api_format に画像を送れる API の形式を渡すと、画像つきの依頼も通る偽になる（REQ-72）。
    """
    profiles_file = root / "llm-profiles.json"
    write_fake_profiles(profiles_file, api_format)
    return Gateway(
        profiles_file=profiles_file,
        data_dir=root / "data",
        settings=fake_settings(),
        clock=clock,
        environ={},
        key_loader=lambda: _FakeKeyring,
        client_factory=lambda profile, wire, custom, api_key, environ: client,
    )
