"""REQ-69：秘密の控え secret-index.json（settings/secret_index.py）と、控えつきの保管庫（settings/storage/indexed_secrets.py）。

値はすべて架空。OS の保管庫は conftest のメモリの keyring（本物のキーチェーンには触れない）。
"""

from __future__ import annotations

import json
import threading
from pathlib import Path

import pytest

from commandpilot.settings.credentials.errors import KeyringUnavailable
from commandpilot.settings.secret_index import INDEX_NAME, SecretIndex
from commandpilot.settings.storage.indexed_secrets import IndexedSecretStore
from commandpilot.settings.storage.memory_secrets import MemorySecretStore, SwitchableSecretStore, mark_missing, stored_state

SERVICE = "CommandPilot-dev"
PASSWORD = "Fake-Login-Pass-1"
API_KEY = "ZZ-fake-api-key-0123456789WXYZ"


def test_the_file_sits_beside_the_given_file_and_the_folder_is_never_created(tmp_path: Path):
    index = SecretIndex.beside(tmp_path / "llm-profiles.json")
    assert index.path == tmp_path / INDEX_NAME == SecretIndex.in_dir(tmp_path).path
    missing = SecretIndex.in_dir(tmp_path / "no-such-folder")
    missing.record_saved("svc", "user")
    assert not (tmp_path / "no-such-folder").exists()  # フォルダが無ければ書かない
    assert missing.lookup("svc", "user") is None


def test_write_lookup_and_forget(tmp_path: Path):
    index = SecretIndex.in_dir(tmp_path)
    assert index.lookup("svc", "a") is None  # 無い＝分からない
    index.record_saved("svc", "a", tail="WXYZ")
    index.record_saved("svc", "b")
    index.record_missing("svc", "c")
    a, b, c = (index.lookup("svc", name) for name in "abc")
    assert (a.saved, a.tail) == (True, "WXYZ") and (b.saved, b.tail) == (True, None) and (c.saved, c.tail) == (False, None)
    assert a.recorded_at and a.recorded_at.count("T") == 1  # 日時つき
    assert index.lookup("other", "a") is None  # service が違えば別の鍵
    index.forget("svc", "a")
    assert index.lookup("svc", "a") is None and index.lookup("svc", "b") is not None
    index.forget_where(lambda entry: entry.service == "svc")
    assert index.entries() == ()


def test_the_file_has_the_agreed_shape_and_a_tail_only_when_given_and_short(tmp_path: Path):
    index = SecretIndex.in_dir(tmp_path)
    index.record_saved("svc", "a", tail="WXYZ")
    index.record_saved("svc", "b", tail="too-long-for-a-tail")  # 4文字を超える物は書かない
    data = json.loads((tmp_path / INDEX_NAME).read_text("utf-8"))
    assert data["schema_version"] == "1"
    assert {(item["service"], item["username"]): item["tail"] for item in data["secrets"]} == {("svc", "a"): "WXYZ", ("svc", "b"): None}
    assert set(data["secrets"][0]) == {"service", "username", "saved", "recorded_at", "tail"}


def test_sync_writes_only_when_the_state_changes(tmp_path: Path):
    index = SecretIndex.in_dir(tmp_path)
    index.sync("svc", "a", saved=True, tail="WXYZ")
    first = index.lookup("svc", "a").recorded_at
    mtime = (tmp_path / INDEX_NAME).stat().st_mtime_ns
    index.sync("svc", "a", saved=True, tail="WXYZ")  # 同じ状態：書かない
    assert (tmp_path / INDEX_NAME).stat().st_mtime_ns == mtime and index.lookup("svc", "a").recorded_at == first
    index.sync("svc", "a", saved=False)
    assert index.lookup("svc", "a").saved is False


@pytest.mark.parametrize("text", ["not json {{{", "[]", '{"schema_version": "2", "secrets": []}', '{"schema_version": "1", "secrets": 3}', ""])
def test_a_broken_file_is_all_unknown_and_is_rebuilt_on_the_next_write(tmp_path: Path, text: str):
    (tmp_path / INDEX_NAME).write_text(text, encoding="utf-8")
    index = SecretIndex.in_dir(tmp_path)
    assert index.lookup("svc", "a") is None and index.entries() == ()
    index.record_saved("svc", "a")
    assert index.lookup("svc", "a").saved is True


def test_bad_entries_are_skipped_and_good_ones_are_kept(tmp_path: Path):
    good = {"service": "svc", "username": "ok", "saved": True, "recorded_at": "2026-11-24T10:00:00+09:00", "tail": None}
    bad = [{"service": "svc", "username": "x", "saved": "yes", "recorded_at": "t", "tail": None}, 5,
           {"service": "svc", "username": "y", "saved": True, "recorded_at": "t", "tail": "12345"}]
    (tmp_path / INDEX_NAME).write_text(json.dumps({"schema_version": "1", "secrets": [good, *bad]}), encoding="utf-8")
    assert [e.username for e in SecretIndex.in_dir(tmp_path).entries()] == ["ok"]


