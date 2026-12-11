"""REQ-65：乗り込みの自動ログインは、画面のふだんの接続と同じ保管庫（覚え方のモードで、OS とメモリを切り替えるもの）から読む。

モード②③（パスワードを OS の保管庫に入れない。ADR-0028 決定5）では、メモリの保管庫から読み、OS の保管庫には触れない。値はすべて架空。
"""

from __future__ import annotations

import json

import pytest

from commandpilot.flows import investigate_setup
from commandpilot.flows.hop_support import HopSecretsUnavailable, build_hop_support
from commandpilot.settings.credentials.book import AUTH_PASSWORD, CredentialBook
from commandpilot.settings.credentials.store import SecretStore
from commandpilot.settings.devices.model import DeviceList, Folder
from commandpilot.settings.paths import Locations
from commandpilot.settings.storage.memory_secrets import SwitchableSecretStore
from tests.safety.gate.support import make_device
from tests.test_cisco_cli_flow import rigs  # noqa: F401  (fixture)

PASSWORD = "pw-memory-123"


class ExplodingStore(SecretStore):
    """OS の保管庫の代わり：読まれたら試験を落とす。"""

    def get(self, username: str):  # noqa: ANN201
        raise AssertionError("OS の保管庫を読みに行った")

    def set(self, username: str, value: str) -> None:
        raise AssertionError("OS の保管庫へ書きに行った")

    def delete(self, username: str) -> bool:
        raise AssertionError("OS の保管庫を消しに行った")


def memory_book(tmp_path):  # noqa: ANN001, ANN201
    store = SwitchableSecretStore()
    store._os = ExplodingStore()  # noqa: SLF001 - OS の保管庫を差し替える（試験）
    store.use_memory()
    book = CredentialBook(tmp_path / "credentials.toml", tmp_path / "devices.json", store)
    book.add("db-cred", "dbadmin", AUTH_PASSWORD, PASSWORD)
    return book, store


def test_login_material_is_read_from_the_memory_store_and_never_from_the_os_store(tmp_path):
    book, _store = memory_book(tmp_path)
    device = make_device("db01", ("本番",), host="192.0.2.30", username=None, credential="db-cred")
    devices = DeviceList(roots=[Folder("本番")], devices=[device])
    support = build_hop_support(devices, book=book, user_rules_dir=None, can_type=True)
    login = support.login_for(device)
    assert login.username == "dbadmin"  # 認証情報のユーザー名
    assert login.read_password is not None and login.read_password() == PASSWORD  # メモリの保管庫から読めた
    assert support.username_for(device) == "dbadmin"


def test_without_a_book_there_is_no_reader_so_a_human_is_asked(tmp_path):
    device = make_device("db01", ("本番",), host="192.0.2.30", username="dbadmin", credential="db-cred")
    support = build_hop_support(DeviceList(roots=[Folder("本番")], devices=[device]), book=None, user_rules_dir=None, can_type=True)
    login = support.login_for(device)
    assert login.read_password is None and login.username == "dbadmin"


def test_the_screen_preparation_uses_the_book_it_is_given(rigs, tmp_path):  # noqa: F811
    rig = rigs(tmp_path)
    path = rig.root / "devices.json"
    data = json.loads(path.read_text("utf-8"))
    data["devices"][0]["credential"] = "db-cred"
    data["devices"][0]["username"] = None
    path.write_text(json.dumps(data, ensure_ascii=False), "utf-8")
    book, _store = memory_book(tmp_path)
    locations = Locations(rig.root, rig.root / "config.toml", rig.root / "data")
    prepared = investigate_setup.prepare(locations, device_name="core1", ask="状態を調べて", profile_id=None, book=book)
    assert isinstance(prepared, investigate_setup.Prepared) and prepared.hop is not None
    device = prepared.protected.devices.find_device("core1")
    assert prepared.hop.can_type is True
    login = prepared.hop.login_for(device)
    assert login.read_password is not None and login.read_password() == PASSWORD  # 画面の保管庫（メモリ）から読む
    none = investigate_setup.prepare(locations, device_name="core1", ask="状態を調べて", profile_id=None, book=None)
    assert none.hop.login_for(device).read_password is None  # 認証情報なし：人に回す


