"""AI の欄の機器一覧の一括登録の、画面を知らない流れ（REQ-97・101。``flows/device_register.py``）：一覧の読み込み（何も捨てず・伏せない）・送る文・
注意の語・指紋・AI の答えから登録の案・文の名前とホストの確かめ・確かめの表・戻す計算。LLM は呼ばない。値はすべて架空（アドレスは 192.0.2.0/24・198.51.100.0/24・203.0.113.0/24）。
"""

from __future__ import annotations

import dataclasses
import io
from pathlib import Path

import pytest

from commandpilot.flows import app_action
from commandpilot.flows import device_register as reg
from commandpilot.parts.device_list import part as list_part
from commandpilot.settings.devices import model
from commandpilot.settings.devices.model import DeviceList, Folder
from tests.safety.gate.support import make_device

NAMES = ("name", "host", "kind", "platform", "folder")


def csv_bytes(*lines: str) -> bytes:
    return ("\n".join(lines) + "\n").encode("utf-8")


def source_of(*lines: str) -> reg.Source:
    result = reg.load_table_bytes("list.csv", csv_bytes(*lines))
    assert isinstance(result, reg.Source), result
    return result


def reading(**more) -> list_part.TableReading:
    base = {
        "sheet": 1, "header_row": 1,
        "columns": [{"role": "name", "column": 1}, {"role": "host", "column": 2}],
        "fill_down_columns": [], "kind_values": [], "kind_default": "ssh",
        "platform_values": [{"value": "Linux", "to": "linux"}, {"value": "IOS", "to": "cisco-ios"}, {"value": "NX-OS", "to": "unsupported"}],
        "platform_default": "", "folder_plan": {"mode": "fixed", "fixed": "東京"}, "skip_rows": [], "skip_values": [],
    }
    base.update(more)
    return list_part.TableReading.model_validate(base)


# --- 読み込み：何も捨てず・伏せない（REQ-101） ---


def test_secret_column_values_are_kept_and_sent_as_they_are_with_a_warning():
    source = source_of("装置名,管理IP,パスワード,機種", "sw1,192.0.2.11,hunter2,IOS", "sw2,192.0.2.12,s3cret!,IOS")
    sheet = source.sheets[0]
    flat = " ".join(cell for _n, cells in sheet.rows for cell in cells)
    assert "hunter2" in flat and "s3cret!" in flat  # 読み込みで捨てない
    rendered = reg.render(source)
    assert isinstance(rendered, reg.Rendered)
    assert "hunter2" in rendered.text and "s3cret!" in rendered.text  # 送る文にそのまま入る
    assert "行 2: sw1 | 192.0.2.11 | hunter2 | IOS" in rendered.text
    assert rendered.warning_words == ("パスワード",)  # 注意を出すだけ（値は持たない）
    assert rendered.masked_lines == 0


@pytest.mark.parametrize("header", ["enable", "Enable Secret", "SNMP", "コミュニティ", "passphrase", "トークン", "事前共有キー", "パスフレーズ"])
def test_more_secret_headers_are_kept_and_warned(header):
    source = source_of(f"name,host,{header}", "sw1,192.0.2.11,zzzvalue")
    rendered = reg.render(source)
    assert "zzzvalue" in rendered.text
    assert rendered.warning_words and "zzzvalue" not in " ".join(rendered.warning_words)


def test_keepalive_is_not_a_secret_header():
    source = source_of("name,host,keepalive", "sw1,192.0.2.11,30")
    assert reg.render(source).warning_words == ()


def test_username_and_credential_columns_are_sent_as_they_are_and_warned():
    source = source_of("name,host,ユーザー,認証情報", "sw1,192.0.2.11,admin-user,cred-main", "sw2,192.0.2.12,root-x,cred-two")
    rendered = reg.render(source)
    for value in ("admin-user", "cred-main", "root-x", "cred-two"):
        assert value in rendered.text
    assert set(rendered.warning_words) == {"ユーザー", "認証情報"}


