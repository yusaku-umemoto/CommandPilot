"""機器一覧を画面で直すための処理（REQ-28）：機器の欄の確認、足す・直す・消す・複製、フォルダを足す・名前を変える・消す。

**計算だけのパーツ**：ファイルにも監査ログにも書かない。渡された機器一覧（``DeviceList``）は直さず、直した後の写しと、何が起きたかの
記述（``EditChange``）を返す。書く口は safety/protected/change.py（保護された設定を書く口と同じ。devices.json を書く口を増やさない）。

- 欄の確認は、devices.json の読み込みと表の取り込みで使っている今の確認（model.py）をそのまま使う。文字の入力の読み方
  （ポート・キープアライブ・踏み台の ``a,b`` など）も取り込みと同じもの（``parse_*_text``）。誤りは最初の1つで止めず、
  **欄ごとに理由を集めて**返す（``EditError.errors``）。
- 方式に合わない欄は既定に戻す（Claude の判断。例：シリアルにしたときの秘密鍵ファイル・踏み台、SSH にしたときのパリティ。画面はその欄を隠す）。
- 名前の重なりは大文字・小文字を区別せず、直す元の機器を除いて確認する。フォルダは木にあるものだけ。
- 名前を変えたら、ほかの機器の踏み台の欄にある古い名前も新しい名前に書き換える。ほかの機器の踏み台に使われている機器は消せない
  （外すと踏み台を通らずに直接接続することになるため）。
- 新しいフォルダは、保護された設定がすべて「親を引き継ぐ」。中に機器かフォルダがあるフォルダは消せない。
- プロンプトのパターン（保護された設定）は、ユーザー名用・パスワード用を1行に1つで受け取る。確認は今のもの（20個まで・200文字まで・どの行にも当たる形は断る）。
"""

from __future__ import annotations

import copy
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any, Final

from commandpilot.settings.devices import model, serial_folder
from commandpilot.settings.devices.model import (
    KIND_SERIAL,
    KIND_SSH,
    Device,
    DeviceList,
    FieldError,
    Folder,
    LoginPrompts,
)

# 画面が渡す欄（名前は devices.json と同じ。プロンプトのパターンだけ、ユーザー名用とパスワード用の2つに分ける）
FIELD_NAMES: Final = (
    "name", "host", "kind", "port", "username", "encoding", "hostname", "folder",
    "key_file", "jump_hosts", "keepalive", "legacy_ssh",
    "data_bits", "parity", "stop_bits", "flow_control", "dtr", "rts",
    "enter", "backspace", "no_resize_notice", "shell", "no_marker", "platform", "credential", "login_username", "login_password",
    "hop_vrf", "hop_source",
)
SSH_ONLY: Final = ("key_file", "jump_hosts", "legacy_ssh")
SERIAL_ONLY: Final = ("data_bits", "parity", "stop_bits", "flow_control", "dtr", "rts")


class EditError(Exception):
    """直せない。``code`` は理由の種類（invalid_input・not_found・duplicate・in_use・not_empty）、``errors`` は欄ごとの理由。"""

    def __init__(self, code: str, message: str, errors: Mapping[str, str] | None = None, **extra: Any) -> None:
        self.code = code
        self.message = message
        self.errors: dict[str, str] = dict(errors or {})
        self.extra: dict[str, Any] = extra
        super().__init__(message)


@dataclass(frozen=True)
class PromptChange:
    """機器のプロンプトのパターンの前と後（保護された設定）。"""

    device: str
    before: LoginPrompts
    after: LoginPrompts
    # REQ-34：フォルダのプロンプトのパターンでは、before・after は「そのフォルダで今効く形・変えたあとに効く形」（引き継ぎを計算した値）。
    # どこの形が効くか（出所）と、効く形が変わる機器を添える（確認ダイアログ・端末の確認が見せる）
    before_source: str = ""
    after_source: str = ""
    devices: tuple[str, ...] = ()


Path = tuple[str, ...]


@dataclass(frozen=True)
class FolderSettingsChange:
    """REQ-98：AI から頼まれた「フォルダを中身ごと消す」・その戻しで、フォルダの保護された設定（LLM の許可・承認必須・自動許可・許可リスト・AI のシェル・案件・聞く形のうち、
    「引き継ぐ」以外の値のもの）が消える・戻る印。画面と CLI の操作は、この欄を作らない（確認の窓が出る・出ないは変わらない）。

    ``items`` は見せる（設定の名前, 値）。``restored`` が真なら戻す側（フォルダを元の形で戻す）。``saved`` は戻すときだけ：消す前に保存した値（監査ログで確かめ済みの値）で、
    戻すときに「引き継ぐ」に戻す記録の後に、この値へ戻す記録を書くための（設定の名前, 値）。"""

    path: Path
    items: tuple[tuple[str, Any], ...] = ()
    restored: bool = False
    saved: tuple[tuple[str, Any], ...] = ()


