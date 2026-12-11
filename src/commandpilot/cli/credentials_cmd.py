"""``commandpilot-cli credentials``：機器の資格情報の一覧・足す・パスワードの入れ直し・消す（REQ-23。ADR-0027 決定1、ADR-0006）。

- ``list``：名前・ユーザー名・種類と、パスワード・特権のパスワードが保存済みか（保存済み・未設定・分からない・なし）を出す。秘密は出さない。
  保存済みかは秘密でない控え（secret-index.json）から出し、OS の保管庫の鍵は読まない（REQ-69）。端末（TTY）は要らない
- ``check <名前>``：その1つの資格情報の、当てはまる種類（ログインのパスワードか鍵のパスフレーズ、特権のパスワードは持つときだけ）だけを
  OS の保管庫から読んで、状態を出す（値は出さない。読んだ結果で控えを直す）。端末は要らない（秘密を受け取らない）。②③ではメモリを読む
- ``add <名前>``・``set-password <名前> [--enable]``・``remove <名前>``：**人が端末で打つときだけ**できる（標準入力と標準出力の両方が
  端末のとき。ADR-0006 決定4）。端末でなければ、何も書かずに終了コード 2。**秘密を引数・環境変数・標準入力のパイプで受ける口は作らない**
  （パスワードは getpass で伏せて2回聞く。1回目と2回目が違えば何も書かない）
- 資格情報の部品と keyring は、このサブコマンドを使うときに読み込む（CLI を読み込んだだけでは読み込まない）

終了コード：0 完了／1 保管庫やファイルを読み書きできなかった／2 受け付けなかった（端末でない・入力の誤り・名前の重なり・無い名前・確かめで y が
打たれなかった など）。出力・誤りの文に秘密は入れない。
"""

from __future__ import annotations

import getpass
from collections.abc import Callable
from typing import TextIO

from commandpilot.cli.exit_codes import ExitCode
from commandpilot.cli.render import _dump, _pad, _width
from commandpilot.cli.render_audit import safe

NEED_TTY_MESSAGE = "資格情報の追加・パスワードの入れ直し・削除は、人が端末で打つときだけできます（標準入力と標準出力の両方が端末のときだけ）"
LIST_HEADER = ("名前", "ユーザー名", "種類", "パスワード", "特権のパスワード")
AUTH_LABELS = {"password": "パスワード", "key_file": "鍵ファイル"}

SecretPrompt = Callable[[str], str]


def default_secret_prompt(prompt: str) -> str:
    """伏せて1行読む（getpass）。テストは main の差し込み口で差し替える。"""
    return getpass.getpass(prompt)


def _view(item) -> dict:  # noqa: ANN001
    return {"name": item.name, "username": item.username, "auth": item.auth, "key_file": item.key_file,
            "has_enable": item.has_enable}


def _secrets_of(book, items) -> dict[str, dict[str, str]]:  # noqa: ANN001
    """名前 → 種類ごとの状態（saved・missing・unknown）。控えだけから作り、鍵は読まない（REQ-69）。"""
    return {item.name: book.secret_states_of(item) for item in items}


def render_list(items, secrets: dict[str, dict[str, str]] | None = None) -> str:  # noqa: ANN001
    """一覧の表。``secrets`` は ``_secrets_of`` の結果（無ければ全部「分からない」）。「分からない」があるときは最後に説明を1行足す。"""
    from commandpilot.settings.credential_text import SECRET_UNKNOWN_NOTE, secret_state_label

    if not items:
        return "資格情報はありません"
    secrets = secrets or {}
    rows = []
    any_unknown = False
    for item in items:
        states = secrets.get(item.name, {})
        first = "ssh_key_passphrase" if item.auth == "key_file" else "login"
        state = states.get(first, "unknown")
        if item.auth == "key_file" and state == "missing":
            password = "なし"  # パスフレーズは任意
        else:
            password = secret_state_label(state)
        if not item.has_enable:
            enable = "なし"
        else:
            enable_state = states.get("enable", "unknown")
            enable = secret_state_label(enable_state)
            any_unknown = any_unknown or enable_state == "unknown"
        any_unknown = any_unknown or state == "unknown"
        rows.append((item.name, item.username, AUTH_LABELS[item.auth], password, enable))
    table = [LIST_HEADER] + rows
    widths = [max(_width(line[k]) for line in table) for k in range(4)]
    text = "\n".join("  ".join([*(_pad(line[k], widths[k]) for k in range(4)), line[4]]).rstrip() for line in table)
    return f"{text}\n{SECRET_UNKNOWN_NOTE}" if any_unknown else text


