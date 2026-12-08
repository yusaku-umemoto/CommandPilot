"""REQ-101：AI の一括登録は、一覧から何も捨てず・伏せ字もかけず・断らずに、確認の画面で見せた文をそのまま送る。LLM は偽。値はすべて架空。

- パスワードらしい列・値・語がある一覧（CSV・Excel・貼り付け・文）は、どの形でも、値の3行ぶんが送る文にそのまま入る。注意の語が出ても、文は変わらない
- 送る行・文字数の上限（100 行・20,000 字・1つの欄 200 字）は残る
- 確認で見せた文と、偽の LLM が受け取った一覧の区切りは同じ（関所の口 ``ask_device_list_unmasked`` を通して確かめる）。作業記録に一覧の中身は無い
- AI がパスワードらしい列に名前・ホストなどの役割を当てたら、その列の値を機器一覧に入れずに断る。機器の名前・ホストがパスワードらしい語に似ていても、普通に登録する
"""

from __future__ import annotations

import io
import json
from pathlib import Path

import pytest

from commandpilot.flows import device_register as reg
from commandpilot.llm.clients import Reply
from commandpilot.parts.device_list import part as list_part
from commandpilot.settings.devices.model import DeviceList, Folder
from tests.flows.investigate_support import device_list_reply
from tests.test_gateway import CHOICE, Env

VALUES = ("Zq1-first-val", "Zq2-second-val", "Zq3-last-val")
HEADERS = ["PW", "パスワード", "Password", "User", "PIN", "SSH鍵", "AuthKey", "P/W", "パス", "暗号", "認証", "Kennwort", "ユーザー名", "認証情報", "Token", "Secret"]


def csv_source(header: str, *, name_header: str = "Hostname", extra: list[str] | None = None) -> reg.Source:
    lines = [*(extra or []), f"{name_header},IP,{header}", *(f"sw{i},192.0.2.{i},{value}" for i, value in enumerate(VALUES, start=1))]
    made = reg.load_table_bytes("list.csv", ("\n".join(lines) + "\n").encode("utf-8"))
    assert isinstance(made, reg.Source), made
    return made


def rendered_of(source: reg.Source | reg.Refusal) -> reg.Rendered:
    assert isinstance(source, reg.Source), source
    made = reg.render(source)
    assert isinstance(made, reg.Rendered), made
    return made


def reading(**more) -> list_part.TableReading:
    base = {
        "sheet": 1, "header_row": 1, "columns": [{"role": "name", "column": 1}, {"role": "host", "column": 2}],
        "fill_down_columns": [], "kind_values": [], "kind_default": "ssh", "platform_values": [], "platform_default": "linux",
        "folder_plan": {"mode": "fixed", "fixed": "東京"}, "skip_rows": [], "skip_values": [],
    }
    base.update(more)
    return list_part.TableReading.model_validate(base)


# ---------------------------------------------------------------- 何も捨てない・伏せない・断らない


@pytest.mark.parametrize("header", HEADERS)
def test_every_value_of_a_password_like_column_stays_in_the_text_for_csv_xlsx_and_paste(header):
    from openpyxl import Workbook

    csv_made = rendered_of(csv_source(header))
    book = Workbook()
    for row in (["Hostname", "IP", header], *([f"sw{i}", f"192.0.2.{i}", v] for i, v in enumerate(VALUES, start=1))):
        book.active.append(row)
    buffer = io.BytesIO()
    book.save(buffer)
    xlsx_made = rendered_of(reg.load_table_bytes("list.xlsx", buffer.getvalue()))
    pasted = "\n".join("\t".join(row) for row in (["Hostname", "IP", header], *([f"sw{i}", f"192.0.2.{i}", v] for i, v in enumerate(VALUES, start=1))))
    pasted_made = rendered_of(reg.load_pasted(pasted))
    for made in (csv_made, xlsx_made, pasted_made):
        for value in VALUES:
            assert value in made.text, (header, value, made.text)
        assert header in made.text  # 見出しも、そのまま
        assert made.masked_lines == 0 and not any(value in " ".join(made.warning_words) for value in VALUES)  # 注意に値は入らない


