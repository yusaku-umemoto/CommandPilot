"""機器一覧のファイル devices.json を読む・書く（ADR-0005 決定3、ADR-0007 決定5）。

置き場所は設定のフォルダの直下。ファイルが無ければ空の一覧で動く（読むだけではファイルを作らない）。

形（すべての欄を毎回書く。知らない欄・足りない欄・型の違いは場所を示すエラー）::

    {
      "schema_version": "1",
      "folders": [
        {"name": "東京", "llm_profiles": "inherit", "must_approve": {"unknown": "inherit", ...},
         "folders": [ ... ]}
      ],
      "devices": [
        {"name": ..., "host": ..., "kind": ..., "port": 22, "username": null, "encoding": "utf-8",
         "hostname": null, "folder": "東京/本社/コア",
         "key_file": null, "jump_hosts": [], "keepalive": 30, "legacy_ssh": false,
         "data_bits": 8, "parity": "none", "stop_bits": 1, "flow_control": "none", "dtr": true, "rts": true,
         "enter": "CR", "backspace": "DEL"}
      ]
    }

``must_approve`` の ``hop``（REQ-65：ほかの機器への乗り込み）は、読むときは省ける（省いたら "inherit"）。書くときは全項目を書く。
``key_file``・``jump_hosts``・``keepalive``・``legacy_ssh`` は SSH の欄（REQ-17）。読むときは省ける（無ければ
鍵ファイルなし・踏み台なし・30 秒・古いSSHなし。schema_version は "1" のまま）。書くときは全部書く。

``data_bits``（7・8）・``parity``（none・even・odd・mark・space）・``stop_bits``（1・2）・``flow_control``
（none・rtscts・xonxoff）・``dtr``・``rts``（開いたときの状態。true がオン）はシリアルの欄（REQ-18。速度は ``port``）。
読むときは省ける（無ければ 8・none・1・none・オン・オン。schema_version は "1" のまま）。書くときは全部書く。
既定でない値はシリアルの機器だけに書ける。

``enter``（Enter で送る改行。CR・LF・CRLF）・``backspace``（Backspace で送る文字。DEL・BS）は端末の欄（REQ-20）。
3つの方式すべてで使える。読むときは省ける（無ければ CR・DEL。schema_version は "1" のまま）。書くときは全部書く。

``no_resize_notice``（REQ-31。接続した後の窓の大きさの変更を機器へ知らせない：true・知らせる：false・全体の設定に従う：null）は
端末の欄。3つの方式すべてで使える。読むときは省ける（無ければ null）。書くときは全部書く。保護された設定ではない。

``shell``（REQ-42。シェルの種類：bash・zsh・sh・busybox・other）・``no_marker``（REQ-42。終わりの目印を使わない：true・false）は
終わりの判定の欄。3つの方式すべてで使える。読むときは省ける（無ければ bash・false。schema_version は "1" のまま）。書くときは全部書く。
保護された設定ではない。

``hop_vrf``・``hop_source``（REQ-67。乗り込むときの VRF の名前・送り元のインタフェースかアドレス。文字か null）は、AI が今の機器から
この機器へ乗り込むとき、CommandPilot が付け忘れの分だけ足すオプション。すべての接続方式で書ける。読むときは省ける（無ければ null。
schema_version は "1" のまま）。書くときは全部書く（null も）。保護された設定ではない。

``platform``（REQ-47。機種：linux・cisco-ios）は分類の一覧・調査の流れの設定・終わりの判定の方式を選ぶ欄。3つの方式すべてで使える。
読むときは省ける（無ければ linux。schema_version は "1" のまま）。書くときは全部書く。cisco-ios のときは、シェルの種類によらず other として扱う。
保護された設定ではない。

``credential``（資格情報の名前。無ければ null）・``login_prompts``（機器ごとに足す自動ログインの聞く形。
``{"username": [...], "password": [...]}``）は自動ログインの欄（REQ-23）。読むときは省ける（無ければ資格情報なし・形なし。
schema_version は "1" のまま）。書くときは全部書く。フォルダの ``login_prompts`` は ``"inherit"``（親を引き継ぐ）か
``{"username": [...], "password": [...]}``（自分の形。空の並びをはっきり書けば親を止める）。読むときは省ける（無ければ引き継ぐ）。
聞く形は保護された設定で、取り込みと CLI では変えない（書く場所は devices.json だけ）。

フォルダの ``host_key_auto_accept``（REQ-25）は ``"inherit"``（親を引き継ぐ）・true・false。読むときは省ける（無ければ引き継ぐ。
schema_version は "1" のまま）。書くときは必ず書く。保護された設定で、取り込みと CLI では変えない。

フォルダの ``always_approve``（REQ-63。「常に承認」で覚えた先頭の語の並び。``[{"words": [...], "rest": true, "options": [...]}, ...]``）・
``ai_shell_inherit_env``・``ai_shell_load_rc``（AI のシェルに利用者の環境変数を引き継ぐ・利用者のシェルの設定を読み込む。``"inherit"``・true・false）は、
読むときは省ける（無ければ何も覚えない・引き継ぐ。schema_version は "1" のまま）。書くのは既定と違うときだけ（``"inherit"`` は書かない）。
3つとも保護された設定で、設定の書き出し（.cpconf）には載せず、取り込みでも使わない。

フォルダの ``rag_cases``（REQ-75。AI が PartsPilot-rag で検索してよい案件）は ``"inherit"``（親を引き継ぐ）・``"none"``（なし）・案件の名前の並び
（1〜20件。重ならない。形は settings/rag_cases.py）。読むときは省ける（無ければ引き継ぐ。schema_version は "1" のまま）。書くのは継承以外のときだけ。
保護された設定で、設定の書き出し（.cpconf）にも載る（機器一覧の形のまま。取り込むと、広がる変更として確認の画面を通る）。

フォルダの ``commands``（REQ-26）はそのフォルダの登録コマンドの並び（``name``・``body``・``mode`` など。形は
settings/registered/model.py）。読むときは省ける（無ければ空。schema_version は "1" のまま）。書くのは中身があるときだけ。
登録コマンドは保護された設定ではない。

``llm_profiles`` は ``"inherit"``（親を引き継ぐ）・``"none"``（許可なし）・``"all"``（すべてのプロファイル。REQ-70。あとから追加したものも許す）・ID の並び（1件以上）。
``must_approve`` は4項目をちょうど持つ表で、値は ``"inherit"``・true・false。

書くときは同じフォルダの一時ファイルに書いて fsync し、置き換える。エラーの文は場所だけで、ファイルの中の値は入れない。
"""

