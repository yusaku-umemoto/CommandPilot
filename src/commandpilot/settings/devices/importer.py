"""TSV・Excel から機器を取り込む（claude-judgments 12・13・45、ADR-0005 決定3・4）。

計画を作る処理（``plan_import``。何も書かない）と、書く処理（``run_import``）に分ける。

- 全部の行を先に確認、1行でもエラーがあれば何も書かない
- フォルダの列は ``東京/本社/コア`` の形。無いフォルダは作る。作るフォルダは許可も承認必須も「引き継ぐ」
  （最上位に作れば、効く値は「許可なし」と「承認必須4つともオン」）。**今あるフォルダの許可・承認必須には触れない**
- 列が空なら ``--folder`` のフォルダに入れる。両方空ならその行はエラー
- 同じ名前（大文字小文字は区別しない）の機器が既にあるとき：中身が同じなら飛ばす。違えば変えずに「既にある」と出す。
  **別のフォルダへの移動は取り込みでは行わない**（移動は保護された設定を変えるのと同じ扱い。claude-judgments 45）。
  どちらもエラーにはしない
- 作るフォルダは、実際に足す機器が使うものだけ
- 終了コード：0 書いた（または dry-run で問題なし）／2 エラーがあって書かなかった（読めない devices.json・開けないファイルも 2）

REQ-78：UnisonPilot の台帳（CSV。見出しの組み合わせで見分ける。settings/devices/ledger.py）も読む。
- 台帳の行を CommandPilot の行に直して、今の1行の確かめ（``_device_of``）に通す。確かめ・既定・重なり・既にある機器の扱いは同じ
- 取り込まない行（console・踏み台・機種が分からない）は、理由を出して取り込まず、残りの行は取り込む（エラーにしない）。
  形式の誤り（ポート番号の誤りなど）は今までどおりエラーで、全体を止める
- 機種が分からない行は、``platforms``（行の番号 → 機種。画面だけが渡す）で選ばれたときだけ、その機種で取り込む
- 足りない認証情報（CommandPilot に同じ名前が無い）は確認に出すだけで、取り込みは止めない
- ledger_group → フォルダ：取り込む先の下にコードの名前のフォルダ。unclassified（と空）は取り込む先そのもの
"""

from __future__ import annotations

import copy
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Final

from commandpilot.settings.credentials.naming import ref_key
from commandpilot.settings.devices import ledger as ledger_mod, model
from commandpilot.settings.devices.editing import NewDeviceDefaults
from commandpilot.settings.devices.model import Device, DeviceList, FieldError, Folder
from commandpilot.settings.devices.store import DevicesFileError, devices_path, load_devices, save_devices
from commandpilot.settings.devices.table import (
    COL_BACKSPACE,
    COL_CREDENTIAL,
    COL_DATA_BITS,
    COL_DTR,
    COL_ENTER,
    COL_ENCODING,
    COL_FLOW_CONTROL,
    COL_FOLDER,
    COL_HOST,
    COL_HOSTNAME,
    COL_JUMP_HOSTS,
    COL_KEEPALIVE,
    COL_HOP_SOURCE,
    COL_HOP_VRF,
    COL_KEY_FILE,
    COL_KIND,
    COL_LEGACY_SSH,
    COL_NAME,
    COL_NO_MARKER,
    COL_NO_RESIZE_NOTICE,
    COL_SHELL,
    COL_PARITY,
    COL_PLATFORM,
    COL_PORT,
    COL_RTS,
    COL_STOP_BITS,
    COL_USERNAME,
    COLUMNS,
    LABELS,
    Row,
    Table,
    TableError,
    build_table,
    read_raw_rows,
)
from commandpilot.settings.paths import Locations

EXIT_WROTE: Final = 0
EXIT_REJECTED: Final = 2