@pytest.mark.parametrize("header", HEADERS)
def test_the_source_keeps_every_column_and_the_template_style_columns_are_not_dropped(header):
    source = csv_source(header)
    [sheet] = source.sheets
    assert sheet.column_count == 3 and all(len(cells) == 3 for _number, cells in sheet.raw_rows())
    assert not hasattr(source, "secret_columns")  # 捨てた列の名前を持つ欄は無い


def test_a_list_with_info_rows_above_and_two_tables_keeps_every_value():
    made = rendered_of(csv_source("PW", extra=["Site,Tokyo,Vendor,Cisco", "Owner,netops,Updated,2026-01-01", ""]))
    assert all(value in made.text for value in VALUES) and "Owner" in made.text
    two = "\n".join(["Hostname,IP,Platform", "a1,192.0.2.1,linux", "", "Hostname,IP,Password", *(f"b{i},198.51.100.{i},{v}" for i, v in enumerate(VALUES, start=1))])
    made = rendered_of(reg.load_pasted(two))
    assert all(value in made.text for value in VALUES)


@pytest.mark.parametrize(
    "text",
    [
        "sw1 192.0.2.1 備考 PW=Zq1-first-val\nsw2 192.0.2.2 備考 PW=Zq2-second-val\nsw3 192.0.2.3 備考 PW=Zq3-last-val",
        "sw1 192.0.2.1 初期PW Zq1-first-val\nsw2 192.0.2.2 初期PW Zq2-second-val\nsw3 192.0.2.3 初期PW Zq3-last-val",
        "login: sw1 / password: Zq1-first-val\nlogin: sw2 / password: Zq2-second-val\nlogin: sw3 / password: Zq3-last-val",
    ],
)
def test_a_text_list_with_password_words_is_not_refused_and_is_sent_as_it_is_with_a_warning(text):
    source = reg.load_pasted(text)
    assert isinstance(source, reg.Source)  # 断らない
    made = rendered_of(source)
    for value in VALUES:
        assert value in made.text
    assert made.warning_words and made.masked_lines == 0
    assert all(value not in word for word in made.warning_words for value in VALUES)
    attached = reg.load_attachment("list.pdf", "pdf", b"", text)
    assert isinstance(attached, reg.Source) and all(value in rendered_of(attached).text for value in VALUES)


@pytest.mark.parametrize(
    "pasted",
    [
        "markdown\n| Hostname | IP | Password |\n|---|---|---|\n| sw1 | 192.0.2.1 | Zq1-first-val |\n| sw2 | 192.0.2.2 | Zq2-second-val |\n| sw3 | 192.0.2.3 | Zq3-last-val |",
        "Hostname;IP;Password\nsw1;192.0.2.1;Zq1-first-val\nsw2;192.0.2.2;Zq2-second-val\nsw3;192.0.2.3;Zq3-last-val",
        "Hostname,IP,Password\nsw1,192.0.2.1,Zq1-first-val,extra\nsw2,192.0.2.2,Zq2-second-val\nsw3,192.0.2.3,Zq3-last-val",
        "Hostname        IP              Password\nsw1             192.0.2.1       Zq1-first-val\nsw2             192.0.2.2       Zq2-second-val\nsw3             192.0.2.3       Zq3-last-val",
        '[{"host": "sw1", "ip": "192.0.2.1", "password": "Zq1-first-val"}, {"host": "sw2", "ip": "192.0.2.2", "password": "Zq2-second-val"},\n {"host": "sw3", "ip": "192.0.2.3", "password": "Zq3-last-val"}]',
        "- host: sw1\n  ip: 192.0.2.1\n  password: Zq1-first-val\n- host: sw2\n  ip: 192.0.2.2\n  password: Zq2-second-val\n- host: sw3\n  ip: 192.0.2.3\n  password: Zq3-last-val",
        "ssh://alice:Zq1-first-val@192.0.2.1\nssh://bob:Zq2-second-val@192.0.2.2\nssh://carol:Zq3-last-val@192.0.2.3",
    ],
)
def test_other_forms_of_a_pasted_list_keep_every_value_and_are_never_refused(pasted):
    made = rendered_of(reg.load_pasted(pasted))
    assert all(value in made.text for value in VALUES)
    assert not made.text.count("＊＊") and "［伏せました］" not in made.text  # 伏せ字の印は付けない


