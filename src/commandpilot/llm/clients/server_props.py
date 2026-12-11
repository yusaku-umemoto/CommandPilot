"""手元の LLM サーバー（llama-server など）が返す「読める量（n_ctx）」を1回だけ読む（REQ-62）。

接続の確認のついでに、接続先が 127.0.0.1・localhost の chat-completions のときだけ、サーバーの根（``/props``）へ GET を1回送り、
``default_generation_settings.n_ctx`` を読む。ほかのサーバーへは問い合わせない（呼ぶ側が接続先を確かめてから呼ぶ。ここでも確かめる）。

- キーは送らない
- プロキシを通さない（手元のサーバーなので）
- リダイレクトにはついていかない
- 待つのは短い時間だけ。読むのは決めた大きさまで
- 1以上の整数だけを返す。それ以外（つながらない・404・JSON でない・欄が無い）は None（使わない）
"""

from __future__ import annotations

import http.client
import json
import urllib.error
import urllib.request
from typing import Any
from urllib.parse import urlsplit

from commandpilot.llm.clients.http_json import NoRedirect
from commandpilot.llm.clients.reply import MAX_TOKENS_PER_CALL

PROPS_TIMEOUT_SECONDS = 3.0
MAX_PROPS_BYTES = 256 * 1024
LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost"})  # 問い合わせてよいのは、この2つだけ


def props_url(base_url: str | None) -> str | None:
    """接続先（例: http://127.0.0.1:8080/v1）から、サーバーの根の /props の URL。手元の http でなければ None。"""
    if not base_url:
        return None
    try:
        parts = urlsplit(base_url)
        host = parts.hostname
        port = parts.port
    except ValueError:
        return None
    if parts.scheme != "http" or host is None or host.lower() not in LOCAL_HOSTS:
        return None
    netloc = f"{host}:{port}" if port is not None else host
    return f"http://{netloc}/props"


def read_server_context(base_url: str | None) -> int | None:
    """手元のサーバーが返した読める量（トークン）。分からなければ None。例外は出さない。"""
    url = props_url(base_url)
    if url is None:
        return None
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect)
    request = urllib.request.Request(url, method="GET", headers={"Accept": "application/json"})
    try:
        with opener.open(request, timeout=PROPS_TIMEOUT_SECONDS) as response:
            if response.status != 200:
                return None
            raw = response.read(MAX_PROPS_BYTES)
        data: Any = json.loads(raw.decode("utf-8"))
    except urllib.error.HTTPError as exc:  # 404 など。応答を閉じてから使わない（開いたままにしない）
        exc.close()
        return None
    except (OSError, ValueError, urllib.error.URLError, http.client.HTTPException):
        # つながらない・時間切れ・JSON でない・応答が途中で切れた／状態の行が壊れている（HTTPException は URLError に包まれない）
        return None
    settings = data.get("default_generation_settings") if isinstance(data, dict) else None
    n_ctx = settings.get("n_ctx") if isinstance(settings, dict) else None
    if isinstance(n_ctx, int) and not isinstance(n_ctx, bool) and 1 <= n_ctx <= MAX_TOKENS_PER_CALL:
        return n_ctx  # 大きすぎる値は使わない（読める量からの文字数の計算が壊れないように）
    return None