def render_list_json(items, secrets: dict[str, dict[str, str]] | None = None) -> str:  # noqa: ANN001
    secrets = secrets or {}
    return _dump({"credentials": [{**_view(item), "secrets": secrets.get(item.name, {})} for item in items]})


def render_check(name: str, states: dict[str, str]) -> str:
    """``credentials check`` の出力。種類ごとの状態だけ（秘密の値は出さない）。"""
    from commandpilot.settings.credential_text import SECRET_KIND_LABELS, secret_state_label

    lines = [f"{SECRET_KIND_LABELS.get(kind, kind)}：{secret_state_label(state)}" for kind, state in states.items()]
    return "\n".join([f"認証情報：{name}", *lines])


def run(args, locations, out: TextIO, err: TextIO, *, stdin: TextIO, stdin_is_tty: bool, stdout_is_tty: bool,
        secret_prompt: SecretPrompt = default_secret_prompt, store=None) -> int:  # noqa: ANN001
    """``credentials`` のサブコマンドを動かして終了コードを返す。``store`` は入口の守りの保管庫（②③はメモリの保管庫）。無ければ OS の保管庫（控えつき）。"""
    from commandpilot.settings.credentials.book import CredentialBook
    from commandpilot.settings.credentials.errors import CredentialError

    book = CredentialBook.for_locations(locations, store)
    command = args.credentials_command
    if command == "list":
        try:
            items = book.list()
        except CredentialError as exc:
            print(safe(str(exc)), file=err)
            return int(ExitCode.ANOMALY)
        secrets = _secrets_of(book, items)  # 控えだけを見る。OS の保管庫の鍵は読まない（REQ-69）
        print(render_list_json(items, secrets) if args.json else render_list(items, secrets), file=out)
        return int(ExitCode.OK)

    if command == "check":  # 端末は要らない（秘密を受け取らない）。その1つの資格情報の、当てはまる種類だけを読む
        try:
            current = book.get(args.name)
            if current is None:
                print("その名前の資格情報がありません", file=err)
                return int(ExitCode.REJECTED)
            states = book.check(current.name)
        except CredentialError as exc:
            return _failed(exc, err)
        print(render_check(current.name, states), file=out)
        return int(ExitCode.OK)

    if not (stdin_is_tty and stdout_is_tty):  # 何も書かない（keyring にも触れない）
        print(NEED_TTY_MESSAGE, file=err)
        return int(ExitCode.REJECTED)
    session = _Typing(stdin, err, secret_prompt)
    try:
        if command == "add":
            return _add(book, args.name, session, err)
        if command == "set-password":
            return _set_password(book, args.name, args.enable, session, err)
        return _remove(book, args.name, session, err)
    except CredentialError as exc:
        return _failed(exc, err)


class _Typing:
    """人が打つ入力（ふつうの行と、伏せる行）。答えが読めない（EOF）ときは `EOFError`。"""

    def __init__(self, stdin: TextIO, err: TextIO, secret_prompt: SecretPrompt) -> None:
        self._stdin = stdin
        self._err = err
        self._secret = secret_prompt

    def line(self, prompt: str) -> str:
        self._err.write(prompt)
        self._err.flush()
        text = self._stdin.readline()
        if text == "":
            raise EOFError
        return text.rstrip("\r\n")

    def secret(self, prompt: str) -> str:
        return self._secret(prompt)

    def secret_twice(self, prompt: str) -> str | None:
        """同じものを2回伏せて聞く。違えば None。空は空のまま返す（空かどうかは呼ぶ側が決める）。"""
        first = self._secret(prompt)
        if first == "":
            return ""
        second = self._secret("もう一度（確かめ）：")
        return first if first == second else None


def _failed(exc: Exception, err: TextIO) -> int:
    from commandpilot.settings.credentials.book import CredentialsInputError
    from commandpilot.settings.credentials.errors import SecretValueRejected

    if isinstance(exc, SecretValueRejected):
        print("秘密の値が使えません（空・長すぎる（1024 文字まで）・改行やタブなどの制御文字、のどれかです）", file=err)
        return int(ExitCode.REJECTED)
    print(safe(str(exc)), file=err)
    return int(ExitCode.REJECTED if isinstance(exc, CredentialsInputError) else ExitCode.ANOMALY)


