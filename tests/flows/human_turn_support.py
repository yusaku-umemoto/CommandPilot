"""人の番（REQ-92）の試験の道具：端末ログの書き手（``TerminalLogWriter``）を直接動かし、リモートのシェル（bash の行編集）の返事を真似る。

時計と、2秒の間を測る時計は差し替える（本当には待たない）。値はすべて架空。
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from commandpilot.flows import human_hop
from commandpilot.flows import human_turn as ht
from commandpilot.safety.classify import Mark, classify, load_rules
from commandpilot.terminal.logs.logger import LogFilesInfo
from commandpilot.terminal.sendport import AI, KEYS, PASTE, REGISTERED
from tests.terminal.logs.helpers import Rig

HASH = "$6$fakesalt$FAKEHASHVALUEabcdef"  # /etc/shadow の中身（架空）
SHADOW = f"root:{HASH}:19000:0:99999:7:::"
ESC = "\x1b"
LEFT, RIGHT, UP, DOWN, HOME, END, DELETE = (f"{ESC}[D", f"{ESC}[C", f"{ESC}[A", f"{ESC}[B", f"{ESC}[H", f"{ESC}[F", f"{ESC}[3~")
CTRL_R = "\x12"
BACKSPACE = "\x7f"
TAB = "\t"

_RULES = load_rules("linux")


def allowed_of(command: str) -> tuple[bool, str]:
    """送信ゲートと同じ分類で、秘密のファイルの印があれば渡さない。"""
    if classify(command, rules=_RULES).has(Mark.SECRET_FILE):
        return False, "秘密ファイルのフラグがあるため"
    return True, ""


def is_hop(command: str) -> bool:
    return human_hop.is_hop(command, "linux")


class Readline:
    """bash の行編集の真似（打った文字 → 機器が返す文字）。実行された行は ``executed`` に入る。"""

    def __init__(self, prompt: str, completions: dict[str, str]) -> None:
        self.prompt = prompt
        self.completions = completions
        self.buf: list[str] = []
        self.pos = 0
        self.history: list[str] = []
        self.hist_index: int | None = None
        self.searching = False
        self.search = ""
        self.executed: list[str] = []

    def _redraw(self) -> str:
        return "\r" + self.prompt + "".join(self.buf) + f"{ESC}[K" + "\b" * (len(self.buf) - self.pos)

    def _finish(self, line: str) -> str:
        self.executed.append(line)
        self.history.append(line)
        self.buf, self.pos, self.hist_index = [], 0, None
        return "\r\n"

    def _found(self) -> str:
        return next((item for item in reversed(self.history) if self.search and self.search in item), "")

    def process(self, keys: str) -> str:
        echo: list[str] = []
        index = 0
        while index < len(keys):
            char = keys[index]
            index += 1
            if self.searching:
                if char == "\r":
                    self.searching = False
                    line = self._found()
                    echo.append(f"\r{ESC}[K{self.prompt}{line}")
                    echo.append(self._finish(line))
                elif char == BACKSPACE:
                    self.search = self.search[:-1]
                    echo.append(f"\r{ESC}[K(reverse-i-search)`{self.search}': {self._found()}")
                else:
                    self.search += char
                    echo.append(f"\r{ESC}[K(reverse-i-search)`{self.search}': {self._found()}")
                continue
            if char == CTRL_R:
                self.searching, self.search = True, ""
                echo.append(f"\r{ESC}[K(reverse-i-search)`': ")
            elif char == "\r":
                echo.append(self._finish("".join(self.buf)))
            elif char == BACKSPACE:
                if self.pos:
                    del self.buf[self.pos - 1]
                    self.pos -= 1
                    echo.append("\b \b" if self.pos == len(self.buf) else self._redraw())
            elif char == TAB:
                typed = "".join(self.buf)
                full = self.completions.get(typed)
                if full is None:
                    echo.append("\x07")
                else:
                    echo.append(full[len(typed) :])
                    self.buf, self.pos = list(full), len(full)
            elif char == ESC:
                key = keys[index : index + 2]
                if key == "[D":
                    index += 2
                    if self.pos:
                        self.pos -= 1
                        echo.append("\b")
                elif key == "[C":
                    index += 2
                    if self.pos < len(self.buf):
                        echo.append(self.buf[self.pos])
                        self.pos += 1
                elif key == "[A":
                    index += 2
                    if self.history:
                        self.hist_index = len(self.history) - 1 if self.hist_index is None else max(0, self.hist_index - 1)
                        self.buf = list(self.history[self.hist_index])
                        self.pos = len(self.buf)
                        echo.append(self._redraw())
                elif key == "[H":
                    index += 2
                    self.pos = 0
                    echo.append(self._redraw())
                elif key == "[F":
                    index += 2
                    self.pos = len(self.buf)
                    echo.append(self._redraw())
            else:
                self.buf.insert(self.pos, char)
                self.pos += 1
                echo.append(char if self.pos == len(self.buf) else self._redraw())
        return "".join(echo)


class Term:
    """端末ログの書き手と、リモートのシェル。``cmd`` は1行を打って出力を返す。``type``・``pause`` で打ち方を細かく決める。"""

    def __init__(self, tmp_path: Path, *, timestamps: bool = True, plain: bool = True, host: str = "web01", completions: dict[str, str] | None = None) -> None:
        self.rig = Rig(tmp_path, timestamps=timestamps, plain=plain)
        self.writer = self.rig.writer
        self.prompt = f"user@{host}:~$ "
        self.shell = Readline(self.prompt, completions or {})
        self.feed(f"Last login: Fri Dec  4 09:00:00\r\n{self.prompt}")

    # --- 機器からの文字 ---
    def feed(self, text: str) -> None:
        self.writer.receive(text, self.writer.received_chars)

    def run(self, output: str = "", *, prompt: str | None = None) -> None:
        """実行された行の出力とプロンプトを返す。"""
        if output:
            self.feed(output + "\r\n")
        self.feed(prompt if prompt is not None else self.prompt)

    # --- 打つ ---
    def type(self, keys: str, source: str = KEYS) -> None:
        self.writer.sent(source, keys)
        self.feed(self.shell.process(keys))

    def manual(self, keys: str, echo: str, source: str = KEYS) -> None:
        """シェルの行編集を通さずに、打った文字と機器の返事を決める。"""
        self.writer.sent(source, keys)
        self.feed(echo)

    def cmd(self, command: str, output: str = "", *, source: str = KEYS) -> None:
        self.type(command + "\r", source)
        self.run(output)

    def pause(self, seconds: float = 3.0) -> None:
        self.rig.mono.advance(seconds)
        self.writer.tick()

    def ai(self, text: str) -> None:
        self.writer.sent(AI, text)

    def paste(self, command: str, output: str = "") -> None:
        self.type(command + "\r", PASTE)
        self.run(output)

    def registered(self, command: str, output: str = "") -> None:
        self.writer.sent(REGISTERED, command + "\r", name="sample")
        self.feed(self.shell.process(command + "\r"))
        self.run(output)

    # --- 読む ---
    def info(self) -> LogFilesInfo:
        writer = self.writer
        assert writer.raw_path is not None and writer.events_path is not None
        return LogFilesInfo(writer.raw_path, writer.events_path, writer.raw_path.stat().st_size, writer.events_path.stat().st_size, writer.state, writer.received_chars)

    def snapshot(self) -> ht.LogSnapshot:
        return ht.snapshot_logs(self.info())

    def read(self, before: ht.LogSnapshot, **options) -> ht.HumanTurnResult:
        options.setdefault("mask", lambda text: text)
        options.setdefault("cut", lambda text: text)
        options.setdefault("allowed_of", allowed_of)
        options.setdefault("is_hop", is_hop)
        return ht.read_human_turn(before, self.info(), **options)


def everything(result: ht.HumanTurnResult) -> str:
    """LLM に渡す事実のすべての文字（事実の文・印・注記・理由）。"""
    parts = [f"{fact.statement}\n{fact.command}" for fact in result.facts]
    parts.extend(result.notes)
    parts.extend(result.reasons)
    return "\n".join(parts)


def handed_text(result: ht.HumanTurnResult) -> str:
    return "\n".join(fact.statement for fact in result.facts if fact.handed)


OPTIONS: list[tuple[bool, bool]] = [(True, True), (False, True), (True, False), (False, False)]  # (時刻あり・なし)×(見えたとおりの形・元のままの形)
Reader = Callable[[Term], ht.HumanTurnResult]
