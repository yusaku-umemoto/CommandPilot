"""LLM の API キーを OS の資格情報保管から読む・入れる・消す（ADR-0005 決定5。書く口は REQ-57）。

名前は service ``CommandPilot/LLM/<プロファイルの ID>/APIKey``、username ``api_key``。
キーの入口はこの保管庫の1つだけ（環境変数・llm-profiles.json の env_suffix・config.toml の平文からは読まない）。

keyring は使うときに読み込む。入っていない・保管庫が使えない・読めないときは「保管庫が使えない」として返す。
空のキーは「無い」として扱う。返す値にもエラーにも、キーの値以外の秘密は入れない。

書く口（``save_api_key``・``delete_api_key``）と、画面に出す状態（``key_display``）：
- キーの確かめは DriftPilot の key_store.py と同じ：前後の空白を落とす・8〜2560 文字・途中に空白を含まない
- **キーの値は画面へ返さない。** 返すのは「保存済み …末尾4文字」（12 文字未満は末尾も出さない）か「未設定」だけ。
  キーは引数の中だけで扱い、モジュールにも属性にも持たない。誤りの文・知らせの文にも値は入れない（例外は型名だけを使う）
- 例外の本文は使わない（本文に値が入りうるため）

表示のためだけに鍵を読まない（REQ-69）：
- 保存・削除のときに、秘密でない控え（settings/secret_index.py）を書く（API キーは末尾4文字つき）。``key_display`` は控えだけから作る
- 控えが無い（この版より前に保存した鍵など）ときは「保存済みか分からない」（unknown）。勝手に読みに行かず、使うとき
  （``read_api_key`` に ``index=`` を渡す）か人が「確認」を押したとき（``check_api_key``）だけ、その1つを読んで控えを直す
"""

from __future__ import annotations

import importlib
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from commandpilot.settings.llm_profiles import is_profile_id
from commandpilot.settings.secret_index import SecretIndex

SERVICE_TEMPLATE = "CommandPilot/LLM/{profile_id}/APIKey"
USERNAME = "api_key"
MIN_KEY_LENGTH = 8
MAX_KEY_LENGTH = 2560
TAIL_MIN_LENGTH = 12  # これより短いキーは末尾も出さない
TAIL_LENGTH = 4

KEYSTORE_NAME_WINDOWS = "Windows 資格情報マネージャー"
KEYSTORE_NAME_MAC = "Mac キーチェーン"
KEYSTORE_NAME_OTHER = "OS の認証情報ストア"

KEY_SAVED_LABEL = "保存済み"
KEY_NOT_SET_LABEL = "未設定"
KEY_UNAVAILABLE_LABEL = "OS の認証情報ストアが使えません"
KEY_UNKNOWN_LABEL = "保存済みか不明（使用時に確認します）"

FOUND = "found"
MISSING = "missing"
UNAVAILABLE = "unavailable"


def service_name(profile_id: str) -> str:
    return SERVICE_TEMPLATE.format(profile_id=profile_id)


@dataclass(frozen=True)
class KeyResult:
    """キーを読んだ結果。``status`` は found（``key`` あり）・missing・unavailable。"""

    status: str
    key: str | None = field(default=None, repr=False)  # repr に出さない

    @property
    def found(self) -> bool:
        return self.status == FOUND


def _load_keyring() -> Any:
    return importlib.import_module("keyring")


def read_api_key(
    profile_id: str, *, loader: Callable[[], Any] | None = None, index: SecretIndex | None = None
) -> KeyResult:
    """プロファイルのキーを保管庫から読む（使うとき。その1つだけ）。``loader`` は keyring の代わりのモジュールを返す関数（テスト用）。
    ``index`` を渡すと、読んだ結果（見つかれば末尾4文字つきで保存済み・無ければ未設定）で控えを直す（状態が変わったときだけ書く）。
    保管庫が使えなかったときは控えに触れない。"""
    try:
        module = (loader or _load_keyring)()
        value = module.get_password(service_name(profile_id), USERNAME)
    except Exception:  # noqa: BLE001 - keyring が無い・保管庫が使えない・ロックされている、など。文面は持ち出さない
        return KeyResult(UNAVAILABLE)
    if not isinstance(value, str) or not value.strip():
        if index is not None:
            index.sync(service_name(profile_id), USERNAME, saved=False)
        return KeyResult(MISSING)
    if index is not None:
        index.sync(service_name(profile_id), USERNAME, saved=True, tail=tail_of(value.strip()))
    return KeyResult(FOUND, value)


