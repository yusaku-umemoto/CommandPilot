"""承認が必要かの表（ADR-0015 決定1〜3。REQ-37）。

段階（手動・半自動・自動）と、行の分類・印と、承認必須の4項目（わからない・外部への送信・接続が切れるおそれ・危険）から、承認の要否を決める。
この表の組み立て以外に、承認の要否を決める場所は無い。

| 分類 | 手動 | 半自動 | 自動 |
|---|---|---|---|
| 読み取り | 要る | 要らない | 要らない |
| 変更 | 要る | 要る | 要らない |
| 危険 | 要る | 要る | 「危険」の承認必須がオンなら要る |
| わからない | 要る | 要る | 「分類不明」の承認必須がオンなら要る（オフなら変更と同じ） |

- 「外部への送信」の印は、承認必須の「外部への送信」がオンなら、段階によらず要る（例外：宛先とポート1つだけの ``nc -z``。印は残すが、この項目は当てない。
  手動の段階と AI 用のシェルの理由は今までどおり。REQ-66・決定者 2026-11-22）。「接続が切れるおそれ」の印も同じ（その項目がオンなら）
- 高負荷の読み取りのフラグは承認の要否を変えない（手動ではほかの読み取りと同じく要る）。高負荷のフラグを出すだけ。秘密ファイルのフラグも要否に影響しない
- 「続けて送る」まとまり（ADR-0027 決定4）は、行ごとに決めて、1行でも要れば全体に OK を取る。見せる分類は、いちばん重い行のもの
- AI 用のシェル（REQ-63）の確かめが通らなかった・外へ出た間は、段階・分類によらず（読み取りも）承認が必要（ai_shell_reason。理由を添える）。
  「常に承認」に当たった行は、分類の側で「読み取り」になるので、この表は特別扱いしない（半自動・自動は OK なし、手動は要る）
- 承認必須の値は、呼ぶ側が渡す（今効いている値＝保護された設定の効く値。手で下げた値は画面で確かめるまで効かない。その場で打つ接続はすべてオン）
- 単位は、この依頼では「1手ごと」だけを作る。設定が「計画を1回」でも1手ごとに聞き、そのことを注記に書く（「計画を1回」は変更の流れの依頼書）
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Final

from commandpilot.safety.classify import Category, Classification, Mark
from commandpilot.settings.config import ApprovalStage, ApprovalUnit
from commandpilot.settings.devices import model

STAGE_LABELS: Final = {ApprovalStage.MANUAL: "手動", ApprovalStage.SEMI_AUTO: "半自動", ApprovalStage.AUTO: "自動"}
UNIT_LABELS: Final = {ApprovalUnit.PER_STEP: "ステップごと", ApprovalUnit.PER_PLAN: "計画ごと"}

AI_SHELL_MANUAL: Final = "ai_shell_manual"  # REQ-63：AI 用シェルが使えない間は、読み取りも含めてすべて承認が必要

PER_PLAN_NOTE: Final = "承認単位は「計画ごと」に設定されていますが、現在はステップごとに承認を求めます"


@dataclass(frozen=True)
class NeedReason:
    """承認が必要な理由1つ。``code`` は試験と作業記録が使う名前、``text`` は人が読む文。"""

    code: str
    text: str
    line: int = 0  # 理由のもとになった行（1 から。行に依らない理由は 0）。承認の画面で、承認が要る行に印を付ける


@dataclass(frozen=True)
class ApprovalNeed:
    required: bool
    reasons: tuple[NeedReason, ...]
    heavy_read: bool
    must_off: tuple[str, ...]  # オフにしている承認必須の項目の表示名
    unit_configured: ApprovalUnit
    unit_effective: ApprovalUnit
    unit_note: str


def effective_unit(configured: ApprovalUnit) -> tuple[ApprovalUnit, str]:
    """いま使う単位と、設定と違うときの注記。この依頼では「1手ごと」だけ。"""
    if configured is ApprovalUnit.PER_STEP:
        return ApprovalUnit.PER_STEP, ""
    return ApprovalUnit.PER_STEP, PER_PLAN_NOTE


def _on(must_approve: Mapping[str, bool], item: str) -> bool:
    """承認必須の項目がオンか。値が無い項目はオン（安全側）。"""
    return bool(must_approve.get(item, True))


def line_reasons(
    stage: ApprovalStage, line: Classification, must_approve: Mapping[str, bool], ai_shell_reason: str | None = None
) -> tuple[NeedReason, ...]:
    """1行に承認が必要な理由。空なら承認なしで送信する。

    ai_shell_reason（REQ-63）：AI 用のシェルの確かめが通らなかった・外へ出た、の理由。あれば、段階・分類によらず（読み取りも）承認が必要。
    """
    found: list[NeedReason] = []
    if ai_shell_reason:
        found.append(NeedReason(AI_SHELL_MANUAL, f"AI 用シェルを使えないため、すべてのコマンドが承認必須です（{ai_shell_reason}）"))
    category = line.category
    if stage is ApprovalStage.MANUAL:
        found.append(NeedReason("stage_manual", "承認モードが手動のため、参照系コマンドを含めて承認が必要です"))
    elif stage is ApprovalStage.SEMI_AUTO:
        if category is Category.CHANGE:
            found.append(NeedReason("stage_change", "承認モードが半自動で、変更コマンドのため承認が必要です"))
        elif category is Category.DANGER:
            found.append(NeedReason("stage_danger", "承認モードが半自動で、危険なコマンドのため承認が必要です"))
        elif category is Category.UNKNOWN:
            found.append(NeedReason("stage_unknown", "承認モードが半自動で、分類不明のコマンドのため承認が必要です"))
    else:
        if category is Category.DANGER and _on(must_approve, model.APPROVE_DANGEROUS):
            found.append(NeedReason("must_danger", "危険なコマンドは承認必須です（「危険」の承認必須がオン）"))
        elif category is Category.UNKNOWN and _on(must_approve, model.APPROVE_UNKNOWN):
            found.append(NeedReason("must_unknown", "分類不明のコマンドは承認必須です（「分類不明」の承認必須がオン）"))
    # 宛先とポート1つの nc -z だけは、印を残したまま、承認必須「外部への送信」を当てない（REQ-66。決定者 2026-11-22）。手動・AI 用シェルの理由は上のとおり
    if line.has(Mark.EXTERNAL_SEND) and not line.port_probe and _on(must_approve, model.APPROVE_OUTBOUND):
        found.append(NeedReason("must_outbound", "外部への送信は承認必須です（「外部への送信」の承認必須がオン）"))
    if line.has(Mark.CONNECTION_LOSS) and _on(must_approve, model.APPROVE_DISCONNECT_RISK):
        found.append(NeedReason("must_disconnect_risk", "接続が切れるおそれがあるため承認必須です（「接続が切れるおそれ」の承認必須がオン）"))
    return tuple(found)


def hop_reasons(
    stage: ApprovalStage, source_must: bool, dest_must: bool, ai_shell_reason: str | None = None
) -> tuple[NeedReason, ...]:
    """乗り込みの行（REQ-65）の承認の理由。分類と段階の表・「外への送信」は当てない。次の順に見る：
    AI 用のシェルの理由（全部人の承認）・段階が手動（いつも承認）・乗り込み元か行き先のどちらかで承認必須「乗り込み」がオン。
    どれにも当たらなければ空（半自動・自動は、承認なしで送る）。"""
    found: list[NeedReason] = []
    if ai_shell_reason:
        found.append(NeedReason(AI_SHELL_MANUAL, f"AI 用シェルを使えないため、すべてのコマンドが承認必須です（{ai_shell_reason}）"))
    if stage is ApprovalStage.MANUAL:
        found.append(NeedReason("stage_manual", "承認モードが手動のため、参照系コマンドを含めて承認が必要です"))
    if source_must or dest_must:
        found.append(NeedReason("must_hop", "ほかの機器への乗り込みは承認必須です（「ほかの機器への乗り込み」の承認必須がオン）"))
    return tuple(found)


def heaviest(lines: Sequence[Classification]) -> Classification:
    """いちばん重い行（危険 → わからない → 変更 → 読み取り。同じ重さなら先の行）。"""
    best = lines[0]
    for line in lines[1:]:
        if line.category.weight > best.category.weight:
            best = line
    return best


def decide(
    stage: ApprovalStage,
    lines: Sequence[Classification],
    must_approve: Mapping[str, bool],
    unit: ApprovalUnit = ApprovalUnit.PER_STEP,
    ai_shell_reason: str | None = None,
    hop: bool = False,
    hop_dest_must: bool = True,
) -> ApprovalNeed:
    """承認の要否。1行でも要れば全体に要る。

    ``hop``（REQ-65）：乗り込みの行。真のときは表を使わず ``hop_reasons`` で決める。``hop_dest_must`` は行き先のフォルダの承認必須「乗り込み」の値
    （乗り込み元の値は ``must_approve`` の中）。"""
    reasons: list[NeedReason] = []
    many = len(lines) > 1
    if hop:
        reasons.extend(hop_reasons(stage, _on(must_approve, model.APPROVE_HOP), bool(hop_dest_must), ai_shell_reason))
    else:
        for number, line in enumerate(lines, start=1):
            for found in line_reasons(stage, line, must_approve, ai_shell_reason):
                text = f"{number}行目：{found.text}" if many else found.text
                reasons.append(NeedReason(found.code, text, number))
    effective, note = effective_unit(unit)
    return ApprovalNeed(
        required=bool(reasons),
        reasons=tuple(reasons),
        heavy_read=any(line.has(Mark.HEAVY_READ) for line in lines),
        must_off=model.must_approve_off_items(dict(must_approve)),
        unit_configured=unit,
        unit_effective=effective,
        unit_note=note,
    )
