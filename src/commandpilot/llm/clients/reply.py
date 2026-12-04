"""型付き・使用量付きの呼び出しの値と読み方（CommandPilot が書いた。DriftPilot からの写しではない。REQ-04、ADR-0018 決定3）。

写した接続の口 ask（文を渡して文が返る）は変えない。ここは、関所が使う ask_typed の次の3つを持つ。
- 答え（Reply）：答えの文・入力と出力のトークン・終わりの理由・長さの上限で切れたか
- 渡す型の情報（ReplyShape）：JSON Schema の辞書。API の3形式は送る本文に入れ、CLI の2形式と custom-http-json は使わない
- 形式ごとの「送る値」と「読む値」（本文に入れる型の指定、応答の使用量・終わりの理由・切れの印）

切れの印（ADR-0018 決定3・REQ-04）：chat は finish_reason が length、responses は status が incomplete で
incomplete_details.reason が max_output_tokens、anthropic は stop_reason が max_tokens。
CLI と custom-http-json は切れを見つけられないので truncated は None（見つけられない）。

読む関数は応答の中身を属性や例外に残さない（Reply を返すだけ）。
"""

from __future__ import annotations

import base64
import json
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any, Protocol

from commandpilot.llm.clients.client import LLMError
from commandpilot.llm.clients.http_json import is_retryable
from commandpilot.llm.clients.wire import chat_text, responses_text

DEFAULT_SHAPE_NAME = "reply"


@dataclass(frozen=True)
class Reply:
    """型付きの呼び出しの答え。トークンが分からないときは None。truncated は見つけられないとき None。"""

    text: str
    input_tokens: int | None = None
    output_tokens: int | None = None
    finish_reason: str | None = None
    truncated: bool | None = None
    has_text: bool = True  # 答えの文があったか（拒否などで文が無くても、返された使用量は読んで残す）


@dataclass(frozen=True)
class ReplyShape:
    """答えの型（JSON Schema の辞書）。API の3形式の「型を渡す機能」にそのまま渡す。"""

    schema: dict[str, Any]
    name: str = DEFAULT_SHAPE_NAME


@dataclass(frozen=True)
class ImageInput:
    """画像1枚（REQ-72、ADR-0037 決定4。CommandPilot の足し）。mime は image/jpeg など、data は画像のバイト列。

    画像を送れる形式（chat-completions・responses・anthropic-messages）の接続だけが受け取る。
    CLI の2形式と custom-http-json の接続は受け取らず、関所が先に断る。
    """

    mime: str
    data: bytes

    @property
    def base64(self) -> str:
        return base64.b64encode(self.data).decode("ascii")

    @property
    def data_url(self) -> str:
        return f"data:{self.mime};base64,{self.base64}"


def anthropic_user_content(prompt: str, images: Sequence[ImageInput]) -> str | list[dict[str, Any]]:
    """anthropic-messages の user の content。画像が無ければ文のまま、あれば [image…, text]。"""
    if not images:
        return prompt
    blocks: list[dict[str, Any]] = [
        {"type": "image", "source": {"type": "base64", "media_type": image.mime, "data": image.base64}}
        for image in images
    ]
    blocks.append({"type": "text", "text": prompt})
    return blocks


def chat_user_content(prompt: str, images: Sequence[ImageInput]) -> str | list[dict[str, Any]]:
    """chat-completions の user の content。画像が無ければ文のまま、あれば [text, image_url…]。"""
    if not images:
        return prompt
    parts: list[dict[str, Any]] = [{"type": "text", "text": prompt}]
    parts.extend({"type": "image_url", "image_url": {"url": image.data_url}} for image in images)
    return parts


def responses_input(prompt: str, images: Sequence[ImageInput]) -> str | list[dict[str, Any]]:
    """responses の input。画像が無ければ文のまま、あれば [{role: user, content: [input_text, input_image…]}]。"""
    if not images:
        return prompt
    content: list[dict[str, Any]] = [{"type": "input_text", "text": prompt}]
    content.extend({"type": "input_image", "image_url": image.data_url} for image in images)
    return [{"role": "user", "content": content}]


class TypedLLMClient(Protocol):
    """関所が使う口。ask_typed は、型付きで1回送って Reply を返す（失敗は LLMError）。ask は llm check 用の今の口。

    images は REQ-72 の足し（既定は空）。画像を送れない形式の接続は、画像を渡されない（関所が先に断る）。
    """

    def ask(self, prompt: str) -> str: ...

    def ask_typed(self, prompt: str, shape: ReplyShape | None = None, *, images: Sequence[ImageInput] = ()) -> Reply: ...

    @property
    def model_name(self) -> str: ...


# --- 送る値（本文に入れる型の指定） ---


