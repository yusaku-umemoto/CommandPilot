"""報告の並べ方を1か所にする（REQ-77）。

調査の報告（``flows/investigate.py`` の ``Report``）から、人が読む順の「並び」を作る。並びは次の順：

    結論 → 確かめた項目（表：項目・結果・分かった値・根拠の手順）→ 未解明の点 → 推奨する次の対応 → 乗り込みの記録（あるときだけ）→ 詳しい根拠

- CLI の出力・画面の「コピー」・テキストファイルの保存は、同じ並びから作った文字（``layout_text``）を使う。だから3つの順は必ずそろう。画面の表示
  （``gui/ai_view.py`` → ``terminal.js``）も同じ並び（``build_layout`` が返す辞書）から描く
- 結果の状態（達成・未達成・未確認）は、**コードが値から決める**（LLM に決めさせない）。LLM を使わず、コードが調査メモから作った報告は、どの条件も「未確認」にする
  （確かめていないので、「未達成」とは言わない）
- 根拠は、進み具合の手順の番号（「手順5」）で示す。コマンドの全文は、表に繰り返さない（「詳しい根拠」にだけ残す）
- 文字を整える（伏せ字・見えない文字の直し）のは呼び出し側。1行の文（値・コマンド）用と、複数行の文（結論・未解明・次の対応）用の2つを受け取る
"""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING, Any, Final

if TYPE_CHECKING:  # 実行時には import しない（investigate.py がこのファイルを使うため、循環を避ける）
    from commandpilot.flows.investigate import Report

Cleaner = Callable[[str], str]

STATUS_MET: Final = "met"
STATUS_NOT_MET: Final = "not_met"
STATUS_UNVERIFIED: Final = "unverified"
STATUS_TEXTS: Final = {STATUS_MET: "達成", STATUS_NOT_MET: "未達成", STATUS_UNVERIFIED: "未確認"}

STATUS_PARTIAL: Final = "partial"  # 全体の達成状況だけで使う（条件1件の状態には無い）

ITEM_CHARS: Final = 30  # 表の「項目」に出す、完了の条件の文の長さ（超えたら切る。全文は「詳しい根拠」）
NO_STEPS_TEXT: Final = "－"  # 根拠の手順が無いときの表の文字

HEAD_CONCLUSION: Final = "結論"
HEAD_TABLE: Final = "確かめた項目"
HEAD_UNKNOWNS: Final = "未解明の点"
HEAD_NEXT: Final = "推奨する次の対応"
HEAD_NEXT_CHANGE: Final = "次にできること"  # 変更の依頼のときの見出し（REQ-83）
HEAD_HOPS: Final = "乗り込みの記録"
HEAD_DETAIL: Final = "詳しい根拠"
TABLE_COLUMNS: Final = ("項目", "結果", "分かった値", "根拠")
NONE_TEXT: Final = "（なし）"
LIMIT_NOTE: Final = "※ 上限に達したため、途中までのレポートです"  # REQ-64 で決めた画面の言葉（画面・コピー・CLI で同じ文）
CODE_NOTE: Final = "※ レポートの生成に失敗したため、LLM を使わず調査メモから作成したレポートです"


COMMAND_LIMIT: Final = 500  # ［端末に入れる］にするコマンドの長さの上限（REQ-83）
_FENCE: Final = re.compile(r"```[^\n`]*\n(.*?)\n?```", re.DOTALL)
_CONTROL: Final = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028\u2029]")


def _same(text: str) -> str:
    return text


def insertable_commands(next_steps: Sequence[str]) -> list[str]:
    """次の対応の文から、［端末に入れる］にできるコマンドを取り出す（REQ-83）。

    バッククォート3つの囲みのうち、中身が1行だけのものを、出てきた順に（同じものは1つに）。制御文字を含むもの・空・
    COMMAND_LIMIT 文字を超えるものは外す。行内のバッククォート1つの部分は、ファイル名や値にも使うので取らない。
    """
    found: list[str] = []
    for step in next_steps:
        for match in _FENCE.finditer(step):
            body = match.group(1).strip(" \t")
            if not body or len(body) > COMMAND_LIMIT or _CONTROL.search(body) is not None:
                continue
            if body not in found:
                found.append(body)
    return found


