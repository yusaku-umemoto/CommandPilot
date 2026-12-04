"""機器の種類ごとの値（``profiles/linux.toml`` など）を読む（ADR-0021 決定1。REQ-38）。

書いてよい項目は次の4つだけ。知らない項目・型の違い・1未満の数・空や改行のあるコマンドは、場所つきの誤り（``ProfileError``）にする（黙って無視しない）。

- ``batch_size``：次の一手で一度に出させる数 N（1〜10）
- ``max_rounds``：繰り返しの上限（周の数。1以上）
- ``send_mode``：1手を実行の送り方。今は ``"prompt"``（プロンプトが返るのを見て次へ）だけ
  （N 秒待って次へ、に要る秒数の項目がまだ無いため。項目を足すときは、必要だと示した実験の ID を書く）
- ``base_info``：基本情報を集めるコマンドの並び（1つ以上。1つずつ1手を実行で送る）

流れが最初に1回読み、部品には引数で渡す（部品は profiles を読まない）。パッケージの外のファイルは読まない（名前は英小文字・数字・``_``・``-`` だけ。先頭は ``-`` 以外）。
"""

from __future__ import annotations

import re
import tomllib
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

PROFILES_DIR: Final = Path(__file__).resolve().parent
KEYS: Final = ("batch_size", "max_rounds", "send_mode", "base_info")
SEND_MODES: Final = ("prompt",)
MAX_BATCH_SIZE: Final = 10
_NAME: Final = re.compile(r"[a-z0-9_][a-z0-9_-]*")  # cisco-ios のように - を含む名前を受ける（REQ-47）


class ProfileError(Exception):
    """profiles のファイルの誤り。文は、どのファイルのどの項目が、なぜ。"""

    def __init__(self, file: str, location: str, message: str) -> None:
        self.file = file
        self.location = location
        self.message = message
        super().__init__(f"{file}: {location}: {message}" if location else f"{file}: {message}")


@dataclass(frozen=True)
class Profile:
    name: str
    batch_size: int
    max_rounds: int
    send_mode: str
    base_info: tuple[str, ...]


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def parse_profile(name: str, text: str) -> Profile:
    """TOML の文字から読む。誤りは ``ProfileError``。"""
    file = f"{name}.toml"
    try:
        raw = tomllib.loads(text)
    except tomllib.TOMLDecodeError:
        raise ProfileError(file, "", "TOML として読めません") from None
    for key in raw:
        if key not in KEYS:
            raise ProfileError(file, key, f"知らない項目です（書ける項目：{'・'.join(KEYS)}）")
    for key in KEYS:
        if key not in raw:
            raise ProfileError(file, key, "項目がありません")
    batch = raw["batch_size"]
    if not _is_int(batch) or not 1 <= batch <= MAX_BATCH_SIZE:
        raise ProfileError(file, "batch_size", f"1〜{MAX_BATCH_SIZE} の整数にしてください: {batch!r}")
    rounds = raw["max_rounds"]
    if not _is_int(rounds) or rounds < 1:
        raise ProfileError(file, "max_rounds", f"1以上の整数にしてください: {rounds!r}")
    mode = raw["send_mode"]
    if mode not in SEND_MODES:
        raise ProfileError(file, "send_mode", f"今使える送り方は {'・'.join(SEND_MODES)} だけです: {mode!r}")
    commands = raw["base_info"]
    if not isinstance(commands, list) or not commands:
        raise ProfileError(file, "base_info", "コマンドの並び（1つ以上）にしてください")
    checked: list[str] = []
    for number, command in enumerate(commands, start=1):
        where = f"base_info の{number}番目"
        if not isinstance(command, str):
            raise ProfileError(file, where, f"文字ではありません: {command!r}")
        if not command.strip():
            raise ProfileError(file, where, "空のコマンドです")
        if any(char in command for char in "\r\n") or any(unicodedata.category(char) == "Cc" and char != "\t" for char in command):
            raise ProfileError(file, where, "コマンドは1行で、制御文字を含められません")
        checked.append(command.strip())
    return Profile(name=name, batch_size=batch, max_rounds=rounds, send_mode=mode, base_info=tuple(checked))


def load_profile(name: str = "linux", *, directory: Path | None = None) -> Profile:
    """``<名前>.toml`` を読む（既定の置き場所はこのパッケージの中）。名前の決まりに合わない・無い・読めないときは ``ProfileError``。"""
    if not _NAME.fullmatch(name):
        raise ProfileError(f"{name}.toml", "", "名前は、英小文字・数字・_・- だけで書いてください（先頭は - 以外）")
    path = (directory or PROFILES_DIR) / f"{name}.toml"
    try:
        text = path.read_bytes().decode("utf-8")
    except FileNotFoundError:
        raise ProfileError(path.name, "", "ファイルがありません") from None
    except (OSError, UnicodeDecodeError) as exc:
        raise ProfileError(path.name, "", f"読めません（{type(exc).__name__}）") from None
    return parse_profile(name, text)


__all__ = ["KEYS", "MAX_BATCH_SIZE", "SEND_MODES", "Profile", "ProfileError", "load_profile", "parse_profile"]
