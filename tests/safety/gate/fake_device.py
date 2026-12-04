"""送信ゲートの「実際に送る処理」のテスト用の偽の端末（REQ-42）。値はすべて架空（アドレスは 192.0.2.0/24）。

本物のセッション・見えない画面に、今の試験の偽のリンク（``tests/terminal/fakes.py``）をつなぎ、機器の代わりに決めた出力と目印の合図で答える。
送られた行（Enter まで）ごとに、次の順で返す：エコー（打った文字）→ 出力 → 終わりの合図（目印の番号つき）→ プロンプト。
ページャ・パスワード・確認の質問・切断・書き込みの止まりも出せる。

使い方::

    device = FakeDevice()
    device.script("show version", output="Version 1.0\\r\\n")        # 終了コード0
    device.script("grep x f", output="", exit_code=1)
    link = device.gate_link   # GateLink（AI の番は run_step が取る）
"""

from __future__ import annotations

import re
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from commandpilot.safety.gate.link import GateLink
from commandpilot.terminal.screen import ScreenModel
from commandpilot.terminal.session import RECEIVER_SCREEN_MODEL
from tests.terminal.fakes import FakeLink, make_session, wait_until

_MARKER = re.compile(r"printf '\\033\]7701;commandpilot-end;([0-9a-fA-F]+);%d\\007' \$\?")
# REQ-63：AI 用のシェル（まっさらな sh）の立ち上げの文・確かめの文・exit（偽の機器が、本物の sh のまねで答える）
_LAUNCH = re.compile(r"^(?:'exec' )?'(/usr/bin/env|/bin/env)' .*'CP_NONCE=([0-9a-f]{8})' 'PS1=(CPSH[0-9a-f]{8})\$ ' '/bin/sh' '-i'$")
_CHECK_MARK = "CP_ OK"


def signal(marker_id: str, code: int) -> str:
    return f"\x1b]7701;commandpilot-end;{marker_id};{code}\x07"


@dataclass
class Behavior:
    """1つのコマンドへの答え。``chunks`` があれば、出力はその塊を順に返す（合図とプロンプトは足さない）。"""

    output: str = ""
    exit_code: int = 0
    prompt: str | None = None  # 終わったあとのプロンプト（None なら今のプロンプト）
    marker: bool = True  # 目印の合図を返すか（False なら返さず、プロンプトだけ戻る）
    chunks: list[str] | None = None  # 返す塊（決めると、output・合図・プロンプトは使わない）
    echo: bool = True
    pages: list[str] | None = None  # ページャ：1ページずつ。Space で次のページ、q で打ち切り（最後のページのあとに合図とプロンプトを返す）
    pager_mark: str = " --More-- "  # ページの終わりに出す表示
    hold: bool = False  # ページが1つでも、キーを待つ（(END) の表示など）
    handler: Callable[[FakeDevice, str, str | None], None] | None = None  # 決めると、これが答える（機器, 受け取った行, 目印の番号）


class DeviceLink(FakeLink):
    """送られた1行ごとに、機器の答えを返す偽のリンク。"""

    def __init__(self, device: FakeDevice) -> None:
        super().__init__()
        self._device = device
        self._buffer = ""
        self.lines: list[str] = []  # 機器が受け取った行（Enter の前まで。AI 用のシェルの固定の文は除く。REQ-63）
        self.fixed: list[str] = []  # AI 用のシェルの固定の文（立ち上げ・確かめ・exit）
        self.all_lines: list[str] = []  # 上の2つを送られた順に並べたもの
        self.raw: list[str] = []  # 送られた文字（塊ごと）

    def send(self, data: bytes) -> None:
        super().send(data)
        text = data.decode("utf-8", "replace")
        self.raw.append(text)
        self._buffer += text
        while "\r" in self._buffer or "\n" in self._buffer:
            index = min(i for i in (self._buffer.find("\r"), self._buffer.find("\n")) if i != -1)
            line, self._buffer = self._buffer[:index], self._buffer[index + 1 :]
            self.all_lines.append(line)
            (self.fixed if self._device.is_fixed_line(line) else self.lines).append(line)
            self._device._on_line(line)
        if self._buffer and "\r" not in text and "\n" not in text:
            self._device._on_chars(text)  # Enter の無い文字（ページャへの Space・q）


