"""実際に効かせる値を決める（REQ-25。ADR-0005 決定4）。

ファイルの値と「最後に画面で保存した値」を比べて、**安全なほう**を効く値にする。こうすると、手で下げた値は効かず、
手で上げた値はすぐ効く。

- 承認の段階：手動 ＞ 半自動 ＞ 自動 の順で、厳しいほう
- LLM の許可：両方で許可しているプロファイルだけ（共通部分）。「すべてのプロファイル」（REQ-70）は、両方がすべてのときだけすべて。
  片方だけすべてなら、もう片方の並びを使う。全体の既定（[safety] llm_profiles_default）も、同じ決め方
- 必ず承認：項目ごとに、どちらかがオンならオン
- ホスト鍵の自動許可：両方がオンのときだけオン
- REQ-63：常に承認は、ファイルの効く一覧と保存した効く一覧の両方にある件だけ（中身で比べる）。AI のシェルの2つの設定（環境変数の引き継ぎ・
  シェルの設定の読み込み）は、両方がオンのときだけオン（最上位まで引き継ぐならオフ）

REQ-75：RAG で検索する案件（フォルダに結ぶ）は、ファイルの効く並びと保存した効く並びの共通部分（ファイルの並びの順）。記録の無いフォルダは「引き継ぐ」＝
いちばん上まで引き継ぐなら「なし」なので、手で書き足した案件は、画面で確かめるまで効かない。案件が増える変更は「下げる向き」。

REQ-84：コマンドの分類の上書き（機種ごと。user-rules/overrides.json）は、項目ごとに、ファイルの分類と保存した分類の**重いほう**（上書きが無ければ元の分類）。
手で足した弱める上書き・手で消した重くする上書きは、画面・CLI で確かめるまで効かず、手で足した重くする上書きはすぐ効く。

REQ-72：プロファイルごとの「PC 内の LLM」（REQ-75 で名前を「機密情報を送付可能な LLM」にした。保存の値・意味は同じ）の印（llm-usage.toml の local_llm。場所は llm-profile:<id>）は、ファイルの値**かつ**保存した値のときだけ
真（外部の側が安全。真にするのは下げる向き。手で真に書き換えても、画面・CLI で確かめるまで効かない）。

機器・フォルダは、それぞれの「効いている値」（引き継ぎを計算したあとの値）どうしを比べる。保存した側の木は、ファイルのフォルダの木に
保存した値を重ねて作る（記録の無い欄は「引き継ぐ」）。機器は保存した置き場所で引く。置き場所が無い、またはそのフォルダが無くなっていれば、
組み込みの初期値（許可なし・必ず承認はすべてオン・自動許可なし）。

その場で打つ接続（機器一覧に無い接続）：自動許可は全体の効く値、必ず承認は初期値（すべてオン）。

このモジュールは読むだけ（ファイルにも監査ログにも書かない）。機器へつなぐ処理・画面・AI の流れが、効く値を知るために使う。
"""

from __future__ import annotations

import copy
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from commandpilot.safety.classify.overrides import CATEGORY_KEYS, RuleOverride
from commandpilot.safety.protected.rules_file import read_file as read_overrides_file
from commandpilot.safety.protected.rule_changes import RuleChange, diff, weakening
from commandpilot.safety.classify.types import UserRuleError
from commandpilot.safety.protected import values
from commandpilot.safety.protected.history import SavedState, read_saved
from commandpilot.settings.config import ApprovalStage, Config, Safety, load_config
from commandpilot.settings.devices import model
from commandpilot.settings.devices.model import (
    MUST_APPROVE_ITEMS,
    AlwaysApproveSource,
    Device,
    DeviceList,
    Folder,
)
from commandpilot.settings.devices.store import load_devices
from commandpilot.settings import rag_cases
from commandpilot.settings.llm_permission import PERMISSION_ALL, PERMISSION_NONE, LlmPermission
from commandpilot.settings.llm_usage import LlmUsageError, load_llm_usage

_STAGE_STRICTNESS = {ApprovalStage.MANUAL: 2, ApprovalStage.SEMI_AUTO: 1, ApprovalStage.AUTO: 0}


