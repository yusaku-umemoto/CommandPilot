"""部品ごと・役割ごとの LLM のプロファイルの決め方（flows/role_profiles.py と調査の流れ。REQ-57 B-2）。偽の機器・偽の LLM（呼ばれた先を記録する）。

見る：決め方の順（部品 → 役割 → 主）／代わりに呼ぶ3つの場合（無い・フォルダで許可されていない・キーが無い）／許可の無い先へ1回も送らない／
作業記録に決めたもの・呼んだもの・理由と、役割・接続先が残る／進み具合の知らせは作業ごとに同じ理由で1回／知らない部品の名前を使わず警告／
料金は呼んだプロファイルの単価／機器に結び付かない流れは主だけ／CLI の ``flow run investigate --device`` も同じ決め方／状態の帯に複数の送り先。
値はすべて架空。本物の機器・LLM・外のネットワークには触れない。
"""

from __future__ import annotations

import json
import time
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from commandpilot.flows import progress as pg
from commandpilot.flows import role_profiles as rp
from commandpilot.flows.folder_permission import ProtectedFolderPermission
from commandpilot.llm.clients import Reply, ReplyShape
from commandpilot.llm.gateway import Gateway
from commandpilot.llm.gateway.fake import FakeClient
from commandpilot.parts.spec import PRODUCT_PARTS_DIR
from commandpilot.settings.config import ApprovalStage, LlmRoles
from commandpilot.settings.devices import model
from commandpilot.settings.devices.model import DeviceList, Folder
from commandpilot.settings.llm_usage import Limits, LlmUsageSettings, Price, ProfileLimit
from tests.flows.investigate_support import Brain, FlowWorld, make_flow_world, part_of, plan, sufficient
from tests.safety.gate.support import make_device, make_world

MAIN = "default"
FAST_ID = "1" * 32
STRONG_ID = "2" * 32
GONE_ID = "f" * 32
KEY = "TEST-KEY-ROLE-0123456789"
FAST_PARTS = {"intake", "read_output", "read_judge"}
STRONG_PARTS = {"next_step", "report"}
SCRIPTS = {"hostname": {"output": "web01\r\n"}, "uname -a": {"output": "Linux web01 6.1.0 x86_64\r\n"}, "lsns": {"output": "NS TYPE\r\n"}, "df -h": {"output": "Filesystem Size\r\n"}}


class Vault:
    def __init__(self, store: dict | None = None) -> None:
        self.store = dict(store or {})

    def get_password(self, service, username):
        return self.store.get((service, username))


class TaggedClient(FakeClient):
    """どのプロファイルの接続か・どの部品が呼んだかを残す偽の接続。トークンの数を返せる。"""

    def __init__(self, profile_id: str, brain: Brain, tokens: tuple[int, int] | None = None) -> None:
        super().__init__(brain)
        self.profile_id = profile_id
        self.parts: list[str] = []
        self.tokens = tokens

    def ask_typed(self, prompt: str, shape: ReplyShape | None = None) -> Reply:
        self.parts.append(part_of(prompt))
        self.prompts.append(prompt)
        text = self._respond(prompt)
        if self.tokens is None:
            return Reply(text, None, None, "stop", None)
        return Reply(text, self.tokens[0], self.tokens[1], "stop", None)


def cli_item(profile_id: str, name: str, path: str = "/nonexistent/lab-cli") -> dict:
    return {"id": profile_id, "name": name, "api_format": "claude-code-cli", "model": "", "base_url": None, "cli_path": path}


def api_item(profile_id: str, name: str, model_name: str, base_url: str | None = None) -> dict:
    return {"id": profile_id, "name": name, "api_format": "chat-completions", "model": model_name, "base_url": base_url}


