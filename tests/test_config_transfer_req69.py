"""REQ-69：設定の書き出し（.cpconf）に控え（secret-index.json）を入れない。取り込んだ先では、書いていない鍵は「分からない」から始まる。値はすべて架空。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from commandpilot.safety.transfer import importing
from commandpilot.safety.transfer.exporting import export_config
from commandpilot.settings.credentials.book import CredentialBook
from commandpilot.settings.secret_index import INDEX_NAME, SecretIndex
from commandpilot.settings.storage.indexed_secrets import IndexedSecretStore
from commandpilot.settings.transfer import bundle as bundles
from commandpilot.settings.transfer import cpconf
from tests.transfer_support import FAST_KDF, NOW, PASSPHRASE, Home

MARKER_SERVICE = "marker-service-req69"
MARKER_USER = "marker-user-req69"


@pytest.fixture
def source(tmp_path: Path) -> Home:
    return Home(tmp_path / "a").fill()


def _noted_store(home: Home) -> IndexedSecretStore:
    return IndexedSecretStore(home.store.service, SecretIndex.in_dir(home.credentials_file.parent))


def test_the_export_does_not_carry_the_note(source: Home):
    index = SecretIndex.in_dir(source.credentials_file.parent)
    index.record_saved(MARKER_SERVICE, MARKER_USER, tail="WXYZ")
    index.record_saved(source.store.service, "cred/lab-cred/login")
    assert (source.credentials_file.parent / INDEX_NAME).is_file()
    result = export_config(source.paths, source.root / "out.cpconf", bundles.ALL_KINDS, PASSPHRASE, audit=source.audit("gui"),
                           store=_noted_store(source), now=NOW, kdf=FAST_KDF)
    content = cpconf.decode(result.path.read_bytes(), PASSPHRASE)[1]
    text = json.dumps(content, ensure_ascii=False)
    for needle in (INDEX_NAME, MARKER_SERVICE, MARKER_USER, "recorded_at", "WXYZ", "secret-index"):
        assert needle not in text, needle
    assert INDEX_NAME not in result.path.read_bytes().decode("latin-1")
    assert not any("index" in key for key in content)  # 入れる物の一覧に、控えは無い


def test_exporting_with_passwords_through_a_noted_store_reads_but_leaves_the_note_correct(source: Home):
    store = _noted_store(source)
    export_config(source.paths, source.root / "out.cpconf", bundles.ALL_KINDS, PASSPHRASE, audit=source.audit("gui"), store=store, now=NOW,
                  kdf=FAST_KDF)
    index = SecretIndex.in_dir(source.credentials_file.parent)
    assert index.lookup(source.store.service, "cred/lab-cred/login").saved is True  # 書き出しで読んだ結果が、控えに残る
    assert all(entry.tail is None for entry in index.entries())


def test_after_an_import_the_unwritten_credentials_start_as_unknown(source: Home, tmp_path: Path):
    target = Home(tmp_path / "b")
    file = export_config(source.paths, source.root / "out.cpconf", bundles.DEFAULT_KINDS, PASSPHRASE, audit=source.audit("gui"),
                         store=source.store, now=NOW, kdf=FAST_KDF).path  # パスワードを入れない書き出し
    store = _noted_store(target)
    importing.apply_import(target.paths, importing.prepare_import(target.paths, file, PASSPHRASE), audit=target.audit("cli"), store=store,
                           confirmed=True, now=NOW)
    index = SecretIndex.in_dir(target.credentials_file.parent)
    assert all(entry.saved is False for entry in index.entries())  # 書いていない鍵が「保存済み」になることは無い（取り込みが読んで無かった分は、事実どおり「未設定」）
    book = CredentialBook(target.credentials_file, target.paths.devices_file, store)
    states = {**book.secret_states("lab-cred"), **book.secret_states("key-cred")}
    assert set(states.values()) <= {"unknown", "missing"}


def test_after_an_import_with_passwords_the_written_ones_are_saved(source: Home, tmp_path: Path):
    target = Home(tmp_path / "b")
    file = export_config(source.paths, source.root / "out.cpconf", bundles.ALL_KINDS, PASSPHRASE, audit=source.audit("gui"),
                         store=source.store, now=NOW, kdf=FAST_KDF).path
    store = _noted_store(target)
    importing.apply_import(target.paths, importing.prepare_import(target.paths, file, PASSPHRASE), audit=target.audit("cli"), store=store,
                           confirmed=True, now=NOW)
    book = CredentialBook(target.credentials_file, target.paths.devices_file, store)
    assert book.secret_states("lab-cred") == {"login": "saved", "enable": "saved"}  # 実際に書いた鍵は、事実どおり「保存済み」
    assert book.secret_states("key-cred") == {"ssh_key_passphrase": "saved"}
