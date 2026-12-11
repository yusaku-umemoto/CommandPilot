"""バグ調査（2026-12-09）で見つかった、伏せ字の口（mask_text）で値が素通りする形の回帰テスト。

写した表と判定（DriftPilot の masking.py・mask_patterns.py）は直さず、CommandPilot の口（apply.py）の上乗せで伏せる。
値はすべて架空（`Zx9Qw7Lm3KpT`）。アドレスは文書用の範囲を使う。
"""

from __future__ import annotations

import time

import pytest

from commandpilot.safety.masking import KNOWN_SECRET_MARK, mask_text
from commandpilot.safety.masking import apply as apply_mod

V = "Zx9Qw7Lm3KpT"


def leaks(out: str) -> bool:
    return V.lower() in out.lower() or "zx9qw7" in out.lower() or "lm3kpt" in out.lower()


# --- 1. 送らない行の形の印に、秘密語より前の値が残らない ---


@pytest.mark.parametrize(
    "line",
    [
        f"echo '{V}' | passwd --stdin a",
        f"login admin {V} failed: bad password",
        f"user=admin pw={V} password ok",
        f"vpn peer 192.0.2.1 {V} secret x",
        f"Nov 15 09:12:01 web01 app[1]: login admin {V} failed: bad password",
    ],
)
def test_the_shape_of_an_unsent_line_has_no_value_before_the_secret_word(line):
    out = mask_text(line).text
    assert out.startswith("[top] ") and not leaks(out)


def test_the_shape_keeps_the_command_word_the_secret_word_and_symbols():
    assert mask_text(f"echo '{V}' | passwd --stdin a").text == "[top] echo … | passwd …"
    assert mask_text("password: x").text == "[top] password …"
    assert mask_text(f"vpn peer 192.0.2.1 {V} secret x").text == "[top] vpn … <ipv4> … secret …"


def test_the_shape_keeps_japanese_words_and_the_place_label():
    out = mask_text("1. 確認した設定: snmp-server community SYNTHCOMM RO").text
    assert "確認した設定:" in out and "SYNTHCOMM" not in out
    out = mask_text(f"interface Gi0/1\n ppp {V} password 0 x\n").text
    assert out.splitlines()[1].startswith("[interface] ") and not leaks(out)


# --- 2・3. 秘密の名前の `名前: 値`・`名前=値`・`名前 値` ---


@pytest.mark.parametrize(
    "line",
    [
        f"DB_PASSWORD: {V}",
        f"admin_password: {V}",
        f"ansible_ssh_pass: {V}",
        f'"db_password": "{V}",',
        f'"apiKey": "{V}"',
        f'access_token": "{V}"',
        f"api_key: {V}",
        f"secret_key: {V}",
        f"private_key: {V}",
        f"olcRootPW: {V}",
        f"userPassword:: {V}",
        f"PrivateKey = {V}",
        f"PresharedKey = {V}",
        f"bind_pw = {V}",
        f"token: {V}",
        f"Token {V}",
        f"pass: {V}",
        f"pw: {V}",
        f"pwd: {V}",
        f"credentials: {V}",
        f"apikey={V}",
        f"wpa_passphrase={V}",
        f"wpa-passphrase {V}",
        f"SECRET_KEY_BASE={V}",
        f"GITHUB_PAT={V}",
        f"PGPASSWORD={V} psql",
        f"sessionid={V}",
        f"curl https://example.net/x?token={V}&a=1",
        f"set vpn ipsec site-to-site peer 192.0.2.1 authentication pre-shared-secret {V}",
        f"ipsec auth-key {V}",
        f"requirepass {V}",
        f"masterauth {V}",
        f"rootpw {V}",
        f"bindpw {V}",
        f"ldap_bind_pw {V}",
        f"auth_pass {V}",
        f"rocommunity {V}",
        f"rwcommunity {V}",
        f"com2sec readonly default {V}",
        f"createUser u SHA {V} AES {V}",
        f"ena sec {V}",
        f"R1(config)#ena sec {V}",
        f"usern admin pass {V}",
        f"snmp-server comm {V} ro",
        f"パスワード: {V}",
        f"{{token: {V}, x: 1}}",
        f"mount -t cifs -o username=a,password={V} //h/s /mnt",
    ],
)
def test_a_secret_named_value_is_masked(line):
    out = mask_text(line).text
    assert not leaks(out), out