class RoleWorld:
    def __init__(self, world: FlowWorld, clients: dict[str, TaggedClient], gateway: Gateway) -> None:
        self.world = world
        self.clients = clients
        self.gateway = gateway

    def run(self):
        return self.world.run()

    def called(self, profile_id: str) -> list[str]:
        client = self.clients.get(profile_id)
        return [] if client is None else list(client.parts)

    def events(self, kind: str) -> list[dict]:
        return self.world.of(kind)

    def notices(self) -> list[pg.SubstitutionProgress]:
        return self.world.progress.of(pg.SubstitutionProgress)


def role_world(
    tmp_path: Path,
    *,
    roles: LlmRoles = LlmRoles(),
    items: tuple[dict, ...] | None = None,
    allowed: tuple[str, ...] = (MAIN, FAST_ID, STRONG_ID),
    vault: Vault | None = None,
    tokens: dict[str, tuple[int, int]] | None = None,
    prices: dict[str, Price] | None = None,
    profile_limits: dict[str, ProfileLimit] | None = None,
) -> RoleWorld:
    """主（default・CLI）と、役割に使う2つ（既定は CLI の形式で、キーも単価も要らない）。``allowed`` はフォルダが許しているプロファイル。"""
    brain = Brain(plans=[plan("df -h"), plan("lsns"), sufficient()], judge={"lsns": "read"})  # lsns は一覧に無いので判定役（read_judge）も呼ばれる。出力の読み取りは2回
    world = make_flow_world(tmp_path, brain=brain, scripts=SCRIPTS)
    items = items if items is not None else (cli_item(FAST_ID, "速いほう"), cli_item(STRONG_ID, "考えるほう"))
    main = cli_item(MAIN, "主のプロファイル")
    profiles_file = world.root / "llm-profiles.json"
    profiles_file.write_text(json.dumps({"schema_version": 1, "active": MAIN, "profiles": [main, *items]}, ensure_ascii=False), encoding="utf-8")
    protected, _base = make_world(stage=ApprovalStage.SEMI_AUTO, devices=devices_allowing(allowed))
    clients: dict[str, TaggedClient] = {}

    def factory(profile, wire, custom, api_key, environ):  # noqa: ANN001
        return clients.setdefault(profile.id, TaggedClient(profile.id, world.brain, (tokens or {}).get(profile.id)))

    limit = 1_000_000
    gateway = Gateway(
        profiles_file=profiles_file, data_dir=world.root / "data",
        settings=LlmUsageSettings(Limits(per_minute=limit, per_hour=limit, per_day=limit, per_task=limit, monthly_yen=limit), prices or {}, profiles=profile_limits or {}),
        clock=time.time, environ={}, key_loader=(lambda: vault) if vault is not None else None, client_factory=factory,
        folder_permission=ProtectedFolderPermission(protected),
    )
    world.gateway, world.protected, world.config = gateway, protected, replace(world.config, llm=roles)
    return RoleWorld(world, clients, gateway)


def devices_allowing(ids: tuple[str, ...]) -> DeviceList:
    core = Folder("コア")
    prod = Folder("本番", children=[core], llm_profiles=model.LlmPermission(model.LIST_MODE, ids))
    return DeviceList(roots=[prod], devices=[make_device("core1", ("本番", "コア"), host="192.0.2.11", hostname="core-sw01.example.local", platform="linux")])


def all_called(rig: RoleWorld) -> set[str]:
    return {part for client in rig.clients.values() for part in client.parts}


# --- 決め方の順 ---


def test_without_any_role_setting_every_part_is_called_with_the_main_profile(tmp_path: Path):
    rig = role_world(tmp_path)
    assert rig.run().ok
    assert set(rig.clients) == {MAIN} and all_called(rig) == FAST_PARTS | STRONG_PARTS
    assert rig.events("profile_substituted") == [] and rig.notices() == []


def test_a_role_setting_sends_the_fast_parts_and_the_strong_parts_to_their_own_profiles(tmp_path: Path):
    rig = role_world(tmp_path, roles=LlmRoles(fast_profile=FAST_ID, strong_profile=STRONG_ID))
    assert rig.run().ok
    assert set(rig.called(FAST_ID)) == FAST_PARTS and set(rig.called(STRONG_ID)) == STRONG_PARTS
    assert rig.called(MAIN) == []  # 役割の設定があれば、主は呼ばれない
    assert rig.events("profile_substituted") == []