@dataclass(frozen=True)
class EditChange:
    """何が起きたかの記述。名前の対応は（古い, 新しい）。"""

    added: tuple[str, ...] = ()  # 足した機器（複製を含む）
    removed: tuple[str, ...] = ()  # 消した機器
    renamed: tuple[tuple[str, str], ...] = ()  # 名前を変えた機器（古い→新しい）
    moved: tuple[tuple[str, Path, Path], ...] = ()  # 移した機器（移した後の名前, 元のフォルダ, 移す先）
    edited: tuple[tuple[str, str | None], ...] = ()  # 自分の欄を直した・消した機器（古い名前, 新しい名前。消したときは None）
    folders_added: tuple[Path, ...] = ()
    folders_removed: tuple[Path, ...] = ()
    folders_renamed: tuple[tuple[Path, Path], ...] = ()  # フォルダのパスの対応（下のフォルダを含む。古い→新しい）
    # REQ-30：フォルダを別のフォルダの中（か最上位）へ移した。パスの対応（下のフォルダを含む。先頭が移したフォルダ自身。古い→新しい）。
    # 中の機器は ``moved``（と ``edited``）にも入る
    folders_moved: tuple[tuple[Path, Path], ...] = ()
    prompts: tuple[PromptChange, ...] = ()  # プロンプトのパターンが変わった機器
    jump_rewritten: tuple[str, ...] = ()  # 踏み台の名前を書き換えた機器
    # REQ-34：フォルダのプロンプトのパターンが変わった（フォルダのパス, 前, 後）。前・後が None なら「親を引き継ぐ」
    folder_prompts: tuple[tuple[Path, LoginPrompts | None, LoginPrompts | None], ...] = ()
    # REQ-98：AI から頼まれた、中身ごとのフォルダの削除・その戻しだけが作る欄（画面・CLI の直しは作らない）
    folder_settings: tuple[FolderSettingsChange, ...] = ()
    # 戻した機器のうち、消す前の置き場所が「確かめ待ち」だったもの（機器の名前, 消す前に保存した置き場所の値。記録が無かったときは None）。
    # ``added`` には入れない（足した機器の置き場所の記録は、確かめ済みにしてしまうため）。消す前に保存した値へ戻す記録だけを書く
    restored_devices: tuple[tuple[str, Any], ...] = ()
    # 機器一覧の取り込み（TSV など）だけが付ける：（足した機器の数, 作ったフォルダの数, 変えた既存の機器の数, 中身が同じで飛ばした数）。監査ログの devices_imported になる
    imported: tuple[int, int, int, int] | None = None

    @property
    def empty(self) -> bool:
        return not any((self.added, self.removed, self.renamed, self.moved, self.edited, self.folders_added,
                        self.folders_removed, self.folders_renamed, self.folders_moved, self.prompts, self.jump_rewritten,
                        self.folder_prompts, self.folder_settings, self.restored_devices))


@dataclass(frozen=True)
class EditResult:
    devices: DeviceList  # 直した後の写し（元は直さない）
    change: EditChange = field(default_factory=EditChange)


def _copy(devices: DeviceList) -> DeviceList:
    return DeviceList(roots=copy.deepcopy(devices.roots), devices=list(devices.devices))


# ---- 機器の欄 ----
def device_to_raw(device: Device) -> dict[str, Any]:
    """機器を、画面が扱う欄の値にする（真偽・数はそのまま、並びは文字の並び）。"""
    return {
        "name": device.name, "host": device.host, "kind": device.kind, "port": device.port,
        "username": device.username or "", "encoding": device.encoding, "hostname": device.hostname or "",
        "folder": model.folder_text(device.folder), "key_file": device.key_file or "",
        "jump_hosts": list(device.jump_hosts), "keepalive": device.keepalive, "legacy_ssh": device.legacy_ssh,
        "data_bits": device.data_bits, "parity": device.parity, "stop_bits": device.stop_bits,
        "flow_control": device.flow_control, "dtr": device.dtr, "rts": device.rts, "enter": device.enter,
        "backspace": device.backspace, "no_resize_notice": no_resize_notice_text(device.no_resize_notice),
        "shell": device.shell, "no_marker": device.no_marker, "platform": device.platform,
        "credential": device.credential or "",
        "login_username": list(device.login_prompts.username), "login_password": list(device.login_prompts.password),
        "hop_vrf": device.hop_vrf or "", "hop_source": device.hop_source or "",
    }


def no_resize_notice_text(value: bool | None) -> str:
    """画面の選ぶ欄の値：\"\"（全体の設定に従う）・\"true\"（通知しない）・\"false\"（通知する）。"""
    return "" if value is None else ("true" if value else "false")


@dataclass(frozen=True)
class NewDeviceDefaults:
    """新しい機器の最初の値（REQ-60）：文字コード・Enter の改行・BS/DEL・レガシーSSH。config.toml の ``[comfort] default_*`` から作る
    （safety/protected/operations.py の ``new_device_defaults``）。渡さなければ、コードの固定値（今までと同じ）。
    作った後の機器の値は、これを変えても変わらない（機器の値は devices.json にある）。"""

    encoding: str = model.DEFAULT_ENCODING
    enter: str = model.DEFAULT_ENTER
    backspace: str = model.DEFAULT_BACKSPACE
    legacy_ssh: bool = False


