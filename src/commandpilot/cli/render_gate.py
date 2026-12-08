"""送信ゲートが人に聞く・知らせる文を作る（CLI 用。REQ-37。ADR-0013 決定3・ADR-0015 決定5）。

文を作るだけで、聞いたり読んだりしない（それは ``cli/ask_tty.py``）。機器から来た文字（プロンプトの行・コマンドなど）は、制御文字を ``\\xNN`` にして出す
（端末を操作する文字が、承認の画面に混ざらないように）。承認の問いには、機器名・ホスト名・段階と単位・素のコマンド・実際に送る文字（目印つき）・
分類と理由・印・オフにしている必ず承認の項目を、全部出す。

見えない文字の直し方と、「送れたか不明」「人に操作を渡す」の場面の文は、画面（AI の欄）と同じものを使うため ``safety/gate/texts.py`` にある（REQ-45）。
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from commandpilot.safety.gate import port as port_module
from commandpilot.safety.gate.port import (
    ApprovalQuestion,
    HandoverQuestion,
    LongStallQuestion,
    SendUnknownQuestion,
    TargetMismatchQuestion,
)
from commandpilot.safety.gate.texts import (
    HANDOVER_DEFAULT,
    HANDOVER_TEXTS,
    SCENE_DEFAULT,
    SCENE_TEXTS,
    category_plain,
    decision_plain,
    safe,
    unit_text,
)

if TYPE_CHECKING:  # 型の注釈だけ（CLI の起動で分類・ゲート本体まで読み込まない）
    from commandpilot.safety.gate.result import GateResult


def render_approval(question: ApprovalQuestion) -> str:
    rows = [
        "承認が要ります" if question.reply_to is None else "承認が要ります（機器の確認の質問への答えです）",
        "  OK が要る理由：",  # 理由を一番上に（決定者 2026-12-09。画面と同じ並び）
        *[f"    - {text}" for text in question.need_reasons],
        f"  機器名：{safe(question.device)}",
        f"  ホスト名：{safe(question.hostname) if question.hostname else '（未登録）'}",
        f"  段階：{question.stage_label}　単位：{unit_text(question.unit_effective)}",
    ]
    if question.unit_note:
        rows.append(f"  注記：{question.unit_note}")
    rows.append("  コマンド（素の文字）：" if question.reply_to is None else "  元のコマンド（素の文字）：")
    rows += [f"    {safe(command)}" for command in question.commands]
    if question.reply_to is not None:
        rows.append("  機器の質問（画面の最後の行）：")
        rows.append(f"    {safe(question.reply_to)}")
        rows.append("  送る答え（空なら Enter だけ）：")
        rows.append(f"    {safe(question.reply or '')}")
    else:
        rows.append("  実際に送る文字（終わりの目印つき）：")
        rows += [f"    {safe(text)}" for text in question.send_texts]
    many = len(question.lines) > 1
    rows.append("  分類と理由：")
    for number, line in enumerate(question.lines, start=1):
        head = f"{number}行目 " if many else ""
        marks = f"　印：{'・'.join(line.marks)}" if line.marks else ""
        need = "　← 承認が要る行" if many and number in getattr(question, "need_lines", ()) else ""
        rows.append(f"    {head}{category_plain(line.category_label)}{marks}{need}")
        if decision_plain(getattr(line, "decision", "")):
            rows.append(f"      判定のしかた：{decision_plain(line.decision)}")
        if line.opaque:
            rows.append("      中身の見えない実行：はい（LLM に聞かず「わからない」にしています）")
        if line.danger_words:
            rows.append(f"      危険のコマンド名が後ろにある：{safe('・'.join(line.danger_words))}（LLM に聞かず「わからない」にしています）")
        if line.llm_judgment:
            rows.append(f"      LLM の判定：{safe(line.llm_judgment)}")
        rows += [f"      - {safe(text)}" for text in line.reasons]
    if question.heavy_read:
        rows.append("  「重い」の印：参照系ですが、機器や回線に負荷がかかるおそれがあります")
    if question.must_off:
        rows.append(f"  必ず承認をオフにしている項目：{'・'.join(question.must_off)}")
    if question.ai_shell_note:
        rows.append(f"  AI 用のシェル：{safe(question.ai_shell_note)}")
    hop = getattr(question, "hop", None)
    if hop is not None:  # ほかの機器への乗り込み（REQ-65）
        rows.append(f"  乗り込み：{safe(hop.source)} → {safe(hop.dest)}（行き先のフォルダ：{safe(hop.dest_folder)}）")
        replaced = getattr(hop, "host_replaced", "")
        if replaced:  # 名前を登録のホストに置き換えた（REQ-88）
            rows.append(f"  行き先の名前を、機器一覧に登録したアドレスに置き換えました：{safe(replaced)}")
            rows.append(f"  AI の案（アドレスに置き換える前）：{safe(hop.ai_proposal)}")
        else:
            rows.append(f"  AI の案（ユーザーを足す前）：{safe(hop.ai_proposal)}")
        if getattr(hop, "route_order", ""):  # 道の選び方（REQ-67）：選ぶ順・登録の経路の中身・ホストキーを確認できないこと
            rows.append(f"  道の選び方：{safe(hop.route_order)}")
            rows.append(f"  登録の経路：{safe(hop.route_a)}")
            rows.append(f"  注意：{safe(hop.hostkey_note)}")
        if getattr(hop, "added", ()):
            rows.append(f"  CommandPilot が足したもの：{safe('・'.join(hop.added))}")
        if getattr(hop, "skipped", ()):
            rows.append(f"  付けなかった項目：{safe('・'.join(hop.skipped))}")
    return "\n".join(rows)


def render_standing_offer(question: ApprovalQuestion) -> str:
    """「常に承認」の申し出（承認の問いに申し出があるとき）。語を番号付きで出す。"""
    offer = question.standing_offer
    if offer is None:
        return ""
    rows = [
        f"「常に承認」を選べます（覚える先：フォルダ「{safe(offer.folder)}」。次から、同じ形のコマンドを参照系として扱い、承認なしで送ります）",
        "  コマンドの語（番号）：",
    ]
    rows += [f"    {number}: {safe(word)}" for number, word in enumerate(offer.words, start=1)]
    return "\n".join(rows)


def render_send_unknown(question: SendUnknownQuestion) -> str:
    scene = SCENE_TEXTS.get(question.scene, SCENE_DEFAULT)
    after = "\n  送った後に切れました（コマンドは機器へ送られています）" if question.after_sent else ""
    return (
        f"送られましたか？\n  機器名：{safe(question.device)}\n  コマンド：{safe(question.command)}\n"
        f"  状況：{scene}{after}\n  自動では送り直しません（2回実行されると困るコマンドがあるため）。端末の画面で確かめてください"
    )


def render_target_mismatch(question: TargetMismatchQuestion) -> str:
    seen = safe(question.prompt_host) if question.prompt_host else "（プロンプトから読めませんでした）"
    label = port_module.registered_label(question.registered_origin)
    shown_label = f"{label}のホスト名" if not question.registered_origin else label
    return (
        f"接続先が{label}と合いません\n"
        f"  機器名：{safe(question.device)}\n  {shown_label}：{safe(question.registered_host)}\n"
        f"  プロンプトのホスト名：{seen}\n  画面の最後の行：{safe(question.prompt_line)}\n"
        "  別の機器につながっているかもしれません"
    )


def render_long_stall(question: LongStallQuestion) -> str:
    return (
        f"長く止まっています（{question.stalled_seconds:.0f} 秒）\n  機器名：{safe(question.device)}\n  コマンド：{safe(question.command)}\n"
        "  時間では打ち切りません。待つ・人が操作する・中止する、から選んでください"
    )


def render_handover(question: HandoverQuestion) -> str:
    text = HANDOVER_TEXTS.get(question.kind, HANDOVER_DEFAULT)
    rows = [f"人に操作を渡します（機器名：{safe(question.device)}）", f"  {text}"]
    if question.command:
        rows.append(f"  コマンド：{safe(question.command)}")
    if question.detail:
        rows.append(f"  詳しく：{safe(question.detail)}")
    rows += [f"  {safe(note)}" for note in question.notes]
    return "\n".join(rows)


def render_stop(result: GateResult) -> str:
    """止まったゲートの結果を、理由・説明・次にできることの順に出す（ADR-0013 決定3）。"""
    if result.stop is None:
        return "止まっていません（送ってよい判定です）"
    rows = [f"止まりました：{result.stop.title}", f"  {result.stop.explanation}"]
    if result.stop_detail:
        rows.append(f"  詳しく：{safe(result.stop_detail)}")
    for example in result.never_ends_examples:
        rows.append(f"  例：{safe(example.before)} → {safe(example.after)}")
    rows.append("  次にできること：" + "・".join(action.label for action in result.stop.next_actions))
    return "\n".join(rows)