def test_a_part_setting_beats_the_role_setting_and_the_role_beats_the_main(tmp_path: Path):
    roles = LlmRoles(fast_profile=FAST_ID, strong_profile="", part_profiles=(("read_judge", STRONG_ID), ("report", FAST_ID)))
    rig = role_world(tmp_path, roles=roles)
    assert rig.run().ok
    assert set(rig.called(FAST_ID)) == {"intake", "read_output", "report"}  # 部品ごと（report）と役割（fast）
    assert set(rig.called(STRONG_ID)) == {"read_judge"}  # 部品ごと：fast の部品でも、部品の設定が先
    assert set(rig.called(MAIN)) == {"next_step"}  # strong は未設定＝主


def test_the_role_of_a_part_comes_from_its_part_toml_not_from_a_list_in_the_code():
    infos = {info.name: info for info in rp.product_parts()}
    assert {name for name, info in infos.items() if info.role == "fast"} >= FAST_PARTS
    assert {name for name, info in infos.items() if info.role == "strong"} >= STRONG_PARTS
    assert [info.name for info in rp.device_parts()] == ["intake", "read_output", "read_judge", "next_step", "report"]  # ログ名の規則は出さない
    assert set(rp.product_part_names()) == {path.name for path in PRODUCT_PARTS_DIR.iterdir() if (path / "part.toml").is_file()}


def test_part_labels_are_japanese_and_unknown_parts_show_their_folder_name():
    assert rp.part_label("intake") == "依頼の整理" and rp.part_label("read_output") == "出力の解析"
    assert rp.part_label("read_judge") == "参照系判定" and rp.part_label("next_step") == "次のコマンドの選定"
    assert rp.part_label("report") == "レポート作成" and rp.part_label("log_name_rule") == "ログファイル名の作成"
    assert rp.part_label("some_new_part") == "some_new_part"


# --- 代わりに呼ぶ ---


def test_a_missing_profile_is_replaced_by_the_main_and_the_substitution_is_recorded_and_told_once(tmp_path: Path):
    rig = role_world(tmp_path, roles=LlmRoles(fast_profile=GONE_ID), allowed=(MAIN, FAST_ID, STRONG_ID, GONE_ID))  # フォルダは許しているが、llm-profiles.json に無い
    assert rig.run().ok
    assert rig.called(GONE_ID) == [] and set(rig.called(MAIN)) == FAST_PARTS | STRONG_PARTS
    events = rig.events("profile_substituted")
    assert events and {e["part"] for e in events} == FAST_PARTS and {e["reason"] for e in events} == {"profile_not_found"}
    first = next(e for e in events if e["part"] == "read_output")
    assert first["role"] == "fast" and first["source"] == "role"
    assert first["decided_profile"]["id"] == GONE_ID and first["called_profile"] == {"id": MAIN, "name": "主のプロファイル"}
    # 作業記録は呼ぶたびに書き、進み具合の知らせは、同じ部品・同じ理由で1回
    per_part = {part: [e for e in events if e["part"] == part] for part in FAST_PARTS}
    assert any(len(rows) >= 2 for rows in per_part.values())  # 何回も呼ばれた部品がある
    assert sorted(item.part for item in rig.notices()) == sorted(FAST_PARTS)
    assert len(events) > len(rig.notices())