def new_device_raw(devices: DeviceList, defaults: NewDeviceDefaults | None = None) -> dict[str, Any]:
    """新しい機器の既定の欄の値（名前とホストは空。フォルダは木の最初のフォルダ。
    最初から置いてある「シリアル」は選ばない。ほかに無ければ空で、画面が新しいフォルダを作ってもらう）。文字コード・Enter の改行・BS/DEL・レガシーSSH は
    ``defaults``（無ければ固定値）。レガシーSSH は SSH の機器のときだけ効く（保存のとき、Telnet・シリアルではオフになる）。"""
    first = next((path for path in devices.folder_paths() if path[0] != serial_folder.SERIAL_FOLDER_NAME), None)
    d = defaults or NewDeviceDefaults()
    return {
        "name": "", "host": "", "kind": KIND_SSH, "port": model.DEFAULT_PORTS[KIND_SSH], "username": "",
        "encoding": d.encoding, "hostname": "", "folder": model.folder_text(first) if first else "",
        "key_file": "", "jump_hosts": [], "keepalive": model.DEFAULT_KEEPALIVE, "legacy_ssh": d.legacy_ssh,
        "data_bits": model.DEFAULT_DATA_BITS, "parity": model.DEFAULT_PARITY, "stop_bits": model.DEFAULT_STOP_BITS,
        "flow_control": model.DEFAULT_FLOW_CONTROL, "dtr": True, "rts": True, "enter": d.enter,
        "backspace": d.backspace, "no_resize_notice": "", "shell": model.DEFAULT_SHELL, "no_marker": False,
        "platform": model.DEFAULT_PLATFORM, "credential": "", "login_username": [], "login_password": [],
        "hop_vrf": "", "hop_source": "",
    }


def device_to_raw_kind_default() -> str:
    """新しい機器の最初の接続方式（``new_device_raw`` と同じ）。"""
    return KIND_SSH


def _text(value: object, label: str) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise FieldError(f"{label}は文字で入力してください")
    return value


def _int_or_text(value: object, label: str, parse: Any) -> Any:
    if isinstance(value, bool):
        raise FieldError(f"{label}は整数にしてください")
    if isinstance(value, int):
        return value
    return parse(_text(value, label))


def _bool_value(value: object, label: str, parse: Any) -> bool:
    if isinstance(value, bool):
        return value
    return parse(_text(value, label))


def _tri_state(value: object, label: str) -> bool | None:
    """None・\"\"（全体の設定に従う）・真偽・\"true\"/\"false\" などの文字を、None・True・False にする。"""
    if value is None or isinstance(value, bool):
        return model.check_no_resize_notice(value)
    return model.parse_no_resize_notice_text(_text(value, label))


def _lines(value: object, label: str) -> tuple[str, ...]:
    """1行に1つ。空の行（空白だけの行）は読み飛ばす。並びで渡されたらそのまま。"""
    if value is None:
        return ()
    if isinstance(value, str):
        return tuple(line for line in value.replace("\r\n", "\n").replace("\r", "\n").split("\n") if line.strip())
    if isinstance(value, (list, tuple)) and all(isinstance(item, str) for item in value):
        return tuple(value)
    raise FieldError(f"{label}は文字の並びにしてください")


