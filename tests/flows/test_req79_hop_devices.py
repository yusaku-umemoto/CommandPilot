"""REQ-79：AI に「乗り込める機器の一覧」（名前・機種・ホスト）を渡し、依頼に出てきた機器へまず移って調べる。偽の端末・偽の LLM・偽の人だけを使う。値は架空。

C1000（Cisco IOS）のタブで「Ubuntu へ SSH して IP とハードの状態を調べて」と頼む場面が中心。見る：
一覧に入るのは LLM を許したフォルダの機器だけで、名前・機種・ホストだけ／今の機器は入らない／シリアルはホストの代わりに「シリアル」／役割ごとの送り先を許していないフォルダの機器は入らない／
上限を超えると「ほかに N 台」で、依頼の機器は残る／依頼の整理が機器を返すと、次の一手に「依頼の機器」が渡り、最初の案の ssh が乗り込みとして送られ、元の機器の基本情報は打たない／
乗り込んだ後の最初の調べるコマンドの前に、行き先の基本情報を取る／似た名前は AI の質問で一覧から選ぶ／一覧に無い名前は今の機器として扱う／乗り込まずに元の機器で調べるなら、その直前に元の基本情報を取る。
"""

from __future__ import annotations

import re

import pytest

from commandpilot.flows import investigate as flow
from commandpilot.flows import progress as pg
from commandpilot.flows.hop_devices import MAX_HOP_DEVICES, MAX_HOP_DEVICES_CHARS, build_hop_devices
from commandpilot.flows.human import AiAnswer
from commandpilot.profiles.loader import load_profile
from commandpilot.settings.config import LlmRoles
from commandpilot.settings.devices import model
from commandpilot.settings.devices.model import DeviceList, Folder
from tests.flows import investigate_support as support
from tests.flows import test_role_profiles as roles_support
from tests.flows.helpers import blocks_of
from tests.flows.investigate_support import Brain, make_flow_world, plan, sent_commands, sufficient
from tests.flows.test_investigate_hop import PASSWORD, all_prompts, install_hop, leave_plan, support_for
from tests.safety.gate.support import FakeHuman, make_device

ASK = "Ubuntu へ SSH して IP とハードの状態を調べて"
UBUNTU_USER = "ubuntu-admin-user"  # LLM に届いてはいけない
CREDENTIAL = "cred-ubuntu-secret"  # LLM に届いてはいけない
JUMP = "jump-secret-host"  # LLM に届いてはいけない
SECRET_FOLDER = "秘密のサーバー群"  # LLM に届いてはいけない
SERIAL_PATH = "/dev/ttyUSB0"  # シリアルの機器の「ホスト」。LLM に届いてはいけない
UBUNTU_PROMPT = f"{UBUNTU_USER}@Ubuntu:~$ "
NET_BASE = {
    "terminal length 0": {"output": ""},
    "show version": {"output": "Cisco IOS Software, Version 15.9(3)M\r\nC1000 uptime is 3 days\r\n"},
    "show ip interface brief": {"output": "Interface IP-Address Status\r\nGigabitEthernet0/1 192.0.2.10 up\r\n"},
    "show clock": {"output": "10:00:00.000 UTC Wed Nov 18 2026\r\n"},
    "show logging": {"output": "Syslog logging: enabled\r\n"},
}
LINUX_BASE = {
    "hostname": {"output": "Ubuntu\r\n"},
    "uname -a": {"output": "Linux Ubuntu 6.1.0 x86_64\r\n"},
    "cat /etc/os-release": {"output": "NAME=Ubuntu\r\n"},
    "uptime": {"output": " 10:00:00 up 3 days\r\n"},
    "ip -brief addr": {"output": "eth0 UP 192.0.2.30/24\r\n"},
    "df -h": {"output": "Filesystem Size\r\n"},
    "free -m": {"output": "Mem: 1000\r\n"},
    "lscpu": {"output": "Architecture: x86_64\r\n"},
}
NET_BASE_COMMANDS = ("terminal length 0", "show version")  # REQ-77：機器を見分ける情報だけ
HOLDER: dict = {}


