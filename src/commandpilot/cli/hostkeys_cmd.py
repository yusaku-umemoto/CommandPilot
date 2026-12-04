"""``commandpilot-cli hostkeys list`` / ``accept`` / ``replace`` / ``remove``：画面でできるホスト鍵の受け入れ・受け入れ直しを CLI でもできるようにする（REQ-34。
ADR-0027 決定6「ホスト鍵の受け入れ直しは人だけ」・ADR-0006 決定4 の注記）。記録を書く・消すのは、画面と同じ中核の口（safety/hostkeys/operations.py）。

- ``list [--json]``：記録（ホスト:ポート・機器名・鍵の種類・指紋・受け入れた日時）を出す。読むだけ（TTY は要らない）
- ``accept <機器>``：機器一覧の機器の段（踏み台 → 機器）を順にたどり、**記録の無い段**の場所・鍵の種類・指紋を出す。**人が yes と打ったときだけ**記録する。
  1回に1段ずつ（次の段は、もう一度実行する）。記録と違う段があれば、``replace`` を使うよう案内して止まる（終了コード 2）
- ``replace <機器>``：記録と違う段の、古い指紋と新しい指紋を並べ（「機器が入れ替わったか、なりすましの恐れがあります」の警告つき）、
  **その段の機器の名前を打った**ときだけ差し替える（3回まで打ち直せる。前後の空白と大文字・小文字は見ない。画面と同じ）
- ``remove <機器 または ホスト:ポート>``：つながずに、記録の場所・指紋と、「消すと鍵が変わった警告が働かなくなる」ことを出し、機器の名前を打ったときだけ消す。
  画面には無い新しい操作（消すのは安全を下げる操作なので、TTY の確かめを要する。監査ログには host_key_removed を残す）

**accept・replace・remove は、いつも TTY が要る**（標準入力と標準出力の両方が端末のとき）。TTY でなければ、**踏み台にも機器にも1回もつながず**、何も変えずに終了コード 2。
指紋・機器の名前・yes を、引数・環境変数・ファイル・標準入力のパイプから受ける口は無い。監査ログには画面と同じ記録を入口 ``cli`` で残す。

**つなぐときのふるまい**：最後の機器にはログインしない（シェルも開かず、何も送らない。鍵交換だけ）。踏み台の段は、記録があり同じ鍵ならログインして次へ進む
（先の段へ届くには踏み台に入るしかないため）。パスワードは、資格情報の保管庫にあればそれを使い、無ければ**端末で伏せて**聞く（getpass。画面に出さず、
出力・標準入力のどこにも出さない）。Telnet・シリアルの機器は、ホスト鍵が無いので断る（終了コード 2）。

終了コード：0 完了（記録するものが無かったときも）／1 ファイルを読み書きできなかった・つながらなかった・踏み台の認証に失敗した／2 受け付けなかった
（TTY でない・入力の誤り・確かめる文字の誤り・取りやめ・記録が見せたときと変わった・違う鍵があるのに accept を使った など）。
"""

from __future__ import annotations

from typing import TextIO

from commandpilot.cli import confirm_tty
from commandpilot.cli.exit_codes import ExitCode
from commandpilot.cli.render import _dump
from commandpilot.cli.render_audit import safe
from commandpilot.safety.audit import AuditError, AuditLog
from commandpilot.settings.devices.store import DevicesFileError, devices_path, load_devices
from commandpilot.settings.paths import audit_log_path, known_hosts_path

WRITE_COMMANDS = frozenset({"accept", "replace", "remove"})
WHAT = "ホスト鍵の受け入れ・受け入れ直し・記録を消すこと"
CHANGED_WARNING = "ホスト鍵が記録と違います。機器が入れ替わったか、なりすましの恐れがあります。古い指紋と新しい指紋を、別の経路で確かめてから差し替えてください。"
REMOVE_WARNING = ("記録を消すと、このホスト:ポートへの次の接続は「初めての鍵」になり、「鍵が変わった」という警告が働かなくなります"
                  "（人が改めて指紋を確かめて受け入れ直すことになります）。")


