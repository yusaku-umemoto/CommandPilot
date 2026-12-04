"""設定の覚え方（REQ-33）：メモリの置き場所（settings/storage/memory.py）とメモリの保管庫。値はすべて架空。keyring はメモリ（conftest）。"""

from __future__ import annotations

import threading
from pathlib import Path

import keyring
import pytest

from commandpilot.settings.credentials.book import Credential, CredentialsFileError, load_credentials, save_credentials
from commandpilot.settings.storage.memory_secrets import MemorySecretStore, SwitchableSecretStore
from commandpilot.settings.credentials.naming import credential_username
from commandpilot.settings.credentials.store import SecretStore
from commandpilot.settings.devices.model import DeviceList, Folder
from commandpilot.settings.devices.store import DevicesFileError, load_devices, save_devices
from commandpilot.settings.registered.model import RegisteredCommand
from commandpilot.settings.registered.store import RegisteredFileError, load_commands, save_commands
from commandpilot.settings.storage import memory
from commandpilot.terminal.host_key_accept import add_imported_host_keys
from commandpilot.terminal.known_hosts import KnownHostsError, load_known_hosts
from tests.protected_support import make_device
from tests.transfer_support import make_record

SECRET = "Fake-Memory-Secret-1"


def places(root: Path) -> dict[str, Path]:
    return {"devices": root / "settings" / "devices.json", "credentials": root / "settings" / "credentials.toml",
            "commands": root / "settings" / "commands.toml", "known_hosts": root / "data" / "known_hosts.json"}


def device_list(name: str = "core1") -> DeviceList:
    return DeviceList(roots=[Folder("東京")], devices=[make_device(name, ("東京",), host="192.0.2.11")])


def written_files(root: Path) -> list[str]:
    return sorted(str(p.relative_to(root)) for p in root.rglob("*") if p.is_file())


@pytest.fixture
def root(tmp_path: Path) -> Path:
    (tmp_path / "settings").mkdir()
    (tmp_path / "data").mkdir()
    return tmp_path


def test_without_a_placement_the_stores_use_files_as_before(root: Path):
    """メモリに置いていなければ、今のファイルの処理をそのまま通る（①の動きは変わらない）。"""
    place = places(root)
    save_devices(place["devices"], device_list())
    save_credentials(place["credentials"], (Credential("lab", "admin", "password", None, False),))
    save_commands(place["commands"], (RegisteredCommand("版を見る", "show version\n"),))
    add_imported_host_keys(place["known_hosts"], {"192.0.2.11:22": make_record("192.0.2.11:22")}, audit=lambda record: None)
    assert written_files(root) == ["data/known_hosts.json", "settings/commands.toml", "settings/credentials.toml", "settings/devices.json"]
    assert not memory.is_active()
    assert [d.name for d in load_devices(place["devices"]).devices] == ["core1"]


def test_a_placed_location_is_read_and_written_in_memory_only(root: Path):
    place = places(root)
    memory.place(place.values())
    assert memory.is_active() and all(memory.is_placed(path) for path in place.values())
    # 何も書かれていなければ、ファイルが無いのと同じ（空）
    assert load_devices(place["devices"]).devices == [] and load_credentials(place["credentials"]) == ()
    assert load_commands(place["commands"]) == () and load_known_hosts(place["known_hosts"]).hosts == {}
    save_devices(place["devices"], device_list())
    save_credentials(place["credentials"], (Credential("lab", "admin", "password", None, True),))
    save_commands(place["commands"], (RegisteredCommand("版を見る", "show version\n"),))
    result = add_imported_host_keys(place["known_hosts"], {"192.0.2.11:22": make_record("192.0.2.11:22", device="core1")},
                                    audit=lambda record: None)
    assert len(result.added) == 1
    assert written_files(root) == []  # 手元には何もできない（一時ファイルも残らない）
    assert [d.name for d in load_devices(place["devices"]).devices] == ["core1"]
    assert [c.name for c in load_credentials(place["credentials"])] == ["lab"]
    assert [c.name for c in load_commands(place["commands"])] == ["版を見る"]
    assert list(load_known_hosts(place["known_hosts"]).hosts) == ["192.0.2.11:22"]


def test_an_existing_local_file_is_not_read_while_the_location_is_placed(root: Path):
    place = places(root)
    save_devices(place["devices"], device_list("local1"))  # 手元に前からあるファイル
    memory.place(place.values())
    assert load_devices(place["devices"]).devices == []  # メモリが優先（手元のファイルは読まない）
    save_devices(place["devices"], device_list("mem1"))
    memory.release()
    assert [d.name for d in load_devices(place["devices"]).devices] == ["local1"]  # 手元のファイルは書き換わっていない


def test_a_not_ready_place_refuses_writes_with_the_reason_and_reads_keep_working(root: Path):
    place = places(root)
    memory.place(place.values())
    memory.set_ready(False)
    assert memory.is_ready() is False
    with pytest.raises(DevicesFileError) as caught:
        save_devices(place["devices"], device_list())
    assert "先に前回のファイルの扱いを選んでください" in str(caught.value)
    with pytest.raises(CredentialsFileError):
        save_credentials(place["credentials"], (Credential("lab", "admin", "password", None, False),))
    with pytest.raises(RegisteredFileError):
        save_commands(place["commands"], (RegisteredCommand("a", "show clock\n"),))
    with pytest.raises(KnownHostsError):
        add_imported_host_keys(place["known_hosts"], {"192.0.2.11:22": make_record("192.0.2.11:22")}, audit=lambda record: None)
    assert load_devices(place["devices"]).devices == [] and written_files(root) == []
    memory.set_ready(True)
    save_devices(place["devices"], device_list())  # 使える状態になれば書ける
    assert len(load_devices(place["devices"]).devices) == 1