def test_a_profile_the_folder_does_not_allow_is_never_sent_to_and_the_main_is_used(tmp_path: Path):
    rig = role_world(tmp_path, roles=LlmRoles(fast_profile=FAST_ID, strong_profile=STRONG_ID), allowed=(MAIN, STRONG_ID))
    assert rig.run().ok
    assert rig.called(FAST_ID) == [] and FAST_ID not in rig.clients  # 許可の無い先には、接続を作ることも、送ることもしない
    assert set(rig.called(MAIN)) == FAST_PARTS and set(rig.called(STRONG_ID)) == STRONG_PARTS
    reasons = {e["reason"] for e in rig.events("profile_substituted")}
    assert reasons == {"folder_not_allowed"}
    for notice in rig.notices():
        assert notice.text == f"fast（{rp.part_label(notice.part)}）は「速いほう」の許可がないので、「主のプロファイル」で代わりに使用しました"


def test_the_send_side_check_still_runs_for_every_call_so_a_later_permission_change_is_honoured(tmp_path: Path):
    rig = role_world(tmp_path, roles=LlmRoles(fast_profile=FAST_ID))
    permission_checks: list[tuple[str, str]] = []
    real = rig.gateway._folder_permission.allows

    def spy(device: str, profile_id: str) -> bool:
        permission_checks.append((device, profile_id))
        return real(device, profile_id)

    rig.gateway._folder_permission.allows = spy  # type: ignore[method-assign]
    assert rig.run().ok
    sent_to_fast = len(rig.called(FAST_ID))
    assert sent_to_fast > 0
    # 決めるとき（送る前の確かめ）と、関所が送る直前に、毎回確かめる：呼んだ回数の2倍
    assert permission_checks.count(("core1", FAST_ID)) >= sent_to_fast * 2


def test_a_profile_without_a_key_is_replaced_by_the_main(tmp_path: Path):
    items = (api_item(FAST_ID, "鍵なしの API", "model-a"), cli_item(STRONG_ID, "考えるほう"))
    price = {"model-a": Price(1000.0, 2000.0)}
    rig = role_world(tmp_path, roles=LlmRoles(fast_profile=FAST_ID), items=items, vault=Vault(), prices=price)
    assert rig.run().ok
    assert rig.called(FAST_ID) == [] and set(rig.called(MAIN)) == FAST_PARTS | STRONG_PARTS
    assert {e["reason"] for e in rig.events("profile_substituted")} == {"key_missing"}
    assert all("キーが使用できない" in item.text for item in rig.notices())


def test_a_profile_that_cannot_be_checked_for_sending_is_replaced_too(tmp_path: Path):
    items = (api_item(FAST_ID, "モデル未設定", ""), cli_item(STRONG_ID, "考えるほう"))
    rig = role_world(tmp_path, roles=LlmRoles(fast_profile=FAST_ID), items=items)
    assert rig.run().ok
    assert rig.called(FAST_ID) == [] and {e["reason"] for e in rig.events("profile_substituted")} == {"model_missing"}
    items = (api_item(FAST_ID, "単価なし", "no-price-model"), cli_item(STRONG_ID, "考えるほう"))
    # REQ-62：費用で縛るのに単価が分からないときだけ、送れない（縛り方を書かなければ、費用の次のトークンで送れる）
    rig = role_world(
        tmp_path / "again", roles=LlmRoles(fast_profile=FAST_ID), items=items,
        vault=Vault({(f"CommandPilot/LLM/{FAST_ID}/APIKey", "api_key"): KEY}), profile_limits={FAST_ID: ProfileLimit(limit_kind="yen")},
    )
    assert rig.run().ok and {e["reason"] for e in rig.events("profile_substituted")} == {"price_missing"}


def test_the_part_called_record_has_the_role_the_profile_the_model_and_the_destination(tmp_path: Path):
    items = (cli_item(FAST_ID, "速いほう", "/opt/lab/fast-cli"), cli_item(STRONG_ID, "考えるほう", "/opt/lab/strong-cli"))
    rig = role_world(tmp_path, roles=LlmRoles(fast_profile=FAST_ID, strong_profile=STRONG_ID), items=items)
    assert rig.run().ok
    rows = rig.events("part_called")
    by_part = {row["part"]["name"]: row for row in rows}
    assert by_part["read_output"]["role"] == "fast" and by_part["read_output"]["profile"] == {"id": FAST_ID, "name": "速いほう"}
    assert by_part["read_output"]["endpoint"] == "/opt/lab/fast-cli" and by_part["read_output"]["model"] == "fake-llm"
    assert by_part["next_step"]["role"] == "strong" and by_part["next_step"]["profile"] == {"id": STRONG_ID, "name": "考えるほう"}
    assert by_part["next_step"]["endpoint"] == "/opt/lab/strong-cli"


