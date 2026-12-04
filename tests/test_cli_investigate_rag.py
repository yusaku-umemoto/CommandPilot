"""``flow run investigate`` の案件資料の自動の検索（REQ-75。ADR-0039。CLI 側）。

決定者の答え（2026-11-27・11-28）：CLI から送る案件資料は常に伏せる（PartsPilot が秘密の印を付けたセルも必ず伏せる）。原文を選ぶ口は無い。
検索してよい案件は、機器のフォルダに結んだ案件だけ。人が検索語を打つ・箇所を選ぶ指定（``--project-*``）はもう無い。
``--no-rag`` で止められる。ログだけの調査（``logs investigate``）は検索しない（機器のフォルダが無い）。
偽の PartsPilot の CLI・偽の LLM・偽の機器だけを使う。値はすべて架空。
"""

from __future__ import annotations

import io
import json
from dataclasses import replace
from pathlib import Path

import pytest

from commandpilot.cli.main import main
from commandpilot.settings.config import load_config, save_config
from commandpilot.settings.devices import model
from commandpilot.settings.devices.model import DeviceList, Folder
from commandpilot.settings.paths import ENV_DATA
from commandpilot.settings.rag_cases import LIST_MODE, RagCases
from tests.flows.helpers import ASK as LOG_ASK
from tests.flows.helpers import LOG_0930, LOG_1000, brain
from tests.flows.investigate_support import Brain, plan, sufficient
from tests.pilot_call.rag_support import CASE, CASE_B, default_scenario, make_cli, requests_of
from tests.protected_support import World
from tests.safety.gate.support import make_device
from tests.test_cli_flow_investigate import Rig, investigate, make_rig, rigs  # noqa: F401
from tests.test_cli_logs_investigate import SEND, write_profile

SECRETS = ("SECRET-PW-1234", "SECRET-KV-5678", "SECRET-KV-TAIL")
SEARCH_WHY = "設計書のコアスイッチの IP を確かめる"
REFERENCE_MARK = f"参考の資料（RAG）：{CASE}"  # 区切りの名前（指示文にも「参考の資料（RAG）：…」と書くので、案件の名前まで見る）


def search_answer(*texts: str) -> dict:
    return {
        "purpose": "", "conditions": [], "kind": "investigate", "questions": [],
        "search": {"texts": list(texts), "why": SEARCH_WHY},
    }


def normal_intake() -> dict:
    return {
        "purpose": "設計書と実機の IP が合っているか調べる", "conditions": ["設計書の IP と実機の IP が比べられている"],
        "kind": "investigate", "questions": [], "search": None,
    }


def intake_that_searches_first(prompt: str) -> dict:
    """参考の資料の区切りがまだ無ければ検索し、届いたら目的を返す（偽の LLM の依頼の整理）。"""
    if REFERENCE_MARK in prompt or '"search"' not in prompt:  # 資料が届いた・検索の欄が無い型のときは、目的を返す
        return normal_intake()
    return search_answer("コアスイッチ")


def bind_cases(tmp_path: Path, rig: Rig, cases: tuple[str, ...] | None, *, cli: Path | None = None) -> None:
    """機器 core1 のフォルダ（本番）に案件を結び、画面で保存した値にする。cli があれば、設定の PartsPilot の CLI の場所にする。"""
    world = World(tmp_path)
    world.settings_dir = rig.root
    world.config_file = rig.root / "config.toml"
    world.devices_file = rig.root / "devices.json"
    world.audit_file = rig.root / "data" / "audit" / "audit.jsonl"
    from commandpilot.safety.protected.guard import ProtectedPaths  # noqa: PLC0415

    world.paths = ProtectedPaths(world.config_file, world.devices_file, world.audit_file)
    permission = model.LlmPermission(model.LIST_MODE, ("default",))
    rag = RagCases(LIST_MODE, cases) if cases else RagCases("none")
    core = Folder("コア")
    prod = Folder("本番", children=[core], llm_profiles=permission, rag_cases=rag)
    devices = DeviceList(roots=[prod], devices=[make_device("core1", ("本番", "コア"), host="192.0.2.11", hostname="core-sw01.example.local")])
    world.write_devices(devices)
    world.confirm_everything()
    if cli is not None:
        config = load_config(world.config_file)
        save_config(replace(config, comfort=replace(config.comfort, voice_partspilot_cli=str(cli))), world.config_file)


@pytest.fixture
def world(rigs, tmp_path):  # noqa: F811
    """案件 A を結んだ機器と、偽の PartsPilot の CLI。依頼の整理は、最初に検索を頼む。"""
    rig = rigs(
        tmp_path, scripts={"id": {"output": "uid=1000\r\n"}},
        brain=Brain(plans=[plan("id"), sufficient(1)], respond={"intake": intake_that_searches_first}),
    )
    cli = make_cli(tmp_path / "cli", default_scenario())
    bind_cases(tmp_path, rig, (CASE,), cli=cli)
    return type("W", (), {"rig": rig, "cli": cli, "tmp": tmp_path})


def all_prompts(rig: Rig) -> str:
    return "\n".join(rig.client.prompts)


# ---------------------------------------------------------------- 検索して、伏せた資料が届く