FOLDER_OPTION_LABEL: Final = "--folder"
_FIELD_LABELS: Final = {**LABELS, "folder": "フォルダ"}
# 台帳のエラーに出す列の名前（台帳の列の名前のまま）
_LEDGER_LABELS: Final = {
    **_FIELD_LABELS,
    COL_NAME: "device_id",
    COL_HOST: "mgmt_ip",
    COL_KIND: "method",
    COL_PORT: "port",
    COL_CREDENTIAL: "credential_ref",
    COL_LEGACY_SSH: "legacy_ssh",
    COL_PLATFORM: "platform",
    COL_FOLDER: "ledger_group",
}
MISSING_CREDENTIAL_TEXT: Final = "認証情報『{name}』が CommandPilot に登録されていません（パスワードは各ソフトの保管庫に別々に登録します）"


@dataclass(frozen=True)
class ImportIssue:
    """取り込みのエラー。row はファイルの何行目か（行に紐づかないときは None）、column は列の名前。"""

    row: int | None
    column: str | None
    message: str


@dataclass(frozen=True)
class SkippedDevice:
    """中身が同じなので飛ばす機器。"""

    name: str
    folder: tuple[str, ...]


@dataclass(frozen=True)
class ExistingDevice:
    """同じ名前の機器が既にあり、中身が違うので変えない機器。moved は入るフォルダが違うこと（移動はしない）。"""

    name: str
    folder: tuple[str, ...]  # 今ある機器のフォルダ
    requested_folder: tuple[str, ...]  # 表で指定されたフォルダ
    differing: tuple[str, ...]  # 違う欄の名前（日本語）
    moved: bool


@dataclass(frozen=True)
class NotImportedRow:
    """台帳で取り込まない行。reason_code は console・jump_host・unknown_platform。"""

    row: int
    name: str
    reason_code: str
    reason: str


@dataclass(frozen=True)
class UnknownPlatformRow:
    """台帳で機種が分からない行（書かれた platform と、人が選んだ機種。選ばなければ None で、その行は取り込まない）。"""

    row: int
    name: str
    platform: str
    chosen: str | None


@dataclass(frozen=True)
class MissingCredential:
    """CommandPilot に登録されていない認証情報の名前と、それを使う（足す）機器。"""

    name: str
    devices: tuple[str, ...]
    message: str


@dataclass(frozen=True)
class ImportPlan:
    new_folders: tuple[tuple[str, ...], ...]
    add: tuple[Device, ...]
    skipped: tuple[SkippedDevice, ...]
    existing: tuple[ExistingDevice, ...]
    errors: tuple[ImportIssue, ...]
    # REQ-78：UnisonPilot の台帳のときだけ中身がある（TSV・Excel では全部空）
    ledger: bool = False  # 台帳として読んだ
    not_imported: tuple[NotImportedRow, ...] = ()
    unknown_platform: tuple[UnknownPlatformRow, ...] = ()
    unused_columns: tuple[str, ...] = ()
    secret_columns: tuple[str, ...] = ()  # 読まなかったパスワードらしい列（見出しだけ）
    missing_credentials: tuple[MissingCredential, ...] = ()
    credentials_checked: bool = False  # 認証情報の一覧と照らし合わせた（読めなければ False）

    @property
    def has_changes(self) -> bool:
        return bool(self.add or self.new_folders)


@dataclass(frozen=True)
class LoadedSource:
    """読んだ表。CommandPilot の表（``table``）か、UnisonPilot の台帳（``ledger``。パスワードらしい列を除いた後）のどちらか。"""

    table: Table | None = None
    ledger: ledger_mod.LedgerTable | None = None
    # REQ-97：CommandPilot の表でも、足りない認証情報（CommandPilot に同じ名前が無い）を確認に出す（AI の欄の一括登録。台帳は常に出す）
    check_credentials: bool = False


def load_source(source: Path) -> LoadedSource:
    """表のファイルを読む（見出しで台帳かを見分ける）。読めなければ ``TableError``。"""
    raw_rows = read_raw_rows(source)
    if ledger_mod.is_ledger(raw_rows):
        return LoadedSource(ledger=ledger_mod.read_ledger(raw_rows))
    return LoadedSource(table=build_table(raw_rows))


