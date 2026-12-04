"""``commandpilot-cli flow run investigate``（REQ-38）。機器は偽の端末（FakeDevice）、LLM は偽の接続（FakeClient）だけを使う。

実機・本物の LLM・外のネットワークには触れない。値はすべて架空（アドレスは 192.0.2.0/24）。機器へつなぐ処理・LLM の接続は、main の差し込み口
（``flow_hooks``。CLI の引数ではない）で差し替える。
"""

from __future__ import annotations

import io
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from commandpilot.cli.flow_cmd import FlowHooks
from commandpilot.cli.main import main
from commandpilot.llm.gateway.fake import FakeClient, write_fake_profiles
from commandpilot.safety.protected.guard import ProtectedPaths
from commandpilot.settings.config import ApprovalStage, Comfort, Config, Safety
from commandpilot.settings.devices import model
from commandpilot.settings.devices.model import DeviceList, Folder
from commandpilot.settings.paths import ENV_DATA
from tests.cli_edit_support import FakeTty
from tests.flows.helpers import SECRET_LINE, SECRET_VALUE
from tests.flows.investigate_support import ASK, PROMPT, Brain, plan, sufficient
from tests.protected_support import World
from tests.safety.gate.fake_device import FakeDevice
from tests.safety.gate.run_support import FAST_STALL
from tests.safety.gate.support import make_device

OTHER = "b" * 32  # もう1つの許可されたプロファイルの ID（LLM の設定には無い）

BASE_SCRIPTS = {
    "hostname": {"output": "web01\r\n"},
    "uname -a": {"output": "Linux web01 6.1.0 x86_64\r\n"},
    "cat /etc/os-release": {"output": 'NAME="Fake Linux"\r\n'},
    "uptime": {"output": " 09:00:00 up 3 days\r\n"},
    "ip -brief addr": {"output": "eth0 UP 192.0.2.11/24\r\n"},
    "df -h": {"output": "Filesystem Size Used\r\n/dev/sda1 40G 18G\r\n"},
    "free -m": {"output": "Mem: 2000 800\r\n"},
}


@dataclass
class FakeOpened:
    """``tools.open_device.OpenedDevice`` と同じ形の偽（flow_cmd が使うのは link・close・notices だけ）。"""

    link: Any
    notices: tuple[str, ...] = ()
    label: str = "core1（192.0.2.11:22）"
    destination: str = "192.0.2.11:22"
    closed: int = 0

    def close(self) -> None:
        self.closed += 1


@dataclass
class Rig:
    root: Path
    device: FakeDevice
    brain: Brain
    client: FakeClient
    opened_calls: list[dict] = field(default_factory=list)
    opened: FakeOpened | None = None
    factory_calls: int = 0

    def hooks(self) -> FlowHooks:
        def opener(devices, device, **kwargs):  # noqa: ANN001, ANN003, ANN202
            self.opened_calls.append({"device": device.name, **kwargs})
            self.opened = FakeOpened(self.device.gate_link)
            return self.opened

        def factory(profile, wire, custom, api_key, environ):  # noqa: ANN001, ANN202
            self.factory_calls += 1
            return self.client

        return FlowHooks(opener=opener, client_factory=factory)

    def run(self, argv: list[str], *, tty: bool = False, typed: str = "", human=None):  # noqa: ANN001, ANN201
        out = FakeTty() if tty else io.StringIO()
        err = io.StringIO()
        stdin = FakeTty(typed) if tty else io.StringIO(typed)
        code = main(
            argv, environ={ENV_DATA: str(self.root)}, stdout=out, stderr=err, stdin=stdin, secret_prompt=lambda prompt: "",
            flow_hooks=self.hooks(), human=human,
        )
        return code, out.getvalue(), err.getvalue()

    def task_rows(self) -> list[dict]:
        files = sorted((self.root / "data" / "tasks").glob("T*.jsonl"))
        assert len(files) == 1, files
        return [json.loads(line) for line in files[0].read_text("utf-8").splitlines()]

    def sent_lines(self) -> list[str]:
        return list(self.device.link.lines)


def investigate(*extra: str, ask: str = ASK, device: str = "core1") -> list[str]:
    return ["flow", "run", "investigate", "--device", device, "--ask", ask, *extra]