def test_the_value_becomes_a_symbol_and_the_rest_of_the_line_stays():
    assert mask_text(f"DB_PASSWORD: {V}").text == "DB_PASSWORD: <secret:1>"
    assert mask_text(f'"apiKey": "{V}", "region": "x"').text == '"apiKey": "<secret:1>", "region": "x"'
    assert mask_text(f"curl https://example.net/x?token={V}&a=1").text == "curl https://example.net/x?token=<secret:1>&a=1"
    assert mask_text(f"snmp-server comm {V} ro").text == "snmp-server comm <secret:1> ro"
    assert mask_text(f"PrivateKey = {V}").text == "PrivateKey = <secret:1>"


def test_an_unclosed_quote_after_a_secret_name_drops_the_line():
    out = mask_text(f'"db_password": "{V}').text
    assert out == "[top] …"


def test_fullwidth_letters_are_not_looked_at():
    """限界の記録：全角の英字の名前は見ない（DriftPilot ADR-0143 決定4 のまま）。"""
    assert V in mask_text(f"ｐａｓｓｗｏｒｄ　{V}").text


# --- 4. コマンドの秘密の引数 ---


@pytest.mark.parametrize(
    "line",
    [
        f"mysql -u root -p {V} db",
        f"mysql -uroot -p{V}",
        f"docker login -u a -p {V}",
        f"useradd -p {V} bob",
        f"snmpwalk -v2c -c {V} 192.0.2.1",
        f"snmpget -v2c -c {V} 192.0.2.1 sysName.0",
        f"snmpset -v2c -c {V} 192.0.2.1 oid s x",
        f"snmpbulkwalk -v2c -c{V} 192.0.2.1",
        f"snmpwalk -v3 -u u -l authPriv -a SHA -A {V} -x AES -X {V} 192.0.2.1",
        f"htpasswd -b f user {V}",
        f"htpasswd -nb user {V}",
        f"smbclient //h/s -U a%{V}",
        f"openssl rsa -passin pass:{V} -in k",
        f"echo a:{V} | chpasswd",
        f"chpasswd <<< 'a:{V}'",
        f"net use z: \\\\h\\s {V} /user:a",
        f"net user bob {V} /add",
        f"tool -password {V}",
        f"plink -pw {V} host",
        f"echo {V} | sudo -S ls",
        f"echo {V} | docker login -u a --password-stdin",
        f"ldapsearch -x -D cn=admin -w {V} -b dc=x",
        f"xfreerdp /u:a /p:{V} /v:h",
        f"ipmitool -I lanplus -H 192.0.2.1 -U admin -P {V} power status",
    ],
)
def test_a_secret_command_argument_is_masked(line):
    out = mask_text(line).text
    assert not leaks(out), out


def test_the_other_arguments_stay():
    assert mask_text(f"openssl rsa -passin pass:{V} -in k").text == "openssl rsa -passin <secret:1> -in k"
    assert mask_text(f"snmpwalk -v2c -c {V} 192.0.2.1").text == "snmpwalk -v2c -c <secret:1> 192.0.2.1"
    assert mask_text(f"mysql -u root -p {V} db").text == "mysql -u root -p <secret:1> db"


# --- 5. URL の利用者とパスワード ---


@pytest.mark.parametrize(
    "line",
    [f"HTTPS://a:{V}@example.net/x", f"redis://:{V}@example.net:6379", f"user:{V}@host", "s3://" + "AKI" + f"AIOSFODNN7EXAMPLE:{V}@bucket"],
)
def test_a_password_in_a_url_is_masked(line):
    assert not leaks(mask_text(line).text)


def test_ordinary_addresses_are_not_masked():
    for line in ("git@example.net:org/repo.git", "scp file user@host:/tmp/x", "mailto:a@example.net", "time 12:30:45"):
        assert mask_text(line).text == line


# --- 6. トークンの形・複数行の秘密・ハッシュの欄 ---