def registered_credential_names(credentials_file: Path | None) -> tuple[str, ...] | None:
    """CommandPilot に登録された認証情報の名前。読めなければ None（取り込みは続け、「確かめていない」と出す）。"""
    if credentials_file is None:
        return None
    from commandpilot.settings.credentials.book import CredentialError, load_credentials  # noqa: PLC0415

    try:
        return tuple(item.name for item in load_credentials(credentials_file))
    except CredentialError:
        return None


def saved_credential_check(credentials_file: Path | None) -> Callable[[str], bool] | None:
    """認証情報の名前が、保存済みか（大文字・小文字は区別しない）を答える関数。認証情報の置き場所が無ければ None（確かめない）。
    一覧が読めないときは、どの名前も保存済みとみなす（確認を多く出す側に倒す）。"""
    if credentials_file is None:
        return None
    names = registered_credential_names(credentials_file)
    if names is None:
        return lambda _name: True
    keys = frozenset(ref_key(name) for name in names)
    return lambda name: ref_key(name) in keys


@dataclass(frozen=True)
class ImportOutcome:
    plan: ImportPlan
    written: bool
    dry_run: bool
    exit_code: int


# ---- 計画 ----
def plan_import(
    source: Path,
    current: DeviceList,
    default_folder: str | None = None,
    defaults: NewDeviceDefaults | None = None,
    *,
    platforms: Mapping[int, str] | None = None,
    known_credentials: Iterable[str] | None = None,
    folder_label: str = FOLDER_OPTION_LABEL,
) -> ImportPlan:
    """表を読み、全部の行を確認して計画にする。何も書かない。ファイルが読めなければ ``TableError``。
    文字コード・Enter の改行・BS/DEL・レガシーSSH の欄が空なら ``defaults``（新しい機器の最初の値。無ければ固定値）を入れる。
    ``platforms`` ・``known_credentials``・``folder_label`` は台帳（REQ-78）のため（``plan_loaded`` を見る）。"""
    return plan_loaded(load_source(source), current, default_folder, defaults, platforms=platforms,
                       known_credentials=known_credentials, folder_label=folder_label)


