"""パーツが呼ぶたびに、使う LLM のプロファイルを決める（REQ-57 B-2。ADR-0020 の 2026-11-21 の注記・ADR-0017 の 2026-11-21 の注記）。

機器に結び付いた調査の流れ（``flow run investigate --device``・画面の AI の欄）の中だけで使う。パーツが LLM を呼ぶたびに、次の順に決める：

1. パーツごとの設定（config.toml の ``[llm.part_profiles]``）
2. 役割（part.toml の ``model``：fast・strong）の設定（``fast_profile``・``strong_profile``）
3. 主のプロファイル（AI の欄・``--profile`` で選んだもの）

決まったものが主と違うときは、**送る前に**「その機器のフォルダの許可」を含めて送れるかを関所で確認する（``Gateway.can_send``。送らない・
数えない）。プロファイルが無い・フォルダで許可されていない・キーが無い／形式の検査で送れない、のどれかなら、主のプロファイルで代わりに呼ぶ。
代わりに呼んだことは、作業記録（出来事 ``profile_substituted``：パーツ・役割・決めたもの・呼んだもの・理由。毎回）と進み具合の通知
（``SubstitutionProgress``：作業ごとに、同じパーツ・同じ理由は1回）に残す。関所は送る直前にも許可を毎回確認するので、許可の無い先には送らない。

機器に関係しない処理（``logs investigate``（``--device`` なし）・ログ名の規則を AI に考えてもらう）では、
役割の設定を当てず、明示して選んだ主のプロファイルだけで呼ぶ（このファイルを使わない。ADR-0017 決定2）。

パーツの日本語の名前の表（画面と CLI の両方が使う）もここに持つ。part.toml には足さない（ADR-0020 の part.toml の項目は変えない）。
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from commandpilot.flows import progress as pg
from commandpilot.flows.llm_scope import LlmScope
from commandpilot.llm.gateway import FolderGrant, Gateway, GatewayRequest, reasons
from commandpilot.parts.spec import PRODUCT_FRAGMENTS_DIR, PRODUCT_PARTS_DIR, PartError, part_folders, read_spec
from commandpilot.settings.config import LlmRoles
from commandpilot.settings.llm_profiles import LlmProfile, LlmProfiles

ROLE_FAST: Final = "fast"
ROLE_STRONG: Final = "strong"
ROLES: Final = (ROLE_FAST, ROLE_STRONG)

# パーツの日本語の名前（画面の表。表に無いパーツはフォルダの名前を出す）
PART_LABELS: Final = {
    "intake": "依頼の整理",
    "read_output": "出力の解析",
    "read_judge": "参照系判定",
    "next_step": "次のコマンドの選定",
    "report": "レポート作成",
    "log_name_rule": "ログファイル名の作成",
    "app_action": "アプリの操作の判定",
    "device_list": "機器一覧の読み方",
    "usage_answer": "使い方の質問への答え",
}
# 機器に関係しない処理だけで使うパーツ（役割の設定を当てない。画面の「詳細設定（パーツごと）」にも出さない）
NON_DEVICE_PARTS: Final = frozenset({"log_name_rule", "app_action", "device_list", "usage_answer"})  # device_list（REQ-97。機器の一覧の読み方）・usage_answer（REQ-99。使い方の質問への答え）も同じ。app_action（REQ-96）は、AI の欄で選んだプロファイル（接続中のタブはフォルダが許可したもの）に送る

EVENT_SUBSTITUTED: Final = "profile_substituted"  # 作業記録の出来事の名前

SOURCE_PART: Final = "part"
SOURCE_ROLE: Final = "role"
SOURCE_MAIN: Final = "main"

_NO_PERMISSION_REASONS = frozenset(
    {reasons.NO_PERMISSION, reasons.PROFILE_MISMATCH, reasons.FOLDER_PERMISSION_UNAVAILABLE, reasons.FOLDER_NOT_ALLOWED}
)
_NOT_FOUND_REASONS = frozenset({reasons.PROFILE_NOT_FOUND, reasons.PROFILES_MISSING, reasons.PROFILES_INVALID})
_KEY_REASONS = frozenset({reasons.KEY_MISSING, reasons.KEY_INVALID, reasons.KEY_VAULT_UNAVAILABLE})
_OTHER_REASON_TEXT = {
    reasons.MODEL_MISSING: "モデルが未設定",
    reasons.SETTING_INVALID: "送信設定がポリシーに合わない",
    reasons.PRICE_MISSING: "モデルの単価が未設定",
    reasons.LIMIT_KIND_UNAVAILABLE: "選んだ上限の種類が使用できない（トークン数を取得できない・ローカルの LLM で費用 など）",
    reasons.CLIENT_UNAVAILABLE: "接続パーツ（openai・CLI）が使用できない",
}


def part_label(name: str) -> str:
    return PART_LABELS.get(name, name)


@dataclass(frozen=True)
class PartInfo:
    """パーツ1つの情報（part.toml から作る）。"""

    name: str
    role: str
    label: str


def product_part_names(parts_dir: Path = PRODUCT_PARTS_DIR) -> tuple[str, ...]:
    """製品のパーツの名前（フォルダの名前。part.toml のあるもの）。"""
    return tuple(folder.name for folder in part_folders(parts_dir))


def product_parts(parts_dir: Path = PRODUCT_PARTS_DIR, fragments_dir: Path = PRODUCT_FRAGMENTS_DIR) -> tuple[PartInfo, ...]:
    """製品のパーツと、その役割（part.toml の ``model``）。手で書いた一覧は持たない。読めないパーツは除く。"""
    found: list[PartInfo] = []
    for folder in part_folders(parts_dir):
        try:
            spec = read_spec(folder, fragments_dir)
        except PartError:
            continue
        found.append(PartInfo(spec.name, spec.model, part_label(spec.name)))
    order = {name: index for index, name in enumerate(PART_LABELS)}  # 画面の表の順（表に無いパーツは後ろ。名前順）
    return tuple(sorted(found, key=lambda info: (order.get(info.name, len(order)), info.name)))


def device_parts(parts_dir: Path = PRODUCT_PARTS_DIR, fragments_dir: Path = PRODUCT_FRAGMENTS_DIR) -> tuple[PartInfo, ...]:
    """機器に結び付いた調査の流れで使うパーツ（役割の設定が効くパーツ。画面の「詳細設定（パーツごと）」の行）。"""
    return tuple(info for info in product_parts(parts_dir, fragments_dir) if info.name not in NON_DEVICE_PARTS)


@dataclass(frozen=True)
class RoleSettings:
    """実際に効く役割・パーツごとの設定（config.toml の ``[llm]`` から、知らないパーツの名前を除いたもの）と、警告。"""

    fast: str = ""
    strong: str = ""
    parts: tuple[tuple[str, str], ...] = ()
    warnings: tuple[str, ...] = ()

    def of_role(self, role: str) -> str:
        return {ROLE_FAST: self.fast, ROLE_STRONG: self.strong}.get(role, "")

    def of_part(self, part_name: str) -> str:
        return dict(self.parts).get(part_name, "")

    @property
    def configured(self) -> bool:
        return bool(self.fast or self.strong or self.parts)


def effective_roles(roles: LlmRoles, known_parts: Iterable[str]) -> RoleSettings:
    """``[llm]`` の値から、実際に効く設定を作る。知らないパーツの名前・機器に関係しない処理のパーツの行は使わず、警告に残す（値は入れない）。"""
    known = set(known_parts)
    parts: list[tuple[str, str]] = []
    warnings = list(roles.warnings)
    for name, profile_id in roles.part_profiles:
        if name not in known:
            warnings.append(f"[llm.part_profiles] 不明なパーツ名（{name}）の行は使用しません")
        elif name in NON_DEVICE_PARTS:
            warnings.append(f"[llm.part_profiles] {part_label(name)}（{name}）は機器に関係しない処理で使うパーツなので、この行は使用しません")
        else:
            parts.append((name, profile_id))
    return RoleSettings(roles.fast_profile, roles.strong_profile, tuple(parts), tuple(warnings))


def substitution_text(role: str, part: str, decided_name: str, called_name: str, reason: str) -> str:
    """「fast（出力の読み取り）は「〈名前〉」の許可がないので、「〈主の名前〉」で代わりに使用しました」の形の文。"""
    subject = f"「{decided_name}」" if decided_name else "指定したプロファイル"
    if reason in _NOT_FOUND_REASONS:
        why = "指定したプロファイルが見つからない" if not decided_name else f"{subject}が見つからない"
    elif reason in _NO_PERMISSION_REASONS:
        why = f"{subject}の許可がない"
    elif reason in _KEY_REASONS:
        why = f"{subject}のキーが使用できない"
    else:
        why = f"{subject}は送信できない状態（{_OTHER_REASON_TEXT.get(reason, reason)}）"
    head = f"{role}（{part_label(part)}）" if role else part_label(part)
    return f"{head}は{why}ので、「{called_name}」で代わりに使用しました"


@dataclass(frozen=True)
class Decision:
    """1回の呼び出しで決めた結果。decided_id は決めたプロファイル、called_id は実際に呼ぶプロファイル。reason は代わりに呼ぶ理由（無ければ空）。"""

    part: str
    role: str
    source: str
    decided_id: str
    called_id: str
    reason: str = ""

    @property
    def substituted(self) -> bool:
        return self.reason != ""


Record = Callable[[str, dict[str, Any]], Any]
Notify = Callable[[pg.Progress], None]


class RoleRouter:
    """パーツが呼ぶたびに、使うプロファイルを決める（機器に結び付いた調査の流れ用）。

    ``record(出来事の名前, 欄)`` は作業記録の書き口、``notify`` は進み具合の通知の口（どちらも省ける）。
    """

    def __init__(
        self,
        *,
        gateway: Gateway,
        device: str,
        main_id: str,
        roles: RoleSettings,
        record: Record | None = None,
        notify: Notify | None = None,
        scope: LlmScope | None = None,
    ) -> None:
        self._scope = scope  # 乗り込んだ先の機器も許可を見る（REQ-65）。無ければ、今までと同じ（機器1台）
        self._gateway = gateway
        self._device = device
        self._main_id = main_id
        self._roles = roles
        self._record = record
        self._notify = notify
        self._told: set[tuple[str, str, str]] = set()

    @property
    def roles(self) -> RoleSettings:
        return self._roles

    def decide(self, part: str, role: str) -> Decision:
        """パーツごと → 役割 → 主 の順に決め、主と違えば送れるかを確認する。送れなければ主で代わりに呼ぶ。送らない。"""
        decided, source = self._main_id, SOURCE_MAIN
        by_part = self._roles.of_part(part)
        by_role = self._roles.of_role(role)
        if by_part:
            decided, source = by_part, SOURCE_PART
        elif by_role:
            decided, source = by_role, SOURCE_ROLE
        if decided == self._main_id:
            return Decision(part, role, source, decided, self._main_id)
        reason = self._gateway.can_send(decided, self._grant(decided))
        if reason is None:
            return Decision(part, role, source, decided, decided)
        return Decision(part, role, source, decided, self._main_id, reason)

    def _grant(self, profile_id: str) -> FolderGrant:
        return self._scope.grant(profile_id) if self._scope is not None else FolderGrant(self._device, profile_id)

    def route(self, request: GatewayRequest) -> str:
        """この依頼を送るプロファイルの id を返す。代わりに呼ぶときは、作業記録と進み具合に残す。"""
        decision = self.decide(request.part_name, request.role)
        if decision.substituted:
            self._tell(decision)
        return decision.called_id

    def _name_of(self, profile_id: str) -> str:
        summary = self._gateway.profile_summary(profile_id)
        return summary[0] if summary is not None else ""

    def _tell(self, decision: Decision) -> None:
        decided_name = self._name_of(decision.decided_id)
        called_name = self._name_of(decision.called_id) or decision.called_id
        if self._record is not None:
            self._record(
                EVENT_SUBSTITUTED,
                {
                    "part": decision.part,
                    "role": decision.role,
                    "source": decision.source,
                    "decided_profile": {"id": decision.decided_id, "name": decided_name},
                    "called_profile": {"id": decision.called_id, "name": called_name},
                    "reason": decision.reason,
                },
            )
        key = (decision.part, decision.decided_id, decision.reason)
        if key in self._told or self._notify is None:
            return
        self._told.add(key)
        text = substitution_text(decision.role, decision.part, decided_name, called_name, decision.reason)
        self._notify(pg.SubstitutionProgress(decision.part, decision.role, decided_name, called_name, decision.reason, text))

    def targets(self) -> tuple[pg.LlmTarget, ...]:
        """状態の帯に出す、使う送り先の全部（主と違う送り先を使う役割・パーツがあるときだけ。無ければ空）。

        役割は strong・fast の順、その後にパーツごとの設定。送れない（代わりに呼ぶ）ものは、主の送り先に「代わり」の印を付ける。
        """
        entries: list[tuple[str, str, str]] = []  # (表示名, 決めたプロファイル, パーツの名前（役割のときは空））
        for role in (ROLE_STRONG, ROLE_FAST):
            entries.append((role, self._roles.of_role(role) or self._main_id, ""))
        for part, profile_id in self._roles.parts:
            entries.append((part_label(part), profile_id, part))
        if all(decided == self._main_id for _label, decided, _part in entries):
            return ()
        out: list[pg.LlmTarget] = []
        for label, decided, _part in entries:
            substituted = False
            called = decided
            if decided != self._main_id:
                if self._gateway.can_send(decided, self._grant(decided)) is not None:
                    called, substituted = self._main_id, True
            summary = self._gateway.profile_summary(called)
            name, destination = summary if summary is not None else (called, "")
            out.append(pg.LlmTarget(label, name, destination, substituted))
        return tuple(out)


def dry_run_profile(
    roles: RoleSettings,
    *,
    part: str,
    role: str,
    main: LlmProfile,
    profiles: LlmProfiles,
    allows: Callable[[str], bool],
) -> LlmProfile:
    """``--dry-run`` で、パーツに決まるプロファイル。存在とフォルダの許可だけで決める（キーは読まない・送らない）。"""
    decided = roles.of_part(part) or roles.of_role(role)
    if not decided or decided == main.id:
        return main
    found = profiles.get(decided)
    if found is None or not allows(decided):
        return main
    return found


def targets_text(targets: Iterable[pg.LlmTarget]) -> str:
    """「strong 〈名前〉（接続先）／fast 〈名前〉（接続先）」の形（状態の帯・CLI の通知）。"""
    return "／".join(target.text() for target in targets)


def known_roles(config_roles: LlmRoles) -> RoleSettings:
    """製品のパーツの名前を「知っているパーツ」として、効く設定を作る（画面・CLI が使う）。"""
    return effective_roles(config_roles, product_part_names())


__all__ = [
    "EVENT_SUBSTITUTED",
    "NON_DEVICE_PARTS",
    "PART_LABELS",
    "ROLES",
    "ROLE_FAST",
    "ROLE_STRONG",
    "Decision",
    "PartInfo",
    "RoleRouter",
    "RoleSettings",
    "device_parts",
    "dry_run_profile",
    "effective_roles",
    "known_roles",
    "part_label",
    "product_part_names",
    "product_parts",
    "substitution_text",
    "targets_text",
]
