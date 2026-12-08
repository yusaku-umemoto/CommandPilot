"""見出しの書き方（つながった形・SNMP の版つき・前に別の語がある形・数字で終わる形）や表の形を変えても、一覧の値は送る文にそのまま入り、
注意の語が出る（REQ-100 で「値が送られない」を確かめていた試験を、REQ-101 の決定に合わせて直した：何も捨てず・伏せず・断らない）。
どの表でも値の行は3行にし、最後の行の値まで確かめる。LLM は呼ばない。値はすべて架空。
"""

from __future__ import annotations

import io

import pytest

from commandpilot.flows import device_register as reg

HEADERS = [
    "EnablePW", "SSHKey", "EnableSecret", "SNMPCommunity", "APIKey",
    "SNMPv3 AuthKey", "SNMPv3 PrivKey", "SNMPv3 AuthPass", "SNMPv2c Community",
    "Console PW", "VTY PW",
    "PW1", "Pass2", "Secret1", "PIN1",
    # 見出しの語として登録されていない語が混ざった形（レビュー2回目）
    "RADIUS Key", "TACACS+ Key", "Local PW", "BGP MD5 Key", "OSPF Key", "WPA Key", "SNMP RO Community", "SNMP RW Community", "Community RO", "Enable PW (Tokyo)",
    # 英字の語のすぐ後ろに続けた PW
    "LoginPW", "AdminPW", "RootPW",
    # 語のすぐ後ろに続けた key（レビュー3回目）と日本語
    "RadiusKey", "TacacsKey", "BgpMd5Key", "特権パス",
]
VALUES = ("Zq1-first-val", "Zq2-second-val", "Zq3-last-val")
INFO = ["Site,Tokyo,Vendor,Cisco", "Owner,netops,Updated,2026-01-01"]


def sent_text(source: reg.Source | reg.Refusal) -> reg.Rendered:
    """送る文を作る。断られていない（REQ-101：パスワードらしい語があっても断らない）。VALUES の3つとも、そのまま入っている。注意の語が出ている。"""
    assert isinstance(source, reg.Source), source
    made = reg.render(source)
    assert isinstance(made, reg.Rendered), made
    for value in VALUES:
        assert value in made.text, (value, made.text)
        assert value not in " ".join(made.warning_words)
    assert made.warning_words, made.text
    assert made.masked_lines == 0
    return made


def csv_source(lines: list[str]) -> reg.Source:
    result = reg.load_table_bytes("list.csv", ("\n".join(lines) + "\n").encode("utf-8"))
    assert isinstance(result, reg.Source), result
    return result


def rows(header: str) -> list[str]:
    return [f"sw{i},192.0.2.{i},{value}" for i, value in enumerate(VALUES, start=1)]


@pytest.mark.parametrize("header", HEADERS)
def test_info_rows_above_the_table(header):
    made = sent_text(csv_source([*INFO, f"Hostname,IP,{header}", *rows(header)]))
    assert "sw1" in made.text and "192.0.2.3" in made.text


@pytest.mark.parametrize("header", HEADERS)
def test_a_second_table_in_one_csv_sheet(header):
    top = ["Hostname,IP,Platform", "tokyo-sw1,192.0.2.1,cisco-ios", "tokyo-sw2,192.0.2.2,linux", ""]
    made = sent_text(csv_source([*top, f"Hostname,IP,{header}", *(f"osaka-sw{i},198.51.100.{i},{v}" for i, v in enumerate(VALUES, start=1))]))
    assert "cisco-ios" in made.text and "osaka-sw3" in made.text


@pytest.mark.parametrize("header", HEADERS)
def test_a_second_table_in_an_xlsx_sheet_and_info_rows_in_an_xlsx(header):
    from openpyxl import Workbook

    book = Workbook()
    sheet = book.active
    for row in (["Site", "Tokyo", "Vendor", "Cisco"], ["Hostname", "IP", "Platform"], ["t1", "192.0.2.1", "linux"], [],
                ["Hostname", "IP", header], *(["o%d" % i, "198.51.100.%d" % i, v] for i, v in enumerate(VALUES, start=1))):
        sheet.append(row)
    buffer = io.BytesIO()
    book.save(buffer)
    made = reg.load_table_bytes("list.xlsx", buffer.getvalue())
    assert isinstance(made, reg.Source)
    sent_text(made)


