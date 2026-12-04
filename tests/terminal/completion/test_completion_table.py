"""記録の表（30件以上の架空の端末の記録）が、全件正しく判定される（REQ-35。ADR-0011 決定7）。

判定の部品を、偽の時計で1件ずつ流す。送る文字・判定の種類・終了コード・終わりの決め手・入力待ちの種類・返した答え・
そのあとのプロンプト・ページャの回数・出力・画面の文字に合図が残らないこと・長く止まっているかを、記録の正しい判定と比べる。
"""

from __future__ import annotations

import ipaddress
import json
import re

import pytest

from commandpilot.terminal.completion.types import PromptState
from tests.terminal.completion.table import REQUIRED_CATEGORIES, TABLE_DIR, known_state, load_table, run

TABLE = load_table()
IDS = [record["name"] for record in TABLE]
ALLOWED_NETWORKS = [ipaddress.ip_network(n) for n in ("192.0.2.0/24", "198.51.100.0/24", "203.0.113.0/24")]


def test_the_table_has_thirty_or_more_records_and_every_group():
    assert len(TABLE) >= 30
    assert {record["category"] for record in TABLE} == REQUIRED_CATEGORIES


def test_names_do_not_overlap_and_files_are_one_per_record():
    assert len(set(IDS)) == len(IDS)
    files = sorted(TABLE_DIR.glob("*.json"))
    assert len(files) == len(TABLE)
    assert [path.stem.split("_", 1)[1] for path in files] == IDS


def test_the_table_has_the_required_shapes():
    """依頼書の「少なくとも次を入れる」の形が、表に入っている。"""
    text = "\n".join(record["name"] + " " + record["description"] for record in TABLE)
    chunks = "\n".join("".join(record["chunks"]) for record in TABLE)
    for word in (
        "bash", "zsh", "dash", "busybox", "ios", "junos", "sudo", "password", "passphrase", "confirm", "pager", "less",
        "syslog", "vi", "top", "mysql",
    ):
        assert word in text.lower(), word
    for shape in (
        "core-sw01#", "core-sw01(config)#", "core-sw01(config-if)#", "user@r1>", "user@r1#", "Password:",
        "[sudo] password for user:", "Enter passphrase for key '", "[confirm]", "[y/N]", "[Y/n]", "(yes/no", "Destination filename [startup-config]?",
        "--More--", "-- More --", "(END)", "\r\n:", "> ", "quote>", "%LINK-3-UPDOWN:", "root@web01:~#", "mysql>",
    ):
        assert shape in chunks, shape


def test_only_documentation_ip_addresses_are_used():
    for record in TABLE:
        blob = json.dumps(record)
        for found in re.findall(r"(?<![\d.])(\d{1,3}(?:\.\d{1,3}){3})(?![\d.])", blob):
            address = ipaddress.ip_address(found)
            assert any(address in network for network in ALLOWED_NETWORKS), (record["name"], found)


@pytest.mark.parametrize("record", TABLE, ids=IDS)
def test_the_sent_text_is_the_one_in_the_record(record):
    result = run(record)
    assert result.sent == record["sent"]
    assert result.marker_id == record["marker_id"]


@pytest.mark.parametrize("record", TABLE, ids=IDS)
def test_every_record_is_judged_as_the_record_says(record):
    expect = record["expect"]
    result = run(record)
    final = result.final
    assert final.kind == expect["kind"], (final, record["description"])
    assert final.exit_code == expect["exit_code"]
    assert final.decided_by == expect["decided_by"]
    assert final.waiting == expect["waiting"]
    assert result.answers == expect["answers"]
    assert result.earlier == expect["earlier"]
    assert final.long_stall is expect["long_stall"]
    assert final.reason == expect["reason"]
    assert final.state.base == expect["state_base"]
    if "state_mode" in expect:
        assert final.state.mode == expect["state_mode"]
    if "state_privilege" in expect:
        assert final.state.privilege == expect["state_privilege"]
    stats = final.pager
    assert {"pages": stats.pages, "spaces": stats.spaces, "quits": stats.quits, "truncated": stats.truncated} == expect["pages"]
    if expect["kind"] == "finished":
        assert final.output is not None
        for text in expect["output_contains"]:
            assert text in final.output, (text, final.output)
        for text in expect["output_excludes"]:
            assert text not in final.output, (text, final.output)
    else:
        assert final.output is None
    if expect["display_has_no_marker"]:
        assert "\x1b]7701" not in result.display


def test_a_pager_answer_is_only_space_or_q_in_the_whole_table():
    for record in TABLE:
        assert set(run(record).answers) <= {" ", "q"}, record["name"]


def test_no_answer_is_ever_returned_for_a_password_a_confirmation_or_anything_but_a_pager():
    for record in TABLE:
        for verdict in run(record).verdicts:
            if verdict.answer is not None:
                assert verdict.waiting == "pager", record["name"]


def test_the_start_state_is_learned_from_the_prompt_before_the_command():
    for record in TABLE:
        assert isinstance(known_state(record), PromptState)
