"""AI の欄の機器一覧の一括登録（REQ-97）の、一覧の読み方・見出しの語・機器名の扱い・一覧らしいかの手元の見分け（REQ-100。REQ-101 で、
パスワード・ユーザー名の列を捨てる・隠す・伏せる・断る作りをやめたので、「値が送られない」を確かめる試験は「そのまま入る・注意が出る」に直した）。
LLM は呼ばない。値はすべて架空（アドレスは 192.0.2.0/24・198.51.100.0/24・203.0.113.0/24）。
"""

from __future__ import annotations

import io
import json

import pytest

from commandpilot.flows import app_action
from commandpilot.flows import device_register as reg
from commandpilot.parts.device_list import part as list_part
from commandpilot.settings.devices import ledger as ledger_mod
from commandpilot.settings.devices.model import DeviceList, Folder


def csv_bytes(*lines: str) -> bytes:
    return ("\n".join(lines) + "\n").encode("utf-8")


def source_of(*lines: str) -> reg.Source:
    result = reg.load_table_bytes("list.csv", csv_bytes(*lines))
    assert isinstance(result, reg.Source), result
    return result


def everything_sent(source: reg.Source | reg.Refusal) -> str:
    """LLM へ送る文・確認の画面へ渡す中身（送る文・シートの形・注意の語）を、1つの文字にまとめる。断ったときは断る文だけ。"""
    if isinstance(source, reg.Refusal):
        return source.text
    made = reg.render(source)
    if isinstance(made, reg.Refusal):
        return made.text
    return "\n".join([made.text, json.dumps(made.sheets, ensure_ascii=False), "\n".join(made.warning_words)])


def assert_sent_as_they_are(source: reg.Source | reg.Refusal, *values: str) -> str:
    """送る文に、値がそのまま入っている（捨てない・伏せない。REQ-101）。断られていない。"""
    assert not isinstance(source, reg.Refusal), source
    made = reg.render(source)
    assert isinstance(made, reg.Rendered), made
    for value in values:
        assert value in made.text, (value, made.text)
        assert value not in " ".join(made.warning_words)  # 注意の語に、値は入らない
    return made.text


# ---------------------------------------------------------------- 1. 見出しの行の位置に関わらず、値はそのまま入る（REQ-101）

INFO_ROWS = ("Site,Tokyo,Vendor,Cisco", "Owner,netops,Updated,2026-01-01")


@pytest.mark.parametrize("header", ["PW", "パスワード", "Password", "User"])
def test_info_rows_above_the_table_keep_the_column_values(header):
    values = ("Zq-secret-one", "Zq-secret-two", "Zq-secret-three")
    source = source_of(*INFO_ROWS, f"Hostname,IP,{header}", *(f"sw{i},192.0.2.{10 + i},{value}" for i, value in enumerate(values, start=1)))
    sent = assert_sent_as_they_are(source, *values)
    assert "sw1" in sent and "192.0.2.11" in sent
    assert reg.render(source).warning_words  # 見つけられる語なので、注意が出る


@pytest.mark.parametrize("header", ["PW", "パスワード", "Password", "User"])
def test_info_rows_above_a_pasted_tab_table_keep_the_column_values(header):
    values = ("Zq-secret-one", "Zq-secret-two")
    pasted = "\n".join(["\t".join(row.split(",")) for row in (*INFO_ROWS, f"Hostname,IP,{header}", *(f"sw{i},192.0.2.{10 + i},{value}" for i, value in enumerate(values, start=1)))])
    assert_sent_as_they_are(reg.load_pasted(pasted), *values)


def test_nothing_is_dropped_so_the_source_has_no_dropped_or_hidden_columns_and_the_sheet_keeps_every_cell():
    source = source_of(*INFO_ROWS, "Hostname,IP,PW", "sw1,192.0.2.11,Zq-secret-one", "sw2,192.0.2.12,Zq-secret-two")
    assert not hasattr(source.sheets[0], "dropped") and not hasattr(source, "secret_columns")
    cells = [cell for _number, row in source.sheets[0].rows for cell in row]
    assert "Zq-secret-one" in cells and "Zq-secret-two" in cells and "PW" in cells