def test_hidden_column_values_stay_in_source_for_copying():
    source = source_of("name,host,username,credential", "sw1,192.0.2.11,admin-user,cred-main")
    assert ("admin-user" in source.sheets[0].rows[1][1])


def test_image_is_refused_and_text_is_loaded():
    assert isinstance(reg.load_attachment("a.png", "image", b"x", ""), reg.Refusal)
    assert isinstance(reg.load_attachment("a.pdf", "pdf", b"x", ""), reg.Refusal)  # 文字が取れない
    loaded = reg.load_attachment("a.pdf", "pdf", b"x", "sw1 192.0.2.11")
    assert isinstance(loaded, reg.Source) and loaded.form == reg.FORM_TEXT


def test_pasted_tab_table_is_a_table_and_prose_is_text():
    table = reg.load_pasted("name\thost\nsw1\t192.0.2.11\nsw2\t192.0.2.12")
    assert isinstance(table, reg.Source) and table.form == reg.FORM_TABLE and table.name == reg.PASTED_NAME
    prose = reg.load_pasted("sw1 は 192.0.2.11 です\nsw2 は 192.0.2.12 です")
    assert isinstance(prose, reg.Source) and prose.form == reg.FORM_TEXT
    assert isinstance(reg.load_pasted("   \n"), reg.Refusal)


def test_sha256_is_stable_and_row_count():
    a = source_of("name,host", "sw1,192.0.2.11")
    b = source_of("name,host", "sw1,192.0.2.11")
    assert a.sha256 == b.sha256 and len(a.sha256) == 64
    assert a.rows == 2


def test_xlsx_with_two_sheets():
    from openpyxl import Workbook

    book = Workbook()
    first = book.active
    first.title = "東京"
    first.append(["name", "host"])
    first.append(["sw1", "192.0.2.11"])
    second = book.create_sheet("大阪")
    second.append(["name", "host", "password"])
    second.append(["sw2", "198.51.100.12", "pw-zzz"])
    buffer = io.BytesIO()
    book.save(buffer)
    source = reg.load_table_bytes("list.xlsx", buffer.getvalue())
    assert isinstance(source, reg.Source) and len(source.sheets) == 2
    rendered = reg.render(source)
    text = rendered.text
    assert "シート 1「東京」" in text and "シート 2「大阪」" in text and "pw-zzz" in text
    assert "password" in rendered.warning_words


# --- 送る文 ---


def test_big_table_sends_head_and_value_kinds_only():
    lines = ["name,host,platform"] + [f"sw{i},192.0.2.{i % 250 + 1},{'IOS' if i % 2 else 'Linux'}" for i in range(1, 151)]
    source = source_of(*lines)
    rendered = reg.render(source)
    assert isinstance(rendered, reg.Rendered)
    assert rendered.omitted_rows == 150 - reg.HEAD_ROWS
    assert rendered.sent_rows == reg.HEAD_ROWS + 1
    assert "行が多いので省略" in rendered.text
    assert "列 3 の値の種類（2 種類）：IOS・Linux" in rendered.text or "列 3 の値の種類（2 種類）：Linux・IOS" in rendered.text
    assert "sw100" not in rendered.text
    assert rendered.sheets[0]["rows_total"] == 151


def test_table_up_to_limit_is_sent_whole():
    lines = ["name,host"] + [f"sw{i},192.0.2.{i}" for i in range(1, reg.MAX_SEND_ROWS + 1)]
    rendered = reg.render(source_of(*lines))
    assert rendered.omitted_rows == 0 and rendered.sent_rows == reg.MAX_SEND_ROWS + 1
    assert "sw100" in rendered.text and "省略" not in rendered.text


def test_cell_text_is_cleaned_and_kept_on_one_line():
    source = source_of('name,host', '"sw1‮\nx",192.0.2.11')
    text = reg.render(source).text
    assert "‮" not in text
    assert text.splitlines()[-1].startswith("行 2:")