from __future__ import annotations

import contextlib
import json
import os
import tempfile
from collections.abc import Callable, Collection
from pathlib import Path
from typing import Any, Final

from commandpilot.settings import file_lock
from commandpilot.settings.devices import model
from commandpilot.settings.devices.model import (
    INHERIT,
    AlwaysApprove,
    MUST_APPROVE_ITEMS,
    MUST_APPROVE_OPTIONAL_ITEMS,
    NO_PERMISSION,
    Device,
    DeviceList,
    FieldError,
    Folder,
    LlmPermission,
    LoginPrompts,
)
from commandpilot.settings.rag_cases import (
    CASES_INHERIT,
    CASES_NONE,
    NONE_MODE as RAG_NONE_MODE,
    LIST_MODE as RAG_LIST_MODE,
    RagCases,
    check_case_names,
    cases_value,
)
from commandpilot.settings.paths import Locations
from commandpilot.settings.storage import memory
from commandpilot.settings.registered.model import CommandError, RegisteredCommand, command_to_mapping, commands_from_list

DEVICES_NAME: Final = "devices.json"
SCHEMA_VERSION: Final = "1"

_TOP_KEYS: Final = {"schema_version", "folders", "devices"}
_FOLDER_KEYS: Final = {"name", "llm_profiles", "must_approve", "folders"}
_FOLDER_OPTIONAL_KEYS: Final = {"login_prompts", "host_key_auto_accept", "commands", "always_approve", "ai_shell_inherit_env",
                                "ai_shell_load_rc", "rag_cases"}
