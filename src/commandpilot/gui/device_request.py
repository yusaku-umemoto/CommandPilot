"""機器一覧（devices.json）の機器から、接続の要求を作る（REQ-20。ADR-0007 決定1）。

画面は機器の名前と窓の大きさだけを送る。ここで devices.json を読み直して機器を名前で探し、機器の欄から接続先を作る
（手で直した devices.json がすぐ効く。画面が覚えている値は使わない）。

- SSH：ホスト・ポート・ユーザー名・古いSSH・機器名・鍵ファイル・キープアライブ。踏み台は ``jump_chain``（機器の名前の並びを機器の並びに直す）でたどる
- Telnet：ホスト・ポート
- シリアル：ホストを指定（``usb:…``・``port:…``・COM3 など）に、ポートの欄を速度に使う。データビット・パリティ・ストップビット・フロー制御・DTR・RTS も使う
- 文字コード・Enter 改行・Backspace は機器の値
- 効いている必ず承認（フォルダから引き継いだ値。REQ-16）のうちオフの項目を、要求に入れる（タイトルと端末の枠に出すため）
- REQ-25：効く値は、ファイルの値ではなく、ファイルの値と「最後に画面で保存した値」の安全なほう（safety/protected/guard.py。手で下げた値は
  画面で確かめるまで効かない）。段ごとの「ホスト鍵が違っても自動で許可する」も、その段の機器自身のフォルダの効く値（最終の機器の設定を
  踏み台に使わない）。``paths`` が無ければ、記録が無いものとして初期値で動く

パスワードは要求に入れない（認証で要るときだけ小さな窓で聞く。asker.py）。誤りの文は機器の名前と場所だけで、ほかの値は入れない。

REQ-23：機器の「資格情報」の欄があれば、ユーザー名・鍵ファイルは機器の欄が先、無ければ資格情報のものを使う（踏み台の各段も同じ）。
パスワードなどの秘密は要求に入れない（``CredentialUse`` に入れるのは、読む関数と段ごとの資格情報の名前だけ。使うのは gui/credential_use.py）。
設定の部品は端末の部品を読めないので（ADR-0004）、機器から接続先を作るこの処理は画面の部品に置く。機器一覧は読むだけで書かない。
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

from commandpilot.gui.credential_use import (
    CredentialLookup,
    CredentialUse,
    HopIdentity,
    SecretReader,
    build_login_spec,
)
from commandpilot.gui.form import ConnectionRequest, FormError, window_size
from commandpilot.gui.title import lowered_marks
from commandpilot.safety.connect.device_target import ConnectError, build_target, device_label, uses_credentials
from commandpilot.safety.protected import guard
from commandpilot.safety.protected.guard import ProtectedPaths
from commandpilot.safety.protected.history import SavedState, read_saved
from commandpilot.settings.config import ApprovalStage, Config, ConfigError, load_config
from commandpilot.settings.credentials.book import CredentialBook
from commandpilot.settings.credentials.errors import CredentialError
from commandpilot.settings.devices import model
from commandpilot.settings.devices.jumps import JumpError, jump_chain
from commandpilot.settings.devices.model import Device
from commandpilot.settings.devices.store import DevicesFileError, load_devices
from commandpilot.terminal.session import SerialTarget, Target

PARAM_DEVICE_NAME = "device_name"


def is_device_request(params: object) -> bool:
    """画面が機器一覧から選んだ接続の要求か（機器の名前を持つ）。"""
    return isinstance(params, dict) and PARAM_DEVICE_NAME in params


def _build(devices: model.DeviceList, device: Device, lookup: CredentialLookup) -> tuple[Target, tuple[HopIdentity, ...]]:
    """接続先と、各段（SSH は踏み台 → 機器の順。それ以外は機器だけ）のユーザー名・資格情報。作れなければ ``FormError``。
    作る処理は safety/connect/device_target.py（CLI の ``hostkeys`` と共有。REQ-34）。"""
    try:
        return build_target(devices, device, lookup)
    except ConnectError as exc:
        raise FormError(str(exc)) from None


def target_of(devices: model.DeviceList, device: Device, lookup: CredentialLookup | None = None) -> Target:
    """機器の欄から接続先を作る（資格情報の一覧を渡すと、ユーザー名・鍵ファイルを資格情報から補う）。作れなければ ``FormError``。"""
    return _build(devices, device, lookup or CredentialLookup())[0]


_label = device_label
_uses_credentials = uses_credentials


def _effective(devices: model.DeviceList, paths: ProtectedPaths | None) -> guard.Effective:
    """今効いている値。``paths`` が無ければ（画面で確かめた記録が無いものとして）初期値で動く。設定ファイルが読めなければ ``FormError``。"""
    if paths is None:
        return guard.compute(Config(), devices, SavedState())
    try:
        config = load_config(paths.config_file) if paths.config_file is not None else Config()
    except ConfigError as exc:
        raise FormError(f"設定ファイルを読めません：{exc}") from None
    return guard.compute(config, devices, read_saved(paths.audit_file))


PARAM_SERIAL_OVERRIDE = "serial_override"


def _stage_auto_accept(safety: guard.Effective, devices: model.DeviceList, device: Device) -> tuple[bool, ...]:
    """SSH の段ごとの、ホスト鍵の自動許可の効く値（その段の機器自身のフォルダの値）。SSH でなければ空。"""
    try:
        hops = (*jump_chain(devices, device), device) if device.kind == model.KIND_SSH else ()
    except JumpError:
        hops = ()
    return tuple(safety.device(hop).host_key_auto_accept for hop in hops)


def device_marks(safety: guard.Effective, devices: model.DeviceList, device: Device) -> tuple[str, ...]:
    """機器一覧の機器の、下げた設定の印（題と枠に出す）。接続するときと、安全の設定を保存した後の直し（開いているタブ）で同じ物を使う。"""
    own = safety.device(device)
    return lowered_marks(stage_auto=safety.approval_stage is ApprovalStage.AUTO, approve_off=own.must_approve_off,
                         auto_accept=any(_stage_auto_accept(safety, devices, device)), ai_shell_env=own.ai_shell_inherit_env,
                         ai_shell_rc=own.ai_shell_load_rc,
                         always_count=0 if own.ai_shell_load_rc else len(own.always_approve),  # REQ-63
                         rule_override_count=safety.rule_override_count(device.platform))  # REQ-84


def _with_serial_override(target: Target, device: Device, override: object) -> Target:
    """［ポートを変えて再接続…］の「この接続だけ」（REQ-82 件31）：シリアルの機器の接続先のポートと速さだけを差し替える
    （機器一覧は書き換えない。フォルダの決まり・承認・名前・記録はその機器のまま）。シリアルでない機器は断る。
    値は機器一覧の登録と同じ確かめ方（ホストは ``model.check_host``、速さは ``model.check_port``）。"""
    if device.kind != model.KIND_SERIAL or not isinstance(target, SerialTarget):
        raise FormError("シリアルの機器ではないため、ポートを変更できません")
    if not isinstance(override, dict):
        raise FormError("ポートの指定が正しくありません")
    try:
        host = model.check_host(model.KIND_SERIAL, str(override.get("device", "")))
        baud = override.get("baudrate", target.baudrate)
        if isinstance(baud, str):
            baud = model.parse_port_text(baud)
        baudrate = model.check_port(model.KIND_SERIAL, baud)
    except model.FieldError as exc:
        raise FormError(str(exc)) from None
    return replace(target, device=host, baudrate=baudrate)


def request_from_device(params: dict[str, Any], devices_file: Path, book: CredentialBook | None = None,
                        paths: ProtectedPaths | None = None) -> ConnectionRequest:
    """画面の「機器の名前・桁・行」から、接続の要求を作る。誤りは ``FormError``（文は機器の名前と場所だけ）。

    ``book`` を渡すと、機器（と踏み台）の資格情報の欄を引いて、ユーザー名・鍵ファイルを補い、自動ログインの使い方（``CredentialUse``）を付ける。
    ``paths`` を渡すと、設定ファイルと監査ログから、今効いている安全の値（必ず承認・自動許可・承認の段階）を決める（REQ-25）。"""
    name = params.get(PARAM_DEVICE_NAME)
    if not isinstance(name, str) or not name.strip():
        raise FormError("機器を選択してください")
    size = window_size(params)
    try:
        devices = load_devices(devices_file)
    except DevicesFileError as exc:
        raise FormError(f"機器一覧を読み込めません：{exc}") from None
    device = devices.find_device(name)
    if device is None:
        raise FormError(f"機器一覧に「{name.strip()}」が見つかりません（devices.json を確認してください）")
    lookup = CredentialLookup()
    if book is not None and _uses_credentials(devices, device):
        try:
            lookup = CredentialLookup(book.list())
        except CredentialError as exc:
            raise FormError(f"認証情報の一覧を読み込めません：{exc}") from None
    target, identities = _build(devices, device, lookup)
    if PARAM_SERIAL_OVERRIDE in params:
        target = _with_serial_override(target, device, params[PARAM_SERIAL_OVERRIDE])
    safety = _effective(devices, paths)
    off = safety.device(device).must_approve_off
    stage_auto = _stage_auto_accept(safety, devices, device)
    marks = device_marks(safety, devices, device)
    use: CredentialUse | None = None
    if book is not None:
        read: SecretReader = book.read_secret
        notices = tuple(identity.notice for identity in identities if identity.notice)
        use = CredentialUse(tuple(identity.stage for identity in identities),
                            build_login_spec(devices, device, identities[-1], read), read, notices)
    return ConnectionRequest(target, device.encoding, device.enter, device.backspace, size, "", _label(device),
                             device.name, device.name, off, use, marks, stage_auto, True,
                             device.no_resize_notice)