def devices_with(profile_ids: tuple[str, ...] | None) -> DeviceList:
    """機器 core1（本番 > コア）。``profile_ids`` が None ならフォルダに LLM の許可が無い。"""
    permission = model.PERMISSION_NONE if profile_ids is None else model.LlmPermission(model.LIST_MODE, profile_ids)
    core = Folder("コア")
    prod = Folder("本番", children=[core], llm_profiles=permission)
    return DeviceList(roots=[prod], devices=[make_device("core1", ("本番", "コア"), host="192.0.2.11", hostname="core-sw01.example.local")])


def write_usage(root: Path) -> None:
    (root / "llm-usage.toml").write_text(
        'schema_version = "1"\n[limits]\nper_minute = 100000\nper_hour = 100000\nper_day = 100000\nper_task = 100000\n', encoding="utf-8"
    )


def make_rig(
    tmp_path: Path,
    *,
    profile_ids: tuple[str, ...] | None = ("default",),
    brain: Brain | None = None,
    scripts: dict[str, dict] | None = None,
    stage: ApprovalStage = ApprovalStage.SEMI_AUTO,
    llm_profiles: bool = True,
) -> Rig:
    root = tmp_path / "root"
    root.mkdir(parents=True, exist_ok=True)
    world = World(tmp_path)  # 置き場所を、CLI が見る場所に合わせる
    world.settings_dir = root
    world.config_file = root / "config.toml"
    world.devices_file = root / "devices.json"
    world.audit_file = root / "data" / "audit" / "audit.jsonl"
    world.paths = ProtectedPaths(world.config_file, world.devices_file, world.audit_file)
    world.write_config(
        Config(safety=Safety(approval_stage=stage), comfort=Comfort(stall_seconds=FAST_STALL, stall_seconds_serial=FAST_STALL))
    )
    world.write_devices(devices_with(profile_ids))
    world.confirm_everything()  # 手で書いた値を、画面で保存した値にする（今効く値になる）
    if llm_profiles:
        write_fake_profiles(root / "llm-profiles.json")
    write_usage(root)
    brain = brain if brain is not None else Brain()
    device = FakeDevice(prompt=PROMPT, kind="telnet")
    for command, kwargs in {**BASE_SCRIPTS, **(scripts or {})}.items():
        device.script(command, **kwargs)
    return Rig(root, device, brain, FakeClient(brain))


@pytest.fixture
def rigs():
    made: list[Rig] = []

    def make(tmp_path: Path, **options: Any) -> Rig:
        rig = make_rig(tmp_path, **options)
        made.append(rig)
        return rig

    yield make
    for rig in made:
        rig.device.close()


# ---- 受け付け（何も送らない・機器につながない） ----


def test_a_single_allowed_profile_is_used_without_profile(rigs, tmp_path):
    rig = rigs(tmp_path)
    code, out, err = rig.run(investigate())
    assert code == 0, err
    assert len(rig.opened_calls) == 1 and "【結論】" in out
    assert rig.brain.parts()[0] == "intake"


def test_a_profile_the_folder_does_not_allow_is_refused_before_connecting(rigs, tmp_path):
    rig = rigs(tmp_path)
    code, out, err = rig.run(investigate("--profile", "zzz"))
    assert code == 2 and "許可していません" in err
    assert rig.opened_calls == [] and rig.brain.calls == [] and rig.sent_lines() == []


def test_a_folder_without_llm_permission_is_refused(rigs, tmp_path):
    rig = rigs(tmp_path, profile_ids=None)
    code, _, err = rig.run(investigate())
    assert code == 2 and "許可していません" in err
    assert rig.opened_calls == [] and rig.brain.calls == [] and rig.sent_lines() == []


def test_two_allowed_profiles_without_profile_is_refused_and_with_profile_goes_through(rigs, tmp_path):
    rig = rigs(tmp_path, profile_ids=("default", OTHER))
    code, _, err = rig.run(investigate())
    assert code == 2 and "--profile" in err
    assert rig.opened_calls == [] and rig.brain.calls == []
    code, out, err = rig.run(investigate("--profile", "default"))
    assert code == 0, err
    assert len(rig.opened_calls) == 1


