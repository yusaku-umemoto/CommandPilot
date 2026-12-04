"""設定の書き出しファイル（.cpconf）の形と暗号（REQ-32。ADR-0028 決定3・4）。値はすべて架空。scrypt は速くした強さで流す（既定の強さのテストは別に1本）。"""

from __future__ import annotations

import base64
import json
from datetime import datetime

import pytest

from commandpilot.settings.transfer import bundle as bundles
from commandpilot.settings.transfer import cpconf
from commandpilot.settings.transfer.cpconf import CpconfError, KdfParams
from tests.transfer_support import FAST_KDF, NOW, PASSPHRASE

CONTENT = {"schema_version": 1, "contents": ["devices"], "devices": {"core-router-tokyo": "192.0.2.11", "pw": "Fake-Secret-77"}}


def encode(passphrase: str | None = PASSPHRASE, content: dict | None = None) -> bytes:
    return cpconf.encode(CONTENT if content is None else content, passphrase, app_version="0.0.1", now=NOW, kdf=FAST_KDF)


def tamper(raw: bytes, edit) -> bytes:
    document = json.loads(raw)
    edit(document)
    return json.dumps(document).encode("utf-8")


def flip(text: str) -> str:
    """1文字だけ変える（base64 の文字のまま）。"""
    return ("B" if text[0] != "B" else "C") + text[1:]


# ---- 形 ----
def test_an_encrypted_file_has_the_fixed_shape():
    document = json.loads(encode())
    assert document["format"] == "commandpilot-config" and document["version"] == 1 and document["encrypted"] is True
    assert datetime.fromisoformat(document["created"]).utcoffset() is not None
    assert document["app_version"] == "0.0.1"
    assert document["kdf"] == {"name": "scrypt", "salt": document["kdf"]["salt"], "n": 16, "r": 8, "p": 1}
    assert len(base64.b64decode(document["kdf"]["salt"])) == 16 and len(base64.b64decode(document["nonce"])) == 12
    assert isinstance(document["data"], str)
    assert set(document) == {"format", "version", "encrypted", "created", "app_version", "kdf", "nonce", "data"}


def test_a_plain_file_keeps_the_content_readable():
    raw = encode(None)
    document = json.loads(raw)
    assert document["encrypted"] is False and "kdf" not in document and "nonce" not in document
    assert document["data"] == CONTENT
    assert "192.0.2.11" in raw.decode("utf-8")
    header, content = cpconf.decode(raw, None)
    assert content == CONTENT and header.encrypted is False and header.created == NOW


def test_the_file_is_utf8_json_and_the_extension_is_cpconf():
    raw = encode()
    assert json.loads(raw.decode("utf-8"))
    assert cpconf.EXTENSION == ".cpconf"


# ---- 暗号化して戻る ----
def test_encrypting_and_decrypting_returns_the_same_content():
    header, content = cpconf.decode(encode(), PASSPHRASE)
    assert content == CONTENT
    assert header.encrypted and header.version == 1 and header.app_version == "0.0.1" and header.created == NOW


def test_the_header_can_be_read_without_the_passphrase():
    header = cpconf.inspect(encode())
    assert header.encrypted and header.created == NOW


def test_salt_and_nonce_are_new_each_time():
    first, second = json.loads(encode()), json.loads(encode())
    assert first["kdf"]["salt"] != second["kdf"]["salt"] and first["nonce"] != second["nonce"]
    assert first["data"] != second["data"]


def test_the_ciphertext_shows_no_device_name_ip_or_password():
    document = json.loads(encode())
    sealed = base64.b64decode(document["data"])
    for needle in ("core-router-tokyo", "192.0.2.11", "Fake-Secret-77"):
        assert needle not in document["data"]
        assert needle.encode() not in sealed
        assert needle not in json.dumps(document)