@pytest.mark.parametrize(
    "line",
    [
        "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0." + V + V,
        "ghp_" + V * 3,
        "gho_" + V * 3,
        "github_pat_11ABCDEFG0" + V + "_" + V * 2,
        "glpat-" + V + "Zx9Qw7Lm",
        "xox" + "b-1234567890-" + V,
        "xox" + "p-1234-5678-" + V,
        "hvs." + V * 2,
        f"root:{V}:19000:0:99999:7:::",
        f"a:!{V}:19000:0:99999:7:::",
        f"a:{{SHA}}{V}Zx9Qw7Lm3Kp=",
    ],
)
def test_a_token_or_a_hash_field_is_masked(line):
    assert not leaks(mask_text(f"x {line} y" if line.startswith(("eyJ", "gh", "gl", "xox", "hvs")) else line).text)


def test_multi_line_secret_blocks_are_masked_and_the_line_count_stays():
    putty = f"PuTTY-User-Key-File-3: ssh-ed25519\nPrivate-Lines: 2\n{V}{V}{V}\nAAAA{V}\nPrivate-MAC: 00ab\n"
    vault = "$ANSIBLE_VAULT;1.1;AES256\n" + "6231336539" * 8 + "\n3664\nnext: 1\n"
    base64 = "MIIEvQIBADANBgkqhkiG9w0BAQEFAASCBKcwggSjAgEAAoIBAQC7" + V + V + "\n"
    for text in (putty, vault, base64):
        out = mask_text(text).text
        assert len(out.split("\n")) == len(text.split("\n"))
        assert not leaks(out) and "6231336539" not in out
    assert mask_text(vault).text.endswith("next: 1\n")


def test_a_vault_tagged_yaml_value_is_a_block():
    text = "db:\n  password: !vault |\n    $ANSIBLE_VAULT;1.1;AES256\n    62313365\n  host: db1\n"
    out = mask_text(text).text
    assert "62313365" not in out and "host: db1" in out


# --- 7. 時間が2乗で増える行（ReDoS）---


@pytest.mark.parametrize("text", ["$6$" * 32000, "$y$" * 20000, "$6$" * 31 + "x" * 96000, "password=" + "x" * 96000])
def test_a_long_hostile_line_is_judged_quickly_and_not_sent(text):
    start = time.perf_counter()
    out = mask_text(text).text
    assert time.perf_counter() - start < 5  # 計測では 0.01 秒未満（直す前は 37〜52 秒）。ゆるい上限
    assert out == "[top] …"


# --- 8. 表の秘密の列 ---


@pytest.mark.parametrize(
    "text",
    [
        f"Username   Password\nadmin      {V}\nops        {V}x\n",
        f"| user | password | state |\n|---|---|---|\n| admin | {V} | active |\n| ops | {V}x | active |\n",
        f"user,password\nadmin,{V}\nops,{V}x\n",
        f"user\tpassword\nadmin\t{V}\nops\t{V}x\n",
    ],
)
def test_the_secret_column_of_a_table_is_masked_in_every_row(text):
    out = mask_text(text).text
    assert not leaks(out), out
    assert len(out.split("\n")) == len(text.split("\n"))


def test_the_other_columns_of_the_table_stay():
    out = mask_text(f"Username   Password   Role\nadmin      {V}   ops\n\nhostname web01\n").text
    assert out.splitlines()[1] == "admin      <secret:1>   ops"
    assert out.endswith("\nhostname web01\n")


def test_an_ordinary_show_table_is_not_masked():
    text = (
        "Interface              IP-Address      OK? Method Status                Protocol\n"
        "GigabitEthernet0/0     192.0.2.1       YES manual up                    up\n"
        "Port      Name               Status       Vlan       Duplex  Speed Type\n"
        "Gi1/0/1   uplink             connected    trunk      a-full  a-1000 10/100/1000BaseTX\n"
    )
    assert mask_text(text).text == text


# --- 9. 幅の狭い折り返しで割れた秘密語 ---


@pytest.mark.parametrize("text", [f"snmp-server commu\nnity {V} RO\n", f"enable sec\nret {V}\n"])
def test_a_secret_word_split_by_a_narrow_wrap_drops_both_lines(text):
    out = mask_text(text).text
    assert out == "[top] …\n[top] …\n"


# --- 10. 既知の秘密の、折り返し・URL エンコード・シェルのエスケープ ---