def test_the_destination_of_an_api_profile_is_its_base_url_or_the_format_default_and_never_the_key(tmp_path: Path):
    key_for = lambda profile_id: (f"CommandPilot/LLM/{profile_id}/APIKey", "api_key")  # noqa: E731
    items = (api_item(FAST_ID, "社内の GW", "model-a", "http://127.0.0.1:8000/v1"), api_item(STRONG_ID, "既定の接続先", "model-b"))
    vault = Vault({key_for(FAST_ID): KEY, key_for(STRONG_ID): KEY + "-2"})
    prices = {"model-a": Price(1.0, 1.0), "model-b": Price(1.0, 1.0)}
    rig = role_world(tmp_path, roles=LlmRoles(fast_profile=FAST_ID, strong_profile=STRONG_ID), items=items, vault=vault, prices=prices)
    assert rig.run().ok
    endpoints = {row["profile"]["id"]: row["endpoint"] for row in rig.events("part_called")}
    assert endpoints == {FAST_ID: "http://127.0.0.1:8000/v1", STRONG_ID: "https://api.openai.com/v1"}
    assert KEY not in json.dumps(rig.world.records(), ensure_ascii=False)


def test_the_part_called_record_of_the_main_only_run_has_the_role_too(tmp_path: Path):
    rig = role_world(tmp_path)
    assert rig.run().ok
    assert {row["role"] for row in rig.events("part_called")} == {"fast", "strong"}


def test_the_state_band_lists_every_destination_when_one_differs_from_the_main(tmp_path: Path):
    items = (cli_item(FAST_ID, "速いほう", "/opt/lab/fast-cli"), cli_item(STRONG_ID, "考えるほう", "/opt/lab/strong-cli"))
    rig = role_world(tmp_path, roles=LlmRoles(fast_profile=FAST_ID, strong_profile=STRONG_ID), items=items)
    assert rig.run().ok
    states = rig.world.progress.of(pg.StateProgress)
    assert states and all(state.llm_targets for state in states)
    last = states[-1]
    assert [(t.label, t.name, t.destination, t.substituted) for t in last.llm_targets] == [
        ("strong", "考えるほう", "/opt/lab/strong-cli", False), ("fast", "速いほう", "/opt/lab/fast-cli", False)]
    assert rp.targets_text(last.llm_targets) == "strong 考えるほう（/opt/lab/strong-cli）／fast 速いほう（/opt/lab/fast-cli）"


def test_the_state_band_carries_the_kind_and_the_month_usage_of_the_main_profile(tmp_path: Path):
    """REQ-62：状態の知らせに、主のプロファイルの縛り方と今月の使用量が入る（調査の流れが関所の口から取る）。"""
    limits = {MAIN: ProfileLimit(limit_kind="calls", monthly_calls=500)}
    rig = role_world(tmp_path, profile_limits=limits)
    assert rig.run().ok
    last = rig.world.progress.of(pg.StateProgress)[-1]
    assert last.usage is not None and (last.usage.kind, last.usage.limit_value) == ("calls", 500)
    assert last.usage.calls > 0 and last.usage.tokens_known is False  # 主は CLI の形式：トークン数は返らないとみなす
    assert rig.gateway.usage_summary(MAIN).calls >= last.usage.calls  # 最後の知らせの後に呼んだ分だけ、今のほうが多いことがある