def test_the_default_strength_is_the_fixed_one_and_writes_a_readable_file():
    assert (cpconf.DEFAULT_N, cpconf.DEFAULT_R, cpconf.DEFAULT_P) == (2**17, 8, 1)
    raw = cpconf.encode(CONTENT, PASSPHRASE, app_version="0.0.1", now=NOW)  # 強さを渡さない
    assert json.loads(raw)["kdf"] | {"salt": ""} == {"name": "scrypt", "salt": "", "n": 131072, "r": 8, "p": 1}
    assert cpconf.decode(raw, PASSPHRASE)[1] == CONTENT


# ---- 断る：合言葉・書き換え ----
def test_a_wrong_passphrase_is_refused_with_one_reason():
    with pytest.raises(CpconfError) as caught:
        cpconf.decode(encode(), "fake-another-phrase")
    assert caught.value.code == "wrong_passphrase" and caught.value.message == cpconf.WRONG_OR_BROKEN
    assert "fake-another-phrase" not in caught.value.message


def test_a_missing_passphrase_is_a_different_reason():
    with pytest.raises(CpconfError) as caught:
        cpconf.decode(encode(), None)
    assert caught.value.code == "passphrase_required"


@pytest.mark.parametrize("where", ["data", "nonce", "salt", "created", "app_version", "n"])
def test_changing_one_character_anywhere_is_refused(where: str):
    def edit(document: dict) -> None:
        if where == "data":
            document["data"] = flip(document["data"])
        elif where == "nonce":
            document["nonce"] = flip(document["nonce"])
        elif where == "salt":
            document["kdf"]["salt"] = flip(document["kdf"]["salt"])
        elif where == "created":
            document["created"] = document["created"].replace("09:00:00", "09:00:01")
        elif where == "app_version":
            document["app_version"] = "0.0.2"
        elif where == "n":
            document["kdf"]["n"] = 32

    with pytest.raises(CpconfError) as caught:
        cpconf.decode(tamper(encode(), edit), PASSPHRASE)
    assert caught.value.code == "wrong_passphrase"


def test_a_truncated_ciphertext_and_a_bad_base64_are_refused():
    with pytest.raises(CpconfError) as short:
        cpconf.decode(tamper(encode(), lambda d: d.__setitem__("data", d["data"][:-8])), PASSPHRASE)
    assert short.value.code == "wrong_passphrase"
    with pytest.raises(CpconfError):
        cpconf.decode(tamper(encode(), lambda d: d.__setitem__("data", "###")), PASSPHRASE)


# ---- 断る：形 ----
@pytest.mark.parametrize("raw", [b"", b"not json", b"\xff\xfe", b"[]", b'"x"', b"{}"])
def test_a_broken_file_is_refused(raw: bytes):
    with pytest.raises(CpconfError):
        cpconf.decode(raw, PASSPHRASE)
    with pytest.raises(CpconfError):
        cpconf.inspect(raw)


@pytest.mark.parametrize("edit", [
    lambda d: d.__setitem__("format", "other"),
    lambda d: d.__setitem__("version", 2),
    lambda d: d.__setitem__("version", True),
    lambda d: d.__setitem__("encrypted", "yes"),
    lambda d: d.__setitem__("extra", 1),
    lambda d: d.pop("created"),
    lambda d: d.__setitem__("created", "2026-11-17T09:00:00"),  # タイムゾーンなし
    lambda d: d.__setitem__("created", "yesterday"),
    lambda d: d["kdf"].__setitem__("name", "pbkdf2"),
    lambda d: d["kdf"].__setitem__("extra", 1),
    lambda d: d.pop("nonce"),
])
def test_an_unknown_format_version_or_field_is_refused(edit):
    with pytest.raises(CpconfError):
        cpconf.decode(tamper(encode(), edit), PASSPHRASE)