def test_a_known_secret_split_by_the_terminal_wrap_is_replaced():
    out = mask_text("abc Zx9Qw7\nLm3KpT def\n", [V]).text
    assert not leaks(out) and out.count(KNOWN_SECRET_MARK) == 2 and len(out.split("\n")) == 3


@pytest.mark.parametrize(
    ("secret", "text"),
    [
        ("p@ss w0rd!Zq", "curl https://example.net/?q=p%40ss%20w0rd%21Zq"),
        ("p@ss w0rd!Zq", "curl https://example.net/?q=p%40ss+w0rd%21Zq"),
        ("Zx9$Qw7 Lm", "echo Zx9\\$Qw7\\ Lm"),
        ('Zx9"Qw7Lm', 'x "Zx9\\"Qw7Lm"'),
    ],
)
def test_an_encoded_known_secret_is_replaced(secret, text):
    out = mask_text(text, [secret]).text
    assert "zx9" not in out.lower() and "w0rd" not in out.lower(), out


# --- 12. 行の数の検査は -O でも消えない ---


def test_a_line_count_mismatch_raises_instead_of_sending(monkeypatch):
    monkeypatch.setattr(apply_mod, "_replace_partial", lambda text, secrets: text + "\nextra")
    with pytest.raises(apply_mod.MaskingConsistencyError):
        mask_text("hostname web01\nhostname web02", ["a b c d"])


# --- 壊さない：普通の行はそのまま ---


@pytest.mark.parametrize(
    "line",
    [
        "neighbor 192.0.2.2 send-community both",
        "  primary_key: id",
        "PublicKey = abcdefghijklmnopqrstuvwxyz0123456789ABCDEFG=",
        "cat /etc/os-release",
        "pass in on em0 proto tcp to port 22",
        "ip address 192.0.2.1 255.255.255.0",
        "Last login: Mon Nov 15 09:12:01 2026 from 192.0.2.10",
        "token bucket size 100",
        "hostname <secret:1>",
        "docker run -p 8080:80 nginx",
    ],
)
def test_ordinary_lines_are_unchanged(line):
    assert mask_text(line).text == line


def test_a_pem_block_keeps_the_shape_of_the_copied_judgement():
    body = "MIIEvQIBADANBgkqhkiG9w0BAQEFAASCBKcwggSjAgEAAoIBAQC7" + V
    out = mask_text(f"-----BEGIN PRIVATE KEY-----\n{body}\n-----END PRIVATE KEY-----\n").text
    assert out == "[top] -----BEGIN PRIVATE KEY----- …\n[top] …\n[top] …\n"


# --- コーパスで見つけた伏せすぎ・落ちる形（直した後の確かめ）---


@pytest.mark.parametrize(
    "line",
    [
        "  vpn-target 6000:10 import-extcommunity evpn",
        "    ca-key /Common/dtca.key",
        "x _ y",
        "    set group-password ENC <secret:1>",
    ],
)
def test_corpus_lines_are_not_over_masked(line):
    assert mask_text(line).text == line


def test_a_model_field_with_an_underscore_only_word_does_not_fail():
    assert mask_text("model: API_KEY=abc _ __").text == "model: API_KEY=<secret:1> _ __"


def test_a_separator_row_and_wrapped_help_text_and_json_lines_are_not_table_rows():
    # 見出しと区切りの行は写した判定（割れた秘密の行のかたまり）が送らない。3 行目より後ろの区切りの行は、伏せずに残す
    out = mask_text(f"Name    Password\n------  --------\nadm     {V}\n------  --------\nops     {V}x\n").text
    assert out.splitlines()[3] == "------  --------" and not leaks(out)
    help_text = "  crypto   Configure IPSec, ISAKMP, Certification\n                                authority, key\n  h225-map Configure advanced options\n"
    assert "<secret:" not in mask_text(help_text).text  # 折り返した説明の `authority, key` を CSV の見出しにしない
    json_text = '{\n  "enum": [\n    "password",\n    "query",\n    "screen"\n  ],\n  "x": 1\n}\n'  # password の次の行は写した判定のかたまり
    assert '"screen"' in mask_text(json_text).text and "  ]," in mask_text(json_text).text


def test_the_first_word_of_a_shape_may_have_digits():
    assert mask_text(f"db01 {V} x", [V]).text == f"[top] db01 {KNOWN_SECRET_MARK} …"
