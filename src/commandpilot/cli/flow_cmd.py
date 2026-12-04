"""``commandpilot-cli flow run investigate``：機器につないだまま AI が読み取りのコマンドを考えて打ち、報告を出す（ADR-0021 決定4・5、ADR-0006。REQ-38）。

    flow run investigate --device <機器> --ask <依頼> [--profile <ID>] [--dry-run] [--json]

機器一覧の機器に、今の接続の部品（資格情報・自動ログイン・ホスト鍵の決まり）でつなぐ。ホスト鍵が未受け入れ・記録と違うときは、つながず、何も送らず、
``hostkeys accept``・``hostkeys replace`` を案内して終了コード 2。変更の流れは無い（``flow run change`` は引数の誤りで 2）。

使うプロファイル（LLM の接続）：``--profile`` があれば、それが機器のフォルダの許可に入っているときだけ使う。無ければ、フォルダが許可しているプロファイルが
1つのときだけ、それを使う。許可が無い・許可されていない・2つ以上あって指定が無い、は何も送らず終了コード 2。許可は保護された設定の「今効いている値」で引く
（手で下げた値は、画面で確かめるまで効かない。ADR-0017）。

人に聞く口：標準入力と標準出力の両方が端末のとき（TTY）だけ、キーボードで聞く（承認・続けるか・送られましたか？ など）。TTY でなければ、聞かずに止める
（承認が要る行の手前は 5、それ以外の判断は 3。ADR-0006・0021 決定3）。承認を引数・環境変数・依頼のファイルから通す口は無い。

``--dry-run``：機器にも LLM にもつながない。機器とプロファイルを確かめたら、依頼の整理に送る中身（伏せ字の後）を出して 0。

終了コード：0 報告まで出せた／1 送れたか不明・終わりが確かめられなかった・つながらない・認証に失敗した・設定を読めない・報告を出さずに終えた／2 受け付けなかった
（引数・機器・プロファイル・ホスト鍵など。何も送らない）／3 上限・人の判断で止めた／4 一部が未実施／5 承認待ち／130 Ctrl+C。

進み具合は標準エラー（区分の名前は ADR-0029 決定2 と同じ）。報告は標準出力、``--json`` で1つの JSON（形は ``cli/render_flow.py``）。始めるとき、標準エラーに
LLM のプロファイル名と、つなぐ機器（ホスト:ポート）を出す（ADR-0017 決定2）。機器へつなぐ処理・LLM の接続・時計は、テスト用の差し替え（``FlowHooks``）で、CLI の引数にはしない。
"""

from __future__ import annotations

import argparse
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, TextIO

from commandpilot.cli import confirm_tty, render_flow, render_part, render_rules
from commandpilot.cli.ask_tty import TtyHuman
from commandpilot.cli.exit_codes import ExitCode
from commandpilot.cli.render_audit import safe
from commandpilot.flows import investigate as flow
from commandpilot.flows.folder_permission import ProtectedFolderPermission, allowed_profiles
from commandpilot.flows.human import HumanPort, NoHuman
from commandpilot.flows.role_profiles import RoleRouter, known_roles
from commandpilot.llm.gateway import Gateway, NotSent, reasons
from commandpilot.parts.spec import PartError, PartPlaces
from commandpilot.profiles.loader import ProfileError, load_profile
from commandpilot.safety.audit import AuditLog
from commandpilot.cli.hop_open import CliHopOpening
from commandpilot.flows.hop_support import build_hop_support
from commandpilot.safety.classify import RuleFormatError, load_rules
from commandpilot.safety.classify.overrides import rule_override_notice
from commandpilot.safety.protected import guard
from commandpilot.safety.protected.guard import Effective, ProtectedPaths
from commandpilot.settings.config import ConfigError
from commandpilot.settings.credentials.book import CredentialBook
from commandpilot.settings.devices.store import DevicesFileError, devices_path, load_devices
from commandpilot.flows.rag_search import ENTRANCE_CLI, RagPlan
from commandpilot.pilot_call.rag import RagService
from commandpilot.settings.llm_profiles import LlmProfilesError, load_profiles, profiles_path
from commandpilot.settings.llm_usage import LlmUsageError, load_llm_usage, usage_settings_path
from commandpilot.settings.paths import Locations, audit_log_path, known_hosts_path, terminal_log_directory
from commandpilot.safety.gate.record import SENDING
from commandpilot.tasks.record import TaskRecord, TaskRecordError, new_task_id
from commandpilot.terminal.open_terminal import LogSettings
from commandpilot.tools import open_device as opening

