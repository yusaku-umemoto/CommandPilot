"""プロンプトの見分けと、ログの区切り（REQ-07）。"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

import commandpilot.tools.logs as logs_package
from commandpilot.tools.logs import (
    KIND_CHUNK,
    KIND_COMMAND,
    detect_prompts,
    load_logs,
    match_prompt,
    split_segments,
)

LOGS = Path(__file__).resolve().parent.parent / "fixtures" / "logs"
ALL_FIXTURES = sorted(p for p in LOGS.glob("*.log"))


def segments_of(name: str, chunk_lines: int = 200):
    return split_segments(load_logs([LOGS / name]), chunk_lines)


def summary(segments):
    return [(s.kind, s.heading, s.first_line, s.last_line) for s in segments]


# --- プロンプトの規則 ---


@pytest.mark.parametrize(
    "text, prompt, command",
    [
        ("user@web01:~$ ls -l", "user@web01:~$", "ls -l"),
        ("root@web01:/etc# cat hosts", "root@web01:/etc#", "cat hosts"),
        ("user@core01> show route", "user@core01>", "show route"),
        ("edge-rt01#", "edge-rt01#", ""),
        ("edge-rt01(config-if)# shutdown", "edge-rt01(config-if)#", "shutdown"),
        ("[admin@db01 ~]$ systemctl status mariadb", "[admin@db01 ~]$", "systemctl status mariadb"),
        ("[root@db01 /etc]#", "[root@db01 /etc]#", ""),
    ],
)
def test_match_prompt_accepts(text: str, prompt: str, command: str):
    found = match_prompt(text)
    assert found is not None
    assert (found.prompt, found.command) == (prompt, command)


@pytest.mark.parametrize(
    "text",
    [
        "*> 203.0.113.0/24   192.0.2.1   0 65001 i",  # BGP の表
        "B>* 192.0.2.0/24 [20/0] via 198.51.100.1",  # FRR の経路表
        "> to 198.51.100.1 via ge-0/0/0.0",  # Juniper の経路
        "$ ls",  # 印の前が無い
        "# comment",
        "a$ ls",  # 印の前が1文字
        "!!$ ls",  # 英数字を含まない
        ("x" * 65) + "$ ls",  # 印の前が64文字を超える
        "  user@web01:~$ ls",  # 行頭が空白
        "[core-sw01]interface GigabitEthernet0/0/1",  # 最後が印でない形
        "plain output line",
        "",
        "[error] something # not a prompt",
    ],
)
def test_match_prompt_rejects(text: str):
    assert match_prompt(text) is None


def test_prefix_of_64_chars_is_accepted_and_65_is_not():
    assert match_prompt(("x" * 64) + "$ ls") is not None
    assert match_prompt(("x" * 65) + "$ ls") is None
    assert match_prompt("ab$ ls") is not None  # 2文字


def test_attached_form_needs_the_same_device_twice():
    assert detect_prompts(["edge-rt01#show version"]) == (None,)
    once = detect_prompts(["edge-rt01#show version", "some output"])
    assert once == (None, None)
    twice = detect_prompts(["edge-rt01#show version", "output", "edge-rt01#show clock"])
    assert twice[0] is not None and twice[2] is not None
    assert (twice[0].command, twice[2].command) == ("show version", "show clock")
    assert twice[0].form == "attached"


def test_attached_form_is_counted_together_with_spaced_form():
    found = detect_prompts(["edge-rt01#show version", "x", "edge-rt01#"])
    assert found[0] is not None and found[0].command == "show version"
    assert found[2] is not None and found[2].command == ""


def test_attached_form_counts_device_without_mode_name():
    found = detect_prompts(["edge-rt01(config)#interface Gi0/1", "edge-rt01(config-if)#end"])
    assert found[0] is not None and found[1] is not None
    assert found[0].device == "edge-rt01" == found[1].device
    assert found[0].prompt == "edge-rt01(config)#"


def test_different_devices_are_not_counted_together():
    assert detect_prompts(["aa-rt01#show a", "bb-rt02#show b"]) == (None, None)


# --- Linux ---


def test_linux_segments_use_command_as_heading_and_ranges_match():
    segs = segments_of("linux_teraterm_stamped.log")
    assert summary(segs) == [
        (KIND_CHUNK, "linux_teraterm_stamped.log 1〜1行目", 1, 1),
        (KIND_COMMAND, "uptime", 2, 3),
        (KIND_COMMAND, "tail -n 2 /var/log/nginx/error.log", 4, 6),
        (KIND_COMMAND, "echo 日本語のテスト", 7, 9),
        (KIND_COMMAND, "df -h /var", 10, 13),
    ]
    uptime = segs[1]
    assert uptime.command == "uptime" and uptime.prompt == "user@web01:~$"
    assert uptime.source == "linux_teraterm_stamped.log" and uptime.file_index == 1
    assert [line.line_no for line in uptime.lines] == [2, 3]
    assert uptime.output == " 09:30:02 up 12 days,  3:04,  1 user,  load average: 0.10, 0.12, 0.09"
    assert segs[2].output.splitlines()[0].startswith("2026/11/15 09:29:58 [error] 1234#0")


def test_empty_prompt_line_is_attached_to_the_previous_segment():
    segs = segments_of("linux_teraterm_stamped.log")
    echo = segs[3]
    assert [line.line_no for line in echo.lines] == [7, 8, 9]  # 9 行目は何も打たない行
    assert echo.output == "日本語のテスト\nuser@web01:~$"
    assert not any(s.command == "" for s in segs)  # 空のコマンドの区切りはない


def test_intro_lines_become_the_first_chunk():
    segs = segments_of("linux_teraterm_stamped.log")
    assert segs[0].kind == KIND_CHUNK
    assert segs[0].prompt is None and segs[0].command is None
    assert segs[0].output == "Last login: Sun Nov 15 09:00:00 2026 from 192.0.2.10"


# --- ネットワーク機器・RHEL 系 ---


def test_cisco_segments_including_config_mode():
    assert summary(segments_of("cisco_plain.log")) == [
        (KIND_CHUNK, "cisco_plain.log 1〜2行目", 1, 2),
        (KIND_COMMAND, "enable", 3, 4),
        (KIND_COMMAND, "show ip bgp", 5, 8),
        (KIND_COMMAND, "configure terminal", 9, 10),
        (KIND_COMMAND, "interface GigabitEthernet0/1", 11, 11),
        (KIND_COMMAND, "description uplink to 192.0.2.1", 12, 12),
        (KIND_COMMAND, "end", 13, 14),
        (KIND_COMMAND, "show version", 15, 18),
    ]


def test_cisco_bgp_table_lines_do_not_split():
    segs = segments_of("cisco_plain.log")
    bgp = next(s for s in segs if s.command == "show ip bgp")
    texts = [line.text for line in bgp.lines]
    assert any(t.startswith("*> 203.0.113.0/24") for t in texts)
    assert any(t.startswith("*> 198.51.100.0/24") for t in texts)
    assert (bgp.first_line, bgp.last_line) == (5, 8)


def test_huawei_segments_and_system_view_lines_stay_in_output():
    segs = segments_of("huawei_plain.log")
    assert summary(segs) == [
        (KIND_COMMAND, "display version", 1, 2),
        (KIND_COMMAND, "display ip interface brief", 3, 5),
        (KIND_COMMAND, "system-view", 6, 10),
        (KIND_COMMAND, "display current-configuration", 11, 15),
    ]
    assert segs[2].prompt == "<core-sw01>"
    assert "[core-sw01]interface GigabitEthernet0/0/1" in segs[2].output  # 見分けない形は出力に残る


def test_juniper_segments_do_not_split_on_route_lines():
    segs = segments_of("juniper_bom.log")
    assert summary(segs) == [
        (KIND_CHUNK, "juniper_bom.log 1〜1行目", 1, 1),
        (KIND_COMMAND, "show route", 2, 11),
        (KIND_COMMAND, "show interfaces terse | match ge-0/0/0", 12, 14),
    ]
    assert "> to 192.0.2.1 via ge-0/0/0.0" in segs[1].output


def test_rhel_bracket_prompt_segments():
    segs = segments_of("rhel_sjis.log")
    assert summary(segs) == [
        (KIND_CHUNK, "rhel_sjis.log 1〜1行目", 1, 1),
        (KIND_COMMAND, "systemctl status mariadb", 2, 4),
        (KIND_COMMAND, "echo ①㈱", 5, 7),
    ]
    assert segs[1].prompt == "[admin@db01 ~]$"
    assert segs[2].output == "①㈱\n[admin@db01 ~]$"


def test_attached_form_seen_once_does_not_split():
    segs = segments_of("attached_once.log")
    assert summary(segs) == [(KIND_CHUNK, "attached_once.log 1〜2行目", 1, 2)]


# --- 区切れないログの塊 ---


def test_log_without_prompts_becomes_200_line_chunks():
    segs = segments_of("syslog_no_prompt.log")
    assert summary(segs) == [
        (KIND_CHUNK, "syslog_no_prompt.log 1〜200行目", 1, 200),
        (KIND_CHUNK, "syslog_no_prompt.log 201〜400行目", 201, 400),
        (KIND_CHUNK, "syslog_no_prompt.log 401〜450行目", 401, 450),
    ]
    assert len(segs[0].lines) == 200 and len(segs[2].lines) == 50
    assert all(s.command is None and s.prompt is None for s in segs)
    assert segs[2].output.splitlines()[0].endswith("(line 401)")


def test_chunk_size_can_be_changed():
    segs = segments_of("syslog_no_prompt.log", chunk_lines=100)
    assert len(segs) == 5
    assert segs[0].heading == "syslog_no_prompt.log 1〜100行目"
    assert segs[4].last_line == 450


def test_chunk_size_must_be_positive():
    with pytest.raises(ValueError):
        segments_of("syslog_no_prompt.log", chunk_lines=0)


def test_long_command_output_is_not_cut(tmp_path: Path):
    path = tmp_path / "long.log"
    body = [f"line {i}" for i in range(500)]
    path.write_text("\n".join(["user@web01:~$ cat big.txt", *body, "user@web01:~$ uptime", "up"]) + "\n", encoding="utf-8")
    segs = split_segments(load_logs([path]))
    assert [s.kind for s in segs] == [KIND_COMMAND, KIND_COMMAND]
    assert (segs[0].first_line, segs[0].last_line) == (1, 501)
    assert segs[0].output.splitlines() == body
    assert segs[1].heading == "uptime"


def test_prompt_line_with_no_command_before_the_first_command_goes_to_the_chunk(tmp_path: Path):
    path = tmp_path / "start.log"
    path.write_text("user@web01:~$ \nuser@web01:~$ ls\nfile\n", encoding="utf-8")
    segs = split_segments(load_logs([path]))
    assert summary(segs) == [
        (KIND_CHUNK, "start.log 1〜1行目", 1, 1),
        (KIND_COMMAND, "ls", 2, 3),
    ]


# --- どの行も、ちょうど1つの区切りに入る ---


@pytest.mark.parametrize("path", ALL_FIXTURES, ids=lambda p: p.name)
def test_segments_cover_every_line_exactly_once(path: Path):
    logs = load_logs([path])
    segs = split_segments(logs)
    joined = [line for s in segs for line in s.lines]
    assert joined == list(logs.lines)
    for s in segs:
        assert s.lines[0].line_no == s.first_line and s.lines[-1].line_no == s.last_line
        assert {line.source for line in s.lines} == {s.source}
        assert [line.line_no for line in s.lines] == list(range(s.first_line, s.last_line + 1))


def test_segments_do_not_cross_files():
    logs = load_logs([LOGS / "join_a_0930.log", LOGS / "join_b_0900.log", LOGS / "join_plain.log"])
    segs = split_segments(logs)
    assert len({line.file_index for s in segs for line in s.lines}) == 3
    for s in segs:
        assert len({line.file_index for line in s.lines}) == 1
    assert [line for s in segs for line in s.lines] == list(logs.lines)
    # 先頭のファイルの最後の区切りに、次のファイルの行は入らない
    last_of_a = [s for s in segs if s.file_index == 1][-1]
    assert last_of_a.source == "join_a_0930.log"


def test_segment_output_can_be_given_to_the_part_as_command_and_output():
    seg = segments_of("linux_teraterm_stamped.log")[1]
    assert (seg.heading, seg.output) == ("uptime", " 09:30:02 up 12 days,  3:04,  1 user,  load average: 0.10, 0.12, 0.09")


# --- 依存の向き ---


def test_logs_package_imports_no_other_commandpilot_folder():
    package_dir = Path(logs_package.__file__).parent
    allowed = "commandpilot.tools.logs"
    for source in sorted(package_dir.glob("*.py")):
        tree = ast.parse(source.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            names: list[str] = []
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                assert node.level == 0, f"{source.name}: 相対 import は使わない"
                names = [node.module]
            for name in names:
                if name == "commandpilot" or name.startswith("commandpilot."):
                    assert name == allowed or name.startswith(allowed + "."), f"{source.name}: {name}"
