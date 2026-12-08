"""AI の欄の案件資料の検索と、依頼の欄へのドラッグ・貼り付けの添付（REQ-75。ADR-0039 決定3・4。gui/ai_pane.py・gui/bridge.py）。

偽の端末（機器）・偽の LLM・偽の PartsPilot の呼び出し口だけを使う（窓は開かない）。値はすべて架空。
- ``ai_options`` が、機器のフォルダに結んだ案件の名前を返す（PartsPilot は呼ばない）。チェックが「使わない」か、案件が無いときは、検索の設定を流れへ渡さない
- 画面の「中止」で、動いている検索の呼び出し口も止める
- ``ai_attach_file``：名前は最後の部分だけ・制御文字を除く・255文字まで。形式（20）・1ファイル 20 MiB・base64 は、中身を読み取りの部品へ渡す前に確かめる。パスは受けない
- 公開の口は 112（REQ-78 で機器一覧の取り込みの3つが増えた）。「資料を添付…」と案件資料の検索の7つの口は無い
"""

from __future__ import annotations

import base64
import inspect
import json
from dataclasses import dataclass
from pathlib import Path

import pytest

from commandpilot.flows import investigate as flow
from commandpilot.flows import progress as pg
from commandpilot.flows.rag_search import ENTRANCE_GUI, RagPlan
from commandpilot.gui import ai_view
from commandpilot.gui.ai_pane import AiPane, clean_file_name
from commandpilot.gui.bridge import PUBLIC_NAMES, Api
from commandpilot.pilot_call import rag as rag_mod
from commandpilot.settings.devices.store import load_devices, save_devices
from commandpilot.settings.rag_cases import cases_of
from tests.gui.helpers import confirm_file_values
from tests.gui.test_bridge_ai_attach import AttachWorld, attach, brain, doc  # noqa: F401
from tests.flows.investigate_support import Brain, plan, sufficient
from tests.pilot_attachments import builders as b

CASE_A = "架空案件A"
CASE_B = "架空案件B"
ASK = "web01 の設計書と IP が合っているか調べてください"


@dataclass
class FakeRagService:
    """偽の検索の呼び出し口。止める合図を数えるだけ（検索そのものは、流れの試験が偽の PartsPilot の CLI で見る）。"""

    cancelled: int = 0

    def cancel(self) -> None:
        self.cancelled += 1

    def supports_case_id(self) -> bool:
        raise rag_mod.RagError(rag_mod.CODE_NOT_FOUND)  # 流れの始めの確かめでは「PartsPilot の CLI が見つからない」になる（検索の口は見せない。作業は止まらない）

    def cases(self):  # noqa: ANN201
        raise rag_mod.RagError(rag_mod.CODE_NOT_FOUND)


def bind(w: AttachWorld, *names: str) -> None:
    """機器 core1 のフォルダに案件を結び、「画面で確かめた値」にする（手での書き換えは、確かめるまで効かないため）。"""
    root = w.ai.root
    devices_file = root / "devices.json"
    devices = load_devices(devices_file)
    device = devices.find_device("core1")
    assert device is not None
    folder = devices.folder(device.folder)
    assert folder is not None
    folder.rag_cases = cases_of(list(names))
    save_devices(devices_file, devices)
    confirm_file_values(root, devices_file=devices_file, config_file=root / "config.toml", audit_file=root / "data" / "audit" / "audit.jsonl")


@pytest.fixture
def spy(monkeypatch):
    """run_investigate に渡された rag（検索の設定）を集める。流れそのものは、本物を動かす（rag は渡さずに、ふだんの動きで終える）。"""
    seen: list[RagPlan | None] = []
    original = flow.run_investigate

    def wrapper(*args, **kwargs):  # noqa: ANN002, ANN003, ANN202
        seen.append(kwargs.get("rag"))
        kwargs.pop("rag", None)
        return original(*args, **kwargs)

    monkeypatch.setattr(flow, "run_investigate", wrapper)
    return seen