USER_RULES_DIR_NAME = "user-rules"
FLOW_PROFILE = "linux"  # 既定の機種（機器の機種から決める。REQ-47。この名前は既定の機種の意味で残す）


@dataclass
class FlowHooks:
    """テスト用の差し替え（CLI の引数にはしない。利用者やデバッグ中の LLM が、承認・接続・LLM の送り先を引数から変えられないように）。"""

    opener: Callable[..., Any] | None = None  # open_device の代わり（機器へつなぐ処理）。``OpenedDevice`` の形を返す
    client_factory: Any = None  # LLM の接続の差し替え（関所へ）
    key_loader: Any = None
    clock: Callable[[], float] = time.time
    sleep: Callable[[float], None] = time.sleep
    places: PartPlaces | None = None
    open_options: dict[str, Any] = field(default_factory=dict)  # open_device への追加の引数（待ち時間など）


def _reject(code: int, reason: str, message: str, out: TextIO, err: TextIO, *, as_json: bool) -> int:
    """機器につなぐ前に断る（何も送っていない）。理由は標準エラー（--json のときは標準出力にも）。"""
    print(safe(message), file=err)
    if as_json:
        print(render_flow.render_error_json(code, reason, message), file=out)
    return code


def run(
    args: argparse.Namespace,
    locations: Locations,
    environ: Mapping[str, str] | None,
    out: TextIO,
    err: TextIO,
    *,
    stdin: TextIO,
    term: confirm_tty.Terminal,
    human: HumanPort | None = None,
    hooks: FlowHooks | None = None,
    store: Any = None,
) -> int:
    """``flow run investigate``。終了コードは、モジュールの説明のとおり。"""
    hooks = hooks or FlowHooks()
    as_json = bool(getattr(args, "json", False))
    ask = args.ask
    if not ask.strip():
        return _reject(int(ExitCode.REJECTED), flow.REASON_BAD_ASK, "--ask に依頼の文を書いてください", out, err, as_json=as_json)

    # 機器・保護された設定（今効いている値）
    try:
        devices = load_devices(devices_path(locations))
    except DevicesFileError as exc:
        return _reject(int(ExitCode.ANOMALY), "devices_unreadable", f"機器一覧を読めません：{exc}", out, err, as_json=as_json)
    device = devices.find_device(args.device)
    if device is None:
        return _reject(int(ExitCode.REJECTED), "unknown_device", "その機器が機器一覧にありません（devices list で確かめてください）", out, err, as_json=as_json)
    try:
        effective = guard.load_effective(ProtectedPaths(locations.config_file, devices_path(locations), audit_log_path(locations)))
    except (ConfigError, DevicesFileError) as exc:
        return _reject(int(ExitCode.ANOMALY), "settings_unreadable", f"設定を読めません：{exc}", out, err, as_json=as_json)

    # 使うプロファイル（機器のフォルダが許しているものだけ）
    # 「すべてのプロファイル」（REQ-70）は今あるプロファイルすべて。先にプロファイルを読む（読めない誤りの文は、許可があるときだけ出す）
    try:
        llm_profiles = load_profiles(profiles_path(locations))
        profiles_error: LlmProfilesError | None = None
    except LlmProfilesError as exc:
        llm_profiles, profiles_error = None, exc
    available = tuple(p.id for p in llm_profiles.profiles) if llm_profiles is not None else ()
    chosen = _choose_profile(args.profile, allowed_profiles(effective, device.name, available), device.name)
    if profiles_error is not None and effective.device(device).any_llm:
        return _reject(int(ExitCode.REJECTED), reasons.PROFILES_INVALID, f"LLM のプロファイルを読めません：{profiles_error}", out, err, as_json=as_json)
    if not isinstance(chosen, str):
        return _reject(int(ExitCode.REJECTED), chosen[0], chosen[1], out, err, as_json=as_json)  # type: ignore[index]
    profile_id: str = chosen  # type: ignore[assignment]
    if llm_profiles is None or llm_profiles.get(profile_id) is None:
        return _reject(
            int(ExitCode.REJECTED), reasons.PROFILE_NOT_FOUND, f"LLM のプロファイル（{profile_id}）が設定にありません（llm check で確かめてください）", out, err, as_json=as_json
        )
    llm_profile = llm_profiles.get(profile_id)
    request = flow.DeviceInvestigateRequest(ask=ask, device=device.name, profile_id=profile_id)

    if args.dry_run:
        return _dry_run(request, locations, hooks, out, err, as_json=as_json, profile_name=llm_profile.name, effective=effective)

    try:
        flow_profile = load_profile(device.platform)  # 機器の機種から決める（REQ-47）
    except ProfileError as exc:
        return _reject(int(ExitCode.ANOMALY), "profile_error", f"調査の流れの設定を読めません：{exc}", out, err, as_json=as_json)
    try:
        overrides = effective.rule_overrides(device.platform)  # REQ-84：今効いている分類の上書き
        rules = load_rules(device.platform, user_rules_dir=locations.settings_dir / USER_RULES_DIR_NAME, overrides=overrides)
    except (RuleFormatError, ModuleNotFoundError) as exc:
        return _reject(int(ExitCode.ANOMALY), "rules_error", f"コマンドの分類の一覧を読めません：{safe(str(exc))}", out, err, as_json=as_json)
    if rules.user_errors:
        print(render_rules.render_user_rule_errors(rules.user_errors), file=err)
    try:
        usage = load_llm_usage(usage_settings_path(locations))
    except LlmUsageError as exc:
        return _reject(int(ExitCode.REJECTED), reasons.USAGE_SETTINGS_INVALID, f"LLM の使用量の設定を読めません：{exc}", out, err, as_json=as_json)

    # 人に聞く口：端末のキーボード（TTY のときだけ）。TTY でなければ聞かない
    tty = term.tty
    paths = ProtectedPaths(locations.config_file, devices_path(locations), audit_log_path(locations))
    from commandpilot.cli import devices_edit_cmd

    port: HumanPort = human if human is not None else (
        TtyHuman(stdin, err, save_always=devices_edit_cmd.make_always_saver(locations, term, err)) if tty else NoHuman()
    )  # 「常に承認」を保存する関数は、TTY の人に聞く口だけに渡す（人のいない口・偽の口には渡さない）
    print(render_flow.start_notice(llm_profile.name, profile_id, opening.destination_of(device)), file=err)

    book = CredentialBook.for_locations(locations, store)
    opener = hooks.opener or opening.open_device
    log_settings = LogSettings(
        terminal_log_directory(locations, effective.config.comfort.terminal_log_dir), effective.config.comfort.terminal_log_timestamp,
        effective.config.comfort.terminal_log_omit_pager, tuple(effective.config.comfort.password_prompts),
        effective.config.comfort.terminal_log_name_format, effective.config.comfort.terminal_log_plain,
    )
    try:
        open_args: dict[str, Any] = dict(
            log_settings=log_settings, known_hosts=known_hosts_path(locations), book=book, ask_secret=term.secret if tty else None,
            **hooks.open_options,
        )
        opened = opener(devices, device, **open_args)
    except opening.OpenDeviceError as exc:
        return _reject(exc.exit_code, exc.kind, exc.message, out, err, as_json=as_json)
    hop_opening = CliHopOpening(devices, opener=opener, open_args=open_args)  # 経路 A（登録の経路）で開く口。開いた接続は、終わりにまとめて閉じる（REQ-67）
    try:
        for notice in opened.notices:
            print(safe(notice), file=err)
        gateway = Gateway(
            profiles_file=profiles_path(locations), data_dir=locations.data_dir, settings=usage, clock=hooks.clock, environ=environ,
            key_loader=hooks.key_loader, client_factory=hooks.client_factory, folder_permission=ProtectedFolderPermission(effective),
        )
        start = gateway.start_notice(profile_id)
        notices = tuple(item for item in (start, rule_override_notice(sum(1 for item in rules.applied_overrides if item.weakens))) if item)
        # 役割・部品ごとのプロファイル（REQ-57）：主と違う送り先があるときは、使う先を全部、始めに出す
        targets = RoleRouter(
            gateway=gateway, device=device.name, main_id=profile_id, roles=known_roles(effective.config.llm)
        ).targets()
        if targets:
            print(render_flow.targets_notice(targets), file=err)
        task = TaskRecord(locations.data_dir, new_task_id(), clock=hooks.clock)
        audit = AuditLog(audit_log_path(locations), entrance="cli")
        try:
            outcome = flow.run_investigate(
                request, link=opened.link, protected=effective, config=effective.config, rules=rules, profile=flow_profile, gateway=gateway,
                task=task, audit=audit, human=port, progress=render_flow.CliProgress(err), places=hooks.places, clock=hooks.clock, rag=_rag_plan(args, effective, device.name),
                sleep=hooks.sleep, notices=notices, standing_reads=_standing_reader(paths),
                hop=build_hop_support(  # 機器一覧の別の機器へ1段だけ乗り込める（REQ-65）。CLI は人が端末で打てないので、人の入力が要るときは失敗にする
                    devices, book=book, user_rules_dir=locations.settings_dir / USER_RULES_DIR_NAME, can_type=False, overrides_for=effective.rule_overrides,
                    find_open=hop_opening.find_open, open_new=hop_opening.open_new, has_paused=hop_opening.has_paused,
                ),
            )
        except KeyboardInterrupt:
            print(_interrupted_text(task), file=err)
            return int(ExitCode.INTERRUPTED)
    finally:
        hop_opening.close_all()
        opened.close()
    if as_json:
        print(render_flow.render_json(outcome), file=out)
    else:
        text = render_flow.render_human(outcome)
        if text:
            print(text, file=out)
    notice = render_flow.render_notice(outcome)
    if notice:
        print(notice, file=err)
    return outcome.exit_code