def default_devices(profile_id: str) -> DeviceList:
    allowed = model.LlmPermission(model.LIST_MODE, (profile_id,))
    servers = Folder(SECRET_FOLDER)
    prod = Folder("本番", children=[servers], llm_profiles=allowed)
    lab = Folder("検証", llm_profiles=model.PERMISSION_NONE)
    return DeviceList(
        roots=[prod, lab],
        devices=[
            make_device("C1000", ("本番",), host="192.0.2.10", hostname="C1000", platform="cisco-ios", username="netops"),
            make_device(
                "Ubuntu", ("本番", SECRET_FOLDER), host="192.0.2.30", hostname="Ubuntu", platform="linux", username=UBUNTU_USER, port=2222,
                credential=CREDENTIAL, jump_hosts=(JUMP,),
            ),
            make_device("Console1", ("本番",), host=SERIAL_PATH, kind="serial", port=9600, platform="linux", username=None),
            make_device("lab1", ("検証",), host="198.51.100.5", hostname="lab-sw01", platform="linux", username="x"),
        ],
    )


@pytest.fixture
def worlds(tmp_path, monkeypatch):
    HOLDER.clear()
    monkeypatch.setattr(support, "make_devices", lambda profile_id=support.FAKE_PROFILE_ID, **kw: HOLDER.get("make", default_devices)(profile_id))
    made = []

    def make(**kw):
        kw.setdefault("platform", "cisco-ios")
        kw.setdefault("prompt", "C1000# ")
        kw.setdefault("hostname", "C1000")
        kw.setdefault("profile", load_profile("cisco-ios"))
        kw["scripts"] = {**NET_BASE, **(kw.get("scripts") or {})}
        world = make_flow_world(tmp_path / f"w{len(made)}", **kw)
        for command, kwargs in LINUX_BASE.items():  # 乗り込んだ先（同じ偽の端末が、行き先のまねをする）の台本
            world.device.script(command, **kwargs)
        world.received = []
        made.append(world)
        return world

    yield make
    for world in made:
        world.device.close()


def intake_ubuntu(target: str = "Ubuntu"):
    def respond(_prompt: str) -> dict:
        return {
            "purpose": "機器 Ubuntu の IP アドレスとハードウェアの状態を調べる", "kind": "investigate", "target_device": target,
            "conditions": ["Ubuntu の IP アドレスが分かる", "Ubuntu のハードウェアの状態が分かる"],
        }

    return respond


def hop_run(w, **more):  # noqa: ANN001, ANN201
    install_hop(w.device, f"ssh -l {UBUNTU_USER} 192.0.2.30", dest_prompt=UBUNTU_PROMPT, received=w.received, exit_text="'exit'")
    return w.run(ASK, device="C1000", hop=support_for(), **more)


def list_lines(block: str) -> list[str]:
    return [line for line in block.splitlines() if line.startswith("- ")]


# ---- 依頼の機器へまず移る ----


def test_asking_for_ubuntu_on_the_c1000_tab_hops_to_ubuntu_first_and_skips_the_c1000_base_info(worlds):
    brain = Brain(plans=[plan("ssh Ubuntu"), plan("lscpu"), leave_plan(), sufficient(1, 2)], respond={"intake": intake_ubuntu()})
    w = worlds(brain=brain)
    outcome = hop_run(w)
    assert outcome.exit_code == 0 and outcome.end_kind == flow.END_COMPLETED
    assert "Ubuntu" in outcome.purpose  # 依頼の整理の目的が、Ubuntu のことになる
    steps = brain.of("next_step")
    assert "依頼の機器：Ubuntu" in steps[0]["乗り込み"]  # 次の一手に、依頼の機器と一覧が渡る
    assert "- Ubuntu（Linux・192.0.2.30）" in steps[0]["乗り込み"]
    sent = sent_commands(w.device)
    assert sent[0] == f"ssh -l {UBUNTU_USER} 192.0.2.30"  # 最初に機器へ送ったのは、依頼の機器への乗り込み
    assert not set(sent) & set(NET_BASE_COMMANDS)  # C1000 の基本情報（terminal length 0・show version など）は打たない
    assert w.of("device_info_deferred")[0]["target"] == "Ubuntu" and w.of("device_info_deferred")[0]["device"] == "C1000"