def start_and_finish(w: AttachWorld, gen: int, **more) -> dict:
    w.device_of(gen).script("ls /var/log", output="nginx\r\n")
    started = w.api.ai_start(gen, ASK, None, None, False, **more)
    assert started["ok"], started
    w.wait_event("ai_finished")
    return started


# ---- 口の形 ----


def test_the_doors_are_the_decided_ones_and_the_old_project_doors_are_gone():
    for name in ("ai_attach_file", "rag_cases", "rag_index"):
        assert name in PUBLIC_NAMES and callable(getattr(Api, name)), name
    for gone in ("ai_attach_add", "ai_project_cases", "ai_project_choose_cli", "ai_project_index", "ai_project_search", "ai_project_use", "ai_project_remove"):
        assert gone not in PUBLIC_NAMES and not hasattr(Api, gone), gone
    assert len(PUBLIC_NAMES) == 137 and len(set(PUBLIC_NAMES)) == 137
    assert "rag" in inspect.signature(Api.ai_start).parameters  # 「PartsPilot-RAG」のチェック
    assert list(inspect.signature(Api.rag_cases).parameters) == ["self"] and list(inspect.signature(Api.rag_index).parameters) == ["self", "case"]


# ---- 案件の名前とチェックの扱い ----


def test_options_return_the_names_of_the_cases_bound_to_the_device_folder_and_do_not_call_partspilot(attach):
    w = attach(brain=brain())
    gen = w.connect()
    assert w.api.ai_options(gen)["rag_cases"] == []  # 結んでいない
    bind(w, CASE_A, CASE_B)
    shown = w.api.ai_options(gen)
    assert shown["ok"] and shown["rag_cases"] == [CASE_A, CASE_B]  # 結んだ順


def test_a_bound_case_is_searched_through_a_plan_that_has_a_new_service_each_time(attach, spy):
    w = attach(brain=brain())
    service = FakeRagService()
    w.ai.hooks.rag = service
    gen = w.connect()
    bind(w, CASE_A, CASE_B)
    start_and_finish(w, gen)
    assert len(spy) == 1 and isinstance(spy[0], RagPlan)
    plan = spy[0]
    assert (plan.device, plan.cases, plan.entrance) == ("core1", (CASE_A, CASE_B), ENTRANCE_GUI)
    assert plan.service is service
    assert plan.is_local("default") is False  # 「機密情報を送付可能な LLM」の印は付けていないので、伏せる側


def test_without_the_hook_each_work_gets_its_own_service_made_from_the_setting(attach, spy):
    w = attach(brain=brain())
    gen = w.connect()
    bind(w, CASE_A)
    start_and_finish(w, gen)
    w.device_of(gen).script("ls /var/log", output="nginx\r\n")
    assert w.api.ai_start(gen, ASK)["ok"]
    w.wait_event("ai_finished", count=2)
    assert len(spy) == 2 and spy[0].service is not spy[1].service  # 作業1つに1つ


def test_an_unchecked_box_or_no_bound_case_gives_the_flow_no_plan(attach, spy):
    w = attach(brain=brain())
    w.ai.hooks.rag = FakeRagService()
    gen = w.connect()
    start_and_finish(w, gen)  # 案件を結んでいない：チェックが入っていても、検索しない
    assert spy == [None]
    bind(w, CASE_A)
    w.device_of(gen).script("ls /var/log", output="nginx\r\n")
    assert w.api.ai_start(gen, ASK, None, None, False, False)["ok"]  # チェックを外した（使わない）
    w.wait_event("ai_finished", count=2)
    assert spy == [None, None]
    w.device_of(gen).script("ls /var/log", output="nginx\r\n")
    assert w.api.ai_start(gen, ASK, None, None, False, True)["ok"]  # チェックが入っていて、案件がある
    w.wait_event("ai_finished", count=3)
    assert isinstance(spy[2], RagPlan)


def test_the_check_cannot_add_a_case_it_can_only_turn_the_search_off(attach, spy):
    w = attach(brain=brain())
    w.ai.hooks.rag = FakeRagService()
    gen = w.connect()
    bind(w, CASE_A)
    start_and_finish(w, gen, rag="not-a-bool")  # 偽以外は「使う」のまま。案件は設定のものだけ
    assert spy[0].cases == (CASE_A,)


