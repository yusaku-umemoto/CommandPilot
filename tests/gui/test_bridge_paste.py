"""貼り付け（REQ-20）：1行はそのまま送り、改行を含むものは送る前に行数と中身を返して確かめる。偽の Telnet サーバー（127.0.0.1）。

送るときは送信の口の「貼り付け」として、`[comfort]` の待ち時間つきで、Enter の改行に直して届く。端末ログの②には `paste` として残る。
"""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from commandpilot.settings.config import Comfort
from commandpilot.terminal.session import TerminalSession
from tests.gui.helpers import Rig, telnet_params, wait_for
from tests.terminal.test_session_open import FakeTelnetServer


@pytest.fixture
def telnet_server():
    servers: list[FakeTelnetServer] = []

    def make(greeting: bytes = b"", hold_greeting: bool = False) -> FakeTelnetServer:
        server = FakeTelnetServer(greeting, hold_greeting)
        servers.append(server)
        return server

    yield make
    for server in servers:
        server.close()


@pytest.fixture
def rig(tmp_path: Path, telnet_server):
    made: list[Rig] = []

    def make(**options) -> Rig:
        # REQ-31：貼り付けの確認は設定（既定オフ）になった。このファイルは確認ありの動きを確かめるので、設定でオンにする（確かめる中身は同じ）
        options.setdefault("comfort", Comfort(paste_confirm=True))
        r = Rig(tmp_path, **options)
        made.append(r)
        return r

    yield make
    for r in made:
        r.close()


def connected(r: Rig, telnet_server, **extra):
    server = telnet_server()
    result = r.api.connect(telnet_params(server.port, **extra))
    assert result["ok"] is True
    return server, result["generation"], result


def events_of(r: Rig, result: dict) -> list[dict]:
    path = r.log_directory / result["events_log"]
    return [json.loads(line) for line in path.read_text("utf-8").splitlines() if line]


def test_a_single_line_without_a_break_is_sent_at_once_as_a_paste(rig, telnet_server):
    r = rig()
    server, gen, result = connected(r, telnet_server)
    reply = r.api.paste(gen, "show version")
    assert reply == {"ok": True, "confirm": False}
    assert wait_for(lambda: bytes(server.received) == b"show version")  # 改行は付けない（送るのは貼った文字だけ）
    r.api.disconnect(gen)
    sends = [e for e in events_of(r, result) if e["kind"] == "send"]
    assert [(s["by"], s["text"]) for s in sends] == [("paste", "show version")]


def test_a_text_with_a_line_break_needs_confirmation_and_sends_nothing_yet(rig, telnet_server):
    r = rig()
    server, gen, _ = connected(r, telnet_server)
    text = "show version\nshow clock\nshow ip route"
    reply = r.api.paste(gen, text)
    assert reply["ok"] is True and reply["confirm"] is True
    assert reply["lines"] == 3 and reply["text"] == text and reply["token"]
    time.sleep(0.2)
    assert bytes(server.received) == b""  # 答えるまでは、機器へ何も届かない


def test_sending_after_confirmation_arrives_with_the_enter_newline_and_is_recorded_as_a_paste(rig, telnet_server):
    r = rig()
    server, gen, result = connected(r, telnet_server, enter="CRLF", encoding="shift_jis")
    reply = r.api.paste(gen, "日本語の行\nshow clock\r\nlast")
    assert r.api.paste_answer(gen, reply["token"], True) == {"ok": True}
    expected = "日本語の行\r\nshow clock\r\nlast".encode("cp932")  # Enter 改行（CRLF）に直し、接続の文字コードで送る
    assert wait_for(lambda: bytes(server.received) == expected), bytes(server.received)
    r.api.disconnect(gen)
    sends = [e for e in events_of(r, result) if e["kind"] == "send"]
    assert [s["by"] for s in sends] == ["paste"] * 3  # 行ごとに1件。どれも paste
    assert "".join(s["text"] for s in sends) == "日本語の行\r\nshow clock\r\nlast"


def test_cancelling_sends_nothing_and_drops_the_held_text(rig, telnet_server):
    r = rig()
    server, gen, _ = connected(r, telnet_server)
    reply = r.api.paste(gen, "a\nb")
    assert r.api.paste_answer(gen, reply["token"], False) == {"ok": True}
    time.sleep(0.2)
    assert bytes(server.received) == b""
    again = r.api.paste_answer(gen, reply["token"], True)  # やめた後は、同じ札で送れない
    assert again["ok"] is False and again["code"] == "paste_invalid"
    time.sleep(0.1)
    assert bytes(server.received) == b""