def test_the_linux_base_info_is_taken_at_ubuntu_before_the_first_investigating_command(worlds):
    brain = Brain(plans=[plan("ssh Ubuntu"), plan("lscpu"), leave_plan(), sufficient(1, 2)], respond={"intake": intake_ubuntu()})
    w = worlds(brain=brain)
    hop_run(w)
    sent = sent_commands(w.device)
    after_hop = sent[sent.index(PASSWORD) + 1 :]
    expected = ["hostname", "uname -a", "cat /etc/os-release", "lscpu"]
    assert after_hop[: len(expected)] == expected  # 行き先の基本情報 → AI の最初の調べるコマンド
    collected = w.of("device_info_collected")
    assert len(collected) == 1 and collected[0]["device"] == "Ubuntu"
    memo = brain.of("next_step")[-1]["調査メモ"]
    assert "[Ubuntu] hostname" in memo and "Linux Ubuntu 6.1.0" in memo  # 札は「[機器名] コマンド」


def test_the_hop_sentence_carries_the_route_and_the_prompt_check(worlds):
    brain = Brain(plans=[plan("ssh Ubuntu"), leave_plan(), sufficient(1, 2)], respond={"intake": intake_ubuntu()})
    w = worlds(brain=brain)
    outcome = hop_run(w)
    memo = brain.of("report")[0]["調査メモ"]
    assert "機器 Ubuntu に乗り込みました（元：C1000。道：今の機器から乗り込み" in memo and "プロンプトのホスト名が登録と一致" in memo
    assert outcome.report.hops[0].dest == "Ubuntu"


def test_after_reaching_the_target_the_next_step_no_longer_gets_the_requested_device(worlds):
    brain = Brain(plans=[plan("ssh Ubuntu"), plan("lscpu"), leave_plan(), sufficient(1, 2)], respond={"intake": intake_ubuntu()})
    w = worlds(brain=brain)
    hop_run(w)
    steps = brain.of("next_step")
    assert ["依頼の機器：Ubuntu" in block["乗り込み"] for block in steps] == [True, False, False, False]  # 乗り込んだ後・戻った後は渡さない
    assert "乗り込める機器" not in steps[1]["乗り込み"]  # 乗り込み中は一覧を作らない


# ---- 一覧に入る機器と中身 ----


def test_the_list_has_only_permitted_devices_with_only_name_platform_and_host(worlds):
    brain = Brain(plans=[plan("ssh Ubuntu"), leave_plan(), sufficient(1, 2)], respond={"intake": intake_ubuntu()})
    w = worlds(brain=brain)
    hop_run(w)
    intake = brain.of("intake")[0]["乗り込める機器"]
    assert list_lines(intake) == ["- Console1（Linux・シリアル）", "- Ubuntu（Linux・192.0.2.30）"] or list_lines(intake) == [
        "- Ubuntu（Linux・192.0.2.30）", "- Console1（Linux・シリアル）",
    ]
    first_step = brain.of("next_step")[0]["乗り込み"]
    assert sorted(list_lines(first_step)) == sorted(list_lines(intake))
    prompts = all_prompts(w)
    for leaked in (UBUNTU_USER, CREDENTIAL, JUMP, SECRET_FOLDER, SERIAL_PATH, "2222", "lab1", "198.51.100.5", "検証"):
        assert leaked not in prompts, leaked  # ユーザー名・認証情報・ポート・踏み台・フォルダの名前・許可の無い機器・シリアルのパスは届かない
    assert "- C1000" not in intake and "- C1000" not in first_step  # 今いる機器は入らない（「今いる機器：C1000」の1行は別）


def test_the_serial_device_shows_serial_instead_of_the_host(worlds):
    w = worlds(brain=Brain(plans=[sufficient(1, 2)], respond={"intake": intake_ubuntu("")}))
    w.run(ASK, device="C1000", hop=support_for())
    assert "- Console1（Linux・シリアル）" in w.brain.of("intake")[0]["乗り込める機器"]


