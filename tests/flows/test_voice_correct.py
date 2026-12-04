"""音声入力の「LLM で直す」の流れ（REQ-59）。偽の LLM（偽の接続）だけを使う。値はすべて架空。"""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from commandpilot.flows import voice_correct as vc
from commandpilot.llm.clients import Reply
from commandpilot.llm.gateway import reasons
from commandpilot.llm.gateway.fake import FAKE_PROFILE_ID, write_fake_profiles
from commandpilot.settings.config import LlmRoles, load_config, save_config
from commandpilot.tasks import unfinished
from commandpilot.tasks.record import TaskRecord
from tests.gui.ai_support import OTHER_PROFILE, make_ai_rig

REQUEST = {
    "type": "llm_request", "id": "v1", "purpose": "voice-correct", "prompt_version": "voice-correct-1", "temperature": 0, "max_tokens": 500,
    "messages": [
        {"role": "system", "content": "機器用語を直してください（架空の指示文）"},
        {"role": "user", "content": "ショイントステータス の結果を見て"},
    ],
}


class Client:
    """偽の接続。送られた文を残し、決めた答えを返す。使った接続の作り方の引数（プロファイル）も残す。"""

    model_name = "fake-llm"

    def __init__(self, answer: str = "show interfaces status の結果を見て") -> None:
        self.answer = answer
        self.prompts: list[str] = []
        self.profiles: list[str] = []

    def ask(self, prompt: str) -> str:
        raise AssertionError("関所は ask を使わない")

    def ask_typed(self, prompt: str, shape=None) -> Reply:
        self.prompts.append(prompt)
        return Reply(self.answer, None, None, "stop", None)

    def factory(self, profile, wire, custom, api_key, environ):
        self.profiles.append(profile.id)
        return self


def env_of(client: Client, ids: list[str] | None = None) -> vc.VoiceEnv:
    counter = iter(range(1, 100))
    return vc.VoiceEnv(client_factory=client.factory, new_task_id=lambda: f"T20261121-0900{next(counter):02d}-a1b2")


def test_a_permitted_folder_with_one_profile_is_eligible(tmp_path: Path):
    rig = make_ai_rig(tmp_path)
    found = vc.check(rig.locations, "core1", None, env_of(Client()))
    assert isinstance(found, vc.Eligible) and found.profile_id == FAKE_PROFILE_ID and found.device == "core1"


def test_a_tab_without_a_device_is_treated_like_no_permission(tmp_path: Path):
    rig = make_ai_rig(tmp_path)
    found = vc.check(rig.locations, "", FAKE_PROFILE_ID, env_of(Client()))
    assert found == vc.Declined("no_device", "このフォルダは LLM を使えないので直していません")


def test_a_folder_without_the_permission_is_declined(tmp_path: Path):
    rig = make_ai_rig(tmp_path, profile_ids=None)
    found = vc.check(rig.locations, "core1", FAKE_PROFILE_ID, env_of(Client()))
    assert isinstance(found, vc.Declined) and found.message == vc.FOLDER_MESSAGE


def test_a_profile_the_folder_does_not_allow_is_declined(tmp_path: Path):
    rig = make_ai_rig(tmp_path)
    found = vc.check(rig.locations, "core1", OTHER_PROFILE, env_of(Client()))
    assert isinstance(found, vc.Declined) and found.message == vc.FOLDER_MESSAGE


def test_an_unknown_device_is_declined(tmp_path: Path):
    rig = make_ai_rig(tmp_path)
    found = vc.check(rig.locations, "no-such-device", FAKE_PROFILE_ID, env_of(Client()))
    assert isinstance(found, vc.Declined) and found.message == vc.FOLDER_MESSAGE


def test_two_allowed_profiles_need_the_main_one_to_be_chosen(tmp_path: Path):
    rig = make_ai_rig(tmp_path, profile_ids=("default", OTHER_PROFILE))
    undecided = vc.check(rig.locations, "core1", None, env_of(Client()))
    assert isinstance(undecided, vc.Declined) and undecided.message == vc.PROFILE_UNDECIDED_MESSAGE
    chosen = vc.check(rig.locations, "core1", OTHER_PROFILE, env_of(Client()))
    assert isinstance(chosen, vc.Eligible) and chosen.profile_id == OTHER_PROFILE