def run(args, locations, out: TextIO, err: TextIO, *, term: confirm_tty.Terminal, store=None) -> int:  # noqa: ANN001
    command = args.hostkeys_command
    known_hosts = known_hosts_path(locations)
    if command == "list":
        return _list(args, known_hosts, out, err)
    if not term.tty:  # 何もしない（踏み台にも機器にもつながない。ファイルも読まない）
        return confirm_tty.refuse_without_tty(WHAT, err)
    if command == "remove":
        return _remove(args, known_hosts, locations, out, err, term)
    return _walk(args, known_hosts, locations, out, err, term, store)


# ---- list ----
def _list(args, known_hosts, out: TextIO, err: TextIO) -> int:  # noqa: ANN001
    from commandpilot.safety.hostkeys import operations as ops
    from commandpilot.terminal.known_hosts import KnownHostsError

    try:
        records = ops.list_records(known_hosts)
    except KnownHostsError as exc:
        print(safe(str(exc)), file=err)
        return int(ExitCode.ANOMALY)
    if args.json:
        print(_dump({"hosts": [{"target": r.target, "device": r.device, "key_type": r.key_type, "fingerprint": r.fingerprint,
                                "accepted_at": r.accepted_at.isoformat()} for r in records]}), file=out)
    elif not records:
        print("ホスト鍵の記録はありません", file=out)
    else:
        for r in records:
            print(f"{safe(r.target)}  {safe(r.device or '（機器一覧を通さない接続）')}  {safe(r.key_type)}  {safe(r.fingerprint)}  "
                  f"{r.accepted_at.isoformat()}", file=out)
    return int(ExitCode.OK)


# ---- accept・replace ----
def _walk(args, known_hosts, locations, out: TextIO, err: TextIO, term: confirm_tty.Terminal, store) -> int:  # noqa: ANN001
    """機器の段をたどって、記録の無い段（accept）か記録と違う段（replace）を見つけ、人が確かめたら記録を書く。"""
    # 端末の部品（paramiko も読む）は、ここ（この2つのコマンドを使うとき）で読み込む
    from commandpilot.safety.connect.device_target import ConnectError, build_target, uses_credentials
    from commandpilot.safety.connect.identity import CredentialLookup, wrap_prompts
    from commandpilot.safety.hostkeys import operations as ops
    from commandpilot.settings.credentials.book import CredentialBook, CredentialsFileError
    from commandpilot.settings.credentials.errors import CredentialError
    from commandpilot.settings.devices.model import KIND_SSH
    from commandpilot.terminal.errors import TerminalError
    from commandpilot.terminal.known_hosts import KnownHostsError
    from commandpilot.terminal.ssh_errors import ChangedHostKey, StageLoginFailed, StageUnreachable, UnknownHostKey
    from commandpilot.terminal.ssh_open import SshPrompts, SshTarget

    try:
        devices = load_devices(devices_path(locations))
    except DevicesFileError as exc:
        print(safe(str(exc)), file=err)
        return int(ExitCode.ANOMALY)
    device = devices.find_device(args.device)
    if device is None:
        print("その機器が機器一覧にありません", file=err)
        return int(ExitCode.REJECTED)
    if device.kind != KIND_SSH:
        print(f"{safe(device.name)} は SSH の機器ではないので、ホスト鍵はありません（Telnet・シリアルの機器は対象外です）", file=err)
        return int(ExitCode.REJECTED)
    book = CredentialBook.for_locations(locations, store)
    try:
        lookup = CredentialLookup(book.list()) if uses_credentials(devices, device) else CredentialLookup()
    except (CredentialError, CredentialsFileError) as exc:
        print(safe(str(exc)), file=err)
        return int(ExitCode.ANOMALY)
    try:
        target, identities = build_target(devices, device, lookup)
    except ConnectError as exc:
        print(safe(str(exc)), file=err)
        return int(ExitCode.REJECTED)
    assert isinstance(target, SshTarget)
    prompts = wrap_prompts(_typed_prompts(term, err, SshPrompts), tuple(item.stage for item in identities), book.read_secret)
    try:
        found = ops.probe(target, known_hosts=known_hosts, prompts=prompts)
    except KnownHostsError as exc:
        print(safe(str(exc)), file=err)
        return int(ExitCode.ANOMALY)
    except (StageLoginFailed, StageUnreachable) as exc:
        print(safe(str(exc)), file=err)
        return int(ExitCode.ANOMALY)
    except TerminalError as exc:
        print(safe(str(exc) or "つなげませんでした"), file=err)
        return int(ExitCode.ANOMALY)
    audit = AuditLog(audit_log_path(locations), entrance="cli")
    if args.hostkeys_command == "accept":
        return _accept(found, device.name, known_hosts, audit, out, err, term, ops, UnknownHostKey, ChangedHostKey)
    return _replace(found, device.name, known_hosts, audit, out, err, term, ops, UnknownHostKey, ChangedHostKey)


