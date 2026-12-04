"""接続の欄（その場で打つ形）の入力から、接続先と設定を作る。機器一覧から選ぶ接続は device_request.py（REQ-20）。

足りない入力・数字でないポート・知らない文字コードや改行は、`FormError`（文は利用者向けの日本語）にする。
パスワードはここでは持ち続けない（`ConnectionRequest` に入れて開く処理へ渡したら捨てる）。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Final

from commandpilot.gui.credential_use import CredentialUse
from commandpilot.terminal.decode import DEFAULT_ENCODING, ENCODINGS
from commandpilot.terminal.sendport import BACKSPACES, DEFAULT_BACKSPACE, DEFAULT_ENTER, ENTERS
from commandpilot.terminal.session import DEFAULT_SIZE, SerialTarget, SshTarget, Target, TelnetTarget

DEFAULT_BAUDRATE: Final = 9600


class FormError(ValueError):
    """入力の誤り。文は利用者向けの日本語。"""


@dataclass(frozen=True)
class ConnectionRequest:
    target: Target
    encoding: str = DEFAULT_ENCODING
    enter: str = DEFAULT_ENTER
    backspace: str = DEFAULT_BACKSPACE
    size: tuple[int, int] = DEFAULT_SIZE
    password: str = field(default="", repr=False)  # repr に出さない
    label: str = ""  # 状態の行に出す接続先の文
    # REQ-20：タイトルの名前（機器一覧からなら機器名、その場で打つ接続ならホスト。シリアルはポートの指定）と、機器一覧の機器名
    # （端末ログの接続の行に入れる。その場で打つ接続は空）、効いている必ず承認のうちオフの項目の表示名
    name: str = ""
    device_name: str = ""
    must_approve_off: tuple[str, ...] = ()
    # REQ-23：機器一覧から選んだ接続の資格情報の使い方（その場で打つ接続は None。秘密は持たない）
    credentials: CredentialUse | None = None
    # REQ-25：下げた設定の印（承認：自動・必ず承認オフ：…・鍵の自動許可。題と枠に出す）と、段ごと（踏み台 → 機器）の「ホスト鍵が違っても
    # 自動で許可する」の今効いている値（空は全段オフ）、機器一覧から作った接続か（その場で打つ接続は False）
    marks: tuple[str, ...] = ()
    stage_auto_accept: tuple[bool, ...] = ()
    in_device_list: bool = False
    # REQ-31：接続した後の窓の大きさの変更を機器へ知らせないか（機器一覧の列。None は全体の設定に従う。その場で打つ接続は常に None）
    no_resize_notice: bool | None = None


def _text(params: dict[str, Any], key: str) -> str:
    value = params.get(key)
    return value.strip() if isinstance(value, str) else ""


def _number(params: dict[str, Any], key: str, default: int, what: str, *, maximum: int | None = None) -> int:
    value = params.get(key)
    if value is None or (isinstance(value, str) and not value.strip()):
        return default
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        raise FormError(f"{what}は数字で入力してください")
    try:
        number = int(value.strip() if isinstance(value, str) else value)
    except ValueError:
        raise FormError(f"{what}は数字で入力してください") from None
    if number < 1:
        raise FormError(f"{what}は 1 以上の数字で入力してください")
    if maximum is not None and number > maximum:
        raise FormError(f"{what}は {maximum} 以下の数字で入力してください")
    return number


def _host(params: dict[str, Any]) -> str:
    host = _text(params, "host")
    if not host:
        raise FormError("ホストを入力してください")
    if any(ch.isspace() for ch in host):
        raise FormError("ホストに空白は使用できません")
    return host


def _choice(params: dict[str, Any], key: str, allowed: dict[str, Any] | tuple[str, ...], default: str, what: str) -> str:
    value = params.get(key)
    if value is None or value == "":
        return default
    if not isinstance(value, str) or value not in allowed:
        raise FormError(f"{what}が不正です（{value!r}）。{' / '.join(allowed)} から選択してください")
    return value


def window_size(params: dict[str, Any]) -> tuple[int, int]:
    """画面の桁・行（無ければ既定）。"""
    columns = _number(params, "columns", DEFAULT_SIZE[0], "桁", maximum=1000)
    rows = _number(params, "rows", DEFAULT_SIZE[1], "行", maximum=1000)
    return columns, rows


def parse_request(params: dict[str, Any]) -> ConnectionRequest:
    """画面の入力から、接続の要求を作る。誤りは `FormError`。"""
    if not isinstance(params, dict):
        raise FormError("入力内容を読み取れません")
    kind = params.get("kind")
    encoding = _choice(params, "encoding", ENCODINGS, DEFAULT_ENCODING, "文字コード")
    enter = _choice(params, "enter", ENTERS, DEFAULT_ENTER, "Enter キーの送信コード")
    backspace = _choice(params, "backspace", BACKSPACES, DEFAULT_BACKSPACE, "BS/DEL")
    size = window_size(params)
    password = ""
    target: Target
    match kind:
        case "ssh":
            host, username = _host(params), _text(params, "username")
            if not username:
                raise FormError("ユーザー名を入力してください")
            port = _number(params, "port", 22, "ポート", maximum=65535)
            target = SshTarget(host=host, username=username, port=port, legacy=params.get("legacy") is True)
            label = f"{username}@{host}" + (f":{port}" if port != 22 else "")
            name = host
            value = params.get("password")
            password = value if isinstance(value, str) else ""
        case "telnet":
            host = _host(params)
            port = _number(params, "port", 23, "ポート", maximum=65535)
            target = TelnetTarget(host=host, port=port)
            label = f"{host}:{port}"
            name = host
        case "serial":
            device = _text(params, "device")
            if not device:
                raise FormError("シリアルポート（COM3 など）を入力してください")
            baudrate = _number(params, "baudrate", DEFAULT_BAUDRATE, "ボーレート")
            try:
                target = SerialTarget(device=device, baudrate=baudrate)
            except ValueError as exc:
                raise FormError(f"シリアルの設定が正しくありません（{exc}）") from None
            label = f"{device}（{baudrate}bps）"
            name = device
        case _:
            raise FormError("接続方式（SSH・Telnet・シリアル）を選択してください")
    return ConnectionRequest(target, encoding, enter, backspace, size, password, label, name)