def test_an_allowed_profile_missing_from_the_llm_settings_is_refused(rigs, tmp_path):
    rig = rigs(tmp_path, profile_ids=("default", OTHER))
    code, _, err = rig.run(investigate("--profile", OTHER))
    assert code == 2 and OTHER in err
    assert rig.opened_calls == [] and rig.brain.calls == []


def test_a_missing_llm_profiles_file_is_refused(rigs, tmp_path):
    rig = rigs(tmp_path, llm_profiles=False)
    code, _, _ = rig.run(investigate())
    assert code == 2 and rig.opened_calls == []


def test_an_unknown_device_is_refused(rigs, tmp_path):
    rig = rigs(tmp_path)
    code, _, err = rig.run(investigate(device="nothing"))
    assert code == 2 and "機器一覧にありません" in err
    assert rig.opened_calls == [] and rig.brain.calls == []


@pytest.mark.parametrize("ask", ["", "   "])
def test_an_empty_ask_is_refused(rigs, tmp_path, ask):
    rig = rigs(tmp_path)
    code, _, err = rig.run(investigate(ask=ask))
    assert code == 2 and "--ask" in err
    assert rig.opened_calls == [] and rig.brain.calls == []


def test_the_change_flow_does_not_exist(rigs, tmp_path):
    rig = rigs(tmp_path)
    code, _, _ = rig.run(["flow", "run", "change", "--device", "core1", "--ask", "x"])
    assert code == 2 and rig.opened_calls == []


@pytest.mark.parametrize("argv", [["flow"], ["flow", "run"]])
def test_a_flow_without_its_subcommand_is_refused(rigs, tmp_path, argv):
    rig = rigs(tmp_path)
    code, _, err = rig.run(argv)
    assert code == 2 and "指定してください" in err


def test_there_is_no_argument_that_approves(rigs, tmp_path):
    rig = rigs(tmp_path, scripts={"touch /tmp/x": {}}, brain=Brain(plans=[plan("touch /tmp/x")]))
    for flag in ("--approve", "--yes", "--approved"):
        code, _, _ = rig.run(investigate(flag))
        assert code == 2
    assert rig.opened_calls == [] and rig.sent_lines() == []


def test_the_report_flow_with_a_bad_json_flag_still_reports_errors_as_json(rigs, tmp_path):
    rig = rigs(tmp_path, profile_ids=None)
    code, out, _ = rig.run(investigate("--json"))
    data = json.loads(out)
    assert code == 2 and data["exit_code"] == 2 and data["result"] is None
    assert data["error"]["reason"] and data["error"]["message"]


# ---- --dry-run ----


def test_dry_run_sends_nothing_to_the_device_or_the_llm_and_shows_the_masked_text(rigs, tmp_path):
    rig = rigs(tmp_path)
    code, out, err = rig.run(investigate("--dry-run", ask=f"web01 の確認\npassword={SECRET_VALUE}\n"))
    assert code == 0, err
    assert rig.opened_calls == [] and rig.factory_calls == 0 and rig.brain.calls == [] and rig.client.prompts == []
    assert rig.sent_lines() == []
    assert "--- 送る文ここから ---" in out and "web01 の確認" in out
    assert SECRET_VALUE not in out and SECRET_VALUE not in err
    assert not (rig.root / "data" / "tasks").exists()


def test_dry_run_json(rigs, tmp_path):
    rig = rigs(tmp_path)
    code, out, _ = rig.run(investigate("--dry-run", "--json"))
    data = json.loads(out)
    assert code == 0 and data["schema_version"] == "1" and data["exit_code"] == 0
    result = data["result"]
    assert result["dry_run"] is True and result["device"] == "core1" and result["profile"] == {"id": "default"}
    assert result["preview"]["part"] == "intake" and ASK in result["preview"]["prompt"]
    assert rig.opened_calls == [] and rig.client.prompts == []


def test_dry_run_still_checks_the_device_and_the_profile(rigs, tmp_path):
    rig = rigs(tmp_path, profile_ids=None)
    code, _, _ = rig.run(investigate("--dry-run"))
    assert code == 2
    code, _, _ = rig.run(investigate("--dry-run", device="nothing"))
    assert code == 2


