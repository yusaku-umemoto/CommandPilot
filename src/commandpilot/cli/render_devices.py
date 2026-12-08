"""``devices list`` と ``devices import`` の出力を書き出す。表と JSON の形だけを持ち、確かめる処理は持たない。"""

from __future__ import annotations

from typing import Any

from commandpilot.cli.render import _dump, _pad, _width
from commandpilot.settings.devices import model
from commandpilot.settings.devices.importer import ImportIssue, ImportOutcome, ImportPlan
from commandpilot.settings.devices.listing import DeviceRow
from commandpilot.settings.devices.model import Device
from commandpilot.settings.devices.template import Written

_LIST_HEADER = ("フォルダ", "名前", "方式", "ホスト", "ポート")


def _device_json(device: Device) -> dict[str, Any]:
    return {
        "folder": model.folder_text(device.folder),
        "name": device.name,
        "kind": device.kind,
        "host": device.host,
        "port": device.port,
        "username": device.username,
        "encoding": device.encoding,
        "hostname": device.hostname,
        "credential": device.credential,  # 資格情報の名前（REQ-23。秘密ではない）
        "hop_vrf": device.hop_vrf,  # 乗り込むときのオプション（REQ-67。秘密ではない）
        "hop_source": device.hop_source,
    }


# ---- devices list ----
def _hop_text(device: Device) -> str:
    parts = []
    if device.hop_vrf:
        parts.append(f"VRF {device.hop_vrf}")
    if device.hop_source:
        parts.append(f"送り元 {device.hop_source}")
    return " / ".join(parts)


def render_list(rows: list[DeviceRow]) -> str:
    if not rows:
        return "機器はありません"
    # 資格情報を使う機器（REQ-23）・乗り込むときのオプションを登録した機器（REQ-67）があるときだけ、その列を足す。最後の列は幅をそろえない
    extras: list[tuple[str, Any]] = []
    if any(row.device.credential for row in rows):
        extras.append(("資格情報", lambda device: device.credential or ""))
    if any(row.device.hop_vrf or row.device.hop_source for row in rows):
        extras.append(("乗り込みオプション", _hop_text))
    header = (*_LIST_HEADER, *(title for title, _ in extras))
    table = [header] + [
        (row.folder_path, row.device.name, row.device.kind, row.device.host, str(row.device.port),
         *(get(row.device) for _, get in extras))
        for row in rows
    ]
    columns = len(header) - 1
    widths = [max(_width(line[i]) for line in table) for i in range(columns)]
    return "\n".join(
        "  ".join([*(_pad(line[i], widths[i]) for i in range(columns)), line[columns]]).rstrip() for line in table
    )


def render_list_json(rows: list[DeviceRow], folder: str | None) -> str:
    return _dump(
        {
            "folder": folder,
            "devices": [
                {
                    **_device_json(row.device),
                    "effective_hostname": row.hostname,
                    "effective_llm_profiles": "all" if row.llm_all else list(row.llm_profiles),
                    "effective_must_approve": dict(row.must_approve),
                }
                for row in rows
            ],
        }
    )


# ---- devices import ----
def _issue_text(issue: ImportIssue) -> str:
    where = []
    if issue.row is not None:
        where.append(f"{issue.row} 行目")
    if issue.column:
        where.append(issue.column)
    prefix = f"{' '.join(where)}: " if where else ""
    return f"{prefix}{issue.message}"


def _status_text(outcome: ImportOutcome) -> str:
    if outcome.plan.errors:
        return "エラーがあるため何も書いていません"
    if outcome.written:
        return "書きました"
    if outcome.dry_run:
        return "dry-run のため書いていません"
    return "足すものがないので、何も書いていません"


LEDGER_NOTE = "UnisonPilot の台帳として読みます"