def test_text_is_sent_as_it_is_not_masked_and_not_refused_and_warns():
    body = "sw1 192.0.2.11 password hunter2\nenable secret abc123\nSNMP コミュニティ: public-xyz\nユーザー名 admin9\nsw2 192.0.2.12 だけ"
    loaded = reg.load_text("a.txt", body)
    rendered = reg.render(loaded)
    assert isinstance(rendered, reg.Rendered)  # REQ-101：パスワードらしい語があっても、断らない
    for secret in ("hunter2", "abc123", "public-xyz", "admin9"):
        assert secret in rendered.text  # 伏せない
    assert rendered.masked_lines == 0
    assert rendered.text.splitlines()[0] == "行 1: sw1 192.0.2.11 password hunter2"
    assert "192.0.2.12" in rendered.text
    assert "password" in rendered.warning_words and "ユーザー名" in rendered.warning_words
    assert all(secret not in " ".join(rendered.warning_words) for secret in ("hunter2", "abc123", "public-xyz", "admin9"))  # 注意の語に値は入らない


def test_text_too_long_is_refused():
    source = reg.load_text("a.txt", "x" * (reg.MAX_TEXT_CHARS + 1))
    assert isinstance(reg.render(source), reg.Refusal)


def test_fingerprint_changes_with_text_or_destination():
    base = reg.fingerprint("a", ["p", "m", "u"])
    assert base == reg.fingerprint("a", ["p", "m", "u"])
    assert base != reg.fingerprint("b", ["p", "m", "u"])
    assert base != reg.fingerprint("a", ["p", "m", "v"])


# --- 依頼の文 ---


@pytest.mark.parametrize("text", ["登録して", "これを登録してください", "この一覧を機器一覧に取り込んで", "登録お願いします", "一括登録", "これ、登録して！"])
def test_only_register_request_true(text):
    assert reg.only_register_request(text)


@pytest.mark.parametrize("text", ["東京と大阪でフォルダを分けて登録して", "登録して。ただし fw は除いて", "検証フォルダに登録して"])
def test_only_register_request_false(text):
    assert not reg.only_register_request(text)


def test_request_lines_split_pasted_text():
    text = "登録して\n東京と大阪でフォルダを分けて\nname\thost\nsw1\t192.0.2.11\nsw2\t192.0.2.12"
    request, body = reg.request_lines_of(text)
    assert request == "登録して\n東京と大阪でフォルダを分けて"
    assert body.startswith("name\thost") and "登録して" not in body


def test_request_lines_at_most_three():
    text = "\n".join(["登録して"] * 5 + ["a\tb"])
    request, body = reg.request_lines_of(text)
    assert request.count("登録して") == 3
    assert body.count("登録して") == 2


def test_looks_like_helpers():
    assert app_action.looks_like_register_request("登録して")
    assert app_action.looks_like_register_request("さっきの登録を戻して")
    assert not app_action.looks_like_register_request("登録状況を見て")
    assert not app_action.looks_like_register_request("NAT の登録を確認して")
    for connected in (False, True):
        assert app_action.looks_like_pasted_list("登録して\na\nb", connected=connected)
        assert not app_action.looks_like_pasted_list("登録して\na", connected=connected)
        assert not app_action.looks_like_pasted_list("a\nb\nc", connected=connected)
    assert app_action.looks_like_app_request("登録して")


# --- AI の表の読み方 → 登録の案 ---


def test_proposal_copies_values_from_the_original_table():
    source = source_of("name,host,platform", "sw1,192.0.2.11,IOS", "web1,192.0.2.21,Linux")
    proposal = reg.proposal_from_reading(source, reading(columns=[{"role": "name", "column": 1}, {"role": "host", "column": 2}, {"role": "platform", "column": 3}]))
    assert isinstance(proposal, reg.Proposal)
    assert [(r.cells["name"], r.cells["host"], r.cells["platform"], r.cells["folder"], r.cells["kind"]) for r in proposal.rows] == [
        ("sw1", "192.0.2.11", "cisco-ios", "東京", "ssh"), ("web1", "192.0.2.21", "linux", "東京", "ssh")]