def parse_device(raw: Mapping[str, object], devices: DeviceList, *, original: str | None = None,
                 base: Device | None = None, defaults: NewDeviceDefaults | None = None) -> Device:
    """画面の入力から機器を作る。誤りは欄ごとに集めて ``EditError``（``code`` は invalid_input）。
    ``raw`` に無い欄は ``base``（直す元の機器）の値、``base`` が無ければ新しい機器の既定の値（``defaults`` で文字コード・Enter の改行・
    BS/DEL・レガシーSSH の最初の値を渡せる。``base`` があるときは使わない）。``original`` は直す元の機器の名前（名前の重なりの確認から除く）。"""
    errors: dict[str, str] = {}
    unknown = [key for key in raw if key not in FIELD_NAMES]
    for key in unknown:
        errors[str(key)] = "は知らない欄です"
    merged = {**(device_to_raw(base) if base is not None else new_device_raw(devices, defaults)), **{k: v for k, v in raw.items() if k in FIELD_NAMES}}

    def take(key: str, build: Any) -> Any:
        try:
            return build()
        except FieldError as exc:
            errors[key] = str(exc)
            return None

    kind = take("kind", lambda: model.check_kind(_text(merged["kind"], "接続方式")))
    ssh = kind == KIND_SSH
    serial = kind == KIND_SERIAL
    # 接続方式だけを変えたとき、ポート（シリアルは速度）が前の方式の既定のままなら、新しい方式の既定にする（telnet でポート 22・シリアルで速度 22 にならないように）
    old_kind = base.kind if base is not None else device_to_raw_kind_default()
    if kind is not None and kind != old_kind and str(merged["port"]).strip() == str(model.DEFAULT_PORTS[old_kind]):
        merged["port"] = model.DEFAULT_PORTS[kind]

    def dep(key: str, build: Any) -> Any:
        """接続方式に頼る欄。接続方式が読めないときは確認しない（接続方式の誤りだけを返す）。"""
        return take(key, build) if kind is not None else None

    name = take("name", lambda: model.check_device_name(_text(merged["name"], "機器名"), strict=True))
    if name is not None:
        key = model.name_key(name)
        for other in devices.devices:
            if model.name_key(other.name) == key and (original is None or model.name_key(original) != key):
                errors["name"] = "同じ名前の機器があります（大文字・小文字は区別しません）"
                break
    host = dep("host", lambda: model.check_host(kind, _text(merged["host"], "ホスト"), strict=True))
    port = dep("port", lambda: model.check_port(kind, _int_or_text(merged["port"], "ポート", model.parse_port_text)))
    username = take("username", lambda: model.check_username(_text(merged["username"], "ユーザー名"), strict=True))
    encoding = take("encoding", lambda: model.check_encoding(_text(merged["encoding"], "文字コード")))
    hostname = take("hostname", lambda: model.check_hostname(_text(merged["hostname"], "プロンプトのホスト名"), strict=True))
    folder = take("folder", lambda: model.parse_folder_path(_text(merged["folder"], "フォルダ"), strict=True))
    if folder is not None and devices.chain(folder) is None:
        errors["folder"] = "そのフォルダは機器一覧にありません"
        folder = None

    key_file = None
    jump_hosts: tuple[str, ...] = ()
    legacy_ssh = False
    if ssh:  # SSH の欄。方式に合わないときは既定に戻す（画面ではその欄を隠す）
        key_file = take("key_file", lambda: model.check_key_file(kind, _text(merged["key_file"], "秘密鍵ファイル").strip() or None))
        raw_jumps = merged["jump_hosts"]
        jump_hosts = take("jump_hosts", lambda: model.check_jump_hosts(
            kind, list(model.parse_jump_hosts_text(raw_jumps)) if isinstance(raw_jumps, str) else _jump_list(raw_jumps),
            name)) or ()
        legacy_ssh = take("legacy_ssh", lambda: model.check_legacy_ssh(
            kind, _bool_value(merged["legacy_ssh"], "レガシーSSH", lambda t: model.parse_bool_text(t, "レガシーSSH"))))
        legacy_ssh = bool(legacy_ssh)
    keepalive = take("keepalive", lambda: model.check_keepalive(
        _int_or_text(merged["keepalive"], "キープアライブ", model.parse_keepalive_text)))

    data_bits, parity, stop_bits = model.DEFAULT_DATA_BITS, model.DEFAULT_PARITY, model.DEFAULT_STOP_BITS
    flow_control, dtr, rts = model.DEFAULT_FLOW_CONTROL, True, True
    if serial:
        data_bits = take("data_bits", lambda: model.check_data_bits(
            kind, _int_or_text(merged["data_bits"], "データビット", model.parse_data_bits_text)))
        parity = take("parity", lambda: model.check_parity(kind, model.parse_parity_text(_text(merged["parity"], "パリティ"))))
        stop_bits = take("stop_bits", lambda: model.check_stop_bits(
            kind, _int_or_text(merged["stop_bits"], "ストップビット", model.parse_stop_bits_text)))
        flow_control = take("flow_control", lambda: model.check_flow_control(
            kind, model.parse_flow_control_text(_text(merged["flow_control"], "フロー制御"))))
        dtr = take("dtr", lambda: model.check_line_state(
            kind, "DTR", _bool_value(merged["dtr"], "DTR", lambda t: model.parse_on_off_text(t, "DTR"))))
        rts = take("rts", lambda: model.check_line_state(
            kind, "RTS", _bool_value(merged["rts"], "RTS", lambda t: model.parse_on_off_text(t, "RTS"))))
        if flow_control is not None and rts is not None:
            take("rts", lambda: model.check_rts_with_flow(flow_control, rts))

    enter = take("enter", lambda: model.parse_enter_text(_text(merged["enter"], "Enter送信コード")))
    backspace = take("backspace", lambda: model.parse_backspace_text(_text(merged["backspace"], "Backspace")))
    no_resize_notice = take("no_resize_notice", lambda: _tri_state(merged["no_resize_notice"], "ウィンドウサイズを通知しない"))
    shell = take("shell", lambda: model.parse_shell_text(_text(merged["shell"], "シェルの種類")))
    no_marker = take("no_marker", lambda: _bool_value(
        merged["no_marker"], "終了マーカーを使わない", lambda t: model.parse_bool_text(t, "終了マーカーを使わない")))
    platform = take("platform", lambda: model.parse_platform_text(_text(merged["platform"], "機種")))
    credential = take("credential", lambda: model.check_credential_ref(merged["credential"]))
    prompt_user = take("login_username", lambda: model.check_login_pattern_list(
        _lines(merged["login_username"], "ユーザー名プロンプトのパターン"), "ユーザー名プロンプトのパターン"))
    prompt_pass = take("login_password", lambda: model.check_login_pattern_list(
        _lines(merged["login_password"], "パスワードプロンプトのパターン"), "パスワードプロンプトのパターン"))

    hop_vrf = take("hop_vrf", lambda: model.check_hop_vrf(_text(merged["hop_vrf"], "乗り込むときの VRF")))
    hop_source = take("hop_source", lambda: model.check_hop_source(_text(merged["hop_source"], "乗り込むときの送り元")))

    if errors:
        raise EditError("invalid_input", "入力に誤りがあります。欄ごとの理由を確認してください", errors)
    assert name is not None and kind is not None and host is not None and folder is not None
    return Device(
        name=name, host=host, kind=kind, port=port, username=username, encoding=encoding, hostname=hostname,
        folder=folder, key_file=key_file, jump_hosts=jump_hosts, keepalive=keepalive, legacy_ssh=legacy_ssh,
        data_bits=data_bits, parity=parity, stop_bits=stop_bits, flow_control=flow_control, dtr=dtr, rts=rts,
        enter=enter, backspace=backspace, no_resize_notice=no_resize_notice, shell=shell, no_marker=no_marker, platform=platform, credential=credential,
        login_prompts=LoginPrompts(prompt_user or (), prompt_pass or ()), hop_vrf=hop_vrf, hop_source=hop_source)


