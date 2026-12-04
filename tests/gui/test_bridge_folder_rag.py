"""フォルダの設定の窓の「RAG で検索する案件」（REQ-75。ADR-0039 決定3。gui/bridge.py の rag_cases・rag_index・folder_settings・protected_plan／apply）。

偽の PartsPilot の CLI（tests/fixtures/partspilot_rag）と、偽の設定ファイルだけを使う（窓は開かない）。値はすべて架空。
- 案件を足す変更（広げる変更）は、安全性を下げる変更として確認が要り、監査ログに残る。狭める変更・継承に戻す変更は、確認なしで書く
- 手での書き換えは、画面で確かめるまで効かない
- 案件の一覧は PartsPilot から読む（索引が古い・未索引の印つき）。読めないときは理由を返す。索引の更新に渡せる案件は、最後に読んだ一覧にある名前だけ
"""

from __future__ import annotations

import inspect
import json
import threading
from pathlib import Path

import pytest

from commandpilot.gui.ai_pane import AiHooks
from commandpilot.gui.bridge import Api
from commandpilot.pilot_call.rag import RagService
from commandpilot.safety.protected import values
from commandpilot.settings.config import Config
from commandpilot.settings.rag_cases import cases_of
from tests.fixtures.partspilot_rag.fake_cli import requests_of
from tests.gui.helpers import Rig
from tests.pilot_call.rag_support import CASE, CASE_B, default_scenario, fast_service, make_cli
from tests.protected_support import World

OTHER = "架空案件C"
TOKYO = "東京"
PLACE = values.folder_place((TOKYO,))


@pytest.fixture
def world(tmp_path: Path) -> World:
    w = World(tmp_path)
    w.write_devices()
    w.write_config(Config())
    w.confirm_everything()
    return w


def make_rig(tmp_path: Path, world: World, service: RagService) -> Rig:
    return Rig(tmp_path, devices_file=world.devices_file, ai_hooks=AiHooks(rag=service))


@pytest.fixture
def cli(tmp_path: Path) -> Path:
    return make_cli(tmp_path / "rag-cli", default_scenario())


@pytest.fixture
def rig(tmp_path: Path, world: World, cli: Path):
    r = make_rig(tmp_path, world, fast_service(cli))
    yield r
    r.close()


def plan(rig: Rig, value: object) -> dict:
    return rig.api.protected_plan({"mode": "set", "changes": [{"place": PLACE, "setting": values.F_RAG_CASES, "value": value}]})


def saved_lines(world: World) -> list[dict]:
    return [e["payload"] for e in world.audit_entries() if e["kind"] == "protected_setting_changed" and e["payload"]["setting"] == values.F_RAG_CASES]


# ---- 口の形 ----


def test_the_two_doors_take_no_path_and_no_text_to_run():
    assert list(inspect.signature(Api.rag_cases).parameters) == ["self"]
    assert list(inspect.signature(Api.rag_index).parameters) == ["self", "case"]


# ---- 案件の一覧（窓を開いたとき、裏で読む） ----


def test_the_case_list_comes_with_marks_and_the_names_that_cannot_be_used_are_left_out(tmp_path, world):
    scenario = default_scenario()
    scenario["cases"] = [*scenario["cases"], {"case": "../x", "indexed": True}, {"case": OTHER, "indexed": True, "stale_files": ["a.xlsx"]}]
    cli = make_cli(tmp_path / "rag-cli2", scenario)
    r = make_rig(tmp_path / "r", world, fast_service(cli))
    try:
        listed = r.api.rag_cases()
    finally:
        r.close()
    assert listed["ok"] and listed["skipped"] == 1 and "1" in listed["notice"]
    rows = {row["name"]: row for row in listed["cases"]}
    assert set(rows) == {CASE, CASE_B, OTHER}  # 使えない名前（../x）は一覧に出さない
    assert rows[CASE]["indexed"] is True and rows[CASE]["stale"] is False
    assert rows[CASE_B]["indexed"] is False  # 未索引
    assert rows[OTHER]["stale"] is True  # 索引が古い


