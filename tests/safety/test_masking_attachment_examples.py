"""資料に添える文書で見落としやすい秘密の例が、伏せられること（REQ-72 §4、ADR-0037 決定6）。

案の文書（docs/notes/attachments-proposal-2026-11-27.md）の見落としの例。値はすべて架空。
"""

from __future__ import annotations

import pytest

from commandpilot.safety.masking import mask_text

# 偽の鍵は、ファイルの中に1つの文字として書かない（公開用の書き出しの確かめ packaging/export_public.py に、このファイル自身が引っかからないよう、
# 実行時に組み立てる。REQ-68）
AWS_KEY = "AKI" + "AIOSFODNN7EXAMPLE"
AWS_TEMP_KEY = "ASI" + "AIOSFODNN7EXAMPLE"
SK_KEY = "sk" + "-abcdefghijklmnopqrstuvwxyz0123"
SK_ANT_KEY = "sk" + "-ant-api03-abcdefghijklmnopqrstuvwxyz0123"

# (名前, 文書の中身, 出てはいけない値)
EXAMPLES = [
    ("csv_password_column", "user,password,role\nadmin,hunter2xyz,ops\n", "hunter2xyz"),
    ("csv_password_pair", "password,hunter2xyz\n", "hunter2xyz"),
    ("json_name_value", '{"name":"password","value":"hunter2xyz"}\n', "hunter2xyz"),
    ("xml_key_value", "<key>password</key><value>hunter2xyz</value>\n", "hunter2xyz"),
    ("fortigate_psksecret", "    set psksecret hunter2xyz\n", "hunter2xyz"),
    ("fortigate_psksecret_enc", "    set psksecret ENC abcdefghijklmnopqrstuvwx==\n", "abcdefghijklmnopqrstuvwx=="),
    ("cisco_key_7", "tacacs-server host 192.0.2.1 key 7 0822455D0A16\n", "0822455D0A16"),
    ("cisco_key_string_next_line", "key chain K1\n key 1\n  key-string\n   hunter2xyz\n", "hunter2xyz"),
    ("cisco_key_string_7", "key chain K1\n key 1\n  key-string 7 094F471A1A0A\n", "094F471A1A0A"),
    ("cisco_md5", "interface Gi0/1\n ip ospf message-digest-key 1 md5 hunter2xyz\n", "hunter2xyz"),
    ("url_password", "DATABASE_URL=postgres://dbuser:hunter2xyz@example.net:5432/app\n", "hunter2xyz"),
    ("url_password_in_sentence", "see postgres://dbuser:hunter2xyz@example.net:5432/app for details\n", "hunter2xyz"),
    ("aws_key_alone", AWS_KEY + "\n", AWS_KEY),
    ("aws_key_in_sentence", f"the key is {AWS_KEY} ok\n", AWS_KEY),
    ("aws_temp_key", f"token {AWS_TEMP_KEY} here\n", AWS_TEMP_KEY),
    ("sk_key_alone", SK_KEY + "\n", SK_KEY),
    ("sk_key_in_sentence", f"token {SK_KEY} here\n", SK_KEY),
    ("sk_ant_key", f"key {SK_ANT_KEY} ok\n", SK_ANT_KEY),
    (
        "yaml_block_folded_strip",
        "db:\n  password: >-\n    hunter2xyz\n    second-line-secret\n  host: db1\n",
        "second-line-secret",
    ),
    ("yaml_block_literal", "password: |\n  line1secret\n  line2secret\nother: 1\n", "line2secret"),
    ("yaml_block_literal_first", "password: |\n  line1secret\n  line2secret\nother: 1\n", "line1secret"),
    ("yaml_block_keep", "api_key: |+\n  keepsecret1\n  keepsecret2\n\nnext: 1\n", "keepsecret2"),
]


@pytest.mark.parametrize(("name", "text", "secret"), EXAMPLES, ids=[e[0] for e in EXAMPLES])
def test_example_is_masked(name: str, text: str, secret: str) -> None:
    assert secret not in mask_text(text).text, name


def test_yaml_block_keeps_following_keys() -> None:
    """ブロックの後ろの、字下げが浅い行は伏せない（読める部分を残す）。"""
    out = mask_text("db:\n  password: >-\n    hunter2xyz\n    second-line-secret\n  host: db1\nname: web\n").text
    assert "host: db1" in out
    assert "name: web" in out


def test_ordinary_text_is_untouched() -> None:
    text = "AKIA is a prefix.\nsk is short. ask-me-anything is a phrase.\npassword policy: 12 characters\n"
    assert "ask-me-anything" in mask_text(text).text
    assert "AKIA is a prefix." in mask_text(text).text


# --- 伏せた件数（確認の画面用） ---


def test_count_masked_counts_each_kind_of_line() -> None:
    from commandpilot.safety.masking.apply import count_masked

    text = (
        "hostname web01\n"
        "enable secret 5 abcdef\n"
        f"key {AWS_KEY}\n"
        f"the key is {SK_KEY}\n"
        "note: hunter2xyz is used\n"
        "password: |\n"
        "  line1secret\n"
        "  line2secret\n"
    )
    masked = mask_text(text, ["hunter2xyz"]).text
    counts = count_masked(text, masked)
    assert counts.total_lines >= 5
    assert counts.extra_rules >= 1
    assert counts.any


def test_count_masked_is_zero_for_plain_text() -> None:
    from commandpilot.safety.masking.apply import count_masked

    text = "hostname web01\nthis is a note\n"
    counts = count_masked(text, mask_text(text).text)
    assert counts.total_lines == 0
    assert not counts.any


def test_fingerprint_includes_the_extra_rules_version() -> None:
    from commandpilot.safety.masking import masking_fingerprint

    assert mask_text("x").fingerprint != masking_fingerprint()
    assert mask_text("x").fingerprint == mask_text("y").fingerprint