def steps_text(steps: Sequence[int]) -> str:
    """手順の番号を「手順5, 手順7」の形にする（空なら空の文字）。"""
    return ", ".join(f"手順{number}" for number in steps)


def criterion_status(made_by: str, satisfied: bool) -> str:
    """完了の条件1件の結果の状態。コードが作った報告（上限・失敗）は、確かめていないので「未確認」。"""
    if made_by == "code":
        return STATUS_UNVERIFIED
    return STATUS_MET if satisfied else STATUS_NOT_MET


def achievement(report: Report) -> dict[str, str]:
    """依頼全体の達成状況（状態と、画面に出す文）。報告の完了の条件の結果だけから決める。答えの数行・詳しいレポート・コピー・CLI が同じものを使う。

    調査を止めた理由（次の一手の「十分」）は報告を作る前の見込みなので、ここでは使わない。条件が無いときは、状態も文も空。"""
    statuses = [criterion_status(report.made_by, item.satisfied) for item in report.criteria_results]
    total, met = len(statuses), statuses.count(STATUS_MET)
    if not total:
        return {"status": "", "text": ""}
    if STATUS_UNVERIFIED in statuses:
        return {"status": STATUS_UNVERIFIED, "text": f"未確認（{total} 件）"}
    if met == total:
        return {"status": STATUS_MET, "text": f"達成（{met}/{total}）"}
    if met:
        return {"status": STATUS_PARTIAL, "text": f"一部達成（{met}/{total}）"}
    return {"status": STATUS_NOT_MET, "text": f"未達成（0/{total}）"}


def clip(text: str, limit: int = ITEM_CHARS) -> str:
    one = " ".join(text.split())
    return one if len(one) <= limit else one[: limit - 1] + "…"


def build_layout(report: Report, *, line: Cleaner = _same, text: Cleaner = _same) -> dict[str, Any]:
    """報告から、表示用の並び（JSON にできる辞書）を作る。``line`` は1行の文（値・コマンド・事実）、``text`` は複数行の文の整え方。"""
    rows = []
    for item in report.criteria_results:
        status = criterion_status(report.made_by, item.satisfied)
        steps = list(item.steps)
        rows.append(
            {
                "id": item.id, "item": line(clip(item.text)) if item.text else line(item.id), "status": status, "status_text": STATUS_TEXTS[status],
                "value": line(item.value), "steps": steps, "steps_text": steps_text(steps) or NO_STEPS_TEXT,
            }
        )
    evidence = []
    for item in report.evidence:
        steps = list(item.steps)
        evidence.append({"fact_id": item.fact_id, "command": line(item.command), "statement": line(item.statement), "steps": steps, "steps_text": steps_text(steps)})
    criteria = []
    for item, row in zip(report.criteria_results, rows, strict=True):
        criteria.append({"id": item.id, "text": line(item.text), "status": row["status"], "status_text": row["status_text"]})
    note = LIMIT_NOTE if report.stopped_by_limit else (CODE_NOTE if report.made_by == "code" else "")
    next_steps = [text(item) for item in report.next_steps]
    is_change = bool(getattr(report, "is_change", False))
    return {
        "note": note,
        "achievement": achievement(report),
        "is_change": is_change,
        # 見出しも並びに入れる（画面・コピー・保存・CLI が同じ見出しを使う。変更の依頼は「次にできること」。REQ-83）
        "heads": {
            "conclusion": HEAD_CONCLUSION, "table": HEAD_TABLE, "unknowns": HEAD_UNKNOWNS, "next": HEAD_NEXT_CHANGE if is_change else HEAD_NEXT,
            "hops": HEAD_HOPS, "detail": HEAD_DETAIL,
        },
        # ［端末に入れる］にできるコマンド（変更の依頼のときだけ。次の対応の文の、1行のコードの囲み）
        "commands": insertable_commands(next_steps) if is_change else [],
        "intro": text(report.intro) if report.intro else "",
        "conclusion": text(report.conclusion),
        "columns": list(TABLE_COLUMNS),
        "rows": rows,
        "unknowns": [text(item) for item in report.unknowns],
        "next_steps": next_steps,
        "hops": [line(item.line()) for item in getattr(report, "hops", ())],
        "evidence": evidence,
        "criteria": criteria,
    }