ID_A, ID_B, ID_C = "a1" * 16, "b2" * 16, "c3" * 16


def id_scenario(**more) -> dict:
    """識別子が使える PartsPilot（features の case_id・allowed_cases）。C は識別子が重なっている・D は識別子がまだ無い。"""
    scenario = default_scenario(
        features=["case_id", "allowed_cases"],
        cases=[
            {"case": CASE, "indexed": True, "case_id": ID_A, "warnings": []},
            {"case": CASE_B, "indexed": True, "case_id": ID_B, "warnings": []},
            {"case": "架空案件C", "indexed": True, "case_id": ID_C, "warnings": ["case_id_duplicate"]},
            {"case": "架空案件D", "indexed": False, "case_id": None, "warnings": []},
        ],
    )
    scenario.update(more)
    return scenario


def test_with_an_id_capable_partspilot_the_row_value_is_the_case_id_and_cases_without_a_usable_id_cannot_be_bound(tmp_path, world):
    cli = make_cli(tmp_path / "rag-id", id_scenario())
    r = make_rig(tmp_path / "r", world, fast_service(cli))
    try:
        listed = r.api.rag_cases()
    finally:
        r.close()
    assert listed["ok"] and listed["by_id"] is True
    rows = {row["name"]: row for row in listed["cases"]}
    assert (rows[CASE]["value"], rows[CASE]["case_id"], rows[CASE]["bindable"], rows[CASE]["reason"]) == (ID_A, ID_A, True, "")
    assert (rows[CASE_B]["value"], rows[CASE_B]["bindable"]) == (ID_B, True)
    duplicate = rows["架空案件C"]
    assert duplicate["bindable"] is False and "同じ識別子の案件が複数" in duplicate["reason"] and duplicate["value"] == "架空案件C"
    assert duplicate["case_id"] == ID_C  # 識別子は返すが、結べない（値は識別子にしない）
    no_id = rows["架空案件D"]
    assert no_id["bindable"] is False and "PartsPilot で索引を作ってください" in no_id["reason"] and no_id["case_id"] is None and no_id["value"] == "架空案件D"


def test_with_an_old_partspilot_without_features_the_row_value_is_the_name_and_every_case_can_be_bound(tmp_path, world):
    cli = make_cli(tmp_path / "rag-old", default_scenario())
    r = make_rig(tmp_path / "r", world, fast_service(cli))
    try:
        listed = r.api.rag_cases()
    finally:
        r.close()
    assert listed["ok"] and listed["by_id"] is False
    for row in listed["cases"]:
        assert row["value"] == row["name"] and row["bindable"] is True and row["reason"] == ""


def test_a_case_id_can_be_saved_through_the_confirmation_path_and_the_name_is_still_the_name_to_index(tmp_path, world):
    cli = make_cli(tmp_path / "rag-id2", id_scenario())
    r = make_rig(tmp_path / "r", world, fast_service(cli))
    try:
        listed = r.api.rag_cases()
        value = [row["value"] for row in listed["cases"] if row["name"] in (CASE, CASE_B)]
        planned = plan(r, value)
        assert planned["confirm"] is True  # 識別子で結んでも、広げる変更は確認が要る
        assert r.api.rag_index(CASE_B)["ok"]  # 索引の更新は、名前で渡す
    finally:
        r.close()
    assert requests_of(cli)[-1]["params"] == {"case": CASE_B}


def test_the_confirmation_shows_the_case_names_and_not_only_the_ids(tmp_path, world):
    """識別子で結ぶ確認でも、どの案件（どの顧客）かを人が見分けられるよう、名前を出す（注記・変更前後の値）。"""
    cli = make_cli(tmp_path / "rag-id3", id_scenario())
    r = make_rig(tmp_path / "r", world, fast_service(cli))
    try:
        listed = r.api.rag_cases()
        value = [row["value"] for row in listed["cases"] if row["name"] in (CASE, CASE_B)]
        planned = plan(r, value)
    finally:
        r.close()
    text = json.dumps(planned, ensure_ascii=False)
    assert planned["confirm"] is True
    assert f"{CASE}（識別子 {ID_A[:8]}…）" in text and f"{CASE_B}（識別子 {ID_B[:8]}…）" in text
    shown = json.dumps([planned["lowerings"][0]["notes"], [row["after_text"] for row in planned["items"]]], ensure_ascii=False)
    assert ID_A not in shown and ID_B not in shown  # 人に見せる文には、32文字の識別子そのものは出さない


