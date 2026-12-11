"""バグ調査の直し：署名の道具は、組み込んだ公開の鍵（main・backup）と違う鍵では署名しない。一時の鍵だけ（本物の鍵は読まない）。"""

from __future__ import annotations

import pytest

from tests.dev_tree import skip_module_unless_dev_tree

skip_module_unless_dev_tree()

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from tests.vendor.test_release_tools import PASSPHRASE, common, key_dir, make_key, release, sign_release  # noqa: F401


def raw(private: Ed25519PrivateKey) -> bytes:
    return private.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)


def test_a_key_that_is_not_built_in_stops_before_writing(release, key_dir):  # noqa: F811
    with pytest.raises(SystemExit, match="どちらとも違います"):
        sign_release.main([str(release), "--key-dir", str(key_dir)], ask=lambda p: PASSPHRASE, out=lambda line: None)
    assert not list(release.glob("SHA256SUMS*"))


def test_the_default_trusted_keys_are_the_built_in_ones():
    from commandpilot.update.keys import TRUSTED_KEYS

    assert sign_release._load_trusted_keys() == TRUSTED_KEYS


def test_a_matching_key_passes_and_another_fails():
    mine, other = Ed25519PrivateKey.generate(), Ed25519PrivateKey.generate()
    sign_release.check_trusted(mine.public_key(), [raw(other), raw(mine)])
    with pytest.raises(SystemExit):
        sign_release.check_trusted(mine.public_key(), [raw(other)])
