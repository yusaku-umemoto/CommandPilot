"""機器一覧（devices.json）の機器から、接続先（``Target``）と各段のユーザー名・資格情報を作る（REQ-20・REQ-34。ADR-0007 決定1）。
もとは gui/device_request.py の中にあった。画面（gui/device_request.py が、ここを呼んで接続の要求を作る）と CLI（hostkeys accept・replace が、
踏み台をたどる段の並びを作る）が共有する。

- SSH：ホスト・ポート・ユーザー名・古いSSH・機器名・鍵ファイル・キープアライブ。踏み台は ``jump_chain``（機器の名前の並びを機器の並びに直す）でたどる
- Telnet：ホスト・ポート
- シリアル：ホストを指定（``usb:…``・``port:…``・COM3 など）に、ポートの欄を速度に使う。データビット・パリティ・ストップビット・フロー制御・DTR・RTS も使う

ユーザー名・鍵ファイルは、機器の欄が先、無ければ資格情報のもの（踏み台の各段も同じ）。パスワードなどの秘密は持たない。誤りは ``ConnectError``
（文は機器の名前と場所だけで、ほかの値は入れない）。機器一覧は読むだけで書かない。
"""

from __future__ import annotations

from commandpilot.safety.connect.identity import CredentialLookup, HopIdentity, identify_hop
from commandpilot.settings.devices import model
from commandpilot.settings.devices.jumps import JumpError, jump_chain
from commandpilot.settings.devices.model import Device
from commandpilot.terminal.session import SerialTarget, SshTarget, Target, TelnetTarget


class ConnectError(Exception):
    """機器から接続先を作れない（ユーザー名が無い・踏み台の誤り・シリアルの設定の誤りなど）。文は機器の名前と場所だけ。"""


def _ssh_target(device: Device, identity: HopIdentity, jumps: tuple[SshTarget, ...] = ()) -> SshTarget:
    if not identity.username:
        raise ConnectError(f"{device.name}: ユーザー名が機器一覧にも認証情報にもありません（SSH にはユーザー名が要ります）")
    return SshTarget(host=device.host, username=identity.username, port=device.port, legacy=device.legacy_ssh,
                     name=device.name, key_file=identity.key_file, keepalive_seconds=device.keepalive, jumps=jumps)


def build_target(devices: model.DeviceList, device: Device, lookup: CredentialLookup) -> tuple[Target, tuple[HopIdentity, ...]]:
    """接続先と、各段（SSH は踏み台 → 機器の順。それ以外は機器だけ）のユーザー名・資格情報。作れなければ ``ConnectError``。"""
    match device.kind:
        case model.KIND_SSH:
            try:
                chain = jump_chain(devices, device)
            except JumpError as exc:
                raise ConnectError(str(exc)) from None
            identities = tuple(identify_hop(hop, lookup) for hop in (*chain, device))
            jumps = tuple(_ssh_target(hop, identity) for hop, identity in zip(chain, identities, strict=False))
            return _ssh_target(device, identities[-1], jumps), identities
        case model.KIND_TELNET:
            return TelnetTarget(host=device.host, port=device.port), (identify_hop(device, lookup),)
        case model.KIND_SERIAL:
            try:
                target = SerialTarget(device=device.host, baudrate=device.port, data_bits=device.data_bits,
                                      parity=device.parity, stop_bits=device.stop_bits,
                                      flow_control=device.flow_control, dtr=device.dtr, rts=device.rts)
            except ValueError:
                raise ConnectError(f"{device.name}: シリアルの設定が正しくありません") from None
            return target, (identify_hop(device, lookup),)
    raise ConnectError(f"{device.name}: 方式が分かりません")


def target_of(devices: model.DeviceList, device: Device, lookup: CredentialLookup | None = None) -> Target:
    """機器の欄から接続先を作る（資格情報の一覧を渡すと、ユーザー名・鍵ファイルを資格情報から補う）。作れなければ ``ConnectError``。"""
    return build_target(devices, device, lookup or CredentialLookup())[0]


def device_label(device: Device) -> str:
    if device.kind == model.KIND_SERIAL:
        return f"{device.name}（{device.host}・{device.port}bps）"
    return f"{device.name}（{device.host}:{device.port}）"


def uses_credentials(devices: model.DeviceList, device: Device) -> bool:
    """機器（と踏み台）が資格情報を使うか。"""
    try:
        hops = (*jump_chain(devices, device), device) if device.kind == model.KIND_SSH else (device,)
    except JumpError:
        return device.credential is not None
    return any(hop.credential for hop in hops)