@pytest.mark.parametrize("by", ["csv", "xlsx"])
def test_two_tables_in_one_sheet_keep_every_value(by):
    top = [["Hostname", "IP", "Platform"], ["tokyo-sw1", "192.0.2.11", "cisco-ios"], ["tokyo-sw2", "192.0.2.12", "linux"]]
    bottom = [["Hostname", "IP", "User", "PW"], ["osaka-sw1", "198.51.100.11", "osk-user-a1", "Zq-osaka-secret1"], ["osaka-sw2", "198.51.100.12", "osk-user-b2", "Zq-osaka-secret2"]]
    rows = [*top, [""], *bottom]
    if by == "csv":
        source = source_of(*(",".join(row) for row in rows))
    else:
        from openpyxl import Workbook

        book = Workbook()
        sheet = book.active
        for row in rows:
            sheet.append(row)
        buffer = io.BytesIO()
        book.save(buffer)
        made = reg.load_table_bytes("list.xlsx", buffer.getvalue())
        assert isinstance(made, reg.Source)
        source = made
    sent = assert_sent_as_they_are(source, "Zq-osaka-secret1", "Zq-osaka-secret2", "osk-user-a1", "osk-user-b2")
    assert "osaka-sw1" in sent and "198.51.100.12" in sent
    assert "cisco-ios" in sent and "tokyo-sw2" in sent


@pytest.mark.parametrize("header", ["PIN", "SSH鍵", "AuthKey", "Passcode", "暗証番号", "Pin Code", "PINコード", "Priv Key", "PrivKey", "SNMPv3 AuthPass", "公開鍵"])
@pytest.mark.parametrize("total", [2, 3, 7])
def test_added_header_words_keep_the_values_down_to_the_last_row_and_warn(header, total):
    values = [f"Zk-secret-{i}-end" for i in range(1, total)]
    source = source_of("Hostname,IP," + header, *(f"sw{i},192.0.2.{10 + i},{value}" for i, value in enumerate(values, start=1)))
    assert_sent_as_they_are(source, *values)  # 最後の行の値もそのまま入る
    assert reg.render(source).warning_words
    pasted = reg.load_pasted("\n".join("\t".join(row) for row in [["Hostname", "IP", header], *([f"sw{i}", f"192.0.2.{10 + i}", value] for i, value in enumerate(values, start=1))]))
    assert_sent_as_they_are(pasted, *values)
    assert reg.render(pasted).warning_words


@pytest.mark.parametrize("word", ["pin", "passcode", "authkey", "privkey", "authpass", "privpass", "accesskey", "PIN", "PINコード", "SSH鍵", "暗証番号", "パスコード", "公開鍵", "Priv-Key", "LoginPW", "AdminPW", "RootPW1"])
def test_added_words_are_secret_headers(word):
    assert ledger_mod.is_secret_header(word)


@pytest.mark.parametrize("word", ["ping", "spin", "shipping", "キープアライブ", "pinned", "Hostname", "IP", "ホスト名", "upward", "shipwreck"])
def test_ordinary_words_are_not_secret_headers(word):
    assert not ledger_mod.is_secret_header(word)


def test_the_word_lists_are_shared_so_authkey_is_a_header_word_for_the_warning():
    assert "authkey" in ledger_mod.SECRET_TOKENS
    assert reg._is_header_word("AuthKey") and reg._is_strict_secret_word("AuthKey")  # noqa: SLF001
    assert not reg._is_strict_secret_word("pin1") and not reg._is_strict_secret_word("snmp01")  # noqa: SLF001 - 数字で終わる語は機器名かもしれない


def test_a_password_header_with_other_words_or_a_number_keeps_the_values_and_warns():
    source = source_of("Site,Tokyo,Vendor,Cisco", "Hostname,IP,Enable Password (Tokyo),Password2", "sw1,192.0.2.11,Zq-one-aaa,Zq-two-aaa", "sw2,192.0.2.12,Zq-one-bbb,Zq-two-bbb")
    assert_sent_as_they_are(source, "Zq-one-aaa", "Zq-two-aaa", "Zq-one-bbb", "Zq-two-bbb")
    assert reg.render(source).warning_words