def _ledger_lines(plan: ImportPlan) -> list[str]:
    """台帳のときの欄（中身があるときだけ）。取り込まない行・使わない列・読まなかった列・無い認証情報。"""
    lines: list[str] = []
    if plan.not_imported:
        lines.append(f"取り込まない行（{len(plan.not_imported)}）")
        lines.extend(f"  {item.row} 行目  {item.name}  {item.reason}" for item in plan.not_imported)
    if any(item.chosen is None for item in plan.unknown_platform):
        lines.append("機種が分からない行は、CLI では取り込みません。画面の「機器一覧を取り込む…」で機種を選べます")
    if plan.unused_columns:
        lines.append(f"使わない列（{len(plan.unused_columns)}）")
        lines.append(f"  {'・'.join(plan.unused_columns)}")
    if plan.secret_columns:
        lines.append(f"読まなかった列（パスワードなどの秘密が入る列。{len(plan.secret_columns)}）")
        lines.append(f"  {'・'.join(plan.secret_columns)}")
    if plan.missing_credentials:
        lines.append(f"CommandPilot に無い認証情報（{len(plan.missing_credentials)}。取り込みは止めません）")
        for item in plan.missing_credentials:
            lines.append(f"  {item.message}（使う機器: {'・'.join(item.devices)}）")
    if plan.ledger and not plan.credentials_checked:
        lines.append("認証情報の一覧を読めないため、登録されているかを確かめていません")
    return lines


def render_import(outcome: ImportOutcome) -> str:
    plan = outcome.plan
    lines: list[str] = []
    if plan.ledger:  # REQ-78：UnisonPilot の台帳のときだけ、台帳の欄が出る（TSV・Excel の出力は変わらない）
        lines.append(LEDGER_NOTE)
    if plan.new_folders:
        lines.append(f"作るフォルダ（{len(plan.new_folders)}）")
        lines.extend(f"  {model.folder_text(path)}" for path in plan.new_folders)
    if plan.add:
        lines.append(f"足す機器（{len(plan.add)}）")
        lines.extend(f"  {model.folder_text(d.folder)}  {d.name}  {d.kind}  {d.host}  {d.port}" for d in plan.add)
    if plan.skipped:
        lines.append(f"飛ばす機器（中身が同じ。{len(plan.skipped)}）")
        lines.extend(f"  {model.folder_text(s.folder)}  {s.name}" for s in plan.skipped)
    if plan.existing:
        lines.append(f"既にある（変えない。{len(plan.existing)}）")
        for item in plan.existing:
            if item.moved:
                lines.append(
                    f"  {item.name}  別のフォルダ。移動しない（今: {model.folder_text(item.folder)}"
                    f" / 表: {model.folder_text(item.requested_folder)}）"
                )
            else:
                lines.append(f"  {model.folder_text(item.folder)}  {item.name}")
            lines.append(f"    違う欄: {'・'.join(item.differing)}")
    lines.extend(_ledger_lines(plan))
    if plan.errors:
        lines.append(f"エラー（{len(plan.errors)}）")
        lines.extend(f"  {_issue_text(issue)}" for issue in plan.errors)
    lines.append(_status_text(outcome))
    return "\n".join(lines)


def render_import_json(outcome: ImportOutcome) -> str:
    plan = outcome.plan
    return _dump(
        {
            "dry_run": outcome.dry_run,
            "written": outcome.written,
            "exit_code": outcome.exit_code,
            "new_folders": [model.folder_text(path) for path in plan.new_folders],
            "add": [_device_json(d) for d in plan.add],
            "skipped": [{"folder": model.folder_text(s.folder), "name": s.name} for s in plan.skipped],
            "existing": [
                {
                    "name": e.name,
                    "folder": model.folder_text(e.folder),
                    "requested_folder": model.folder_text(e.requested_folder),
                    "moved": e.moved,
                    "differing": list(e.differing),
                }
                for e in plan.existing
            ],
            "errors": [{"row": i.row, "column": i.column, "message": i.message} for i in plan.errors],
            # REQ-78：台帳の項目（TSV・Excel のときも、空の値で出す）
            "ledger": plan.ledger,
            "not_imported": [
                {"row": n.row, "name": n.name, "reason_code": n.reason_code, "reason": n.reason} for n in plan.not_imported
            ],
            "unknown_platform": [
                {"row": u.row, "name": u.name, "platform": u.platform, "chosen": u.chosen} for u in plan.unknown_platform
            ],
            "unused_columns": list(plan.unused_columns),
            "ignored_secret_columns": list(plan.secret_columns),
            "missing_credentials": [
                {"name": m.name, "devices": list(m.devices), "message": m.message} for m in plan.missing_credentials
            ],
            "credentials_checked": plan.credentials_checked,
        }
    )


def render_template(written: Written) -> str:
    return f"ひな形を書きました（{written.kind}。今の機器 {written.devices} 台入り）: {written.path}"


def render_template_json(written: Written) -> str:
    return _dump({"written": True, "kind": written.kind, "path": str(written.path), "devices": written.devices})