def _rag_plan(args: argparse.Namespace, effective: Effective, device_name: str) -> RagPlan | None:
    """機器に結んだ案件があるときだけ、案件資料の自動の検索の設定を作る（REQ-75。ADR-0039）。--no-rag・結んだ案件なし → None。
    CLI からは常に伏せて送る（原文にしてよいかは常に偽。ADR-0037 決定10）。PartsPilot の CLI の場所は、音声入力と同じ設定。"""
    if getattr(args, "no_rag", False):
        return None
    found = effective.devices.find_device(device_name)
    cases = tuple(effective.device(found).rag_cases) if found is not None else ()
    if not cases:
        return None
    configured = effective.config.comfort.voice_partspilot_cli
    return RagPlan(device_name, cases, RagService(lambda: configured), None, ENTRANCE_CLI)


def _standing_reader(paths: ProtectedPaths):  # noqa: ANN202
    """機器名から、今効いている「常に承認」を読み直す関数（承認の問いで always を選んだ後の保存を、次の1手から効かせるため）。
    読めないときは空（覚えを使わない＝聞き直す側）。"""

    def read(name: str):  # noqa: ANN202
        try:
            current = guard.load_effective(paths)
        except (ConfigError, DevicesFileError):
            return ()
        found = current.devices.find_device(name)
        return current.device(found).always_approve if found is not None else ()

    return read