def test_credential_store_values_in_the_list_are_not_touched_by_the_render():
    secret = "Zq-store-secret-77"
    pasted = reg.load_pasted(f"Hostname,IP,備考\nsw1,192.0.2.1,{secret}\nsw2,192.0.2.2,x")
    assert secret in rendered_of(pasted).text  # 資格情報ストアにある値と同じ文字でも、送る文は変えない


def test_the_limits_still_apply_rows_cells_and_text_length():
    def table(count: int) -> reg.Rendered:
        rows = [f"sw{i},192.0.2.{i % 250},{i}" for i in range(1, count + 1)]
        return rendered_of(reg.load_pasted("\n".join(["Hostname,IP,PW", *rows])))

    whole = table(reg.MAX_SEND_ROWS)
    assert whole.omitted_rows == 0 and "sw100" in whole.text  # 100 行までは全部送る
    over = table(reg.MAX_SEND_ROWS + 50)
    assert over.omitted_rows > 0 and "sw150" not in over.text and "PW" in over.text  # 超えたら、先頭の行だけ送り、省略した行の数を数える（捨てて黙るのではない）
    long_cell = "Q" * (reg.MAX_CELL_CHARS + 50)
    cell = rendered_of(reg.load_pasted(f"Hostname,IP,PW\nsw1,192.0.2.1,{long_cell}\nsw2,192.0.2.2,x"))
    assert "Q" * reg.MAX_CELL_CHARS in cell.text and "Q" * (reg.MAX_CELL_CHARS + 1) not in cell.text
    fits = reg.load_pasted("x" * (reg.MAX_TEXT_CHARS - 20))
    assert isinstance(fits, reg.Source) and isinstance(reg.render(fits), reg.Rendered)  # 上限以内は、そのまま送る文になる
    big = reg.load_pasted("x" * (reg.MAX_TEXT_CHARS + 1))
    assert isinstance(big, reg.Source) and reg.render(big) == reg.Refusal(reg.TEXT_TOO_LONG)  # 超えたら、切って送らず、表にして添付するよう案内して断る（量の決まり。秘密のためではない）


def test_the_warning_words_are_names_of_the_columns_never_values_and_at_most_eight():
    headers = ["PW", "Password", "Secret", "Token", "ユーザー名", "User", "認証情報", "AuthKey", "PIN", "SSH鍵"]
    made = rendered_of(reg.load_table_bytes("list.csv", (",".join(["Hostname", *headers]) + "\nsw1," + ",".join(f"v{i}" for i in range(len(headers))) + "\n").encode("utf-8")))
    assert 0 < len(made.warning_words) <= reg.MAX_SECRET_WORDS_SHOWN
    assert not any(word.startswith("v") and word[1:].isdigit() for word in made.warning_words)


def test_a_list_without_any_password_like_word_has_no_warning():
    made = rendered_of(reg.load_pasted("Hostname,IP,Platform\nsw1,192.0.2.1,linux\nsw2,192.0.2.2,cisco-ios"))
    assert made.warning_words == ()


@pytest.mark.parametrize("name", ["snmp01", "token01", "pass01", "pw1", "pin1", "user-gw", "secret-sw", "password-server"])
def test_a_machine_with_a_password_like_name_is_registered_with_its_own_name(name):
    source = reg.load_table_bytes("list.csv", (f"Hostname,IP\n{name},192.0.2.9\nsw2,192.0.2.10\nsw3,192.0.2.11\n").encode("utf-8"))
    assert isinstance(source, reg.Source)
    proposal = reg.proposal_from_reading(source, reading())
    assert isinstance(proposal, reg.Proposal)
    result = reg.evaluate(proposal, DeviceList(roots=[Folder("東京")]), None, None)
    assert [candidate.device.name for candidate in result.rows] == [name, "sw2", "sw3"]