@dataclass(frozen=True)
class Eff:
    """機器またはフォルダで効いている値（引き継ぎを計算したあと）。"""

    llm_profiles: tuple[str, ...]
    must_approve: dict[str, bool]
    host_key_auto_accept: bool
    # REQ-63：常に承認（上のフォルダから足し合わせた並びと、書いたフォルダ）・AI のシェルの2つの設定
    always_approve: tuple[AlwaysApproveSource, ...] = ()
    ai_shell_inherit_env: bool = False
    ai_shell_load_rc: bool = False
    # REQ-70：「すべてのプロファイル」。真のとき llm_profiles は空（今あるプロファイルも、あとから追加したものも許す）。
    # 「すべて」を扱い忘れた所があっても、許さない側に倒れる（並びが空のため）
    llm_all: bool = False
    # REQ-75：RAG で検索する案件（結んだ順。いちばん上まで引き継ぐなら空＝なし）。新しい項目は、後ろに足して今までの作り方を変えない
    rag_cases: tuple[str, ...] = ()

    def allows_llm(self, profile_id: str) -> bool:
        return self.llm_all or profile_id in self.llm_profiles

    @property
    def any_llm(self) -> bool:
        return self.llm_all or bool(self.llm_profiles)


DEFAULT_EFF = Eff((), dict.fromkeys(MUST_APPROVE_ITEMS, True), False)  # 組み込みの初期値


@dataclass(frozen=True)
class GlobalEff:
    approval_stage: ApprovalStage
    host_key_auto_accept: bool
    llm_default: LlmPermission = PERMISSION_NONE  # REQ-70：全体の既定（none・list・all）

    @classmethod
    def of(cls, safety: Safety) -> GlobalEff:
        return cls(safety.approval_stage, safety.host_key_auto_accept, safety.llm_profiles_default)


def stricter_stage(a: ApprovalStage, b: ApprovalStage) -> ApprovalStage:
    return a if _STAGE_STRICTNESS[a] >= _STAGE_STRICTNESS[b] else b


def combine_llm(file: LlmPermission, saved: LlmPermission) -> LlmPermission:
    """ファイルの許可と保存した許可の、安全なほう（REQ-70）。両方すべてならすべて。片方だけすべてなら、もう片方。両方並びなら共通の部分
    （ファイルの並びの順）。inherit・none は許可なしとして扱う。"""
    if file.is_all and saved.is_all:
        return PERMISSION_ALL
    if file.is_all:
        return saved if saved.any else PERMISSION_NONE
    if saved.is_all:
        return file if file.any else PERMISSION_NONE
    common = tuple(pid for pid in file.profile_ids if pid in saved.profile_ids)
    return LlmPermission("list", common) if common else PERMISSION_NONE


def llm_widened(before: LlmPermission, after: LlmPermission) -> bool:
    """after が before より LLM へ送れる範囲が広いか（今はすべてでないのに、すべてになる・今は並びに無い ID が入る）。"""
    if before.is_all:
        return False
    return after.is_all or any(pid not in before.profile_ids for pid in after.profile_ids)


def combine_global(file: GlobalEff, saved: GlobalEff) -> GlobalEff:
    return GlobalEff(
        stricter_stage(file.approval_stage, saved.approval_stage),
        file.host_key_auto_accept and saved.host_key_auto_accept,
        combine_llm(file.llm_default, saved.llm_default),
    )


def combine(file: Eff, saved: Eff) -> Eff:
    """安全なほう。LLM の許可は共通部分（ファイルの並びの順）。常に承認も、両方にある件だけ（中身で比べる。書いたフォルダはファイルのもの）。
    AI のシェルの2つの設定は、両方がオンのときだけオン。"""
    saved_entries = {source.entry for source in saved.always_approve}
    llm = combine_llm(_llm_of(file), _llm_of(saved))
    return Eff(
        llm.profile_ids,
        {item: file.must_approve[item] or saved.must_approve[item] for item in MUST_APPROVE_ITEMS},
        file.host_key_auto_accept and saved.host_key_auto_accept,
        tuple(source for source in file.always_approve if source.entry in saved_entries),
        file.ai_shell_inherit_env and saved.ai_shell_inherit_env,
        file.ai_shell_load_rc and saved.ai_shell_load_rc,
        llm_all=llm.is_all,
        rag_cases=rag_cases.common_names(file.rag_cases, saved.rag_cases),  # REQ-75：両方に結んである案件だけ（ファイルの並びの順）
    )