def _cell(value: str) -> str:
    """表のセルの文字。縦線は全角に替え、改行は空白にする（表が崩れないように）。"""
    return " ".join(value.replace("|", "｜").split())


def _indented(value: str, indent: str) -> list[str]:
    parts = value.split("\n")
    return [parts[0], *(f"{indent}{part}" if part else "" for part in parts[1:])]


def layout_text(layout: dict[str, Any]) -> str:
    """並びから、色の無い文字（Markdown に近い形）を作る。CLI の出力・コピー・テキストファイルの保存が共通に使う。"""
    lines: list[str] = []
    if layout["note"]:
        lines.append(layout["note"])
    if layout["intro"]:
        lines.append(layout["intro"])
    if layout["achievement"]["text"]:
        lines.append(f"達成状況：{layout['achievement']['text']}")
    heads = layout.get("heads") or {}
    lines += [f"【{heads.get('conclusion', HEAD_CONCLUSION)}】", layout["conclusion"], ""]
    lines.append(f"【{heads.get('table', HEAD_TABLE)}】")
    if layout["rows"]:
        lines.append("| " + " | ".join(layout["columns"]) + " |")
        lines.append("| " + " | ".join("---" for _ in layout["columns"]) + " |")
        for row in layout["rows"]:
            lines.append("| " + " | ".join(_cell(cell) for cell in (row["item"], row["status_text"], row["value"], row["steps_text"])) + " |")
    else:
        lines.append(NONE_TEXT)
    lines += ["", f"【{heads.get('unknowns', HEAD_UNKNOWNS)}】"]
    lines += ["- " + "\n".join(_indented(item, "  ")) for item in layout["unknowns"]] or [NONE_TEXT]
    lines += ["", f"【{heads.get('next', HEAD_NEXT)}】"]
    if layout["next_steps"]:
        for number, item in enumerate(layout["next_steps"], start=1):
            lines.append(f"{number}. " + "\n".join(_indented(item, "   ")))
    else:
        lines.append(NONE_TEXT)
    if layout["hops"]:
        lines += ["", f"【{heads.get('hops', HEAD_HOPS)}】"]
        lines += [f"- {item}" for item in layout["hops"]]
    lines += ["", f"【{heads.get('detail', HEAD_DETAIL)}】", "根拠："]
    if layout["evidence"]:
        for item in layout["evidence"]:
            where = f"{item['steps_text']} " if item["steps_text"] else ""
            lines.append(f"- {where}「{item['command']}」：{item['statement']}")
    else:
        lines.append(NONE_TEXT)
    lines.append("完了条件：")
    if layout["criteria"]:
        lines += [f"- {item['id']} {item['text']}：{item['status_text']}" for item in layout["criteria"]]
    else:
        lines.append(NONE_TEXT)
    return "\n".join(lines)


__all__ = [
    "CODE_NOTE",
    "COMMAND_LIMIT",
    "HEAD_NEXT",
    "HEAD_NEXT_CHANGE",
    "LIMIT_NOTE",
    "STATUS_MET",
    "STATUS_NOT_MET",
    "STATUS_PARTIAL",
    "STATUS_TEXTS",
    "STATUS_UNVERIFIED",
    "achievement",
    "build_layout",
    "criterion_status",
    "insertable_commands",
    "layout_text",
    "steps_text",
]