def test_the_list_is_made_again_each_call_and_recorded_with_the_names(worlds):
    brain = Brain(plans=[plan("show logging"), sufficient(1, 2)], respond={"intake": intake_ubuntu("")})
    w = worlds(brain=brain)
    w.run(ASK, device="C1000", hop=support_for())
    rows = w.of("hop_devices_sent")
    assert [row["part"] for row in rows] == ["intake", "next_step", "next_step"]
    assert all(row["count"] == 2 and row["omitted"] == 0 and sorted(row["names"]) == ["Console1", "Ubuntu"] for row in rows)


def test_the_progress_says_how_many_devices_were_told_once(worlds):
    brain = Brain(plans=[plan("show logging"), sufficient(1, 2)], respond={"intake": intake_ubuntu("")})
    w = worlds(brain=brain)
    w.run(ASK, device="C1000", hop=support_for())
    told = [item for item in w.progress.of(pg.HopProgress) if item.phase == "devices"]
    assert len(told) == 1 and told[0].text == "乗り込める機器：2 台を AI に伝えました"


def test_zero_devices_are_told_too_and_the_block_is_not_made(worlds):
    HOLDER["make"] = lambda profile_id: DeviceList(
        roots=[Folder("本番", llm_profiles=model.LlmPermission(model.LIST_MODE, (profile_id,)))],
        devices=[make_device("C1000", ("本番",), host="192.0.2.10", hostname="C1000", platform="cisco-ios", username="netops")],
    )
    brain = Brain(plans=[plan("show logging"), sufficient(1, 2)], respond={"intake": intake_ubuntu("")})
    w = worlds(brain=brain)
    w.run(ASK, device="C1000", hop=support_for())
    assert "乗り込める機器" not in brain.of("intake")[0]
    assert [item.text for item in w.progress.of(pg.HopProgress) if item.phase == "devices"] == ["乗り込める機器：0 台を AI に伝えました"]
    assert w.of("hop_devices_sent")[0]["count"] == 0


def test_a_call_without_the_hop_support_gets_no_list_and_nothing_changes(worlds):
    brain = Brain(plans=[plan("show logging"), sufficient(1, 2)])
    w = worlds(brain=brain)
    outcome = w.run(ASK, device="C1000")
    assert outcome.exit_code == 0
    assert "乗り込める機器" not in brain.of("intake")[0] and all("乗り込み" not in block for block in brain.of("next_step"))
    assert w.of("hop_devices_sent") == [] and w.of("device_info_deferred") == []
    assert [item for item in w.progress.of(pg.HopProgress) if item.phase == "devices"] == []
    assert sent_commands(w.device)[:2] == list(NET_BASE_COMMANDS)  # 基本情報は今までどおり最初に打つ


# ---- 名前の突き合わせ ----


def test_a_name_that_is_not_in_the_list_is_treated_as_the_current_device(worlds):
    brain = Brain(plans=[plan("show logging"), sufficient(1, 2)], respond={"intake": intake_ubuntu("NoSuchHost")})
    w = worlds(brain=brain)
    outcome = w.run(ASK, device="C1000", hop=support_for())
    assert outcome.exit_code == 0
    assert w.of("intake_target_unknown")[0]["target"] == "NoSuchHost" and w.of("device_info_deferred") == []
    assert sent_commands(w.device)[:2] == list(NET_BASE_COMMANDS)  # 今の機器として、最初に基本情報を取る
    assert all("依頼の機器" not in block["乗り込み"] for block in brain.of("next_step"))


def test_the_current_devices_own_name_is_empty_too(worlds):
    brain = Brain(plans=[sufficient(1, 2)], respond={"intake": intake_ubuntu("C1000")})
    w = worlds(brain=brain)
    w.run(ASK, device="C1000", hop=support_for())
    assert w.of("intake_target_unknown")[0]["target"] == "C1000" and w.of("device_info_deferred") == []


def test_a_name_in_a_different_case_matches_the_one_device_in_the_list(worlds):
    brain = Brain(plans=[plan("ssh Ubuntu"), leave_plan(), sufficient(1, 2)], respond={"intake": intake_ubuntu("ubuntu")})
    w = worlds(brain=brain)
    hop_run(w)
    assert "依頼の機器：Ubuntu" in brain.of("next_step")[0]["乗り込み"]  # 一覧の名前に直る
    assert w.of("intake_target_unknown") == []


