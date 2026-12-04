"""機器一覧の機器につないで、AI が打てる状態にする（ADR-0021。REQ-38。CLI の ``flow run investigate`` が使う）。

流れ：機器から接続先・資格情報・自動ログインの指定を作る（``safety/connect``）→ 今の端末の部品で開く（ホスト鍵の確かめ・端末ログ・見えない画面。
``terminal/open_terminal.py``）→ ゲートのつなぎ（``GateLink``）を作る → **最初のプロンプトを待つ**（出力が 0.5 秒止まり、プロンプトとして覚えられたら始める。
30 秒で出なければ、何も送らずに閉じて失敗にする。「登録コマンド」の待ち方と同じ値）。

- **ホスト鍵は受け入れない。** 記録の無い鍵・記録と違う鍵は、つなぎ直さず、``hostkeys accept``・``hostkeys replace`` を案内して止める（終了コード 2。何も送らない）。
  人が指紋を確かめて受け入れる口は ``hostkeys`` だけ（この道具にも流れにも無い）
- パスワード：保管庫にあればそれを使う。無ければ、``ask_secret``（端末のときだけ渡される。伏せて聞く）で聞く。渡されなければ聞かない
- つながらない・認証に失敗・最初のプロンプトが出ない：終了コード 1。機器の設定の誤り（ユーザー名が無いなど）：終了コード 2
- 開いた端末は、呼ぶ側が ``close`` で閉じる（失敗したときは、この道具が開いた分を閉じてから返す）

パスワードは開く処理へ渡したら持たない。例外の文・知らせに秘密は入れない。
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from commandpilot.safety.connect.device_target import ConnectError, build_target, device_label, uses_credentials
from commandpilot.safety.connect.identity import CredentialLookup, HopIdentity, SecretReader, wrap_prompts
from commandpilot.safety.connect.login_spec import build_login_spec
from commandpilot.safety.gate import first_prompt
from commandpilot.safety.gate.link import GateLink
from commandpilot.settings.credentials.book import CredentialBook, CredentialsFileError
from commandpilot.settings.credentials.errors import CredentialError
from commandpilot.settings.devices import model
from commandpilot.settings.devices.model import Device, DeviceList
from commandpilot.terminal.errors import TerminalError
from commandpilot.terminal.known_hosts import KnownHostsError
from commandpilot.terminal.reach import HOST_KEY_CHANGED, HOST_KEY_UNKNOWN, NO_PROMPT, OTHER, Reach, classify_reach, make_reach
from commandpilot.terminal.open_terminal import LogSettings, OpenedTerminal, open_terminal
from commandpilot.terminal.ssh_errors import ChangedHostKey, UnknownHostKey
from commandpilot.terminal.ssh_open import SshPrompts

QUIET_SECONDS: Final = 0.5  # 受け取った文字がこれだけ増えなければ「出力が止まった」（登録コマンドと同じ）
# 画面なしの端末の大きさ（桁・行）。80 桁では ps などの行が切れ、長い行の折り返しの続きが伏せ字で伏せられるため広くする（決定者の決定 2026-11-18）
HEADLESS_SIZE: Final = (200, 50)
PROMPT_TIMEOUT_SECONDS: Final = 30.0  # 最初のプロンプトを待つ最長（登録コマンドと同じ）
POLL_SECONDS: Final = 0.1
SNAPSHOT_WAIT_SECONDS: Final = 1.0

EXIT_FAILED: Final = 1
EXIT_REJECTED: Final = 2

# 失敗の種類
KIND_HOST_KEY: Final = "host_key"
KIND_UNREACHABLE: Final = "failed"
KIND_BAD_DEVICE: Final = "bad_device"
KIND_NO_PROMPT: Final = "no_prompt"


class OpenDeviceError(Exception):
    """機器につなげなかった。``exit_code`` は CLI の終了コード（ホスト鍵・設定の誤りは 2、つながらない・認証・プロンプトが出ないは 1）。文に秘密は入れない。"""

    def __init__(self, kind: str, message: str, exit_code: int, *, reach: Reach | None = None) -> None:
        super().__init__(message)
        self.kind = kind
        self.message = message
        self.exit_code = exit_code
        # 失敗の見分け（REQ-67。terminal/reach.py）。「届かない」だけが経路 B へ進んでよい。つながる前の失敗（設定の誤りなど）は None
        self.reach = reach


@dataclass
class OpenedDevice:
    """開いて、最初のプロンプトまで進めた機器。``link`` が送信ゲートへ渡すつなぎ。"""

    terminal: OpenedTerminal
    link: GateLink
    device: Device
    label: str  # 機器（ホスト:ポート）
    destination: str  # ホスト:ポート（シリアルは「ポート・速度」）
    notices: tuple[str, ...] = ()  # 資格情報が見つからないなどの知らせ

    def close(self) -> None:
        """つなぎ → 端末（セッション・見えない画面・端末ログ）の順に閉じる。何度呼んでもよい。"""
        try:
            self.link.close()
        finally:
            self.terminal.close()


def destination_of(device: Device) -> str:
    if device.kind == model.KIND_SERIAL:
        return f"{device.host}・{device.port}bps"
    return f"{device.host}:{device.port}"


def open_device(
    devices: DeviceList,
    device: Device,
    *,
    log_settings: LogSettings,
    known_hosts: Path,
    book: CredentialBook | None = None,
    ask_secret: Callable[[str], str | None] | None = None,
    prompt_timeout: float = PROMPT_TIMEOUT_SECONDS,
    quiet_seconds: float = QUIET_SECONDS,
    poll_seconds: float = POLL_SECONDS,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
    opener: Callable[..., OpenedTerminal] = open_terminal,
    login_options: dict | None = None,
    connect_timeout: float | None = None,
) -> OpenedDevice:
    """機器につないで、最初のプロンプトまで待つ。つなげなければ ``OpenDeviceError``（開いた分は閉じてある）。

    ``ask_secret`` は、パスワードを人に聞く関数（伏せて読む。端末のときだけ渡す）。``opener`` はテスト用の差し替え（既定は今の端末を開く処理）。
    ``connect_timeout``（REQ-67）は TCP の接続の待ち（段ごとの秒）。省くと今の待ち（10 秒）。AI の経路 A が 5 秒で渡す。
    失敗の ``OpenDeviceError.reach`` に「届かないか」の見分けが入る。
    """
    try:
        lookup = CredentialLookup(book.list()) if book is not None and uses_credentials(devices, device) else CredentialLookup()
    except (CredentialError, CredentialsFileError) as exc:
        raise OpenDeviceError(KIND_BAD_DEVICE, f"資格情報の一覧を読めません：{exc}", EXIT_REJECTED) from None
    try:
        target, identities = build_target(devices, device, lookup)
    except ConnectError as exc:
        raise OpenDeviceError(KIND_BAD_DEVICE, str(exc), EXIT_REJECTED) from None
    notices = tuple(identity.notice for identity in identities if identity.notice)
    prompts = _prompts(identities, book, ask_secret)
    login = build_login_spec(devices, device, identities[-1], book.read_secret) if book is not None else None
    timeout_options = {} if connect_timeout is None else {"connect_timeout": connect_timeout}
    try:
        terminal = opener(
            target, log_settings=log_settings, known_hosts=known_hosts, device_name=device.name, prompts=prompts,
            encoding=device.encoding, enter=device.enter, backspace=device.backspace, login=login, login_options=login_options,
            notify_resize=not device.no_resize_notice, size=HEADLESS_SIZE, **timeout_options,
        )
    except (UnknownHostKey, ChangedHostKey) as exc:
        unknown = isinstance(exc, UnknownHostKey)
        guide = "accept" if unknown else "replace"
        what = "ホスト鍵が記録にありません" if unknown else "ホスト鍵が記録と違います（機器の入れ替わり・なりすましの恐れがあります）"
        raise OpenDeviceError(
            KIND_HOST_KEY,
            f"{device.name}：{what}。何も送っていません。人が指紋を確かめて、commandpilot-cli hostkeys {guide} {device.name} を実行してから、もう一度やり直してください",
            EXIT_REJECTED,
            reach=make_reach(HOST_KEY_UNKNOWN if unknown else HOST_KEY_CHANGED),
        ) from None
    except KnownHostsError as exc:
        raise OpenDeviceError(KIND_UNREACHABLE, f"ホスト鍵の記録を読めません：{exc}", EXIT_FAILED, reach=make_reach(OTHER)) from None
    except TerminalError as exc:
        raise OpenDeviceError(KIND_UNREACHABLE, f"{device.name} につなげませんでした：{exc}", EXIT_FAILED,
                              reach=classify_reach(exc)) from None
    except ValueError as exc:
        raise OpenDeviceError(KIND_BAD_DEVICE, f"{device.name} の接続の設定が正しくありません：{exc}", EXIT_REJECTED) from None
    link = GateLink.of(terminal)
    opened = OpenedDevice(terminal, link, device, device_label(device), destination_of(device), notices)
    try:
        wait_for_prompt(link, terminal, timeout=prompt_timeout, quiet=quiet_seconds, poll=poll_seconds, clock=clock, sleep=sleep)
    except BaseException:
        opened.close()
        raise
    return opened


def _prompts(identities: tuple[HopIdentity, ...], book: CredentialBook | None, ask_secret: Callable[[str], str | None] | None) -> SshPrompts:
    """踏み台・機器の認証の答え。保管庫にあればそれを使い、無ければ ``ask_secret``（端末のときだけ）で伏せて聞く。渡されなければ聞かない。"""

    def password(stage) -> str | None:  # noqa: ANN001
        if ask_secret is None:
            return None
        return ask_secret(f"{stage.label()} のパスワード（入力は見えません）：") or None

    def passphrase(stage, key_path: str) -> str | None:  # noqa: ANN001
        if ask_secret is None:
            return None
        return ask_secret(f"{stage.label()} の鍵 {key_path} のパスフレーズ（入力は見えません）：") or None

    base = SshPrompts(password=password, passphrase=passphrase)
    if book is None:
        return base
    read: SecretReader = book.read_secret
    return wrap_prompts(base, tuple(identity.stage for identity in identities), read)


def wait_for_prompt(
    link: GateLink, terminal: OpenedTerminal, *, timeout: float, quiet: float, poll: float, clock: Callable[[], float],
    sleep: Callable[[float], None],
) -> None:
    """出力が ``quiet`` 秒止まり、画面の最後の行がプロンプトとして覚えられたら戻る。``timeout`` 秒で出なければ、何も送らずに失敗にする。"""
    verdict = first_prompt.wait_for_first_prompt(
        link, terminal.session, timeout=timeout, quiet=quiet, poll=poll, clock=clock, sleep=sleep,
    )  # 画面（gui/ai_tabs.py）と同じ処理（REQ-67）
    if verdict == first_prompt.READY:
        return
    if verdict == first_prompt.CLOSED:
        raise OpenDeviceError(KIND_UNREACHABLE, "接続が、最初のプロンプトの前に閉じられました", EXIT_FAILED, reach=make_reach(OTHER))
    raise OpenDeviceError(
        KIND_NO_PROMPT, f"最初のプロンプトが {int(timeout)} 秒以内に出ませんでした。何も送っていません（ログインの途中かもしれません）", EXIT_FAILED,
        reach=make_reach(NO_PROMPT),
    )


__all__ = [
    "KIND_BAD_DEVICE",
    "KIND_HOST_KEY",
    "KIND_NO_PROMPT",
    "KIND_UNREACHABLE",
    "OpenDeviceError",
    "OpenedDevice",
    "destination_of",
    "open_device",
    "wait_for_prompt",
]