def test_the_local_view_mark_works_only_in_its_own_thread(root: Path):
    """「手元を見る」の印は、そのスレッドの中だけで効く（ほかのスレッドは、メモリのまま）。"""
    place = places(root)
    memory.place(place.values())
    other: list[bool] = []
    inside: list[bool] = []
    with memory.local_view():
        inside.append(memory.is_placed(place["devices"]))
        save_devices(place["devices"], device_list("local1"))  # このスレッドは手元のファイルへ
        worker = threading.Thread(target=lambda: other.append(memory.is_placed(place["devices"])))
        worker.start()
        worker.join()
    assert inside == [False] and other == [True]
    assert memory.is_placed(place["devices"])  # 外へ出れば、また効く
    assert (place["devices"]).exists() and load_devices(place["devices"]).devices == []  # メモリには入っていない


def test_the_listener_hears_each_write_once_and_a_batch_only_at_the_end(root: Path):
    place = places(root)
    heard: list[tuple[str, ...]] = []
    memory.place(place.values())
    memory.add_listener(heard.append)
    save_devices(place["devices"], device_list())
    assert len(heard) == 1
    with memory.batch():
        save_credentials(place["credentials"], (Credential("lab", "admin", "password", None, False),))
        save_commands(place["commands"], (RegisteredCommand("a", "show clock\n"),))
        assert len(heard) == 1  # まとめる間は知らせない
    assert len(heard) == 2 and len(heard[1]) == 2  # 最後に1回（2か所分）
    with memory.muted():
        save_devices(place["devices"], device_list("x1"))
    assert len(heard) == 2
    memory.remove_listener(heard.append)


def test_a_listener_that_raises_does_not_break_the_write(root: Path):
    place = places(root)
    memory.place(place.values())

    def broken(keys: tuple[str, ...]) -> None:
        raise RuntimeError("受け手の失敗")

    memory.add_listener(broken)
    save_devices(place["devices"], device_list())
    assert len(load_devices(place["devices"]).devices) == 1


def test_the_digest_follows_the_memory_content(root: Path):
    place = places(root)
    memory.place(place.values())
    empty = memory.snapshot_digest()
    assert memory.digest(place["devices"]) == ""
    save_devices(place["devices"], device_list())
    assert memory.digest(place["devices"]) != "" and memory.snapshot_digest() != empty


def test_a_write_to_an_unplaced_location_is_an_error(root: Path):
    memory.place([places(root)["devices"]])
    with pytest.raises(KeyError):
        memory.write(places(root)["credentials"], b"x")


# ---- メモリの保管庫・切り替えられる保管庫 ----
def test_the_memory_store_keeps_values_only_in_memory_and_does_not_show_them():
    store = MemorySecretStore("CommandPilot-test-memory")
    store.set("cred/a/login", SECRET)
    store.set_empty("cred/b/login")
    assert store.get("cred/a/login") == SECRET and store.get("cred/b/login") == "" and store.get("cred/none/login") is None
    assert SECRET not in repr(store) and store.count() == 2
    assert keyring.get_password("CommandPilot-test-memory", "cred/a/login") is None  # OS の保管庫には入っていない
    assert store.delete("cred/a/login") is True and store.delete("cred/a/login") is False


def test_the_memory_store_tells_the_listener_when_a_value_changes():
    heard: list[tuple[str, ...]] = []
    memory.add_listener(heard.append)
    store = MemorySecretStore()
    store.set("cred/a/login", SECRET)
    store.delete("cred/a/login")
    store.delete("cred/a/login")  # 無かったものを消しても変わらない
    assert heard == [("secrets",), ("secrets",)]


def test_the_switchable_store_swaps_between_the_os_store_and_the_memory_store():
    switchable = SwitchableSecretStore("CommandPilot-test-switch")
    name = credential_username("lab", "login")
    switchable.set(name, "os-value-1")
    assert SecretStore("CommandPilot-test-switch").get(name) == "os-value-1" and not switchable.uses_memory
    memory_store = switchable.use_memory()
    assert switchable.uses_memory and switchable.get(name) is None  # OS の値は見えない
    switchable.set(name, SECRET)
    assert memory_store.get(name) == SECRET and SecretStore("CommandPilot-test-switch").get(name) == "os-value-1"  # OS は変わらない
    assert SECRET not in repr(switchable)
    switchable.use_os()
    assert switchable.get(name) == "os-value-1" and switchable.memory_store is None


def test_the_api_key_store_is_not_touched_by_the_switch(monkeypatch):
    """AI の API キーは別の部品が OS の保管庫から読む（どのモードでも変わらない）。この保管庫を通らない。"""
    import inspect

    from commandpilot.settings import llm_keys

    source = inspect.getsource(llm_keys)
    assert "SwitchableSecretStore" not in source and "MemorySecretStore" not in source and "keyring" in source