def test_similar_names_are_asked_with_the_names_of_the_list_and_the_answer_decides(worlds):
    HOLDER["make"] = lambda profile_id: DeviceList(
        roots=[Folder("本番", llm_profiles=model.LlmPermission(model.LIST_MODE, (profile_id,)))],
        devices=[
            make_device("C1000", ("本番",), host="192.0.2.10", hostname="C1000", platform="cisco-ios", username="netops"),
            make_device("web-01", ("本番",), host="192.0.2.31", hostname="web-01", platform="linux", username="u"),
            make_device("web-02", ("本番",), host="192.0.2.32", hostname="web-02", platform="linux", username="u"),
        ],
    )

    def respond(prompt: str) -> dict:
        sources = blocks_of(prompt)
        names = re.findall(r"^- (\S+)（", sources["乗り込める機器"], re.MULTILINE)
        if "利用者の答え" not in sources:
            return {"purpose": "", "conditions": [], "kind": "investigate", "target_device": "", "questions": [
                {"text": "どの web ですか？", "choices": [name for name in names if name.startswith("web")], "recommended": None}]}
        answer = [line for line in sources["利用者の答え"].splitlines() if line.startswith("答え")][-1].split("：", 1)[1]
        return {"purpose": f"機器 {answer} を調べる", "conditions": [f"{answer} の状態が分かる"], "kind": "investigate", "target_device": answer, "questions": []}

    human = FakeHuman(ai_answers=[(AiAnswer(choice=2),)])
    brain = Brain(plans=[sufficient(1)], respond={"intake": respond})
    w = worlds(brain=brain, human=human)
    w.run("web を調べて", device="C1000", hop=support_for())
    asked = human.ai_sets[0].questions[0]
    assert asked.choices == ("web-01", "web-02")  # 選択肢は、一覧の名前
    assert "依頼の機器：web-02" in brain.of("next_step")[0]["乗り込み"]


# ---- 上限 ----


def test_over_the_limit_the_rest_is_counted_and_the_requested_device_stays(worlds):
    def many(profile_id: str) -> DeviceList:
        devices = [make_device("C1000", ("本番",), host="192.0.2.10", hostname="C1000", platform="cisco-ios", username="netops")]
        devices += [make_device(f"srv-{number:02d}", ("本番",), host=f"192.0.2.{50 + number}", platform="linux", username="u") for number in range(1, 36)]
        return DeviceList(roots=[Folder("本番", llm_profiles=model.LlmPermission(model.LIST_MODE, (profile_id,)))], devices=devices)

    HOLDER["make"] = many
    brain = Brain(plans=[sufficient(1, 2)], respond={"intake": intake_ubuntu("srv-35")})
    w = worlds(brain=brain)
    w.run("srv-35 を調べて", device="C1000", hop=support_for())
    intake = brain.of("intake")[0]["乗り込める機器"]
    assert len(list_lines(intake)) == MAX_HOP_DEVICES == 30 and intake.endswith("ほかに 5 台")
    assert "- srv-35（Linux・192.0.2.85）" in intake and list_lines(intake)[0].startswith("- srv-35")  # 依頼に出てくる機器は先頭に残る
    row = w.of("hop_devices_sent")[0]
    assert row["count"] == 30 and row["omitted"] == 5 and row["names"][0] == "srv-35"
    assert [item.text for item in w.progress.of(pg.HopProgress) if item.phase == "devices"][0].startswith("乗り込める機器：30 台を AI に伝えました")


def _plain(name: str, host: str, platform: str = "linux", kind: str = "ssh"):
    return make_device(name, ("本番",), host=host, platform=platform, kind=kind)


def test_the_builder_cuts_by_characters_too_and_keeps_the_mentioned_device():
    devices = [_plain(f"{'long' * 20}-{number:02d}", "192.0.2.1") for number in range(30)] + [_plain("zeta", "192.0.2.2")]
    built = build_hop_devices(devices, current="x", ask="zeta を調べて", allowed=lambda device: True)
    assert built.names[0] == "zeta" and built.omitted > 0 and len(built.devices) + built.omitted == 31
    assert sum(len(f"- {item.name}（{item.platform}・{item.host}）\n") for item in built.devices) <= MAX_HOP_DEVICES_CHARS


