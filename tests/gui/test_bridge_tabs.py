"""タブ（REQ-20）：1つの窓に複数のセッション。画面は開かず、偽の Telnet サーバー2台（127.0.0.1）へつなぐつなぎの部品で確かめる。

セッションの ID は接続ごとの通し番号（`gen`）。知らせは番号ごとに分かれ、1つを閉じても他方は動き、つなぎ直すと新しい番号と新しいログの組になる。
"""

from __future__ import annotations

from pathlib import Path

import pytest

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
        r = Rig(tmp_path, **options)
        made.append(r)
        return r

    yield make
    for r in made:
        r.close()


def open_two(r: Rig, telnet_server, first_greeting: bytes = b"", second_greeting: bytes = b""):
    one, two = telnet_server(first_greeting, hold_greeting=True), telnet_server(second_greeting, hold_greeting=True)
    a = r.api.connect(telnet_params(one.port))
    b = r.api.connect(telnet_params(two.port))
    assert a["ok"] and b["ok"] and a["generation"] != b["generation"]
    return one, two, a["generation"], b["generation"]


def test_output_of_two_sessions_is_split_by_the_session_id(rig, telnet_server):
    r = rig()
    one, two, gen_a, gen_b = open_two(r, telnet_server, "ひとつめ".encode(), "ふたつめ".encode())
    one.release()
    two.release()
    assert wait_for(lambda: "".join(e["text"] for e in r.screen.of("output") if e["gen"] == gen_a) == "ひとつめ")
    assert wait_for(lambda: "".join(e["text"] for e in r.screen.of("output") if e["gen"] == gen_b) == "ふたつめ")
    assert {e["gen"] for e in r.screen.of("output")} == {gen_a, gen_b}  # 混ざった知らせは無い


def test_typed_text_goes_only_to_the_session_that_was_named(rig, telnet_server):
    r = rig()
    one, two, gen_a, gen_b = open_two(r, telnet_server)
    assert r.api.send_input(gen_a, "to-one\r") == {"ok": True}
    assert r.api.send_input(gen_b, "to-two\r") == {"ok": True}
    assert wait_for(lambda: bytes(one.received) == b"to-one\r" and bytes(two.received) == b"to-two\r")


def test_resize_and_display_done_are_per_session(rig, telnet_server):
    r = rig()
    one, two, gen_a, gen_b = open_two(r, telnet_server, b"a" * 300, b"b" * 500)
    one.release()
    two.release()
    session_a, session_b = r.session_of(gen_a), r.session_of(gen_b)
    assert wait_for(lambda: session_a.undrawn == 300 and session_b.undrawn == 500)
    r.api.display_done(300, gen_a)
    assert session_a.undrawn == 0 and session_b.undrawn == 500  # 番号が違う方には効かない
    assert r.api.resize(gen_b, 120, 40) == {"ok": True}
    assert session_b.size == (120, 40) and session_a.size == (80, 24)


def test_closing_one_leaves_the_other_working_and_writes_nothing_to_the_closed_server(rig, telnet_server):
    r = rig()
    one, two, gen_a, gen_b = open_two(r, telnet_server)
    assert r.api.disconnect(gen_a) == {"ok": True, "close_tab": True}
    assert one.eof.wait(5)  # 閉じた側の機器は、接続の終わりを受ける
    assert bytes(one.received) == b""  # 閉じるときに機器へ何も書かない
    assert list(r.api._opened) == [gen_b]
    assert r.api.send_input(gen_b, "still-alive\r") == {"ok": True}
    assert wait_for(lambda: bytes(two.received) == b"still-alive\r")
    assert r.api.send_input(gen_a, "after-close\r")["code"] == "not_connected"
    assert bytes(one.received) == b""  # 閉じた後の打鍵は、どこにも届かない
    assert not two.eof.is_set()


def test_the_server_cutting_one_session_does_not_close_the_other(rig, telnet_server):
    r = rig()
    one, two, gen_a, gen_b = open_two(r, telnet_server)
    one.drop()
    assert wait_for(lambda: any(e["gen"] == gen_a and e["reason"] == "disconnected" for e in r.screen.of("closed")))
    assert wait_for(lambda: list(r.api._opened) == [gen_b])
    assert r.api.send_input(gen_b, "ok\r") == {"ok": True}
    assert wait_for(lambda: bytes(two.received) == b"ok\r")
    assert not [e for e in r.screen.of("closed") if e["gen"] == gen_b]