def test_an_id_that_is_not_in_the_list_is_shown_as_not_found_and_before_reading_the_list_as_unknown_name():
    from commandpilot.settings import rag_cases as rc  # noqa: PLC0415

    other = "c" * 32
    rc.remember_case_names({ID_A: "甲案件"})
    assert rc.case_label(ID_A) == f"甲案件（識別子 {ID_A[:8]}…）"
    assert rc.case_label(other) == f"識別子 {other[:8]}…（PartsPilot の一覧に見つかりません）"
    assert rc.case_label("名前のままの案件") == "名前のままの案件"  # 名前の形の値はそのまま
    assert rc.case_labels([ID_A, "乙"]) == [f"甲案件（識別子 {ID_A[:8]}…）", "乙"]


def test_a_case_id_is_shown_with_its_name_in_the_value_text_of_the_import_confirmation_and_the_move_table():
    from commandpilot.safety.protected import describe, values  # noqa: PLC0415
    from commandpilot.settings import rag_cases as rc  # noqa: PLC0415

    rc.remember_case_names({ID_A: "甲案件"})
    shown = describe.value_text(values.F_RAG_CASES, [ID_A, "乙"])
    assert shown == f"甲案件（識別子 {ID_A[:8]}…）、乙"
    assert ID_A not in shown


def test_a_cli_that_cannot_be_found_comes_back_as_a_reason_and_a_code(tmp_path, world):
    r = make_rig(tmp_path, world, RagService(lambda: str(tmp_path / "nowhere" / "partspilot")))
    try:
        listed = r.api.rag_cases()
    finally:
        r.close()
    assert listed["ok"] is False and listed["code"] == "not_found" and listed["rag_code"] == "not_found" and listed["message"]
    assert str(tmp_path) not in json.dumps(listed, ensure_ascii=False)  # パスは返さない


def test_a_broken_result_or_a_missing_operation_comes_back_as_a_reason(tmp_path, world):
    broken = make_cli(tmp_path / "bad", default_scenario(mode={"rag-status": "bad_json"}))
    r = make_rig(tmp_path / "r1", world, fast_service(broken))
    try:
        assert r.api.rag_cases()["code"] == "bad_output"
    finally:
        r.close()
    no_rag = make_cli(tmp_path / "norag", default_scenario(operations=["rag-status"]))
    r = make_rig(tmp_path / "r2", world, fast_service(no_rag))
    try:
        assert r.api.rag_cases()["code"] == "no_rag"
    finally:
        r.close()


def test_only_one_operation_runs_at_a_time(rig):
    held = threading.Event()
    with rig.api._rag_ops._lock:
        held.set()
        busy = rig.api.rag_cases()
    assert held.is_set() and busy["ok"] is False and busy["code"] == "busy" and busy["message"]


# ---- 索引の更新 ----


def test_only_a_case_in_the_last_list_can_be_indexed_and_nothing_else_reaches_partspilot(rig, cli):
    assert rig.api.rag_index(CASE)["code"] == "unknown_case"  # 一覧を読む前は、どの案件も渡せない
    assert rig.api.rag_cases()["ok"]
    for case in ("../etc", "架空案件X", "", None, 5, CASE + "/x", [CASE]):
        assert rig.api.rag_index(case)["code"] == "unknown_case", case
    assert [row["operation"] for row in requests_of(cli)] == ["rag-status"]  # 断ったものは、PartsPilot へ渡していない
    done = rig.api.rag_index(CASE_B)
    assert done["ok"] is True and done["review"] is False and done["notice"] == ""
    assert [row["operation"] for row in requests_of(cli)] == ["rag-status", "rag-index"]
    assert requests_of(cli)[-1]["params"] == {"case": CASE_B}