def test_unsupported_platform_row_is_pending_and_pickable_then_added():
    source = source_of("name,host,platform", "sw1,192.0.2.11,IOS", "nx1,192.0.2.31,NX-OS")
    proposal = reg.proposal_from_reading(source, reading(columns=[{"role": "name", "column": 1}, {"role": "host", "column": 2}, {"role": "platform", "column": 3}]))
    assert [r.cells["name"] for r in proposal.rows] == ["sw1"]
    assert [(r.cells["name"], reason) for r, reason in proposal.pending] == [("nx1", reg.REASON_UNSUPPORTED)]
    current = DeviceList()
    first = reg.evaluate(proposal, current, None, None)
    assert [c.device.name for c in first.rows] == ["sw1"]
    assert [(e.name, e.pickable) for e in first.excluded] == [("nx1", True)]
    picked = reg.evaluate(proposal, current, None, None, picks={3: "linux"})
    assert sorted(c.device.name for c in picked.rows) == ["nx1", "sw1"]
    assert picked.excluded == ()


def test_platform_not_in_map_is_pending_as_unknown():
    source = source_of("name,host,platform", "x1,192.0.2.41,謎")
    proposal = reg.proposal_from_reading(source, reading(columns=[{"role": "name", "column": 1}, {"role": "host", "column": 2}, {"role": "platform", "column": 3}]))
    assert proposal.rows == () and proposal.pending[0][1] == reg.REASON_PLATFORM_UNKNOWN


def test_skip_rows_and_values_go_to_excluded_with_reason():
    source = source_of("name,host,status,platform", "sw1,192.0.2.11,稼働,IOS", "sw2,192.0.2.12,廃止,IOS", "sw3,192.0.2.13,稼働,IOS")
    proposal = reg.proposal_from_reading(source, reading(
        columns=[{"role": "name", "column": 1}, {"role": "host", "column": 2}, {"role": "platform", "column": 4}],
        skip_values=[{"column": 3, "value": "廃止", "reason": "廃止済み"}], skip_rows=[{"row": 4, "reason": "試験機"}]))
    assert [r.cells["name"] for r in proposal.rows] == ["sw1"]
    assert {(e.name, e.reason) for e in proposal.excluded} == {("sw2", "廃止済み"), ("sw3", "試験機")}


def test_folder_plans_columns_rows_fixed():
    source = source_of("拠点,name,host,platform", "東京,sw1,192.0.2.11,IOS", "大阪,sw2,198.51.100.12,IOS")
    columns = [{"role": "name", "column": 2}, {"role": "host", "column": 3}, {"role": "platform", "column": 4}]
    by_column = reg.proposal_from_reading(source, reading(columns=columns, folder_plan={"mode": "columns", "fixed": "拠点", "columns": [1]}))
    assert [r.cells["folder"] for r in by_column.rows] == ["拠点/東京", "拠点/大阪"]
    by_rows = reg.proposal_from_reading(source, reading(columns=columns, folder_plan={
        "mode": "rows", "ranges": [{"first_row": 2, "last_row": 2, "folder": "東京"}, {"first_row": 3, "last_row": 3, "folder": "大阪"}]}))
    assert [r.cells["folder"] for r in by_rows.rows] == ["東京", "大阪"]
    gap = reg.proposal_from_reading(source, reading(columns=columns, folder_plan={"mode": "rows", "ranges": [{"first_row": 2, "last_row": 2, "folder": "東京"}]}))
    # REQ-106：行の範囲に入らない行も外さず、フォルダが空のまま（確かめの表で人が選ぶ）
    assert [(r.cells["name"], r.cells["folder"]) for r in gap.rows] == [("sw1", "東京"), ("sw2", "")] and gap.excluded == ()