# --- 入れる・消す・画面に出す状態（REQ-57） ---


@dataclass(frozen=True)
class StoreResult:
    """入れる・消すの結果。message は利用者に見せる文（キーの値は入れない）。"""

    ok: bool
    message: str


@dataclass(frozen=True)
class KeyDisplay:
    """画面に出すキーの状態。キーの値は持たない。tail はキーの末尾4文字（12 文字未満のキーは None）。

    status は ``saved``（保存済み）・``missing``（未設定）・``unknown``（控えが無く、保存済みか分からない。REQ-69）・
    ``unavailable``（保管庫が使えない）。
    """

    status: str
    text: str
    tail: str | None = None

    @property
    def saved(self) -> bool:
        return self.status == "saved"

    @property
    def unknown(self) -> bool:
        return self.status == "unknown"


def store_name(platform: str | None = None) -> str:
    """画面に出す保管庫の名前。"""
    platform = sys.platform if platform is None else platform
    if platform.startswith("win"):
        return KEYSTORE_NAME_WINDOWS
    if platform == "darwin":
        return KEYSTORE_NAME_MAC
    return KEYSTORE_NAME_OTHER


def store_note(profile_id: str, platform: str | None = None) -> str:
    """保存先の1行（キーの欄の下に出す。DriftPilot の「環境変数の名前」「読み元」の3行の代わり）。"""
    return f"保存先：{store_name(platform)}・名前 {service_name(profile_id)}。保存・削除のあと、入力欄は空になります"


def validate_key(text: str) -> str | None:
    """保存できる形か（前後の空白を落とした後で 8〜2560 文字・途中に空白なし）。合わなければ理由の文（値は入れない）。"""
    value = text.strip() if isinstance(text, str) else ""
    if not value:
        return "API キーを入れてください。保存していません"
    if any(ch.isspace() for ch in value):
        return "API キーに空白や改行を含めないでください。保存していません"
    if not MIN_KEY_LENGTH <= len(value) <= MAX_KEY_LENGTH:
        return f"API キーは {MIN_KEY_LENGTH}〜{MAX_KEY_LENGTH} 文字にしてください（入れたものは {len(value)} 文字です）。保存していません"
    return None


def tail_of(key: str) -> str | None:
    """見せてよい末尾4文字。12 文字より短いキーは None（末尾も出さない）。"""
    return key[-TAIL_LENGTH:] if len(key) >= TAIL_MIN_LENGTH else None


def _vault(loader: Callable[[], Any] | None) -> tuple[Any, str | None]:
    """使う保管庫（keyring か、テスト用の代わり）と、使えない理由。fail・null の backend は使えないとみなす。"""
    try:
        module = (loader or _load_keyring)()
    except Exception:  # noqa: BLE001 - 入っていない・読み込めない
        return None, "keyring が入っていないか、読み込めません"
    if loader is None:
        try:
            backend = module.get_keyring()
            from keyring.backends import fail, null

            if isinstance(backend, (fail.Keyring, null.Keyring)):
                return None, "この環境では OS の認証情報ストアを使えません"
        except Exception as exc:  # noqa: BLE001 - backend の初期化の失敗も「使えない」にする
            return None, f"OS の認証情報ストアを読めませんでした（{type(exc).__name__}）"
    return module, None


_ACTION = {"read": "読め", "save": "保存でき", "delete": "削除でき"}


def _failed(action: str, error_type: str) -> str:
    return f"OS の認証情報ストアを{_ACTION[action]}ませんでした（{error_type}）"


def _saved_display(tail: str | None) -> KeyDisplay:
    text = KEY_SAVED_LABEL if tail is None else f"{KEY_SAVED_LABEL} …{tail}"
    return KeyDisplay("saved", text, tail)


def key_display(
    profile_id: str, *, index: SecretIndex | None, loader: Callable[[], Any] | None = None
) -> KeyDisplay:
    """画面に出す状態を返す。**キーは読まない**（控えだけから作る。REQ-69）。キーの値は返さない
    （「保存済み …末尾4文字」「未設定」「保存済みか分からない」「保管庫が使えません」だけ）。

    保管庫が使えない（keyring が入っていない・fail・null の backend）ときは「使えません」。控えが無い・``index`` が無いときは「分からない」。
    """
    _module, problem = _vault(loader)
    if problem is not None:
        return KeyDisplay("unavailable", KEY_UNAVAILABLE_LABEL)
    entry = index.lookup(service_name(profile_id), USERNAME) if index is not None else None
    if entry is None:
        return KeyDisplay("unknown", KEY_UNKNOWN_LABEL)
    if not entry.saved:
        return KeyDisplay("missing", KEY_NOT_SET_LABEL)
    return _saved_display(entry.tail)


