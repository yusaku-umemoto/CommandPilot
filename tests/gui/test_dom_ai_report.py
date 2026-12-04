"""AI の欄のレポートと進捗の画面の動き（REQ-77・REQ-86）を、窓を開かずに確かめる。本物の terminal.js・index.html を node の簡易の DOM で動かす
（tests/gui/dom_harness.js）。

確かめること：進捗（会話の欄の1手順1行）と詳しいレポート（別の窓）が別で、終わると進捗が畳まれ、答えが進捗の下に出る／表が見出しつきで条件の数だけの行／「手順N」を押すと窓の中の進捗の全部の行のその行へ移る／
結果の印に調子の class と文字がある／LLM の文の HTML・リンク・画像・崩れた書き方が文字のまま出て、要素は作られない／コードの囲みのコピーでコマンドだけが写る。

見張りの確かめ：主な行を壊した terminal.js では、シナリオの確かめで落ちる。innerHTML に入れる terminal.js は、道具が落とす。
"""

from __future__ import annotations

from pathlib import Path

from tests.gui.test_dom_behavior import STATIC, assert_scenario_check_fails, run_node, run_scenario

NAME = "ai_report"


def test_the_progress_and_the_report_window_are_separate_the_table_has_a_header_and_the_html_stays_text():
    result = run_scenario(NAME)
    assert result["running"] == {"open": True, "summary": "進捗（6 ステップ）"}  # 進行中は開いていて、見出しにステップの数（REQ-64 の言葉）
    assert result["finished"] == {"progressOpen": False, "answerAfterProgress": True}  # 終わると畳まれ、答えが進捗の下に出る（REQ-86）
    assert result["order"] == ["結論", "確かめた項目", "未解明の点", "推奨する次の対応"]
    assert result["table"] == {"heads": 4, "rows": 3}
    assert result["jumped"] == {"dialogOpen": True, "focused": True}
    assert result["humanToggle"] is True and result["safe"] is True and result["copied"] == 1
    assert result["oddTone"] is True and result["hops"] is True and result["exported"] is True


def test_not_closing_the_progress_when_the_work_ends_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "progressOpen: false,   // REQ-77：終わったら進捗を畳み", "progressOpen: true,   // REQ-77：終わったら進捗を畳み")


def test_not_marking_the_step_row_from_the_step_link_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "  const goToStep = (tab, number) => {\n    tab.ai.focusStep = number;", "  const goToStep = (tab, number) => {")


def test_not_moving_to_the_step_row_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "if (row !== undefined) row.scrollIntoView({ block: 'center' });", "")


def test_not_remembering_the_human_toggle_of_the_progress_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "if (current !== null) current.ai.progressOpen = $('ai-progress').open;", "")


def test_taking_any_tone_name_for_the_badge_class_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "AI_TONES.includes(tone) ? tone : 'muted'", "tone")


def test_a_table_without_the_header_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "for (const column of layout.columns) head.append(aiEl('th', '', column));", "")


def test_copying_something_other_than_the_command_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "copy.addEventListener('click', () => { copyAiText(copy, text); });", "copy.addEventListener('click', () => { copyAiText(copy, 'x'); });")


def test_dropping_an_unclosed_code_fence_instead_of_showing_it_as_text_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "root.append(aiEl('p', 'cp-ai-rich-raw', lines.slice(i).join('\\n')));", "")


def test_a_terminal_js_that_puts_the_text_in_through_inner_html_is_stopped_by_the_harness(tmp_path: Path):
    source = (STATIC / "terminal.js").read_text("utf-8")
    old = "if (match[1] !== undefined) parent.append(aiEl('code', 'cp-ai-inline-code', match[1]));"
    assert old in source
    broken = tmp_path / "terminal-inner-html.js"
    broken.write_text(source.replace(old, "if (match[1] !== undefined) parent.innerHTML = match[1];"), encoding="utf-8")
    done = run_node(NAME, broken)
    assert done.returncode != 0 and "innerHTML は使わない" in done.stderr


def test_the_screen_code_for_the_report_never_uses_html_strings():
    source = (STATIC / "terminal.js").read_text("utf-8")
    start = source.index("// ---- LLM の自由な文を、限られた書き方だけ画面の部品にして描く")
    end = source.index("// ---- 承認・質問")
    block = source[start:end]
    start = source.index("// ---- 報告（REQ-77）")
    end = source.index("// ---- 再起動の後の記録")
    block += source[start:end]
    for word in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "createContextualFragment", "DOMParser"):
        assert word not in block.replace("innerHTML は使わない", ""), word