def test_merged_cell_fill_down_for_folder_column():
    source = source_of("拠点,name,host,platform", "東京,sw1,192.0.2.11,IOS", ",sw2,192.0.2.12,IOS", "大阪,sw3,198.51.100.13,IOS")
    columns = [{"role": "name", "column": 2}, {"role": "host", "column": 3}, {"role": "platform", "column": 4}]
    proposal = reg.proposal_from_reading(source, reading(columns=columns, fill_down_columns=[1], folder_plan={"mode": "columns", "columns": [1]}))
    assert [r.cells["folder"] for r in proposal.rows] == ["東京", "東京", "大阪"]


def test_folder_undecided_is_not_refused_and_leaves_the_folder_empty():
    # REQ-106：入れるフォルダが決まらない（mode が none）ときも断らず、どの行もフォルダが空のまま（確かめの表で人が選ぶ）
    source = source_of("name,host,platform", "sw1,192.0.2.11,IOS")
    result = reg.proposal_from_reading(source, reading(folder_plan={"mode": "none"}))
    assert isinstance(result, reg.Proposal) and [r.cells["folder"] for r in (*result.rows, *(row for row, _why in result.pending))] == [""]


@pytest.mark.parametrize("change", [{"sheet": 3}, {"header_row": 9}, {"columns": [{"role": "name", "column": 1}, {"role": "host", "column": 9}]}])
def test_numbers_outside_the_table_are_refused(change):
    source = source_of("name,host,platform", "sw1,192.0.2.11,IOS")
    assert isinstance(reg.proposal_from_reading(source, reading(**change)), reg.Refusal)


@pytest.mark.parametrize("role", ["credential", "username", "name", "host", "kind", "port", "platform"])
def test_a_secret_looking_column_given_a_role_by_the_ai_is_refused_so_no_password_value_is_registered(role):
    # REQ-101：パスワードの列を捨てなくなったので、AI がその列に役割を当てたら、値が機器一覧に入る前に断る
    source = source_of("name,host,password,platform", "sw1,192.0.2.11,hunter2,IOS")
    columns = [{"role": "name", "column": 1}, {"role": "host", "column": 2}, {"role": "platform", "column": 4}]
    columns = [item for item in columns if item["role"] != role] + [{"role": role, "column": 3}]
    result = reg.proposal_from_reading(source, reading(columns=columns))
    assert isinstance(result, reg.Refusal) and result.text == reg.TEXT_SECRET_ROLE


def test_a_secret_looking_column_used_for_folder_names_is_refused():
    source = source_of("name,host,password,platform", "sw1,192.0.2.11,hunter2,IOS")
    columns = [{"role": "name", "column": 1}, {"role": "host", "column": 2}, {"role": "platform", "column": 4}]
    result = reg.proposal_from_reading(source, reading(columns=columns, folder_plan={"mode": "columns", "columns": [3]}))
    assert isinstance(result, reg.Refusal)


def test_a_secret_column_without_a_role_stays_out_of_the_proposal():
    source = source_of("name,host,password,platform", "sw1,192.0.2.11,hunter2,IOS")
    proposal = reg.proposal_from_reading(source, reading(columns=[{"role": "name", "column": 1}, {"role": "host", "column": 2}, {"role": "platform", "column": 4}]))
    assert isinstance(proposal, reg.Proposal) and all("hunter2" not in str(r.cells) for r in proposal.rows)


def test_username_and_credential_values_are_copied_from_source():
    source = source_of("name,host,user,cred,platform", "sw1,192.0.2.11,admin-user,cred-main,IOS")
    proposal = reg.proposal_from_reading(source, reading(columns=[
        {"role": "name", "column": 1}, {"role": "host", "column": 2}, {"role": "username", "column": 3}, {"role": "credential", "column": 4}, {"role": "platform", "column": 5}]))
    row = proposal.rows[0]
    assert row.cells["username"] == "admin-user" and row.cells["credential"] == "cred-main"