def _typed_prompts(term: confirm_tty.Terminal, err: TextIO, prompts_class):  # noqa: ANN001
    """踏み台の認証の答えを、端末で伏せて聞く関数のまとめ（パスワード・パスフレーズ・keyboard-interactive）。入力が終わっていれば答えない（None）。"""

    def password(stage) -> str | None:  # noqa: ANN001
        try:
            return term.secret(f"{safe(stage.label())} のパスワード（入力は見えません）：") or None
        except EOFError:
            return None

    def passphrase(stage, key_path: str) -> str | None:  # noqa: ANN001
        try:
            return term.secret(f"{safe(stage.label())} の鍵 {safe(key_path)} のパスフレーズ（入力は見えません）：") or None
        except EOFError:
            return None

    def interactive(stage, title: str, instructions: str, questions) -> list[str] | None:  # noqa: ANN001
        if instructions:
            print(safe(instructions), file=err)
        try:
            return [term.line(safe(q.text) + " ") if q.echo else term.secret(safe(q.text) + " ") for q in questions]
        except EOFError:
            return None

    return prompts_class(password=password, passphrase=passphrase, keyboard_interactive=interactive)


def _stage_lines(stage) -> list[str]:  # noqa: ANN001
    return [f"どの段か：{safe(stage.label())}", f"記録の場所：{safe(stage.target)}"]


def _accept(found, name: str, known_hosts, audit, out: TextIO, err: TextIO, term, ops, unknown_type, changed_type) -> int:  # noqa: ANN001
    from commandpilot.terminal.known_hosts import KnownHostsError

    if found is None:
        print("すべての段のホスト鍵が記録にあります。受け入れるものはありません", file=out)
        return int(ExitCode.OK)
    if isinstance(found, changed_type):
        print(f"{safe(found.stage.label())} のホスト鍵が記録と違います。受け入れ直すには hostkeys replace {safe(name)} を使ってください"
              "（accept は、初めての鍵だけです）", file=err)
        return int(ExitCode.REJECTED)
    print("\n".join([*_stage_lines(found.stage), f"鍵の種類：{safe(found.host_key.key_type)}", f"指紋：{safe(found.host_key.fingerprint)}"]), file=err)
    print("初めて接続する機器です。この指紋が正しい機器のものか、別の経路で確かめてから受け入れてください。", file=err)
    mark = confirm_tty.confirm_yes(term, "この指紋を受け入れて記録しますか？ yes と打つと記録します：")
    if mark is None:
        print("記録しませんでした。何も変えていません", file=err)
        return int(ExitCode.REJECTED)
    try:
        record = ops.accept(known_hosts, found, audit, confirmed=mark)
    except (ops.HostKeyOperationError, AuditError, KnownHostsError) as exc:
        return _failed(exc, err)
    print(f"記録しました：{safe(record.target)}（{safe(record.fingerprint)}）", file=out)
    if not found.stage.is_last:
        print(f"まだ先の段があります。次の段を確かめるには、もう一度 hostkeys accept {safe(name)} を実行してください", file=err)
    return int(ExitCode.OK)