def test_a_state_band_without_the_usage_still_works_when_the_gateway_cannot_say(tmp_path: Path):
    rig = role_world(tmp_path)

    def broken(profile_id: str):  # noqa: ANN202
        raise RuntimeError("使用量が取れない")

    rig.gateway.usage_summary = broken  # type: ignore[method-assign]
    assert rig.run().ok  # 知らせが取れなくても、調査は止めない
    assert all(state.usage is None for state in rig.world.progress.of(pg.StateProgress))


def test_the_result_and_the_fallback_state_name_stay_the_main_profile_even_when_the_roles_call_others(tmp_path: Path):
    """結果（--json の profile）と状態の帯の予備の表示は、役割の設定があっても主のプロファイル。実際に呼んだ先は作業記録の part_called に残る。"""
    rig = role_world(tmp_path, roles=LlmRoles(fast_profile=FAST_ID, strong_profile=STRONG_ID))
    outcome = rig.run()
    assert outcome.ok and rig.called(MAIN) == []  # 主は1回も呼ばれていない（全部の部品が役割の先）
    assert outcome.profile is not None and (outcome.profile.id, outcome.profile.name) == (MAIN, "主のプロファイル")
    assert {state.llm_profile for state in rig.world.progress.of(pg.StateProgress)} <= {"主のプロファイル", MAIN}
    assert {row["profile"]["id"] for row in rig.events("part_called")} == {FAST_ID, STRONG_ID}
    plain = role_world(tmp_path / "plain")
    assert plain.run().profile.id == MAIN


def test_the_state_band_marks_a_destination_that_is_replaced(tmp_path: Path):
    rig = role_world(tmp_path, roles=LlmRoles(fast_profile=FAST_ID, strong_profile=STRONG_ID), allowed=(MAIN, STRONG_ID))
    assert rig.run().ok
    last = rig.world.progress.of(pg.StateProgress)[-1]
    by_label = {t.label: t for t in last.llm_targets}
    assert by_label["fast"].substituted and by_label["fast"].name == "主のプロファイル" and "（代わり）" in by_label["fast"].text()
    assert not by_label["strong"].substituted and by_label["strong"].name == "考えるほう"


def test_the_state_band_has_no_target_list_when_everything_uses_the_main(tmp_path: Path):
    rig = role_world(tmp_path)
    assert rig.run().ok
    assert all(state.llm_targets == () for state in rig.world.progress.of(pg.StateProgress))
    rig = role_world(tmp_path / "same", roles=LlmRoles(fast_profile=MAIN, strong_profile=MAIN))
    assert rig.run().ok and all(state.llm_targets == () for state in rig.world.progress.of(pg.StateProgress))


# --- 知らない部品の名前 ---


def test_an_unknown_part_name_is_not_used_and_a_warning_is_made_without_the_profile_value():
    config = LlmRoles(FAST_ID, "", (("no_such_part", STRONG_ID), ("log_name_rule", STRONG_ID), ("report", STRONG_ID)))
    settings = rp.known_roles(config)
    assert settings.parts == (("report", STRONG_ID),) and settings.fast == FAST_ID
    text = "\n".join(settings.warnings)
    assert "no_such_part" in text and "log_name_rule" in text and STRONG_ID not in text
    assert settings.configured and not rp.known_roles(LlmRoles()).configured


def test_unknown_parts_in_the_config_do_not_change_how_the_flow_runs(tmp_path: Path):
    rig = role_world(tmp_path, roles=LlmRoles(part_profiles=(("no_such_part", FAST_ID),)))
    assert rig.run().ok and set(rig.clients) == {MAIN}


# --- 料金 ---


