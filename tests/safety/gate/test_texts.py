"""人に聞く・知らせる文の共通の部品（REQ-45。safety/gate/texts.py）。CLI（cli/render_gate.py）と画面（gui/ai_view.py）が同じ文・同じ直し方を使う。

中身は ``cli/render_gate.py`` から移しただけ（CLI の出力は1文字も変えない）。値は架空。
"""

from __future__ import annotations

import pytest

from commandpilot.cli import render_gate
from commandpilot.safety.gate import port, texts


def test_every_scene_and_every_handover_kind_has_a_text():
    assert set(texts.SCENE_TEXTS) == set(port.SEND_UNKNOWN_SCENES)
    assert set(texts.HANDOVER_TEXTS) == set(port.HANDOVER_KINDS)
    assert all(text for text in (*texts.SCENE_TEXTS.values(), *texts.HANDOVER_TEXTS.values()))


@pytest.mark.parametrize(
    "raw, shown",
    [
        ("a\x1b[31mb", "a\\x1b[31mb"),
        ("x\u202ey", "x\\u202ey"),
        ("p\u200bq", "p\\u200bq"),
        ("a\u00a0b", "a\\xa0b"),
        ("日本語 ok", "日本語 ok"),
        ("tab\there", "tab\\x09here"),
        ("\U0001f600", "\U0001f600"),
    ],
)
def test_hidden_and_deceiving_characters_become_escapes_and_ordinary_text_stays(raw, shown):
    assert texts.safe(raw) == shown


def test_the_cli_uses_the_same_function_and_the_same_texts():
    assert render_gate.safe is texts.safe
    handover = render_gate.render_handover(port.HandoverQuestion("core1", port.HANDOVER_PAGER))
    assert texts.HANDOVER_TEXTS[port.HANDOVER_PAGER] in handover
    unknown = render_gate.render_send_unknown(port.SendUnknownQuestion("core1", "ls", port.SCENE_DISCONNECT_WHILE_SENDING))
    assert texts.SCENE_TEXTS[port.SCENE_DISCONNECT_WHILE_SENDING] in unknown
    assert texts.unit_text("per_plan") == "計画ごと" and texts.unit_text("per_step") == "ステップごと" and texts.unit_text("x") == "x"


def test_the_texts_module_is_below_the_gate_and_imports_no_screen_cli_or_flow():
    import inspect

    source = inspect.getsource(texts)
    for line in (item for item in source.splitlines() if item.startswith(("import ", "from "))):
        for forbidden in ("commandpilot.cli", "commandpilot.gui", "commandpilot.flows", "commandpilot.llm"):
            assert forbidden not in line
