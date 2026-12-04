"""端末ログのファイル名の規則を、登録した LLM のプロファイルに考えてもらう（2026-11-20）。

- 送るのは利用者の希望の文だけ（機器の名前・出力・設定は送らない）。必ず関所（ADR-0018）を通す（伏せ字・上限・作業記録）
- プロファイルは、今使う設定（active）か、渡された ID。利用者が設定の窓でボタンを押したときだけ呼ぶ（「利用者が明示して選んだ」扱い）
- 作業記録は、1回の呼び出しごとに1つの作業として作り、終わりを書く（終わっていない作業の記録として残さない）
- 答えの規則はソフトの確かめに通ったものだけ。保存はしない（画面が欄に入れ、人が「保存」を押す）
"""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping
from typing import Any

from commandpilot.llm.gateway import Gateway
from commandpilot.llm.gateway.permission import UserChoice
from commandpilot.parts.loader import load_part_by_name, run_part
from commandpilot.parts.runtime import PartHalted
from commandpilot.parts.spec import PartPlaces
from commandpilot.settings.llm_profiles import LlmProfilesError, load_profiles, profiles_path
from commandpilot.settings.llm_usage import LlmUsageError, load_llm_usage, usage_settings_path
from commandpilot.settings.paths import Locations
from commandpilot.tasks.record import TaskRecord, TaskRecordError, new_task_id

PART_NAME = "log_name_rule"


def suggest(locations: Locations, wish: str, *, profile_id: str | None = None, places: PartPlaces | None = None,
            environ: Mapping[str, str] | None = None, clock: Callable[[], float] = time.time, key_loader: Any = None,
            client_factory: Any = None) -> dict[str, Any]:
    """{"ok": True, "rule", "explanation", "profile"} か {"ok": False, "code", "message"}。"""

    if not isinstance(wish, str) or not wish.strip():
        return {"ok": False, "code": "bad_wish", "message": "どんな名前にしたいかを書いてください"}
    try:
        profiles = load_profiles(profiles_path(locations))
    except LlmProfilesError as exc:
        return {"ok": False, "code": "profiles_invalid", "message": f"LLM の設定を読めません：{exc}"}
    if profiles is None:
        return {"ok": False, "code": "profiles_missing", "message": "LLM の設定がありません。設定の「AI」タブで登録してください"}
    profile = profiles.active_profile if profile_id is None else profiles.get(profile_id)
    if profile is None:
        return {"ok": False, "code": "profile_not_found", "message": "そのプロファイルが LLM の設定にありません"}
    try:
        usage = load_llm_usage(usage_settings_path(locations))
    except LlmUsageError as exc:
        return {"ok": False, "code": "usage_settings_invalid", "message": f"LLM の使用量の設定を読めません：{exc}"}
    part = load_part_by_name(places or PartPlaces(), PART_NAME)
    try:
        value = part.input_model(wish=wish)
    except ValueError as exc:
        return {"ok": False, "code": "bad_wish", "message": str(exc).splitlines()[-1]}
    gateway = Gateway(profiles_file=profiles_path(locations), data_dir=locations.data_dir, settings=usage, clock=clock,
                      environ=environ, key_loader=key_loader, client_factory=client_factory)
    try:
        task = TaskRecord(locations.data_dir, new_task_id(), clock=clock)
    except TaskRecordError as exc:
        return {"ok": False, "code": "task_record_error", "message": str(exc)}

    def send(request):  # noqa: ANN001, ANN202
        return gateway.ask(request, profile_id=profile.id, permission=UserChoice(profile.id), task=task)

    try:
        result = run_part(part, value, send)
    except (TaskRecordError, OSError) as exc:
        return {"ok": False, "code": "task_record_error", "message": f"作業記録を書けませんでした（{type(exc).__name__}）"}
    finally:
        try:
            task.append("task_finished", {"exit_code": 0, "stop_reason": "log_name_rule", "calls": 1, "rounds": 0, "waited_seconds": 0})
        except (TaskRecordError, OSError):
            pass
    if isinstance(result, PartHalted):
        from commandpilot.cli.render_part import reason_text

        return {"ok": False, "code": result.reason, "message": f"規則を作れませんでした：{reason_text(result.reason)}"}
    output = result.output
    from commandpilot.terminal.logs.naming import check_name_format

    try:
        rule = check_name_format(output.rule)
    except ValueError as exc:
        return {"ok": False, "code": "bad_rule", "message": f"AI の答えの規則が使えません：{exc}"}
    return {"ok": True, "rule": rule, "explanation": output.explanation, "profile": profile.name}
