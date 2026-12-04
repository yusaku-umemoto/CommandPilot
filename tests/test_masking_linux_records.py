"""伏せ字の口（mask_text）で、Linux の出力の行が巻き込まれずに送られることを確かめる（DriftPilot 7921456・REQ-375 の写し。実験室 EXP-0015 の形）。

秘密語のある行の次の行が、新しい記録の始まり（ログの時刻・ls -l・ps の行）なら、続きとして一緒に送らないことはしない。
秘密語のある行そのものは、決まった形でなければ今までどおり送らない。値は架空（EXAMPLEONLY…・192.0.2.0/24）。
失敗の文に値を出さないよう、送る文は assert に直接渡さず、真偽を assert の外で計算する。
"""

from commandpilot.safety.masking.apply import mask_text

V = "EXAMPLEONLYvalue1"


def _sent(text: str) -> list[str]:
    return mask_text(text).text.splitlines()


def test_the_error_line_after_a_cache_key_line_is_sent() -> None:
    log = "\n".join([
        "2026-11-19 10:00:01 INFO report-gen started",
        "2026-11-19 10:00:02 DEBUG cache key miss: report:daily",
        "2026-11-19 10:00:02 ERROR redis 127.0.0.1:6380 connection refused (try 1)",
        "2026-11-19 10:00:03 WARN report:daily not written",
    ])
    lines = _sent(log)
    error_sent = lines[2] == "2026-11-19 10:00:02 ERROR redis 127.0.0.1:6380 connection refused (try 1)"
    key_line_sent = "cache key miss" in lines[1]
    assert error_sent
    assert not key_line_sent  # 普通の文の中の秘密語の行は、今までどおり送らない


def test_a_listing_with_a_key_file_sends_every_line() -> None:
    listing = "\n".join([
        "total 16",
        "-rw-r--r-- 1 root    root     21 Nov 19 00:08 ca.crt",
        "-rw------- 1 labuser labuser  22 Nov 19 00:08 server.key",
        "---------- 1 root    root     24 Nov 19 00:08 server.pem",
        "-rw-r--r-- 1 root    root    110 Nov 19 00:08 web-tls.conf",
    ])
    same = _sent(listing) == listing.splitlines()
    assert same


def test_the_sshd_lines_are_sent() -> None:
    lines = [
        "root       126     7  0 16:35 ?        00:00:00 sshd: labuser [priv]",
        "labuser    127   126  0 16:35 ?        00:00:00 sshd: labuser@pts/0",
        "Nov 19 09:11:05 host1 sshd[2101]: Failed password for invalid user deploy_bot from 192.0.2.10 port 50121 ssh2",
        "Nov 19 09:11:07 host1 sshd[2101]: Connection closed by invalid user deploy_bot 192.0.2.10 port 50121 [preauth]",
    ]
    same = _sent("\n".join(lines)) == lines
    assert same


def test_a_secret_value_on_a_record_start_is_still_not_sent() -> None:
    log = "\n".join([
        "2026-11-19 10:00:01 INFO cache key miss for item 42",
        f"2026-11-19 10:00:02 INFO password {V}",
    ])
    leaked = V in mask_text(log).text
    assert not leaked


def test_a_real_wrap_of_a_secret_is_still_not_sent() -> None:
    # 秘密語で終わる行の次の行の値（本当の折り返し）は、今までどおり一緒に送らない
    config = "\n".join([
        "snmp-server community",
        f" {V} RO",
    ])
    leaked = V in mask_text(config).text
    assert not leaked
