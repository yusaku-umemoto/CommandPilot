"""バグ調査（2026-12-09）の回帰テスト：コマンドの終わりの見張り（completion/watch.py）の時間が、出力の長さの2乗になった。

文字が届くたびに、受け取った全部の照合の写し（エスケープ列を除き、上書きを当て、末尾の割り込みの行を除いたもの）を
作り直していた。直したあとは届いた分だけを読む。照合の結果（いつ終わりと決めるか）は1つも変えない。

- 写しの最後の行と改行の有無が、受け取った全部から作り直したものと、どの塊の分け方でも同じ
- 見張りの判定・画面へ渡す文字・最後の行が、直す前の作り方（全部を作り直す）と、一括・1文字ずつ・ランダムな塊で同じ
- 大きさを4倍にしても、時間がおよそ4倍（2乗なら16倍）

値はすべて架空。
"""

from __future__ import annotations

import random
import re
import time

import pytest

from commandpilot.terminal.completion import defaults
from commandpilot.terminal.completion.prompt import learn_prompt
from commandpilot.terminal.completion.prompt_track import reception_copy
from commandpilot.terminal.completion.watch import CommandWatch, _ReceptionTail, prepare_command
from commandpilot.terminal.normalize import last_line

ESC = "\x1b"
IOS = learn_prompt("core-sw01#")
BASH = learn_prompt("user@web01:~$")
MARKER_ID = "1a2b3c4d"
DEFAULT_INTERRUPT = re.compile(defaults.INTERRUPT_PATTERN)

# 塊の境目で切れやすい部品（エスケープ列・上書き・割り込みの行・プロンプト・ページャ・合図）
PIECES = (
    "a", "b", "x", " ", "\t", "0", "1", ";", "?", "[", "]", "\\", "m", "h", "l", "%", "#", "$", ">", ":",
    "\n", "\r", "\r\n", "\x08", "\x07", "\x00",
    ESC, ESC + "[", ESC + "[1m", ESC + "[0m", ESC + "[?1049h", ESC + "[?1049l", ESC + "[1;3 q", ESC + "[1 2m",
    ESC + "]", ESC + "]0;title" + "\x07", ESC + "]0;ti\ntle" + ESC + "\\", ESC + "]2;" , ESC + ESC + "[K",
    ESC + "(B", ESC + "M", ESC + "=", ESC + "\\",
    "core-sw01#", "core-sw01(config)#", "core-sw01>", "core-sw02#", "user@web01:~$ ", "user@web01:/tmp$",
    "Password:", " --More-- ", "--More--", "(END)", ":", "Continue? [y/N]",
    "%LINK-3-UPDOWN: Interface Gi0/1, changed state to up", "%SYS-5-CONFIG_I: Configured",
    "show version", "Cisco IOS Software, Version 15.2",
    f"{ESC}]7701;commandpilot-end;{MARKER_ID};0\x07", f"{ESC}]7701;commandpilot-end;deadbeef;1\x07",
    f"{ESC}]7701;commandpilot-end;{MARKER_ID[:4]}",
)


def _random_text(rng: random.Random, count: int) -> str:
    return "".join(rng.choice(PIECES) for _ in range(count))


def _split(text: str, how: str, rng: random.Random) -> list[str]:
    if how == "whole":
        return [text]
    if how == "bytes":
        return list(text)
    chunks: list[str] = []
    index = 0
    while index < len(text):
        size = rng.choice((1, 1, 2, 3, 5, 8, 13, 40))
        chunks.append(text[index : index + size])
        index += size
    return chunks


# ---- 写しの最後の行：作り直したものと同じ

@pytest.mark.parametrize(
    "pattern",
    [DEFAULT_INTERRUPT, None, re.compile(r"^$|^%"), re.compile(""), re.compile(r"x\Z")],
    ids=["default", "none", "empty_or_percent", "matches_everything", "ends_with_x"],
)
def test_the_tail_is_the_same_as_rebuilding_the_whole_copy(pattern):
    rng = random.Random(20261209)
    for _ in range(300):
        text = _random_text(rng, rng.randint(0, 60))
        for how in ("whole", "bytes", "random"):
            tail = _ReceptionTail(pattern)
            received = ""
            for chunk in _split(text, how, rng):
                tail.feed(chunk)
                received += chunk
                copy = reception_copy(received, pattern)
                assert tail.tail() == ("\n" in copy, last_line(copy)), (text, how, received)


