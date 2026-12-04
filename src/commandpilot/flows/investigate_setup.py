"""調査の流れを始める前の準備（REQ-45。画面の「AI に頼む欄」から始めるときに使う）。

中身は、CLI の ``flow run investigate``（``cli/flow_cmd.py``）が機器につなぐ前にしていることと同じ（CLI のコードは変えない）：

1. 保護された設定の「今効いている値」を読む
2. 機器のフォルダが許している LLM のプロファイルを確かめる（今効いている値で引く。手で下げた値は、画面で確かめるまで効かない。ADR-0017）
3. LLM のプロファイルを読む
4. 調査の流れの設定（``profiles/linux.toml``）を読む
5. コマンドの分類の一覧を読む
6. 使用量の設定（``llm-usage.toml``）を読む
7. 関所（``Gateway``）を作る（送り先の許可は ``ProtectedFolderPermission``）

準備できないときは、理由の名前と文（``NotPrepared``）を返す。何も送っていない。機器へつなぐ処理は持たない（画面が開いている端末を使う）。
画面も CLI も知らない（流れの層）。
"""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Final

from commandpilot.flows.folder_permission import ProtectedFolderPermission, allowed_profiles
from commandpilot.flows.hop_support import HopSupport, build_hop_support
from commandpilot.flows import serial_direct
from commandpilot.flows.investigate import DeviceInvestigateRequest
from commandpilot.flows.serial_direct import DirectSerial
from commandpilot.flows.progress import LlmTarget
from commandpilot.flows.role_profiles import RoleRouter, known_roles
from commandpilot.llm.gateway import Gateway, reasons
from commandpilot.profiles.loader import Profile, ProfileError, load_profile
from commandpilot.safety.classify import Rules, RuleFormatError, load_rules
from commandpilot.safety.classify.overrides import rule_override_notice
from commandpilot.safety.protected import guard
from commandpilot.safety.protected.guard import Effective, ProtectedPaths
from commandpilot.settings.credentials.book import CredentialBook
from commandpilot.settings.config import Config, ConfigError
from commandpilot.settings.devices import serial_folder
from commandpilot.settings.devices.model import Device, folder_text, llm_profiles_source
from commandpilot.settings.devices.store import DevicesFileError, devices_path, load_devices
from commandpilot.settings.llm_profiles import LlmProfilesError, load_profiles, profiles_path
from commandpilot.settings.llm_usage import LlmUsageError, load_llm_usage, usage_settings_path
from commandpilot.settings.paths import Locations, audit_log_path

USER_RULES_DIR_NAME: Final = "user-rules"
_UNSET: Final = object()  # prepare の book を「渡さなかった」印（None は「認証情報なし」の意味）
FLOW_PROFILE: Final = "linux"  # 既定の機種（機器の機種から決める。REQ-47。この名前は既定の機種の意味で残す）

REASON_DEVICES: Final = "devices_unreadable"
REASON_UNKNOWN_DEVICE: Final = "unknown_device"
REASON_SETTINGS: Final = "settings_unreadable"
REASON_NO_PERMISSION: Final = "folder_no_llm_permission"
REASON_NOT_ALLOWED: Final = "profile_not_allowed"
REASON_AMBIGUOUS: Final = "profile_ambiguous"
REASON_FLOW_PROFILE: Final = "profile_error"
REASON_RULES: Final = "rules_error"
REASON_NO_SERIAL_FOLDER: Final = "serial_folder_missing"  # REQ-80：「シリアル」フォルダが無い（動いている間に手で消された）
REASON_PLATFORM_REQUIRED: Final = "platform_required"  # REQ-80：直接つないだシリアルで、機種が選ばれていない
NO_SERIAL_FOLDER_TEXT: Final = "『シリアル』フォルダがありません。アプリを起動し直すと作り直します。何も送っていません"
PLATFORM_REQUIRED_TEXT: Final = "機種を選んでください（Cisco IOS／Linux）。何も送っていません"


@dataclass(frozen=True)
class NotPrepared:
    """準備できない。何も送っていない。reason は理由の名前、message は人に見せる文。"""

    reason: str
    message: str
    # REQ-70：LLM の許可が無いとき（folder_no_llm_permission）だけ入る。画面が［フォルダの設定を開く…］を置くため
    folder: str = ""  # 機器のフォルダのパス（``東京/本社`` の形）
    open_safety: bool = False  # 上まで「引き継ぐ」で、全体の既定が許していない（設定の窓の「安全」タブも開けるようにする）


@dataclass(frozen=True)
class ProfileChoice:
    id: str
    name: str


@dataclass(frozen=True)
class Options:
    """機器のフォルダが許している LLM のプロファイル（選べるもの）。"""

    device: Device
    effective: Effective
    choices: tuple[ProfileChoice, ...]
    default_id: str = ""  # 最初に選ぶプロファイル（REQ-81 件32）：既定のプロファイルがここで使えればそれ、使えなければ使えるものの先頭