_DEVICE_REQUIRED_KEYS: Final = {"name", "host", "kind", "port", "username", "encoding", "hostname", "folder"}
_DEVICE_OPTIONAL_KEYS: Final = {"key_file", "jump_hosts", "keepalive", "legacy_ssh", "data_bits", "parity", "stop_bits",
                                "flow_control", "dtr", "rts", "enter", "backspace", "credential", "login_prompts",
                                "no_resize_notice", "shell", "no_marker", "platform", "hop_vrf", "hop_source"}
_PROMPT_KEYS: Final = ("username", "password")


class DevicesFileError(Exception):
    """devices.json が読めない・書けない・形が違う。文は場所だけで、ファイルの中の値は入れない。"""


def devices_path(locations: Locations) -> Path:
    """devices.json の場所（設定のフォルダの直下。フォルダは作らない）。"""
    return locations.settings_dir / DEVICES_NAME


# ---- 読む ----
def load_devices(path: Path) -> DeviceList:
    """devices.json を読む。ファイルが無ければ空の一覧。読めない・形が違うときは DevicesFileError。"""
    if memory.is_placed(path):  # モード②③（REQ-33）：メモリの置き場所
        raw = memory.read(path)
        if raw is None:
            return DeviceList()
    else:
        try:
            raw = path.read_bytes()
        except FileNotFoundError:
            return DeviceList()
        except OSError as exc:
            raise DevicesFileError(f"{path}: 読めません（{exc.strerror or type(exc).__name__}）") from None
    try:
        data = json.loads(raw.decode("utf-8"), object_pairs_hook=_no_duplicate_keys)
    except UnicodeDecodeError:
        raise DevicesFileError(f"{path}: UTF-8 の文字ではありません") from None
    except _DuplicateKeyError:
        raise DevicesFileError(f"{path}: 同じ名前の欄が重なっています（どちらが正しいか決められないので読みません）") from None
    except RecursionError:
        raise DevicesFileError(f"{path}: 入れ子が深すぎて読めません") from None
    except ValueError:
        raise DevicesFileError(f"{path}: JSON として読めません") from None
    return _from_data(data, path)


class _DuplicateKeyError(ValueError):
    """JSON の表に同じキーが2回ある。"""


def _no_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    """重なったキーは断る（後ろの値が黙って勝つと、保護された設定が見えない形で書き換わるため）。"""
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise _DuplicateKeyError(key)
        result[key] = value
    return result


def devices_from_data(data: Any, label: str) -> DeviceList:
    """機器一覧の中身（``to_data`` と同じ形の辞書）を確かめて読む（設定の書き出しファイルの中身。REQ-32）。ファイルの読み込みと同じ確かめ。
    誤りの文の場所には ``label`` を使う。"""
    return _from_data(data, Path(label))


def _fail(path: Path, where: str, message: str) -> DevicesFileError:
    return DevicesFileError(f"{path}: {where} {message}")


def _check_keys(item: dict[str, Any], expected: set[str], path: Path, where: str,
                optional: Collection[str] = ()) -> None:
    for key in item:
        if key not in expected and key not in optional:
            raise _fail(path, f"{where}.{key}", "は知らない欄です")
    for key in sorted(expected - set(item)):
        raise _fail(path, f"{where}.{key}", "がありません")


def _from_data(data: Any, path: Path) -> DeviceList:
    try:
        return _from_data_inner(data, path)
    except RecursionError:  # 深さの上限（MAX_FOLDER_DEPTH）の前に、ほかの入れ子で落ちたとき
        raise DevicesFileError(f"{path}: 入れ子が深すぎて読めません") from None


def _from_data_inner(data: Any, path: Path) -> DeviceList:
    if not isinstance(data, dict):
        raise DevicesFileError(f"{path}: 一番外は表（JSON のオブジェクト）にしてください")
    for key in data:
        if key not in _TOP_KEYS:
            raise _fail(path, key, "は知らない欄です")
    version = data.get("schema_version")
    if not isinstance(version, str) or version != SCHEMA_VERSION:
        raise DevicesFileError(f'{path}: schema_version は文字の "{SCHEMA_VERSION}" にしてください')
    for key in ("folders", "devices"):
        if key not in data:
            raise _fail(path, key, "がありません")
        if not isinstance(data[key], list):
            raise _fail(path, key, "は並び（JSON の配列）にしてください")
    roots = [_folder(item, path, f"folders[{i}]", 1) for i, item in enumerate(data["folders"])]
    result = DeviceList(roots=roots)
    try:
        model.check_device_list(DeviceList(roots=roots), loading=True)  # 兄弟のフォルダ名の重なり（読むときは今までと同じ見方）
    except FieldError as exc:
        raise _fail(path, "folders", f"{exc}") from None
    seen: set[str] = set()
    for i, item in enumerate(data["devices"]):
        device = _device(item, path, f"devices[{i}]", result)
        key = model.name_key(device.name, normalize=False)  # 読むときは NFC にそろえない（すでにある一覧を読めなくしない）
        if key in seen:
            raise _fail(path, f"devices[{i}].name", "が前の機器と同じです（大文字小文字は区別しません）")
        seen.add(key)
        result.devices.append(device)
    return result