def test_a_username_header_far_below_the_top_keeps_the_values():
    rows = ["Hostname,IP"] + [f"sw{i},192.0.2.{i}" for i in range(1, 130)] + ["Hostname,IP,User", "late-sw1,198.51.100.1,late-user-a1", "late-sw2,198.51.100.2,late-user-b2"]
    source = source_of(*rows)
    made = reg.render(source)
    assert isinstance(made, reg.Rendered)
    assert made.omitted_rows > 0  # 行が多いので、量を絞る（これは秘密のためではなく量のため。値の種類にも、そのまま入る）
    assert "late-user-a1" in made.text and "late-user-b2" in made.text


def test_a_password_header_far_below_the_top_keeps_the_values_in_the_kinds_line():
    rows = ["Hostname,IP,Platform"] + [f"sw{i},192.0.2.{i % 250},linux" for i in range(1, 130)] + ["Hostname,IP,PW", "late-sw1,198.51.100.1,Zq-late-secret1"]
    made = reg.render(source_of(*rows))
    assert isinstance(made, reg.Rendered) and "Zq-late-secret1" in made.text


# ---------------------------------------------------------------- 機器名の値を、見出しと取り違えない

NAMES = ["snmp01", "token01", "pass01", "pw1", "pin1", "key01", "enable1", "authkey1", "pin-01"]


def reading() -> list_part.TableReading:
    return list_part.TableReading.model_validate({
        "sheet": 1, "header_row": 1, "columns": [{"role": "name", "column": 1}, {"role": "host", "column": 2}],
        "fill_down_columns": [], "kind_values": [], "kind_default": "ssh", "platform_values": [],
        "platform_default": "linux", "folder_plan": {"mode": "fixed", "fixed": "東京"}, "skip_rows": [], "skip_values": [],
    })


@pytest.mark.parametrize("header", ["Hostname,IP", "機器名,ホスト", "name,host"])
def test_devices_named_like_secret_words_are_all_proposed_with_their_own_names(header):
    source = source_of(header, *(f"{name},198.51.100.{i}" for i, name in enumerate(NAMES, start=1)))
    sent = everything_sent(source)
    assert all(name in sent for name in NAMES)
    assert reg.render(source).warning_words == ()  # 機器名は、見出しの語と取り違えない（注意も出ない）
    proposal = reg.proposal_from_reading(source, reading())
    assert isinstance(proposal, reg.Proposal)
    result = reg.evaluate(proposal, DeviceList(roots=[Folder("東京")]), None, None)
    assert [row.device.name for row in result.rows] == NAMES and result.excluded == ()


def test_devices_named_like_secret_words_are_all_proposed_when_pasted_with_tabs():
    pasted = "\n".join(["Hostname\tIP", *(f"{name}\t198.51.100.{i}" for i, name in enumerate(NAMES, start=1))])
    source = reg.load_pasted(pasted)
    assert isinstance(source, reg.Source)
    assert reg.render(source).warning_words == ()
    proposal = reg.proposal_from_reading(source, reading())
    assert isinstance(proposal, reg.Proposal)
    assert [row.device.name for row in reg.evaluate(proposal, DeviceList(roots=[Folder("東京")]), None, None).rows] == NAMES


# ---------------------------------------------------------------- 4. 貼り付けた表・文として読んだ一覧は、そのまま送る文に入る

PASSWORDS = ("Zq-pw-one-x", "Zq-pw-two-y")


def table_text(style: str) -> str:
    rows = [["Hostname", "IP", "Password"], ["sw1", "192.0.2.11", PASSWORDS[0]], ["sw2", "192.0.2.12", PASSWORDS[1]]]
    if style == "markdown":
        return "\n".join(["| " + " | ".join(rows[0]) + " |", "|---|---|---|", *("| " + " | ".join(row) + " |" for row in rows[1:])])
    if style == "semicolon":
        return "\n".join(";".join(row) for row in rows)
    if style == "spaces":
        return "\n".join("  ".join(cell.ljust(14) for cell in row) for row in rows)
    if style == "ragged-csv":
        return "\n".join([",".join(rows[0]), f'sw1,192.0.2.11,{PASSWORDS[0]},extra', f"sw2,192.0.2.12,{PASSWORDS[1]}"])
    if style == "ragged-semicolon":
        return "\n".join([";".join(rows[0]), f"sw1;192.0.2.11;{PASSWORDS[0]};extra", f"sw2;192.0.2.12;{PASSWORDS[1]}"])
    raise AssertionError(style)