def test_row_value_error_is_excluded_and_the_rest_registers():
    source = source_of("name,host,port,platform", "sw1,192.0.2.11,22,IOS", "sw2,192.0.2.12,99999,IOS", "sw3,192.0.2.13,22,IOS")
    proposal = reg.proposal_from_reading(source, reading(columns=[
        {"role": "name", "column": 1}, {"role": "host", "column": 2}, {"role": "port", "column": 3}, {"role": "platform", "column": 4}]))
    result = reg.evaluate(proposal, DeviceList(), None, None)
    assert not result.problem
    assert [c.device.name for c in result.rows] == ["sw1", "sw3"]
    assert [e.name for e in result.excluded] == ["sw2"]


def test_new_folders_are_planned_and_existing_devices_are_not_overwritten():
    existing = DeviceList(roots=[Folder("東京")], devices=[make_device("sw1", ("東京",), host="192.0.2.99", platform="cisco-ios")])
    source = source_of("name,host,platform", "sw1,192.0.2.11,IOS", "sw2,192.0.2.12,IOS")
    proposal = reg.proposal_from_reading(source, reading(columns=[{"role": "name", "column": 1}, {"role": "host", "column": 2}, {"role": "platform", "column": 3}],
                                                         folder_plan={"mode": "fixed", "fixed": "東京/新館"}))
    result = reg.evaluate(proposal, existing, None, None)
    assert [c.device.name for c in result.rows] == ["sw1", "sw2"] or [c.device.name for c in result.rows] == ["sw2"]
    assert ("東京", "新館") in result.plan.new_folders


# --- 文のとき ---


def text_row(name: str, host: str, platform: str = "cisco-ios", folder: str = "東京", kind: str = "ssh") -> list_part.TextRow:
    return list_part.TextRow(name=name, host=host, kind=kind, platform=platform, folder=folder)


def test_text_rows_require_whole_words_in_the_original():
    source = reg.load_text("a.txt", "sw10 は 192.0.2.101 です\nsw2 は 192.0.2.12 です")
    proposal = reg.proposal_from_text_rows(source, [text_row("sw1", "192.0.2.101"), text_row("sw10", "192.0.2.10"), text_row("sw2", "192.0.2.12")])
    assert [r.cells["name"] for r in proposal.rows] == ["sw2"]
    reasons = {e.name: e.reason for e in proposal.excluded}
    assert "名前" in reasons["sw1"] and "ホスト" in reasons["sw10"]


def test_text_word_boundaries():
    p = reg.word_pattern
    assert p("sw1").search("sw1 です") and p("sw1").search("sw1。") and p("sw1").search("(sw1)")
    assert not p("sw1").search("sw10") and not p("sw1").search("xsw1") and not p("sw1").search("sw1_a")
    assert not p("192.0.2.1").search("192.0.2.10") and not p("192.0.2.1").search("192.0.2.1.5") and p("192.0.2.1").search("192.0.2.1.")
    assert not p("SW1").search("sw1")
    assert p("東京本社").search("東京本社です") is not None and not p("東京").search("東京本社")
    assert not p("sw1").search("my-sw1") and not p("sw1").search("sw1-a")


def test_the_same_host_twice_on_one_line_is_not_taken_for_another_device():
    """実際の LLM で見つけた形：同じ行に同じホストが2回（``192.0.2.62`` と ``ssh://ops@192.0.2.62``）あっても、取り違えの印を付けない。"""
    text = "core-sw10 は 192.0.2.10\nweb-a02 192.0.2.62 linux  ssh://ops@192.0.2.62"
    proposal = reg.proposal_from_text_rows(reg.load_text("a.txt", text), [text_row("core-sw10", "192.0.2.10"), text_row("web-a02", "192.0.2.62")])
    assert [r.cells["name"] for r in proposal.rows] == ["core-sw10", "web-a02"] and not proposal.flags