def test_a_missing_profile_file_cannot_send(tmp_path: Path):
    rig = make_ai_rig(tmp_path, llm_profiles=False)
    found = vc.check(rig.locations, "core1", FAKE_PROFILE_ID, env_of(Client()))
    assert isinstance(found, vc.Declined)


def test_check_does_not_send_or_write_a_record(tmp_path: Path):
    rig = make_ai_rig(tmp_path)
    client = Client()
    assert isinstance(vc.check(rig.locations, "core1", None, env_of(client)), vc.Eligible)
    assert client.prompts == [] and client.profiles == [] and rig.task_files() == []


def test_only_the_main_profile_is_used_even_when_roles_name_other_profiles(tmp_path: Path):
    rig = make_ai_rig(tmp_path, profile_ids=("default", OTHER_PROFILE))
    config_file = rig.locations.config_file
    config = load_config(config_file)
    save_config(replace(config, llm=LlmRoles(fast_profile=OTHER_PROFILE, strong_profile=OTHER_PROFILE, part_profiles=(("partspilot-voice", OTHER_PROFILE),))), config_file)
    client = Client()
    env = env_of(client)
    eligible = vc.check(rig.locations, "core1", FAKE_PROFILE_ID, env)
    assert isinstance(eligible, vc.Eligible)
    result = vc.correct(eligible, REQUEST, locations=rig.locations, env=env)
    assert result.ok and client.profiles == [FAKE_PROFILE_ID]  # 役割ごとの設定は当てない


def test_the_request_goes_through_the_gateway_and_the_answer_comes_back(tmp_path: Path):
    rig = make_ai_rig(tmp_path)
    client = Client("show interfaces status の結果を見て")
    env = env_of(client)
    eligible = vc.check(rig.locations, "core1", None, env)
    assert isinstance(eligible, vc.Eligible)
    result = vc.correct(eligible, REQUEST, locations=rig.locations, env=env, part_version="0.1.0")
    assert result == vc.Correction(True, vc.KIND_OK, content="show interfaces status の結果を見て")
    # CLI 形式のプロファイルなので、system と user を空行でつないだ1つの文
    assert client.prompts == ["機器用語を直してください（架空の指示文）\n\nショイントステータス の結果を見て"]


def test_a_small_task_is_written_when_no_ai_task_is_running(tmp_path: Path):
    rig = make_ai_rig(tmp_path)
    env = env_of(Client())
    eligible = vc.check(rig.locations, "core1", None, env)
    assert isinstance(eligible, vc.Eligible)
    assert vc.correct(eligible, REQUEST, locations=rig.locations, env=env, part_version="0.1.0").ok
    files = rig.task_files()
    assert len(files) == 1
    rows = [json.loads(line) for line in files[0].read_text(encoding="utf-8").splitlines()]
    assert [row["type"] for row in rows] == ["voice_correct_started", "part_called", "part_answered", "task_finished"]
    started, called, answered, finished = rows
    assert started["entrance"] == "gui" and started["device"] == "core1" and started["purpose"] == "voice-correct"
    assert started["profile"]["id"] == FAKE_PROFILE_ID
    assert called["purpose"] == "voice-correct" and called["prompt_version"] == "voice-correct-1"
    assert called["part"] == {"name": "partspilot-voice", "version": "0.1.0"}
    assert called["requested_temperature"] == 0 and called["requested_max_tokens"] == 500
    assert answered["result"] == "text"
    assert finished["exit_code"] == 0 and finished["calls"] == 1
    # 小さな作業は「終わっていない作業」の一覧に出ない
    assert tuple(unfinished.find_unfinished(rig.locations.data_dir)) == ()