def _jump_list(value: object) -> list[object]:
    if isinstance(value, str) or not isinstance(value, (list, tuple)):
        raise FieldError("踏み台は名前の並びにしてください")
    return list(value)


def _index(devices: DeviceList, name: str) -> int | None:
    key = model.name_key(name)
    return next((i for i, device in enumerate(devices.devices) if model.name_key(device.name) == key), None)


def _checked(devices: DeviceList) -> DeviceList:
    try:
        model.check_device_list(devices)
    except FieldError as exc:  # 欄の確認を通ったあとは起きないはずの整合の誤り
        raise EditError("invalid_input", str(exc)) from None
    return devices


# ---- 機器の操作 ----
def add_device(devices: DeviceList, raw: Mapping[str, object], defaults: NewDeviceDefaults | None = None) -> EditResult:
    """機器を足す。``raw`` に無い欄は新しい機器の最初の値（``defaults`` があれば、文字コード・Enter の改行・BS/DEL・レガシーSSH はそれ）。"""
    device = parse_device(raw, devices, defaults=defaults)
    new = _copy(devices)
    new.devices.append(device)
    prompts = (PromptChange(device.name, LoginPrompts(), device.login_prompts),) if device.login_prompts else ()
    return EditResult(_checked(new), EditChange(added=(device.name,), prompts=prompts))


def update_device(devices: DeviceList, original: str, raw: Mapping[str, object]) -> EditResult:
    """機器を直す（名前を変える・フォルダを移す、を含む）。``raw`` に無い欄は今の値のまま。"""
    index = _index(devices, original)
    if index is None:
        raise EditError("not_found", "その機器が機器一覧にありません（一覧を読み直してください）")
    old = devices.devices[index]
    device = parse_device(raw, devices, original=old.name, base=old)
    if device == old:
        return EditResult(_copy(devices))
    new = _copy(devices)
    new.devices[index] = device
    renamed: tuple[tuple[str, str], ...] = ()
    rewritten: list[str] = []
    if device.name != old.name:
        renamed = ((old.name, device.name),)
        _rewrite_jumps(new, old.name, device.name, rewritten)
    moved = ((device.name, old.folder, device.folder),) if device.folder != old.folder else ()
    prompts = ((PromptChange(device.name, old.login_prompts, device.login_prompts),)
               if device.login_prompts != old.login_prompts else ())
    return EditResult(_checked(new), EditChange(renamed=renamed, moved=moved, edited=((old.name, device.name),),
                                                prompts=prompts, jump_rewritten=tuple(rewritten)))


def _rewrite_jumps(devices: DeviceList, old_name: str, new_name: str, rewritten: list[str]) -> None:
    key = model.name_key(old_name)
    for i, device in enumerate(devices.devices):
        if any(model.name_key(jump) == key for jump in device.jump_hosts):
            devices.devices[i] = replace(device, jump_hosts=tuple(
                new_name if model.name_key(jump) == key else jump for jump in device.jump_hosts))
            rewritten.append(devices.devices[i].name)


def jump_users(devices: DeviceList, name: str) -> tuple[str, ...]:
    """その機器を踏み台に使っている機器の名前。"""
    key = model.name_key(name)
    return tuple(device.name for device in devices.devices
                 if model.name_key(device.name) != key and any(model.name_key(jump) == key for jump in device.jump_hosts))


def remove_device(devices: DeviceList, name: str) -> EditResult:
    index = _index(devices, name)
    if index is None:
        raise EditError("not_found", "その機器が機器一覧にありません（一覧を読み直してください）")
    old = devices.devices[index]
    users = jump_users(devices, old.name)
    if users:
        raise EditError(
            "in_use",
            f"機器「{old.name}」は次の機器の踏み台に指定されているため削除できません：{'、'.join(users)}。"
            "先に踏み台の設定を変更してください（外すと、踏み台を経由せず直接接続することになるため、自動では外しません）",
            used_by=list(users))
    new = _copy(devices)
    del new.devices[index]
    prompts = (PromptChange(old.name, old.login_prompts, LoginPrompts()),) if old.login_prompts else ()
    return EditResult(_checked(new), EditChange(removed=(old.name,), edited=((old.name, None),), prompts=prompts))