@dataclass(frozen=True)
class Prepared:
    request: DeviceInvestigateRequest
    protected: Effective
    config: Config
    rules: Rules
    flow_profile: Profile
    gateway: Gateway
    profile_id: str
    profile_name: str
    notices: tuple[str, ...]
    rule_warnings: tuple[str, ...]
    targets: tuple[LlmTarget, ...] = ()  # 役割・部品ごとに主と違う送り先があるときの、使う先の全部（REQ-57）
    hop: HopSupport | None = None  # 機器一覧の別の機器へ1段だけ乗り込むための道具（REQ-65。画面は人が端末で打てる）


def _no_permission(effective: Effective, device: Device) -> NotPrepared:
    """LLM の許可が無い機器の案内（REQ-70）。フォルダの名前と、直す場所（メニューの名前）を入れる。何も送っていない。"""
    folder = folder_text(device.folder)
    chain = effective.devices.chain(device.folder) or []
    from_global = llm_profiles_source(chain) is None  # フォルダの設定が上まで「引き継ぐ」＝全体の既定で決まっている
    message = (f"フォルダ『{folder}』は LLM の使用を許可していません。機器一覧でフォルダを右クリック →『フォルダの設定（AI・承認）』で、"
               "使う LLM プロファイルを選んでください。何も送っていません")
    if from_global:
        message += "。このフォルダは全体の既定（設定の『安全』タブ）を継承しています"
    return NotPrepared(REASON_NO_PERMISSION, message, folder=folder, open_safety=from_global)


def options(locations: Locations, device_name: str, direct: DirectSerial | None = None) -> Options | NotPrepared:
    """選べるプロファイルを返す。許しているプロファイルが無い・機器が無い・設定が読めないときは ``NotPrepared``。

    ``direct``（REQ-80。ADR-0041）：接続欄から直接つないだシリアル。渡すと ``device_name`` は使わず、そのタブ専用の保存しない仮の機器を
    「シリアル」フォルダに置いて、そのフォルダの許可で決める（機器一覧には何も足さない）。「シリアル」フォルダが無ければ断る（何も送っていない）。"""
    try:
        devices = load_devices(devices_path(locations))
    except DevicesFileError as exc:
        return NotPrepared(REASON_DEVICES, f"機器一覧を読めません：{exc}")
    paths = ProtectedPaths(locations.config_file, devices_path(locations), audit_log_path(locations))
    if direct is None:
        device = devices.find_device(device_name)
        if device is None:
            return NotPrepared(REASON_UNKNOWN_DEVICE, "その機器が機器一覧にありません（名前を変えたか、消したかもしれません）")
        extra = None
    else:
        if not serial_folder.has_serial_folder(devices):
            return NotPrepared(REASON_NO_SERIAL_FOLDER, NO_SERIAL_FOLDER_TEXT)
        device = serial_direct.build_device(direct, (known.name for known in devices.devices))
        extra = device
    try:
        effective = guard.load_effective(paths, extra)
    except (ConfigError, DevicesFileError) as exc:
        return NotPrepared(REASON_SETTINGS, f"設定を読めません：{exc}")
    if not effective.device(device).any_llm:
        return _no_permission(effective, device)
    try:
        profiles = load_profiles(profiles_path(locations))
    except LlmProfilesError as exc:
        return NotPrepared(reasons.PROFILES_INVALID, f"LLM のプロファイルを読めません：{exc}")
    # 「すべてのプロファイル」（REQ-70）は、今あるプロファイルすべて
    allowed = allowed_profiles(effective, device.name, tuple(p.id for p in profiles.profiles) if profiles is not None else ())
    choices: list[ProfileChoice] = []
    for profile_id in allowed:
        found = profiles.get(profile_id) if profiles is not None else None
        if found is not None:
            choices.append(ProfileChoice(profile_id, found.name))
    if not choices:
        return NotPrepared(reasons.PROFILE_NOT_FOUND, "フォルダが許可している LLM のプロファイルが、設定にありません（llm check で確認してください）")
    default = profiles.active if profiles is not None and any(choice.id == profiles.active for choice in choices) else choices[0].id
    return Options(device, effective, tuple(choices), default)


