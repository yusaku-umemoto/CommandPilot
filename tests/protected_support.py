"""保護された設定（REQ-25）のテストの共通の道具。値はすべて架空。

``World``：設定ファイル（config.toml・devices.json）と監査ログの置き場所と、それを読み書きする小道具。
「画面で保存した記録」は ``save_on_screen``（protected_setting_changed）と ``place_on_screen``（device_placed）で足す。
"""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

from commandpilot.safety.audit import AuditLog
from commandpilot.safety.protected import guard, values
from commandpilot.safety.protected.guard import Effective, ProtectedPaths
from commandpilot.safety.protected.values import Value
from commandpilot.settings.config import Config, save_config
from commandpilot.settings.devices import model
from commandpilot.settings.devices.model import INHERIT, Device, DeviceList, Folder
from commandpilot.settings.devices.store import load_devices, save_devices

ID_A = "a" * 32
ID_B = "b" * 32
ID_C = "c" * 32


def make_device(name: str, folder: tuple[str, ...], **kw) -> Device:
    base = dict(host="192.0.2.10", kind="ssh", port=22, username="admin", encoding="utf-8", hostname=None)
    base.update(kw)
    return Device(name=name, folder=folder, **base)


def sample_devices() -> DeviceList:
    """東京 > 本社 > コア と 東京 > 支社、大阪。フォルダはすべて「引き継ぐ」。機器は3台。"""
    core = Folder("コア")
    hq = Folder("本社", children=[core])
    branch = Folder("支社")
    tokyo = Folder("東京", children=[hq, branch])
    osaka = Folder("大阪")
    return DeviceList(
        roots=[tokyo, osaka],
        devices=[
            make_device("core1", ("東京", "本社", "コア"), host="192.0.2.11"),
            make_device("hq1", ("東京", "本社"), host="192.0.2.12"),
            make_device("osaka1", ("大阪",), host="198.51.100.5"),
        ],
    )


class World:
    def __init__(self, tmp_path: Path) -> None:
        self.settings_dir = tmp_path / "settings"
        self.config_file = self.settings_dir / "config.toml"
        self.devices_file = self.settings_dir / "devices.json"
        self.audit_file = tmp_path / "data" / "audit" / "audit.jsonl"
        self.paths = ProtectedPaths(self.config_file, self.devices_file, self.audit_file)

    # ---- ファイル ----
    def write_devices(self, devices: DeviceList | None = None) -> DeviceList:
        devices = devices if devices is not None else sample_devices()
        save_devices(self.devices_file, devices)
        return devices

    def read_devices(self) -> DeviceList:
        return load_devices(self.devices_file)

    def write_config(self, config: Config) -> None:
        save_config(config, self.config_file)

    def edit_devices(self, edit) -> None:
        """今の devices.json を読み、``edit(devices)`` で直して書く（手で書き換えたのと同じ）。"""
        devices = self.read_devices()
        edit(devices)
        save_devices(self.devices_file, devices)

    def edit_config(self, **safety) -> None:
        from commandpilot.settings.config import load_config

        config = load_config(self.config_file)
        save_config(replace(config, safety=replace(config.safety, **safety)), self.config_file)

    # ---- 監査ログ ----
    def log(self, entrance: str = "gui") -> AuditLog:
        return AuditLog(self.audit_file, entrance=entrance)

    def save_on_screen(self, place: str, setting: str, after: Value, before: Value = None, entrance: str = "gui") -> None:
        self.log(entrance).record("protected_setting_changed", place=place, setting=setting, before=before, after=after)

    def place_on_screen(self, device: str, folder: str, source: str = "screen", entrance: str = "gui") -> None:
        self.log(entrance).record("device_placed", device=device, folder=folder, source=source)

    def confirm_everything(self) -> int:
        """いまのファイルの保護された値を、すべて「画面で保存した値」にする（手での書き換えを全部確かめたことにする）。"""
        effective = self.effective()
        written = 0
        for item in values.file_values(effective.config, effective.devices):
            saved = effective.saved.get(item.place, item.setting)
            if saved == item.value and type(saved) is type(item.value):
                continue
            device = values.parse_device_place(item.place)
            if device is not None:
                self.place_on_screen(device, str(item.value))
            else:
                self.save_on_screen(item.place, item.setting, item.value, before=saved)
            written += 1
        return written

    def audit_entries(self) -> list[dict]:
        if not self.audit_file.exists():
            return []
        return [json.loads(line) for line in self.audit_file.read_text("utf-8").splitlines()]

    def audit_kinds(self) -> list[str]:
        return [entry["kind"] for entry in self.audit_entries()]

    # ---- 効く値 ----
    def effective(self) -> Effective:
        return guard.load_effective(self.paths)


def loosen_folder(devices: DeviceList, path: tuple[str, ...], **changes) -> None:
    """フォルダの値をその場で緩める・変える（must_approve は項目名→値、llm_profiles・host_key_auto_accept はそのまま）。"""
    folder = devices.folder(path)
    assert folder is not None
    for key, value in changes.items():
        if key == "llm_profiles":
            folder.llm_profiles = value
        elif key == "host_key_auto_accept":
            folder.host_key_auto_accept = value
        else:
            assert key in model.MUST_APPROVE_ITEMS
            folder.must_approve = {**folder.must_approve, key: value}


__all__ = ["ID_A", "ID_B", "ID_C", "INHERIT", "World", "loosen_folder", "make_device", "sample_devices"]