def test_concurrent_writers_do_not_corrupt_the_file(tmp_path: Path):
    def write(n: int) -> None:
        index = SecretIndex.in_dir(tmp_path)  # 別の入れ物（画面と CLI のように）
        for k in range(10):
            index.record_saved("svc", f"u{n}-{k}")

    threads = [threading.Thread(target=write, args=(n,)) for n in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    entries = SecretIndex.in_dir(tmp_path).entries()
    assert len(entries) == 60  # 1件も落ちず、ファイルも壊れない
    json.loads((tmp_path / INDEX_NAME).read_text("utf-8"))
    assert not [p for p in tmp_path.iterdir() if p.name.endswith(".tmp")]


def test_an_unwritable_place_does_not_raise(tmp_path: Path):
    (tmp_path / INDEX_NAME).mkdir()  # ファイルの場所がフォルダ：置き換えられない
    SecretIndex.in_dir(tmp_path).record_saved("svc", "a")  # 例外にしない（保存そのものは成り立っているため）
    assert SecretIndex.in_dir(tmp_path).lookup("svc", "a") is None


# ---- 控えつきの保管庫：秘密の値がファイルに入らない ----


def test_the_indexed_store_writes_the_note_and_never_the_secret(tmp_path: Path, memory_keyring):
    store = IndexedSecretStore(SERVICE, SecretIndex.in_dir(tmp_path))
    store.set("cred/a/login", PASSWORD)
    store.set_empty("cred/a/enable")
    text = (tmp_path / INDEX_NAME).read_text("utf-8")
    assert PASSWORD not in text and "empty-password" not in text
    data = {(i["service"], i["username"]): i for i in json.loads(text)["secrets"]}
    assert data[(SERVICE, "cred/a/login")]["saved"] is True and data[(SERVICE, "cred/a/login")]["tail"] is None  # パスワードは末尾も書かない
    assert data[(SERVICE, "cred/a/enable")]["saved"] is True and data[(SERVICE, "cred/a/enable")]["tail"] is None
    assert store.state("cred/a/login") == "saved" and store.state("cred/a/none") == "unknown"
    assert [c[0] for c in memory_keyring.calls] == ["set", "set"]  # 状態を見るために読んでいない


def test_the_indexed_store_forgets_on_delete_and_marks_missing_on_request(tmp_path: Path, memory_keyring):
    store = IndexedSecretStore(SERVICE, SecretIndex.in_dir(tmp_path))
    store.set("cred/a/login", PASSWORD)
    assert store.delete("cred/a/login") is True
    assert store.state("cred/a/login") == "unknown" and "cred/a/login" not in (tmp_path / INDEX_NAME).read_text("utf-8")  # 名前を残さない
    assert store.delete("cred/a/login") is False  # もともと無い
    store.mark_missing("cred/a/enable")
    assert store.state("cred/a/enable") == "missing"


def test_reading_repairs_the_note_in_both_directions(tmp_path: Path, memory_keyring):
    store = IndexedSecretStore(SERVICE, SecretIndex.in_dir(tmp_path))
    store.set("cred/a/login", PASSWORD)
    memory_keyring.items.clear()  # ほかのアプリで消した
    assert store.state("cred/a/login") == "saved"  # 控えは古いまま（読まない）
    assert store.get("cred/a/login") is None
    assert store.state("cred/a/login") == "missing"  # 使うときに分かって直った
    memory_keyring.items[(SERVICE, "cred/a/login")] = PASSWORD  # 逆：ほかのアプリで入れた
    assert store.get("cred/a/login") == PASSWORD
    assert store.state("cred/a/login") == "saved"


def test_an_unavailable_vault_leaves_the_note_alone(tmp_path: Path, memory_keyring):
    store = IndexedSecretStore(SERVICE, SecretIndex.in_dir(tmp_path))
    store.set("cred/a/login", PASSWORD)
    memory_keyring.fail_on.add("cred/a/login")
    with pytest.raises(KeyringUnavailable):
        store.get("cred/a/login")
    assert store.state("cred/a/login") == "saved"
    with pytest.raises(KeyringUnavailable):
        store.delete("cred/a/login")
    assert store.state("cred/a/login") == "saved"
    with pytest.raises(KeyringUnavailable):
        store.set("cred/a/login", PASSWORD)


def test_the_switchable_store_notes_only_the_os_side(tmp_path: Path, memory_keyring):
    index = SecretIndex.in_dir(tmp_path)
    switchable = SwitchableSecretStore(SERVICE, index)
    switchable.set("cred/a/login", PASSWORD)
    assert stored_state(switchable, "cred/a/login") == "saved" and switchable.index is index
    switchable.use_memory(MemorySecretStore(SERVICE))
    switchable.set("cred/m/login", PASSWORD)  # メモリのモード：控えには書かない
    assert index.lookup(SERVICE, "cred/m/login") is None
    assert stored_state(switchable, "cred/m/login") == "saved" and stored_state(switchable, "cred/a/login") == "missing"  # メモリを見る
    mark_missing(switchable, "cred/m/enable")
    assert index.lookup(SERVICE, "cred/m/enable") is None
    assert [c[0] for c in memory_keyring.calls] == ["set"]  # OS の保管庫は、最初の1回の書きだけ
    switchable.use_os()
    assert stored_state(switchable, "cred/a/login") == "saved"


def test_a_plain_store_has_no_note(tmp_path: Path):
    from commandpilot.settings.credentials.store import SecretStore

    assert stored_state(SecretStore(SERVICE), "cred/a/login") == "unknown"
    assert stored_state(IndexedSecretStore(SERVICE, None), "cred/a/login") == "unknown"
