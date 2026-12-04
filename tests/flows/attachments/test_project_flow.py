"""案件資料の箇所の「送る文」（``material_of``）を、確認済みの資料として偽の LLM まで流す（REQ-74。REQ-75 で、人が箇所を選ぶ入れ物 ``ProjectPicks`` と画面の「案件資料を検索…」はやめた。
AI が自分で検索して渡す流れは tests/flows/test_investigate_rag.py が見る。ここは、箇所を送る文にする処理と、確認の画面・札を通った資料としての届き方）。

偽の PartsPilot の CLI（tests/fixtures/partspilot_rag）で検索し、偽の機器・偽の LLM で調査の流れを最後まで動かす。値はすべて架空。
"""

from __future__ import annotations

import hashlib
import json

import pytest

from commandpilot.flows.attachments import confirm as cf
from commandpilot.flows.attachments import payload as pl
from commandpilot.flows.attachments import project as pj
from tests.flows.attachments.test_attachments_flow import SCRIPTS, calls, doc_blocks, two_step_brain, worlds  # noqa: F401
from tests.flows.attachments.world import attach_set, confirmed_for, preview_for, run_with, use_api_profile, use_gui_audit
from tests.pilot_call.rag_support import (
    BROKEN_TABLE, CASE, KEY_VALUE, PLAIN, TABLE_SECRET, default_scenario, fast_service, make_cli, make_hit,
)
from tests.pilot_call.records_helpers import Env as RecordsEnv
from tests.pilot_call.records_helpers import read_zip

SECRET_TABLE_VALUE = "SECRET-PW-1234"
SECRET_KV_VALUE = "SECRET-KV-5678"
SECRET_KV_TAIL = "SECRET-KV-TAIL"


def searched(tmp_path):
    """偽の CLI で検索して、候補を得る（3件：秘密の印つきの表・「項目：値」・本文）。"""
    cli = make_cli(tmp_path / "cli", default_scenario())
    return fast_service(cli).query(CASE, ["x"]).hits


def materials_of(hits, *indexes):
    out = []
    for index in indexes:
        material = pj.material_of(hits[index])
        assert isinstance(material, pl.Material), hits[index].source
        out.append(material)
    return out


def test_only_the_chosen_hits_reach_the_gateway_and_each_is_a_reference_block(worlds, tmp_path):  # noqa: F811
    hits = searched(tmp_path)
    world = worlds(brain=two_step_brain(), scripts=SCRIPTS)
    use_gui_audit(world)
    chosen = materials_of(hits, 2)  # 本文だけを選ぶ
    confirmed = confirmed_for(world, attach_set(), raw=False, extra=chosen)
    outcome = run_with(world, confirmed)
    assert outcome.exit_code == 0, outcome
    sent = calls(world)
    blocks = doc_blocks(sent[0][1])
    assert list(blocks) == [f"{pl.SOURCE_PREFIX}{CASE}／design.md / 概要"]
    assert "PLAIN-BODY-0001" in sent[0][2]
    everything = "\n".join(prompt for _part, _src, prompt, _images in sent)
    assert SECRET_TABLE_VALUE not in everything and SECRET_KV_VALUE not in everything  # 選ばなかった箇所は届かない
    for part, sources, _prompt, _images in sent:  # 依頼の整理と報告にだけ全文。ほかの部品には渡さない
        if part in ("intake", "report"):
            assert doc_blocks(sources)
        if part == "read_output":
            assert not doc_blocks(sources)