def plan_loaded(
    loaded: LoadedSource,
    current: DeviceList,
    default_folder: str | None = None,
    defaults: NewDeviceDefaults | None = None,
    *,
    platforms: Mapping[int, str] | None = None,
    known_credentials: Iterable[str] | None = None,
    folder_label: str = FOLDER_OPTION_LABEL,
) -> ImportPlan:
    """読んだ表（``load_source``）から計画を作る。画面は読んだ結果を覚えておき、機種の選び方が変わるたびにこれで作り直す（ファイルを二度読まない）。

    ``platforms``：台帳で機種が分からない行を、行の番号 → 機種（linux・cisco-ios）で選ぶ。選ばれない行は取り込まない。
    ``known_credentials``：CommandPilot に登録された認証情報の名前。None なら照らし合わせない（台帳だけ）。
    ``folder_label``：取り込む先の欄の呼び名（CLI は ``--folder``、画面は「機器一覧の登録先フォルダ」）。"""
    errors: list[ImportIssue] = []
    is_ledger = loaded.ledger is not None

    option_path: tuple[str, ...] | None = None
    if default_folder is not None:
        try:
            option_path = model.parse_folder_path(default_folder)
        except FieldError as exc:
            errors.append(ImportIssue(None, folder_label, str(exc)))
    option_given = default_folder is not None
    new_defaults = defaults or NewDeviceDefaults()
    labels = _LEDGER_LABELS if is_ledger else _FIELD_LABELS

    # 取り込む行（行の番号, 確かめる前の行, 台帳のとき決めた機種ではない場合のフォルダの決め方）
    candidates: list[Row] = []
    not_imported: list[NotImportedRow] = []
    unknown_platform: list[UnknownPlatformRow] = []
    if loaded.ledger is not None:
        for lrow in loaded.ledger.rows:
            sorted_row = ledger_mod.sort_row(lrow)
            if sorted_row.unknown_platform:
                picked = (platforms or {}).get(lrow.number)
                chosen = picked if picked in model.PLATFORMS else None
                unknown_platform.append(
                    UnknownPlatformRow(lrow.number, lrow.name, lrow.cells.get("platform", "").strip(), chosen)
                )
                if chosen is None:  # 既定は取り込まない
                    not_imported.append(NotImportedRow(lrow.number, lrow.name, sorted_row.reason or "", sorted_row.message))
                    continue
                platform = chosen
            elif sorted_row.reason is not None:
                not_imported.append(NotImportedRow(lrow.number, lrow.name, sorted_row.reason, sorted_row.message))
                continue
            else:
                platform = sorted_row.platform or model.DEFAULT_PLATFORM
            candidates.append(_ledger_cells(lrow, platform))
    else:
        assert loaded.table is not None
        candidates = list(loaded.table.rows)

    def ledger_folder(row: Row) -> tuple[str, ...] | None:
        """台帳の ledger_group → 取り込む先の下のフォルダ。unclassified（と空）は取り込む先そのもの。"""
        code = row.cells.get(COL_FOLDER, "").strip()
        if not code or code.casefold() == ledger_mod.UNCLASSIFIED:
            if option_path is not None:
                return option_path
            if not option_given:
                raise FieldError(f"unclassified（または空）で、{folder_label} の指定もありません")
            return None  # 取り込む先の指定が誤り：その誤りは別に出している
        if option_given and option_path is None:
            return None
        return (*(option_path or ()), model.check_folder_name(code, strict=True))

    drafts: list[tuple[int, Device]] = []
    seen_names: dict[str, int] = {}
    for row in candidates:
        device = _device_of(row, option_path, option_given, errors, new_defaults, labels=labels,
                            folder_of=ledger_folder if is_ledger else None, folder_label=folder_label)
        if device is None:
            continue
        key = model.name_key(device.name)
        if key in seen_names:
            errors.append(
                ImportIssue(row.number, labels[COL_NAME], f"名前がファイルの中で重なっています（{seen_names[key]} 行目と同じ）")
            )
            continue
        seen_names[key] = row.number
        drafts.append((row.number, device))

    add: list[Device] = []
    skipped: list[SkippedDevice] = []
    existing: list[ExistingDevice] = []
    for _, device in drafts:
        have = current.find_device(device.name)
        if have is None:
            add.append(device)
        elif replace(have, login_prompts=device.login_prompts) == device:  # 聞く形は取り込みの列に無いので比べない
            skipped.append(SkippedDevice(have.name, have.folder))
        else:
            existing.append(
                ExistingDevice(
                    name=have.name,
                    folder=have.folder,
                    requested_folder=device.folder,
                    differing=_differing(have, device),
                    moved=have.folder != device.folder,
                )
            )
    checked = (loaded.ledger is not None or loaded.check_credentials) and known_credentials is not None
    missing = _missing_credentials(add, known_credentials) if checked else ()
    return ImportPlan(
        new_folders=_new_folders(current, [d.folder for d in add]),
        add=tuple(add),
        skipped=tuple(skipped),
        existing=tuple(existing),
        errors=tuple(errors),
        ledger=is_ledger,
        not_imported=tuple(not_imported),
        unknown_platform=tuple(unknown_platform),
        unused_columns=loaded.ledger.unused_columns if loaded.ledger is not None else (),
        secret_columns=loaded.ledger.secret_columns if loaded.ledger is not None else (),
        missing_credentials=missing,
        credentials_checked=checked,
    )