def _folder(item: Any, path: Path, where: str, depth: int) -> Folder:
    if depth > model.MAX_FOLDER_DEPTH:
        raise _fail(path, where, f"フォルダの入れ子が深すぎます（{model.MAX_FOLDER_DEPTH} 段まで）")
    if not isinstance(item, dict):
        raise _fail(path, where, "は表（JSON のオブジェクト）にしてください")
    _check_keys(item, _FOLDER_KEYS, path, where, _FOLDER_OPTIONAL_KEYS)
    name = item["name"]
    if not isinstance(name, str):
        raise _fail(path, f"{where}.name", "は文字にしてください")
    try:
        name = model.check_folder_name(name)
    except FieldError as exc:
        raise _fail(path, f"{where}.name", f"{exc}") from None
    permission = _permission(item["llm_profiles"], path, f"{where}.llm_profiles")
    approve = _must_approve(item["must_approve"], path, f"{where}.must_approve")
    children = item["folders"]
    if not isinstance(children, list):
        raise _fail(path, f"{where}.folders", "は並び（JSON の配列）にしてください")
    prompts = item.get("login_prompts", INHERIT)
    auto_accept = item.get("host_key_auto_accept", INHERIT)
    if not (auto_accept is True or auto_accept is False or (isinstance(auto_accept, str) and auto_accept == INHERIT)):
        raise _fail(path, f"{where}.host_key_auto_accept", f'は "{INHERIT}"・true・false のどれかにしてください')
    try:
        commands = commands_from_list(item.get("commands", []), f"{where}.commands")
    except CommandError as exc:
        raise DevicesFileError(f"{path}: {exc}") from None
    inherit_env = item.get("ai_shell_inherit_env", INHERIT)
    load_rc = item.get("ai_shell_load_rc", INHERIT)
    for key, flag in (("ai_shell_inherit_env", inherit_env), ("ai_shell_load_rc", load_rc)):
        if not (flag is True or flag is False or (isinstance(flag, str) and flag == INHERIT)):
            raise _fail(path, f"{where}.{key}", f'は "{INHERIT}"・true・false のどれかにしてください')
    always = _always_approve(item.get("always_approve", []), path, f"{where}.always_approve")
    rag = _rag_cases(item.get("rag_cases", INHERIT), path, f"{where}.rag_cases")
    return Folder(
        name=name,
        llm_profiles=permission,
        commands=commands,
        must_approve=approve,
        host_key_auto_accept=auto_accept,
        always_approve=always,
        ai_shell_inherit_env=inherit_env,
        ai_shell_load_rc=load_rc,
        rag_cases=rag,
        children=[_folder(child, path, f"{where}.folders[{i}]", depth + 1) for i, child in enumerate(children)],
        login_prompts=(None if isinstance(prompts, str) and prompts == INHERIT
                       else _login_prompts(prompts, path, f"{where}.login_prompts", allow_inherit=True)),
    )


def _rag_cases(value: Any, path: Path, where: str) -> RagCases:
    """REQ-75：``"inherit"``・``"none"``・案件の名前の並び（1〜20件。重ならない）。形の誤りは場所つき。"""
    if isinstance(value, str):
        if value == INHERIT:
            return CASES_INHERIT
        if value == RAG_NONE_MODE:
            return CASES_NONE
        raise _fail(path, where, f'は "{INHERIT}"・"none"・案件の名前の並びのどれかにしてください')
    if not isinstance(value, list):
        raise _fail(path, where, f'は "{INHERIT}"・"none"・案件の名前の並びのどれかにしてください')
    try:
        return RagCases(RAG_LIST_MODE, check_case_names(value))
    except ValueError as exc:
        raise _fail(path, where, f"{exc}") from None