def _llm_of(eff: Eff) -> LlmPermission:
    if eff.llm_all:
        return PERMISSION_ALL
    return LlmPermission("list", eff.llm_profiles) if eff.llm_profiles else PERMISSION_NONE


def eff_of_chain(chain: list[Folder] | None, global_auto_accept: bool, llm_default: LlmPermission = PERMISSION_NONE) -> Eff:
    """フォルダの並び（最上位から）で効いている値。木に無ければ組み込みの初期値。最上位まで LLM の許可を引き継ぐなら llm_default（全体の既定）。"""
    if chain is None:
        return DEFAULT_EFF
    llm = model.effective_llm(chain, llm_default)
    return Eff(
        llm.profile_ids,
        model.effective_must_approve(chain),
        model.effective_host_key_auto_accept(chain, global_auto_accept),
        model.effective_always_approve(chain),
        model.effective_ai_shell_inherit_env(chain),
        model.effective_ai_shell_load_rc(chain),
        llm_all=llm.is_all,
        rag_cases=model.effective_rag_cases(chain),
    )


def lowered_dimensions(before: Eff, after: Eff) -> list[str]:
    """``after`` が ``before`` より安全でない項目の名前（``llm_profiles``・``must_approve.x``・``host_key_auto_accept``）。"""
    lowered: list[str] = []
    if llm_widened(_llm_of(before), _llm_of(after)):
        lowered.append(values.F_LLM)
    for item in MUST_APPROVE_ITEMS:
        if before.must_approve[item] and not after.must_approve[item]:
            lowered.append(f"{values.F_MUST_PREFIX}{item}")
    if after.host_key_auto_accept and not before.host_key_auto_accept:
        lowered.append(values.F_AUTO_ACCEPT)
    before_entries = {source.entry for source in before.always_approve}
    if any(source.entry not in before_entries for source in after.always_approve):
        lowered.append(values.F_ALWAYS_APPROVE)
    if after.ai_shell_inherit_env and not before.ai_shell_inherit_env:
        lowered.append(values.F_AI_SHELL_ENV)
    if after.ai_shell_load_rc and not before.ai_shell_load_rc:
        lowered.append(values.F_AI_SHELL_RC)
    if rag_cases.widened(before.rag_cases, after.rag_cases):  # REQ-75：案件が増える・「なし」から案件を結ぶ（別の顧客の資料が LLM へ届きうる）
        lowered.append(values.F_RAG_CASES)
    return lowered


def lowered_global(before: GlobalEff, after: GlobalEff) -> list[str]:
    lowered: list[str] = []
    if _STAGE_STRICTNESS[after.approval_stage] < _STAGE_STRICTNESS[before.approval_stage]:
        lowered.append(values.S_APPROVAL_STAGE)
    if after.host_key_auto_accept and not before.host_key_auto_accept:
        lowered.append(values.S_AUTO_ACCEPT)
    if llm_widened(before.llm_default, after.llm_default):
        lowered.append(values.S_LLM_DEFAULT)
    return lowered


def saved_safety(saved: SavedState) -> Safety:
    """保存した値から作る ``[safety]``（記録の無い欄は初期値）。"""
    place = values.CONFIG_PLACE
    return Safety(
        approval_stage=values.stage_of(saved.get(place, values.S_APPROVAL_STAGE)),
        host_key_auto_accept=saved.get(place, values.S_AUTO_ACCEPT) is True,
        llm_profiles_default=values.llm_default_from_value(saved.get(place, values.S_LLM_DEFAULT)),
    )


def saved_tree(devices: DeviceList, saved: SavedState) -> DeviceList:
    """保存した側の木：ファイルのフォルダの木に、保存した値を重ねる（記録の無い欄は「引き継ぐ」）。機器は含めない。"""
    roots = copy.deepcopy(devices.roots)
    tree = DeviceList(roots=roots)
    for path in tree.folder_paths():
        folder = tree.folder(path)
        assert folder is not None
        place = values.folder_place(path)
        folder.llm_profiles = values.llm_from_value(saved.get(place, values.F_LLM))
        folder.must_approve = {
            item: values.tri_from_value(saved.get(place, f"{values.F_MUST_PREFIX}{item}")) for item in MUST_APPROVE_ITEMS
        }
        folder.host_key_auto_accept = values.tri_from_value(saved.get(place, values.F_AUTO_ACCEPT))
        folder.always_approve = values.always_from_value(saved.get(place, values.F_ALWAYS_APPROVE))
        folder.ai_shell_inherit_env = values.tri_from_value(saved.get(place, values.F_AI_SHELL_ENV))
        folder.ai_shell_load_rc = values.tri_from_value(saved.get(place, values.F_AI_SHELL_RC))
        folder.rag_cases = rag_cases.cases_from_value(saved.get(place, values.F_RAG_CASES))
    return tree