@pytest.mark.parametrize("style", ["markdown", "semicolon", "spaces", "ragged-csv", "ragged-semicolon"])
def test_a_pasted_table_with_a_password_column_is_sent_as_it_is_and_warns(style):
    source = reg.load_pasted(table_text(style))
    assert_sent_as_they_are(source, *PASSWORDS)
    assert "Password".casefold() in {word.casefold() for word in reg.render(source).warning_words}


@pytest.mark.parametrize("style", ["markdown", "semicolon"])
def test_markdown_and_semicolon_tables_are_read_as_tables(style):
    source = reg.load_pasted(table_text(style))
    assert isinstance(source, reg.Source) and source.form == reg.FORM_TABLE
    made = reg.render(source)
    assert isinstance(made, reg.Rendered) and "sw1" in made.text and "192.0.2.12" in made.text
    assert "---" not in made.text  # markdown の区切りの行は読まない
    assert all(value in made.text for value in PASSWORDS)


@pytest.mark.parametrize("style", ["spaces", "ragged-csv", "ragged-semicolon"])
def test_a_table_that_cannot_be_read_by_columns_is_sent_as_a_text(style):
    source = reg.load_pasted(table_text(style))
    assert isinstance(source, reg.Source) and source.form == reg.FORM_TEXT  # 表にしない（今までどおり）。断らず、文のまま送る
    made = reg.render(source)
    assert isinstance(made, reg.Rendered) and all(value in made.text for value in PASSWORDS)


def test_a_ragged_pasted_table_without_a_password_column_is_still_read_as_a_table():
    source = reg.load_pasted("name,host,kind\nsw1,192.0.2.11,ssh,extra\nsw2,192.0.2.12,ssh\nsw3,192.0.2.13,ssh\nsw4,192.0.2.14,ssh\nsw5,192.0.2.15,ssh")
    assert isinstance(source, reg.Source) and source.form == reg.FORM_TABLE


@pytest.mark.parametrize("kind", ["pdf", "docx", "txt"])
def test_an_attached_text_with_a_password_word_is_sent_as_it_is_and_warns(kind):
    text = "機器 sw1 192.0.2.11\n機器 sw2 192.0.2.12\nPassword: Zq-attached-secret\n"
    source = reg.load_attachment("list." + kind, kind, b"", text)
    assert isinstance(source, reg.Source) and source.form == reg.FORM_TEXT
    made = reg.render(source)
    assert isinstance(made, reg.Rendered) and "Zq-attached-secret" in made.text
    assert any(word.casefold() == "password" for word in made.warning_words) and "Zq-attached-secret" not in " ".join(made.warning_words)


@pytest.mark.parametrize("text", ["パスワードは Zq-jp-secret です", "暗証番号 9911", "SSH鍵を別に渡す", "Passcode=Zq-pass-code"])
def test_japanese_and_joined_forms_in_a_text_are_sent_as_they_are_and_warn(text):
    source = reg.load_text("list.txt", f"sw1 192.0.2.11\nsw2 192.0.2.12\n{text}\n")
    made = reg.render(source)
    assert isinstance(made, reg.Rendered) and text in made.text
    assert made.warning_words and "Zq-" not in "".join(made.warning_words)


def test_a_text_list_of_machines_named_like_secret_words_gets_no_warning():
    names = ["snmp01", "token01", "pass01", "pw1", "pin1", "snmp-mgr01", "key-srv01", "radius-key", "password-sw"]
    text = "\n".join(f"{name} 198.51.100.{i}" for i, name in enumerate(names, start=1))
    source = reg.load_text("list.txt", text)
    made = reg.render(source)
    assert isinstance(made, reg.Rendered) and "snmp01" in made.text
    assert all(name in made.text for name in names)


