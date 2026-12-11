"""保護された設定と機器一覧の直しの中核（REQ-34。ADR-0004「処理は core に集め、画面・CLI は要求を作って結果を描くだけ」・ADR-0006 決定4 の注記）。

画面（gui/bridge.py）と CLI（cli/settings_cmd.py・cli/devices_edit_cmd.py）が、**同じこの口**を呼ぶ。もとは gui/bridge.py の中にあった、
効く値の一覧・フォルダの設定の一覧・変更の計画・確認の中身・書いた結果の記述・書く口を、ここへ移した。

**確かめた印（``Confirmed``）**：確認が要る変更（効く値が下がる・機器やフォルダを移す・前に無かった聞く形を足す・設定の取り込み）を書く口
（``write_plan``）は、人が確かめた印を受け取る。印が要るのに無ければ、**何も書かずに断る**（``confirmation_required``）。印を作る口は
``human_confirmed``（画面は確認の窓の「変更する」を押した後、CLI は端末で打った答えを比べる関数の戻り値だけ。
cli/confirm_tty.py の1か所。引数・環境変数・ファイル・標準入力のパイプから作る口は無い。tests/test_protected_rules.py が見張る）。
CLI は、これに加えて、効く値を下げない変更でも保護された設定を変えるもの（承認の段階など）と聞く形の変更に TTY を要求する（``tty_required``）。

呼べるのは、画面と、CLI のこの2ファイル（cli/settings_cmd.py・cli/devices_edit_cmd.py）だけ。flows・parts・tools・pilot_call・ほかの CLI のファイルは
import しない（tests/test_protected_rules.py が見張る）。保護された設定を書く処理（change.py）を呼ぶのは、ここと、画面と、取り込みの中核だけ。
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, Final

from commandpilot.safety.audit import AuditLog
from commandpilot.safety.classify.overrides import CATEGORY_KEYS, RuleOverride, find_ref
from commandpilot.safety.protected import change, describe, detect, guard, rules_view, values
from commandpilot.safety.protected.change import ChangeError, ChangePlan
from commandpilot.safety.protected.confirmed import Confirmed, is_confirmed
from commandpilot.safety.protected.guard import ProtectedPaths
from commandpilot.settings.config import ConfigError, load_config
from commandpilot.settings.devices import editing, serial_folder
from commandpilot.settings.devices import model as devices_model
from commandpilot.settings.devices.store import DevicesFileError
from commandpilot.settings.llm_permission import PERMISSION_NONE, LlmPermission
from commandpilot.settings.llm_profiles import LlmProfilesError, load_profiles

__all__ = ["ChangeError", "ChangePlan", "Confirmed"]


# ---- 効く値・フォルダの設定の一覧（読むだけ）----
def edit_view(edit: detect.ManualEdit) -> dict[str, Any]:
    """手での書き換え1件を返す形（生の値と読みやすい文）。"""
    return {"place": edit.place, "setting": edit.setting,
            "label": f"{describe.place_label(edit.place)}：{describe.setting_label(edit.setting)}",
            "saved": edit.saved, "found": edit.found, "saved_text": describe.value_text(edit.setting, edit.saved),
            "found_text": describe.value_text(edit.setting, edit.found), "lowered": edit.lowered}


def manual_edit_view(paths: ProtectedPaths) -> tuple[list[dict[str, Any]], str]:
    """(手での書き換えの一覧, 監査ログの問題の文)。設定ファイルが読めないときは見つけない（空）。書き込みはしない。"""
    try:
        effective = guard.load_effective(paths)
    except (ConfigError, DevicesFileError):
        return [], ""
    return [edit_view(edit) for edit in detect.find_manual_edits(effective)], effective.problem


def safety_state(paths: ProtectedPaths) -> dict[str, Any]:
    """全体の安全の設定（承認の段階・ホスト鍵の自動許可）の、今効いている値・ファイルの値・最後に確かめて保存した値・確かめ待ちと、
    手での書き換えの一覧・監査ログの問題。誤りは ``ChangeError``。"""
    if paths.config_file is None:
        raise ChangeError("settings_error", "設定ファイルの場所が決まっていません")
    try:
        effective = guard.load_effective(paths)
    except (ConfigError, DevicesFileError) as exc:
        raise ChangeError("config_error", f"設定ファイルを読めません：{exc}") from None
    lowered = set(guard.lowered_global(effective.saved_global, effective.file_global))
    file_values = values.config_values(effective.config.safety)
    saved_values = values.config_values(guard.saved_safety(effective.saved))
    now = {values.S_APPROVAL_STAGE: effective.approval_stage.value,
           values.S_AUTO_ACCEPT: effective.host_key_auto_accept,
           values.S_LLM_DEFAULT: values.llm_value(effective.llm_default)}
    safety = [{"setting": name, "label": describe.setting_label(name), "value": now[name], "file": file_values[name],
               "saved": saved_values[name], "pending": name in lowered} for name in values.CONFIG_SETTINGS]
    return {"safety": safety, "manual_edits": [edit_view(edit) for edit in detect.find_manual_edits(effective)],
            "audit_problem": effective.problem, "config": effective.config}


def llm_local_state(paths: ProtectedPaths, profile_ids: Sequence[str]) -> dict[str, dict[str, Any]]:
    """プロファイルごとの「PC 内の LLM」の印（REQ-72）。プロファイルの id → 今効いている値・ファイルの値・最後に確かめて保存した値・確かめ待ち。
    設定ファイルが読めなければ、全部外部扱い（効く値は偽・確かめ待ちなし）。読むだけで、何も書かない。"""
    try:
        effective = guard.load_effective(paths)
    except (ConfigError, DevicesFileError):
        return {pid: {"effective": False, "file": False, "saved": False, "pending": False} for pid in profile_ids}
    return {pid: {"effective": effective.llm_local(pid), "file": effective.llm_local_file.get(pid, False) is True,
                  "saved": effective.llm_local_saved(pid), "pending": effective.llm_local_pending(pid)}
            for pid in profile_ids}


def plan_llm_local(paths: ProtectedPaths, profile_id: str, value: bool) -> ChangePlan:
    """プロファイルを「PC 内の LLM」として扱うかを変える計画を作る（何も書かない。画面の AI タブ・CLI の config set llm_local:<id>）。
    付ける（真）のは安全を下げる向きなので、確認の画面を通る（資料の既定が原文になる）。外す（偽）のは確認なし。"""
    return change.plan_change(paths, [change.SettingChange(values.llm_profile_place(profile_id), values.P_LOCAL, value)])


# ---- コマンドの分類の上書き（REQ-84。ADR-0014 への注記）----
RULE_REMOVE = "remove"  # 上書きを消して、同梱の分類に戻す


def _viewed(call):  # noqa: ANN001, ANN202
    """rules_view の読むだけの口を呼び、その誤りを ``ChangeError`` にする（画面と CLI が同じ誤りの形で受ける）。"""
    try:
        return call()
    except rules_view.RulesViewError as exc:
        raise ChangeError(exc.code, exc.message) from None


def rule_row(paths: ProtectedPaths, os_kind: str, ident: str) -> dict[str, Any]:
    """機種と識別子から、今の一覧の項目を引き直す（承認の画面の「パターン」ボタン。読むだけ）。無ければ ``ChangeError(not_found)``。"""
    return _viewed(lambda: rules_view.rule_row(paths, os_kind, ident))


def rule_search(paths: ProtectedPaths, os_kind: str, command: str) -> dict[str, Any]:
    """コマンドに当たる項目を探す（読むだけ）。"""
    return _viewed(lambda: rules_view.rule_search(paths, os_kind, command))


def rule_overrides_state(paths: ProtectedPaths, os_kind: str) -> dict[str, Any]:
    """その機種の上書きの一覧（読むだけ）。"""
    return _viewed(lambda: rules_view.rule_overrides_state(paths, os_kind))


def plan_rule_override(paths: ProtectedPaths, os_kind: str, ident: str, new: str) -> ChangePlan:
    """項目（識別子）の分類を ``new``（read・change・unknown・danger）に上書きする計画を作る。``new`` が ``remove`` か元の分類なら、上書きを消す（何も書かない）。

    今効いている上書きの並びに、足す・変える・消す。軽くなる向きなら、計画は ``lowerings`` を持ち、確認の画面（``protected_confirm_view``。当たるコマンドの例と
    「承認なしで送られることがあります」）を通して ``write_plan`` で書く（確かめた印が要る。監査ログ ``rule_override_changed`` を先に書く）。重くする向きは確認なし。
    項目が今の一覧に無ければ ``ChangeError(not_found)``。同じ上書きがすでにあれば、変わらない計画（``is_noop``）。
    """
    if not isinstance(ident, str) or not isinstance(new, str):
        raise ChangeError("invalid_input", "内部エラー：要求の形式が正しくありません（コード：rule_override）")
    if new != RULE_REMOVE and new not in CATEGORY_KEYS:
        raise ChangeError("invalid_input", "新しい分類は read・change・unknown・danger・remove のどれかにしてください")
    effective = _viewed(lambda: rules_view.load_effective(paths))
    if effective.rules_file_errors:
        raise ChangeError("config_error", "user-rules/overrides.json が読めないので、分類の上書きは変えられません：" + "；".join(error.text() for error in effective.rules_file_errors))
    current = list(effective.rule_overrides(os_kind))
    rules = _viewed(lambda: rules_view.load_base_rules(paths, os_kind))  # 上書きを当てる前の一覧（元の分類を引くため）
    ref = find_ref(rules, ident)
    if ref is None:
        raise ChangeError("not_found", "その項目は、今の一覧にありません（同梱の一覧が改訂されたか、識別子が違います）")
    kept = [item for item in current if item.ident != ident]
    if new != RULE_REMOVE and new != ref.category:
        kept.append(RuleOverride(os_kind, ref.file, ref.section, ref.ident, ref.item, ref.category, new))
    return change.plan_change(paths, [change.SettingChange(values.rules_place(os_kind), values.R_OVERRIDES, values.overrides_value(kept))])


def profile_choices(profiles_file: Path | None) -> list[dict[str, str]]:
    if profiles_file is None:
        return []
    try:
        loaded = load_profiles(profiles_file)
    except LlmProfilesError:
        return []
    return [{"id": p.id, "name": p.name} for p in loaded.profiles] if loaded is not None else []


def folder_settings_view(paths: ProtectedPaths, profiles_file: Path | None, path: str) -> dict[str, Any]:
    """機器一覧のフォルダの設定：使ってよい LLM プロファイル・必ず承認の4つ・ホスト鍵の自動許可。それぞれ、フォルダ自身の値
    （親を引き継ぐ もある）・今効いている値・引き継ぎ元のフォルダ・確かめ待ちの値を返す。誤りは ``ChangeError``。"""
    try:
        folder_path = devices_model.parse_folder_path(path)
        effective = guard.load_effective(paths)
    except devices_model.FieldError as exc:
        raise ChangeError("invalid_input", str(exc)) from None
    except (ConfigError, DevicesFileError) as exc:
        raise ChangeError("config_error", f"設定ファイルを読めません：{exc}") from None
    view = effective.folder_view(folder_path)
    chain = effective.devices.chain(folder_path)
    folder = effective.devices.folder(folder_path)
    saved_folder = effective.saved_devices.folder(folder_path)
    if view is None or chain is None or folder is None or saved_folder is None:
        raise ChangeError("not_found", "そのフォルダが機器一覧にありません")
    lowered = set(guard.lowered_dimensions(view.saved_eff, view.file_eff))
    own, saved_own = values.folder_values(folder), values.folder_values(saved_folder)

    sources = inherited_sources(chain, effective.llm_default)
    rag = {"setting": values.F_RAG_CASES, "own": own[values.F_RAG_CASES], "saved_own": saved_own[values.F_RAG_CASES],
           "effective": list(view.effective.rag_cases), "file_effective": list(view.file_eff.rag_cases),
           "source": sources["rag_cases"][0], "source_label": sources["rag_cases"][1], "pending": values.F_RAG_CASES in lowered}
    llm = {"setting": values.F_LLM, "own": own[values.F_LLM], "saved_own": saved_own[values.F_LLM],
           "effective": llm_effective_value(view.effective), "file_effective": llm_effective_value(view.file_eff),
           "source": sources["llm_profiles"][0], "source_label": sources["llm_profiles"][1],
           "pending": values.F_LLM in lowered}
    must = []
    for item in devices_model.MUST_APPROVE_ITEMS:
        name = f"{values.F_MUST_PREFIX}{item}"
        must.append({"setting": name, "item": item, "label": devices_model.MUST_APPROVE_LABELS[item], "own": own[name],
                     "saved_own": saved_own[name], "effective": view.effective.must_approve[item],
                     "file_effective": view.file_eff.must_approve[item], "source": sources["must_approve"][item][0],
                     "source_label": sources["must_approve"][item][1], "pending": name in lowered})
    auto = {"setting": values.F_AUTO_ACCEPT, "own": own[values.F_AUTO_ACCEPT], "saved_own": saved_own[values.F_AUTO_ACCEPT],
            "effective": view.effective.host_key_auto_accept, "file_effective": view.file_eff.host_key_auto_accept,
            "source": sources["host_key_auto_accept"][0], "source_label": sources["host_key_auto_accept"][1],
            "pending": values.F_AUTO_ACCEPT in lowered}
    place = values.folder_place(folder_path)
    edits = [edit_view(edit) for edit in detect.find_manual_edits(effective) if edit.place == place]
    return {"path": devices_model.folder_text(folder_path), "place": place,
            # REQ-81 件24：機器一覧のいちばん上に見えるフォルダか。そうなら、「親フォルダから継承」は見えない全体の既定を継ぐので、
            # 画面は「全体の既定に従う（今：○○）」と出す。その全体の既定の値（LLM・承認必須の各項目・ホスト鍵の自動受け入れ）をここで返す
            "is_top": len(folder_path) == 1, "global_default": global_default_view(effective),
            "parent": devices_model.folder_text(folder_path[:-1]), "llm_profiles": llm, "rag_cases": rag, "must_approve": must,
            "host_key_auto_accept": auto, "available_profiles": profile_choices(profiles_file), "manual_edits": edits,
            **_ai_shell_view(effective, view, chain, folder, saved_folder, folder_path, sources, lowered)}


def global_default_view(effective: guard.Effective) -> dict[str, Any]:
    """全体の既定の値（REQ-81 件24）：LLM の許可（すべてなら "all"、そうでなければ ID の並び。許可なしは空）・承認必須の4項目・ホスト鍵の自動受け入れ。"""
    permission = effective.llm_default
    return {"llm_profiles": "all" if permission.is_all else list(permission.profile_ids),
            "must_approve": devices_model.effective_must_approve(()), "host_key_auto_accept": bool(effective.host_key_auto_accept)}


def llm_effective_value(eff: guard.Eff) -> str | list[str]:
    """効く LLM の許可を画面・JSON に返す形：すべてのプロファイルなら "all"、そうでなければ ID の並び（許可なしは空）。"""
    return "all" if eff.llm_all else list(eff.llm_profiles)


def _entry_view(entry: devices_model.AlwaysApprove, **extra: Any) -> dict[str, Any]:
    return {"words": list(entry.words), "rest": entry.rest, "options": list(entry.options), "text": entry.display(),
            "json": entry.to_text(), **extra}


def own_always_approve(effective: guard.Effective, folder_path: tuple[str, ...]) -> list[devices_model.AlwaysApprove]:
    """そのフォルダ自身に書いてあって、今効いている常に承認（ファイルの並びの順。ファイルと、最後に確かめて保存した値の両方にあるもの）。
    外す操作の番号は、この並びの番号。足す操作も、この並びに足す（手で書き足した、まだ確かめていない件は、足すときに外れる）。"""
    folder, saved = effective.devices.folder(folder_path), effective.saved_devices.folder(folder_path)
    if folder is None or saved is None:
        return []
    confirmed = set(saved.always_approve)
    return [entry for entry in folder.always_approve if entry in confirmed]


def _ai_shell_view(effective: guard.Effective, view: guard.FolderView, chain: Sequence[devices_model.Folder],
                   folder: devices_model.Folder, saved_folder: devices_model.Folder, folder_path: tuple[str, ...],
                   sources: dict[str, Any], lowered: set[str]) -> dict[str, Any]:
    """フォルダの設定の窓の「AI 用のシェル」の区分（REQ-63）：常に承認の一覧（自分の件・引き継いだ件・確かめ待ちの件）と、
    環境変数・シェルの設定を引き継ぐ2つの設定（注意の文つき）。"""
    own = own_always_approve(effective, folder_path)
    confirmed = set(saved_folder.always_approve)
    waiting = [entry for entry in folder.always_approve if entry not in confirmed]
    inherited = [source for source in view.effective.always_approve if source.folder != folder_path]
    always = {"setting": values.F_ALWAYS_APPROVE,
              "own": [_entry_view(entry, index=index) for index, entry in enumerate(own)],
              "inherited": [_entry_view(source.entry, source=devices_model.folder_text(source.folder)) for source in inherited],
              "waiting": [_entry_view(entry) for entry in waiting],
              "effective": [_entry_view(source.entry, source=devices_model.folder_text(source.folder))
                            for source in view.effective.always_approve],
              "pending": values.F_ALWAYS_APPROVE in lowered}
    own_values, saved_values = values.folder_values(folder), values.folder_values(saved_folder)

    def flag(setting: str, effective_value: bool, file_value: bool, source: tuple[str, ...] | None) -> dict[str, Any]:
        return {"setting": setting, "own": own_values[setting], "saved_own": saved_values[setting], "effective": effective_value,
                "file_effective": file_value, "source": devices_model.folder_text(source) if source is not None else "",
                "source_label": devices_model.folder_text(source) if source is not None else SOURCE_AI_SHELL_DEFAULT,
                "pending": setting in lowered}

    return {"always_approve": always,
            "ai_shell_inherit_env": flag(values.F_AI_SHELL_ENV, view.effective.ai_shell_inherit_env,
                                         view.file_eff.ai_shell_inherit_env, devices_model.ai_shell_inherit_env_source(chain)),
            "ai_shell_load_rc": flag(values.F_AI_SHELL_RC, view.effective.ai_shell_load_rc, view.file_eff.ai_shell_load_rc,
                                     devices_model.ai_shell_load_rc_source(chain)),
            "ai_shell_warning": describe.AI_SHELL_WARNING, "ai_shell_llm_note": describe.AI_SHELL_LLM_NOTE}


def _folder_of(path: str) -> tuple[str, ...]:
    try:
        return devices_model.parse_folder_path(path)
    except devices_model.FieldError as exc:
        raise ChangeError("invalid_input", str(exc)) from None


def _own_always(paths: ProtectedPaths, folder_path: tuple[str, ...]) -> list[devices_model.AlwaysApprove]:
    try:
        effective = guard.load_effective(paths)
    except (ConfigError, DevicesFileError) as exc:
        raise ChangeError("config_error", f"設定ファイルが読めないので変えられません：{exc}") from None
    if effective.devices.folder(folder_path) is None:
        raise ChangeError("not_found", "そのフォルダが機器一覧にありません")
    return own_always_approve(effective, folder_path)


def plan_always_add(paths: ProtectedPaths, folder: str, entry: devices_model.AlwaysApprove) -> ChangePlan:
    """フォルダに「常に承認」を1件足す計画を作る（何も書かない。画面の承認の画面・CLI の always が使う）。

    ``folder`` はフォルダのパスの文字（``東京/本社``）。足す先は、そのフォルダ自身の今効いている一覧（``own_always_approve``）の後ろ。
    足すのは安全を下げる向きなので、計画は ``lowerings`` を持ち、確認の画面（``protected_confirm_view``。「次から承認なしで送られるようになる例」と
    覚えるフォルダ）を通して ``write_plan`` で書く（確かめた印が要る。監査ログに先に書く）。同じ件がすでにあれば、変わらない計画（``is_noop``）。
    """
    folder_path = _folder_of(folder)
    current = _own_always(paths, folder_path)
    if not isinstance(entry, devices_model.AlwaysApprove):
        raise ChangeError("invalid_input", "許可リストのパターンの形式が正しくありません")
    merged = current if entry in current else [*current, entry]
    try:
        devices_model.check_always_approve(merged)
    except devices_model.FieldError as exc:
        raise ChangeError("invalid_input", str(exc)) from None
    return change.plan_change(paths, [change.SettingChange(values.folder_place(folder_path), values.F_ALWAYS_APPROVE,
                                                           devices_model.always_approve_texts(merged))])


def plan_always_remove(paths: ProtectedPaths, folder: str, indexes: Sequence[int]) -> ChangePlan:
    """フォルダの「常に承認」から外す計画を作る（何も書かない）。``indexes`` は ``own_always_approve`` の並びの番号（0 から。何個でも）。

    外すのは安全を厳しくする向きなので、確認の画面は要らない（``plan.needs_confirm`` は偽。CLI は今の folder-settings と同じく TTY の
    確かめを求める）。外した結果は監査ログに書く。引き継いだ件（親のフォルダの件）は、親のフォルダの設定から外す。
    """
    folder_path = _folder_of(folder)
    current = _own_always(paths, folder_path)
    wanted = list(indexes)
    if not wanted or any(isinstance(i, bool) or not isinstance(i, int) or i < 0 or i >= len(current) for i in wanted):
        raise ChangeError("invalid_input", "外す番号が一覧にありません")
    remaining = [entry for index, entry in enumerate(current) if index not in set(wanted)]
    return change.plan_change(paths, [change.SettingChange(values.folder_place(folder_path), values.F_ALWAYS_APPROVE,
                                                           devices_model.always_approve_texts(remaining))])


def plan_ai_shell_flag(paths: ProtectedPaths, folder: str, setting: str, value: bool | str) -> ChangePlan:
    """フォルダの AI のシェルの設定（``ai_shell_inherit_env``・``ai_shell_load_rc``。値は true・false・``"inherit"``）を変える計画を作る（何も書かない）。
    オンにするのは下げる向きなので確認の画面を通る（注意の文は ``describe.AI_SHELL_WARNING``）。オフ・引き継ぐに戻すのは確認なし。"""
    if setting not in (values.F_AI_SHELL_ENV, values.F_AI_SHELL_RC):
        raise ChangeError("invalid_input", "知らない設定の名前です")
    return change.plan_change(paths, [change.SettingChange(values.folder_place(_folder_of(folder)), setting, value)])


def plan_rag_cases(paths: ProtectedPaths, folder: str, value: values.Value) -> ChangePlan:
    """フォルダの「RAG で検索する案件」（REQ-75。値は ``"inherit"``・``"none"``・案件の名前の並び）を変える計画を作る（何も書かない）。
    案件が増える・「なし」から案件を結ぶのは下げる向きなので、確認の画面を通り、監査ログに残す（LLM の許可と同じ扱い）。狭める・外す・引き継ぐに戻すのは確認なし。
    案件の名前の形・件数（20件まで）は、ここで確かめる（``ChangeError(invalid_input)``）。"""
    return change.plan_change(paths, [change.SettingChange(values.folder_place(_folder_of(folder)), values.F_RAG_CASES, value)])


SOURCE_LLM_DEFAULT ="全体の既定（許可しない）"
SOURCE_MUST_DEFAULT = "組み込みの初期値（オン）"
SOURCE_AUTO_ACCEPT_DEFAULT = "全体の設定"
SOURCE_AI_SHELL_DEFAULT = "組み込みの初期値（オフ）"
SOURCE_RAG_DEFAULT = "全体の既定（なし）"


def llm_default_label(permission: LlmPermission) -> str:
    """継承元の文の、全体の既定の側（REQ-70）：「全体の既定（許可しない／すべてのプロファイル／ID…）」。"""
    if permission.is_all:
        text = describe.ALL_PROFILES_TEXT
    elif permission.profile_ids:
        text = "、".join(permission.profile_ids)
    else:
        text = "許可しない"
    return f"全体の既定（{text}）"


def inherited_sources(chain: Sequence[devices_model.Folder], llm_default: LlmPermission = PERMISSION_NONE) -> dict[str, Any]:
    """フォルダの親から子への並びに当てて、安全の設定の各行の引き継ぎの元を決める（REQ-60。フォルダの設定の窓と、機器の窓の安全の表示が
    同じ決め方を使う）。値は (フォルダのパス（組み込み・全体なら空）, 画面に出す文)。フォルダのパスの文は ``devices_model.folder_text``。
    キーは llm_profiles・must_approve（項目ごとの辞書）・host_key_auto_accept。"""

    def pair(source: tuple[str, ...] | None, fallback: str) -> tuple[str, str]:
        return (devices_model.folder_text(source), devices_model.folder_text(source)) if source is not None else ("", fallback)

    return {"llm_profiles": pair(devices_model.llm_profiles_source(chain), llm_default_label(llm_default)),
            "must_approve": {item: pair(devices_model.must_approve_source(chain, item), SOURCE_MUST_DEFAULT)
                             for item in devices_model.MUST_APPROVE_ITEMS},
            "host_key_auto_accept": pair(devices_model.host_key_auto_accept_source(chain), SOURCE_AUTO_ACCEPT_DEFAULT),
            "rag_cases": pair(devices_model.rag_cases_source(chain), SOURCE_RAG_DEFAULT),
            "ai_shell_inherit_env": pair(devices_model.ai_shell_inherit_env_source(chain), SOURCE_AI_SHELL_DEFAULT),
            "ai_shell_load_rc": pair(devices_model.ai_shell_load_rc_source(chain), SOURCE_AI_SHELL_DEFAULT)}


def device_safety_view(effective: guard.Effective, device: devices_model.Device) -> dict[str, Any]:
    """機器に今効いている安全の設定（読むだけの欄）。各行に、どこから引き継いだ値か（``*_source_label``。フォルダのパス・全体の設定・
    組み込みの初期値）を添える（REQ-60）。機器ごとの安全の設定は無いので、機器のフォルダと同じ結果になる。``folder`` は機器のフォルダ。"""
    safety = effective.device(device)
    chain = effective.devices.chain(device.folder)
    sources = inherited_sources(chain or [], effective.llm_default)
    return {"llm_profiles": "all" if safety.llm_all else list(safety.llm_profiles),
            "llm_text": (describe.ALL_PROFILES_TEXT if safety.llm_all
                         else "、".join(safety.llm_profiles) if safety.llm_profiles else "許可なし"),
            "llm_source": sources["llm_profiles"][0], "llm_source_label": sources["llm_profiles"][1],
            "must_approve": [{"item": item, "label": devices_model.MUST_APPROVE_LABELS[item], "on": safety.must_approve[item],
                              "source": sources["must_approve"][item][0], "source_label": sources["must_approve"][item][1]}
                             for item in devices_model.MUST_APPROVE_ITEMS],
            "host_key_auto_accept": safety.host_key_auto_accept, "host_key_source": sources["host_key_auto_accept"][0],
            "host_key_source_label": sources["host_key_auto_accept"][1],
            "ai_shell_inherit_env": safety.ai_shell_inherit_env, "ai_shell_inherit_env_source_label": sources["ai_shell_inherit_env"][1],
            "ai_shell_load_rc": safety.ai_shell_load_rc, "ai_shell_load_rc_source_label": sources["ai_shell_load_rc"][1],
            "always_approve": [_entry_view(source.entry, source=devices_model.folder_text(source.folder))
                               for source in safety.always_approve],
            "rag_cases": list(safety.rag_cases), "rag_cases_source_label": sources["rag_cases"][1],
            "folder": devices_model.folder_text(device.folder), "pending": safety.pending}


def new_device_defaults(paths: ProtectedPaths) -> editing.NewDeviceDefaults:
    """新しい機器の最初の値（文字コード・Enter の改行・BS/DEL・古いSSH）を、config.toml の ``[comfort] default_*`` から作る（REQ-60）。
    ファイルが無ければ固定値。壊れていれば ``ChangeError``（``config_error``。機器一覧の直しと同じ「設定ファイルが読めない」）。"""
    if paths.config_file is None:
        return editing.NewDeviceDefaults()
    try:
        comfort = load_config(paths.config_file).comfort
    except ConfigError as exc:
        raise ChangeError("config_error", f"設定ファイルが読めないので変えられません：{exc}") from None
    return editing.NewDeviceDefaults(encoding=comfort.default_encoding, enter=comfort.default_enter,
                                     backspace=comfort.default_backspace, legacy_ssh=comfort.default_legacy_ssh)


# ---- 変更の計画 ----
def requested_changes(paths: ProtectedPaths, request: dict[str, Any]) -> list[change.SettingChange]:
    """画面の要求（``mode`` は set・adopt・revert）から、変更の並びを作る。誤りは ``ChangeError``。"""
    mode = request.get("mode", "set")
    if mode == "set":
        raw = request.get("changes")
        if not isinstance(raw, list) or not raw or not all(
                isinstance(item, dict) and isinstance(item.get("place"), str) and isinstance(item.get("setting"), str)
                and "value" in item for item in raw):
            raise ChangeError("invalid_input", "変える設定の並び（場所・名前・値）を渡してください")
        return [change.SettingChange(item["place"], item["setting"], item["value"]) for item in raw]
    if mode in ("adopt", "revert"):
        raw = request.get("items")
        if not isinstance(raw, list) or not raw or not all(
                isinstance(item, dict) and isinstance(item.get("place"), str) and isinstance(item.get("setting"), str)
                for item in raw):
            raise ChangeError("invalid_input", "内部エラー：要求の形式が正しくありません（コード：items）")
        picks = [(item["place"], item["setting"]) for item in raw]
        return (change.adopt_changes if mode == "adopt" else change.revert_changes)(paths, picks)
    raise ChangeError("invalid_input", "mode は set・adopt・revert のどれかにしてください")


def plan_request(paths: ProtectedPaths, request: dict[str, Any]) -> ChangePlan:
    """画面の要求から変更の計画を作る（何も書かない）。"""
    return change.plan_change(paths, requested_changes(paths, request))


def plan_setting(paths: ProtectedPaths, place: str, setting: str, value: values.Value) -> ChangePlan:
    """1つの設定を変える計画を作る（何も書かない。CLI の ``config set``・``devices folder-settings``）。"""
    return change.plan_change(paths, [change.SettingChange(place, setting, value)])


def plan_settings(paths: ProtectedPaths, items: Sequence[tuple[str, str, values.Value]]) -> ChangePlan:
    """いくつかの設定を一度に変える計画を作る（何も書かない）。"""
    return change.plan_change(paths, [change.SettingChange(place, setting, value) for place, setting, value in items])


def plan_adopt(paths: ProtectedPaths, picks: Sequence[tuple[str, str]]) -> ChangePlan:
    """手での書き換えを「この値を使う」にする計画を作る（何も書かない）。"""
    return change.plan_change(paths, change.adopt_changes(paths, picks))


def plan_revert(paths: ProtectedPaths, picks: Sequence[tuple[str, str]]) -> ChangePlan:
    """手での書き換えを「元に戻す」計画を作る（何も書かない）。"""
    return change.plan_change(paths, change.revert_changes(paths, picks))


def plan_edit(paths: ProtectedPaths, operate: Callable[[devices_model.DeviceList], editing.EditResult]) -> ChangePlan:
    """機器一覧を直す計画を作る（何も書かない。足す・直す・消す・複製・移す・フォルダの操作・フォルダの聞く形）。"""
    return change.plan_devices_edit(paths, operate)


def is_noop(plan: ChangePlan) -> bool:
    """書くものが何も無い計画（変わらない）。"""
    if plan.edit is not None:
        return not plan.devices_changed and not plan.records
    return not plan.items


def tty_required(plan: ChangePlan) -> bool:
    """CLI でこの計画を書くのに TTY の確かめが要るか（ADR-0006 決定4 の注記）：確認が要る変更（効く値が下がる・移す・聞く形を足す・フォルダを移す）、
    保護された設定の変更（全体・フォルダの設定。上げる変更も）、聞く形の変更（足す・変える・消す）。
    機器・フォルダを足す・消す・名前を変えるだけ（効いている値を変えない記録だけ）は要らない（今の ``devices import`` と同じ扱い）。"""
    if plan.needs_confirm or plan.items:
        return True
    return plan.edit is not None and bool(plan.edit.prompts or plan.edit.folder_prompts)


# ---- 確認の中身・結果の記述 ----
def protected_confirm_view(plan: ChangePlan) -> dict[str, Any]:
    """保護された設定の変更の確認の中身（画面の確認の窓と、CLI の端末の確認が同じ中身を出す）。"""
    return {"items": [describe.item_view(i.place, i.setting, i.before, i.after) for i in plan.items],
            "lowerings": [describe.describe(item).as_dict() for item in plan.lowerings],
            "moves": [describe.move_view(move.device, move.old_folder, move.new_folder, move.before, move.after)
                      for move in plan.moves]}  # REQ-28：機器を移す変更は、安全側でも必ず確認になる


def edit_confirm_view(plan: ChangePlan, *, all_prompts: bool = False) -> dict[str, Any]:
    """機器一覧の直しの確認の中身。``all_prompts`` が真なら、聞く形は足す形のないもの（消す・減らす）も出す（CLI は聞く形の変更に必ず TTY の確かめを求めるため）。"""
    prompts = list(plan.prompt_adds)
    if all_prompts and plan.edit is not None:
        shown = {item.device for item in prompts}
        for item in plan.edit.prompts:
            if item.device not in shown:
                prompts.append(item)
        for item in plan.folder_prompt_changes:  # フォルダの聞く形：前と後は、そのフォルダで効く形（引き継ぎを計算した値。出所と影響する機器つき）
            if item.device not in shown:
                prompts.append(item)
    view: dict[str, Any] = {
        "items": [],
        "moves": [describe.move_view(move.device, move.old_folder, move.new_folder, move.before, move.after)
                  for move in plan.moves],
        "folder_moves": [describe.folder_move_view(old, new, count) for old, new, count in plan.folder_moves],
        "move_note": (describe.FOLDER_MOVE_NOTE if plan.folder_moves else describe.MOVE_NOTE) if plan.moves or plan.folder_moves else "",
        "lowerings": ([describe.credential_add_lowering([describe.target_change_view(t.device, t.credential, t.rows) for t in plan.credential_adds]).as_dict()]
                      if plan.credential_adds else []) + [describe.describe(item).as_dict() for item in plan.lowerings],
        "prompts": [describe.prompt_view(item.device, item.before.username, item.after.username,
                                         item.before.password, item.after.password, before_source=item.before_source,
                                         after_source=item.after_source, devices=item.devices) for item in prompts],
        "prompt_warning": describe.LOGIN_PROMPT_WARNING if prompts else ""}
    if plan.folder_settings:  # REQ-98：AI から頼まれた、中身ごとのフォルダの削除・その戻し。題・説明・ボタンの文字は、今の取り込みの確認と同じく Python が渡す
        view.update(deleted_folder_settings_view(plan.folder_settings))
    return view


FOLDER_SETTINGS_DELETE_NOTE: Final = "（フォルダごと消えます）"
FOLDER_SETTINGS_RESTORE_NOTE: Final = "（元に戻します）"


def deleted_folder_settings_view(items: Sequence[editing.FolderSettingsChange]) -> dict[str, Any]:
    """REQ-98：フォルダの保護された設定が消える・戻るときの、確認の窓の中身（「名前：前 → 後」の行と、題・説明・ボタンの文字）。
    消すときは「フォルダを中身ごと削除する確認」［削除する］、戻すときは「元に戻す変更の確認」［戻す］。"""
    restoring = any(item.restored for item in items)
    note = FOLDER_SETTINGS_RESTORE_NOTE if restoring else FOLDER_SETTINGS_DELETE_NOTE
    rows: list[dict[str, Any]] = []
    for item in items:
        place = values.folder_place(item.path)
        for setting, value in item.items:
            neutral = values.neutral_value(setting)
            before, after = (neutral, value) if item.restored else (value, neutral)
            row = describe.item_view(place, setting, before, after)
            row["note"] = note
            rows.append(row)
    return {
        "folder_settings": rows,
        "title": "元に戻す変更の確認" if restoring else "フォルダを中身ごと削除する確認",
        "intro": ("元に戻すと、フォルダの設定（LLM の許可・承認必須などの保護された設定）も戻ります。内容を確認し、問題なければ［戻す］を押してください。" if restoring
                  else "フォルダを中身ごと削除します。フォルダの保護された設定（LLM の許可・承認必須など）も一緒に消えます。内容を確認し、問題なければ［削除する］を押してください。"),
        "apply_text": "戻す" if restoring else "削除する",
    }


def edit_result(edit: editing.EditChange) -> dict[str, Any]:
    """書いたあとに返す、何が起きたかの記述。"""
    join = devices_model.folder_text
    return {"changed": True, "added": list(edit.added), "removed": list(edit.removed),
            "renamed": [[old, new] for old, new in edit.renamed],
            "moved": [{"device": name, "from": join(old), "to": join(new)} for name, old, new in edit.moved],
            "folders_added": [join(path) for path in edit.folders_added],
            "folders_removed": [join(path) for path in edit.folders_removed],
            "folders_renamed": [[join(old), join(new)] for old, new in edit.folders_renamed],
            "folders_moved": [[join(old), join(new)] for old, new in edit.folders_moved]}


# ---- 書く ----
def write_plan(paths: ProtectedPaths, plan: ChangePlan, audit: AuditLog | None, *, confirmed: Confirmed | None = None,
               entrance: str = "gui") -> change.Applied:
    """計画を書く（先に監査ログ、そのあとファイル。監査ログに書けなければファイルは書かない）。

    確認が要る計画（``plan.needs_confirm``）と、CLI から書く ``tty_required`` の計画は、人が確かめた印（``confirmed``）が無ければ、何も書かずに
    ``ChangeError``（``confirmation_required``）で断る。``entrance`` は書く口の入口（gui か cli。監査ログの入口は ``audit`` が持つ）。
    """
    needs = plan.needs_confirm or (entrance == "cli" and tty_required(plan))
    if needs and not is_confirmed(confirmed):
        raise ChangeError("confirmation_required", "人が確認していないため、書き込んでいません（確認が必要な変更です）")
    return change.apply_plan(paths, plan, audit)


# ---- 「シリアル」フォルダ（REQ-80。ADR-0041 決定1）----
def ensure_serial_folder(paths: ProtectedPaths, audit: AuditLog | None, *, entrance: str = "gui") -> bool:
    """機器一覧に「シリアル」フォルダが無ければ、いちばん上の階の最後に足して書く（あれば何もしない。何度呼んでもよい）。足したら真。

    機器一覧の編集と同じ道（保護された設定の変更の計画を作り、それを当てる道）で書く。決まりはすべて「引き継ぐ」なので、確認は要らない。
    書けないとき（設定が読めない・監査ログに書けない）は ``ChangeError``。"""

    def operate(devices: devices_model.DeviceList) -> editing.EditResult:
        if serial_folder.has_serial_folder(devices):
            return editing.EditResult(devices)
        return editing.EditResult(serial_folder.with_serial_folder(devices),
                                  editing.EditChange(folders_added=(serial_folder.SERIAL_FOLDER_PATH,)))

    plan = plan_edit(paths, operate)
    if is_noop(plan):
        return False
    write_plan(paths, plan, audit, entrance=entrance)
    return True