def check_api_key(
    profile_id: str, *, index: SecretIndex | None, loader: Callable[[], Any] | None = None
) -> KeyDisplay:
    """「確認」：その1つのキーだけを読み、控えを直して、表示を返す（キーの値は返さない）。"""
    found = read_api_key(profile_id, loader=loader, index=index)
    if found.status == UNAVAILABLE:
        return KeyDisplay("unavailable", KEY_UNAVAILABLE_LABEL)
    if found.key is None:
        return KeyDisplay("missing", KEY_NOT_SET_LABEL)
    return _saved_display(tail_of(found.key.strip()))


def replace_confirm_text(name: str, display: KeyDisplay) -> str | None:
    """「保管庫に保存」の前の確かめの文（もうキーがあるとき）。無い・使えないときは None（保存のときに理由を知らせる）。
    保存済みか分からないときは、「保存されている場合は置き換えます」と確かめる（キーは読まない）。"""
    if display.unknown:
        return f"「{name}」のキーが保存されている場合は置き換えます。保存しますか？"
    if not display.saved:
        return None
    if display.tail is None:
        return f"「{name}」のキーを置き換えますか？"
    return f"「{name}」のキー（末尾 {display.tail}）を置き換えますか？"


def save_api_key(
    profile_id: str,
    text: str,
    *,
    loader: Callable[[], Any] | None = None,
    platform: str | None = None,
    index: SecretIndex | None = None,
) -> StoreResult:
    """保管庫に入れる（前後の空白は落とす）。形が合わない・使えないときは入れずに理由を返す。キーは返さない・持たない。
    入れられたら、控えに「保存済み」を末尾4文字つきで書く（12 文字未満のキーは末尾なし）。"""
    if not is_profile_id(profile_id):
        return StoreResult(False, "プロファイルの id の形が違います。保存していません")
    reason = validate_key(text)
    if reason is not None:
        return StoreResult(False, reason)
    module, problem = _vault(loader)
    if problem is not None:
        return StoreResult(False, problem)
    try:
        module.set_password(service_name(profile_id), USERNAME, text.strip())
    except Exception as exc:  # noqa: BLE001 - 例外の本文は使わない
        return StoreResult(False, _failed("save", type(exc).__name__))
    if index is not None:
        index.record_saved(service_name(profile_id), USERNAME, tail=tail_of(text.strip()))
    return StoreResult(True, f"{store_name(platform)}に保存しました")


def delete_api_key(
    profile_id: str,
    *,
    loader: Callable[[], Any] | None = None,
    platform: str | None = None,
    index: SecretIndex | None = None,
) -> StoreResult:
    """保管庫から消す。消す前には読まない（REQ-69）。消せたら、控えに「未設定」を書く。

    消すときに例外が出たときだけ、1回読んで決める：無ければ「保存されていません」（落ちない）、残っていれば失敗。"""
    if not is_profile_id(profile_id):
        return StoreResult(False, "プロファイルの id の形が違います。削除していません")
    module, problem = _vault(loader)
    if problem is not None:
        return StoreResult(False, problem)
    service = service_name(profile_id)
    try:
        module.delete_password(service, USERNAME)
    except Exception as exc:  # noqa: BLE001 - Mac の keyring は削除の失敗も例外にする。1回だけ読んで決める
        error = type(exc).__name__
        try:
            remaining = module.get_password(service, USERNAME)
        except Exception as read_exc:  # noqa: BLE001 - 例外の本文は使わない
            return StoreResult(False, _failed("delete", type(read_exc).__name__))
        if remaining is not None:
            return StoreResult(False, _failed("delete", error))
        if index is not None:
            index.record_missing(service, USERNAME)
        return StoreResult(True, "保存されていません")  # もともと無かった（または別の手で消えていた）
    if index is not None:
        index.record_missing(service, USERNAME)
    return StoreResult(True, f"{store_name(platform)}から削除しました")