# ---------------------------------------------------------------- AI が、パスワードらしい列に役割を当てたら、断る


@pytest.mark.parametrize("header", ["PW", "パスワード", "Password", "Secret", "AuthKey", "SSH鍵"])
@pytest.mark.parametrize("role", ["name", "host", "username", "credential"])
def test_a_role_given_to_a_password_like_column_is_refused_and_no_value_reaches_the_proposal(header, role):
    source = csv_source(header)
    result = reg.proposal_from_reading(source, reading(columns=[{"role": "name", "column": 1}, {"role": "host", "column": 2}, {"role": role, "column": 3}] if role not in ("name", "host") else [{"role": "name", "column": 1}, {"role": role if role == "host" else "host", "column": 3}]))
    assert isinstance(result, reg.Refusal) and result.text == reg.TEXT_SECRET_ROLE


def test_a_folder_column_that_is_a_password_column_is_refused():
    source = csv_source("Password")
    folder_plan = {"mode": "columns", "fixed": "", "columns": [3]}
    result = reg.proposal_from_reading(source, reading(folder_plan=folder_plan))
    assert isinstance(result, reg.Refusal) and result.text == reg.TEXT_SECRET_ROLE


def test_the_devices_built_from_a_list_with_a_password_column_have_no_password_value():
    source = csv_source("Password")
    proposal = reg.proposal_from_reading(source, reading())
    assert isinstance(proposal, reg.Proposal)
    result = reg.evaluate(proposal, DeviceList(roots=[Folder("東京")]), None, None)
    dumped = repr([candidate.device for candidate in result.rows]) + repr(result)
    assert all(value not in dumped for value in VALUES)


# ---------------------------------------------------------------- 確認で見せた文＝関所に渡った文（偽の LLM）


def decide(env: Env, source: reg.Source, *, request: str = "登録して", known_secrets=()) -> tuple[reg.ListDecision, reg.Rendered]:
    rendered = rendered_of(source)
    env.client.replies.append(Reply(json.dumps(device_list_reply("cannot", reason="読めない"), ensure_ascii=False), 10, 5, "stop", False))
    result = reg.decide_list(request=request, source=source, rendered=rendered, folders=["東京"], gateway=env.gateway(), profile_id="default",
                             permission=CHOICE, task=env.task(), known_secrets=known_secrets)
    return result, rendered


@pytest.fixture
def env(tmp_path: Path) -> Env:
    return Env(tmp_path / "root")


def test_the_list_the_fake_llm_receives_is_the_text_shown_for_confirmation_and_the_record_has_no_content(env: Env):
    source = csv_source("Password", extra=["Site,Tokyo,Vendor,Cisco"])
    result, rendered = decide(env, source)
    assert result.status == reg.STATUS_CANNOT, result
    [sent] = env.client.prompts
    assert rendered.text in sent  # 確認で見せた文は、1文字も変わらず届く（伏せ字なし）
    assert all(value in sent for value in VALUES)
    records = env.task().read()
    called = [r for r in records if r["type"] == "part_called"][0]
    assert all(value not in repr(records) for value in VALUES) and "sw1" not in called["prompt"]
    [attachment] = called["attachments"]
    assert attachment["chars"] == len(rendered.text) and attachment["sha256"] == reg.ConfirmedDeviceList(rendered.text).sha256 and attachment["name"] == "list.csv"


def test_the_request_text_is_masked_but_the_list_is_not_even_when_the_store_value_is_in_both(env: Env):
    secret = "Zq-store-secret-77"
    source = reg.load_pasted(f"Hostname,IP,備考\nsw1,192.0.2.1,{secret}\nsw2,192.0.2.2,x")
    assert isinstance(source, reg.Source)
    result, rendered = decide(env, source, request=f"{secret} を使って登録して", known_secrets=(secret,))
    assert result.status == reg.STATUS_CANNOT, result
    [sent] = env.client.prompts
    assert sent.count(secret) == 1 and secret in rendered.text  # 一覧の中の1回だけ。依頼の文の分は伏せる
