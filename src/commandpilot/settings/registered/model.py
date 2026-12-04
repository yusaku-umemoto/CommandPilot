"""登録コマンド1件の形と、その検査・行への分け方・変数の置き換え（REQ-26。ADR-0027 決定3）。

欄は次のとおり。

- ``name``：名前（前後の空白を除く。1〜64文字。制御文字は使えない）
- ``description``：説明（省ける。200文字まで）
- ``body``：中身（複数行。200行・2万文字まで。タブと改行以外の制御文字は使えない。空白だけは誤り）
- ``mode``：送り方。``prompt``（①1行ずつ送信（プロンプトの表示を待つ）・既定）・``wait``（②1行ずつ送信（指定秒数待つ））・``continuous``（③連続して送信）
- ``wait_seconds``：②の N 秒（0 より大きく 3600 以下。小数も可）。②では必須で、既定値は持たない
- ``line_interval_ms``：③の行の間隔（ミリ秒。0〜60000 の整数。省けば 0）
- ``prompt_timeout_seconds``：①でプロンプトが戻るのを待つ時間（1〜3600 の整数。省けば 30 秒）

ほかの送り方の欄を書いたとき・知らない欄があるときは誤り。誤りの文は場所だけを書き、中身の値は入れない
（例「command[2].wait_seconds は …」）。

変数は ``{{device}}``（機器名）と ``{{host}}``（機器一覧のホスト）だけを置き換える。置き換えたあとに ``{{`` が残れば誤りにして送らない。
"""

from __future__ import annotations

import math
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final

MODE_PROMPT: Final = "prompt"
MODE_WAIT: Final = "wait"
MODE_CONTINUOUS: Final = "continuous"
MODES: Final = (MODE_PROMPT, MODE_WAIT, MODE_CONTINUOUS)
MODE_LABELS: Final = {
    MODE_PROMPT: "1行ずつ送信（プロンプトの表示を待つ）",
    MODE_WAIT: "1行ずつ送信（指定秒数待つ）",
    MODE_CONTINUOUS: "連続して送信",
}

DEFAULT_PROMPT_TIMEOUT_SECONDS: Final = 30
DEFAULT_LINE_INTERVAL_MS: Final = 0
MAX_NAME_CHARS: Final = 64
MAX_DESCRIPTION_CHARS: Final = 200
MAX_BODY_LINES: Final = 200
MAX_BODY_CHARS: Final = 20_000
MAX_WAIT_SECONDS: Final = 3600
MAX_LINE_INTERVAL_MS: Final = 60_000
MAX_PROMPT_TIMEOUT_SECONDS: Final = 3600

COMMAND_KEYS: Final = ("name", "description", "body", "mode", "wait_seconds", "line_interval_ms", "prompt_timeout_seconds")
REQUIRED_KEYS: Final = ("name", "body")

# ②③で確認の画面に出す警告（依頼書の3）
UNCHECKED_WARNING: Final = "プロンプトを確認せずに送信します（確認を求めるコマンドが含まれると、次の行がその応答として入力されます）"

VAR_DEVICE: Final = "{{device}}"
VAR_HOST: Final = "{{host}}"

_CONTROL_ANY = re.compile("[\\x00-\\x1f\\x7f-\\x9f\\u2028\\u2029]")
_CONTROL_BODY = re.compile("[\\x00-\\x08\\x0b\\x0c\\x0e-\\x1f\\x7f-\\x9f\\u2028\\u2029]")  # タブ・改行（CR・LF）は使える
_LINE_BREAK = re.compile(r"\r\n|\r|\n")
_VARIABLE = re.compile(r"\{\{[^{}\r\n]*\}\}")


class CommandError(ValueError):
    """登録コマンドの誤り。``where`` は場所（例 ``command[2].wait_seconds``）、文は場所と理由だけ（値は入れない）。"""

    def __init__(self, where: str, message: str) -> None:
        self.where = where
        self.reason = message
        super().__init__(f"{where} {message}")


@dataclass(frozen=True)
class RegisteredCommand:
    name: str
    body: str
    description: str = ""
    mode: str = MODE_PROMPT
    wait_seconds: float | None = None
    line_interval_ms: int | None = None
    prompt_timeout_seconds: int | None = None

    @property
    def effective_prompt_timeout(self) -> int:
        return DEFAULT_PROMPT_TIMEOUT_SECONDS if self.prompt_timeout_seconds is None else self.prompt_timeout_seconds

    @property
    def effective_line_interval_ms(self) -> int:
        return DEFAULT_LINE_INTERVAL_MS if self.line_interval_ms is None else self.line_interval_ms