def test_a_running_ai_task_gets_the_records_in_its_own_file(tmp_path: Path):
    rig = make_ai_rig(tmp_path)
    env = env_of(Client())
    task = TaskRecord(rig.locations.data_dir, "T20261121-100000-zzzz")
    task.append("request_received", {"ask": "調べて", "device": "core1"})
    eligible = vc.check(rig.locations, "core1", None, env)
    assert isinstance(eligible, vc.Eligible)
    assert vc.correct(eligible, REQUEST, locations=rig.locations, task=task, env=env).ok
    assert [file.name for file in rig.task_files()] == ["T20261121-100000-zzzz.jsonl"]  # 小さな作業は作らない
    types = [row["type"] for row in task.read()]
    assert types == ["request_received", "part_called", "part_answered"]  # 終わりの記録（task_finished）は流れが書くので、ここでは書かない
    assert task.read()[1]["prompt_version"] == "voice-correct-1"


def test_hitting_the_limit_returns_an_error_and_never_asks_a_person(tmp_path: Path):
    rig = make_ai_rig(tmp_path)
    (rig.root / "llm-usage.toml").write_text('schema_version = "1"\n[limits]\nper_minute = 100000\nper_hour = 100000\nper_day = 100000\nper_task = 1\n', encoding="utf-8")
    client = Client()
    env = env_of(client)
    eligible = vc.check(rig.locations, "core1", None, env)
    assert isinstance(eligible, vc.Eligible)
    task = TaskRecord(rig.locations.data_dir, "T20261121-100000-zzzz")
    assert vc.correct(eligible, REQUEST, locations=rig.locations, task=task, env=env).ok  # 1回目は通る
    limited = vc.correct(eligible, REQUEST, locations=rig.locations, task=task, env=env)
    assert limited == vc.Correction(False, vc.KIND_LIMIT, error="上限に来たので直していません")
    assert len(client.prompts) == 1  # 2回目は送らない（人に聞く口も、この流れには無い）


def test_the_limit_in_a_small_task_closes_the_small_task_with_an_error(tmp_path: Path):
    rig = make_ai_rig(tmp_path)
    (rig.root / "llm-usage.toml").write_text('schema_version = "1"\n[limits]\nper_minute = 1\nper_hour = 100000\nper_day = 100000\nper_task = 100000\n', encoding="utf-8")
    client = Client()
    env = env_of(client)
    eligible = vc.check(rig.locations, "core1", None, env)
    assert isinstance(eligible, vc.Eligible)
    assert vc.correct(eligible, REQUEST, locations=rig.locations, env=env).ok
    limited = vc.correct(eligible, REQUEST, locations=rig.locations, env=env)
    assert not limited.ok and limited.kind == vc.KIND_LIMIT
    last = rig.task_files()[-1]
    rows = [json.loads(line) for line in last.read_text(encoding="utf-8").splitlines()]
    assert rows[-1]["type"] == "task_finished" and rows[-1]["exit_code"] == 1 and rows[-1]["stop_reason"] == "limit"


@pytest.mark.parametrize(
    "request_change",
    [
        {"purpose": "other"},
        {"purpose": None},
        {"prompt_version": ""},
        {"messages": []},
        {"messages": "x"},
        {"messages": [{"role": "tool", "content": "x"}]},
        {"messages": [{"role": "user", "content": 5}]},
        {"messages": ["x"]},
    ],
)
def test_a_wrongly_shaped_request_is_not_sent(tmp_path: Path, request_change: dict[str, Any]):
    rig = make_ai_rig(tmp_path)
    client = Client()
    env = env_of(client)
    eligible = vc.check(rig.locations, "core1", None, env)
    assert isinstance(eligible, vc.Eligible)
    result = vc.correct(eligible, {**REQUEST, **request_change}, locations=rig.locations, env=env)
    assert not result.ok and result.kind == vc.KIND_BAD_REQUEST
    assert client.prompts == [] and rig.task_files() == []


def test_a_failure_of_the_answer_is_reported_without_the_text(tmp_path: Path):
    rig = make_ai_rig(tmp_path)

    class Failing(Client):
        def ask_typed(self, prompt: str, shape=None) -> Reply:
            from commandpilot.llm.clients import LLMConnectionError

            raise LLMConnectionError()

    env = env_of(Failing())
    eligible = vc.check(rig.locations, "core1", None, env)
    assert isinstance(eligible, vc.Eligible)
    result = vc.correct(eligible, REQUEST, locations=rig.locations, env=env)
    assert not result.ok and result.kind == vc.KIND_FAILED and result.content is None
    assert "接続できませんでした" in (result.error or "") and reasons.CONNECTION_ERROR not in (result.error or "")


