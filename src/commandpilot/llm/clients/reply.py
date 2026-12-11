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

from commandpilot.llm.clients.client import LLMError, LLMResponseError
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


# 1回の呼び出しで数えてよいトークン数の上限（入力・出力それぞれ）。今のモデルの読める量（最大で1,000万程度）より十分に大きい。
# これを越える値は壊れた応答とみて「分からない」（None）にする（桁の大きすぎる数で料金の計算・数えるファイルが壊れないように）
MAX_TOKENS_PER_CALL = 100_000_000


def _count(value: Any) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= MAX_TOKENS_PER_CALL:
        return value
    return None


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


# --- 送る本文の文字と、応答の読み方の上限（urllib の部品用。2026-12-09。http_json は写し元のまま直さない） ---

MAX_RESPONSE_BYTES = 16 * 1024 * 1024  # 応答の本文の上限（LLM の答えはこれより十分に小さい）
MAX_EVENT_LINE_BYTES = 4 * 1024 * 1024  # 流す応答の1行の上限
DEADLINE_FACTOR = 4  # 1回の送信の全体の締め切り = 1回の読み取りの待ち時間（timeout）× この数
_READ_CHUNK = 65536
_monotonic = time.monotonic  # テストで差し替える


def ensure_utf8(*texts: str) -> None:
    """送る文が UTF-8 にできるか（対になっていないサロゲートが無いか）。できなければ送らずに LLMResponseError。"""
    try:
        for text in texts:
            text.encode("utf-8")
        return
    except UnicodeEncodeError:
        pass
    raise LLMResponseError()  # except の外で作る（元の例外を __context__ につながない）


def utf8(text: str) -> bytes:
    """送る本文を UTF-8 にする。できなければ送らずに LLMResponseError。"""
    ensure_utf8(text)
    return text.encode("utf-8")


class _ResponseTooLarge(ValueError):
    """応答が大きすぎる（send_once・stream_once は ValueError を LLMResponseError に写す）。"""


class _PastDeadline(TimeoutError):
    """1回の送信の全体の締め切りを過ぎた（OSError の仲間なので、send_once・stream_once は LLMConnectionError に写す）。"""


def new_deadline(timeout: float | None) -> float:
    """今から数えた、1回の送信の全体の締め切り（時刻）。timeout × DEADLINE_FACTOR 秒あと（LimitedOpener と同じ値）。"""
    wait = 60.0 if timeout is None else float(timeout)
    return _monotonic() + wait * DEADLINE_FACTOR


def check_deadline(deadline: float) -> None:
    """締め切りを過ぎていれば、LimitedOpener と同じ種類（OSError の仲間。LLMConnectionError に写る）を出す。"""
    if _monotonic() > deadline:
        raise _PastDeadline()


def remaining(deadline: float) -> float:
    """締め切りまでの残りの秒（過ぎていれば 0）。"""
    return max(0.0, deadline - _monotonic())


class _LimitedResponse:
    """応答の読み方に、大きさの上限と全体の締め切りを足す包み。1回の読み取りの待ちは、今までどおり timeout まで。"""

    def __init__(self, inner: Any, deadline: float) -> None:
        self._inner = inner
        self._deadline = deadline
        self._total = 0

    def __enter__(self) -> _LimitedResponse:
        return self

    def __exit__(self, *exc: object) -> None:
        self._inner.close()

    def __getattr__(self, name: str) -> Any:  # headers・status など
        return getattr(self._inner, name)

    def _count(self, size: int) -> None:
        self._total += size
        if self._total > MAX_RESPONSE_BYTES:
            raise _ResponseTooLarge()

    def _check_time(self) -> None:
        if _monotonic() > self._deadline:
            raise _PastDeadline()

    def read(self, amt: int | None = None) -> bytes:
        read1 = getattr(self._inner, "read1", None)
        if read1 is None:  # 届いた分だけ返す読み方が無い：上限の1つ先まで1回で読む
            self._check_time()
            data = self._inner.read(MAX_RESPONSE_BYTES + 1 if amt is None else amt)
            self._count(len(data))
            return data
        pieces: list[bytes] = []
        while amt is None or sum(map(len, pieces)) < amt:
            self._check_time()
            want = _READ_CHUNK if amt is None else min(_READ_CHUNK, amt - sum(map(len, pieces)))
            chunk = read1(want)
            if not chunk:
                break
            self._count(len(chunk))
            pieces.append(chunk)
        return b"".join(pieces)

    def readline(self, limit: int = -1) -> bytes:
        self._check_time()
        cap = MAX_EVENT_LINE_BYTES if limit is None or limit < 0 else min(limit, MAX_EVENT_LINE_BYTES)
        line = self._inner.readline(cap)
        self._count(len(line))
        if len(line) >= MAX_EVENT_LINE_BYTES and not line.endswith(b"\n"):
            raise _ResponseTooLarge()  # 1行が長すぎる
        return line


class LimitedOpener:
    """urllib の開く部品を包み、応答の本文を MAX_RESPONSE_BYTES まで・全体を timeout × DEADLINE_FACTOR 秒までにする。

    越えたら、send_once・stream_once の今の写し方で、大きすぎは LLMResponseError、締め切りは LLMConnectionError になる。
    HTTPError（3xx・4xx・5xx）はそのまま外へ出す（エラーの本文は http_json が先頭だけ読む）。
    """

    def __init__(self, inner: Any) -> None:
        self._inner = inner

    def open(self, request: Any, timeout: float | None = None) -> _LimitedResponse:
        wait = 60.0 if timeout is None else float(timeout)
        deadline = _monotonic() + wait * DEADLINE_FACTOR
        return _LimitedResponse(self._inner.open(request, timeout=timeout), deadline)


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