def name_key(name: str) -> str:
    """名前の重なりを見る形（大文字・小文字を区別しない）。"""
    return name.strip().casefold()


def split_lines(body: str) -> tuple[str, ...]:
    """中身を行に分ける。改行（CRLF・CR・LF）で分け、最後の改行で空の行は増やさない。途中の空行は空の行として残す（Enter だけを送る）。"""
    lines = _LINE_BREAK.split(body)
    if len(lines) > 1 and lines[-1] == "":
        lines.pop()
    return tuple(lines)


def _is_number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def check_command(command: RegisteredCommand, where: str = "command") -> RegisteredCommand:
    """1件を確認して、名前を整えた1件を返す。誤りは ``CommandError``。"""
    name = command.name
    if not isinstance(name, str):
        raise CommandError(f"{where}.name", "は文字にしてください")
    name = name.strip()
    if not name:
        raise CommandError(f"{where}.name", "は空にできません")
    if len(name) > MAX_NAME_CHARS:
        raise CommandError(f"{where}.name", f"は {MAX_NAME_CHARS} 文字までにしてください")
    if _CONTROL_ANY.search(name):
        raise CommandError(f"{where}.name", "に制御文字は使えません")
    description = command.description
    if not isinstance(description, str):
        raise CommandError(f"{where}.description", "は文字にしてください")
    if len(description) > MAX_DESCRIPTION_CHARS:
        raise CommandError(f"{where}.description", f"は {MAX_DESCRIPTION_CHARS} 文字までにしてください")
    if _CONTROL_ANY.search(description):
        raise CommandError(f"{where}.description", "に制御文字は使えません（1行で書いてください）")
    body = command.body
    if not isinstance(body, str):
        raise CommandError(f"{where}.body", "は文字にしてください")
    if not body.strip():
        raise CommandError(f"{where}.body", "は空にできません（空白だけも誤りです）")
    if len(body) > MAX_BODY_CHARS:
        raise CommandError(f"{where}.body", f"は {MAX_BODY_CHARS} 文字までにしてください")
    if _CONTROL_BODY.search(body):
        raise CommandError(f"{where}.body", "にタブと改行以外の制御文字は使えません")
    if len(split_lines(body)) > MAX_BODY_LINES:
        raise CommandError(f"{where}.body", f"は {MAX_BODY_LINES} 行までにしてください")
    mode = command.mode
    if not isinstance(mode, str) or mode not in MODES:
        raise CommandError(f"{where}.mode", f"は {'・'.join(MODES)} のどれかにしてください")
    _check_numbers(command, where)
    return RegisteredCommand(name, body, description, mode, command.wait_seconds, command.line_interval_ms,
                             command.prompt_timeout_seconds)


def _check_numbers(command: RegisteredCommand, where: str) -> None:
    mode = command.mode
    wait, interval, timeout = command.wait_seconds, command.line_interval_ms, command.prompt_timeout_seconds
    if mode == MODE_WAIT:
        if wait is None:
            raise CommandError(f"{where}.wait_seconds", "がありません（1行ずつ送信（指定秒数待つ）では必ず入力してください）")
        if not _is_number(wait) or not math.isfinite(wait) or wait <= 0 or wait > MAX_WAIT_SECONDS:
            raise CommandError(f"{where}.wait_seconds", f"は 0 より大きく {MAX_WAIT_SECONDS} 以下の数にしてください")
    elif wait is not None:
        raise CommandError(f"{where}.wait_seconds", "は「1行ずつ送信（指定秒数待つ）」のときだけ書けます")
    if mode == MODE_CONTINUOUS:
        if interval is not None and (type(interval) is not int or not 0 <= interval <= MAX_LINE_INTERVAL_MS):
            raise CommandError(f"{where}.line_interval_ms", f"は 0 から {MAX_LINE_INTERVAL_MS} までの整数（ミリ秒）にしてください")
    elif interval is not None:
        raise CommandError(f"{where}.line_interval_ms", "は「連続して送信」のときだけ書けます")
    if mode == MODE_PROMPT:
        if timeout is not None and (type(timeout) is not int or not 1 <= timeout <= MAX_PROMPT_TIMEOUT_SECONDS):
            raise CommandError(f"{where}.prompt_timeout_seconds", f"は 1 から {MAX_PROMPT_TIMEOUT_SECONDS} までの整数（秒）にしてください")
    elif timeout is not None:
        raise CommandError(f"{where}.prompt_timeout_seconds", "は「1行ずつ送信（プロンプトの表示を待つ）」のときだけ書けます")