def _sent_count(task: TaskRecord) -> int | None:
    """この作業で、機器へ書く直前の出来事（command_sending）を書いた回数。作業記録を読めなければ None（送ったかどうか分からない）。"""
    try:
        return sum(1 for row in task.read() if row.get("type") == SENDING)
    except (TaskRecordError, OSError):
        return None


def _interrupted_text(task: TaskRecord) -> str:
    """Ctrl+C のときの知らせ。何も送る前なら「何も送っていません」。送った後・結果を待っている間・作業記録が読めないときは、送ったものがあること・
    結果は作業記録（と端末ログ・機器の画面）で確かめること・自動で送り直さないことを書く。"""
    count = _sent_count(task)
    if count == 0:
        return "中断しました（機器へは何も送っていません。作業記録に中断を書きました）"
    how = "送ったかどうかを作業記録から確かめられません" if count is None else f"機器へ {count} 件のコマンドを送った記録があります（結果を待っている途中のものを含みます）"
    return (
        f"中断しました。{how}。結果は、作業記録（作業の ID：{task.task_id}）・端末ログ・機器の画面で確かめてください。"
        "中断したコマンドは、自動では送り直しません（2回実行されると困るコマンドがあるため）。作業記録に中断を書きました"
    )


def _choose_profile(requested: str | None, allowed: tuple[str, ...], device: str) -> str | tuple[str, str]:
    """使うプロファイルの ID を決める。決められなければ (理由の名前, 文)。"""
    if not allowed:
        return "folder_no_llm_permission", f"{safe(device)} のフォルダは、LLM の使用を許可していません（機器一覧の画面でフォルダの許可を設定してください）。何も送っていません"
    if requested is not None:
        if requested not in allowed:
            return "profile_not_allowed", f"プロファイル（{safe(requested)}）は、{safe(device)} のフォルダが許可していません。何も送っていません"
        return requested
    if len(allowed) == 1:
        return allowed[0]
    return "profile_ambiguous", f"{safe(device)} のフォルダは複数のプロファイルを許可しています。--profile で ID を指定してください（{'・'.join(allowed)}）"


