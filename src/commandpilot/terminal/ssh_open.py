"""SSH を開く：ホスト鍵の確かめ・認証・多段の踏み台・キープアライブ（REQ-17）。paramiko は読まない（link/ の部品を使う）。

段ごと（踏み台 → 機器の順）に次を行い、前の段の接続の上に次の段を開く（`direct-tcpip`）。

1. その段の記録（known_hosts.json）を引き当てる
   - 記録が無い：認証はしない。鍵交換だけで鍵を取り、開いた分を全部閉じて `UnknownHostKey` を投げる（人が受け入れる口
     `host_key_accept.accept_host_key` を通してから開き直す）
   - 記録と違う：`ChangedHostKey` で断る（記録の指紋と今の指紋。認証はせず、鍵交換だけで今の鍵を取り直して持たせる。
     記録を差し替えるのは、人が画面で受け入れ直す口 `host_key_accept` だけ）
   - 記録と同じ：開く（記録した鍵の種類で鍵交換する）
2. その段の機器の認証（公開鍵 → パスワード → keyboard-interactive）
3. キープアライブ（その段の秒。0 は付けない）

どの段で「知らない鍵」「違う鍵」「認証の失敗」「つながらない」が起きたかは例外の `stage` に入る。記録のファイルが壊れているときは
つなぐ前に `KnownHostsError`。パスワード・パスフレーズ・答えは使ったら持たず、例外の文・知らせに入れない。
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from commandpilot.terminal.connect_text import better_message
from commandpilot.terminal.errors import HostKeyMismatch, LoginFailed, Unreachable
from commandpilot.terminal.hostkeys import HostKeyInfo, host_key_target
from commandpilot.terminal.known_hosts import KnownHost, KnownHostsError, load_known_hosts
from commandpilot.terminal.reach import classify_reach
from commandpilot.terminal.link.hostkey import CONNECT_TIMEOUT
from commandpilot.terminal.link.ssh import INTERACTIVE_SEND_TIMEOUT
from commandpilot.terminal.link import (
    Question,
    SshAuth,
    SshHop,
    SshLink,
    fetch_ssh_host_key,
    pkey_from_host_key_info,
)
from commandpilot.terminal.ssh_errors import (
    ChangedHostKey,
    StageInfo,
    StageLoginFailed,
    StageUnreachable,
    UnknownHostKey,
)

MAX_JUMPS: Final = 5  # 踏み台の数（機器自身は数えない）
DEFAULT_KEEPALIVE_SECONDS: Final = 30


@dataclass(frozen=True)
class SshTarget:
    """SSH の接続先。`jumps` は踏み台（最初に通る段から順に。それぞれ自分の `jumps` は持たない）。

    `name` は機器名（記録・例外に入れる。空ならホスト:ポート）。`key_file` は秘密鍵のファイル（先頭の `~` はつなぐときにホームの
    フォルダに直す）。`keepalive_seconds` は 0 でキープアライブなし。
    """

    host: str
    username: str
    port: int = 22
    legacy: bool = False  # 古い鍵交換（diffie-hellman-group14-sha1）と ssh-rsa も受け付ける
    name: str = ""
    key_file: str | None = None
    keepalive_seconds: int = DEFAULT_KEEPALIVE_SECONDS
    jumps: tuple[SshTarget, ...] = ()


# 呼ぶ側が渡す関数。どれも「どの段か」を受ける。None を返す（答えない）と、その方式は失敗として次へ進む
PasswordPrompt = Callable[[StageInfo], "str | None"]
PassphrasePrompt = Callable[[StageInfo, str], "str | None"]  # 段・鍵ファイルのパス
KeyboardInteractivePrompt = Callable[[StageInfo, str, str, "tuple[Question, ...]"], "Sequence[str] | None"]


@dataclass(frozen=True)
class SshPrompts:
    """人に聞く関数のまとめ（画面が渡す）。どれも省ける。`password` は踏み台の段のパスワード（機器の段は
    `open_session` の `password` の引数があればそれを使い、無ければこれ）。

    呼ばれるスレッドに注意（画面が作るときの決まり）：`keyboard_interactive` は paramiko の通信用のスレッドから呼ばれる
    （答えを返すまで、その接続の認証が待つ）。`password`・`passphrase` は、開く処理（`open_session`）を呼んだスレッドから呼ばれる。
    画面の部品に触るときは、呼ぶ側でスレッドをまたぐ受け渡しをすること。
    """

    password: PasswordPrompt | None = None
    passphrase: PassphrasePrompt | None = None
    keyboard_interactive: KeyboardInteractivePrompt | None = None


def _hop_name(hop: SshTarget) -> str:
    return hop.name or host_key_target(hop.host, hop.port)


def _identity(hop: SshTarget) -> tuple[str, str]:
    """同じ機器かを見る値：名前（大文字小文字を区別しない）と、ホスト:ポート。"""
    return (hop.name.strip().casefold(), host_key_target(hop.host, hop.port).casefold())


def check_ssh_chain(target: SshTarget) -> tuple[SshTarget, ...]:
    """段の並び（踏み台 → 機器）を返す。正しくなければ、つなぐ前に `ValueError`。"""
    if not isinstance(target, SshTarget):
        raise TypeError("SSH の接続先を渡す")
    if len(target.jumps) > MAX_JUMPS:
        raise ValueError(f"踏み台は最大 {MAX_JUMPS} 段です（{len(target.jumps)} 段ある）")
    hops = (*target.jumps, target)
    names: set[str] = set()
    addresses: set[str] = set()
    for hop in hops:
        if not isinstance(hop, SshTarget):
            raise TypeError("踏み台は SSH の接続先で渡す")
        if hop is not target and hop.jumps:
            raise ValueError("踏み台が、さらに踏み台を持つことはできません")
        name, address = _identity(hop)
        if (name and name in names) or address in addresses:
            raise ValueError("同じ機器が2回出ています（踏み台と機器、または踏み台どうし）")
        if name:
            names.add(name)
        addresses.add(address)
        if isinstance(hop.keepalive_seconds, bool) or not isinstance(hop.keepalive_seconds, int) \
                or hop.keepalive_seconds < 0:
            raise ValueError(f"キープアライブの秒は 0 以上の整数: {hop.keepalive_seconds!r}")
        if hop.key_file is not None and (not isinstance(hop.key_file, str) or not hop.key_file.strip()):
            raise ValueError("秘密鍵ファイルは空でない文字列で渡す（無いときは None）")
    return hops


def open_ssh_link(target: SshTarget, *, known_hosts: Path, password: str = "", prompts: SshPrompts | None = None,
                  term: str, width: int, height: int, connect_timeout: float = CONNECT_TIMEOUT) -> SshLink:
    """踏み台を通って機器の端末を開く。失敗の種類は上の説明のとおり。開いた分は、失敗したときに全部閉じる。"""
    hops = check_ssh_chain(target)
    records = load_known_hosts(known_hosts)  # 壊れていれば、つなぐ前に KnownHostsError
    opened: list[SshHop] = []
    try:
        for index, hop in enumerate(hops, start=1):
            stage = StageInfo(index, len(hops), _hop_name(hop), host_key_target(hop.host, hop.port))
            previous = opened[-1] if opened else None
            record = records.get(stage.target)
            if record is None:
                info = _fetch_key(hop, stage, previous, connect_timeout=connect_timeout)
                raise UnknownHostKey(stage, info, hop.name or None)
            accepted = _accepted_key(record, known_hosts)
            sock = _forward(previous, hop, stage, connect_timeout) if previous is not None else None
            auth = _auth_for(hop, stage, password if stage.is_last else "", prompts)
            try:
                if stage.is_last:
                    link = SshLink.open(hop.host, hop.port, username=hop.username, accepted_key=accepted,
                                        legacy=hop.legacy, term=term, width=width, height=height,
                                        keepalive_seconds=hop.keepalive_seconds, sock=sock, auth=auth,
                                        upstream=tuple(opened), connect_timeout=connect_timeout,
                                        send_timeout=INTERACTIVE_SEND_TIMEOUT)
                    opened = []  # 閉じる役目は SshLink へ移った
                    return link
                opened.append(SshHop.open(hop.host, hop.port, username=hop.username, accepted_key=accepted,
                                          legacy=hop.legacy, keepalive_seconds=hop.keepalive_seconds, sock=sock,
                                          auth=auth, connect_timeout=connect_timeout))
            except HostKeyMismatch as exc:
                raise _changed(exc, record, hop, stage, known_hosts, previous, connect_timeout=connect_timeout) from None
            except LoginFailed as exc:
                raise StageLoginFailed(stage, exc.message, kind=exc.kind) from None
            except Unreachable as exc:
                changed = _changed_by_key_type(exc, record, hop, stage, known_hosts, previous, connect_timeout=connect_timeout)
                if changed is not None:
                    raise changed from None
                raise _stage_unreachable(stage, exc) from None
            finally:
                auth.forget()
        raise AssertionError("段が空")  # check_ssh_chain が1段以上を保つ
    except BaseException:
        for hop_connection in reversed(opened):
            hop_connection.close()
        raise


def probe_host_keys(target: SshTarget, *, known_hosts: Path, prompts: SshPrompts | None = None,
                    connect_timeout: float = CONNECT_TIMEOUT) -> UnknownHostKey | ChangedHostKey | None:
    """段（踏み台 → 機器）を順にたどり、**記録の無い段**か**記録と違う段**を最初の1つだけ見つける（REQ-34。CLI の ``hostkeys accept``・``replace``）。
    シェルは開かず、何も送らない。見つけたら、投げずに例外の値（``UnknownHostKey``・``ChangedHostKey``）を返す。全部の段が記録と同じなら None。

    - 踏み台の段：記録があり同じ鍵なら、その鍵でつないでログインし、次の段へ進む（先の段へ届くには踏み台に入るしかない。認証は ``prompts`` から）
    - 最後の機器：ログインしない。鍵交換だけで鍵を取り（記録した鍵の種類を先に並べる）、記録と比べる
    - 記録が無い段・違う段：認証せず、鍵交換だけで今の鍵を取る
    開いた分は、見つけたときも失敗したときも全部閉じる。認証の失敗・つながらない段は ``StageLoginFailed``・``StageUnreachable``。
    """
    hops = check_ssh_chain(target)
    records = load_known_hosts(known_hosts)  # 壊れていれば、つなぐ前に KnownHostsError
    opened: list[SshHop] = []
    try:
        for index, hop in enumerate(hops, start=1):
            stage = StageInfo(index, len(hops), _hop_name(hop), host_key_target(hop.host, hop.port))
            previous = opened[-1] if opened else None
            record = records.get(stage.target)
            if record is None:
                info = _fetch_key(hop, stage, previous, connect_timeout=connect_timeout)
                return UnknownHostKey(stage, info, hop.name or None)
            if stage.is_last:  # 最後の機器：ログインしない。鍵交換だけで比べる
                info = _fetch_key(hop, stage, previous, prefer_key_type=record.key_type, connect_timeout=connect_timeout)
                if (info.key_type, info.key_base64) == (record.key_type, record.key_base64):
                    return None
                return ChangedHostKey(stage, expected_fingerprint=record.fingerprint, actual_fingerprint=info.fingerprint,
                                      known_hosts=known_hosts, host_key=info, device_name=hop.name or None,
                                      expected_key_type=record.key_type)
            accepted = _accepted_key(record, known_hosts)
            sock = _forward(previous, hop, stage, connect_timeout) if previous is not None else None
            auth = _auth_for(hop, stage, "", prompts)
            try:
                opened.append(SshHop.open(hop.host, hop.port, username=hop.username, accepted_key=accepted,
                                          legacy=hop.legacy, keepalive_seconds=hop.keepalive_seconds, sock=sock, auth=auth,
                                          connect_timeout=connect_timeout))
            except HostKeyMismatch as exc:
                return _changed(exc, record, hop, stage, known_hosts, previous, connect_timeout=connect_timeout)
            except LoginFailed as exc:
                raise StageLoginFailed(stage, exc.message, kind=exc.kind) from None
            except Unreachable as exc:
                changed = _changed_by_key_type(exc, record, hop, stage, known_hosts, previous, connect_timeout=connect_timeout)
                if changed is not None:
                    return changed  # type: ignore[return-value]
                raise _stage_unreachable(stage, exc) from None
            finally:
                auth.forget()
        return None
    finally:
        for hop_connection in reversed(opened):  # 見つけたときも、失敗したときも、開いた分は全部閉じる
            hop_connection.close()


def _stage_unreachable(stage: StageInfo, exc: Unreachable) -> StageUnreachable:
    """段の例外を作る。元の例外の鎖は捨てるので、捨てる前に「届かない」かを分けて持たせる（REQ-67）。"""
    return StageUnreachable(stage, exc.reason, better_message(exc.message, exc), offered_kex=exc.offered_kex,
                            reach=classify_reach(exc))


def _accepted_key(record: KnownHost, path: Path):
    try:
        return pkey_from_host_key_info(record.info())
    except ValueError:
        raise KnownHostsError(f'{path}: "{record.target}" の SSH ホストキーを読み取れません') from None


def _forward(previous: SshHop, hop: SshTarget, stage: StageInfo, connect_timeout: float = CONNECT_TIMEOUT):
    """前の段から、この段の機器へのチャネルを開く。"""
    try:
        return previous.forward(hop.host, hop.port, connect_timeout=connect_timeout)
    except Unreachable as exc:
        raise _stage_unreachable(stage, exc) from None


def _fetch_key(hop: SshTarget, stage: StageInfo, previous: SshHop | None, *, prefer_key_type: str | None = None,
                 connect_timeout: float = CONNECT_TIMEOUT) -> HostKeyInfo:
    """記録が無い段の鍵を、鍵交換だけで取る（認証はしない。資格情報を渡さない）。"""
    sock = _forward(previous, hop, stage, connect_timeout) if previous is not None else None
    try:
        return fetch_ssh_host_key(hop.host, hop.port, legacy=hop.legacy, sock=sock, prefer_key_type=prefer_key_type,
                                  connect_timeout=connect_timeout)
    except Unreachable as exc:
        raise _stage_unreachable(stage, exc) from None


def _changed(exc: HostKeyMismatch, record: KnownHost, hop: SshTarget, stage: StageInfo, known_hosts: Path,
             previous: SshHop | None, *, connect_timeout: float = CONNECT_TIMEOUT) -> HostKeyMismatch:
    """違う鍵で断る。認証はせず、鍵交換だけで今の鍵を取り直して、鍵そのものを例外に持たせる（見せる指紋と差し替える鍵を同じにするため）。
    取り直せないときは鍵を持たせない（受け入れ直しは出さない）。照合が今の指紋も返していなかったときは、取り直せないので断りの失敗にする。"""
    fetched: HostKeyInfo | None = None
    try:
        fetched = _fetch_key(hop, stage, previous, connect_timeout=connect_timeout)
    except StageUnreachable:
        if exc.actual_fingerprint is None:
            raise
    actual = fetched.fingerprint if fetched is not None else exc.actual_fingerprint
    assert actual is not None
    return ChangedHostKey(stage, expected_fingerprint=record.fingerprint, actual_fingerprint=actual,
                          known_hosts=known_hosts, host_key=fetched, device_name=hop.name or None,
                          expected_key_type=record.key_type)


def _changed_by_key_type(exc: Unreachable, record: KnownHost, hop: SshTarget, stage: StageInfo, known_hosts: Path,
                         previous: SshHop | None, *, connect_timeout: float = CONNECT_TIMEOUT) -> HostKeyMismatch | None:
    """機器が記録した鍵の種類をもう出さない（鍵の種類を変えた）ときの「方式が合わない」は、違う鍵として扱う。"""
    if "host key" not in exc.message:
        return None
    try:
        fetched = _fetch_key(hop, stage, previous, connect_timeout=connect_timeout)
    except (Unreachable, HostKeyMismatch):
        return None
    return ChangedHostKey(stage, expected_fingerprint=record.fingerprint, actual_fingerprint=fetched.fingerprint,
                          known_hosts=known_hosts, host_key=fetched, device_name=hop.name or None,
                          expected_key_type=record.key_type)


def _auth_for(hop: SshTarget, stage: StageInfo, password: str, prompts: SshPrompts | None) -> SshAuth:
    """この段の認証の口。パスワードなどは聞く関数を通して、使うときに受け取る。"""
    prompts = prompts or SshPrompts()
    ask_password, ask_passphrase, ask_interactive = prompts.password, prompts.passphrase, prompts.keyboard_interactive

    password_getter = None
    if password:
        def password_getter(secret: str = password) -> str | None:
            return secret
    elif ask_password is not None:
        def password_getter() -> str | None:
            return ask_password(stage)

    passphrase_getter = None
    if ask_passphrase is not None:
        def passphrase_getter(key_path: str) -> str | None:
            return ask_passphrase(stage, key_path)

    interactive_handler = None
    if ask_interactive is not None:
        def interactive_handler(title: str, instructions: str, questions: tuple[Question, ...]):
            return ask_interactive(stage, title, instructions, questions)

    key_file = Path(hop.key_file).expanduser() if hop.key_file else None
    return SshAuth(hop.username, key_file=key_file, password_getter=password_getter,
                   passphrase_getter=passphrase_getter, interactive_handler=interactive_handler)