@pytest.mark.parametrize("raw", [False, True], ids=["masked", "raw"])
def test_the_preview_is_what_the_fake_llm_received_and_marked_cells_follow_the_choice(worlds, tmp_path, raw):  # noqa: F811
    hits = searched(tmp_path)
    world = worlds(brain=two_step_brain(), scripts=SCRIPTS)
    use_api_profile(world)
    use_gui_audit(world)
    chosen = materials_of(hits, 0, 1, 2)
    shown = preview_for(world, attach_set(), raw=raw, extra=chosen)
    assert isinstance(shown, cf.PreviewData) and shown.raw is raw
    assert shown.secret_cells == 2  # 表の印のセル1つ＋「項目：値」の印のセル1つ（確認の画面に件数を出す）
    assert [row["origin"] for row in shown.sources] == ["project"] * 3
    confirmed = confirmed_for(world, attach_set(), raw=raw, extra=chosen)
    assert confirmed.fingerprint == shown.confirmed.fingerprint
    outcome = run_with(world, confirmed)
    assert outcome.exit_code == 0, outcome
    sent = calls(world)
    assert sent[0][2] == shown.prompt  # 確認の画面の中身と届いた中身が、1バイトも違わない
    for secret in (SECRET_TABLE_VALUE, SECRET_KV_VALUE, SECRET_KV_TAIL):
        assert (secret in sent[0][2]) is raw  # 原文なら届き、伏せるなら（印のセル・続きの行とも）届かない
    if not raw:
        assert pj.SECRET_PLACEHOLDER in sent[0][2]
    assert "<td>sw1</td>" in sent[0][2] and "メモ2<br>二行目" in sent[0][2]  # 表の構造は残る
    assert "PLAIN-BODY-0001" in sent[0][2]


def test_raw_mode_keeps_the_original_of_marked_cells_for_every_part_that_gets_the_documents(worlds, tmp_path):  # noqa: F811
    hits = searched(tmp_path)
    world = worlds(brain=two_step_brain(), scripts=SCRIPTS)
    use_gui_audit(world)
    confirmed = confirmed_for(world, attach_set(), raw=True, extra=materials_of(hits, 0))
    assert run_with(world, confirmed).exit_code == 0
    by_part = {part: prompt for part, _src, prompt, _images in calls(world) if part in ("intake", "report", "next_step")}
    assert SECRET_TABLE_VALUE in by_part["intake"] and SECRET_TABLE_VALUE in by_part["report"] and SECRET_TABLE_VALUE in by_part["next_step"]


def test_masked_mode_hides_marked_cells_from_every_part(worlds, tmp_path):  # noqa: F811
    hits = searched(tmp_path)
    world = worlds(brain=two_step_brain(), scripts=SCRIPTS)
    use_gui_audit(world)
    confirmed = confirmed_for(world, attach_set(), raw=False, extra=materials_of(hits, 0, 1))
    assert run_with(world, confirmed).exit_code == 0
    for _part, _src, prompt, _images in calls(world):
        assert SECRET_TABLE_VALUE not in prompt and SECRET_KV_VALUE not in prompt and SECRET_KV_TAIL not in prompt


def test_a_broken_table_is_never_sent_in_either_mode(worlds):  # noqa: F811
    found = [make_hit(BROKEN_TABLE, file="broken.md"), make_hit(f"<table><tr><td>{SECRET_TABLE_VALUE}</td></table>", ["A1"], file="b2.md")]
    results = [pj.material_of(hit) for hit in found]
    assert all(isinstance(result, pj.Broken) for result in results)  # 壊れた箇所は、送る文にならない
    world = worlds(brain=two_step_brain(), scripts=SCRIPTS)
    use_gui_audit(world)
    for raw in (False, True):
        confirmed = confirmed_for(world, attach_set(("設計.txt", b"UNIQUE-BODY-PHRASE-4471\n")), raw=raw, extra=())
        assert [d.name for d in confirmed.documents] == ["設計.txt"]  # 壊れた箇所は、確認済みの中身に入らない
    assert run_with(world, confirmed).exit_code == 0
    assert not any("broken.md" in source for _p, sources, _pr, _i in calls(world) for source in sources)
    assert not any(SECRET_TABLE_VALUE in prompt for _p, _s, prompt, _i in calls(world))