def test_stopping_the_work_also_stops_the_running_search(attach):
    w = attach(brain=Brain(plans=[plan("systemctl restart nginx"), sufficient()]))
    service = FakeRagService()
    w.ai.hooks.rag = service
    gen = w.connect()
    bind(w, CASE_A)
    assert w.api.ai_start(gen, ASK)["ok"]
    w.wait_event("ai_ask")  # 承認待ちで動いている
    assert service.cancelled == 0
    assert w.api.ai_stop(gen)["ok"]
    assert service.cancelled >= 1  # 動いている検索の子プロセスも止める合図
    w.wait_event("ai_finished")


def test_a_rag_progress_item_becomes_one_line_in_the_progress_list():
    events: list[dict] = []
    pane = AiPane(1, events.append)
    pane._on_progress(pg.RagProgress(pg.RAG_SEARCHED, terms="設計書の IP", count=2, sources=(f"{CASE_A}／design.xlsx / Net / A1:C3", f"{CASE_A}／memo.md")))
    pane._on_progress(pg.RagProgress(pg.RAG_NOTE, text=f"{CASE_B}：索引が古い可能性があります（結果は使います）"))
    first, second = [e for e in events if e["type"] == "ai_progress"]
    assert first["kind"] == "rag" and first["section"] == "progress" and first["state"] == pg.RAG_SEARCHED
    assert first["text"] == f"資料を検索しました：設計書の IP（2 件・{CASE_A}／design.xlsx / Net / A1:C3・{CASE_A}／memo.md）"
    assert second["state"] == pg.RAG_NOTE and "索引が古い可能性" in second["text"]
    assert [item["text"] for item in pane._substitutions] == [first["text"], second["text"]]  # 手の一覧ではなく、知らせの欄へ


def test_a_rag_progress_text_has_unseen_characters_made_visible_and_is_cut():
    view = ai_view.progress_view(pg.RagProgress(pg.RAG_NOTE, text="案件\u202eA" + "あ" * 3000))
    assert "\u202e" not in view["text"] and "\\u202e" in view["text"]
    assert len(view["text"]) <= ai_view.MAX_RAG_CHARS + 1 + 6


# ---- ドラッグ・貼り付け：ai_attach_file ----


def b64(data: bytes | str) -> str:
    return base64.b64encode(data if isinstance(data, bytes) else data.encode("utf-8")).decode("ascii")


def test_a_dropped_file_is_added_from_its_name_and_content_and_a_summary_comes_back_with_no_path(attach):
    w = attach(brain=brain())
    gen = w.connect()
    result = w.api.ai_attach_file(gen, "設計.txt", b64(doc()))
    assert result["ok"] and [row["ok"] for row in result["results"]] == [True]
    assert [row["name"] for row in result["attachments"]] == ["設計.txt"]
    dumped = json.dumps(result, ensure_ascii=False)
    assert "UNIQUE-BODY-PHRASE-9921" not in dumped  # 本文は返さない
    image = w.api.ai_attach_file(gen, "図.png", b64(b.png()))
    assert image["attachments"][1]["kind"] == "image" and image["attachments"][1]["thumbnails"][0].startswith("data:image/")


def test_the_name_is_cut_to_its_last_part_and_unseen_characters_are_removed(attach):
    w = attach(brain=brain())
    gen = w.connect()
    for sent, expected in (
        ("../../etc/passwd.txt", "passwd.txt"), ("C:\\Users\\x\\設計.txt", "設計.txt"), ("a\u202eb\u0000c.txt", "abc.txt"), ("  spaced.txt  ", "spaced.txt"),
    ):
        result = w.api.ai_attach_file(gen, sent, b64(f"body of {expected}\n"))
        assert result["results"][0]["ok"] and result["results"][0]["name"] == expected, (sent, result)
    long_name = "x" * 300 + ".txt"
    cleaned = clean_file_name(long_name)
    assert len(cleaned) == 255 and cleaned.endswith(".txt")  # 拡張子を残して、前を切る