@dataclass(frozen=True)
class DeviceSafety:
    """機器1台に今効いている値と、待っている手での書き換えの有無。"""

    llm_profiles: tuple[str, ...]
    must_approve: dict[str, bool]
    host_key_auto_accept: bool
    pending: bool  # ファイルの値のほうが緩く、画面で確かめるまで使っていない値がある
    # REQ-63：今効いている常に承認（書いたフォルダつき）・AI のシェルの2つの設定
    always_approve: tuple[AlwaysApproveSource, ...] = ()
    ai_shell_inherit_env: bool = False
    ai_shell_load_rc: bool = False
    llm_all: bool = False  # REQ-70：すべてのプロファイルを許す（真のとき llm_profiles は空）
    rag_cases: tuple[str, ...] = ()  # REQ-75：機器に今効いている結んだ案件の名前（結んだ順。ファイルの値と保存した値の共通部分。いちばん上まで引き継ぐなら空）

    def allows_llm(self, profile_id: str) -> bool:
        return self.llm_all or profile_id in self.llm_profiles

    @property
    def any_llm(self) -> bool:
        return self.llm_all or bool(self.llm_profiles)

    @property
    def must_approve_off(self) -> tuple[str, ...]:
        """オフの項目の表示名（4項目の順）。"""
        return model.must_approve_off_items(self.must_approve)


@dataclass(frozen=True)
class FolderView:
    """フォルダ1つの設定の見せ方（画面用）。"""

    path: tuple[str, ...]
    file_eff: Eff  # ファイルの値で効く値
    saved_eff: Eff  # 保存した値で効く値
    effective: Eff  # 今効いている値（安全なほう）

    @property
    def pending(self) -> bool:
        return bool(lowered_dimensions(self.saved_eff, self.file_eff))