@dataclass
class FakeLog:
    """端末ログの代わり（状態・生ログの名前・受け取った文字の数だけ持つ）。"""

    state: str = "recording"
    raw_path: Path | None = field(default_factory=lambda: Path("/tmp/log-core1.raw.log"))
    received_chars: int = 0


class FakeDevice:
    def __init__(
        self,
        *,
        prompt: str = "core-sw01# ",
        kind: str = "telnet",
        with_log: bool = True,
        snapshot_seconds: float = 2.0,
    ) -> None:
        self.prompt = prompt
        # REQ-63：AI 用のシェルのまね。既定は「env も readlink もあり、dash で、別名は無い」。試験が変えて、確かめが通らない場面を作る
        self.sh_stack: list[str] = []  # 立ち上げる前のプロンプト（入れ子の数だけ）
        self.sh_env_paths: set[str] = {"/usr/bin/env", "/bin/env"}  # 使える env の場所（空なら、どちらも「見つからない」）
        self.sh_exe = "/usr/bin/dash"  # readlink が返す実行ファイル（空なら /proc が無い）
        self.sh_alias_output = ""  # alias の出力（空でなければ、別名がある）
        self.sh_nonce_override: str | None = None  # 確かめの乱数を、これに置き換えて返す（環境変数が渡っていないまね）
        self.sh_no_check_answer = False  # 確かめの文に答えない（rbash など）
        self.sh_prompt_override: str | None = None  # 立ち上げの後のプロンプトを、これにする（想定外の形のまね）
        self.sh_exit_stuck = False  # 'exit' を受けても、プロンプトが戻らない（抜けられないまね）
        self.sh_nonces: list[str] = []  # 立ち上げの文で受け取った乱数
        self.behaviors: dict[str, Behavior] = {}
        self.on_chars: Callable[[str], None] | None = None
        self.next_line: Callable[[str], None] | None = None  # 次の1行を、台本ではなくこの関数で受ける（確認の質問への答えなど）
        self._pager: dict | None = None
        self.chars: list[str] = []
        self.link = DeviceLink(self)
        self.session, _, self.events = make_session(link=self.link, kind=kind, start=False)
        self.screen = ScreenModel(80, 24)
        self.session.add_receiver(RECEIVER_SCREEN_MODEL, self.screen.feed)
        self.session.add_resize_handler(self.screen.resize)
        self.log = FakeLog() if with_log else None
        self.gate_link = GateLink(self.session, screen=self.screen, log=self.log, snapshot_seconds=snapshot_seconds)
        self.session.start()
        self._lock = threading.Lock()
        self.say(self.prompt)
        self.settle()

    # ---- 機器の側の操作 ----

    def script(self, command: str, output: str = "", exit_code: int = 0, **kw) -> Behavior:
        """``command``（素のコマンド）を受け取ったときの答えを決める。"""
        behavior = Behavior(output=output, exit_code=exit_code, **kw)
        self.behaviors[command] = behavior
        return behavior

    def say(self, text: str) -> None:
        """機器から文字が届く（リンクの受け取りへ）。"""
        self.link.feed(text.encode("utf-8"))

    def settle(self, timeout: float = 3.0) -> None:
        """送った文字が、受け手（見えない画面・ゲートの受け取り）へ渡り終えるまで待つ。"""
        assert wait_until(lambda: self.link.remaining == 0, timeout)
        count = self.session.received_chars
        assert wait_until(lambda: self.session.received_chars >= count, timeout)

    def end(self) -> None:
        """機器が接続を切る。"""
        self.link.end()

    def close(self) -> None:
        self.gate_link.close()
        self.session.close()
        self.screen.close()

    # ---- 機器の答え ----

    def _on_chars(self, text: str) -> None:
        self.chars.append(text)
        if self._pager is not None:
            self._pager_key(text)
        if self.on_chars is not None:
            self.on_chars(text)

    def _pager_key(self, text: str) -> None:
        state = self._pager
        assert state is not None
        behavior: Behavior = state["behavior"]
        pages = behavior.pages or []
        if text == " " and state["index"] + 1 < len(pages):
            state["index"] += 1
            last = state["index"] == len(pages) - 1
            self.say("\r" + " " * len(behavior.pager_mark) + "\r" + pages[state["index"]] + ("" if last else behavior.pager_mark))  # 表示を消して、次のページ
            if last:
                self._pager_done()
        else:  # q・最後のページのあとの Space：打ち切って、終わる
            self._pager_done()

    def _pager_done(self) -> None:
        state, self._pager = self._pager, None
        assert state is not None
        behavior: Behavior = state["behavior"]
        parts = ["\r\n"]
        if state["marker"] is not None:
            parts.append(signal(state["marker"], behavior.exit_code))
        parts.append(self.prompt)
        self.say("".join(parts))

    def is_fixed_line(self, line: str) -> bool:
        """AI 用のシェルの固定の文（立ち上げ・確かめ・exit）か。"""
        text = line.strip().lstrip("\x03")  # 先頭の Ctrl+C（中止の文字）は、行の一部として届く
        return bool(_LAUNCH.match(text)) or _CHECK_MARK in text or (text == "'exit'" and bool(self.sh_stack))

    def _on_sh_line(self, line: str) -> bool:
        """AI 用のシェルの固定の文に答える。答えたら真。"""
        text = line.strip().lstrip("\x03")
        launched = _LAUNCH.match(text)
        if launched is not None:
            program, nonce, base = launched.group(1), launched.group(2), launched.group(3)
            self.sh_nonces.append(nonce)
            if program not in self.sh_env_paths:
                self.say(line + "\r\n" + f"sh: 1: {program}: not found\r\n" + self.prompt)
                return True
            if not text.startswith("'exec'") or not self.sh_stack:
                self.sh_stack.append(self.prompt)
            self.prompt = self.sh_prompt_override if self.sh_prompt_override is not None else f"{base}$ "
            self.say(line + "\r\n" + self.prompt)
            return True
        if _CHECK_MARK in text:
            if self.sh_no_check_answer:
                self.say(line + "\r\n" + self.prompt)
                return True
            marker = _MARKER.search(line)
            nonce = self.sh_nonce_override if self.sh_nonce_override is not None else (self.sh_nonces[-1] if self.sh_nonces else "")
            parts = [line + "\r\n", f"CP_OK {nonce} {self.sh_exe}".rstrip() + "\r\n", self.sh_alias_output]
            if marker is not None:
                parts.append(signal(marker.group(1), 0))
            parts.append(self.prompt)
            self.say("".join(parts))
            return True
        if text == "'exit'" and self.sh_stack and self.sh_exit_stuck:
            self.say(line + "\r\n")
            return True
        if text == "'exit'" and self.sh_stack:
            self.prompt = self.sh_stack.pop()
            self.say(line + "\r\n" + self.prompt)
            return True
        return False

    def _on_line(self, line: str) -> None:
        if self._on_sh_line(line):
            return
        if self.next_line is not None:
            handler, self.next_line = self.next_line, None
            handler(line)
            return
        marker = _MARKER.search(line)
        command = line[: marker.start()].rstrip(" ;") if marker else line.strip()
        behavior = self.behaviors.get(command)
        if behavior is None:
            behavior = Behavior(output=f"{command}: command not found\r\n", exit_code=127)
        if behavior.handler is not None:
            behavior.handler(self, line, marker.group(1) if marker else None)
            return
        if behavior.pages is not None:
            self._pager = {"behavior": behavior, "index": 0, "marker": marker.group(1) if marker else None}
            self.say((line + "\r\n" if behavior.echo else "") + behavior.pages[0] + (behavior.pager_mark if len(behavior.pages) > 1 else ""))
            if len(behavior.pages) == 1 and not behavior.hold:
                self._pager_done()
            return
        if behavior.chunks is not None:
            for chunk in behavior.chunks:
                self.say(chunk)
            return
        parts: list[str] = []
        if behavior.echo:
            parts.append(line + "\r\n")
        parts.append(behavior.output)
        if behavior.marker and marker:
            parts.append(signal(marker.group(1), behavior.exit_code))
        if behavior.prompt is not None:
            self.prompt = behavior.prompt
        parts.append(self.prompt)
        self.say("".join(parts))