def _always_approve(value: Any, path: Path, where: str) -> tuple[AlwaysApprove, ...]:
    """REQ-63：``[{"words": [...], "rest": true, "options": [...]}, ...]``。形の誤りは場所つき。"""
    if not isinstance(value, list):
        raise _fail(path, where, "は並び（JSON の配列）にしてください")
    entries: list[AlwaysApprove] = []
    for index, raw in enumerate(value):
        try:
            entries.append(AlwaysApprove.from_dict(raw))
        except FieldError as exc:
            raise _fail(path, f"{where}[{index}]", f"{exc}") from None
    try:
        return model.check_always_approve(entries)
    except FieldError as exc:
        raise _fail(path, where, f"{exc}") from None


def _login_prompts(value: Any, path: Path, where: str, *, allow_inherit: bool = False) -> LoginPrompts:
    """``{"username": [...], "password": [...]}``。足りない側は空の並び。聞く形は確かめる（誤りは場所つき）。"""
    if not isinstance(value, dict):
        hint = f'"{INHERIT}" か ' if allow_inherit else ""
        raise _fail(path, where, f"は{hint}表（JSON のオブジェクト。username・password の並び）にしてください")
    for key in value:
        if key not in _PROMPT_KEYS:
            raise _fail(path, f"{where}.{key}", "は知らない欄です")
    lists: dict[str, tuple[str, ...]] = {}
    for key in _PROMPT_KEYS:
        raw = value.get(key, [])
        try:
            lists[key] = model.check_login_pattern_list(raw, f"{key} のプロンプトのパターン")
        except FieldError as exc:
            raise _fail(path, f"{where}.{key}", f"{exc}") from None
    return LoginPrompts(lists["username"], lists["password"])


def _permission(value: Any, path: Path, where: str) -> LlmPermission:
    if isinstance(value, str):
        if value == INHERIT:
            return model.PERMISSION_INHERIT
        if value == NO_PERMISSION:
            return model.PERMISSION_NONE
        if value == model.ALL_MODE:  # REQ-70：すべてのプロファイル（あとから追加したものも許す）
            return model.PERMISSION_ALL
        raise _fail(path, where, f'は "{INHERIT}"・"{NO_PERMISSION}"・"{model.ALL_MODE}"・ID の並びのどれかにしてください')
    if isinstance(value, list):
        try:
            return LlmPermission(model.LIST_MODE, model.check_profile_ids(value))
        except FieldError as exc:
            raise _fail(path, where, f"{exc}") from None
    raise _fail(path, where, f'は "{INHERIT}"・"{NO_PERMISSION}"・"{model.ALL_MODE}"・ID の並びのどれかにしてください')


def _must_approve(value: Any, path: Path, where: str) -> dict[str, bool | str]:
    if not isinstance(value, dict):
        raise _fail(path, where, "は表（JSON のオブジェクト）にしてください")
    for key in value:
        if key not in MUST_APPROVE_ITEMS:
            raise _fail(path, f"{where}.{key}", "は知らない欄です")
    result: dict[str, bool | str] = {}
    for item in MUST_APPROVE_ITEMS:
        if item not in value:
            if item in MUST_APPROVE_OPTIONAL_ITEMS:  # 後から足した項目は省ける（古いファイルがそのまま読める。省いたら「引き継ぐ」）
                result[item] = INHERIT
                continue
            raise _fail(path, f"{where}.{item}", "がありません")
        own = value[item]
        if not (own is True or own is False or own == INHERIT and isinstance(own, str)):
            raise _fail(path, f"{where}.{item}", f'は "{INHERIT}"・true・false のどれかにしてください')
        result[item] = own
    return result


