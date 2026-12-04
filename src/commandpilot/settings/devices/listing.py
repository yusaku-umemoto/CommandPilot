"""機器の一覧と、機器ごとの「効いている値」（許可・必ず承認・ホスト名）を返す（``devices list`` が使う）。

画面の機器一覧（REQ-20）には、フォルダの木と、名前で絞り込んだ木を返す（``device_tree``）。"""

from __future__ import annotations

from dataclasses import dataclass

from commandpilot.settings.devices import model
from commandpilot.settings.devices.model import Device, DeviceList, FieldError, Folder
from commandpilot.settings.llm_permission import PERMISSION_NONE, LlmPermission


class FolderNotFound(Exception):
    """``--folder`` で指したフォルダが一覧に無い。"""


@dataclass(frozen=True)
class DeviceRow:
    device: Device
    llm_profiles: tuple[str, ...]  # 効いている許可（許可なしは空。「すべてのプロファイル」のときも空で、``llm_all`` が真）
    must_approve: dict[str, bool]  # 効いている必ず承認（4項目）
    hostname: str | None  # 効いているホスト名（ADR-0016 の軽い確認に使う）
    llm_all: bool = False  # REQ-70：すべてのプロファイルを許す

    @property
    def folder_path(self) -> str:
        return model.folder_text(self.device.folder)


def list_devices(devices: DeviceList, folder: str | None = None, llm_default: LlmPermission = PERMISSION_NONE) -> list[DeviceRow]:
    """フォルダのパスと名前の順に並べて返す。folder を指すと、そのフォルダとその下の機器だけ。無いフォルダは FolderNotFound。
    ``llm_default`` は全体の既定の LLM の許可（REQ-70。フォルダの設定が上まで「引き継ぐ」ときに使う。ファイルの値）。"""
    prefix: tuple[str, ...] | None = None
    if folder is not None:
        try:
            prefix = model.parse_folder_path(folder)
        except FieldError as exc:
            raise FolderNotFound(str(exc)) from None
        if devices.chain(prefix) is None:
            raise FolderNotFound(f"フォルダがありません: {model.folder_text(prefix)}")
    rows = [
        DeviceRow(
            device=device,
            llm_profiles=devices.effective_llm_profiles(device, llm_default),
            must_approve=devices.effective_must_approve(device),
            hostname=model.effective_hostname(device),
            llm_all=devices.effective_llm(device, llm_default).is_all,
        )
        for device in devices.devices
        if prefix is None or device.folder[: len(prefix)] == prefix
    ]
    rows.sort(key=lambda row: (row.folder_path, row.device.name))
    return rows


# ---- 画面の機器一覧（REQ-20） ----


@dataclass(frozen=True)
class TreeDevice:
    name: str
    kind: str
    host: str


@dataclass(frozen=True)
class TreeFolder:
    name: str
    devices: tuple[TreeDevice, ...]
    children: tuple[TreeFolder, ...]


def device_tree(devices: DeviceList, query: str = "") -> tuple[TreeFolder, ...]:
    """フォルダの木（最上位のフォルダの並び）。フォルダは一覧のままの順、機器は名前の順（大文字小文字を区別しない）。

    ``query`` は機器名の部分一致（大文字小文字を区別しない。前後の空白は無視）。空でなければ、当たる機器だけを出し、
    当たる機器を含まないフォルダは出さない。フォルダの名前には当てない。読むだけで、一覧は変えない。
    """
    needle = query.strip().casefold()

    def build(folder: Folder, path: tuple[str, ...]) -> TreeFolder | None:
        own = sorted(
            (d for d in devices.devices if d.folder == path and (not needle or needle in d.name.casefold())),
            key=lambda d: d.name.casefold(),
        )
        children = tuple(
            node for child in folder.children if (node := build(child, (*path, child.name))) is not None
        )
        if needle and not own and not children:
            return None
        return TreeFolder(folder.name, tuple(TreeDevice(d.name, d.kind, d.host) for d in own), children)

    return tuple(node for root in devices.roots if (node := build(root, (root.name,))) is not None)