def _add(book, name: str, session: _Typing, err: TextIO) -> int:  # noqa: ANN001
    try:
        username = session.line("ユーザー名：")
        auth_text = session.line("認証の種類（password か key_file。Enter で password）：").strip().lower() or "password"
        if auth_text not in ("password", "key_file"):
            print("認証の種類は password か key_file にしてください", file=err)
            return int(ExitCode.REJECTED)
        key_file = session.line("鍵ファイルのパス：") if auth_text == "key_file" else None
    except EOFError:
        print("入力が途中で終わりました。何も書いていません", file=err)
        return int(ExitCode.REJECTED)
    no_password = False
    if auth_text == "password":
        secret = session.secret_twice("パスワード（入力は見えません。パスワードなしの機器は Enter）：")
        if secret is None:
            print("2回の入力が違います。何も書いていません", file=err)
            return int(ExitCode.REJECTED)
        if secret == "":
            no_password = _ask_no_password(session, err)
            if no_password is None:
                return int(ExitCode.REJECTED)
    else:
        secret = session.secret_twice("鍵のパスフレーズ（なければ Enter）：")
        if secret is None:
            print("2回の入力が違います。何も書いていません", file=err)
            return int(ExitCode.REJECTED)
        secret = secret or None
    enable = session.secret_twice("特権のパスワード（enable など。なければ Enter）：")
    if enable is None:
        print("2回の入力が違います。何も書いていません", file=err)
        return int(ExitCode.REJECTED)
    created = book.add(name, username, auth_text, secret, key_file=key_file, enable=enable or None, no_password=no_password)
    del secret, enable
    print(f"追加しました：{created.name}", file=err)
    return int(ExitCode.OK)


def _ask_no_password(session: _Typing, err: TextIO) -> bool | None:
    """パスワードが空のとき、「パスワードなし」で保存するかを聞く（打ち忘れと分けるため。決定者 2026-12-09）。y なら真、それ以外は None（何も書かない）。"""
    try:
        answer = session.line("パスワードが空です。パスワードなし（ユーザー名の後、Enter だけでログインする機器）として保存しますか（y/N）：")
    except EOFError:
        answer = ""
    if answer.strip().lower() in ("y", "yes"):
        return True
    print("何も書いていません", file=err)
    return None


def _set_password(book, name: str, enable: bool, session: _Typing, err: TextIO) -> int:  # noqa: ANN001
    current = book.get(name)
    if current is None:
        print("その名前の資格情報がありません", file=err)
        return int(ExitCode.REJECTED)
    if enable:
        label = "特権のパスワード（空にすると、持たない状態に戻します）："
    elif current.auth == "key_file":
        label = "鍵のパスフレーズ（空にすると、持たない状態に戻します）："
    else:
        label = "パスワード（入力は見えません）："
    value = session.secret_twice(label)
    if value is None:
        print("2回の入力が違います。何も書いていません", file=err)
        return int(ExitCode.REJECTED)
    no_password = False
    if value == "" and not enable and current.auth == "password":
        no_password = _ask_no_password(session, err)
        if no_password is None:
            return int(ExitCode.REJECTED)
    updated = book.set_secret(current.name, value or None, enable=enable, no_password=no_password)
    del value
    print(f"入れ直しました：{updated.name}", file=err)
    return int(ExitCode.OK)


def _remove(book, name: str, session: _Typing, err: TextIO) -> int:  # noqa: ANN001
    current = book.get(name)
    if current is None:
        print("その名前の資格情報がありません", file=err)
        return int(ExitCode.REJECTED)
    using, unchecked = book.devices_using_report(current.name)
    if unchecked is not None:  # 読めなかったときは、「使っている機器はない」と見せない
        print(safe(str(unchecked)), file=err)
        print("使っている機器があるかもしれません。消すと、その機器は自動ログインせず、手で入力になります", file=err)
    elif using:
        print(f"この資格情報を使っている機器：{'、'.join(using)}", file=err)
        print("消すと、これらの機器は自動ログインせず、手で入力になります", file=err)
    else:
        print("この資格情報を使っている機器はありません", file=err)
    try:
        answer = session.line(f"「{current.name}」を消しますか？ y を打つと消します：")
    except EOFError:
        answer = ""
    if answer.strip().lower() != "y":
        print("消しませんでした", file=err)
        return int(ExitCode.REJECTED)
    book.remove(current.name)
    print(f"消しました：{current.name}", file=err)
    return int(ExitCode.OK)
