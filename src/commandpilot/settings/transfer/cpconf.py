"""設定の書き出しファイル ``.cpconf`` の形と暗号（REQ-32。ADR-0028 決定3・4）。**計算だけ**（読む・書くのは呼び出し側）。

ファイルは UTF-8 の JSON 1つ::

    {"format": "commandpilot-config", "version": 1, "encrypted": true, "created": "2026-11-17T09:00:00+09:00",
     "app_version": "0.0.1",
     "kdf": {"name": "scrypt", "salt": "<base64>", "n": 131072, "r": 8, "p": 1},   # 暗号化のときだけ
     "nonce": "<base64>",                                                          # 暗号化のときだけ
     "data": "<base64 の AES-256-GCM の暗号文>"}                                    # 暗号化しないときは中身の JSON そのもの

- 鍵は scrypt（既定は N=2^17・r=8・p=1、salt 16バイト）で合言葉から作り、AES-256-GCM（nonce 12バイト）で暗号化する。salt・nonce は書くたびに乱数
- **見出し（data 以外のすべて）を、決まった並びの JSON にして AES-GCM の「追加の検査データ」に入れる**。data だけでなく、日時・版・nonce・
  kdf の1文字の書き換えも検査に落ちる
- 合言葉の誤りと書き換えは、AES-GCM では見分けられない。どちらも同じ文（``WRONG_OR_BROKEN``）で断る
- 読むときの縛り（悪意のあるファイルでメモリや時間を使い切らせないため）：ファイルは 32MiB まで、n は 2 の累乗で 2^18 まで、r は 1〜16、
  p は 1〜4、使うメモリ（128×n×r）は 256MiB まで。知らない format・version・欄は断る
- 合言葉は 8〜1024 文字で、改行・タブなどの制御文字は使えない（書き出すとき）
- 誤りの文に、合言葉・ファイルの中身は入れない
"""

from __future__ import annotations

import base64
import binascii
import json
import os
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Final

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

FORMAT: Final = "commandpilot-config"
VERSION: Final = 1
EXTENSION: Final = ".cpconf"

DEFAULT_N: Final = 2**17
DEFAULT_R: Final = 8
DEFAULT_P: Final = 1
SALT_BYTES: Final = 16
NONCE_BYTES: Final = 12
KEY_BYTES: Final = 32

MAX_FILE_BYTES: Final = 32 * 1024 * 1024
MAX_N: Final = 2**18
MAX_R: Final = 16
MAX_P: Final = 4
MAX_SCRYPT_MEMORY: Final = 256 * 1024 * 1024

MIN_PASSPHRASE_CHARS: Final = 8
MAX_PASSPHRASE_CHARS: Final = 1024
_CONTROL: Final = re.compile("[\\x00-\\x1f\\x7f-\\x9f\\u2028\\u2029]")

WRONG_OR_BROKEN: Final = "パスフレーズが違うか、ファイルが壊れている・書き換えられています。何も変えていません"

_TOP_PLAIN: Final = {"format", "version", "encrypted", "created", "app_version", "data"}
_TOP_ENCRYPTED: Final = _TOP_PLAIN | {"kdf", "nonce"}
_KDF_KEYS: Final = {"name", "salt", "n", "r", "p"}


class CpconfError(Exception):
    """ファイルが読めない・書けない・形が違う・合言葉が合わない。``code`` は理由の種類、文は利用者向け（値・合言葉は入れない）。"""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        self.message = message
        super().__init__(message)


@dataclass(frozen=True)
class KdfParams:
    n: int = DEFAULT_N
    r: int = DEFAULT_R
    p: int = DEFAULT_P


@dataclass(frozen=True)
class Header:
    """暗号を解く前に読める見出し。"""

    version: int
    encrypted: bool
    created: datetime
    app_version: str


def check_new_passphrase(passphrase: object) -> str:
    """書き出すときの合言葉の確かめ：8〜1024 文字、制御文字は不可。誤りは ``CpconfError``（code は ``passphrase_invalid``）。"""
    if not isinstance(passphrase, str):
        raise CpconfError("passphrase_invalid", "パスフレーズは文字で渡してください")
    if len(passphrase) < MIN_PASSPHRASE_CHARS:
        raise CpconfError("passphrase_invalid", f"パスフレーズは {MIN_PASSPHRASE_CHARS} 文字以上にしてください")
    if len(passphrase) > MAX_PASSPHRASE_CHARS:
        raise CpconfError("passphrase_invalid", f"パスフレーズは {MAX_PASSPHRASE_CHARS} 文字までにしてください")
    if _CONTROL.search(passphrase):
        raise CpconfError("passphrase_invalid", "パスフレーズに改行・タブなどの制御文字は使えません")
    if not _utf8_ok(passphrase):  # 対になっていないサロゲート：鍵を作るときに UTF-8 にできず、生の例外で落ちるため
        raise CpconfError("passphrase_invalid", "パスフレーズに使えない文字があります")
    return passphrase