@pytest.mark.parametrize("header", HEADERS)
def test_a_pasted_tab_table(header):
    pasted = "\n".join("\t".join(row) for row in [list(INFO[0].split(",")), ["Hostname", "IP", header], *([f"sw{i}", f"192.0.2.{i}", v] for i, v in enumerate(VALUES, start=1))])
    sent_text(reg.load_pasted(pasted))


@pytest.mark.parametrize("header", HEADERS)
def test_a_space_aligned_table_is_sent_as_a_text(header):
    pasted = "\n".join("  ".join(cell.ljust(16) for cell in row) for row in [["Hostname", "IP", header], *([f"sw{i}", f"192.0.2.{i}", v] for i, v in enumerate(VALUES, start=1))])
    source = reg.load_pasted(pasted)
    assert isinstance(source, reg.Source) and source.form == reg.FORM_TEXT  # 表にしない（空の欄で値が隣の列にずれないように。今までどおり）
    sent_text(source)


@pytest.mark.parametrize("header", HEADERS)
def test_a_ragged_csv_is_sent_as_it_is(header):
    pasted = "\n".join([f"Hostname,IP,{header}", f"sw1,192.0.2.1,{VALUES[0]},extra", f"sw2,192.0.2.2,{VALUES[1]}", f"sw3,192.0.2.3,{VALUES[2]}"])
    sent_text(reg.load_pasted(pasted))


@pytest.mark.parametrize("header", HEADERS)
def test_a_markdown_table_with_a_trailing_line(header):
    pasted = "\n".join([f"| Hostname | IP | {header} |", "|---|---|---|", *(f"| sw{i} | 192.0.2.{i} | {v} |" for i, v in enumerate(VALUES, start=1)), "Thanks"])
    sent_text(reg.load_pasted(pasted))


@pytest.mark.parametrize("header", HEADERS)
def test_a_text_attachment(header):
    text = "\n".join(["Hostname  IP  " + header, *(f"sw{i}  192.0.2.{i}  {v}" for i, v in enumerate(VALUES, start=1))])
    sent_text(reg.load_attachment("list.pdf", "pdf", b"", text))


def test_machine_names_that_look_like_these_headers_are_still_kept_and_get_no_warning():
    names = ["snmp01", "token01", "pass01", "pw1", "pin1", "snmpv3-mgr", "enablepw-sw", "console-sw1", "vty1", "sshkey01", "apikey-gw", "monkey", "turkey01", "radiuskey-sw"]
    source = csv_source(["Hostname,IP", *(f"{name},198.51.100.{i}" for i, name in enumerate(names, start=1))])
    made = reg.render(source)
    assert isinstance(made, reg.Rendered)
    assert all(name in made.text for name in names)
    assert made.warning_words == ()


def test_a_username_header_with_other_words_keeps_the_values_and_warns_when_it_is_found():
    source = csv_source(["Hostname,IP,SSH User (Tokyo)", "sw1,192.0.2.1,adm-aa11", "sw2,192.0.2.2,adm-bb22", "sw3,192.0.2.3,adm-cc33"])
    made = reg.render(source)
    assert isinstance(made, reg.Rendered)
    assert "adm-aa11" in made.text and "adm-cc33" in made.text and "sw3" in made.text  # 見つけられなくても（「SSH User (Tokyo)」は語の組なので注意が出ないことがある）、値は変えない


def test_a_username_column_in_a_markdown_table_with_a_trailing_line_is_read_as_a_table_and_kept():
    pasted = "\n".join(["| Hostname | IP | User |", "|---|---|---|", "| sw1 | 192.0.2.1 | adm-aa11 |", "| sw2 | 192.0.2.2 | adm-bb22 |", "Thanks, please register these"])
    source = reg.load_pasted(pasted)
    assert isinstance(source, reg.Source) and source.form == reg.FORM_TABLE
    made = reg.render(source)
    assert isinstance(made, reg.Rendered) and "adm-aa11" in made.text and "adm-bb22" in made.text
    assert "User" in made.warning_words