def _ledger_cells(lrow: ledger_mod.LedgerRow, platform: str) -> Row:
    """台帳の1行を、CommandPilot の表の行にする（device_id → 機器名、mgmt_ip → ホスト、method → 接続方式 など）。
    フォルダは ledger_group の文字のまま持ち、取り込む先との組み合わせは ``plan_loaded`` が決める。"""
    cells = dict.fromkeys(COLUMNS, "")
    cells[COL_NAME] = lrow.cells.get("device_id", "")
    cells[COL_HOST] = lrow.cells.get("mgmt_ip", "")
    cells[COL_KIND] = ledger_mod.method_of(lrow)
    cells[COL_PORT] = lrow.cells.get("port", "")
    cells[COL_CREDENTIAL] = lrow.cells.get("credential_ref", "")
    cells[COL_LEGACY_SSH] = lrow.cells.get("legacy_ssh", "")
    cells[COL_PLATFORM] = platform
    cells[COL_FOLDER] = lrow.cells.get("ledger_group", "")
    return Row(lrow.number, cells, lrow.overflow)


def _missing_credentials(add: list[Device], known: Iterable[str] | None) -> tuple[MissingCredential, ...]:
    """足す機器が使う認証情報のうち、CommandPilot に同じ名前が無いもの（認証情報を引くときと同じ比べ方）。"""
    registered = {ref_key(name) for name in known or ()}
    found: dict[str, tuple[str, list[str]]] = {}
    for device in add:
        if device.credential is None or ref_key(device.credential) in registered:
            continue
        found.setdefault(ref_key(device.credential), (device.credential, []))[1].append(device.name)
    return tuple(
        MissingCredential(name, tuple(names), MISSING_CREDENTIAL_TEXT.format(name=name)) for name, names in found.values()
    )