def test_the_warning_names_only_the_words_found_and_no_value():
    source = reg.load_text("list.txt", "sw1 192.0.2.11\nPW Zq-value-one\nenable Zq-value-two\n")
    made = reg.render(source)
    assert isinstance(made, reg.Rendered)
    assert "PW" in made.warning_words and "enable" in made.warning_words and "Zq-value" not in " ".join(made.warning_words)
    assert "Zq-value-one" in made.text and "Zq-value-two" in made.text  # 送る文は変えない


# ---------------------------------------------------------------- 3. 一覧らしいかの手元の見分け

TAB_LIST = "Hostname\tIP\tPW\nsw1\t192.0.2.11\tZq-a\nsw2\t192.0.2.12\tZq-b"
ADDRESS_ONLY = "192.0.2.11\n192.0.2.12\n192.0.2.13"
SHOW_OUTPUT = "Interface              IP-Address      Status\nGigabitEthernet0/0     192.0.2.1       up\nGigabitEthernet0/1     unassigned      down"


@pytest.mark.parametrize("text", ["Register these devices\n" + TAB_LIST, "これを機器として追加して\n" + TAB_LIST, TAB_LIST])
@pytest.mark.parametrize("connected", [False, True])
def test_a_pasted_list_without_the_register_words_is_a_list_when_it_has_delimited_rows(text, connected):
    assert app_action.looks_like_pasted_list(text, connected=connected) is (connected is False or app_action.looks_like_app_request(text))


def test_an_unconnected_tab_reads_address_only_rows_as_a_list_but_a_connected_tab_does_not():
    assert app_action.looks_like_pasted_list("これを追加して\n" + ADDRESS_ONLY, connected=False)
    assert app_action.looks_like_pasted_list(ADDRESS_ONLY, connected=False)
    assert not app_action.looks_like_pasted_list(ADDRESS_ONLY, connected=True)
    assert not app_action.looks_like_pasted_list("タブを開いて\n" + ADDRESS_ONLY, connected=True)  # アドレスだけの行は数えない


def test_the_boundaries_of_the_list_like_check():
    like = app_action._list_like  # noqa: SLF001
    assert not like("a\tb\nc\td", addresses=True)  # 既定（接続中のタブの決まり）は、3行・2行以上
    assert like("a\tb\nc\td\ne", addresses=True)  # 3行のうち区切りの行が2行
    assert not like("a\tb\nc\nd", addresses=True)  # 区切りの行が1行
    assert like("a  b\nc  d\ne", addresses=False)  # 2つ以上続く空白
    assert not like("a b\nc d\ne f", addresses=False)  # 1つの空白は区切りではない
    for mark in (",", ";", "|"):
        assert like(f"a{mark}b\nc{mark}d\ne", addresses=False)
    assert like("sw1.example.com\nsw2.example.com\nx", addresses=True) and not like("sw1.example.com\nsw2.example.com\nx", addresses=False)
    assert like("2001:db8::1\n2001:db8::2\nx", addresses=True)
    assert not like("\n\n a\tb \n\n c\td \n", addresses=True)  # 空の行は数えない（2行）


def test_a_connected_tab_with_the_words_and_fewer_than_two_delimited_rows_goes_on_as_before():
    one_aligned = "タブの状態を見て\nInterface              Status\nGi0/0 up\nGi0/1 down"
    assert not app_action.looks_like_pasted_list(one_aligned, connected=True)
    two_aligned = SHOW_OUTPUT.replace("Interface", "タブ Interface")
    assert app_action.looks_like_pasted_list(two_aligned, connected=True)  # 区切りの行が2行以上：安全な向き（確認つきの一括登録）


def test_a_connected_tab_without_the_operation_words_never_reads_a_pasted_text_as_a_list():
    assert not app_action.looks_like_pasted_list(SHOW_OUTPUT, connected=True)
    assert not app_action.looks_like_pasted_list("Jan  1 00:00:01 sw1 link up\nJan  1 00:00:02 sw1 link down\nJan  1 00:00:03 sw1 192.0.2.1", connected=True)