def duplicate_device(devices: DeviceList, name: str, new_name: str) -> EditResult:
    """選んだ機器の欄をすべて写し、名前だけを新しい名前にして、同じフォルダに足す。"""
    index = _index(devices, name)
    if index is None:
        raise EditError("not_found", "その機器が機器一覧にありません（一覧を読み直してください）")
    source = devices.devices[index]
    if not isinstance(new_name, str):
        raise EditError("invalid_input", "新しい名前は文字で渡してください", {"name": "は文字で入力してください"})
    raw = {**device_to_raw(source), "name": new_name}
    device = parse_device(raw, devices, base=source)
    new = _copy(devices)
    new.devices.append(device)
    prompts = (PromptChange(device.name, LoginPrompts(), device.login_prompts),) if device.login_prompts else ()
    return EditResult(_checked(new), EditChange(added=(device.name,), prompts=prompts))


# ---- フォルダの操作 ----
def _refuse_fixed(path: Sequence[str]) -> None:
    """「シリアル」フォルダ（REQ-80）の名前の変更・削除・移動は断る。"""
    if serial_folder.is_serial_folder(path):
        raise EditError("serial_folder_fixed", serial_folder.FIXED_TEXT)


def _folder_name_error(exc: FieldError) -> EditError:
    return EditError("invalid_input", str(exc), {"name": str(exc)})


def add_folder(devices: DeviceList, parent: Sequence[str], name: str) -> EditResult:
    """親のフォルダ（空のパスは最上位）に足す。保護された設定はすべて「親を引き継ぐ」。"""
    if not isinstance(name, str):
        raise EditError("invalid_input", "フォルダの名前は文字で渡してください", {"name": "は文字で入力してください"})
    try:
        folder_name = model.check_folder_name(name, strict=True)
    except FieldError as exc:
        raise _folder_name_error(exc) from None
    parent_path = tuple(parent)
    new = _copy(devices)
    if parent_path:
        holder = new.folder(parent_path)
        if holder is None:
            raise EditError("not_found", "親のフォルダが機器一覧にありません（一覧を読み直してください）")
        siblings = holder.children
    else:
        siblings = new.roots
    if any(model.folder_name_key(sibling.name) == model.folder_name_key(folder_name) for sibling in siblings):
        raise EditError("duplicate", "同じフォルダの中に、同じ名前のフォルダがあります", {"name": "同じ名前のフォルダがあります"})
    siblings.append(Folder(folder_name))  # 許可・承認必須・自動許可・プロンプトのパターンは、すべて「親を引き継ぐ」
    return EditResult(_checked(new), EditChange(folders_added=((*parent_path, folder_name),)))


def rename_folder(devices: DeviceList, path: Sequence[str], new_name: str) -> EditResult:
    """フォルダの名前を変える。下のフォルダと、中の機器のフォルダの欄も新しい名前に直す。"""
    old_path = tuple(path)
    if not isinstance(new_name, str):
        raise EditError("invalid_input", "フォルダの名前は文字で渡してください", {"name": "は文字で入力してください"})
    try:
        folder_name = model.check_folder_name(new_name, strict=True)
    except FieldError as exc:
        raise _folder_name_error(exc) from None
    if devices.folder(old_path) is None:
        raise EditError("not_found", "そのフォルダが機器一覧にありません（一覧を読み直してください）")
    _refuse_fixed(old_path)
    if folder_name == old_path[-1]:
        return EditResult(_copy(devices))
    new = _copy(devices)
    folder = new.folder(old_path)
    assert folder is not None
    parent = new.folder(old_path[:-1]) if len(old_path) > 1 else None
    siblings = parent.children if parent is not None else new.roots
    if any(sibling is not folder and model.folder_name_key(sibling.name) == model.folder_name_key(folder_name) for sibling in siblings):
        raise EditError("duplicate", "同じフォルダの中に、同じ名前のフォルダがあります", {"name": "同じ名前のフォルダがあります"})
    new_path = (*old_path[:-1], folder_name)
    pairs = tuple((sub, (*new_path, *sub[len(old_path):])) for sub in devices.folder_paths() if sub[: len(old_path)] == old_path)
    folder.name = folder_name
    for i, device in enumerate(new.devices):
        if device.folder[: len(old_path)] == old_path:
            new.devices[i] = replace(device, folder=(*new_path, *device.folder[len(old_path):]))
    return EditResult(_checked(new), EditChange(folders_renamed=pairs))