def test_two_devices_on_one_line_are_still_paired_in_order_when_a_host_repeats():
    text = "sw1 192.0.2.11 sw2 192.0.2.12 (sw2 = 192.0.2.12)"
    rows = [text_row("sw1", "192.0.2.11"), text_row("sw2", "192.0.2.12")]
    assert not reg.proposal_from_text_rows(reg.load_text("a.txt", text), rows).flags
    swapped = reg.proposal_from_text_rows(reg.load_text("a.txt", text), [text_row("sw1", "192.0.2.12"), text_row("sw2", "192.0.2.11")])
    assert swapped.flags == {1: swapped.flags[1], 2: swapped.flags[2]}


def test_text_pair_must_be_near_else_flagged_and_unchecked():
    far = "sw1 です\n\n\n\n\nメモ\n192.0.2.11 は別のものです"
    proposal = reg.proposal_from_text_rows(reg.load_text("a.txt", far), [text_row("sw1", "192.0.2.11")])
    assert [r.cells["name"] for r in proposal.rows] == ["sw1"]
    assert proposal.flags and 1 in proposal.flags
    near = "sw1\n192.0.2.11"
    ok = reg.proposal_from_text_rows(reg.load_text("a.txt", near), [text_row("sw1", "192.0.2.11")])
    assert not ok.flags
    gap = "sw1\n\n192.0.2.11"
    flagged = reg.proposal_from_text_rows(reg.load_text("a.txt", gap), [text_row("sw1", "192.0.2.11")])
    assert flagged.flags


def test_text_swapped_pairs_on_one_line_are_flagged():
    source = reg.load_text("a.txt", "sw1 192.0.2.11 / sw2 192.0.2.12")
    proposal = reg.proposal_from_text_rows(source, [text_row("sw1", "192.0.2.12"), text_row("sw2", "192.0.2.11")])
    assert len(proposal.flags) == 2
    right = reg.proposal_from_text_rows(source, [text_row("sw1", "192.0.2.11"), text_row("sw2", "192.0.2.12")])
    assert not right.flags


def test_text_unsupported_platform_is_pending():
    source = reg.load_text("a.txt", "nx1 192.0.2.31")
    proposal = reg.proposal_from_text_rows(source, [text_row("nx1", "192.0.2.31", platform="unsupported")])
    assert proposal.rows == () and proposal.pending and proposal.pending[0][1] == reg.REASON_UNSUPPORTED


def test_flagged_rows_are_in_card_with_flag_text():
    source = reg.load_text("a.txt", "sw1 です\n\n\n\n\n192.0.2.11")
    proposal = reg.proposal_from_text_rows(source, [text_row("sw1", "192.0.2.11")])
    result = reg.evaluate(proposal, DeviceList(), None, None)
    assert result.rows[0].flag


# --- 今のひな形 ---


def test_template_headers_skip_the_llm_path():
    source = source_of("name,host,kind,folder,platform", "sw1,192.0.2.11,ssh,東京,cisco-ios")
    assert source.template is not None
    proposal = reg.proposal_from_template(source)
    result = reg.evaluate(proposal, DeviceList(), None, None)
    assert [c.device.name for c in result.rows] == ["sw1"]


def test_unknown_headers_are_not_a_template():
    assert source_of("装置名,管理IP", "sw1,192.0.2.11").template is None


# --- 戻す ---


def registered_state():
    devices = (make_device("sw1", ("東京", "新館"), host="192.0.2.11", platform="cisco-ios"), make_device("sw2", ("東京", "新館"), host="192.0.2.12", platform="cisco-ios"))
    current = DeviceList(roots=[Folder("東京", children=[Folder("新館")])], devices=list(devices))
    folders = (("東京", "新館"),)
    registration = reg.Registration(devices, folders, {("東京", "新館"): reg.folder_snapshot(current.folder(("東京", "新館")))})
    return registration, current