def _device_of(
    row: Row,
    option_path: tuple[str, ...] | None,
    option_given: bool,
    errors: list[ImportIssue],
    defaults: NewDeviceDefaults,
    *,
    labels: Mapping[str, str] = _FIELD_LABELS,
    folder_of: Callable[[Row], tuple[str, ...] | None] | None = None,
    folder_label: str = FOLDER_OPTION_LABEL,
) -> Device | None:
    """1行を確認する。誤りは errors に足して None を返す（1行の中の誤りは全部集める）。
    台帳のときは、``labels`` に台帳の列の名前を渡し、``folder_of`` で入るフォルダを決める（誤りは FieldError）。"""
    problems = 0

    def check(column: str, call, *args):  # noqa: ANN001, ANN202
        nonlocal problems
        try:
            return call(*args)
        except FieldError as exc:
            problems += 1
            errors.append(ImportIssue(row.number, labels[column], str(exc)))
            return None

    cells = row.cells
    if row.overflow:
        problems += 1
        errors.append(ImportIssue(row.number, None, "見出しより右に値があります"))
    name = check(COL_NAME, lambda value: model.check_device_name(value, strict=True), cells[COL_NAME])
    kind = check(COL_KIND, model.check_kind, cells[COL_KIND])
    host = None if kind is None else check(COL_HOST, lambda k, v: model.check_host(k, v, strict=True), kind, cells[COL_HOST])
    if kind is None:  # 方式が誤りでも、ホストの空は誤りとして出す
        check(COL_HOST, model.check_host, model.KIND_SSH, cells[COL_HOST])
    port = None
    if kind is not None:
        port_value = check(COL_PORT, model.parse_port_text, cells.get(COL_PORT, ""))
        if port_value is not None or not cells.get(COL_PORT, "").strip():
            port = check(COL_PORT, model.check_port, kind, port_value)
    username = check(COL_USERNAME, lambda value: model.check_username(value, strict=True), cells.get(COL_USERNAME, ""))
    hostname = check(COL_HOSTNAME, lambda value: model.check_hostname(value, strict=True), cells.get(COL_HOSTNAME, ""))
    key_file_text = cells.get(COL_KEY_FILE, "").strip()
    key_file = None
    if key_file_text and kind is not None:
        key_file = check(COL_KEY_FILE, model.check_key_file, kind, key_file_text)
    jump_hosts = ()
    jump_names = check(COL_JUMP_HOSTS, model.parse_jump_hosts_text, cells.get(COL_JUMP_HOSTS, ""))
    if jump_names and kind is not None:
        jump_hosts = check(COL_JUMP_HOSTS, model.check_jump_hosts, kind, jump_names, name)
    keepalive = check(COL_KEEPALIVE, model.parse_keepalive_text, cells.get(COL_KEEPALIVE, ""))
    legacy_text = cells.get(COL_LEGACY_SSH, "")
    if legacy_text.strip():
        legacy_ssh = check(COL_LEGACY_SSH, model.parse_bool_text, legacy_text, labels[COL_LEGACY_SSH])
    else:
        # 空は新しい機器の最初の値（REQ-60 と同じ）。SSH の機器だけに効く（画面・devices add の保存と同じ）
        legacy_ssh = defaults.legacy_ssh and kind == model.KIND_SSH
    if legacy_ssh and kind is not None:
        legacy_ssh = check(COL_LEGACY_SSH, model.check_legacy_ssh, kind, legacy_ssh)
    serial_values = _serial_values(cells, kind, check)
    enter_text = cells.get(COL_ENTER, "")
    enter = check(COL_ENTER, model.parse_enter_text, enter_text) if enter_text.strip() else defaults.enter
    backspace_text = cells.get(COL_BACKSPACE, "")
    backspace = check(COL_BACKSPACE, model.parse_backspace_text, backspace_text) if backspace_text.strip() else defaults.backspace
    # REQ-31：空は None（全体の設定に従う）。None が正しい値なので、誤りは problems の数で見る
    no_resize_notice = check(COL_NO_RESIZE_NOTICE, model.parse_no_resize_notice_text, cells.get(COL_NO_RESIZE_NOTICE, ""))
    shell = check(COL_SHELL, model.parse_shell_text, cells.get(COL_SHELL, ""))
    no_marker = check(COL_NO_MARKER, model.parse_bool_text, cells.get(COL_NO_MARKER, ""), labels[COL_NO_MARKER])
    platform = check(COL_PLATFORM, model.parse_platform_text, cells.get(COL_PLATFORM, ""))
    credential = check(COL_CREDENTIAL, model.check_credential_ref, cells.get(COL_CREDENTIAL, ""))
    hop_vrf = check(COL_HOP_VRF, model.check_hop_vrf, cells.get(COL_HOP_VRF, ""))
    hop_source = check(COL_HOP_SOURCE, model.check_hop_source, cells.get(COL_HOP_SOURCE, ""))
    encoding_text = cells.get(COL_ENCODING, "").strip()
    encoding = defaults.encoding if not encoding_text else check(COL_ENCODING, model.check_encoding, encoding_text)

    folder_text = cells.get(COL_FOLDER, "").strip()
    folder: tuple[str, ...] | None = None
    if folder_of is not None:  # 台帳：ledger_group と取り込む先から決める
        folder = check(COL_FOLDER, folder_of, row)
    elif folder_text:
        folder = check(COL_FOLDER, lambda value: model.parse_folder_path(value, strict=True), folder_text)
    elif option_path is not None:
        folder = option_path
    elif not option_given:
        problems += 1
        errors.append(ImportIssue(row.number, labels[COL_FOLDER], f"フォルダの列が空で、{folder_label} の指定もありません"))
    # 取り込む先（--folder）の指定が誤りのときは、その誤りを別に出している（行ごとには出さない）

    if problems or None in (name, kind, host, port, encoding, folder, keepalive, legacy_ssh, enter, backspace, shell, no_marker, platform, *serial_values):
        return None
    data_bits, parity, stop_bits, flow_control, dtr, rts = serial_values
    return Device(
        name=name,
        host=host,
        kind=kind,
        port=port,
        username=username,
        encoding=encoding,
        hostname=hostname,
        folder=folder,
        key_file=key_file,
        jump_hosts=jump_hosts,
        keepalive=keepalive,
        legacy_ssh=legacy_ssh,
        data_bits=data_bits,
        parity=parity,
        stop_bits=stop_bits,
        flow_control=flow_control,
        dtr=dtr,
        rts=rts,
        enter=enter,
        backspace=backspace,
        no_resize_notice=no_resize_notice,
        shell=shell,
        no_marker=no_marker,
        platform=platform,
        hop_vrf=hop_vrf,
        hop_source=hop_source,
        credential=credential,  # 聞く形（login_prompts）は取り込みの列に無い。取り込んだ機器は形なし
    )


