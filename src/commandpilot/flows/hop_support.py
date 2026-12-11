"""AI が別の機器へ乗り込むために、画面と CLI が調査の流れへまとめて渡す道具（REQ-65。ADR-0035）。

流れ（``investigate.py``）は、機器一覧も認証情報も分類の一覧のファイルも知らない。乗り込みに要るものを、この1つ（``HopSupport``）にまとめて受け取る。
**渡さない呼び出し（pilot-call・実験室 L1・今のテスト）は、乗り込みを見ず、今と全く同じに動く。**

中身
- ``rules_for``：機器の機種に合う、コマンドの分類の一覧（行き先の機種で読み直す）
- ``login_for``：機器のログインの材料（ユーザー名・パスワードを読む関数・聞く形。秘密そのものは持たない）
- ``username_for``：ssh に足すユーザー名（機器一覧の欄 → 認証情報の順）
- ``secrets_for``：伏せる秘密（行き先の認証情報の秘密。既定は空）。認証情報はあるのに読めないときは ``HopSecretsUnavailable``
  （伏せ字の一覧に行き先のパスワードが入らないまま乗り込まないため。呼ぶ側は乗り込みを止める）
- ``can_type``：人が端末で打てるか（画面は真。CLI は偽：人に回さず失敗にする）
- ``find_open``・``open_new``（REQ-67。ADR-0036）：道を選ぶための口。画面と CLI が作る（渡さなければ、経路 A は使わず経路 B だけ＝REQ-65 のまま）
  - ``find_open(device)``：X のタブがもう開いていて使い回せるなら、その ``OpenedDevice``。無ければ None
  - ``open_new(device, request)``：X の登録どおりに新しく接続する。開けたら ``OpenedDevice``、失敗なら ``OpenFailure``
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from commandpilot.safety.classify import RuleFormatError, Rules, load_rules
from commandpilot.safety.classify.overrides import RuleOverride
from commandpilot.safety.connect.identity import CredentialLookup, identify_hop
from commandpilot.safety.gate.hop import HopLogin
from commandpilot.safety.gate.link import GateLink
from commandpilot.settings.credentials.book import AUTH_PASSWORD, TYPE_LOGIN, CredentialBook
from commandpilot.settings.devices.model import Device, DeviceList

USER_RULES_DIR_NAME = "user-rules"

REACH_FIRST_TIMEOUT_SECONDS = 5.0  # 経路 A の TCP の接続の待ち（段ごと。自動で試すときだけ。ADR-0036 決定1）


class OpenedDevice(Protocol):
    """経路 A で開けた（か、使い回す）接続。画面ではタブ、CLI ではタブの無い新しい接続。

    ``link``：流れが使う送信ゲートのつなぎ。``reused``：すでに開いていたものを使い回したか。``jump_hosts``：通った踏み台の機器名。
    ``lost()``：X を見失ったか（人がタブを閉じた・つながりが切れた）。
    ``give_back()``：AI 用のシェルを閉じた後に呼ぶ。AI の番と「AI が使用中」の帯を返す。**タブとつながりは残す**。新しいタブへは何も送らない。
    ``close()``：名前が合わなかったときだけ呼ぶ。新しいタブを閉じる（使い回したものは閉じない）。
    ``notice_stuck(text)``：行き先の AI 用のシェルを抜けられなかったとき。新しいタブの帯に出す。
    """

    link: GateLink
    reused: bool
    jump_hosts: tuple[str, ...]

    def lost(self) -> bool: ...

    def give_back(self) -> None: ...

    def close(self) -> None: ...

    def notice_stuck(self, text: str) -> None: ...  # AI 用のシェルを抜けられなかったとき：その接続（新しいタブ）の帯に出す文を渡す（元のタブへは何も知らせない）


class HopSecretsUnavailable(Exception):
    """行き先の認証情報の秘密を読めなかった（認証情報の一覧・保管庫の誤り）。伏せ字の一覧を作れないので、乗り込みを止める。文に秘密は入れない。"""


@dataclass(frozen=True)
class OpenRequest:
    """``open_new`` に渡すもの。``origin_device``：AI が今いる機器（元のタブの機器名）。``timeout``：TCP の接続の待ち（段ごと）。
    ``should_cancel``：中止の印。``on_wait``：人の確認（知らないホストキー）を待つとき、帯へ出す文を渡す口。"""

    origin_device: str
    timeout: float = REACH_FIRST_TIMEOUT_SECONDS
    should_cancel: Callable[[], bool] | None = None
    on_wait: Callable[[str], None] | None = None


@dataclass(frozen=True)
class OpenFailure:
    """経路 A で開けなかった。``reason``：``terminal/reach.py`` の理由の名前。``unreachable``：真なら「届かない」（経路 B へ進んでよい）。
    ``text``：人に見せる理由の文（伏せ字を当てる前）。偽のとき（それ以外）は、作業を止めて人に聞く。"""

    reason: str
    text: str
    unreachable: bool


@dataclass(frozen=True)
class HopSupport:
    rules_for: Callable[[Device], Rules | None]
    login_for: Callable[[Device], HopLogin]
    username_for: Callable[[Device], str | None]
    secrets_for: Callable[[Device], tuple[str, ...]] = lambda device: ()
    can_type: bool = False
    find_open: Callable[[Device], OpenedDevice | None] | None = None
    open_new: Callable[[Device, OpenRequest], OpenedDevice | OpenFailure] | None = None
    has_paused: Callable[[Device], bool] | None = None  # X のタブに端末ログが一時停止中のものがあるか（REQ-79。渡さなければ「無い」）
    in_session_only: bool = False  # 人が「今の機器から乗り込む」を選んだ（REQ-79）


def build_hop_support(
    devices: DeviceList,
    *,
    book: CredentialBook | None,
    user_rules_dir: Path | None,
    can_type: bool,
    rules_loader: Callable[..., Rules] = load_rules,
    overrides_for: Callable[[str], Sequence[RuleOverride]] | None = None,  # REQ-84：機種 → 今効いている分類の上書き
    find_open: Callable[[Device], OpenedDevice | None] | None = None,
    open_new: Callable[[Device, OpenRequest], OpenedDevice | OpenFailure] | None = None,
    has_paused: Callable[[Device], bool] | None = None,
    in_session_only: bool = False,
) -> HopSupport:
    """画面と CLI が使う実体。機器ごとに、認証情報を引き直す（読めなければ「ユーザー名なし・パスワードなし」＝人に回す側）。"""
    cache: dict[str, Rules | None] = {}

    def lookup() -> CredentialLookup:
        try:
            return CredentialLookup(book.list()) if book is not None else CredentialLookup()
        except Exception:  # noqa: BLE001 - 一覧が読めないときは、認証情報なしとして扱う（人に回す）
            return CredentialLookup()

    def rules_for(device: Device) -> Rules | None:
        if device.platform not in cache:
            try:
                if overrides_for is None:
                    cache[device.platform] = rules_loader(device.platform, user_rules_dir=user_rules_dir)
                else:
                    cache[device.platform] = rules_loader(device.platform, user_rules_dir=user_rules_dir, overrides=overrides_for(device.platform))
            except (RuleFormatError, ModuleNotFoundError):
                cache[device.platform] = None
        return cache[device.platform]

    def username_for(device: Device) -> str | None:
        return identify_hop(device, lookup()).username

    def login_for(device: Device) -> HopLogin:
        identity = identify_hop(device, lookup())
        credential = identity.credential
        reader = None
        if credential is not None and credential.auth == AUTH_PASSWORD and book is not None:
            name = credential.name
            reader = lambda: book.read_secret(name, TYPE_LOGIN)  # noqa: E731 - 送るときにだけ読む
        prompts = devices.effective_login_prompts(device)
        return HopLogin(
            username=identity.username, read_password=reader, username_patterns=tuple(prompts.username),
            password_patterns=tuple(prompts.password),
        )

    def secrets_for(device: Device) -> tuple[str, ...]:
        """行き先の認証情報の秘密（ログインのパスワード・鍵のパスフレーズ・特権のパスワードのうち、あるもの）。伏せ字の一覧に足す（REQ-66）。
        保管庫が無い・認証情報が無いときは空。認証情報の一覧が読めない・秘密を読むときに誤りが出たときは ``HopSecretsUnavailable``
        （空を返して乗り込みを続けると、行き先のパスワードが伏せ字の一覧に入らないまま、行き先の出力を LLM へ送ってしまうため）。"""
        if book is None:
            return ()
        try:
            credentials = book.list()
        except Exception as exc:  # noqa: BLE001 - 一覧が読めない：どの認証情報か決められない
            raise HopSecretsUnavailable("認証情報の一覧を読めません") from exc
        try:
            credential = identify_hop(device, CredentialLookup(credentials)).credential
            if credential is None:
                return ()
            return tuple(book.known_secrets(credential.name))
        except Exception as exc:  # noqa: BLE001 - 秘密を読めない：伏せ字の一覧を作れない
            raise HopSecretsUnavailable("認証情報の秘密を読めません") from exc

    return HopSupport(
        rules_for=rules_for, login_for=login_for, username_for=username_for, secrets_for=secrets_for, can_type=can_type,
        find_open=find_open, open_new=open_new, has_paused=has_paused, in_session_only=in_session_only,
    )


__all__ = ["REACH_FIRST_TIMEOUT_SECONDS", "HopSecretsUnavailable", "HopSupport", "OpenFailure", "OpenRequest", "OpenedDevice", "build_hop_support"]