def test_the_cost_is_counted_with_the_price_of_the_profile_that_was_called(tmp_path: Path):
    key_for = lambda profile_id: (f"CommandPilot/LLM/{profile_id}/APIKey", "api_key")  # noqa: E731
    items = (api_item(FAST_ID, "安いほう", "model-cheap"), api_item(STRONG_ID, "高いほう", "model-dear"))
    prices = {"model-cheap": Price(1000.0, 2000.0), "model-dear": Price(30000.0, 40000.0)}
    tokens = {FAST_ID: (1000, 500), STRONG_ID: (2000, 1000)}
    rig = role_world(
        tmp_path, roles=LlmRoles(fast_profile=FAST_ID, strong_profile=STRONG_ID), items=items, prices=prices, tokens=tokens,
        vault=Vault({key_for(FAST_ID): KEY, key_for(STRONG_ID): KEY + "-2"}),
    )
    assert rig.run().ok
    called = {row["call_index"]: row["profile"]["id"] for row in rig.events("part_called")}
    answered = {row["call_index"]: row for row in rig.events("part_answered")}
    expected = {FAST_ID: prices["model-cheap"].cost_yen(1000, 500), STRONG_ID: prices["model-dear"].cost_yen(2000, 1000)}
    assert set(called.values()) == {FAST_ID, STRONG_ID}
    for index, profile_id in called.items():
        assert answered[index]["cost_yen"] == pytest.approx(expected[profile_id])
    total = sum(row["cost_yen"] for row in answered.values())
    assert total == pytest.approx(sum(expected[pid] for pid in called.values()))
    assert rig.gateway.month_totals().cost_yen == pytest.approx(total)  # 月の合計も、呼んだプロファイルの単価で数える


def test_a_replaced_call_is_counted_with_the_main_profiles_price_not_the_decided_ones(tmp_path: Path):
    items = (api_item(FAST_ID, "高いほう", "model-dear"), cli_item(STRONG_ID, "考えるほう"))
    rig = role_world(
        tmp_path, roles=LlmRoles(fast_profile=FAST_ID), items=items, prices={"model-dear": Price(30000.0, 40000.0)},
        allowed=(MAIN, STRONG_ID), tokens={MAIN: (1000, 500)},
    )
    assert rig.run().ok
    assert all(row["cost_yen"] is None for row in rig.events("part_answered"))  # 主は CLI（料金を数えない）。高いほうの単価は使わない
    assert rig.gateway.month_totals().cost_yen == 0


# --- 機器に結び付かない流れは主だけ ---


def test_the_flows_without_a_device_never_use_the_role_setting(tmp_path: Path):
    """``logs investigate``（--device なし）・ログ名の規則：役割の設定を当てず、明示して選んだ主のプロファイルだけ。"""
    import inspect

    from commandpilot.flows import log_name_suggest, logs_investigate, part_tryout

    for module in (log_name_suggest, logs_investigate, part_tryout):
        source = inspect.getsource(module)
        assert "role_profiles" not in source and "RoleRouter" not in source and "config.llm" not in source, module.__name__
    # ログ名の規則：config.toml に役割の設定があっても、呼ばれるのは明示して選んだ（active の）プロファイルだけ
    from commandpilot.settings.config import save_llm_roles
    from commandpilot.settings.paths import Locations

    root = tmp_path / "settings"
    root.mkdir()
    (root / "llm-profiles.json").write_text(
        json.dumps({"schema_version": 1, "active": MAIN, "profiles": [cli_item(MAIN, "主"), cli_item(FAST_ID, "速いほう")]}), encoding="utf-8")
    (root / "llm-usage.toml").write_text('schema_version = "1"\n', encoding="utf-8")
    locations = Locations(root, root / "config.toml", tmp_path / "data")
    save_llm_roles(locations.config_file, FAST_ID, STRONG_ID, {"log_name_rule": FAST_ID})
    seen: list[str] = []

    def factory(profile, wire, custom, api_key, environ):  # noqa: ANN001
        seen.append(profile.id)
        return FakeClient(lambda _p: json.dumps({"rule": "%Y%m%d_{device}", "explanation": "年月日_登録名"}))

    result = log_name_suggest.suggest(locations, "年月日と登録名", environ={}, client_factory=factory)
    assert result["ok"] and seen == [MAIN]