# ---- REQ-66：行き先の認証情報の秘密を、伏せ字の一覧へ返す（secrets_for）----

ENABLE = "enable-memory-456"


def _devices_with(device):  # noqa: ANN001, ANN202
    return DeviceList(roots=[Folder("本番")], devices=[device])


def test_secrets_for_returns_the_login_and_privileged_passwords_from_the_memory_store(tmp_path):
    store = SwitchableSecretStore()
    store._os = ExplodingStore()  # noqa: SLF001 - OS の保管庫には触れない
    store.use_memory()
    book = CredentialBook(tmp_path / "credentials.toml", tmp_path / "devices.json", store)
    book.add("net-cred", "netadmin", AUTH_PASSWORD, PASSWORD, enable=ENABLE)
    device = make_device("rtr1", ("本番",), host="192.0.2.40", username=None, credential="net-cred")
    support = build_hop_support(_devices_with(device), book=book, user_rules_dir=None, can_type=True)
    assert set(support.secrets_for(device)) == {PASSWORD, ENABLE}


def test_secrets_for_is_empty_without_a_credential_or_when_the_name_is_not_in_the_list(tmp_path):
    book, _store = memory_book(tmp_path)
    none = make_device("db01", ("本番",), host="192.0.2.30", username="dbadmin", credential=None)
    missing = make_device("db02", ("本番",), host="192.0.2.31", username=None, credential="no-such-cred")
    support = build_hop_support(DeviceList(roots=[Folder("本番")], devices=[none, missing]), book=book, user_rules_dir=None, can_type=True)
    assert support.secrets_for(none) == () and support.secrets_for(missing) == ()


def test_secrets_for_is_empty_without_a_book():
    device = make_device("db01", ("本番",), host="192.0.2.30", username="dbadmin", credential="db-cred")
    support = build_hop_support(_devices_with(device), book=None, user_rules_dir=None, can_type=True)
    assert support.secrets_for(device) == ()


def test_secrets_for_stops_the_hop_when_the_store_or_the_list_fails(tmp_path):
    """2026-12-09 の直し：読めないときに空を返して乗り込みを続けると、行き先のパスワードが伏せ字の一覧に入らない（fail-open）。止める側の例外を出す。"""
    device = make_device("db01", ("本番",), host="192.0.2.30", username=None, credential="db-cred")

    class BrokenBook:
        def list(self):  # noqa: ANN202
            raise OSError("一覧が読めない")

        def known_secrets(self, name):  # noqa: ANN001, ANN202
            raise RuntimeError("想定外の誤り")

    support = build_hop_support(_devices_with(device), book=BrokenBook(), user_rules_dir=None, can_type=True)  # type: ignore[arg-type]
    with pytest.raises(HopSecretsUnavailable):
        support.secrets_for(device)

    book, _store = memory_book(tmp_path)

    class BrokenStoreBook:
        def list(self):  # noqa: ANN202
            return book.list()

        def known_secrets(self, name):  # noqa: ANN001, ANN202
            raise RuntimeError("保管庫が想定外の誤りを返した")

    support = build_hop_support(_devices_with(device), book=BrokenStoreBook(), user_rules_dir=None, can_type=True)  # type: ignore[arg-type]
    with pytest.raises(HopSecretsUnavailable) as caught:
        support.secrets_for(device)
    assert PASSWORD not in str(caught.value)


def test_the_bridge_passes_its_own_book_to_the_panes():
    """画面のブリッジは、ふだんの接続の自動ログインと同じ ``Api._book`` を、AI の欄へ渡す。"""
    import inspect

    from commandpilot.gui import bridge
    from commandpilot.gui.ai_pane import AiPanes

    assert "book_provider" in inspect.signature(AiPanes.__init__).parameters
    source = inspect.getsource(bridge.Api.__init__)
    assert "book_provider=lambda: self._book" in source