def _device(item: Any, path: Path, where: str, tree: DeviceList) -> Device:
    if not isinstance(item, dict):
        raise _fail(path, where, "は表（JSON のオブジェクト）にしてください")
    _check_keys(item, _DEVICE_REQUIRED_KEYS, path, where, _DEVICE_OPTIONAL_KEYS)
    for key in ("name", "host", "kind", "encoding", "folder"):
        if not isinstance(item[key], str):
            raise _fail(path, f"{where}.{key}", "は文字にしてください")
    for key in ("username", "hostname"):
        if item[key] is not None and not isinstance(item[key], str):
            raise _fail(path, f"{where}.{key}", "は文字か null にしてください")
    port = item["port"]
    if type(port) is not int:
        raise _fail(path, f"{where}.port", "は整数にしてください")
    key_file = item.get("key_file")
    if key_file is not None and not isinstance(key_file, str):
        raise _fail(path, f"{where}.key_file", "は文字か null にしてください")
    jump_hosts = item.get("jump_hosts", [])
    if not isinstance(jump_hosts, list) or not all(isinstance(name, str) for name in jump_hosts):
        raise _fail(path, f"{where}.jump_hosts", "は名前（文字）の並びにしてください")
    keepalive = item.get("keepalive", model.DEFAULT_KEEPALIVE)
    if type(keepalive) is not int:
        raise _fail(path, f"{where}.keepalive", "は整数にしてください")
    legacy_ssh = item.get("legacy_ssh", False)
    if type(legacy_ssh) is not bool:
        raise _fail(path, f"{where}.legacy_ssh", "は true か false にしてください")
    data_bits = item.get("data_bits", model.DEFAULT_DATA_BITS)
    if type(data_bits) is not int:
        raise _fail(path, f"{where}.data_bits", "は整数にしてください")
    parity = item.get("parity", model.DEFAULT_PARITY)
    if not isinstance(parity, str):
        raise _fail(path, f"{where}.parity", "は文字にしてください")
    stop_bits = item.get("stop_bits", model.DEFAULT_STOP_BITS)
    if type(stop_bits) is not int:
        raise _fail(path, f"{where}.stop_bits", "は整数にしてください")
    flow_control = item.get("flow_control", model.DEFAULT_FLOW_CONTROL)
    if not isinstance(flow_control, str):
        raise _fail(path, f"{where}.flow_control", "は文字にしてください")
    dtr = item.get("dtr", True)
    if type(dtr) is not bool:
        raise _fail(path, f"{where}.dtr", "は true か false にしてください")
    rts = item.get("rts", True)
    if type(rts) is not bool:
        raise _fail(path, f"{where}.rts", "は true か false にしてください")
    enter = item.get("enter", model.DEFAULT_ENTER)
    if not isinstance(enter, str):
        raise _fail(path, f"{where}.enter", "は文字にしてください")
    backspace = item.get("backspace", model.DEFAULT_BACKSPACE)
    if not isinstance(backspace, str):
        raise _fail(path, f"{where}.backspace", "は文字にしてください")

    no_resize_notice = item.get("no_resize_notice")
    if no_resize_notice is not None and type(no_resize_notice) is not bool:
        raise _fail(path, f"{where}.no_resize_notice", "は true・false か null にしてください")

    shell = item.get("shell", model.DEFAULT_SHELL)
    if not isinstance(shell, str):
        raise _fail(path, f"{where}.shell", "は文字にしてください")
    no_marker = item.get("no_marker", False)
    if type(no_marker) is not bool:
        raise _fail(path, f"{where}.no_marker", "は true か false にしてください")
    platform = item.get("platform", model.DEFAULT_PLATFORM)
    if not isinstance(platform, str):
        raise _fail(path, f"{where}.platform", "は文字にしてください")

    credential = item.get("credential")
    if credential is not None and not isinstance(credential, str):
        raise _fail(path, f"{where}.credential", "は文字か null にしてください")
    login_prompts = _login_prompts(item.get("login_prompts", {}), path, f"{where}.login_prompts")
    hop_vrf = item.get("hop_vrf")
    if hop_vrf is not None and not isinstance(hop_vrf, str):
        raise _fail(path, f"{where}.hop_vrf", "は文字か null にしてください")
    hop_source = item.get("hop_source")
    if hop_source is not None and not isinstance(hop_source, str):
        raise _fail(path, f"{where}.hop_source", "は文字か null にしてください")

    def checked(key: str, check: Any, *args: Any) -> Any:
        try:
            return check(*args)
        except FieldError as exc:
            raise _fail(path, f"{where}.{key}", f"{exc}") from None

    kind = checked("kind", model.check_kind, item["kind"])
    folder = checked("folder", model.parse_folder_path, item["folder"])
    if tree.chain(folder) is None:
        raise _fail(path, f"{where}.folder", "は一覧にないフォルダです")
    name = checked("name", model.check_device_name, item["name"])
    flow_control = checked("flow_control", model.check_flow_control, kind, flow_control)
    rts = checked("rts", model.check_line_state, kind, "RTS", rts)
    checked("rts", model.check_rts_with_flow, flow_control, rts)
    return Device(
        name=name,
        host=checked("host", model.check_host, kind, item["host"]),
        kind=kind,
        port=checked("port", model.check_port, kind, port),
        username=checked("username", model.check_username, item["username"]),
        encoding=checked("encoding", model.check_encoding, item["encoding"]),
        hostname=checked("hostname", model.check_hostname, item["hostname"]),
        folder=folder,
        key_file=checked("key_file", model.check_key_file, kind, key_file),
        jump_hosts=checked("jump_hosts", model.check_jump_hosts, kind, jump_hosts, name),
        keepalive=checked("keepalive", model.check_keepalive, keepalive),
        legacy_ssh=checked("legacy_ssh", model.check_legacy_ssh, kind, legacy_ssh),
        data_bits=checked("data_bits", model.check_data_bits, kind, data_bits),
        parity=checked("parity", model.check_parity, kind, parity),
        stop_bits=checked("stop_bits", model.check_stop_bits, kind, stop_bits),
        flow_control=flow_control,
        dtr=checked("dtr", model.check_line_state, kind, "DTR", dtr),
        rts=rts,
        enter=checked("enter", model.check_enter, enter),
        backspace=checked("backspace", model.check_backspace, backspace),
        no_resize_notice=checked("no_resize_notice", model.check_no_resize_notice, no_resize_notice),
        shell=checked("shell", model.check_shell, shell),
        no_marker=checked("no_marker", model.check_no_marker, no_marker),
        platform=checked("platform", model.check_platform, platform),
        credential=checked("credential", model.check_credential_ref, credential),
        login_prompts=login_prompts,
        hop_vrf=checked("hop_vrf", model.check_hop_vrf, hop_vrf),
        hop_source=checked("hop_source", model.check_hop_source, hop_source),
    )


