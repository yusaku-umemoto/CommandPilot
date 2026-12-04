"""``commandpilot-cli config``：設定を暗号化したファイルへ書き出す・取り込む（REQ-32。ADR-0028 決定3・4。ADR-0006 決定4 の注記）。

- ``export <ファイル>``：書き出すものは既定で「パスワード以外は全部」（``--with-passwords`` でパスワードも、``--exclude 種類`` で外す）。暗号化は既定で有効で、
  ``--no-encrypt`` のときだけ暗号化しない（「中身がそのまま読めます」と出し、y を打ったときだけ書く）。**いつも TTY が要る**（標準入力と標準出力の両方が端末のとき）。
  TTY でなければ、何も書かずに終了コード 2。お客さんの情報をファイルに書くので、AI のデバッグから書き出せないようにする。
  **パスフレーズは端末で伏せて2回聞く**。引数・環境変数・パイプでは受けない。同じ名前のファイルがあれば、y で上書きを確かめる
- ``import <ファイル> [--dry-run]``：暗号化されていればパスフレーズを端末で聞く（TTY でなければ終了コード 2）。``--dry-run`` は見るだけで何も書かない
  （暗号化していないファイルなら TTY も要らない）。取り込むときは**いつも TTY が要る**。TTY でなければ、何も変えずに終了コード 2。
  足される・変わるものを出し、保護された設定（フォルダの許可・必ず承認・ホスト鍵の自動許可・機器のフォルダ・聞く形）の前後と警告・足すホスト鍵の
  一覧を、画面の確認の窓と同じ中身で端末に出す。**人が yes と打ったときだけ**取り込む（確かめた印は、引数・環境変数・ファイルからは渡せない）。
  監査ログの入口は cli
- ``mode [persistent|file|memory] [ファイル] [--with-passwords] [--exclude 種類]... [--no-encrypt]``（REQ-33）：設定の覚え方を見る・変える。
  引数なしは、今のモードと前回のファイルの場所を出すだけ（読むだけ。TTY は要らない）。変えるのは**いつも TTY が要る**（TTY でなければ、何も変えずに終了コード 2）。
  画面と同じ計画を端末に出し、同じことを聞く。①から：「先に config export で書き出すことを勧めます」と出し、手元を消すかを聞く（delete・keep・空ならやめる）。
  ②へ：場所（引数が無ければ聞く）・入れるもの・暗号化・パスフレーズ（伏せて2回）を選び、今の手元の設定で最初のファイルを書く。
  ②から①：前回のファイルをパスフレーズで読み、取り込みと同じ確認（yes）を通して手元へ戻す。③から①：中身が無いので、``[storage]`` だけを変える。
  ②③の間（この CLI の中に中身が無い）：``[storage]`` だけを変える（次に画面を開いたときから効く）
- 取り込みの中核（safety/transfer/importing.py）と保管庫は、このサブコマンドを使うときに読み込む

終了コード：0 完了／1 保管庫やファイルを読み書きできなかった・途中で失敗した／2 受け付けなかった（TTY でない・パスフレーズの誤り・壊れたファイル・取りやめ・
ファイルが途中で変わった など）。出力・誤りの文に、秘密・パスフレーズは入れない。
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TextIO

from commandpilot.cli import render_config
from commandpilot.cli.credentials_cmd import _Typing, default_secret_prompt
from commandpilot.cli.exit_codes import ExitCode
from commandpilot.cli.render_audit import safe
from commandpilot.settings.transfer import bundle as bundles

NEED_TTY_EXPORT = "設定の書き出しは、人が端末で打つときだけできます（標準入力と標準出力の両方が端末のときだけ。パスフレーズを端末で伏せて聞くため）"
NEED_TTY_IMPORT = "設定の取り込みは、人が端末で打つときだけできます（標準入力と標準出力の両方が端末のときだけ）。中身を見るだけなら --dry-run"
NEED_TTY_PASSPHRASE = "このファイルは暗号化されています。パスフレーズは端末でだけ聞きます（標準入力と標準出力の両方が端末のときだけ）"
EXCLUDABLE = (bundles.KIND_DEVICES, bundles.KIND_CREDENTIALS, bundles.KIND_HOST_KEYS, bundles.KIND_COMMANDS)

# 理由の種類 → 終了コード（ここに無いものは 2：受け付けなかった）
_ANOMALY_CODES = frozenset({"config_error", "keyring_unavailable", "audit_error", "write_error", "backup_failed"})

NEED_TTY_MODE = "保存モードを変えるのは、人が端末で打つときだけです（標準入力と標準出力の両方が端末のときだけ。パスフレーズを端末で伏せて聞くため）"

SecretPrompt = Callable[[str], str]


def _exit_of(code: str) -> int:
    return int(ExitCode.ANOMALY if code in _ANOMALY_CODES else ExitCode.REJECTED)


def run(args, locations, out: TextIO, err: TextIO, *, stdin: TextIO, stdin_is_tty: bool, stdout_is_tty: bool,  # noqa: ANN001
        secret_prompt: SecretPrompt = default_secret_prompt, store=None, in_memory: bool = False) -> int:  # noqa: ANN001
    """``config`` のサブコマンドを動かして終了コードを返す。``store`` と ``in_memory`` は、モード②③（REQ-33）のとき、cli/storage_guard.py が渡す
    メモリの保管庫と「手元に置かない」の印（①は渡さない）。"""
    from commandpilot.safety.transfer.common import TransferPaths

    paths = TransferPaths.from_locations(locations)
    tty = stdin_is_tty and stdout_is_tty
    session = _Typing(stdin, err, secret_prompt)
    if args.config_command == "mode":
        return _mode(args, paths, out, err, session, tty)
    if args.config_command == "export":
        return _export(args, paths, out, err, session, tty, store, in_memory)
    return _import(args, paths, out, err, session, tty, in_memory)


# ---- 書き出し ----
def _kinds(args) -> tuple[str, ...] | None:  # noqa: ANN001
    kinds = list(bundles.DEFAULT_KINDS)
    if args.with_passwords:
        kinds.append(bundles.KIND_PASSWORDS)
    kinds = [kind for kind in kinds if kind not in (args.exclude or [])]
    try:
        return bundles.normalize_kinds(kinds)
    except bundles.BundleError:
        return None


def _export(args, paths, out: TextIO, err: TextIO, session: _Typing, tty: bool, secret_store=None,  # noqa: ANN001
            in_memory: bool = False) -> int:
    if not tty:  # 何も書かない（保管庫にも触れない）
        print(NEED_TTY_EXPORT, file=err)
        return int(ExitCode.REJECTED)
    if in_memory and _nothing_to_export(paths, secret_store):
        print("書き出す設定がありません（このモードの今の設定は空です）", file=err)
        return int(ExitCode.REJECTED)
    kinds = _kinds(args)
    if kinds is None:
        print("書き出すものがありません。パスワードは、資格情報を入れるときだけ入れられます（--with-passwords と --exclude credentials は一緒にできません）",
              file=err)
        return int(ExitCode.REJECTED)
    from commandpilot.safety.audit import AuditLog
    from commandpilot.safety.transfer import exporting
    from commandpilot.safety.transfer.common import TransferError, with_extension
    from commandpilot.settings.storage.indexed_secrets import indexed_store

    target = Path(args.file).absolute()  # 結果の文に、書いた場所をフルパスで出す
    try:
        if exporting.target_exists(target):
            answer = session.line(f"{safe(str(with_extension(target)))} は、もうあります。上書きしますか？ y を打つと上書きします：")
            if answer.strip().lower() != "y":
                print("上書きしませんでした。何も書いていません", file=err)
                return int(ExitCode.REJECTED)
        passphrase: str | None = None
        if args.no_encrypt:
            print(exporting.PLAIN_WARNING, file=err)
            if bundles.KIND_PASSWORDS in kinds:
                print("パスワードもそのまま読める形で入ります。", file=err)
            answer = session.line("暗号化せずに書き出しますか？ y を打つと書き出します：")
            if answer.strip().lower() != "y":
                print("書き出しませんでした。何も書いていません", file=err)
                return int(ExitCode.REJECTED)
        else:
            print(exporting.FORGET_WARNING, file=err)
            if bundles.KIND_PASSWORDS in kinds:
                print(exporting.PASSWORD_ADVICE, file=err)
            passphrase = session.secret_twice("パスフレーズ（8文字以上。入力は見えません）：")
            if passphrase is None:
                print("2回の入力が違います。何も書いていません", file=err)
                return int(ExitCode.REJECTED)
            if passphrase == "":
                print("パスフレーズが空です。何も書いていません（暗号化しないときは --no-encrypt）", file=err)
                return int(ExitCode.REJECTED)
    except EOFError:
        print("入力が途中で終わりました。何も書いていません", file=err)
        return int(ExitCode.REJECTED)
    try:
        result = exporting.export_config(
            paths, target, kinds, passphrase, audit=AuditLog(paths.audit_file, entrance="cli"),
            store=secret_store if secret_store is not None else indexed_store(paths.credentials_file), overwrite=True)
    except TransferError as exc:
        print(safe(exc.message), file=err)
        return _exit_of(exc.code)
    finally:
        del passphrase
    print(render_config.render_export_json(result) if args.json else render_config.render_export(result), file=out)
    if result.missing_secrets:
        print(f"保管庫に無かったパスワード・特権のパスワードが {result.missing_secrets} 件あります（「無し」として入れました）", file=err)
    return int(ExitCode.OK)


# ---- 取り込み ----
def _import(args, paths, out: TextIO, err: TextIO, session: _Typing, tty: bool, in_memory: bool = False) -> int:  # noqa: ANN001
    if not args.dry_run and not tty:  # 何も変えない（ファイルも読まない）
        print(NEED_TTY_IMPORT, file=err)
        return int(ExitCode.REJECTED)
    code, _applied = _import_file(Path(args.file), args.json, args.dry_run, paths, out, err, session, tty)
    return code


def _import_file(file: Path, as_json: bool, dry_run: bool, paths, out: TextIO, err: TextIO,  # noqa: ANN001
                 session: _Typing, tty: bool) -> tuple[int, bool]:
    """ファイルを読み、中身を見せ、人が yes と打ったときだけ取り込む。（終了コード, 取り込んだか）を返す。
    ``config import`` と、``config mode`` の②から①へ戻す取り込みが同じこの処理を通る（確かめた印を作る所は、この中の1か所だけ）。"""
    from commandpilot.safety.audit import AuditLog
    from commandpilot.safety.transfer import importing
    from commandpilot.safety.transfer.common import TransferError
    from commandpilot.settings.storage.indexed_secrets import indexed_store

    args = _ImportArgs(as_json, dry_run)
    try:
        header = importing.inspect_file(file)
        passphrase: str | None = None
        if header.encrypted:
            if not tty:
                print(NEED_TTY_PASSPHRASE, file=err)
                return int(ExitCode.REJECTED), False
            passphrase = session.secret("パスフレーズ（入力は見えません）：")
        try:
            prepared = importing.prepare_import(paths, file, passphrase)
        finally:
            del passphrase
    except TransferError as exc:
        print(safe(exc.message), file=err)
        return _exit_of(exc.code), False
    except EOFError:
        print("入力が途中で終わりました。何も変えていません", file=err)
        return int(ExitCode.REJECTED), False
    preview = prepared.preview
    if args.dry_run:
        print(render_config.render_import_json(preview, None) if args.json else render_config.render_preview(preview), file=out)
        return int(ExitCode.OK), False
    print(render_config.render_preview(preview), file=err if args.json else out)
    confirm = render_config.render_confirm(preview)
    if confirm:
        print("", file=err)
        print(confirm, file=err)
    print("", file=err)
    print("取り込むと、手元の設定は、ファイルの中身で置き換わります（今の設定の控えを、設定のフォルダの backup に残します）。", file=err)
    try:
        answer = session.line("取り込みますか？ yes と打つと取り込みます：")
    except EOFError:
        answer = ""
    if answer.strip() != "yes":
        print("取り込みませんでした。何も変えていません", file=err)
        return int(ExitCode.REJECTED), False
    try:
        outcome = importing.apply_import(paths, prepared, audit=AuditLog(paths.audit_file, entrance="cli"), store=indexed_store(paths.credentials_file),
                                         confirmed=True)
    except TransferError as exc:
        print(safe(exc.message), file=err)
        return _exit_of(exc.code), False
    if args.json:
        print(render_config.render_import_json(preview, outcome), file=out)
    else:
        print(render_config.render_outcome(outcome), file=out)
    return int(ExitCode.OK), True


@dataclass(frozen=True)
class _ImportArgs:
    json: bool
    dry_run: bool


# ---- 書き出す設定があるか（モード②③。REQ-33） ----
def _nothing_to_export(paths, secret_store) -> bool:  # noqa: ANN001
    """②③で、今の設定（読み方はメモリの置き場所）が空か。空の中身は書き出さない。"""
    from commandpilot.safety.storage.session import bundle_is_empty
    from commandpilot.safety.transfer.common import TransferError, current_bundle

    try:
        bundle, _ = current_bundle(paths, bundles.DEFAULT_KINDS, None)
    except TransferError:
        return False
    return bundle_is_empty(bundle)


# ---- 保存モード（REQ-33） ----
def _mode(args, paths, out: TextIO, err: TextIO, session: _Typing, tty: bool) -> int:  # noqa: ANN001
    from commandpilot.settings.config import ConfigError, load_config

    try:
        config = load_config(paths.config_file)
    except ConfigError as exc:
        print(f"設定ファイルを読めないので、保存モードが分かりません：{safe(str(exc))}", file=err)
        return int(ExitCode.REJECTED)
    storage = config.storage
    if args.mode is None:  # 読むだけ
        print(render_config.render_storage_json(storage) if args.json else render_config.render_storage(storage), file=out)
        return int(ExitCode.OK)
    if not tty:  # 何も変えない
        print(NEED_TTY_MODE, file=err)
        return int(ExitCode.REJECTED)
    from commandpilot.safety.audit import AuditLog
    from commandpilot.safety.storage import session as storage_session
    from commandpilot.safety.storage import switch
    from commandpilot.settings.config import STORAGE_FILE, STORAGE_MEMORY, STORAGE_PERSISTENT
    from commandpilot.settings.storage.memory_secrets import SwitchableSecretStore
    from commandpilot.settings.secret_index import SecretIndex
    from commandpilot.settings.storage.indexed_secrets import indexed_store

    audit = AuditLog(paths.audit_file, entrance="cli")
    holder = storage_session.StorageSession(paths, audit, SwitchableSecretStore(index=SecretIndex.beside(paths.credentials_file)), mode=storage.mode, last_file=storage.last_file,
                                            write_back=False)
    try:
        plan = switch.plan_switch(holder, args.mode, store=indexed_store(paths.credentials_file))
    except switch.SwitchError as exc:
        print(safe(exc.message), file=err)
        return _exit_of(exc.code)
    print(render_config.render_switch_plan(plan), file=err)
    try:
        if plan.restores:
            return _mode_restore(args, paths, plan, holder, out, err, session, tty)
        if plan.before == STORAGE_PERSISTENT:
            return _mode_from_persistent(args, paths, plan, holder, out, err, session)
        if plan.after == STORAGE_MEMORY:  # ②から③：この CLI の中に中身は無い。[storage] だけを変える
            answer = session.line("前回のファイルは使わなくなります。切り替えますか？ y を打つと切り替えます：")
            if answer.strip().lower() != "y":
                print("切り替えませんでした。何も変えていません", file=err)
                return int(ExitCode.REJECTED)
            result = switch.set_mode_only(paths, audit, plan.before, plan.after)
        else:  # ③から②：場所だけを決める（この CLI の中に中身は無いので、ファイルは書かない）
            assert plan.after == STORAGE_FILE
            text = args.file or session.line("前回のファイルとして使うファイルの場所：")
            result = switch.set_mode_only(paths, audit, plan.before, plan.after, file=Path(text))
            print("次に画面か CLI を開いたとき、このファイルを読みます（無ければ、初期状態で始めるか新しく作るかを聞きます）。", file=err)
    except switch.SwitchError as exc:
        print(safe(exc.message), file=err)
        return _exit_of(exc.code)
    except EOFError:
        print("入力が途中で終わりました。何も変えていません", file=err)
        return int(ExitCode.REJECTED)
    print(render_config.render_switch_json(result) if args.json else render_config.render_switch(result), file=out)
    return int(ExitCode.OK)


def _mode_from_persistent(args, paths, plan, holder, out: TextIO, err: TextIO, session: _Typing) -> int:  # noqa: ANN001
    """①から②③へ：手元を消すかを聞き、②なら場所・入れるもの・暗号化・パスフレーズを選んで、最初のファイルを書く。"""
    from commandpilot.safety.storage import switch
    from commandpilot.safety.storage.session import FileSpec
    from commandpilot.safety.transfer.common import with_extension
    from commandpilot.settings.config import STORAGE_FILE
    from commandpilot.settings.storage.indexed_secrets import indexed_store

    spec = None
    try:
        if plan.after == STORAGE_FILE:
            print(plan.password_advice, file=err)
            kinds = _kinds(args)
            if kinds is None:
                print("入れるものがありません。パスワードは、資格情報を入れるときだけ入れられます（--with-passwords と --exclude credentials は一緒にできません）",
                      file=err)
                return int(ExitCode.REJECTED)
            text = args.file or session.line("ファイルの場所（フルパス。拡張子 .cpconf を足します）：")
            target = Path(text).expanduser().absolute()
            overwrite = False
            from commandpilot.safety.transfer import exporting

            if exporting.target_exists(target):
                answer = session.line(f"{safe(str(with_extension(target)))} は、もうあります。上書きしますか？ y を打つと上書きします：")
                if answer.strip().lower() != "y":
                    print("上書きしませんでした。何も変えていません", file=err)
                    return int(ExitCode.REJECTED)
                overwrite = True
            passphrase: str | None = None
            if args.no_encrypt:
                print(exporting.PLAIN_WARNING, file=err)
                if bundles.KIND_PASSWORDS in kinds:
                    print("パスワードもそのまま読める形で入ります。", file=err)
                answer = session.line("暗号化せずに書きますか？ y を打つと書きます：")
                if answer.strip().lower() != "y":
                    print("切り替えませんでした。何も変えていません", file=err)
                    return int(ExitCode.REJECTED)
            else:
                print(exporting.FORGET_WARNING, file=err)
                if bundles.KIND_PASSWORDS in kinds:
                    print(exporting.PASSWORD_ADVICE, file=err)
                passphrase = session.secret_twice("パスフレーズ（8文字以上。入力は見えません）：")
                if passphrase is None:
                    print("2回の入力が違います。何も変えていません", file=err)
                    return int(ExitCode.REJECTED)
                if passphrase == "":
                    print("パスフレーズが空です。何も変えていません（暗号化しないときは --no-encrypt）", file=err)
                    return int(ExitCode.REJECTED)
            spec = FileSpec(target, kinds, passphrase, overwrite)
            del passphrase
        print(plan.advice, file=err)
        answer = session.line("手元の設定を消しますか？ delete と打つと消します・keep と打つと残します（空ならやめます）：").strip().lower()
        if answer not in ("delete", "keep"):
            print("切り替えませんでした。何も変えていません", file=err)
            return int(ExitCode.REJECTED)
        result = switch.switch_from_persistent(holder, plan.after, spec=spec, remove_local=answer == "delete", in_process=False,
                                               store=indexed_store(paths.credentials_file))
    except switch.SwitchError as exc:
        print(safe(exc.message), file=err)
        return _exit_of(exc.code)
    except EOFError:
        print("入力が途中で終わりました。何も変えていません", file=err)
        return int(ExitCode.REJECTED)
    finally:
        spec = None
    print(render_config.render_switch_json(result) if args.json else render_config.render_switch(result), file=out)
    if result.remaining:
        print("消せなかったもの：" + "・".join(safe(item) for item in result.remaining), file=err)
        return int(ExitCode.ANOMALY)
    return int(ExitCode.OK)


def _mode_restore(args, paths, plan, holder, out: TextIO, err: TextIO, session: _Typing, tty: bool) -> int:  # noqa: ANN001
    """②③から①へ：②は前回のファイルをパスフレーズで読み、取り込みと同じ確認（yes）を通して手元へ戻す。③は中身が無いので、[storage] だけを変える。"""
    from commandpilot.safety.audit import AuditLog
    from commandpilot.safety.storage import switch
    from commandpilot.settings.config import STORAGE_FILE, STORAGE_PERSISTENT

    audit = AuditLog(paths.audit_file, entrance="cli")
    file_name = None
    try:
        if plan.before == STORAGE_FILE:
            if not holder.last_file:
                print("前回のファイルが決まっていないので、戻す中身がありません。[storage] だけを変えます", file=err)
            else:
                code, applied = _import_file(Path(holder.last_file), args.json, False, paths, out, err, session, tty)
                if not applied:
                    return code
                file_name = Path(holder.last_file).name
        else:
            print("手元の設定は今のまま（空か、前に残したもの）です。ファイルから戻すなら config import", file=err)
        switch.commit_mode(paths, audit, plan.before, STORAGE_PERSISTENT, last_file="", file=file_name)
    except switch.SwitchError as exc:
        print(safe(exc.message), file=err)
        return _exit_of(exc.code)
    result = switch.SwitchResult(plan.before, STORAGE_PERSISTENT, file_name or "")
    print(render_config.render_switch_json(result) if args.json else render_config.render_switch(result), file=out)
    return int(ExitCode.OK)
