"""設定の書き出し（REQ-32。ADR-0028 決定3・4）。画面と CLI が同じこの処理を使う。

今の手元の設定から、選んだ種類だけを ``.cpconf`` に書く。既定は「パスワード以外は全部」で、暗号化は既定で有効（合言葉は呼び出し側が2回打たせて確かめる。
合言葉を引数・環境変数・パイプで受ける口は、CLI には無い）。

- パスワードを選んだときは保管庫から読む。保管庫が使えなければ、パスワードを抜かずに止める（黙って抜かない）。保管庫に無い秘密は「無し」として入れ、件数を知らせる
- 書き方は今の設定ファイルと同じ（同じフォルダの一時ファイルに書いて fsync し、置き換える）。拡張子が .cpconf でなければ足す。同じ名前のファイルがあれば、
  呼び出し側が先に聞く（``target_exists``）。聞かずに上書きする（``overwrite``）かは呼び出し側が決める
- 監査ログに ``config_exported``（ファイルの名前・入れた種類・暗号化したか）を、置き換える直前に書く。書けなければファイルは作らない。
  中身・合言葉は残さない
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path

from commandpilot import __version__
from commandpilot.safety.audit import AuditError, AuditLog
from commandpilot.safety.transfer.common import TransferError, TransferPaths, current_bundle, with_extension, write_new_file
from commandpilot.settings.credentials.store import SecretStore
from commandpilot.settings.transfer import bundle as bundles
from commandpilot.settings.transfer import cpconf

FORGET_WARNING = "パスフレーズを忘れると、このファイルは開けません（CommandPilot にも、開き直す方法はありません）。"
PLAIN_WARNING = "暗号化しないと、中身がそのまま読めます（機器の名前・IP アドレスなど）。ファイルの扱いに気をつけてください。"
PASSWORD_ADVICE = ("パスワードを含めたファイルは、ほかの人へ渡さないでください。複数の人で同じファイルを使うときは、パスワードを含めずにエクスポートし、"
                   "インポートしたあと各自が認証情報の画面で入力する方法がおすすめです。")


@dataclass(frozen=True)
class ExportResult:
    path: Path
    contents: tuple[str, ...]
    encrypted: bool
    missing_secrets: int  # パスワードを選んだのに、保管庫に無くて「無し」として入れた秘密の数
    size: int


def target_exists(target: Path) -> bool:
    """書き出す先（拡張子を足した名前）に、もうファイルがあるか。"""
    return with_extension(target).exists()


def export_config(paths: TransferPaths, target: Path, kinds: Iterable[str], passphrase: str | None, *, audit: AuditLog,
                  store: SecretStore | None = None, overwrite: bool = False, now: datetime | None = None,
                  kdf: cpconf.KdfParams | None = None) -> ExportResult:
    """設定を書き出す。``passphrase`` が None なら暗号化しない（呼び出し側が警告を出し、確かめてから呼ぶ）。

    誤りは ``TransferError``：invalid_input（種類の選び方・合言葉）・exists（同じ名前のファイルがあり、``overwrite`` が偽）・config_error・
    keyring_unavailable・audit_error・write_error。何も書かずに止まる。
    """
    target = with_extension(Path(target))
    try:
        ordered = bundles.normalize_kinds(kinds)
    except bundles.BundleError as exc:
        raise TransferError("invalid_input", exc.message) from None
    if passphrase is not None:
        try:
            cpconf.check_new_passphrase(passphrase)
        except cpconf.CpconfError as exc:
            raise TransferError("invalid_input", exc.message) from None
    if target.exists() and not overwrite:
        raise TransferError("exists", f"{target.name} は、もうあります。上書きするか、別の名前にしてください")
    if target.is_dir():
        raise TransferError("write_error", f"{target.name} はフォルダです。ファイルの名前を指定してください")
    bundle, missing = current_bundle(paths, ordered, store)
    if bundle.devices is not None:  # REQ-63：常に承認・AI のシェルの設定は、書き出しには載せない（取り込みで広がる口を作らない）
        bundle = replace(bundle, devices=bundles.without_folder_ai_shell(bundle.devices))
    try:
        data = cpconf.encode(bundles.build_content(bundle), passphrase, app_version=__version__, now=now, kdf=kdf)
    except (cpconf.CpconfError, bundles.BundleError) as exc:
        raise TransferError("invalid_input", exc.message) from None

    def record() -> None:
        try:
            audit.record("config_exported", file=target.name, contents=list(ordered), encrypted=passphrase is not None)
        except AuditError as exc:
            raise TransferError("audit_error", f"監査ログに書けないので、エクスポートしていません（{exc}）") from None

    try:
        write_new_file(target, data, before_replace=record)
    except TransferError:
        raise
    return ExportResult(target, ordered, passphrase is not None, missing, len(data))