# ---- 承認・人に聞く口 ----


def test_without_a_tty_the_run_stops_before_a_line_that_needs_approval_with_5(rigs, tmp_path):
    rig = rigs(tmp_path, brain=Brain(plans=[plan("touch /tmp/x")]), scripts={"touch /tmp/x": {}})
    code, out, err = rig.run(investigate())
    assert code == 5, err
    assert not any(line.startswith("touch /tmp/x") for line in rig.sent_lines())
    assert "承認が要る行の手前で止めました" in err and "【承認】" in err
    assert "【結論】" in out  # 止めるときも、ここまでの調査メモで報告を出す
    assert rig.opened.closed == 1


def test_other_decisions_without_a_tty_stop_with_3(rigs, tmp_path):
    # 案が全部、すでに打ったコマンド（基本情報の hostname）と同じ → 続けるかを聞く → 人がいないので聞かずに止める
    rig = rigs(tmp_path, brain=Brain(plans=[plan("hostname")]))
    code, out, err = rig.run(investigate())
    assert code == 3, err
    assert "【質問】" in err and "聞ける人がいない" in err
    assert "【結論】" in out


def test_with_a_tty_typing_yes_lets_the_approved_line_through(rigs, tmp_path):
    rig = rigs(
        tmp_path, brain=Brain(plans=[plan("touch /tmp/x"), sufficient(1, 2)]), scripts={"touch /tmp/x": {"output": ""}}
    )
    code, out, err = rig.run(investigate(), tty=True, typed="yes\n")
    assert code == 0, err
    assert any(line.startswith("touch /tmp/x") for line in rig.sent_lines())
    assert "承認が要ります" in err and "承認されました" in err


@pytest.mark.parametrize("typed", ["no\n", "\n", "y\n", "ok\n", ""])
def test_with_a_tty_anything_but_yes_declines(rigs, tmp_path, typed):
    brain = Brain(plans=[plan("touch /tmp/x"), sufficient(1, 2)])
    rig = rigs(tmp_path, brain=brain, scripts={"touch /tmp/x": {"output": ""}})
    code, out, err = rig.run(investigate(), tty=True, typed=typed)
    assert code == 0, err
    assert not any(line.startswith("touch /tmp/x") for line in rig.sent_lines())
    assert "断られました" in err
    notices = [sources.get("前の案への知らせ", "") for sources in rig.brain.of("next_step")]
    assert any("断られ" in text for text in notices)  # 断られた理由が、次の一手に渡る


# ---- Ctrl+C ----


def test_ctrl_c_closes_the_device_sends_nothing_and_records_the_interruption(rigs, tmp_path):
    def interrupt(prompt: str):
        raise KeyboardInterrupt

    brain = Brain(respond={"intake": interrupt})
    rig = rigs(tmp_path, brain=brain)
    code, out, err = rig.run(investigate())
    assert code == 130 and "中断しました" in err
    assert "何も送っていません" in err and "送り直しません" not in err  # 送る前（依頼の整理の途中）の文
    assert rig.opened.closed == 1
    assert rig.sent_lines() == []
    rows = rig.task_rows()
    assert rows[-1]["type"] == "task_finished" and rows[-1]["stop_reason"] == "interrupted" and rows[-1]["exit_code"] == 130


def test_ctrl_c_after_the_base_info_was_sent_says_what_was_sent_and_that_nothing_is_sent_again(rigs, tmp_path):
    def interrupt(prompt: str):
        raise KeyboardInterrupt

    brain = Brain(respond={"next_step": interrupt})  # 基本情報を送った後、次の一手の呼び出しで中断
    rig = rigs(tmp_path, brain=brain)
    code, out, err = rig.run(investigate())
    assert code == 130
    assert "何も送っていません" not in err
    assert "コマンドを送った記録があります" in err and "作業記録" in err and "端末ログ" in err and "機器の画面" in err
    assert "自動では送り直しません" in err
    task_id = rig.task_rows()[0]["task_id"] if "task_id" in rig.task_rows()[0] else None
    assert (task_id is None or task_id in err) and "作業の ID：T" in err
    assert len(rig.sent_lines()) == 3  # 基本情報の3つだけ（REQ-77）。中断のあと、何も送らない
    assert rig.opened.closed == 1
    rows = rig.task_rows()
    assert rows[-1]["type"] == "task_finished" and rows[-1]["stop_reason"] == "interrupted" and rows[-1]["exit_code"] == 130
    assert f"{sum(1 for r in rows if r['type'] == 'command_sending')} 件" in err