def test_a_long_osc_split_anywhere_is_dropped_like_the_whole_copy():
    # OSC の中は持ち越さない（中身を持たない）。ESC と \ が2つの塊に分かれても、終わりを見つける
    text = "out\r\n" + ESC + "]0;" + "t" * 5000 + ESC + "\\" + "core-sw01#"
    for cut in (3, 7, 5008, 5009, 5010, len(text) - 1):
        tail = _ReceptionTail(DEFAULT_INTERRUPT)
        tail.feed(text[:cut])
        tail.feed(text[cut:])
        assert tail.tail() == (True, "core-sw01#")


# ---- 見張りの判定：直す前の作り方と同じ

class _RebuildTail:
    """直す前の作り方の控え：届くたびに、受け取った全部から照合の写しを作り直す。"""

    def __init__(self, pattern: re.Pattern[str] | None) -> None:
        self._pattern = pattern
        self._received = ""

    def feed(self, chunk: str) -> None:
        self._received += chunk

    def tail(self) -> tuple[bool, str]:
        copy = reception_copy(self._received, self._pattern)
        return "\n" in copy, last_line(copy)


def _watch(kind: str, rebuild: bool) -> CommandWatch:
    if kind == "marked":
        watch = CommandWatch(prepare_command("ls -l", id_factory=lambda: MARKER_ID), state=BASH, started_at=0.0)
    elif kind == "shell_change":
        watch = CommandWatch(prepare_command("sudo -i"), state=BASH, started_at=0.0)
    elif kind == "renamed":
        watch = CommandWatch(prepare_command("hostname core-sw02", use_marker=False), state=IOS, started_at=0.0,
                             planned_renames=("core-sw02",))
    elif kind == "settle_only":
        watch = CommandWatch(prepare_command("show run", use_marker=False), state=IOS, started_at=0.0,
                             settle_only=True)
    else:
        watch = CommandWatch(prepare_command("show run", use_marker=False), state=IOS, started_at=0.0)
    if rebuild:
        watch._tail = _RebuildTail(watch._pattern)
    return watch


def _run(watch: CommandWatch, chunks: list[str], rng: random.Random, checks: bool = True) -> list[object]:
    seen: list[object] = []
    now = 0.0
    for chunk in chunks:
        now += 0.1
        result = watch.receive(chunk, now)
        seen.append(("receive", result, watch.last_line(), watch.done))
        roll = rng.random() if checks else 1.0
        if roll < 0.2:
            seen.append(("check", watch.check(now + defaults.STALL_SECONDS + 0.5)))
        elif roll < 0.25:
            seen.append(("check", watch.check(now + defaults.LONG_STALL_SECONDS)))
    seen.append(("end", watch.check(now + defaults.STALL_SECONDS), watch.flush(), watch.state, watch.pager_stats))
    return seen


@pytest.mark.parametrize("kind", ["plain", "marked", "shell_change", "renamed", "settle_only"])
def test_the_verdicts_are_the_same_as_before_the_fix(kind):
    rng = random.Random(f"watch-{kind}")
    for _ in range(150):
        text = "show run\r\n" + _random_text(rng, rng.randint(0, 50))
        for how in ("whole", "bytes", "random"):
            chunks = _split(text, how, rng)
            seed = rng.random()  # check の時刻を、両方で同じにする
            before = _run(_watch(kind, rebuild=True), chunks, random.Random(seed))
            after = _run(_watch(kind, rebuild=False), chunks, random.Random(seed))
            assert after == before, (text, how)


def test_a_prompt_split_across_chunks_still_finishes_the_same_way():
    for cut in range(1, len("core-sw01#")):
        chunks = ["show run\r\nline\r\n", "core-sw01#"[:cut], "core-sw01#"[cut:]]
        before = _run(_watch("plain", rebuild=True), chunks, random.Random(1), checks=False)
        after = _run(_watch("plain", rebuild=False), chunks, random.Random(1), checks=False)
        assert after == before
        verdicts = [entry[1].verdict for entry in after if entry[0] == "receive"]
        assert verdicts[:2] == [None, None]  # プロンプトの途中では終わりにしない
        assert verdicts[2] is not None and verdicts[2].kind == "finished"


# ---- 速さ：大きさを4倍にしても、時間はおよそ4倍

def _feed_time(size: int) -> float:
    line = "interface GigabitEthernet0/1 description " + ESC + "[1mlink" + ESC + "[0m\r\n"
    data = (line * (size // len(line) + 1))[:size]
    best = float("inf")
    for _ in range(3):
        watch = _watch("plain", rebuild=False)
        start = time.perf_counter()
        for index in range(0, len(data), 256):
            watch.receive(data[index : index + 256], 0.0)
        best = min(best, time.perf_counter() - start)
        assert not watch.done
    return best


def test_receiving_four_times_more_takes_about_four_times_longer():
    small = _feed_time(200_000)
    large = _feed_time(800_000)
    assert large < small * 10, (small, large)  # 2乗なら16倍