def test_a_file_that_is_not_one_of_the_twenty_formats_or_has_no_usable_name_is_refused_before_it_is_read(attach):
    w = attach()
    reads: list[str] = []
    original = w.ai.hooks.attachment_extractor
    w.ai.hooks.attachment_extractor = lambda *args: (reads.append("x"), original(*args))[1]
    gen = w.connect()
    for name in ("a.exe", "noextension", ".txt", "", "/", None, 5):
        result = w.api.ai_attach_file(gen, name, b64("x"))
        assert result["ok"] and result["results"][0]["ok"] is False and result["results"][0]["text"], name
        assert result["attachments"] == []
    for data in (None, 5, ["x"]):
        assert w.api.ai_attach_file(gen, "a.txt", data)["results"][0]["ok"] is False
    assert reads == []  # 読み取りの部品へは渡していない


def test_a_bad_base64_or_a_content_over_twenty_mib_is_refused_before_it_is_decoded_or_read(attach, monkeypatch):
    w = attach()
    reads: list[str] = []
    original = w.ai.hooks.attachment_extractor
    w.ai.hooks.attachment_extractor = lambda *args: (reads.append("x"), original(*args))[1]
    gen = w.connect()
    bad = w.api.ai_attach_file(gen, "a.txt", "***not base64***")
    assert bad["results"][0]["ok"] is False and bad["results"][0]["text"]
    decoded: list[int] = []
    real = base64.b64decode
    monkeypatch.setattr("commandpilot.gui.ai_pane.base64.b64decode", lambda *args, **kwargs: (decoded.append(1), real(*args, **kwargs))[1])
    too_long = "A" * (((20 * 1024 * 1024 + 2) // 3) * 4 + 8)  # 20 MiB を超える長さの文字
    refused = w.api.ai_attach_file(gen, "big.txt", too_long)
    assert refused["results"][0]["ok"] is False and "大きすぎ" in refused["results"][0]["text"] or refused["results"][0]["text"]
    assert decoded == [] and reads == []  # 復号の前に、文字の長さで断った
    just_over = b64(b"x" * (20 * 1024 * 1024 + 1))  # 長さの確かめは通るが、中身が上限を超える
    again = w.api.ai_attach_file(gen, "big2.txt", just_over)
    assert again["results"][0]["ok"] is False and reads == []


def test_a_file_cannot_be_added_to_a_closed_tab_or_while_the_ai_is_running_and_the_count_is_limited(attach):
    w = attach(brain=brain())
    assert w.api.ai_attach_file(99, "a.txt", b64("x"))["code"] == "no_tab"
    gen = w.connect()
    for n in range(10):
        assert w.api.ai_attach_file(gen, f"f{n}.txt", b64(f"body {n}\n"))["results"][0]["ok"] is True
    eleventh = w.api.ai_attach_file(gen, "f10.txt", b64("body 10\n"))
    assert eleventh["results"][0]["ok"] is False and len(eleventh["attachments"]) == 10  # 10 個まで
    assert w.api.ai_attach_file(gen, "f0.txt", b64("body 0\n"))["results"][0]["code"] in ("duplicate", "too_many_files")


def test_a_dropped_file_shows_up_in_the_confirmation_before_sending(attach):
    w = attach(brain=brain())
    gen = w.connect()
    w.api.ai_attach_file(gen, "設計.txt", b64(doc()))
    shown = w.preview(gen, ASK)
    assert shown["ok"] and [row["name"] for row in shown["attachments"]] == ["設計.txt"]  # 送る前の確認に出る
    assert shown["token"]
    started = w.api.ai_start(gen, ASK, None, None)  # 札なしでは始められない
    assert started["ok"] is False and started["code"] == "confirm_required"


def test_the_screen_never_gets_a_path_back(attach, tmp_path: Path):
    w = attach(brain=brain())
    gen = w.connect()
    result = w.api.ai_attach_file(gen, str(tmp_path / "docs" / "設計.txt"), b64(doc()))
    assert str(tmp_path) not in json.dumps(result, ensure_ascii=False)
    assert result["attachments"][0]["name"] == "設計.txt"