@dataclass(frozen=True)
class Effective:
    """ファイルと保存した値から決めた、今効いている値の全体。``compute`` か ``load_effective`` で作る。"""

    config: Config  # ファイルの値
    devices: DeviceList  # ファイルの値
    saved: SavedState
    # REQ-72：llm-usage.toml の「PC 内の LLM」の印（ファイルの値。プロファイルの id → 真偽。書いていないプロファイルは偽）
    llm_local_file: Mapping[str, bool] = field(default_factory=dict)
    # REQ-80：直接つないだシリアルのタブ用の、保存しない仮の機器の名前（``devices`` の中に入れてある。空なら無い）。この機器だけは、置き場所を
    # 「シリアル」フォルダそのものとして計算する（ファイルにも監査ログの置き場所の記録にも無いため）
    direct_serial: str = ""
    # REQ-84：user-rules/overrides.json の、機種ごとの分類の上書き（ファイルの値）と、ファイルの形の誤り。手で書き足した弱める上書きは、
    # 画面・CLI で確かめるまで効かない（``rule_overrides``）
    rules_file: Mapping[str, tuple[RuleOverride, ...]] = field(default_factory=dict)
    rules_file_errors: tuple[UserRuleError, ...] = ()
    file_global: GlobalEff = field(init=False)
    saved_global: GlobalEff = field(init=False)
    effective_global: GlobalEff = field(init=False)
    saved_devices: DeviceList = field(init=False)

    def __post_init__(self) -> None:
        file_global = GlobalEff.of(self.config.safety)
        saved_global = GlobalEff.of(saved_safety(self.saved))
        object.__setattr__(self, "file_global", file_global)
        object.__setattr__(self, "saved_global", saved_global)
        object.__setattr__(self, "effective_global", combine_global(file_global, saved_global))
        object.__setattr__(self, "saved_devices", saved_tree(self.devices, self.saved))

    # ---- 全体 ----
    @property
    def approval_stage(self) -> ApprovalStage:
        return self.effective_global.approval_stage

    @property
    def host_key_auto_accept(self) -> bool:
        """全体の、今効いている自動許可。その場で打つ接続（機器一覧に無い接続）にはこれを当てる。"""
        return self.effective_global.host_key_auto_accept

    @property
    def llm_default(self) -> LlmPermission:
        """全体の、今効いている LLM の既定（REQ-70）。フォルダの設定が「引き継ぐ」のまま上まで行ったときに使う。"""
        return self.effective_global.llm_default

    @property
    def problem(self) -> str:
        return self.saved.problem

    # ---- プロファイルごとの「PC 内の LLM」の印（REQ-72） ----
    def llm_local(self, profile_id: str) -> bool:
        """そのプロファイルを「PC 内の LLM」として扱うか（今効いている値＝ファイルの値かつ保存した値）。"""
        return self.llm_local_file.get(profile_id, False) is True and self.llm_local_saved(profile_id)

    def llm_local_saved(self, profile_id: str) -> bool:
        """最後に確かめて保存した値（記録が無ければ外部扱い）。"""
        return self.saved.get(values.llm_profile_place(profile_id), values.P_LOCAL) is True

    def llm_local_pending(self, profile_id: str) -> bool:
        """ファイルは「PC 内」なのに、確かめて保存していない（手で書き換えた）。画面で確かめるまで効かない。"""
        return self.llm_local_file.get(profile_id, False) is True and not self.llm_local_saved(profile_id)

    def llm_local_ids(self) -> tuple[str, ...]:
        """今効いている「PC 内」のプロファイルの id（並びは id の順）。"""
        return tuple(sorted(pid for pid in self.llm_local_file if self.llm_local(pid)))

    # ---- コマンドの分類の上書き（REQ-84） ----
    def rule_overrides_file(self, os_kind: str) -> tuple[RuleOverride, ...]:
        """ファイルにある、その機種の上書き。"""
        return tuple(self.rules_file.get(os_kind, ()))

    def rule_overrides_saved(self, os_kind: str) -> tuple[RuleOverride, ...]:
        """最後に確かめて保存した、その機種の上書き（記録が無ければ無し）。"""
        return values.overrides_from_value(self.saved.get(values.rules_place(os_kind), values.R_OVERRIDES), os_kind)

    def rule_overrides(self, os_kind: str) -> tuple[RuleOverride, ...]:
        """その機種に今効いている上書き：項目ごとに、ファイルの分類と最後に確かめて保存した分類の**重いほう**（上書きが無ければ元の分類）。
        手で書き足した弱める上書き・手で消した重くする上書きは、画面・CLI で確かめるまで効かない。手で書き足した重くする上書きは、すぐ効く。"""
        file = {item.ident: item for item in self.rule_overrides_file(os_kind)}
        saved = {item.ident: item for item in self.rule_overrides_saved(os_kind)}
        effective: list[RuleOverride] = []
        for ident in (*file, *(ident for ident in saved if ident not in file)):
            from_file, from_saved = file.get(ident), saved.get(ident)
            base = from_file or from_saved
            assert base is not None
            file_key = from_file.new if from_file is not None else base.original
            saved_key = from_saved.new if from_saved is not None else base.original
            key = file_key if CATEGORY_KEYS[file_key].weight >= CATEGORY_KEYS[saved_key].weight else saved_key
            if key == base.original:
                continue
            chosen = from_file if from_file is not None and from_file.new == key else from_saved
            assert chosen is not None
            effective.append(chosen)
        return tuple(effective)

    def rule_overrides_pending(self, os_kind: str) -> tuple[RuleChange, ...]:
        """ファイルの値が、最後に確かめて保存した値より軽くなる変更（確かめるまで効かない。手で書き足した弱める上書き・手で消した重くする上書き）。"""
        return weakening(diff(self.rule_overrides_saved(os_kind), self.rule_overrides_file(os_kind)))

    def rule_override_count(self, os_kind: str) -> int:
        """今効いている**弱める**上書きの数（下げた設定の印「分類の上書き：N 件」に出す。重くする上書きは数えない）。"""
        return sum(1 for item in self.rule_overrides(os_kind) if item.weakens)

    # ---- フォルダ ----
    def folder_view(self, path: tuple[str, ...]) -> FolderView | None:
        file_chain = self.devices.chain(path)
        if file_chain is None:
            return None
        file_eff = eff_of_chain(file_chain, self.file_global.host_key_auto_accept, self.file_global.llm_default)
        saved_eff = eff_of_chain(self.saved_devices.chain(path), self.saved_global.host_key_auto_accept,
                                 self.saved_global.llm_default)
        return FolderView(path, file_eff, saved_eff, combine(file_eff, saved_eff))

    # ---- 機器 ----
    def saved_folder_of(self, device_name: str) -> tuple[str, ...] | None:
        """保存した置き場所（記録が無い・フォルダが今は無いときは None）。"""
        recorded = self.saved.get(values.device_place(device_name), values.D_FOLDER)
        if not isinstance(recorded, str):
            return None
        try:
            path = model.parse_folder_path(recorded)
        except model.FieldError:
            return None
        return path if self.saved_devices.chain(path) is not None else None

    def device_effs(self, device: Device) -> tuple[Eff, Eff, Eff]:
        """(ファイルの置き場所とファイルの値, 保存した置き場所と保存した値, 今効いている値)。

        REQ-80：直接つないだシリアルの仮の機器は、置き場所を「シリアル」フォルダそのものとして計算する（フォルダの設定の窓に出る今効いている値と同じ）。
        仮の機器はファイルに無いので、手で書き換えて置き場所を変えることはできない。登録した機器の計算は変えない。"""
        if self.direct_serial and model.name_key(device.name) == model.name_key(self.direct_serial):
            view = self.folder_view(device.folder)
            if view is None:  # 「シリアル」フォルダが無い（呼ぶ側が先に断るはず）：許可なしの初期値
                return DEFAULT_EFF, DEFAULT_EFF, DEFAULT_EFF
            return view.file_eff, view.saved_eff, view.effective
        file_eff = eff_of_chain(self.devices.chain(device.folder), self.file_global.host_key_auto_accept,
                                self.file_global.llm_default)
        saved_path = self.saved_folder_of(device.name)
        saved_eff = (eff_of_chain(self.saved_devices.chain(saved_path), self.saved_global.host_key_auto_accept,
                                  self.saved_global.llm_default)
                     if saved_path is not None else DEFAULT_EFF)
        return file_eff, saved_eff, combine(file_eff, saved_eff)

    def device(self, device: Device) -> DeviceSafety:
        file_eff, saved_eff, effective = self.device_effs(device)
        return DeviceSafety(effective.llm_profiles, effective.must_approve, effective.host_key_auto_accept,
                            pending=bool(lowered_dimensions(saved_eff, file_eff)),
                            always_approve=effective.always_approve, ai_shell_inherit_env=effective.ai_shell_inherit_env,
                            ai_shell_load_rc=effective.ai_shell_load_rc, llm_all=effective.llm_all,
                            rag_cases=effective.rag_cases)

    def is_direct_serial(self, name: str) -> bool:
        """その名前は、直接つないだシリアルの仮の機器か（REQ-80。接続先の確かめで、比べる相手の出どころを分けるのに使う）。"""
        return bool(self.direct_serial) and model.name_key(name) == model.name_key(self.direct_serial)

    def device_by_name(self, name: str) -> DeviceSafety | None:
        found = self.devices.find_device(name)
        return self.device(found) if found is not None else None

    def adhoc(self) -> DeviceSafety:
        """その場で打つ接続：自動許可は全体の効く値、必ず承認は初期値（すべてオン）、LLM の許可なし。"""
        return DeviceSafety((), dict.fromkeys(MUST_APPROVE_ITEMS, True), self.host_key_auto_accept, pending=False)