def test_the_flow_searches_the_bound_case_and_only_masked_hits_reach_the_llm(world):
    code, out, err = world.rig.run(investigate("--json"))
    assert code == 0, err
    requests = requests_of(world.cli)
    queried = [r for r in requests if r.get("operation") == "rag-query"]
    assert len(queried) == 1 and queried[0]["params"]["case"] == CASE and queried[0]["params"]["text"] == ["コアスイッチ"]
    sent = all_prompts(world.rig)
    assert REFERENCE_MARK in sent and f"{CASE}／" in sent
    assert "<td>sw1</td>" in sent and "PLAIN-BODY-0001" in sent  # 資料の中身は届く
    for secret in SECRETS:
        assert secret not in sent  # CLI は常に伏せる：印のセル・「［秘密の可能性］」の続きの行も
    assert "［伏せた：秘密の印］" in sent
    assert "資料を検索しました：" in err and SEARCH_WHY in err and CASE in err
    for secret in SECRETS:
        assert secret not in err + out


def test_the_audit_log_and_the_task_record_have_no_body_and_the_entrance_is_cli(world):
    code, _out, err = world.rig.run(investigate())
    assert code == 0, err
    audit_file = world.rig.root / "data" / "audit" / "audit.jsonl"
    rows = [json.loads(line) for line in audit_file.read_text("utf-8").splitlines()]
    found = [row for row in rows if row["kind"] == "rag_documents_found"]
    assert found and all(row["actor"]["entrance"] == "cli" for row in found)
    searched = [row for row in world.rig.task_rows() if row["type"] == "rag_searched"]
    assert searched
    text = audit_file.read_text("utf-8") + json.dumps(world.rig.task_rows(), ensure_ascii=False)
    assert "PLAIN-BODY-0001" not in text and "<td>sw1</td>" not in text
    for secret in SECRETS:
        assert secret not in text


def test_a_case_that_is_not_bound_is_never_searched_even_if_the_part_asks_for_it(world, tmp_path):
    # 部品が「案件B」と書いても使わない（検索の型に案件の欄は無い）。結んだのは案件 A だけ
    def intake(prompt: str) -> dict:
        answer = intake_that_searches_first(prompt)
        if answer["search"] is not None:
            answer["search"]["case"] = CASE_B
        return answer

    world.rig.brain.respond["intake"] = intake
    code, _out, err = world.rig.run(investigate())
    assert code == 0, err
    cases = {r["params"].get("case") for r in requests_of(world.cli) if r.get("operation") == "rag-query"}
    assert cases == {CASE}


# ---------------------------------------------------------------- 止める・使わない


def test_no_rag_stops_the_search_and_the_part_has_no_search_field(world):
    code, _out, err = world.rig.run(investigate("--no-rag"))
    assert code == 0, err
    assert [r for r in requests_of(world.cli) if r.get("operation") == "rag-query"] == []
    assert REFERENCE_MARK not in all_prompts(world.rig) and "資料を検索しました" not in err


def test_a_device_without_bound_cases_is_not_searched(rigs, tmp_path):  # noqa: F811
    rig = rigs(
        tmp_path, scripts={"id": {"output": "uid=1000\r\n"}},
        brain=Brain(plans=[plan("id"), sufficient(1)], respond={"intake": intake_that_searches_first}),
    )
    cli = make_cli(tmp_path / "cli", default_scenario())
    bind_cases(tmp_path, rig, None, cli=cli)
    code, _out, err = rig.run(investigate())
    assert code == 0, err
    assert requests_of(cli) == [] and REFERENCE_MARK not in all_prompts(rig)


def test_the_selection_options_of_req74_are_gone(rigs, tmp_path):  # noqa: F811
    rig = rigs(tmp_path)
    for option in ("--project-case", "--project-text", "--project-hit"):
        code, _out, err = rig.run(investigate(option, "x"))
        assert code == 2 and rig.opened_calls == [] and rig.brain.calls == []
        assert err.strip()  # 引数の誤りとして断る（何もつながず、何も送らない）


# ---------------------------------------------------------------- ログの調査は検索しない


def test_logs_investigate_does_not_search_and_has_no_project_options(tmp_path, llm_server):
    llm_server.respond_with(brain)
    root = tmp_path / "root"
    write_profile(root, llm_server)
    cli = make_cli(tmp_path / "cli", default_scenario())
    config_path = root / "config.toml"
    config = load_config(config_path)
    save_config(replace(config, comfort=replace(config.comfort, voice_partspilot_cli=str(cli))), config_path)
    out, err = io.StringIO(), io.StringIO()
    argv = ["logs", "investigate", str(LOG_1000), str(LOG_0930), "--ask", LOG_ASK, *SEND]
    code = main(argv, environ={ENV_DATA: str(root)}, stdout=out, stderr=err)
    assert code == 0, err.getvalue()
    assert requests_of(cli) == []
    assert REFERENCE_MARK not in "\n".join(request.body.decode("utf-8") for request in llm_server.requests)
    bad = main([*argv, "--project-case", CASE], environ={ENV_DATA: str(root)}, stdout=io.StringIO(), stderr=io.StringIO())
    assert bad == 2


def test_no_project_modules_remain():
    from importlib import util  # noqa: PLC0415

    assert util.find_spec("commandpilot.cli.project_hits") is None
    assert util.find_spec("commandpilot.cli.project_args") is None