def test_an_index_update_that_could_not_read_some_files_says_so(tmp_path, world):
    cli = make_cli(tmp_path / "rag-r", default_scenario(index_outcome="review"))
    r = make_rig(tmp_path / "r", world, fast_service(cli))
    try:
        r.api.rag_cases()
        done = r.api.rag_index(CASE)
    finally:
        r.close()
    assert done["ok"] is True and done["review"] is True and done["notice"]


# ---- 結びつけ：広げると確認が要り、監査ログに残る ----


def test_the_folder_view_has_the_row_with_inherit_as_the_start(rig):
    view = rig.api.folder_settings(TOKYO)
    assert view["ok"]
    row = view["rag_cases"]
    assert (row["setting"], row["own"], row["effective"]) == (values.F_RAG_CASES, "inherit", [])  # いちばん上まで継承なら「なし」
    assert row["pending"] is False and row["source_label"]


def test_binding_a_case_needs_the_confirmation_and_is_written_to_the_audit_log_before_the_file(rig, world):
    first = plan(rig, [CASE, CASE_B])
    assert first["ok"] and first["applied"] is False and first["confirm"] is True and first["token"]
    assert rig.api.folder_settings(TOKYO)["rag_cases"]["own"] == "inherit"  # 確認の前は、何も書いていない
    assert saved_lines(world) == []
    done = rig.api.protected_apply(first["token"])
    assert done["ok"] and done["applied"] is True
    row = rig.api.folder_settings(TOKYO)["rag_cases"]
    assert row["own"] == [CASE, CASE_B] and row["effective"] == [CASE, CASE_B]
    lines = saved_lines(world)
    assert len(lines) == 1 and lines[0]["after"] == [CASE, CASE_B] and lines[0]["place"] == PLACE
    assert rig.api.protected_apply(first["token"])["ok"] is False  # 札は1回だけ


def test_adding_one_more_case_is_widening_but_narrowing_and_going_back_to_inherit_need_no_confirmation(rig, world):
    rig.api.protected_apply(plan(rig, [CASE])["token"])
    wider = plan(rig, [CASE, CASE_B])
    assert wider["confirm"] is True  # 案件が増える
    rig.api.protected_apply(wider["token"])
    narrower = plan(rig, [CASE_B])
    assert narrower["applied"] is True and "confirm" not in narrower  # 狭める：確認なし
    assert rig.api.folder_settings(TOKYO)["rag_cases"]["own"] == [CASE_B]
    none = plan(rig, "none")
    assert none["applied"] is True
    from_none = plan(rig, [CASE])
    assert from_none["confirm"] is True  # 「なし」から案件を結ぶのは広げる変更
    back = plan(rig, "inherit")
    assert back["applied"] is True and rig.api.folder_settings(TOKYO)["rag_cases"]["own"] == "inherit"


def test_a_name_that_cannot_be_used_is_refused_and_nothing_is_written(rig, world):
    for bad in (["../x"], [CASE, CASE], [], "all", 5, [CASE, 5]):
        refused = plan(rig, bad)
        assert refused["ok"] is False, bad
    assert saved_lines(world) == [] and rig.api.folder_settings(TOKYO)["rag_cases"]["own"] == "inherit"
    too_many = plan(rig, [f"案件{n}" for n in range(21)])
    assert too_many["ok"] is False  # 1つのフォルダに結べるのは20件まで


def test_a_manual_edit_that_widens_does_not_take_effect_until_it_is_confirmed_on_the_screen(rig, world):
    def widen(devices) -> None:  # noqa: ANN001
        folder = devices.folder((TOKYO,))
        assert folder is not None
        folder.rag_cases = cases_of([CASE])

    world.edit_devices(widen)  # 手で書き換えた（画面で確かめていない）
    row = rig.api.folder_settings(TOKYO)["rag_cases"]
    assert row["own"] == [CASE] and row["effective"] == [] and row["pending"] is True  # 効いていない
    assert row["file_effective"] == [CASE]
    assert any(edit["setting"] == values.F_RAG_CASES for edit in rig.api.folder_settings(TOKYO)["manual_edits"])