def move_folder(devices: DeviceList, path: Sequence[str], new_parent: Sequence[str]) -> EditResult:
    """フォルダを別のフォルダの中（``new_parent`` が空なら最上位）へ移す（REQ-30）。下のフォルダ・中の機器・登録コマンドごと移り、
    中の機器のフォルダの欄も新しいパスに直す。自分自身と自分の下のフォルダへは入れない。移す先に同じ名前のフォルダがあれば断る。
    今の親へ移すだけなら何も変えない（空の ``EditChange``）。"""
    old_path = tuple(path)
    parent_path = tuple(new_parent)
    if not old_path or devices.folder(old_path) is None:
        raise EditError("not_found", "そのフォルダが機器一覧にありません（一覧を読み直してください）")
    if parent_path and devices.folder(parent_path) is None:
        raise EditError("not_found", "移す先のフォルダが機器一覧にありません（一覧を読み直してください）")
    _refuse_fixed(old_path)  # 別のフォルダの下へ動くと、いちばん上の階のフォルダでなくなる（今の親へ落とすだけの動きも、動かせないものとして断る）
    if parent_path[: len(old_path)] == old_path:
        raise EditError("invalid_input", "フォルダは、自分自身と自分の下のフォルダには入れられません")
    if parent_path == old_path[:-1]:
        return EditResult(_copy(devices))  # 今の親のフォルダへ落とした（何もしない）
    new = _copy(devices)
    moving = new.folder(old_path)
    assert moving is not None
    target_siblings = new.folder(parent_path).children if parent_path else new.roots  # type: ignore[union-attr]
    if any(model.folder_name_key(sibling.name) == model.folder_name_key(old_path[-1]) for sibling in target_siblings):
        raise EditError("duplicate", "移す先に、同じ名前のフォルダがあります", {"name": "同じ名前のフォルダがあります"})
    old_parent = new.folder(old_path[:-1]) if len(old_path) > 1 else None
    old_siblings = old_parent.children if old_parent is not None else new.roots
    old_siblings[:] = [sibling for sibling in old_siblings if sibling is not moving]
    target_siblings.append(moving)
    new_path = (*parent_path, old_path[-1])
    pairs = tuple((sub, (*new_path, *sub[len(old_path):])) for sub in devices.folder_paths() if sub[: len(old_path)] == old_path)
    moved: list[tuple[str, Path, Path]] = []
    for i, device in enumerate(new.devices):
        if device.folder[: len(old_path)] == old_path:
            target = (*new_path, *device.folder[len(old_path):])
            new.devices[i] = replace(device, folder=target)
            moved.append((device.name, device.folder, target))
    return EditResult(_checked(new), EditChange(moved=tuple(moved), edited=tuple((name, name) for name, _, _ in moved),
                                                folders_moved=pairs))


def set_folder_prompts(devices: DeviceList, path: Sequence[str], prompts: LoginPrompts | None) -> EditResult:
    """フォルダの自動ログインのプロンプトのパターン（保護された設定。REQ-34）を、``prompts``（None なら「親を引き継ぐ」）にする。
    今と同じなら何も変えない。確認は機器のプロンプトのパターンと同じ（20個まで・200文字まで・どの行にも当たる形は断る）。"""
    target = tuple(path)
    folder = devices.folder(target)
    if folder is None:
        raise EditError("not_found", "そのフォルダが機器一覧にありません（一覧を読み直してください）")
    if prompts is not None:
        try:
            model.check_login_prompts(prompts)
        except FieldError as exc:
            raise EditError("invalid_input", str(exc), {"login_prompts": str(exc)}) from None
    if folder.login_prompts == prompts:
        return EditResult(_copy(devices))
    new = _copy(devices)
    changed = new.folder(target)
    assert changed is not None
    changed.login_prompts = prompts
    return EditResult(_checked(new), EditChange(folder_prompts=((target, folder.login_prompts, prompts),)))


def folder_contents(devices: DeviceList, path: Sequence[str]) -> tuple[int, int]:
    """そのフォルダの下にある（機器の数, フォルダの数）。下のフォルダの中の機器も数える。"""
    prefix = tuple(path)
    device_count = sum(1 for device in devices.devices if device.folder[: len(prefix)] == prefix)
    folder_count = sum(1 for sub in devices.folder_paths() if sub[: len(prefix)] == prefix and sub != prefix)
    return device_count, folder_count


def remove_folder(devices: DeviceList, path: Sequence[str]) -> EditResult:
    """フォルダを消す。中に機器かフォルダがあれば消せない（何が残っているかを返す）。登録コマンドは、フォルダと一緒に消える。"""
    target = tuple(path)
    folder = devices.folder(target)
    if folder is None:
        raise EditError("not_found", "そのフォルダが機器一覧にありません（一覧を読み直してください）")
    _refuse_fixed(target)
    device_count, folder_count = folder_contents(devices, target)
    if device_count or folder_count:
        raise EditError(
            "not_empty",
            f"フォルダ「{model.folder_text(target)}」の中に、機器が {device_count} 台・フォルダが {folder_count} 個あるため削除できません。"
            "先に中を空にしてください",
            devices=device_count, folders=folder_count)
    new = _copy(devices)
    parent = new.folder(target[:-1]) if len(target) > 1 else None
    siblings = parent.children if parent is not None else new.roots
    siblings[:] = [sibling for sibling in siblings if sibling.name != target[-1]]
    return EditResult(_checked(new), EditChange(folders_removed=(target,)))