# ---- 書く ----
def _folder_data(folder: Folder) -> dict[str, Any]:
    permission = folder.llm_profiles
    if permission.mode == model.LIST_MODE:
        llm: Any = list(permission.profile_ids)
    else:
        llm = permission.mode
    prompts = folder.login_prompts
    data: dict[str, Any] = {
        "name": folder.name,
        "llm_profiles": llm,
        "must_approve": {item: folder.must_approve[item] for item in MUST_APPROVE_ITEMS},
        "folders": [_folder_data(child) for child in folder.children],
        "login_prompts": INHERIT if prompts is None else _prompts_data(prompts),
        "host_key_auto_accept": folder.host_key_auto_accept,
    }
    if folder.commands:  # REQ-26：中身があるときだけ書く（今の形を固定している既存のテストを壊さない）
        data["commands"] = [command_to_mapping(command) for command in folder.commands]
    if folder.always_approve:  # REQ-63：既定と違うときだけ書く（今の形を固定している既存のテストを壊さない）
        data["always_approve"] = [entry.to_dict() for entry in folder.always_approve]
    if folder.ai_shell_inherit_env != INHERIT:
        data["ai_shell_inherit_env"] = folder.ai_shell_inherit_env
    if folder.ai_shell_load_rc != INHERIT:
        data["ai_shell_load_rc"] = folder.ai_shell_load_rc
    if folder.rag_cases.mode != INHERIT:  # REQ-75：継承以外のときだけ書く（schema_version は "1" のまま）
        data["rag_cases"] = cases_value(folder.rag_cases)
    return data


def _prompts_data(prompts: LoginPrompts) -> dict[str, list[str]]:
    return {"username": list(prompts.username), "password": list(prompts.password)}