@pytest.mark.parametrize("kdf", [
    {"n": 2**19}, {"n": 3}, {"n": 1}, {"r": 0}, {"r": 17}, {"p": 0}, {"p": 5}, {"n": 2**18, "r": 16}, {"n": True}, {"n": "16"},
])
def test_strength_beyond_the_limits_is_refused_before_deriving(kdf: dict):
    with pytest.raises(CpconfError) as caught:
        cpconf.decode(tamper(encode(), lambda d: d["kdf"].update(kdf)), PASSPHRASE)
    assert caught.value.code in ("unsupported", "invalid_file")


def test_a_plain_file_whose_data_is_not_an_object_is_refused():
    with pytest.raises(CpconfError):
        cpconf.decode(tamper(encode(None), lambda d: d.__setitem__("data", "text")), None)


def test_a_file_over_32_mib_is_refused():
    with pytest.raises(CpconfError) as caught:
        cpconf.decode(b" " * (cpconf.MAX_FILE_BYTES + 1), None)
    assert caught.value.code == "too_large"


def test_writing_with_an_unsupported_strength_is_refused():
    with pytest.raises(CpconfError):
        cpconf.encode(CONTENT, PASSPHRASE, app_version="0.0.1", now=NOW, kdf=KdfParams(n=2**19))


def test_a_naive_time_is_refused():
    with pytest.raises(ValueError):
        cpconf.encode(CONTENT, None, app_version="0.0.1", now=datetime(2026, 11, 17, 9, 0))


# ---- 合言葉の決まり ----
@pytest.mark.parametrize("phrase", ["short", "", "a" * 1025, "good-phrase\nnew-line", "good\tphrase-1", "ok-phrase\x00x", 123])
def test_a_bad_new_passphrase_is_refused(phrase):
    with pytest.raises(CpconfError) as caught:
        cpconf.check_new_passphrase(phrase)
    assert caught.value.code == "passphrase_invalid"
    with pytest.raises(CpconfError):
        cpconf.encode(CONTENT, phrase, app_version="0.0.1", now=NOW, kdf=FAST_KDF)  # type: ignore[arg-type]


@pytest.mark.parametrize("phrase", ["12345678", "a" * 1024, "日本語の合言葉です！！", "with space inside"])
def test_good_passphrases_work(phrase: str):
    assert cpconf.decode(cpconf.encode(CONTENT, phrase, app_version="0.0.1", now=NOW, kdf=FAST_KDF), phrase)[1] == CONTENT


# ---- 中身（bundle）----
def test_kinds_are_ordered_and_passwords_need_credentials():
    assert bundles.normalize_kinds(["commands", "devices"]) == ("devices", "commands")
    assert bundles.DEFAULT_KINDS == ("devices", "credentials", "host_keys", "commands")  # 既定はパスワード以外の全部
    with pytest.raises(bundles.BundleError):
        bundles.normalize_kinds(["devices", "passwords"])
    with pytest.raises(bundles.BundleError):
        bundles.normalize_kinds([])
    with pytest.raises(bundles.BundleError):
        bundles.normalize_kinds(["devices", "secrets"])


def test_content_with_an_unknown_field_or_a_mismatch_is_refused():
    base = bundles.build_content(bundles.Bundle(("devices",), devices=bundles.without_folder_commands(bundles.DeviceList())))
    assert bundles.parse_content(base).contents == ("devices",)
    for bad in ({**base, "extra": 1}, {**base, "schema_version": 2}, {**base, "contents": ["commands"]},
                {**base, "contents": ["devices", "devices"]}, {**base, "credentials": []}, {"schema_version": 1, "contents": []}):
        with pytest.raises(bundles.BundleError):
            bundles.parse_content(bad)


def test_passwords_for_an_unknown_credential_are_refused():
    content = {"schema_version": 1, "contents": ["credentials", "passwords"], "credentials": [],
               "passwords": {"ghost": {"login": "Fake-Pw-1234", "enable": None, "ssh_key_passphrase": None}}}
    with pytest.raises(bundles.BundleError):
        bundles.parse_content(content)