def _serial_values(cells: dict[str, str], kind: str | None, check) -> tuple:  # noqa: ANN001
    """シリアルの6欄（データビット・パリティ・ストップビット・フロー制御・DTR・RTS）を読んで確認する。
    誤った欄は ``None``（誤りは ``check`` が集める）。方式が誤りのときは、方式との組み合わせは確認しない。"""
    kind_for_check = kind if kind is not None else model.KIND_SERIAL
    data_bits = check(COL_DATA_BITS, lambda: model.check_data_bits(
        kind_for_check, model.parse_data_bits_text(cells.get(COL_DATA_BITS, ""))))
    parity = check(COL_PARITY, lambda: model.check_parity(
        kind_for_check, model.parse_parity_text(cells.get(COL_PARITY, ""))))
    stop_bits = check(COL_STOP_BITS, lambda: model.check_stop_bits(
        kind_for_check, model.parse_stop_bits_text(cells.get(COL_STOP_BITS, ""))))
    flow_control = check(COL_FLOW_CONTROL, lambda: model.check_flow_control(
        kind_for_check, model.parse_flow_control_text(cells.get(COL_FLOW_CONTROL, ""))))
    dtr = check(COL_DTR, lambda: model.check_line_state(
        kind_for_check, "DTR", model.parse_on_off_text(cells.get(COL_DTR, ""), "DTR")))
    rts = check(COL_RTS, lambda: model.check_line_state(
        kind_for_check, "RTS", model.parse_on_off_text(cells.get(COL_RTS, ""), "RTS")))
    if flow_control is not None and rts is not None:
        check(COL_RTS, model.check_rts_with_flow, flow_control, rts)
        if flow_control == model.FLOW_RTSCTS and not rts:
            rts = None
    return data_bits, parity, stop_bits, flow_control, dtr, rts


def _differing(have: Device, want: Device) -> tuple[str, ...]:
    pairs = (
        ("name", have.name, want.name),
        ("host", have.host, want.host),
        ("kind", have.kind, want.kind),
        ("port", have.port, want.port),
        ("username", have.username, want.username),
        ("encoding", have.encoding, want.encoding),
        ("hostname", have.hostname, want.hostname),
        ("folder", have.folder, want.folder),
        ("key_file", have.key_file, want.key_file),
        ("jump_hosts", have.jump_hosts, want.jump_hosts),
        ("keepalive", have.keepalive, want.keepalive),
        ("legacy_ssh", have.legacy_ssh, want.legacy_ssh),
        ("data_bits", have.data_bits, want.data_bits),
        ("parity", have.parity, want.parity),
        ("stop_bits", have.stop_bits, want.stop_bits),
        ("flow_control", have.flow_control, want.flow_control),
        ("dtr", have.dtr, want.dtr),
        ("rts", have.rts, want.rts),
        ("enter", have.enter, want.enter),
        ("backspace", have.backspace, want.backspace),
        ("no_resize_notice", have.no_resize_notice, want.no_resize_notice),
        ("shell", have.shell, want.shell),
        ("no_marker", have.no_marker, want.no_marker),
        ("platform", have.platform, want.platform),
        ("credential", have.credential, want.credential),
        ("hop_vrf", have.hop_vrf, want.hop_vrf),
        ("hop_source", have.hop_source, want.hop_source),
    )
    return tuple(_FIELD_LABELS[column] for column, a, b in pairs if a != b)