def _dry_run(request: flow.DeviceInvestigateRequest, locations: Locations, hooks: FlowHooks, out: TextIO, err: TextIO, *, as_json: bool,
             effective: Effective,
             profile_name: str) -> int:
    """機器にも LLM にもつながず、依頼の整理に送る中身（伏せ字の後）を出す。"""
    try:
        preview = flow.dry_run_intake(request, locations=locations, places=hooks.places, roles=effective.config.llm, protected=effective)
    except PartError as exc:
        return _reject(int(ExitCode.ANOMALY), flow.REASON_PART_ERROR, f"部品を使えません：{exc}", out, err, as_json=as_json)
    if isinstance(preview, NotSent):
        return _reject(int(ExitCode.REJECTED), preview.reason, render_part.reason_text(preview.reason), out, err, as_json=as_json)
    if as_json:
        print(render_flow.render_dry_run_json(request.device, preview, request.profile_id), file=out)
        return int(ExitCode.OK)
    lines = [
        "送信：しない（--dry-run）。機器にも LLM にもつながず、依頼の整理に送る中身（伏せ字を当てた後）を出します",
        f"機器：{safe(request.device)}　プロファイル：{safe(profile_name)}（{safe(request.profile_id)}）",
    ]
    if preview.truncated_data:
        lines.append("切ったデータ：" + "、".join(f"{source}（{count:,}行省略）" for source, count in preview.truncated_data))
    if preview.profile_id and preview.profile_id != request.profile_id:  # 役割の設定で、依頼の整理は別のプロファイルに決まった（REQ-57）
        lines.append(f"依頼の整理に使うプロファイル：{safe(preview.profile_name)}（{safe(preview.profile_id)}）")
    lines.append("例の追加：" + ("足した" if preview.example_included else "足していない"))
    lines += ["--- 送る文ここから ---", preview.prompt.rstrip("\n"), "--- 送る文ここまで ---"]
    print("\n".join(lines), file=out)
    return int(ExitCode.OK)


__all__ = ["FLOW_PROFILE", "FlowHooks", "run"]