# --- 試しに見るだけ（--dry-run）---


def test_the_dry_run_uses_the_profile_the_role_decides_when_it_exists_and_is_allowed(tmp_path: Path):
    from commandpilot.flows import investigate as flow
    from commandpilot.settings.paths import Locations

    rig = role_world(tmp_path, roles=LlmRoles(fast_profile=FAST_ID))
    locations = Locations(rig.world.root, rig.world.root / "config.toml", rig.world.root / "data")
    request = flow.DeviceInvestigateRequest(ask="調べて", device="core1", profile_id=MAIN)
    shown = flow.dry_run_intake(request, locations=locations, roles=rig.world.config.llm, protected=rig.world.protected)
    assert shown.profile_id == FAST_ID and shown.profile_name == "速いほう"
    gone = flow.dry_run_intake(request, locations=locations, roles=LlmRoles(fast_profile=GONE_ID), protected=rig.world.protected)
    assert gone.profile_id == MAIN  # 無いときは主
    denied = role_world(tmp_path / "denied", roles=LlmRoles(fast_profile=FAST_ID), allowed=(MAIN,))
    shown = flow.dry_run_intake(
        request, locations=Locations(denied.world.root, denied.world.root / "config.toml", denied.world.root / "data"),
        roles=denied.world.config.llm, protected=denied.world.protected)
    assert shown.profile_id == MAIN  # 許可の無いときも主（キーは読まない・送らない）
    plain = flow.dry_run_intake(request, locations=locations)
    assert plain.profile_id == MAIN


# --- CLI の flow run investigate --device も同じ決め方 ---


def test_the_cli_flow_run_goes_through_the_same_decision(tmp_path: Path):
    """CLI の ``flow run investigate --device`` は、同じ ``run_investigate`` を通る。設定の読み込みから渡った Config の ``[llm]`` で決まる。"""
    import inspect

    from commandpilot.cli import flow_cmd

    source = inspect.getsource(flow_cmd.run)
    assert "config=effective.config" in source and "flow.run_investigate" in source  # 役割の設定は、効く設定（config.toml）から渡る
    assert "RoleRouter" in inspect.getsource(flow_cmd) and "known_roles(effective.config.llm)" in inspect.getsource(flow_cmd)


# --- 関所の「送れるかだけ確かめる口」---


def test_can_send_checks_without_sending_counting_or_writing_a_record(tmp_path: Path):
    rig = role_world(tmp_path, allowed=(MAIN, FAST_ID))
    from commandpilot.llm.gateway import FolderGrant

    assert rig.gateway.can_send(FAST_ID, FolderGrant("core1", FAST_ID)) is None
    assert rig.gateway.can_send(STRONG_ID, FolderGrant("core1", STRONG_ID)) == "folder_not_allowed"
    assert rig.gateway.can_send(GONE_ID, FolderGrant("core1", GONE_ID)) in ("folder_not_allowed", "profile_not_found")
    assert rig.gateway.can_send(FAST_ID, FolderGrant("core1", MAIN)) == "profile_mismatch"
    assert rig.gateway.can_send(FAST_ID, None) == "no_permission"
    assert rig.clients == {} and rig.world.records() == [] and rig.gateway.month_totals().cost_yen == 0
    assert not (rig.world.root / "data" / "llm-usage.json").exists()  # 数えるファイルにも触れない


def test_can_send_without_reading_the_key_for_the_dry_run(tmp_path: Path):
    items = (api_item(FAST_ID, "鍵なしの API", "model-a"), cli_item(STRONG_ID, "考えるほう"))
    rig = role_world(tmp_path, items=items, vault=Vault(), prices={"model-a": Price(1.0, 1.0)})
    from commandpilot.llm.gateway import FolderGrant

    grant = FolderGrant("core1", FAST_ID)
    assert rig.gateway.can_send(FAST_ID, grant) == "key_missing"
    assert rig.gateway.can_send(FAST_ID, grant, check_key=False) is None
