"""REQ-94 と、Windows の実機の報告（W1〜W11）の画面の直し。本物の terminal.js を node の簡易の DOM で動かす（窓・機器・LLM は使わない）。"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from tests.gui.test_dom_behavior import STATIC, assert_scenario_check_fails, run_scenario

NAME = "screen_req94"
SOURCE = (STATIC / "terminal.js").read_text("utf-8")


def test_the_screen_fixes_of_req94_and_of_the_windows_report_behave_as_decided():
    assert run_scenario(NAME) == {key: True for key in (
        "devices", "tabs", "drafts", "auth", "commandErrors", "sample", "ime", "dialogs", "reasons")}


@pytest.mark.parametrize("old, new", [
    ("    if (hiddenChosen(names).length > 0) {", "    if (false) {"),  # 見えない機器につながる（ボタンを押せても、ここで止まる）
    ("if (!treeFiltered) forgetMissingDevices();\n    updateEditButtons();", "updateEditButtons();"),  # 消えた機器が選択に残る
    ("details.open = treeFiltered || !closedFolders.has(path);", "details.open = true;"),
    ("      loadCredentials();\n    },\n    commands", "    },\n    commands"),  # 右上の［設定］から開くと、一覧が空
    ("if (drafts.length > 0) return stopAtDraft();", ""),
    ("$('cred-auth').disabled = credSelected !== null;", ""),
    ("event.isComposing === true || event.keyCode === 229", "event.isComposing === true"),
    ("event.isComposing === true || event.keyCode === 229", "event.keyCode === 229"),
    ("      if (!composing) return;", "      return;"),
    ("      hideMenus();\n      showModal();", "      showModal();"),
    ("if (anyDialogOpen()) return;", ""),
    ("|| (!tab.connected && aiConversationEmpty(ai))", ""),
])
def test_breaking_the_fixes_is_noticed(tmp_path: Path, old: str, new: str):
    assert_scenario_check_fails(NAME, tmp_path, old, new)


def test_the_guard_for_japanese_input_is_registered_before_every_other_key_handler():
    """変換中のキーの見張りは、ほかのどの登録よりも先（新しくキーの処理を足しても、漏れない）。"""
    first = SOURCE.index("addEventListener(")
    guard = SOURCE.index("document.addEventListener('keydown'")
    assert guard < SOURCE.index("const form = $('connect-form');")
    assert all(SOURCE[m.start():].startswith(("addEventListener('composition", "addEventListener('keydown'"))
               for m in re.finditer(r"addEventListener\(", SOURCE) if first <= m.start() <= guard + 20)
    # document より先に届く window の捕まえる側で、キーを見ている所は無い
    assert not re.search(r"window\.addEventListener\('key(down|up|press)'", SOURCE)


# ---- 件10・W10：幅の計算（窓の幅 × 欄の開け閉め × 利用者が開け直したか）

LAYOUT = SOURCE[SOURCE.index("  const TERMINAL_MIN = "):SOURCE.index("  let devicesWanted = true;")]


def _layouts(cases: list[dict]) -> list[dict]:
    import json
    import subprocess

    from tests.gui.test_dom_behavior import NODE

    script = "const AI_MIN_WIDTH = 240;\n" + LAYOUT + "\nconsole.log(JSON.stringify(" + json.dumps(cases) + ".map(paneLayout)));"
    done = subprocess.run([NODE, "-e", script], capture_output=True, text=True, timeout=60, check=False)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def test_the_panes_always_fit_and_the_terminal_stays_readable():
    cases = [{"total": total, "devices": devices, "ai": ai, "devicesOpen": opened, "aiOpened": ai_open, "forced": forced, "devicesMin": 160}
             for total in (640, 700, 720, 799, 800, 801, 900, 1180, 1920) for devices in (160, 256, 900) for ai in (240, 360, 1200)
             for opened in (True, False) for ai_open in (True, False) for forced in (True, False)]
    for case, got in zip(cases, _layouts(cases), strict=True):
        terminal = case["total"] - got["devicesWidth"] - got["aiWidth"]
        assert terminal >= 240, (case, got)
        assert got["devicesWidth"] <= case["devices"] and got["aiWidth"] <= case["ai"], (case, got)  # 選んだ幅より広げない
        assert got["showDevices"] is (case["devicesOpen"] and not (got["tight"] and not case["forced"]))
        if got["showDevices"]:
            assert got["devicesWidth"] >= 160
        if case["aiOpened"]:
            assert got["aiWidth"] >= 240
        if got["showDevices"] and case["aiOpened"] and not got["tight"]:
            assert terminal >= 400, (case, got)
            if got["aiWidth"] < case["ai"]:
                assert got["devicesWidth"] == 160, (case, got)  # 先に機器一覧を縮める
        if not case["devicesOpen"] or not case["aiOpened"]:
            assert got["tight"] is False


def test_a_wide_window_gives_back_the_widths_the_user_chose():
    (wide, narrow, forced) = _layouts([
        {"total": 1180, "devices": 256, "ai": 360, "devicesOpen": True, "aiOpened": True, "forced": False, "devicesMin": 160},
        {"total": 720, "devices": 256, "ai": 360, "devicesOpen": True, "aiOpened": True, "forced": False, "devicesMin": 160},
        {"total": 720, "devices": 256, "ai": 360, "devicesOpen": True, "aiOpened": True, "forced": True, "devicesMin": 160}])
    assert (wide["devicesWidth"], wide["aiWidth"]) == (256, 360)
    assert narrow["showDevices"] is False and narrow["aiWidth"] == 360
    assert (forced["devicesWidth"], forced["aiWidth"]) == (160, 320)


# ---- 件16：確認のカードの位置（描き直しのたびに動かさない。答えたら、新しい発言を追う動きに戻す）

SCROLL = SOURCE[SOURCE.index("  let aiCardShown = null;"):SOURCE.index("  // ---- 承認モード（REQ-86 決定3")]
SCROLL_STEPS = """
let aiChatPinned = true;
const aiChat = { scrollTop: 1600, scrollHeight: 2000, clientHeight: 400, getBoundingClientRect: () => ({ top: 100 }) };
const cardTop = 1200;   // カードの先頭の、中身の上からの位置
const $ = () => ({ getBoundingClientRect: () => ({ top: 100 + cardTop - aiChat.scrollTop }) });
%s
const seen = [];
const draw = card => { scrollAiChat({ ask: card, handover: null, running: true }); seen.push(aiChat.scrollTop); };
const one = { id: 1 };
draw(null);                                    // 追っている：いちばん下
draw(one);                                     // カードが出た：カードの先頭
aiChat.scrollTop = 1250; draw(one);            // 読み進めた後の描き直しでは動かさない
aiChat.scrollHeight = 2400; draw(null);        // 答えた：また、いちばん下を追う
aiChatPinned = false; aiChat.scrollTop = 300;  // さかのぼって読んでいる
draw(one); draw(null);                         // カードは見せる。答えた後は、勝手に下へ飛ばない
console.log(JSON.stringify(seen));
"""


def test_a_new_card_is_shown_from_its_top_and_redrawing_does_not_move_it():
    import json
    import subprocess

    from tests.gui.test_dom_behavior import NODE

    done = subprocess.run([NODE, "-e", SCROLL_STEPS % SCROLL], capture_output=True, text=True, timeout=60, check=False)
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout) == [2000, 1200, 1250, 2400, 1200, 1200]