def prepare(
    locations: Locations,
    *,
    device_name: str,
    ask: str,
    profile_id: str | None,
    environ: Mapping[str, str] | None = None,
    clock: Callable[[], float] = time.time,
    key_loader: Any = None,
    client_factory: Any = None,
    origin: Mapping[str, Any] | None = None,
    book: CredentialBook | None | object = _UNSET,
    find_open: Any = None,
    open_new: Any = None,
    has_paused: Any = None,
    in_session_only: bool = False,
    direct: DirectSerial | None = None,
) -> Prepared | NotPrepared:
    """画面から始める準備。``profile_id`` が None のときは、許しているプロファイルが1つのときだけ自動で選ぶ（複数あれば ``NotPrepared``）。

    ``book``（REQ-65）：乗り込みの自動ログインが読む認証情報の保管庫。画面は、ふだんの接続の自動ログインと同じ ``CredentialBook``（覚え方のモードで
    OS の保管庫とメモリの保管庫を切り替えるもの）を渡す。None は「認証情報なし」（人に回す）。渡さないときだけ、OS の保管庫の既定の ``CredentialBook`` を使う。

    ``find_open``・``open_new``（REQ-67。ADR-0036）：AI がほかの機器を調べるとき、登録の経路で新しい接続を開く口（画面がタブごとに作って渡す）。
    渡さなければ、経路 A は使わず、今の機器から乗り込む（REQ-65）だけ。

    has_paused（REQ-79）：行き先のタブに、端末ログが一時停止中のものがあるかを答える口。in_session_only（REQ-79）：人が AI の欄で
    「ほかの機器へは、今の機器から乗り込む」を選んだ（真なら、使い回しも新しいタブも試さない。開く口が無くても効く）。

    direct（REQ-80）：接続欄から直接つないだシリアル。渡すと ``device_name`` は使わない（``options`` と同じ）。機種（``direct.platform``）が
    cisco-ios・linux のどちらでもなければ、何も送らず断る（``platform_required``）。機種から、調査の流れの設定・コマンドの分類の一覧が決まる
    （部品の「機種」の区切りと AI 用のシェル＝Linux だけ、も仮の機器の機種から決まる）。
    """
    if not ask.strip():
        return NotPrepared("bad_ask", "依頼の文を書いてください")
    if direct is not None and not serial_direct.is_platform(direct.platform):
        return NotPrepared(REASON_PLATFORM_REQUIRED, PLATFORM_REQUIRED_TEXT)
    found = options(locations, device_name, direct)
    if isinstance(found, NotPrepared):
        return found
    ids = [choice.id for choice in found.choices]
    if profile_id is None:
        if len(ids) != 1:
            return NotPrepared(REASON_AMBIGUOUS, f"{found.device.name} のフォルダは複数のプロファイルを許可しています。使うものを選んでください")
        profile_id = ids[0]
    elif profile_id not in ids:
        return NotPrepared(REASON_NOT_ALLOWED, f"プロファイル（{profile_id}）は、{found.device.name} のフォルダが許可していません。何も送っていません")
    name = next(choice.name for choice in found.choices if choice.id == profile_id)
    try:
        flow_profile = load_profile(found.device.platform)  # 機器の機種から決める（REQ-47）
    except ProfileError as exc:
        return NotPrepared(REASON_FLOW_PROFILE, f"調査の流れの設定を読めません：{exc}")
    overrides = found.effective.rule_overrides(found.device.platform)  # REQ-84：今効いている分類の上書き（手で足した弱める上書きは含まない）
    try:
        rules = load_rules(found.device.platform, user_rules_dir=locations.settings_dir / USER_RULES_DIR_NAME, overrides=overrides)
    except (RuleFormatError, ModuleNotFoundError) as exc:
        return NotPrepared(REASON_RULES, f"コマンドの分類の一覧を読めません：{exc}")
    try:
        usage = load_llm_usage(usage_settings_path(locations))
    except LlmUsageError as exc:
        return NotPrepared(reasons.USAGE_SETTINGS_INVALID, f"LLM の使用量の設定を読めません：{exc}")
    effective = found.effective
    gateway = Gateway(
        profiles_file=profiles_path(locations), data_dir=locations.data_dir, settings=usage, clock=clock, environ=environ,
        key_loader=key_loader, client_factory=client_factory, folder_permission=ProtectedFolderPermission(effective),
    )
    start = gateway.start_notice(profile_id)
    applied = sum(1 for item in rules.applied_overrides if item.weakens)
    override_notice = rule_override_notice(applied)
    warnings = tuple(str(item) for item in (rules.user_errors or ()))
    roles = known_roles(effective.config.llm)
    targets = RoleRouter(gateway=gateway, device=found.device.name, main_id=profile_id, roles=roles).targets()
    hop = build_hop_support(
        effective.devices, book=CredentialBook.for_locations(locations) if book is _UNSET else book, user_rules_dir=locations.settings_dir / USER_RULES_DIR_NAME,
        overrides_for=effective.rule_overrides, can_type=True, find_open=find_open, open_new=open_new, has_paused=has_paused, in_session_only=in_session_only is True,
    )
    return Prepared(
        request=DeviceInvestigateRequest(ask=ask, device=found.device.name, profile_id=profile_id, origin=dict(origin) if origin else None),
        protected=effective, config=effective.config, rules=rules, flow_profile=flow_profile, gateway=gateway, profile_id=profile_id,
        profile_name=name, notices=tuple(item for item in (start, override_notice) if item), rule_warnings=warnings, targets=targets, hop=hop,
    )


__all__ = [
    "FLOW_PROFILE",
    "NotPrepared",
    "Options",
    "Prepared",
    "ProfileChoice",
    "options",
    "prepare",
]