# ---- REQ-98：AI から頼まれた、中身ごとのフォルダの削除と、その戻し（AI の流れからだけ呼ぶ。画面の ``remove_folder`` は、中身があれば今までどおり断る）----
def folder_tree_paths(devices: DeviceList, path: Sequence[str]) -> tuple[Path, ...]:
    """そのフォルダと、下のすべてのフォルダのパス（深いフォルダが先）。"""
    prefix = tuple(path)
    return tuple(sorted((sub for sub in devices.folder_paths() if sub[: len(prefix)] == prefix), key=lambda item: (-len(item), item)))


def devices_in_folder(devices: DeviceList, path: Sequence[str]) -> tuple[Device, ...]:
    """そのフォルダの下（下のフォルダの中も含む）にある機器。"""
    prefix = tuple(path)
    return tuple(device for device in devices.devices if device.folder[: len(prefix)] == prefix)


def remove_folder_tree(devices: DeviceList, path: Sequence[str]) -> EditResult:
    """フォルダを、中の機器・下のフォルダ・登録コマンドごと消す（人が確かめた後だけ。画面のフォルダ削除の決まりへの、AI 経由でだけの例外）。
    「シリアル」フォルダは断る。中の機器が、外の機器の踏み台に使われているときも断る（画面の機器の削除と同じ文）。
    消す順は、中の機器 → 下のフォルダ（深い方から）→ そのフォルダ。登録コマンドはフォルダと一緒に消える。"""
    target = tuple(path)
    if not target or devices.folder(target) is None:
        raise EditError("not_found", "そのフォルダが機器一覧にありません（一覧を読み直してください）")
    _refuse_fixed(target)
    inside = devices_in_folder(devices, target)
    inside_keys = {model.name_key(device.name) for device in inside}
    for device in inside:
        users = tuple(user for user in jump_users(devices, device.name) if model.name_key(user) not in inside_keys)
        if users:
            raise EditError(
                "in_use",
                f"機器「{device.name}」は次の機器の踏み台に指定されているため削除できません：{'、'.join(users)}。"
                "先に踏み台の設定を変更してください（外すと、踏み台を経由せず直接接続することになるため、自動では外しません）",
                used_by=list(users))
    new = _copy(devices)
    new.devices[:] = [device for device in new.devices if model.name_key(device.name) not in inside_keys]
    parent = new.folder(target[:-1]) if len(target) > 1 else None
    siblings = parent.children if parent is not None else new.roots
    siblings[:] = [sibling for sibling in siblings if sibling.name != target[-1]]
    prompts = tuple(PromptChange(device.name, device.login_prompts, LoginPrompts()) for device in inside if device.login_prompts)
    change = EditChange(removed=tuple(device.name for device in inside), edited=tuple((device.name, None) for device in inside), prompts=prompts,
                        folders_removed=folder_tree_paths(devices, target))
    return EditResult(_checked(new), change)


def restore_folder_tree(devices: DeviceList, parent: Sequence[str], tree: Folder) -> EditResult:
    """消したフォルダを、設定・登録コマンド・下のフォルダごと、元の親の下へ戻す（機器は ``restore_devices`` が戻す）。
    親のフォルダが無い・同じ名前のフォルダが既にあるときは断る。"""
    parent_path = tuple(parent)
    new = _copy(devices)
    if parent_path:
        holder = new.folder(parent_path)
        if holder is None:
            raise EditError("not_found", "親のフォルダが機器一覧にありません（一覧を読み直してください）")
        siblings = holder.children
    else:
        siblings = new.roots
    if any(model.folder_name_key(sibling.name) == model.folder_name_key(tree.name) for sibling in siblings):
        raise EditError("duplicate", "同じフォルダの中に、同じ名前のフォルダがあります", {"name": "同じフォルダの中に、同じ名前のフォルダがあります"})
    holder_copy = copy.deepcopy(tree)
    siblings.append(holder_copy)
    scratch = DeviceList(roots=[holder_copy], devices=[])
    added = tuple((*parent_path, *sub) for sub in sorted(scratch.folder_paths(), key=lambda item: (len(item), item)))
    return EditResult(_checked(new), EditChange(folders_added=added))


def restore_devices(devices: DeviceList, items: Sequence[Device]) -> EditResult:
    """消した機器を、全部の欄を元のまま、元のフォルダへ戻す。同じ名前の機器が既にある・フォルダが無いときは断る。"""
    new = _copy(devices)
    added: list[str] = []
    prompts: list[PromptChange] = []
    for device in items:
        if any(model.name_key(other.name) == model.name_key(device.name) for other in new.devices):
            raise EditError("duplicate", f"同じ名前の機器があります：{device.name}（大文字・小文字は区別しません）", {"name": "同じ名前の機器があります"})
        if new.chain(device.folder) is None:
            raise EditError("not_found", f"機器「{device.name}」のフォルダが機器一覧にありません：{model.folder_text(device.folder)}")
        new.devices.append(device)
        added.append(device.name)
        if device.login_prompts:
            prompts.append(PromptChange(device.name, LoginPrompts(), device.login_prompts))
    return EditResult(_checked(new), EditChange(added=tuple(added), prompts=tuple(prompts)))
