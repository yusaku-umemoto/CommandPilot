"""判定役の中身（REQ-38。ADR-0030 決定2）：GatewayReadJudge が、関所を通して部品 read_judge を呼び、失敗を全部「わからない」にする。
あわせて、関所に渡すフォルダの許可の確かめ（ProtectedFolderPermission）。

偽の LLM・偽の関所だけを使う（本物の LLM・外のネットワークには接続しない）。値はすべて架空。
"""

from __future__ import annotations

import inspect
import json
import time
from pathlib import Path

import pytest

from commandpilot.flows.folder_permission import ProtectedFolderPermission, allowed_profiles
from commandpilot.flows.read_judge_port import GatewayReadJudge
from commandpilot.llm.clients import LLMConnectionError
from commandpilot.llm.gateway import Gateway
from commandpilot.llm.gateway.fake import FAKE_PROFILE_ID, FakeClient, write_fake_profiles
from commandpilot.parts.loader import load_part_by_name
from commandpilot.parts.spec import PartPlaces
from commandpilot.safety.gate import read_judge as rj
from commandpilot.safety.gate.read_judge import ReadJudgment
from commandpilot.settings.devices import model
from commandpilot.settings.devices.model import DeviceList, Folder
from commandpilot.settings.llm_usage import Limits, LlmUsageSettings
from commandpilot.tasks.record import TaskRecord
from tests.flows.helpers import blocks_of
from tests.flows.investigate_support import make_devices
from tests.safety.gate.support import make_device, make_world

TASK_ID = "T20261117-090000-ab12"
SECRET_VALUE = "hunter2-fake-secret-value"
SECOND_PROFILE = "a" * 32  # 機器一覧に書ける形のプロファイルの ID


def answer(verdict: str = "read", reason: str = "表示するだけ。") -> str:
    return json.dumps({"verdict": verdict, "reason": reason}, ensure_ascii=False)


class Rig:
    """判定役・偽の接続・作業記録をまとめる。"""

    def __init__(self, tmp_path: Path, respond, *, llm: bool = True, per_task: int = 1_000_000, profile_id: str = FAKE_PROFILE_ID,
                 device: str = "core1") -> None:
        root = tmp_path / "root"
        root.mkdir(parents=True, exist_ok=True)
        self.protected, _config = make_world(devices=make_devices(llm=llm))
        write_fake_profiles(root / "llm-profiles.json")
        limit = 1_000_000
        self.client = FakeClient(respond)
        self.gateway = Gateway(
            profiles_file=root / "llm-profiles.json", data_dir=root / "data",
            settings=LlmUsageSettings(Limits(per_minute=limit, per_hour=limit, per_day=limit, per_task=per_task, monthly_yen=limit)),
            clock=time.time, environ={}, client_factory=lambda profile, wire, custom, api_key, environ: self.client,
            folder_permission=ProtectedFolderPermission(self.protected),
        )
        self.task = TaskRecord(root / "data", TASK_ID)
        self.part = load_part_by_name(PartPlaces(), "read_judge")
        self.judge = GatewayReadJudge(self.part, self.gateway, device=device, profile_id=profile_id, task=self.task)


# --- 渡す中身 ---


def test_only_the_command_and_the_os_kind_reach_the_gateway(tmp_path: Path):
    rig = Rig(tmp_path, lambda _p: answer())
    rig.judge.judge("lsns", "linux")
    assert len(rig.client.prompts) == 1
    assert blocks_of(rig.client.prompts[0]) == {"コマンド": "lsns", "機種": "linux"}


def test_a_secret_shaped_text_in_the_command_is_masked_by_the_gateway(tmp_path: Path):
    rig = Rig(tmp_path, lambda _p: answer("unknown"))
    rig.judge.judge(f"mytool --password={SECRET_VALUE}", "linux")
    assert SECRET_VALUE not in rig.client.prompts[0]


def test_the_judge_has_no_door_for_a_human_or_for_passing_a_result():
    assert list(inspect.signature(GatewayReadJudge.__init__).parameters) == ["self", "part", "gateway", "device", "profile_id", "task", "router", "scope", "secrets"]  # router は使うプロファイルを決めるだけ（REQ-57）。scope は LLM へ送ってよい機器の範囲（乗り込んだ先の機器を足す。REQ-65）。secrets は今の伏せ字の一覧を返すだけ（伏せ字を増やす口。REQ-66）
    assert list(inspect.signature(GatewayReadJudge.judge).parameters) == ["self", "command", "os_kind"]
    assert not any("human" in name or "ask" in name for name in dir(GatewayReadJudge) if not name.startswith("_"))