def to_data(devices: DeviceList) -> dict[str, Any]:
    """devices.json の中身（辞書）。"""
    return {
        "schema_version": SCHEMA_VERSION,
        "folders": [_folder_data(root) for root in devices.roots],
        "devices": [
            {
                "name": d.name,
                "host": d.host,
                "kind": d.kind,
                "port": d.port,
                "username": d.username,
                "encoding": d.encoding,
                "hostname": d.hostname,
                "folder": model.folder_text(d.folder),
                "key_file": d.key_file,
                "jump_hosts": list(d.jump_hosts),
                "keepalive": d.keepalive,
                "legacy_ssh": d.legacy_ssh,
                "data_bits": d.data_bits,
                "parity": d.parity,
                "stop_bits": d.stop_bits,
                "flow_control": d.flow_control,
                "dtr": d.dtr,
                "rts": d.rts,
                "enter": d.enter,
                "backspace": d.backspace,
                "credential": d.credential,
                "login_prompts": _prompts_data(d.login_prompts),
                "no_resize_notice": d.no_resize_notice,
                "shell": d.shell,
                "no_marker": d.no_marker,
                "platform": d.platform,
                "hop_vrf": d.hop_vrf,
                "hop_source": d.hop_source,
            }
            for d in devices.devices
        ],
    }


class FolderNotFoundError(DevicesFileError):
    """登録コマンドを書くフォルダが機器一覧にない。"""


def update_folder_commands(path: Path, folder_path: tuple[str, ...],
                           change: Callable[[tuple[RegisteredCommand, ...]], tuple[RegisteredCommand, ...]]) -> tuple[RegisteredCommand, ...]:
    """あるフォルダの登録コマンドだけを書き換える（REQ-26）。devices.json を読み、そのフォルダの ``commands`` を ``change`` の返す並びに
    置き換えて書く。ほかの欄（保護された設定を含む）は読んだまま書き戻すだけで、値は変えない。登録コマンドは保護された設定ではない
    ので、画面の登録コマンドの編集がこの口を使う。書いた並びを返す。フォルダが無ければ ``FolderNotFoundError``。"""
    try:
        with _write_lock(path):  # 読んでから書くまでの間、ほかのプロセスの保存を入れない
            devices = load_devices(path)
            folder = devices.folder(folder_path)
            if folder is None:
                raise FolderNotFoundError(f"{path}: そのフォルダが機器一覧にありません")
            folder.commands = change(folder.commands)
            save_devices(path, devices)
            return folder.commands
    except OSError as exc:
        raise DevicesFileError(f"{path}: ロックを取れません（{exc.strerror or type(exc).__name__}）") from None


def _write_lock(path: Path):  # noqa: ANN202
    """メモリに置く場所（モード②③）はプロセスの中だけなのでファイルのロックは要らない。それ以外は隣のロックファイルで排他にする。"""
    if memory.is_placed(path):
        return contextlib.nullcontext()
    return file_lock.locked(path)


def render_devices(devices: DeviceList) -> str:
    """devices.json の中身（JSON の文）。"""
    return json.dumps(to_data(devices), ensure_ascii=False, indent=2) + "\n"


def save_devices(path: Path, devices: DeviceList) -> None:
    """一覧を devices.json に書く。整合を確かめ、同じフォルダの一時ファイルに書いて fsync し、置き換える。
    メモリに置く場所（モード②③。REQ-33）なら、メモリへ書く。"""
    try:
        model.check_device_list(devices)
    except FieldError as exc:
        raise DevicesFileError(f"{path}: 書けません（{exc}）") from None
    try:
        text = render_devices(devices)
    except RecursionError:
        raise DevicesFileError(f"{path}: 書けません（フォルダの入れ子が深すぎます）") from None
    tmp_name: str | None = None
    try:
        if memory.is_placed(path):
            memory.write(path, text.encode("utf-8"))
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
    except OSError as exc:
        if tmp_name is not None:
            Path(tmp_name).unlink(missing_ok=True)
        raise DevicesFileError(f"{path}: 書けません（{exc.strerror or type(exc).__name__}）") from None
    except BaseException:
        if tmp_name is not None:
            Path(tmp_name).unlink(missing_ok=True)
        raise