def test_the_builder_orders_by_the_mention_then_by_name_and_drops_the_current_and_the_denied():
    devices = [_plain("b-host", "192.0.2.3"), _plain("A-host", "192.0.2.4"), _plain("cur", "192.0.2.5"), _plain("denied", "192.0.2.6"), _plain("c-host", "192.0.2.7", "cisco-ios")]
    built = build_hop_devices(devices, current="CUR", ask="C-HOST を見て", allowed=lambda device: device.name != "denied")
    assert built.names == ("c-host", "A-host", "b-host") and built.omitted == 0
    assert built.devices[0].platform == "Cisco IOS" and built.devices[1].platform == "Linux"


def test_the_builder_matches_the_host_in_the_ask_too_and_shows_serial_without_the_host():
    devices = [_plain("aaa", "192.0.2.9"), _plain("zzz", "192.0.2.8"), _plain("ser", "/dev/ttyS0", kind="serial")]
    built = build_hop_devices(devices, current="x", ask="192.0.2.8 を見て", allowed=lambda device: True)
    assert built.names == ("zzz", "aaa", "ser") and built.devices[2].host == "シリアル"


# ---- 役割ごとの送り先 ----


def test_a_role_destination_the_folder_does_not_allow_removes_the_device_from_that_part(tmp_path, monkeypatch):
    """依頼の整理（fast）は FAST のプロファイルへ送る。そのフォルダが FAST を許していない機器は、依頼の整理の一覧に入らない（次の一手は主なので入る）。"""

    def devices(ids):  # noqa: ANN001, ANN202
        both = Folder("両方", llm_profiles=model.LlmPermission(model.LIST_MODE, ids))
        only_main = Folder("主だけ", llm_profiles=model.LlmPermission(model.LIST_MODE, (roles_support.MAIN,)))
        return DeviceList(
            roots=[both, only_main],
            devices=[
                make_device("core1", ("両方",), host="192.0.2.11", hostname="core-sw01.example.local", platform="linux"),
                make_device("db01", ("両方",), host="192.0.2.30", hostname="db01", platform="linux"),
                make_device("web02", ("主だけ",), host="192.0.2.32", hostname="web02", platform="linux"),
            ],
        )

    monkeypatch.setattr(roles_support, "devices_allowing", devices)
    rig = roles_support.role_world(tmp_path, roles=LlmRoles(fast_profile=roles_support.FAST_ID))
    try:
        rig.world.run(hop=support_for())
        intake = next(item for item in rig.world.brain.of("intake"))["乗り込める機器"]
        assert list_lines(intake) == ["- db01（Linux・192.0.2.30）"]
        first_step = rig.world.brain.of("next_step")[0]["乗り込み"]
        assert list_lines(first_step) == ["- db01（Linux・192.0.2.30）", "- web02（Linux・192.0.2.32）"]
        assert rig.world.of("hop_devices_sent")[0]["names"] == ["db01"]
    finally:
        rig.world.device.close()


# ---- 乗り込まずに元の機器で調べた ----


def test_without_hopping_the_source_base_info_is_taken_just_before_the_first_investigating_command(worlds):
    brain = Brain(plans=[plan("show logging"), sufficient(1, 2)], respond={"intake": intake_ubuntu()})
    w = worlds(brain=brain)
    outcome = w.run(ASK, device="C1000", hop=support_for())
    assert outcome.exit_code == 0
    assert sent_commands(w.device) == [*NET_BASE_COMMANDS, "show logging"]  # 元の基本情報 → 調べるコマンド（terminal length 0 が先なので、出力が止まらない）
    assert [row["device"] for row in w.of("device_info_collected")] == ["C1000"]
    assert w.of("device_info_deferred")[0]["target"] == "Ubuntu"


def test_a_hop_command_does_not_trigger_the_deferred_base_info_but_the_next_command_at_the_destination_does(worlds):
    brain = Brain(plans=[plan("ssh Ubuntu"), plan("lscpu"), leave_plan(), sufficient(1, 2)], respond={"intake": intake_ubuntu()})
    w = worlds(brain=brain)
    hop_run(w)
    kinds = w.kinds()
    assert kinds.index("device_info_deferred") < kinds.index("hop_entered") < kinds.index("device_info_collected")