# --- 答え ---


@pytest.mark.parametrize("verdict", ["read", "change", "unknown"])
def test_each_of_the_three_answers_is_returned_as_it_is_with_the_model_and_the_part_version(tmp_path: Path, verdict: str):
    rig = Rig(tmp_path, lambda _p: answer(verdict, "理由。"))
    judgment = rig.judge.judge("lsns", "linux")
    assert isinstance(judgment, ReadJudgment)
    assert judgment.verdict == verdict and judgment.reason == "理由。" and judgment.failure is None
    assert judgment.model == "偽の LLM"  # 偽のプロファイルは model が空なので、名前を使う
    assert judgment.part == "read_judge" and judgment.part_version == "2"
    assert judgment.is_read is (verdict == "read")


def test_a_cisco_ios_command_is_judged_with_the_os_kind_block(tmp_path: Path):
    """版2から cisco-ios を受ける。機種の区切りに cisco-ios が入って、判定役へ送られる（REQ-48）。"""
    rig = Rig(tmp_path, lambda _p: answer("read", "ファイルの一覧を表示するだけ。"))
    judgment = rig.judge.judge("dir flash:", "cisco-ios")
    assert judgment.verdict == "read" and judgment.failure is None and judgment.part_version == "2"
    assert blocks_of(rig.client.prompts[0]) == {"コマンド": "dir flash:", "機種": "cisco-ios"}


# --- 失敗は全部「わからない」 ---


def assert_unknown(judgment: ReadJudgment, failure: str) -> None:
    assert judgment.verdict == rj.VERDICT_UNKNOWN and judgment.failure == failure and judgment.is_read is False


@pytest.mark.parametrize("bad", ["決まった形ではない答え", json.dumps({"verdict": "maybe", "reason": "x"}), json.dumps({"verdict": "read"})])
def test_a_broken_answer_is_unknown_with_a_failed_mark(tmp_path: Path, bad: str):
    rig = Rig(tmp_path, lambda _p: bad)
    judgment = rig.judge.judge("lsns", "linux")
    assert_unknown(judgment, rj.FAIL_FAILED)
    assert len(rig.client.prompts) == 2  # 関所が1回だけ直させる
    assert judgment.part_version == "2" and judgment.model == "偽の LLM"


def test_a_timeout_or_connection_error_is_unknown_with_a_failed_mark(tmp_path: Path):
    def respond(_prompt: str) -> str:
        raise LLMConnectionError

    rig = Rig(tmp_path, respond)
    assert_unknown(rig.judge.judge("lsns", "linux"), rj.FAIL_FAILED)


def test_reaching_the_limit_is_unknown_and_nobody_is_asked(tmp_path: Path):
    rig = Rig(tmp_path, lambda _p: answer(), per_task=1)
    first = rig.judge.judge("lsns", "linux")
    second = rig.judge.judge("lsblk", "linux")
    assert first.verdict == "read" and first.failure is None
    assert_unknown(second, rj.FAIL_LIMIT)
    assert len(rig.client.prompts) == 1  # 上限に来たので、2回目は送っていない


def test_the_gateway_refusing_a_device_in_a_folder_without_permission_is_unknown(tmp_path: Path):
    rig = Rig(tmp_path, lambda _p: answer(), llm=False)
    assert_unknown(rig.judge.judge("lsns", "linux"), rj.FAIL_NOT_SENT)
    assert rig.client.prompts == []  # 何も送っていない


def test_a_device_that_is_not_in_the_list_is_refused_by_the_gateway_and_unknown(tmp_path: Path):
    rig = Rig(tmp_path, lambda _p: answer(), device="no-such-device")
    assert_unknown(rig.judge.judge("lsns", "linux"), rj.FAIL_NOT_SENT)
    assert rig.client.prompts == []


def test_a_profile_the_folder_does_not_allow_is_refused_by_the_gateway_and_unknown(tmp_path: Path):
    rig = Rig(tmp_path, lambda _p: answer(), profile_id="other-profile")
    assert_unknown(rig.judge.judge("lsns", "linux"), rj.FAIL_NOT_SENT)
    assert rig.client.prompts == []