def compute(config: Config, devices: DeviceList, saved: SavedState, llm_local_file: Mapping[str, bool] | None = None,
            rules_file: Mapping[str, tuple[RuleOverride, ...]] | None = None) -> Effective:
    return Effective(config, devices, saved, dict(llm_local_file or {}), rules_file=dict(rules_file or {}))


def with_direct_serial(effective: Effective, device: Device) -> Effective:
    """直接つないだシリアルのタブ用の仮の機器（REQ-80。保存しない）を、機器の一覧に1つ足した今効いている値を作る。
    ``device.folder`` は「シリアル」フォルダ。名前は登録した機器と重ならないもの（重なれば、登録した機器が見えなくなる）。"""
    devices = DeviceList(roots=effective.devices.roots, devices=[*effective.devices.devices, device])
    return Effective(effective.config, devices, effective.saved, dict(effective.llm_local_file), direct_serial=device.name,
                     rules_file=dict(effective.rules_file), rules_file_errors=effective.rules_file_errors)


def lowered_local(before: Effective, after: Effective) -> list[str]:
    """after で新しく「PC 内の LLM」として効くようになるプロファイルの id（下げる向き。外す向きは含めない）。"""
    return [pid for pid in after.llm_local_ids() if not before.llm_local(pid)]


@dataclass(frozen=True)
class ProtectedPaths:
    """保護された設定を読む・書く場所。どれかが無ければ、その部分は初期値（ファイルが無いのと同じ）で扱う。"""

    config_file: Path | None = None
    devices_file: Path | None = None
    audit_file: Path | None = None
    # REQ-72：llm-usage.toml（プロファイルごとの「PC 内の LLM」の印）。渡さなければ、config.toml と同じフォルダの llm-usage.toml
    llm_usage_file: Path | None = None
    # REQ-84：user-rules/overrides.json（コマンドの分類の上書き）。渡さなければ、config.toml と同じフォルダの user-rules/overrides.json
    rule_overrides_file: Path | None = None

    @property
    def usage_file(self) -> Path | None:
        if self.llm_usage_file is not None:
            return self.llm_usage_file
        return self.config_file.with_name("llm-usage.toml") if self.config_file is not None else None

    @property
    def overrides_file(self) -> Path | None:
        if self.rule_overrides_file is not None:
            return self.rule_overrides_file
        return self.config_file.parent / "user-rules" / "overrides.json" if self.config_file is not None else None