def _replace(found, name: str, known_hosts, audit, out: TextIO, err: TextIO, term, ops, unknown_type, changed_type) -> int:  # noqa: ANN001
    from commandpilot.terminal.known_hosts import KnownHostsError

    if found is None:
        print("記録と違う段はありません（受け入れ直すものはありません）", file=out)
        return int(ExitCode.OK)
    if isinstance(found, unknown_type):
        print(f"{safe(found.stage.label())} は、まだ記録がありません。先に hostkeys accept {safe(name)} で受け入れてください", file=err)
        return int(ExitCode.REJECTED)
    if found.host_key is None:
        print("今の鍵を取り直せなかったので、受け入れ直しはできません。もう一度実行してください", file=err)
        return int(ExitCode.ANOMALY)
    print("\n".join([CHANGED_WARNING, *_stage_lines(found.stage),
                     f"古い鍵：{safe(found.expected_key_type or '')}  {safe(found.expected_fingerprint or '')}",
                     f"新しい鍵：{safe(found.host_key.key_type)}  {safe(found.host_key.fingerprint)}"]), file=err)
    type_name = found.device_name or found.stage.target  # 機器一覧の機器なら機器名、そうでなければホスト:ポート
    mark = confirm_tty.confirm_name(term, type_name, f"差し替えるには、その段の機器の名前（{safe(type_name)}）を打ってください：", err)
    if mark is None:
        print("差し替えませんでした。何も変えていません", file=err)
        return int(ExitCode.REJECTED)
    try:
        record = ops.replace(known_hosts, found, audit, confirmed=mark)
    except (ops.HostKeyOperationError, AuditError, KnownHostsError) as exc:
        return _failed(exc, err)
    print(f"差し替えました：{safe(record.target)}（{safe(record.fingerprint)}）", file=out)
    return int(ExitCode.OK)


def _failed(exc: Exception, err: TextIO) -> int:
    """書けなかった。監査ログ・記録のファイルを読み書きできない（1）か、見せたあとに記録が変わった・確かめていない（2）。文に鍵・指紋は入れない。"""
    from commandpilot.safety.hostkeys import operations as ops

    print(safe(str(exc)), file=err)
    if isinstance(exc, ops.HostKeyOperationError):
        return int(ExitCode.REJECTED)
    if isinstance(exc, AuditError):
        return int(ExitCode.ANOMALY)
    return int(ExitCode.REJECTED)  # KnownHostsError：見せたあとに記録が変わった・差し替える相手が無い（書けなかった理由は文に出る）


# ---- remove ----
def _remove(args, known_hosts, locations, out: TextIO, err: TextIO, term: confirm_tty.Terminal) -> int:  # noqa: ANN001
    from commandpilot.safety.hostkeys import operations as ops
    from commandpilot.terminal.known_hosts import KnownHostsError

    try:
        records = ops.list_records(known_hosts)
    except KnownHostsError as exc:
        print(safe(str(exc)), file=err)
        return int(ExitCode.ANOMALY)
    ref = args.ref.strip()
    matches = [r for r in records if r.target == ref or (r.device is not None and r.device.strip().casefold() == ref.casefold())]
    if not matches:
        print("その機器・ホスト:ポートの記録がありません（hostkeys list で確かめてください）", file=err)
        return int(ExitCode.REJECTED)
    if len(matches) > 1:
        print("同じ名前の記録が複数あります。ホスト:ポートで指定してください：" + "、".join(safe(r.target) for r in matches), file=err)
        return int(ExitCode.REJECTED)
    record = matches[0]
    print("\n".join([f"記録の場所：{safe(record.target)}", f"機器：{safe(record.device or '（機器一覧を通さない接続）')}",
                     f"鍵の種類：{safe(record.key_type)}", f"指紋：{safe(record.fingerprint)}", REMOVE_WARNING]), file=err)
    type_name = record.device or record.target
    mark = confirm_tty.confirm_name(term, type_name, f"消すには、機器の名前（{safe(type_name)}）を打ってください：", err)
    if mark is None:
        print("消しませんでした。何も変えていません", file=err)
        return int(ExitCode.REJECTED)
    try:
        removed = ops.remove(known_hosts, record, AuditLog(audit_log_path(locations), entrance="cli"), confirmed=mark)
    except (ops.HostKeyOperationError, AuditError, KnownHostsError) as exc:
        return _failed(exc, err)
    print(f"記録を消しました：{safe(removed.target)}（監査ログに残しました）", file=out)
    return int(ExitCode.OK)
