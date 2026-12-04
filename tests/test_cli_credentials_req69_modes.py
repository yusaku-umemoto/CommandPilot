"""REQ-69：②③（覚え方がメモリのモード）では、``credentials list``・``credentials check`` は入口の守りのメモリの保管庫を読み、OS の保管庫に触れず、控えのファイルを書かない。

値はすべて架空。keyring はメモリ（conftest）。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from commandpilot.safety.transfer.exporting import export_config
from commandpilot.settings.config import STORAGE_FILE, STORAGE_MEMORY
from commandpilot.settings.secret_index import INDEX_NAME
from commandpilot.settings.transfer import bundle as bundles
from tests.test_cli_storage import run, set_mode
from tests.test_cli_config import SecretScript
from tests.transfer_support import ENABLE_SECRET, FAST_KDF, LOGIN_SECRET, NOW, PASSPHRASE, Home


@pytest.fixture
def empty(tmp_path: Path) -> Home:
    return Home(tmp_path / "new", cli=True)


@pytest.fixture
def last_file_with_passwords(tmp_path: Path) -> Path:
    source = Home(tmp_path / "a").fill()
    return export_config(source.paths, tmp_path / "last.cpconf", bundles.ALL_KINDS, PASSPHRASE, audit=source.audit("gui"),
                         store=source.store, now=NOW, kdf=FAST_KDF).path


def test_file_mode_reads_the_memory_store_and_never_the_os_store(empty: Home, last_file_with_passwords: Path, memory_keyring):
    memory_keyring.calls.clear()  # 書き出し元の準備の分
    set_mode(empty, STORAGE_FILE, last_file_with_passwords)
    code, out, err = run(["credentials", "list"], empty, secrets=SecretScript(PASSPHRASE))
    assert code == 0, err
    lines = [line.split() for line in out.splitlines()]
    row = next(parts for parts in lines if parts and parts[0] == "lab-cred")
    assert row[-2:] == ["保存済み", "保存済み"]  # メモリの保管庫に取り込んだパスワード
    assert LOGIN_SECRET not in out + err and ENABLE_SECRET not in out + err
    assert memory_keyring.calls == []  # OS の保管庫（キーチェーン）には触れない
    assert not (empty.root / INDEX_NAME).exists()  # 控えのファイルは書かない（再起動の後に嘘の「保存済み」を残さない）


def test_file_mode_check_reads_the_memory_and_says_so(empty: Home, last_file_with_passwords: Path, memory_keyring):
    memory_keyring.calls.clear()  # 書き出し元の準備の分
    set_mode(empty, STORAGE_FILE, last_file_with_passwords)
    code, out, err = run(["credentials", "check", "lab-cred"], empty, secrets=SecretScript(PASSPHRASE))
    assert code == 0, err
    assert "ログインのパスワード：保存済み" in out and "enable パスワード：保存済み" in out
    assert LOGIN_SECRET not in out + err
    assert memory_keyring.calls == [] and not (empty.root / INDEX_NAME).exists()


def test_memory_mode_is_empty_and_check_finds_no_name(empty: Home, memory_keyring):
    set_mode(empty, STORAGE_MEMORY)
    code, out, err = run(["credentials", "list"], empty, tty=False)
    assert code == 0 and "資格情報はありません" in out
    code, out, err = run(["credentials", "check", "lab-cred"], empty, tty=False)
    assert code == 2 and out == "" and "ありません" in err
    assert memory_keyring.calls == [] and not (empty.root / INDEX_NAME).exists()
