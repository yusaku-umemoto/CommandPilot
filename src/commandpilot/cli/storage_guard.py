"""設定の覚え方（REQ-33）のうち、CLI の分：モード②③のときの、手元の設定を読み書きするコマンドの扱い。

各コマンドの最初で ``enter`` を呼ぶ（呼ぶのは cli/main.py の振り分けと config のサブコマンド。REQ-34 で増える書き込みのコマンドも、同じ関数を呼べば断れる）。

- モード①（完全に覚える。既定）：何もしない（今のとおり）
- 手元に書くコマンド（``credentials add``・``set-password``・``remove``・``devices import``・``config import``（``--dry-run`` を除く））：
  何も書かずに終了コード 2 で断り、「画面で操作してください（このモードでは手元に書きません）」と知らせる
- 読むだけのコマンド（``devices list``・``credentials list``・``commands list``・``config export``・``config import --dry-run``）：手元のファイルは読まない
  - ③：4つの場所を空のメモリに置き、「このモードでは手元に設定を置きません（手元のファイルは読みません）」を標準エラーに出す。結果は空
  - ②：前回のファイルを読む。暗号化していれば、パスフレーズを TTY で聞く（TTY でなければ終了コード 2。パスフレーズは引数・環境変数・パイプでは受けない）。
    パスフレーズを間違えたら、もう一度打つか、初期状態（空）で続けるかを聞く。ファイルが無ければ画面と同じ警告を出して空で続ける。
    読めたら、監査ログに「②で読んだ」を残す（入口は cli）。読むだけで、書き戻しはしない
  - 終了コードは、知らせを出したうえで今のとおり（空の一覧は 0）
- config.toml が読めないときは、モードが分からないので、手元に書くコマンドも読むコマンドも理由を出して終了コード 2
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TextIO

from commandpilot.cli.exit_codes import ExitCode
from commandpilot.cli.render_audit import safe

WRITE_REFUSED = "画面で操作してください（このモードでは手元に書きません）"
NEED_TTY_PASSPHRASE = "前回のファイルは暗号化されています。パスフレーズは端末でだけ聞きます（標準入力と標準出力の両方が端末のときだけ）"
NEED_TTY_CHOICE = "前回のファイルを読めませんでした。続け方は端末でだけ聞きます（標準入力と標準出力の両方が端末のときだけ）"

KIND_READ = "read"
KIND_WRITE = "write"


@dataclass
class Guard:
    """``enter`` の結果。``code`` が None でなければ、そのコマンドは行わず、この終了コードで終わる。``session`` は②③でメモリに置いたもの（終わったら ``close``）。"""

    code: int | None = None
    session: object | None = None
    store: object | None = None  # 書き出しで使う保管庫（②③はメモリの保管庫。①は None＝OS の保管庫）

    def close(self) -> None:
        end = getattr(self.session, "end", None)
        if callable(end):
            end()


def enter(kind: str, locations, err: TextIO, *, stdin: TextIO, tty: bool, secret_prompt) -> Guard:  # noqa: ANN001
    """モードに合わせて、コマンドを続けてよいかを決める。①は何もしない。"""
    from commandpilot.settings.config import STORAGE_FILE, STORAGE_MEMORY, ConfigError, load_config

    try:
        config = load_config(locations.config_file)
    except ConfigError as exc:
        print(f"設定ファイルを読めないので、保存モードが分からず、手元の設定を扱えません：{safe(str(exc))}", file=err)
        return Guard(int(ExitCode.REJECTED))
    mode = config.storage.mode
    if mode not in (STORAGE_FILE, STORAGE_MEMORY):
        return Guard()
    if kind == KIND_WRITE:
        print(WRITE_REFUSED, file=err)
        return Guard(int(ExitCode.REJECTED))
    return _read_only(mode, config.storage.last_file, locations, err, stdin=stdin, tty=tty, secret_prompt=secret_prompt)


def _read_only(mode: str, last_file: str, locations, err: TextIO, *, stdin: TextIO, tty: bool, secret_prompt) -> Guard:  # noqa: ANN001
    from commandpilot.cli.credentials_cmd import _Typing
    from commandpilot.safety.audit import AuditLog
    from commandpilot.safety.storage import session as storage
    from commandpilot.safety.transfer.common import TransferPaths
    from commandpilot.settings.config import STORAGE_MEMORY
    from commandpilot.settings.secret_index import SecretIndex
    from commandpilot.settings.storage.memory_secrets import SwitchableSecretStore

    paths = TransferPaths.from_locations(locations)
    secrets = SwitchableSecretStore(index=SecretIndex.beside(paths.credentials_file))
    session = storage.StorageSession(paths, AuditLog(paths.audit_file, entrance="cli"), secrets, mode=mode, last_file=last_file,
                                     write_back=False)
    guard = Guard(None, session, secrets)
    session.begin()
    if mode == STORAGE_MEMORY:
        print(storage.READ_ONLY_WARNING, file=err)
        return guard
    typing = _Typing(stdin, err, secret_prompt)
    try:
        while session.state in (storage.S_NEEDS_PASSPHRASE, storage.S_UNREADABLE, storage.S_MISSING):
            if session.state == storage.S_MISSING:
                print(session.warning, file=err)
                session.start_empty()
                break
            if not tty:
                print(NEED_TTY_PASSPHRASE if session.state == storage.S_NEEDS_PASSPHRASE else NEED_TTY_CHOICE, file=err)
                guard.close()
                return Guard(int(ExitCode.REJECTED))
            if session.state == storage.S_NEEDS_PASSPHRASE:
                passphrase = typing.secret("前回のファイルのパスフレーズ（入力は見えません）：")
                try:
                    outcome = session.unlock(passphrase)
                finally:
                    del passphrase
                if outcome.ok:
                    break
                print(safe(outcome.message), file=err)
            else:
                print(safe(session.error), file=err)
            answer = typing.line("もう一度打つなら r、初期状態（空）で続けるなら e、やめるなら Enter：").strip().lower()
            if answer == "e":
                session.start_empty()
                break
            if answer != "r":
                print("やめました。何も読んでいません", file=err)
                guard.close()
                return Guard(int(ExitCode.REJECTED))
            if session.state == storage.S_UNREADABLE:  # 暗号化していないファイルが読めないとき、打ち直しても同じ
                outcome = session.unlock(None)
                if outcome.ok:
                    break
    except EOFError:
        print("入力が途中で終わりました。何も読んでいません", file=err)
        guard.close()
        return Guard(int(ExitCode.REJECTED))
    if session.audit_problem:
        print(safe(session.audit_problem), file=err)
    return guard