def _utf8_ok(text: str) -> bool:
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def _b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


def _unb64(text: object) -> bytes | None:
    if not isinstance(text, str):
        return None
    try:
        return base64.b64decode(text, validate=True)
    except (binascii.Error, ValueError):
        return None


def _derive(passphrase: str, salt: bytes, params: KdfParams) -> bytes:
    kdf = Scrypt(salt=salt, length=KEY_BYTES, n=params.n, r=params.r, p=params.p)
    return kdf.derive(passphrase.encode("utf-8"))


def _aad(header: dict[str, Any]) -> bytes:
    """見出し（data 以外）を決まった並びの JSON にしたもの。"""
    return json.dumps(header, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode("ascii")


def encode(content: dict[str, Any], passphrase: str | None, *, app_version: str, now: datetime | None = None,
           kdf: KdfParams | None = None) -> bytes:
    """中身（JSON にできる辞書）から、ファイルのバイト列を作る。``passphrase`` が None なら暗号化しない。

    ``kdf`` は scrypt の強さ（既定は N=2^17・r=8・p=1。テストが速くするために差し替える）。
    """
    moment = now if now is not None else datetime.now(timezone.utc)
    if moment.tzinfo is None or moment.utcoffset() is None:
        raise ValueError("エクスポートした日時はタイムゾーン付きにする")
    header: dict[str, Any] = {"format": FORMAT, "version": VERSION, "encrypted": passphrase is not None,
                              "created": moment.isoformat(), "app_version": app_version}
    if passphrase is None:
        document = {**header, "data": content}
    else:
        check_new_passphrase(passphrase)
        params = kdf if kdf is not None else KdfParams()
        _check_params(params)
        salt, nonce = os.urandom(SALT_BYTES), os.urandom(NONCE_BYTES)
        header["kdf"] = {"name": "scrypt", "salt": _b64(salt), "n": params.n, "r": params.r, "p": params.p}
        header["nonce"] = _b64(nonce)
        plain = json.dumps(content, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        key = _derive(passphrase, salt, params)
        sealed = AESGCM(key).encrypt(nonce, plain, _aad(header))
        document = {**header, "data": _b64(sealed)}
        del key, plain
    return (json.dumps(document, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def _check_params(params: KdfParams) -> None:
    n, r, p = params.n, params.r, params.p
    if not (isinstance(n, int) and isinstance(r, int) and isinstance(p, int)) or isinstance(n, bool):
        raise CpconfError("unsupported", "鍵導出（scrypt）の値が整数ではありません")
    if n < 2 or n > MAX_N or n & (n - 1):
        raise CpconfError("unsupported", "鍵導出（scrypt の n）が、扱える範囲（2 の累乗で 2^18 まで）を超えています")
    if not 1 <= r <= MAX_R:
        raise CpconfError("unsupported", f"鍵導出（scrypt の r）が、扱える範囲（1〜{MAX_R}）を超えています")
    if not 1 <= p <= MAX_P:
        raise CpconfError("unsupported", f"鍵導出（scrypt の p）が、扱える範囲（1〜{MAX_P}）を超えています")
    if 128 * n * r > MAX_SCRYPT_MEMORY:
        raise CpconfError("unsupported", "鍵導出（scrypt）が使うメモリが、扱える範囲（256MiB まで）を超えています")


def _parse(raw: bytes) -> dict[str, Any]:
    if not isinstance(raw, (bytes, bytearray)):
        raise CpconfError("invalid_file", "ファイルの中身を読めません")
    if len(raw) > MAX_FILE_BYTES:
        raise CpconfError("too_large", f"ファイルが大きすぎます（{MAX_FILE_BYTES // (1024 * 1024)}MiB まで）")
    try:
        document = json.loads(bytes(raw).decode("utf-8"))
    except UnicodeDecodeError:
        raise CpconfError("invalid_file", "UTF-8 の文字ではありません。設定のファイルではないか、壊れています") from None
    except (ValueError, RecursionError):
        raise CpconfError("invalid_file", "JSON として読めません。設定のファイルではないか、壊れています") from None
    if not isinstance(document, dict):
        raise CpconfError("invalid_file", "一番外は表（JSON のオブジェクト）にしてください")
    if document.get("format") != FORMAT:
        raise CpconfError("unsupported", f"format が {FORMAT} ではありません。CommandPilot の設定のファイルではありません")
    version = document.get("version")
    if type(version) is not int or version != VERSION:
        raise CpconfError("unsupported", f"version {VERSION} だけ読めます。このファイルはもっと新しい版で書かれたかもしれません")
    encrypted = document.get("encrypted")
    if type(encrypted) is not bool:
        raise CpconfError("invalid_file", "encrypted は true か false にしてください")
    allowed = _TOP_ENCRYPTED if encrypted else _TOP_PLAIN
    for key in document:
        if key not in allowed:
            raise CpconfError("invalid_file", f"{key} は知らない欄です")
    for key in sorted(allowed - set(document)):
        raise CpconfError("invalid_file", f"{key} がありません")
    return document


def _header_of(document: dict[str, Any]) -> Header:
    created, app_version = document["created"], document["app_version"]
    if not isinstance(app_version, str):
        raise CpconfError("invalid_file", "app_version は文字にしてください")
    if not isinstance(created, str):
        raise CpconfError("invalid_file", "created は日時（ISO 8601）にしてください")
    try:
        moment = datetime.fromisoformat(created)
    except ValueError:
        raise CpconfError("invalid_file", "created は日時（ISO 8601）にしてください") from None
    if moment.tzinfo is None or moment.utcoffset() is None:
        raise CpconfError("invalid_file", "created にタイムゾーンがありません")
    return Header(VERSION, document["encrypted"], moment, app_version)


def inspect(raw: bytes) -> Header:
    """暗号を解かずに、形と見出しだけを確かめる（合言葉を聞くかどうかを決めるため）。形が違えば ``CpconfError``。"""
    document = _parse(raw)
    header = _header_of(document)
    if header.encrypted:
        _kdf_of(document)
        if _unb64(document["nonce"]) is None or len(_unb64(document["nonce"]) or b"") != NONCE_BYTES:
            raise CpconfError("invalid_file", "nonce の形が違います")
        if _unb64(document["data"]) is None:
            raise CpconfError("invalid_file", "data の形が違います")
    elif not isinstance(document["data"], dict):
        raise CpconfError("invalid_file", "data は表（JSON のオブジェクト）にしてください")
    return header


def _kdf_of(document: dict[str, Any]) -> tuple[bytes, KdfParams]:
    kdf = document["kdf"]
    if not isinstance(kdf, dict):
        raise CpconfError("invalid_file", "kdf は表（JSON のオブジェクト）にしてください")
    for key in kdf:
        if key not in _KDF_KEYS:
            raise CpconfError("invalid_file", f"kdf.{key} は知らない欄です")
    for key in sorted(_KDF_KEYS - set(kdf)):
        raise CpconfError("invalid_file", f"kdf.{key} がありません")
    if kdf["name"] != "scrypt":
        raise CpconfError("unsupported", "鍵導出方式は scrypt だけ読めます")
    salt = _unb64(kdf["salt"])
    if salt is None or not 8 <= len(salt) <= 64:
        raise CpconfError("invalid_file", "kdf.salt の形が違います")
    params = KdfParams(kdf["n"], kdf["r"], kdf["p"])
    _check_params(params)
    return salt, params


def decode(raw: bytes, passphrase: str | None) -> tuple[Header, dict[str, Any]]:
    """ファイルのバイト列から、見出しと中身（辞書）を取り出す。暗号化されていれば ``passphrase`` で解く。

    合言葉が違う・書き換えられている（AES-GCM の検査に落ちる）ときは、``CpconfError``（code は ``wrong_passphrase``、文は ``WRONG_OR_BROKEN``）。
    合言葉が要るのに無いときは code ``passphrase_required``。
    """
    document = _parse(raw)
    header = _header_of(document)
    if not header.encrypted:
        data = document["data"]
        if not isinstance(data, dict):
            raise CpconfError("invalid_file", "data は表（JSON のオブジェクト）にしてください")
        return header, data
    salt, params = _kdf_of(document)
    nonce = _unb64(document["nonce"])
    sealed = _unb64(document["data"])
    if nonce is None or len(nonce) != NONCE_BYTES or sealed is None:
        raise CpconfError("wrong_passphrase", WRONG_OR_BROKEN)
    if not isinstance(passphrase, str) or not passphrase:
        raise CpconfError("passphrase_required", "このファイルは暗号化されています。パスフレーズが要ります")
    if len(passphrase) > MAX_PASSPHRASE_CHARS or not _utf8_ok(passphrase):  # UTF-8 にできない合言葉は、書き出しで使えないので必ず違う
        raise CpconfError("wrong_passphrase", WRONG_OR_BROKEN)
    header_json = {key: value for key, value in document.items() if key != "data"}
    key = _derive(passphrase, salt, params)
    try:
        plain = AESGCM(key).decrypt(nonce, sealed, _aad(header_json))
    except InvalidTag:
        raise CpconfError("wrong_passphrase", WRONG_OR_BROKEN) from None
    finally:
        del key
    try:
        content = json.loads(plain.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        raise CpconfError("invalid_file", "暗号は解けましたが、中身を JSON として読めません") from None
    if not isinstance(content, dict):
        raise CpconfError("invalid_file", "中身は表（JSON のオブジェクト）にしてください")
    return header, content
