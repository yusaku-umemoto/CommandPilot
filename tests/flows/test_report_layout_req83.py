"""REQ-83：報告の並べ方（flows/report_layout.py）。変更の依頼は見出しが「次にできること」になり、次の対応の1行のコードの囲みが［端末に入れる］の元になる。値はすべて架空。"""

from __future__ import annotations

import pytest

from commandpilot.flows.investigate import CriterionResult, Report
from commandpilot.flows.report_layout import COMMAND_LIMIT, HEAD_NEXT, HEAD_NEXT_CHANGE, build_layout, insertable_commands, layout_text


def fence(body: str) -> str:
    return f"```\n{body}\n```"


def report(*next_steps: str, is_change: bool = True) -> Report:
    return Report(
        conclusion="squid は入っていません。", evidence=(), criteria_results=(CriterionResult("C1", "入っているかわかっている", True),),
        unknowns=(), next_steps=tuple(next_steps), task_id="T20261129-100000-ab12", made_by="llm", is_change=is_change,
    )


# ---- コマンドの取り出し ----


def test_a_one_line_fence_is_taken():
    assert insertable_commands([f"入れる\n{fence('sudo apt-get install squid')}"]) == ["sudo apt-get install squid"]


def test_several_fences_are_taken_in_order_and_once_each():
    steps = [f"a\n{fence('apt-cache policy squid')}\nb\n{fence('sudo apt-get install squid')}", f"c\n{fence('apt-cache policy squid')}"]
    assert insertable_commands(steps) == ["apt-cache policy squid", "sudo apt-get install squid"]


def test_a_fence_with_a_language_name_is_taken():
    assert insertable_commands(["```bash\nls -l\n```"]) == ["ls -l"]


@pytest.mark.parametrize(
    "step",
    [
        fence("sudo apt-get update\nsudo apt-get install squid"),  # 複数行
        "`sudo apt-get install squid` で入ります",  # 行内のコード（ファイル名や値にも使うので、ボタンにしない）
        fence("echo a\x07b"),  # 制御文字
        fence("echo a\x1b[31mb"),
        fence("echo a\u2028b"),
        fence("x" * (COMMAND_LIMIT + 1)),  # 長すぎる
        fence("   "),  # 空
        "```sudo apt-get install squid```",  # 同じ行の囲み
        "コマンドは書いていません",
    ],
)
def test_other_forms_are_not_taken(step):
    assert insertable_commands([step]) == []


def test_a_command_of_exactly_the_limit_is_taken():
    command = "x" * COMMAND_LIMIT
    assert insertable_commands([fence(command)]) == [command]


# ---- 見出しと並び ----


def test_a_change_report_has_the_new_heading_and_the_commands():
    layout = build_layout(report(f"入れる\n{fence('sudo apt-get install squid')}"))
    assert layout["heads"]["next"] == HEAD_NEXT_CHANGE == "次にできること"
    assert layout["is_change"] is True and layout["commands"] == ["sudo apt-get install squid"]
    assert layout["heads"]["conclusion"] == "結論" and layout["heads"]["table"] == "確かめた項目"
    assert layout["heads"]["unknowns"] == "未解明の点" and layout["heads"]["hops"] == "乗り込みの記録" and layout["heads"]["detail"] == "詳しい根拠"


def test_an_investigation_report_keeps_the_old_heading_and_has_no_commands():
    layout = build_layout(report(f"確かめる\n{fence('ls -l')}", is_change=False))
    assert layout["heads"]["next"] == HEAD_NEXT == "推奨する次の対応"
    assert layout["is_change"] is False and layout["commands"] == []


def test_layout_text_uses_the_headings_of_the_layout():
    layout = build_layout(report(f"入れる\n{fence('sudo apt-get install squid')}"))
    text = layout_text(layout)
    assert "【次にできること】" in text and "【推奨する次の対応】" not in text
    assert text.index("【結論】") < text.index("【確かめた項目】") < text.index("【未解明の点】") < text.index("【次にできること】") < text.index("【詳しい根拠】")
    layout["heads"] = {**layout["heads"], "next": "別の見出し"}
    assert "【別の見出し】" in layout_text(layout)  # 見出しは並びの値から出る


def test_a_layout_without_heads_still_prints_with_the_default_headings():
    layout = build_layout(report("ログを見る", is_change=False))
    del layout["heads"]
    assert "【推奨する次の対応】" in layout_text(layout)
