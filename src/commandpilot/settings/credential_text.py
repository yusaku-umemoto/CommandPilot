"""認証情報の例外の文を、画面に出す言葉に直す（REQ-64）。

``credentials/errors.py`` は ConvoyPilot の写しで、写し元とバイト単位で同じに保つ決まり（vendor.toml・ADR-0003）。写しの文は直さず、画面や取り込みの失敗の文に
出す側で、この関数を通して言葉を直す。該当する言い回しだけを直し、ほかはそのまま返す。
"""

from __future__ import annotations

from typing import Final

CREDENTIAL_PHRASES: Final = (
    ("資格情報の参照名が索引にない", "認証情報の参照名が索引にありません"),
    ("資格情報を使えない（", "認証情報を使用できません（"),
    ("OS の資格情報の保管を読み書きできない", "OS の認証情報ストアを読み書きできません"),
    ("資格情報の保存・削除は GUI と CLI からだけ行える", "認証情報の保存・削除は GUI と CLI からのみ行えます"),
)


def credential_text(message: str) -> str:
    for old, new in CREDENTIAL_PHRASES:
        message = message.replace(old, new)
    return message


# 秘密の状態（REQ-69。settings/credentials/book.py の secret_states と check が返す saved・missing・unknown）を画面と CLI に出す言葉
SECRET_STATE_LABELS: Final = {"saved": "保存済み", "missing": "未設定", "unknown": "不明"}
SECRET_UNKNOWN_NOTE: Final = (
    "不明：この版より前に保存した物などで、保存済みか不明です。使用時に確認します。"
    "今確認するときは commandpilot-cli credentials check <名前>（画面では「確認」ボタン）")
SECRET_KIND_LABELS: Final = {"login": "ログインのパスワード", "ssh_key_passphrase": "秘密鍵のパスフレーズ", "enable": "enable パスワード"}


def secret_state_label(state: str) -> str:
    return SECRET_STATE_LABELS.get(state, SECRET_STATE_LABELS["unknown"])