def chat_format(shape: ReplyShape) -> dict[str, Any]:
    """chat-completions の response_format（json_schema・strict）。"""
    return {"type": "json_schema", "json_schema": {"name": shape.name, "strict": True, "schema": shape.schema}}


def responses_format(shape: ReplyShape) -> dict[str, Any]:
    """responses の text（format が json_schema・strict）。"""
    return {"format": {"type": "json_schema", "name": shape.name, "strict": True, "schema": shape.schema}}


def anthropic_format(shape: ReplyShape) -> dict[str, Any]:
    """anthropic-messages の output_config（format が json_schema）。"""
    return {"format": {"type": "json_schema", "schema": shape.schema}}


# --- 読む値 ---


def _count(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def _usage(data: dict[str, Any], input_name: str, output_name: str) -> tuple[int | None, int | None]:
    usage = data.get("usage")
    if not isinstance(usage, dict):
        return None, None
    return _count(usage.get(input_name)), _count(usage.get(output_name))


def chat_reply(data: Any) -> Reply | None:
    """chat.completions の応答から Reply。形が違えば None。終わりの理由が length なら切れ。"""
    if not isinstance(data, dict):
        return None
    finish: str | None = None
    choices = data.get("choices")
    if isinstance(choices, list) and choices and isinstance(choices[0], dict):
        value = choices[0].get("finish_reason")
        finish = value if isinstance(value, str) else None
    truncated = finish == "length"
    text = chat_text(data)
    has_text = text is not None
    if text is None:
        text = ""  # 答えの文が無い（切れた・拒否など）。使用量は読んで残す
    tokens_in, tokens_out = _usage(data, "prompt_tokens", "completion_tokens")
    return Reply(text, tokens_in, tokens_out, finish, truncated, has_text)


def responses_reply(data: Any) -> Reply | None:
    """responses の応答から Reply。形が違えば None。status が incomplete で理由が max_output_tokens なら切れ。"""
    if not isinstance(data, dict):
        return None
    status = data.get("status")
    details = data.get("incomplete_details")
    reason = details.get("reason") if isinstance(details, dict) else None
    truncated = status == "incomplete" and reason == "max_output_tokens"
    finish = reason if isinstance(reason, str) else (status if isinstance(status, str) else None)
    text = responses_text(data)
    has_text = text is not None
    if text is None:
        text = ""
    tokens_in, tokens_out = _usage(data, "input_tokens", "output_tokens")
    return Reply(text, tokens_in, tokens_out, finish, truncated, has_text)


def anthropic_reply(data: Any) -> Reply | None:
    """anthropic の応答から Reply。形が違えば None。stop_reason が max_tokens なら切れ。"""
    if not isinstance(data, dict):
        return None
    stop = data.get("stop_reason")
    finish = stop if isinstance(stop, str) else None
    truncated = finish == "max_tokens"
    content = data.get("content")
    texts = (
        [
            block["text"]
            for block in content
            if isinstance(block, dict) and block.get("type") == "text" and isinstance(block.get("text"), str)
        ]
        if isinstance(content, list)
        else []
    )
    has_text = bool(texts)
    tokens_in, tokens_out = _usage(data, "input_tokens", "output_tokens")
    return Reply("".join(texts), tokens_in, tokens_out, finish, truncated, has_text)


# --- 送って読む（urllib の部品用。send_once は直さず、読む関数の中で結果を受け取る） ---


def reply_parser(read: Callable[[Any], Reply | None]) -> tuple[Callable[[bytes], str | None], list[Reply]]:
    """send_once に渡す parse と、読んだ Reply の入れ物。応答の中身はここ以外に残さない。"""
    box: list[Reply] = []

    def parse(raw: bytes) -> str | None:
        try:
            data: Any = json.loads(raw.decode("utf-8"))
        except ValueError:  # JSON でない・UTF-8 でない
            return None
        reply = read(data)
        if reply is None:
            return None
        box[:] = [reply]
        return reply.text

    return parse, box


def reply_of(result: str | LLMError, box: list[Reply]) -> Reply | LLMError:
    """send_once の結果（成功なら文）を、入れ物の Reply にする。"""
    if isinstance(result, str):
        return box[0] if box else Reply(result)
    return result


def ask_typed_with_retries(
    send: Callable[[], Reply | LLMError], max_retries: int, sleep: Callable[[float], object] = time.sleep
) -> Reply:
    """一時的な失敗だけ、1・2・4…秒（最大8秒）待って繰り返す（ask_with_retries と同じ決まり）。関所は max_retries=0 で呼ぶ。"""
    attempt = 0
    while True:
        result = send()
        if isinstance(result, Reply):
            return result
        if attempt >= max_retries or not is_retryable(result):
            raise result
        sleep(min(2**attempt, 8))
        attempt += 1