@pytest.mark.parametrize("command", ["", "  ", "ls\nrm -rf /", "ls\x1b[0m"])
def test_a_command_that_is_not_one_line_is_not_sent_and_is_unknown(tmp_path: Path, command: str):
    rig = Rig(tmp_path, lambda _p: answer())
    assert_unknown(rig.judge.judge(command, "linux"), rj.FAIL_BAD_INPUT)
    assert rig.client.prompts == [] and rig.task.read() == []


def test_an_os_kind_that_is_not_supported_is_not_sent_and_is_unknown(tmp_path: Path):
    rig = Rig(tmp_path, lambda _p: answer())
    assert_unknown(rig.judge.judge("show version", "cisco_ios"), rj.FAIL_BAD_INPUT)
    assert rig.client.prompts == []


def test_a_failure_is_never_a_read_answer(tmp_path: Path):
    """失敗した後に、同じ口が次の呼び出しで正しく答えられること（失敗の状態を引きずらない）。"""
    texts = ["決まった形ではない答え", "決まった形ではない答え", answer("read")]
    calls: list[int] = []

    def respond(_prompt: str) -> str:
        calls.append(1)
        return texts[min(len(calls), len(texts)) - 1]

    rig = Rig(tmp_path, respond)
    assert_unknown(rig.judge.judge("lsns", "linux"), rj.FAIL_FAILED)
    again = rig.judge.judge("lsns", "linux")
    assert again.verdict == "read" and again.failure is None and again.model == "偽の LLM"


# --- 作業記録 ---


def test_the_gateway_writes_part_called_and_part_answered_for_the_same_task(tmp_path: Path):
    rig = Rig(tmp_path, lambda _p: answer())
    rig.judge.judge("lsns", "linux")
    rows = rig.task.read()
    assert [row["type"] for row in rows] == ["part_called", "part_answered"]
    assert rig.task.task_id == TASK_ID
    assert rows[0]["part"]["name"] == "read_judge" and rows[0]["part"]["version"] == "2"


# --- フォルダの許可の確かめ ---


def devices_with_other_folders() -> DeviceList:
    allowed = Folder("許可あり", llm_profiles=model.LlmPermission(model.LIST_MODE, (FAKE_PROFILE_ID, SECOND_PROFILE)))
    denied = Folder("許可なし", llm_profiles=model.PERMISSION_NONE)
    return DeviceList(
        roots=[allowed, denied],
        devices=[
            make_device("ok1", ("許可あり",), host="192.0.2.31"),
            make_device("deny1", ("許可なし",), host="198.51.100.32"),
        ],
    )


def test_the_permission_check_allows_a_device_in_a_folder_that_allows_the_profile():
    protected, _ = make_world(devices=devices_with_other_folders())
    check = ProtectedFolderPermission(protected)
    assert check.allows("ok1", FAKE_PROFILE_ID) is True and check.allows("ok1", SECOND_PROFILE) is True
    assert check.allows("OK1", FAKE_PROFILE_ID) is True  # 機器の名前は大文字小文字を見ない


def test_the_permission_check_refuses_other_profiles_folders_without_permission_and_unknown_devices():
    protected, _ = make_world(devices=devices_with_other_folders())
    check = ProtectedFolderPermission(protected)
    assert check.allows("ok1", "b" * 32) is False
    assert check.allows("deny1", FAKE_PROFILE_ID) is False
    assert check.allows("no-such-device", FAKE_PROFILE_ID) is False
    assert check.allows("ok1", "") is False


def test_allowed_profiles_lists_the_effective_permission_of_the_device():
    protected, _ = make_world(devices=devices_with_other_folders())
    assert allowed_profiles(protected, "ok1") == (FAKE_PROFILE_ID, SECOND_PROFILE)
    assert allowed_profiles(protected, "deny1") == ()
    assert allowed_profiles(protected, "no-such-device") == ()


def test_a_permission_that_was_lowered_by_hand_is_not_effective_until_confirmed_on_the_screen():
    """ファイルの値が緩くても、最後に画面で保存した値（記録）が許可していなければ効かない（保護された設定の「安全なほう」）。"""
    from commandpilot.safety.protected import guard
    from commandpilot.safety.protected.history import SavedState
    from commandpilot.settings.config import Config

    devices = devices_with_other_folders()
    protected = guard.compute(Config(), devices, SavedState())  # 画面で保存した記録が無い：許可なしの初期値
    assert ProtectedFolderPermission(protected).allows("ok1", FAKE_PROFILE_ID) is False
    assert allowed_profiles(protected, "ok1") == ()
