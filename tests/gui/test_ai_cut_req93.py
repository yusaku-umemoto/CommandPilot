"""REQ-93 件4：AI を始める前の確かめの間に切断が来たとき、作業を動かし続けず、終わりの知らせを出す（偽の LLM・偽の機器）。"""

from __future__ import annotations

import time
from pathlib import Path

from commandpilot.gui import ai_pane
from tests.gui.test_bridge_ai import World


def test_a_disconnect_while_the_start_is_being_checked_ends_the_work(tmp_path: Path, monkeypatch):
    w = World(tmp_path)
    try:
        gen = w.connect()
        real = ai_pane.setup.prepare

        def prepare(*args, **kwargs):
            result = real(*args, **kwargs)
            w.api.disconnect(gen)
            return result

        monkeypatch.setattr(ai_pane.setup, "prepare", prepare)
        assert w.api.ai_start(gen, "nginx を再起動して")["ok"] is True
        pane = w.api._ai.pane(gen)
        deadline = time.monotonic() + 10
        while pane.running and time.monotonic() < deadline:
            time.sleep(0.02)
        assert pane.running is False and pane.asker.pending_kind == ""
        events = [event["type"] for event in w.rig.screen.events]
        assert events.count("ai_finished") == 1 and "ai_ask" not in events
        assert w.ai.client.prompts == []  # LLM へは送っていない
    finally:
        w.close()