def test_a_wrong_token_sends_nothing_and_keeps_the_held_paste(rig, telnet_server):
    r = rig()
    server, gen, _ = connected(r, telnet_server)
    reply = r.api.paste(gen, "a\nb")
    wrong = r.api.paste_answer(gen, "not-the-token", True)
    assert wrong["ok"] is False and wrong["code"] == "paste_invalid"
    time.sleep(0.2)
    assert bytes(server.received) == b""
    assert r.api.paste_answer(gen, reply["token"], True) == {"ok": True}  # 正しい札なら、確認を待っていた貼り付けが送れる
    assert wait_for(lambda: bytes(server.received) == b"a\rb")


def test_a_token_works_once(rig, telnet_server):
    r = rig()
    server, gen, _ = connected(r, telnet_server)
    reply = r.api.paste(gen, "x\ny")
    assert r.api.paste_answer(gen, reply["token"], True) == {"ok": True}
    assert wait_for(lambda: bytes(server.received) == b"x\ry")
    assert r.api.paste_answer(gen, reply["token"], True)["code"] == "paste_invalid"
    time.sleep(0.1)
    assert bytes(server.received) == b"x\ry"  # 2回目は届かない


def test_a_new_paste_replaces_the_one_waiting_for_confirmation(rig, telnet_server):
    r = rig()
    server, gen, _ = connected(r, telnet_server)
    old = r.api.paste(gen, "old1\nold2")
    new = r.api.paste(gen, "new1\nnew2")
    assert old["token"] != new["token"]
    assert r.api.paste_answer(gen, old["token"], True)["code"] == "paste_invalid"  # 古い札では送れない
    assert r.api.paste_answer(gen, new["token"], True) == {"ok": True}
    assert wait_for(lambda: bytes(server.received) == b"new1\rnew2")


def test_the_confirmation_is_per_session(rig, telnet_server):
    r = rig()
    one, gen_a, _ = connected(r, telnet_server)
    two, gen_b, _ = connected(r, telnet_server)
    reply_a = r.api.paste(gen_a, "a1\na2")
    reply_b = r.api.paste(gen_b, "b1\nb2")
    assert r.api.paste_answer(gen_b, reply_a["token"], True)["code"] == "paste_invalid"  # 別のセッションの札では送れない
    assert r.api.paste_answer(gen_a, reply_a["token"], True) == {"ok": True}
    assert r.api.paste_answer(gen_b, reply_b["token"], False) == {"ok": True}
    assert wait_for(lambda: bytes(one.received) == b"a1\ra2")
    time.sleep(0.1)
    assert bytes(two.received) == b""


def test_the_delays_from_the_settings_are_handed_to_the_send_port(rig, telnet_server, monkeypatch):
    calls: list[tuple] = []
    original = TerminalSession.send_paste

    def record(self, text, line_delay_ms=0, char_delay_ms=0):
        calls.append((text, line_delay_ms, char_delay_ms))
        return original(self, text, line_delay_ms, char_delay_ms)

    monkeypatch.setattr(TerminalSession, "send_paste", record)
    r = rig(paste_delays=(7, 3))
    server, gen, _ = connected(r, telnet_server)
    r.api.paste(gen, "one")  # 1行も同じ待ち時間で送る
    reply = r.api.paste(gen, "a\nb")
    r.api.paste_answer(gen, reply["token"], True)
    assert calls == [("one", 7, 3), ("a\nb", 7, 3)]
    assert wait_for(lambda: bytes(server.received) == b"onea\rb")


def test_the_default_delay_is_zero(rig, telnet_server, monkeypatch):
    calls: list[tuple] = []
    original = TerminalSession.send_paste
    monkeypatch.setattr(TerminalSession, "send_paste", lambda self, text, line=0, char=0: (calls.append((line, char)),
                                                                                           original(self, text, line, char))[1])
    r = rig()
    server, gen, _ = connected(r, telnet_server)
    reply = r.api.paste(gen, "a\nb")
    r.api.paste_answer(gen, reply["token"], True)
    assert calls == [(0, 0)]