def test_undo_plan_removes_registered_devices_and_new_folder_only():
    registration, current = registered_state()
    plan = reg.plan_undo(registration, current)
    assert plan.devices == ("sw1", "sw2") and plan.folders == (("東京", "新館"),) and plan.keep == ()
    result = reg.undo_operate(plan)(current)
    assert result.devices.devices == [] and result.devices.folder(("東京", "新館")) is None
    assert result.devices.folder(("東京",)) is not None  # もとからあった親は消さない


def test_undo_keeps_devices_changed_after_registration():
    registration, current = registered_state()
    current.devices[0] = make_device("sw1", ("東京", "新館"), host="192.0.2.77", platform="cisco-ios")
    plan = reg.plan_undo(registration, current)
    assert plan.devices == ("sw2",) and plan.folders == ()
    assert any("sw1" in text and "直されている" in text for text in plan.keep)
    assert any("新館" in text for text in plan.keep)


def test_undo_keeps_folder_with_other_device_or_changed_settings():
    registration, current = registered_state()
    current.devices.append(make_device("other", ("東京", "新館"), host="203.0.113.5", platform="linux"))
    plan = reg.plan_undo(registration, current)
    assert plan.devices == ("sw1", "sw2") and plan.folders == ()
    assert any("新館" in text for text in plan.keep)
    registration, current = registered_state()
    current.folder(("東京", "新館")).llm_profiles = "all"
    plan = reg.plan_undo(registration, current)
    assert plan.folders == () and any("設定" in text for text in plan.keep)


def test_undo_when_nothing_left_is_empty():
    registration, _current = registered_state()
    plan = reg.plan_undo(registration, DeviceList(roots=[Folder("東京")]))
    assert plan.empty and plan.keep


def test_undo_keeps_device_used_as_jump_host_by_other_device():
    registration, current = registered_state()
    current.devices.append(make_device("other", ("東京",), host="203.0.113.5", platform="linux", jump_hosts=("sw1",)))
    plan = reg.plan_undo(registration, current)
    assert "sw1" not in plan.devices and any("踏み台" in text for text in plan.keep)


def test_names_used_by_model():
    assert model.name_key("SW1") == model.name_key("sw1")


def test_undo_removes_a_jump_host_and_its_user_registered_together_users_first():
    """公開前のレビューで見つけた：A と B（踏み台 A）を A→B の順に登録して戻すと、A を先に消そうとして全体が断られていた。"""
    jump = make_device("jA", ("東京", "新館"), host="192.0.2.31", platform="linux")
    user = make_device("jB", ("東京", "新館"), host="192.0.2.32", platform="linux", jump_hosts=("jA",))
    current = DeviceList(roots=[Folder("東京", children=[Folder("新館")])], devices=[jump, user])
    registration = reg.Registration((jump, user), (("東京", "新館"),), {("東京", "新館"): reg.folder_snapshot(current.folder(("東京", "新館")))})
    plan = reg.plan_undo(registration, current)
    assert plan.devices == ("jB", "jA") and plan.keep == ()
    result = reg.undo_operate(plan)(current)
    assert result.devices.devices == [] and result.devices.folder(("東京", "新館")) is None


def test_undo_keeps_the_jump_host_of_a_device_that_is_kept():
    jump = make_device("jA", ("東京",), host="192.0.2.31", platform="linux")
    user = make_device("jB", ("東京",), host="192.0.2.32", platform="linux", jump_hosts=("jA",))
    registration = reg.Registration((jump, user))
    edited = make_device("jB", ("東京",), host="192.0.2.99", platform="linux", jump_hosts=("jA",))  # 登録の後に直した：残す
    current = DeviceList(roots=[Folder("東京")], devices=[jump, edited])
    plan = reg.plan_undo(registration, current)
    assert plan.devices == () and any("jA" in text and "踏み台" in text for text in plan.keep)
    reg.undo_operate(plan)(current)  # 断られない