def test_ctrl_c_text_when_the_record_cannot_be_read_says_it_cannot_be_confirmed(tmp_path):
    from commandpilot.cli import flow_cmd

    class Broken:
        task_id = "T20261117-090000-ab12"

        def read(self):
            raise OSError("読めない")

    text = flow_cmd._interrupted_text(Broken())  # type: ignore[arg-type]
    assert "確かめられません" in text and "自動では送り直しません" in text and "何も送っていません" not in text


# ---- 報告・--json・進み具合・秘密 ----


def test_the_human_report_has_every_section_and_progress_goes_to_stderr(rigs, tmp_path):
    rig = rigs(tmp_path, brain=Brain(plans=[plan("ls /var/log"), sufficient(1, 2)]), scripts={"ls /var/log": {"output": "nginx\r\n"}})
    code, out, err = rig.run(investigate())
    assert code == 0, err
    heads = ("【結論】", "【確かめた項目】", "【未解明の点】", "【推奨する次の対応】", "【詳しい根拠】", "【送った手】")  # REQ-77：結論 → 表 → 未解明 → 次の対応 → 詳しい根拠
    for head in heads:
        assert head in out
    assert [out.index(head) for head in heads] == sorted(out.index(head) for head in heads)
    assert "ls /var/log" in out and "hostname" in out
    for section in ("【依頼】", "【ステータス】", "【進捗】", "【レポート】"):
        assert section in err and section not in out
    assert "送り先：LLM プロファイル" in err and "192.0.2.11:22" in err and "core1" in err
    first = err.splitlines()[0]
    assert "送り先" in first  # 始めるとき、真っ先にプロファイル名と接続先を出す
    assert "default" in first


def test_the_json_report_has_the_documented_shape(rigs, tmp_path):
    brain = Brain(plans=[plan("ls /var/log"), sufficient(1, 2)], judge={"ls /var/log": "read"})
    rig = rigs(tmp_path, brain=brain, scripts={"ls /var/log": {"output": "nginx\r\n"}})
    code, out, err = rig.run(investigate("--json"))
    data = json.loads(out)
    assert code == 0 and data["schema_version"] == "1" and data["exit_code"] == 0, err
    result = data["result"]
    for key in (
        "conclusion", "evidence", "criteria_results", "unknowns", "next_steps", "task_id", "report_made_by", "stopped_by_limit", "warnings",
        "device", "steps", "stop_reason", "end_kind",
    ):
        assert key in result, key
    assert result["device"] == "core1" and result["report_made_by"] == "llm" and result["stopped_by_limit"] is False
    assert result["stop_reason"] == "sufficient" and result["end_kind"] == "completed"
    assert result["steps"][0]["command"] == "hostname" and result["steps"][0]["phase"] == "base_info"
    for step in result["steps"]:
        for key in ("command", "category", "marks", "opaque", "llm_judgment", "sent", "result"):
            assert key in step, key
        assert step["sent"] == "sent" and step["result"] == "done"
    assert result["steps"][-1]["command"] == "ls /var/log" and result["steps"][-1]["category"] == "read"
    assert result["evidence"] and {"fact_id", "command", "statement"} <= set(result["evidence"][0])
    assert "【" not in out  # --json は標準出力が1つの JSON だけ


def test_an_llm_judged_read_shows_in_the_steps(rigs, tmp_path):
    brain = Brain(plans=[plan("lsns"), sufficient(1, 2)], judge={"lsns": "read"})
    rig = rigs(tmp_path, brain=brain, scripts={"lsns": {"output": "NS TYPE\r\n"}})
    code, out, err = rig.run(investigate("--json"))
    assert code == 0, err
    step = json.loads(out)["result"]["steps"][-1]
    assert step["command"] == "lsns" and step["category"] == "read" and step["llm_judgment"]
    assert "LLM の判定" in err