def test_the_line_delay_really_spaces_the_lines_out(rig, telnet_server):
    """ゆるい時間の確かめ：行の間に 200 ミリ秒の待ちを入れると、3行が届くまでに少なくとも 0.3 秒かかる（上限は見ない）。"""
    r = rig(paste_delays=(200, 0))
    server, gen, _ = connected(r, telnet_server)
    reply = r.api.paste(gen, "l1\nl2\nl3")
    started = time.monotonic()
    r.api.paste_answer(gen, reply["token"], True)
    assert wait_for(lambda: bytes(server.received) == b"l1\rl2\rl3", timeout=10)
    assert time.monotonic() - started >= 0.3


def test_pasting_during_the_ai_turn_is_dropped_and_the_band_says_so(rig, telnet_server):
    r = rig()
    server, gen, _ = connected(r, telnet_server)
    reply = r.api.paste(gen, "a\nb")  # AI の番の前に確認まで進む
    r.session_of(gen).begin_ai_turn()
    assert r.api.paste_answer(gen, reply["token"], True) == {"ok": True}
    assert wait_for(lambda: [n for n in r.screen.of("notice") if n["code"] == "input_dropped"])
    notice = [n for n in r.screen.of("notice") if n["code"] == "input_dropped"][0]
    assert "AI が操作中なので、貼り付けは送っていません" in notice["message"] and notice["level"] == "warning"
    assert bytes(server.received) == b""
    one_line = r.api.paste(gen, "ls")  # 1行も、AI の番の間は捨てる
    assert one_line == {"ok": True, "confirm": False}
    assert wait_for(lambda: len([n for n in r.screen.of("notice") if n["code"] == "input_dropped"]) == 2)
    assert bytes(server.received) == b""


def test_characters_the_encoding_cannot_hold_are_dropped_with_a_notice(rig, telnet_server):
    r = rig()
    server, gen, _ = connected(r, telnet_server, encoding="shift_jis")
    reply = r.api.paste(gen, "ok\n😀")
    r.api.paste_answer(gen, reply["token"], True)
    assert wait_for(lambda: [n for n in r.screen.of("notice") if n["code"] == "input_dropped"])
    assert bytes(server.received) == b""


def test_a_paste_with_a_closed_or_unknown_session_is_refused(rig, telnet_server):
    r = rig()
    server, gen, _ = connected(r, telnet_server)
    reply = r.api.paste(gen, "a\nb")
    r.api.disconnect(gen)
    assert r.api.paste(gen, "x")["code"] == "not_connected"
    assert r.api.paste_answer(gen, reply["token"], True)["code"] == "not_connected"  # 閉じたセッションの確認は消える
    assert r.api.paste(gen + 9, "x")["code"] == "not_connected"


def test_invalid_arguments_are_refused(rig, telnet_server):
    r = rig()
    server, gen, _ = connected(r, telnet_server)
    assert r.api.paste(gen, 123)["code"] == "invalid_input"  # type: ignore[arg-type]
    assert r.api.paste(gen, None)["code"] == "invalid_input"  # type: ignore[arg-type]
    assert r.api.paste_answer(gen, 5, True)["code"] == "invalid_input"  # type: ignore[arg-type]
    assert r.api.paste(gen, "") == {"ok": True, "confirm": False}  # 空は何もしない
    assert bytes(server.received) == b""


def test_an_answer_other_than_true_is_treated_as_cancel(rig, telnet_server):
    r = rig()
    server, gen, _ = connected(r, telnet_server)
    reply = r.api.paste(gen, "a\nb")
    assert r.api.paste_answer(gen, reply["token"], "yes") == {"ok": True}  # type: ignore[arg-type]  # 真偽値でなければ送らない
    time.sleep(0.2)
    assert bytes(server.received) == b""


def test_the_pasted_text_is_not_kept_after_the_answer(rig, telnet_server):
    r = rig()
    server, gen, _ = connected(r, telnet_server)
    reply = r.api.paste(gen, "secret-looking\nline")
    live = r.api._live_of(gen)
    assert live.paste_text == "secret-looking\nline" and live.paste_token == reply["token"]
    r.api.paste_answer(gen, reply["token"], False)
    assert live.paste_text == "" and live.paste_token is None