def load_effective(paths: ProtectedPaths, direct_serial: Device | None = None) -> Effective:
    """ファイルと監査ログを読んで、今効いている値を作る。設定ファイルが壊れていれば ``ConfigError``・``DevicesFileError``。
    ``direct_serial``（REQ-80）：直接つないだシリアルのタブ用の仮の機器。渡すと、機器の一覧に足して、その機器の決まりを「シリアル」フォルダから計算する。"""
    config = load_config(paths.config_file) if paths.config_file is not None else Config()
    devices = load_devices(paths.devices_file) if paths.devices_file is not None else DeviceList()
    rules_file, rules_errors = read_rules_file(paths)
    effective = Effective(config, devices, read_saved(paths.audit_file), read_llm_local(paths), rules_file=rules_file, rules_file_errors=rules_errors)
    return with_direct_serial(effective, direct_serial) if direct_serial is not None else effective


def read_rules_file(paths: ProtectedPaths) -> tuple[dict[str, tuple[RuleOverride, ...]], tuple[UserRuleError, ...]]:
    """user-rules/overrides.json の、機種ごとの分類の上書き（REQ-84）。ファイルが無いときは空。読めない・形が違うときは、全部を使わず誤りに出す
    （同梱の分類のまま＝厳しい側）。ここでは読むだけで、読めなかったことで保護された設定の読み込みを止めない。"""
    return read_overrides_file(paths.overrides_file)


def read_llm_local(paths: ProtectedPaths) -> dict[str, bool]:
    """llm-usage.toml の「PC 内の LLM」の印（プロファイルの id → 真偽）。ファイルが無い・読めないときは空（すべて外部扱い＝厳しい側）。
    ここでは読むだけで、読めなかったことで保護された設定の読み込みを止めない。"""
    usage_file = paths.usage_file
    if usage_file is None:
        return {}
    try:
        settings = load_llm_usage(usage_file)
    except LlmUsageError:
        return {}
    return {pid: limit.local_llm is True for pid, limit in settings.profiles.items() if limit.local_llm is not None}


__all__ = [
    "DEFAULT_EFF",
    "DeviceSafety",
    "Eff",
    "Effective",
    "FolderView",
    "GlobalEff",
    "ProtectedPaths",
    "combine",
    "combine_llm",
    "compute",
    "eff_of_chain",
    "load_effective",
    "lowered_dimensions",
    "lowered_local",
    "read_llm_local",
    "llm_widened",
    "lowered_global",
    "saved_safety",
    "saved_tree",
    "stricter_stage",
    "with_direct_serial",
]