def test_reconnecting_gives_a_new_number_and_a_new_pair_of_log_files(rig, telnet_server):
    r = rig()
    one = telnet_server()
    first = r.api.connect(telnet_params(one.port))
    assert first["ok"]
    r.api.disconnect(first["generation"])
    assert one.eof.wait(5)
    two = telnet_server()
    second = r.api.connect(telnet_params(two.port))  # 同じ設定でつなぎ直す（画面が古い番号を閉じてから開く）
    assert second["ok"] and second["generation"] > first["generation"]
    assert first["raw_log"] != second["raw_log"] and first["events_log"] != second["events_log"]
    created = {p.name for p in r.log_directory.iterdir()}
    assert len(created) == 4  # ①生ログ・②注釈付きログの組が、接続ごとに1組ずつ
    assert {first["raw_log"], first["events_log"], second["raw_log"], second["events_log"]} == created


def test_a_call_with_an_old_or_unknown_number_is_ignored(rig, telnet_server):
    r = rig()
    one, two, gen_a, gen_b = open_two(r, telnet_server, b"x" * 100, b"y" * 100)
    one.release()
    two.release()
    session_b = r.session_of(gen_b)
    assert wait_for(lambda: session_b.undrawn == 100)
    r.api.disconnect(gen_a)
    assert r.api.display_done(100, gen_a) == {"ok": True}  # 閉じた番号：無視（失敗にもしない）
    assert r.api.display_done(100, gen_b + 50) == {"ok": True}
    assert session_b.undrawn == 100
    assert r.api.send_input(gen_a, "x")["code"] == "not_connected"
    assert r.api.send_input(gen_b + 50, "x")["code"] == "not_connected"
    assert r.api.resize(gen_a, 90, 30) == {"ok": True}  # 開いていない番号の窓の大きさは、何もしない
    assert r.api.paste(gen_a, "a\nb")["code"] == "not_connected"
    assert r.api.disconnect(gen_a + 100) == {"ok": True, "close_tab": True}


def test_the_session_number_must_be_an_integer(rig):
    r = rig()
    for call in (lambda: r.api.send_input("1", "x"), lambda: r.api.resize(None, 80, 24), lambda: r.api.disconnect(True),
                 lambda: r.api.paste("1", "x"), lambda: r.api.paste_answer(1.5, "t", True)):
        assert call()["code"] == "invalid_input"  # type: ignore[index]


def test_closing_the_window_closes_every_session(rig, telnet_server):
    r = rig()
    one, two, gen_a, gen_b = open_two(r, telnet_server)
    r.api._shutdown()
    assert one.eof.wait(5) and two.eof.wait(5)
    assert not r.api._opened


def test_two_host_key_confirmations_can_wait_at_the_same_time_and_each_is_accepted_by_its_own_passcode(tmp_path):
    """同じ窓の2つのタブが、それぞれ別の機器のホスト鍵の確認待ちになれる（合言葉ごと）。"""
    from tests.terminal.fake_ssh_hosts import PASSWORD, USERNAME, FakeSshHost

    hosts = [FakeSshHost(), FakeSshHost()]
    r = Rig(tmp_path)
    try:
        def params(host: FakeSshHost) -> dict:
            return {"kind": "ssh", "host": "127.0.0.1", "port": str(host.port), "username": USERNAME, "password": PASSWORD}

        first = r.api.connect(params(hosts[0]))
        second = r.api.connect(params(hosts[1]))
        assert first["code"] == second["code"] == "host_key_unknown" and first["passcode"] != second["passcode"]
        assert first["fingerprint"] != second["fingerprint"] and len(r.api._pending) == 2
        # 後に出た確認を先に受け入れても、先の確認は残る
        b = r.api.accept_and_connect(params(hosts[1]), second["passcode"], second["fingerprint"])
        assert b["ok"] is True and len(r.api._pending) == 1
        # 取り消しは、その合言葉だけを捨てる
        assert r.api.cancel_host_key("unknown-passcode") == {"ok": True} and len(r.api._pending) == 1
        a = r.api.accept_and_connect(params(hosts[0]), first["passcode"], first["fingerprint"])
        assert a["ok"] is True and not r.api._pending
        assert a["generation"] != b["generation"] and sorted(r.api._opened) == sorted([a["generation"], b["generation"]])
    finally:
        r.close()
        for host in hosts:
            host.close()


def test_cancelling_one_confirmation_keeps_the_other(tmp_path):
    from tests.terminal.fake_ssh_hosts import PASSWORD, USERNAME, FakeSshHost

    hosts = [FakeSshHost(), FakeSshHost()]
    r = Rig(tmp_path)
    try:
        def params(host: FakeSshHost) -> dict:
            return {"kind": "ssh", "host": "127.0.0.1", "port": str(host.port), "username": USERNAME, "password": PASSWORD}

        first = r.api.connect(params(hosts[0]))
        second = r.api.connect(params(hosts[1]))
        assert r.api.cancel_host_key(first["passcode"]) == {"ok": True}
        assert list(r.api._pending) == [second["passcode"]]
        refused = r.api.accept_and_connect(params(hosts[0]), first["passcode"], first["fingerprint"])
        assert refused["ok"] is False and refused["code"] == "accept_invalid"
    finally:
        r.close()
        for host in hosts:
            host.close()
