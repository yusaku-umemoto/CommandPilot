"""更新を止めた理由の型（ADR-0043 決定3・REQ-90）。

DriftPilot の src/driftpilot/update/errors.py から写した（コミット 29bd154）。直した点は vendor.toml の driftpilot-self-update に書いてある。

message は、この中の決まった文だけ（URL・パス・例外の本文は入れない。書き込めない場所の文の {場所} だけは例外）。
画面は message をそのまま結果の行に出す。

「やめる」で止めたときは UpdateCancelled（UpdateError の子にしない。誤りの文を出さないため）。
"""

from commandpilot.update.check import REASON_FAILED

# 誤りの文（画面にそのまま出す決まった文。画面の言葉の決まり（tests/gui/test_static_req64.py）に合わせてある）
SIGNATURE_FAILED = "配布物の署名を確認できませんでした。入れ替えません"
INTEGRITY_FAILED = "ダウンロードした物が壊れているか、違う物です。入れ替えません"
NO_ASSET = "この OS 用の配布物がありません"
NO_ASSET_MAC = "この Mac 用の配布物がありません"
WRONG_LOCATION = "CommandPilot を「アプリケーション」フォルダへ移してから更新してください"
CONTENT_FAILED = "配布物の中身を読めませんでした。入れ替えません"
NOT_STARTED = "更新を始められませんでした"


def not_writable_text(place: str) -> str:
    """入れ替える場所に書き込めないときの文。"""
    return f"この場所の CommandPilot は入れ替えられません（{place} に書き込めません）。Releases のページから入れ直してください"


def not_newer_text(version: str) -> str:
    """新しい版が今の版より新しくないときの文。"""
    return f"{version} より新しい版ではないので、更新しません"


# plan.json を断る理由と、入れ替えの記録の文（apply.py・prepare.py・download.py が使う）。{…} は使う側が埋める
TEXTS = {
    "plan_name": "名前",
    "plan_unreadable": "読めない",
    "plan_too_large": "大きすぎる",
    "plan_not_json": "JSON でない",
    "plan_missing_field": "欄が無い",
    "plan_type": "型",
    "plan_kind": "入れ方",
    "plan_version": "版",
    "plan_version_form": "版の形",
    "plan_location": "場所",
    "plan_location_file": "plan.json の場所",
    "plan_staging_name": "準備のフォルダーの名前",
    "plan_staging_location": "準備のフォルダーの場所",
    "no_new_content": "新しい中身がありません",
    "ditto_failed": "ditto が {code} で終わりました",
    "redirect_not_https": "https でない転送先には進みません",
}


class UpdateError(Exception):
    """更新を止めた理由。message は画面に出す決まった文。"""

    default_message = CONTENT_FAILED

    def __init__(self, message: str | None = None) -> None:
        self.message = self.default_message if message is None else message
        super().__init__(self.message)


class SignatureError(UpdateError):
    """署名が合わない・署名のファイルが読めない。"""

    default_message = SIGNATURE_FAILED


class IntegrityError(UpdateError):
    """一覧に無い・大きさや SHA-256 が違う・一覧の形が違う・決まった URL でない。"""

    default_message = INTEGRITY_FAILED


class NoAssetError(UpdateError):
    """その OS に合う配る物が Release に無い（arm64 でない Mac は Mac 用の文）。"""

    default_message = NO_ASSET


class NotWritableError(UpdateError):
    """入れ替える場所に書き込めない（文は not_writable_text(場所) を渡す）。"""


class WrongLocationError(UpdateError):
    """Mac で dmg から直接動かしている・App Translocation の場所。"""

    default_message = WRONG_LOCATION


class ContentError(UpdateError):
    """zip・dmg が読めない、中身の形が違う。思いがけない誤りもこれにする。"""

    default_message = CONTENT_FAILED


class DownloadError(UpdateError):
    """取ってこられない（文は新しい版の確認の理由の文と同じ）。"""

    default_message = REASON_FAILED


class NotNewerError(UpdateError):
    """新しい版が今の版より新しくない（文は not_newer_text(今の版) を渡す）。"""


class UpdateCancelled(Exception):
    """「やめる」で止めた。誤りの文は出さない。"""