def test_records_audit_log_and_zip_have_names_sources_counts_and_digests_but_no_body(worlds, tmp_path):  # noqa: F811
    records_env = RecordsEnv(tmp_path)
    hits = searched(tmp_path)
    from tests.flows.investigate_support import make_flow_world

    world = make_flow_world(tmp_path, brain=two_step_brain(), scripts=SCRIPTS)
    use_gui_audit(world)
    chosen = materials_of(hits, 0, 1, 2)
    confirmed = confirmed_for(world, attach_set(), raw=True, extra=chosen)
    outcome = run_with(world, confirmed)
    assert outcome.exit_code == 0, outcome
    records_text = world.task.path.read_text(encoding="utf-8")
    audit_text = (world.root / "data" / "audit" / "audit.jsonl").read_text(encoding="utf-8")
    everything = {"task": records_text, "audit": audit_text}
    code, lines, err, _out = records_env.export()
    assert code == 0, (lines, err)
    _manifest, contents = read_zip(records_env.out / "CommandPilot.zip")
    for name, data in contents.items():
        everything[name] = data.decode("utf-8", errors="replace")
    forbidden = [SECRET_TABLE_VALUE, SECRET_KV_VALUE, SECRET_KV_TAIL, "PLAIN-BODY-0001", "メモ1", "コアスイッチは sw1 です"]
    for name, text in everything.items():
        for word in forbidden:
            assert word not in text, (name, word)
    # 残るもの：名前・出典・文字数・SHA-256・印のセルの数
    received = [row for row in world.task.read() if row["type"] == "attachments_received"][0]
    by_name = {d["name"]: d for d in received["documents"]}
    table = by_name[f"{CASE}／net.xlsx / Net / A1:C3"]
    assert table["origin"] == "project" and table["case"] == CASE and table["source"] == "net.xlsx / Net / A1:C3"
    assert table["secret_cells"] == 1 and table["chars"] > 0 and table["carried"] is False
    assert table["sha256"] == hashlib.sha256(hits[0].display.encode()).hexdigest()
    [row] = [json.loads(line) for line in audit_text.splitlines() if '"llm_attachments_sent"' in line]
    assert {d["name"] for d in row["payload"]["documents"]} == set(by_name)
    assert all(d["origin"] == "project" for d in row["payload"]["documents"])
    called = [row for row in world.task.read() if row["type"] == "part_called"][0]
    assert any(item["name"].startswith(f"{CASE}／") for item in called["attachments"])
    assert SECRET_TABLE_VALUE not in called["prompt"]


def test_the_fingerprint_changes_with_the_choice_of_hits_and_with_raw_or_masked(worlds, tmp_path):  # noqa: F811
    hits = searched(tmp_path)
    world = worlds(brain=two_step_brain(), scripts=SCRIPTS)
    a = confirmed_for(world, attach_set(), extra=materials_of(hits, 0))
    b = confirmed_for(world, attach_set(), extra=materials_of(hits, 0, 2))
    c = confirmed_for(world, attach_set(), raw=True, extra=materials_of(hits, 0))
    assert len({a.fingerprint, b.fingerprint, c.fingerprint}) == 3
    assert a.fingerprint == confirmed_for(world, attach_set(), extra=materials_of(hits, 0)).fingerprint


def test_a_material_with_the_same_key_is_added_once(worlds, tmp_path):  # noqa: F811
    hits = searched(tmp_path)
    world = worlds(brain=two_step_brain(), scripts=SCRIPTS)
    material = materials_of(hits, 2)[0]
    confirmed = confirmed_for(world, attach_set(), extra=[material, material])
    assert len(confirmed.documents) == 1


def test_a_secret_word_the_flow_knows_is_still_masked_in_masked_mode_after_the_cell_mask(worlds, tmp_path):  # noqa: F811
    world = worlds(brain=two_step_brain(), scripts=SCRIPTS)
    use_gui_audit(world)
    hit = make_hit("（章）手順\nログインは Tr0ub4dor-fake-9 で行う。", file="手順.md")
    confirmed = confirmed_for(world, attach_set(), raw=False, extra=materials_of([hit], 0))
    assert run_with(world, confirmed, known_secrets=("Tr0ub4dor-fake-9",)).exit_code == 0
    assert all("Tr0ub4dor-fake-9" not in prompt for _p, _s, prompt, _i in calls(world))  # 関所の伏せ字も、このあとにかかる