def _new_folders(current: DeviceList, folders: list[tuple[str, ...]]) -> tuple[tuple[str, ...], ...]:
    """足す機器が使うフォルダのうち、今の木に無いもの（親が先。重ならない）。"""
    found: list[tuple[str, ...]] = []
    for path in folders:
        for depth in range(1, len(path) + 1):
            prefix = path[:depth]
            if current.chain(prefix) is None and prefix not in found:
                found.append(prefix)
    return tuple(found)


# ---- 書く ----
def apply_plan(plan: ImportPlan, current: DeviceList) -> DeviceList:
    """計画を今の一覧に当てた新しい一覧を返す（今の一覧は変えない）。許可・承認必須は、新しいフォルダ以外は変えない。"""
    result = copy.deepcopy(current)
    for path in plan.new_folders:
        parent_chain = result.chain(path[:-1]) if len(path) > 1 else None
        siblings = parent_chain[-1].children if parent_chain else result.roots
        siblings.append(Folder(name=path[-1]))  # 許可・承認必須は「引き継ぐ」
    result.devices.extend(plan.add)
    return result


def run_import(
    source: Path,
    locations: Locations,
    *,
    default_folder: str | None = None,
    dry_run: bool = False,
    defaults: NewDeviceDefaults | None = None,
) -> ImportOutcome:
    """取り込む。エラーがあれば何も書かない。足すものも作るものも無ければ、ファイルには触らない。"""
    empty = ImportPlan((), (), (), (), ())
    path = devices_path(locations)
    try:
        current = load_devices(path)
    except DevicesFileError as exc:
        return ImportOutcome(_with_error(empty, ImportIssue(None, None, str(exc))), False, dry_run, EXIT_REJECTED)
    try:
        loaded = load_source(source)
        # 台帳のときだけ、認証情報の名前を CommandPilot の一覧と照らし合わせる（読めなければ「確かめていない」で、取り込みは続ける）
        known = registered_credential_names(_credentials_file(locations)) if loaded.ledger is not None else None
        plan = plan_loaded(loaded, current, default_folder, defaults, known_credentials=known)
    except TableError as exc:
        return ImportOutcome(_with_error(empty, ImportIssue(None, None, f"{source}: {exc}")), False, dry_run, EXIT_REJECTED)
    if plan.errors:
        return ImportOutcome(plan, False, dry_run, EXIT_REJECTED)
    if dry_run or not plan.has_changes:
        return ImportOutcome(plan, False, dry_run, EXIT_WROTE)
    try:
        # 保護された設定（フォルダの許可・承認必須など）には触れない取り込みなので、ここは保存の口を直に使う（新しいフォルダは全部「引き継ぐ」）。
        # 足した機器の置き場所は、呼ぶ側（cli/main.py の ``_record_placements``）が書いたあとで監査ログに残す。設定の取り込み（.cpconf）の確認つきの口
        # （safety/protected/change.py の ``plan_import``）は、保護された設定が変わる取り込み用で、この TSV の取り込みは通さない
        save_devices(path, apply_plan(plan, current))
    except DevicesFileError as exc:
        return ImportOutcome(_with_error(plan, ImportIssue(None, None, str(exc))), False, dry_run, EXIT_REJECTED)
    return ImportOutcome(plan, True, dry_run, EXIT_WROTE)


def _credentials_file(locations: Locations) -> Path:
    from commandpilot.settings.credentials.book import credentials_path  # noqa: PLC0415

    return credentials_path(locations)


def _with_error(plan: ImportPlan, issue: ImportIssue) -> ImportPlan:
    return replace(plan, errors=(*plan.errors, issue))  # 足した項目（台帳の分）が落ちないように replace で直す