def test_the_secret_in_a_spoken_text_is_masked_before_sending(tmp_path: Path):
    rig = make_ai_rig(tmp_path)
    client = Client("API_KEY=sk-live-0123456789abcdefghij を使う")
    env = env_of(client)
    eligible = vc.check(rig.locations, "core1", None, env)
    assert isinstance(eligible, vc.Eligible)
    request = {**REQUEST, "messages": [{"role": "user", "content": "password=Hunter2-fake-pass-0000 を設定して"}]}
    result = vc.correct(eligible, request, locations=rig.locations, env=env)
    assert "Hunter2-fake-pass-0000" not in client.prompts[0]
    assert result.ok and "sk-live-0123456789abcdefghij" not in (result.content or "")
    record_text = rig.task_files()[-1].read_text(encoding="utf-8")
    assert "Hunter2-fake-pass-0000" not in record_text and "sk-live-0123456789abcdefghij" not in record_text


def test_many_messages_are_not_limited_by_count_only_by_the_gateway_length(tmp_path: Path):
    rig = make_ai_rig(tmp_path)
    client = Client()
    env = env_of(client)
    eligible = vc.check(rig.locations, "core1", None, env)
    assert isinstance(eligible, vc.Eligible)
    many = {**REQUEST, "messages": [{"role": "user", "content": f"文脈{index}"} for index in range(40)]}
    assert vc.correct(eligible, many, locations=rig.locations, env=env).ok
    assert client.prompts[0].count("文脈") == 40
    too_long = {**REQUEST, "messages": [{"role": "user", "content": "あ" * 40_000}] * 2}
    result = vc.correct(eligible, too_long, locations=rig.locations, env=env)
    assert not result.ok and result.kind == vc.KIND_NOT_SENT  # 長さの上限は関所が確かめる


# ---- 直接つないだシリアル（REQ-80。AI の欄全体が「シリアル」フォルダの決まりで動く） ----


def test_a_direct_serial_tab_is_decided_by_the_serial_folders_permission(tmp_path: Path):
    from commandpilot.flows.serial_direct import DirectSerial

    direct = DirectSerial("COM3", 9600)
    allowed = make_ai_rig(tmp_path / "ok", serial_folder=(FAKE_PROFILE_ID,))
    found = vc.check(allowed.locations, "", None, env_of(Client()), direct)
    assert isinstance(found, vc.Eligible) and found.profile_id == FAKE_PROFILE_ID and found.device == "シリアル（COM3）"
    assert vc.check(allowed.locations, "", OTHER_PROFILE, env_of(Client()), direct) == vc.Declined("folder", vc.FOLDER_MESSAGE)  # 許していないプロファイル
    refused = make_ai_rig(tmp_path / "none", serial_folder=None)
    assert vc.check(refused.locations, "", None, env_of(Client()), direct) == vc.Declined("folder", vc.FOLDER_MESSAGE)  # 許可なし
    missing = make_ai_rig(tmp_path / "missing")  # 「シリアル」フォルダが無い：直さない（断る）
    assert isinstance(vc.check(missing.locations, "", None, env_of(Client()), direct), vc.Declined)
    # direct を渡さない（機器一覧の機器でも直接つないだシリアルでもない接続）は、今までどおり許可が無いのと同じ
    assert vc.check(allowed.locations, "", FAKE_PROFILE_ID, env_of(Client())) == vc.Declined("no_device", vc.FOLDER_MESSAGE)


def test_a_direct_serial_correction_is_sent_through_the_gateway_under_the_serial_folder(tmp_path: Path):
    from commandpilot.flows.serial_direct import DirectSerial

    rig = make_ai_rig(tmp_path, serial_folder=(FAKE_PROFILE_ID,))
    client = Client()
    env = env_of(client)
    eligible = vc.check(rig.locations, "", None, env, DirectSerial("COM3", 9600))
    assert isinstance(eligible, vc.Eligible)
    result = vc.correct(eligible, REQUEST, locations=rig.locations, env=env)
    assert result.ok and client.profiles == [FAKE_PROFILE_ID] and len(client.prompts) == 1  # 許されたので、関所を通って送られた