def check_commands(commands: Iterable[RegisteredCommand], where: str = "command") -> tuple[RegisteredCommand, ...]:
    """一覧を確認する。1件ずつの検査と、名前の重なり（大文字・小文字を区別しない）。"""
    checked: list[RegisteredCommand] = []
    seen: set[str] = set()
    for index, command in enumerate(commands):
        item = check_command(command, f"{where}[{index}]")
        key = name_key(item.name)
        if key in seen:
            raise CommandError(f"{where}[{index}].name", "が前の登録コマンドと同じです（大文字・小文字は区別しません）")
        seen.add(key)
        checked.append(item)
    return tuple(checked)


def command_from_mapping(item: Any, where: str) -> RegisteredCommand:
    """表（TOML・JSON から読んだもの）から1件を作る。知らない欄・足りない欄・型の違いは ``CommandError``。"""
    if not isinstance(item, Mapping):
        raise CommandError(where, "は表にしてください")
    for key in item:
        if key not in COMMAND_KEYS:
            raise CommandError(f"{where}.{key}", "は不明な欄です")
    for key in REQUIRED_KEYS:
        if key not in item:
            raise CommandError(f"{where}.{key}", "がありません")
    for key in ("name", "body", "description", "mode"):
        if key in item and not isinstance(item[key], str):
            raise CommandError(f"{where}.{key}", "は文字にしてください")
    wait = item.get("wait_seconds")
    if wait is not None and not _is_number(wait):
        raise CommandError(f"{where}.wait_seconds", "は数にしてください")
    for key in ("line_interval_ms", "prompt_timeout_seconds"):
        value = item.get(key)
        if value is not None and type(value) is not int:
            raise CommandError(f"{where}.{key}", "は整数にしてください")
    command = RegisteredCommand(
        name=item["name"], body=item["body"], description=item.get("description", ""), mode=item.get("mode", MODE_PROMPT),
        wait_seconds=wait, line_interval_ms=item.get("line_interval_ms"),
        prompt_timeout_seconds=item.get("prompt_timeout_seconds"))
    return check_command(command, where)


def command_to_mapping(command: RegisteredCommand) -> dict[str, Any]:
    """1件を表にする（書く欄だけ。省ける欄で値が無いものは入れない）。"""
    data: dict[str, Any] = {"name": command.name}
    if command.description:
        data["description"] = command.description
    data["body"] = command.body
    data["mode"] = command.mode
    if command.wait_seconds is not None:
        data["wait_seconds"] = command.wait_seconds
    if command.line_interval_ms is not None:
        data["line_interval_ms"] = command.line_interval_ms
    if command.prompt_timeout_seconds is not None:
        data["prompt_timeout_seconds"] = command.prompt_timeout_seconds
    return data


def commands_from_list(items: Any, where: str) -> tuple[RegisteredCommand, ...]:
    """並び（TOML の [[command]]・JSON の配列）から一覧を作る。名前の重なりも誤り。"""
    if not isinstance(items, Sequence) or isinstance(items, (str, bytes)):
        raise CommandError(where, "は並びにしてください")
    return check_commands((command_from_mapping(item, f"{where}[{i}]") for i, item in enumerate(items)), where)


def render_body(body: str, *, device_name: str | None, host: str | None) -> str:
    """中身の ``{{device}}``（機器名）・``{{host}}``（ホスト）を置き換える。知らない ``{{…}}`` が残れば ``CommandError``（送らない）。

    機器名が無い接続（その場で打った接続）で ``{{device}}`` を使うと誤り。ホストが無ければ ``{{host}}`` も誤り。
    """
    text = body
    if VAR_DEVICE in text:
        if not device_name:
            raise CommandError("body", "の {{device}} は、機器一覧から選んだ接続でだけ使えます（この接続には機器名がありません）")
        text = text.replace(VAR_DEVICE, device_name)
    if VAR_HOST in text:
        if not host:
            raise CommandError("body", "の {{host}} に置き換えるホストがありません")
        text = text.replace(VAR_HOST, host)
    unknown = [token for token in _VARIABLE.findall(text)]
    if unknown:
        shown = "・".join(dict.fromkeys(unknown))
        raise CommandError("body", f"に不明な変数があります：{shown}（使えるのは {VAR_DEVICE} と {VAR_HOST} だけです）")
    if "{{" in text:
        raise CommandError("body", "に「{{」が残っています（使えるのは {{device}} と {{host}} だけです）")
    return text