def test_the_opaque_line_is_not_judged_and_stops_without_a_tty(rigs, tmp_path):
    brain = Brain(plans=[plan("bash -c ls")], judge={"bash -c ls": "read"})
    rig = rigs(tmp_path, brain=brain, scripts={"bash -c ls": {"output": "a\r\n"}})
    code, out, err = rig.run(investigate())
    assert code == 5, err  # 中身の見えない実行は「わからない」に固定され、半自動では承認が要る
    assert "read_judge" not in rig.brain.parts()
    assert not any(line.startswith("bash -c ls") for line in rig.sent_lines())


def test_a_secret_in_the_device_output_does_not_remain_in_the_outputs(rigs, tmp_path):
    brain = Brain(
        plans=[plan("cat /etc/hosts"), sufficient(1, 2)],
        facts={"cat /etc/hosts": [(f"ホストの記録に {SECRET_LINE} がある", SECRET_LINE)]},
    )
    scripts = {"cat /etc/hosts": {"output": f"{SECRET_LINE}\r\n"}, "cat /etc/os-release": {"output": f"{SECRET_LINE}\r\n"}}
    rig = rigs(tmp_path, brain=brain, scripts=scripts)
    code, out, err = rig.run(investigate())
    assert code == 0, err
    assert SECRET_VALUE not in out and SECRET_VALUE not in err
    assert all(SECRET_VALUE not in prompt for prompt in rig.client.prompts)  # LLM へ送る文にも残らない
    for path in (rig.root / "data" / "tasks").glob("T*.jsonl"):
        assert SECRET_VALUE not in path.read_text("utf-8")
    code, out, err = rig.run(investigate("--json"))
    assert SECRET_VALUE not in out and SECRET_VALUE not in err


def test_a_secret_file_output_is_not_given_to_the_llm(rigs, tmp_path):
    brain = Brain(plans=[plan("cat /etc/shadow"), sufficient(1, 2)])
    rig = rigs(tmp_path, brain=brain, scripts={"cat /etc/shadow": {"output": "root:$6$abcd$fakehashfakehash:19000:0:99999:7:::\r\n"}})
    code, out, err = rig.run(investigate("--json"))
    data = json.loads(out)
    assert code == 0, err
    shadow = [s for s in data["result"]["steps"] if s["command"] == "cat /etc/shadow"][0]
    assert shadow["withheld"] is True
    assert all("$6$abcd" not in prompt for prompt in rig.client.prompts)
    assert "read_output" not in [part for part, sources in rig.brain.calls if "cat /etc/shadow" in sources.get("コマンド", "")]


def test_a_failed_connection_exits_with_the_code_of_the_opening_error(rigs, tmp_path):
    from commandpilot.tools.open_device import KIND_HOST_KEY, OpenDeviceError

    rig = rigs(tmp_path)
    hooks = rig.hooks()

    def refusing(devices, device, **kwargs):  # noqa: ANN001, ANN003, ANN202
        raise OpenDeviceError(KIND_HOST_KEY, "ホスト鍵が記録にありません。hostkeys accept core1", 2)

    hooks.opener = refusing
    out, err = io.StringIO(), io.StringIO()
    code = main(investigate("--json"), environ={ENV_DATA: str(rig.root)}, stdout=out, stderr=err, stdin=io.StringIO(), flow_hooks=hooks)
    data = json.loads(out.getvalue())
    assert code == 2 and "hostkeys accept" in err.getvalue()
    assert data["result"] is None and data["error"]["reason"] == "host_key"
    assert rig.brain.calls == [] and rig.sent_lines() == []


def test_a_run_that_ends_without_a_report_has_an_error_in_json(rigs, tmp_path):
    brain = Brain(respond={"intake": lambda prompt: {"purpose": "", "conditions": [], "kind": "investigate"}})
    rig = rigs(tmp_path, brain=brain)
    code, out, err = rig.run(investigate("--json"))
    data = json.loads(out)
    assert code == 1 and data["exit_code"] == 1 and data["result"] is None
    assert data["error"]["reason"] and data["error"]["end_kind"] == "failed"
    assert rig.opened.closed == 1
