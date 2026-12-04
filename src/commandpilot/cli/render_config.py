"""``config export`` / ``config import`` の出力を書き出す（REQ-32）。文と JSON の形だけを持ち、取り込みの計算は持たない。
（取り込みの中核は import しない。結果は config_cmd.py から受け取る）

出力に秘密（パスワード・合言葉）は入れない。ファイルの中から読んだ文字（名前・版など）は、制御文字を \\xNN にして出す。
"""

from __future__ import annotations

from typing import Any

from commandpilot.cli.render import _dump
from commandpilot.cli.render_audit import safe
from commandpilot.safety.protected.describe import names_text
from commandpilot.safety.storage.session import MODE_LABELS
from commandpilot.settings.transfer.bundle import KIND_LABELS

STEP_TEXT = {"login": "ログインのパスワード", "enable": "特権のパスワード"}


def _names(names: tuple[str, ...]) -> str:
    return names_text([safe(name) for name in names])


def _diff_line(label: str, diff: Any) -> str | None:
    if diff is None:
        return None
    parts: list[str] = []
    for title, names in (("足す", diff.added), ("変わる", diff.changed), ("消える", diff.removed)):
        if names:
            parts.append(f"{title} {len(names)}（{_names(names)}）")
    parts.append(f"同じ {diff.unchanged}")
    return f"  {label}：" + "　".join(parts)


def render_export(result: Any) -> str:
    kinds = "・".join(KIND_LABELS[kind] for kind in result.contents)
    state = "暗号化あり" if result.encrypted else "暗号化なし（中身がそのまま読めます）"
    return f"書き出しました：{safe(str(result.path))}\n  入れたもの：{kinds}\n  {state}"


def render_export_json(result: Any) -> str:
    return _dump({"file": str(result.path), "contents": list(result.contents), "encrypted": result.encrypted,
                  "missing_secrets": result.missing_secrets, "size": result.size})


def render_preview(preview: Any) -> str:
    """取り込む前に見せる、何が足される・変わる・消えるか（機器・フォルダ・資格情報・登録コマンド・ホスト鍵・パスワードの件数）。"""
    state = "暗号化あり" if preview.encrypted else "暗号化なし"
    lines = [f"ファイル：{safe(preview.file_name)}（{state}。{safe(preview.created)} に書き出し。版 {safe(preview.app_version[:40])}）",
             "入っているもの：" + "・".join(KIND_LABELS[kind] for kind in preview.contents)]
    for label, diff in (("機器", preview.devices), ("フォルダ", preview.folders), ("資格情報", preview.credentials),
                        ("登録コマンド（全体）", preview.commands)):
        line = _diff_line(label, diff)
        if line:
            lines.append(line)
    for folder, diff in preview.folder_commands:
        line = _diff_line(f"登録コマンド（フォルダ {safe(folder)}）", diff)
        if line:
            lines.append(line)
    if preview.host_keys_added or preview.host_keys_different or preview.host_keys_same or "host_keys" in preview.contents:
        lines.append(f"  ホスト鍵の記録：足す {len(preview.host_keys_added)}　手元の鍵と違うので手元のまま残す "
                     f"{len(preview.host_keys_different)}　同じ {preview.host_keys_same}（手元にだけある記録は消しません）")
    if preview.password_count is not None:
        lines.append(f"  パスワード：{preview.password_count} 件（値は出しません）")
    return "\n".join(lines)


def render_confirm(preview: Any) -> str:
    """人が確かめる中身：保護された設定（フォルダの許可・必ず承認・ホスト鍵の自動許可・機器のフォルダ・聞く形）の前後と警告、足すホスト鍵（画面の確認の窓と同じ中身）。"""
    lines = _confirm_lines(preview.confirm)
    if preview.host_keys_added:
        lines.append("")
        lines.append("足すホスト鍵の記録（ホスト:ポート と 指紋。確かめたときだけ足します）：")
        for key in preview.host_keys_added:
            lines.append(f"  {safe(key.target)}  {safe(key.fingerprint)}")
    if preview.host_keys_different:
        lines.append("")
        lines.append(f"手元の鍵と違う記録 {len(preview.host_keys_different)} 件は、置き換えず手元のまま残します"
                     "（次に接続したとき、機器の名前を打って受け入れ直してください）：")
        for key in preview.host_keys_different:
            lines.append(f"  {safe(key.target)}  手元 {safe(key.local_fingerprint)} / ファイル {safe(key.fingerprint)}")
    return "\n".join(lines)


def render_confirm_view(confirm: dict[str, Any]) -> str:
    """保護された設定の変更・機器一覧の直しの確認の中身（画面の確認の窓と同じ組み立て。REQ-34 の CLI の確認が使う）。"""
    return "\n".join(_confirm_lines(confirm))


def _confirm_lines(confirm: dict[str, Any]) -> list[str]:
    lines: list[str] = []
    items = confirm.get("items", [])
    if items:
        lines.append("変わる安全の設定（前 → 後）：")
        for item in items:
            lines.append(f"  {safe(str(item['label']))}：{safe(str(item['before_text']))} → {safe(str(item['after_text']))}")
    for lowering in confirm.get("lowerings", []):
        lines.append("")
        lines.append(f"■ {safe(str(lowering['title']))}")
        if lowering.get("warning"):
            lines.append(f"  {safe(str(lowering['warning']))}")
        for note in lowering.get("notes", []):
            lines.append(f"  {safe(str(note))}")
        if lowering.get("examples"):
            lines.append("  例：" + " / ".join(safe(str(example)) for example in lowering["examples"]))
        if lowering.get("devices"):
            lines.append(f"  影響する機器：{safe(str(lowering['devices']))}")
        if lowering.get("folders"):
            lines.append(f"  影響するフォルダ：{safe(str(lowering['folders']))}")
    moves = confirm.get("moves", [])
    if moves:
        lines.append("")
        lines.append("移る機器（今効いている値 → 移した後に効く値）：")
        if confirm.get("move_note"):
            lines.append(f"  {safe(str(confirm['move_note']))}")
        for move in moves:
            lines.append(f"  {safe(str(move['device']))}：{safe(str(move['from']))} → {safe(str(move['to']))}")
            for row in move["rows"]:
                if row["changed"]:
                    mark = "（安全が下がります）" if row["lowered"] else ""
                    lines.append(f"    {safe(str(row['label']))}：{safe(str(row['before_text']))} → {safe(str(row['after_text']))}{mark}")
    folder_moves = confirm.get("folder_moves", [])
    if folder_moves:  # REQ-34：フォルダを移す（中の機器・下のフォルダ・登録コマンドごと移る）
        lines.append("")
        lines.append("移すフォルダ：")
        if confirm.get("move_note") and not moves:
            lines.append(f"  {safe(str(confirm['move_note']))}")
        for move in folder_moves:
            lines.append(f"  {safe(str(move['from']))} → {safe(str(move['to']))}（中の機器 {move['device_count']} 台）")
    prompts = confirm.get("prompts", [])
    if prompts:
        lines.append("")
        lines.append("自動ログインの聞く形：")
        if confirm.get("prompt_warning"):
            lines.append(f"  {safe(str(confirm['prompt_warning']))}")
        for prompt in prompts:
            added = [*prompt["username"]["added"], *prompt["password"]["added"]]
            lines.append(f"  {safe(str(prompt['device']))}：" + "、".join(safe(str(p)) for p in added))
            # フォルダの聞く形（REQ-34）：前と後は「そのフォルダで効く形」。出所（このフォルダの形・上のフォルダから引き継ぐ形）と、効く形が変わる機器も出す
            before_source, after_source = prompt.get("before_source", ""), prompt.get("after_source", "")
            for title, part in (("ユーザー名", prompt["username"]), ("パスワード", prompt["password"])):  # 前と後も出す（消す・減らすときのため）
                if part["before"] != part["after"]:
                    before_text = (safe(' | '.join(map(str, part['before']))) or '（なし）') + (f"（{safe(before_source)}）" if before_source else "")
                    after_text = (safe(' | '.join(map(str, part['after']))) or '（なし）') + (f"（{safe(after_source)}）" if after_source else "")
                    lines.append(f"    {title}の形：{before_text} → {after_text}")
            if prompt.get("devices"):
                lines.append(f"    効く形が変わる機器：{safe(str(prompt['devices']))}")
    return lines


def render_outcome(outcome: Any) -> str:
    lines = [f"取り込みました。控え：{safe(str(outcome.backup))}（元に戻すときは、この控えを取り込んでください）"
             if outcome.backup is not None else "取り込みました（このモードでは、控えを手元に残しません）"]
    if outcome.host_keys_added:
        lines.append(f"ホスト鍵の記録を {outcome.host_keys_added} 件足しました")
    if outcome.host_keys_different:
        lines.append(f"鍵が違う記録が {len(outcome.host_keys_different)} 件あります（次に接続したときに受け入れ直してください）：")
        for key in outcome.host_keys_different:
            lines.append(f"  {safe(key.target)}")
    if outcome.missing_passwords:
        lines.append("パスワードの無い資格情報があります（資格情報の画面か、credentials set-password で入れてください）：")
        for item in outcome.missing_passwords:
            lines.append(f"  {safe(item.name)}（{'・'.join(STEP_TEXT[m] for m in item.missing)}）")
    if outcome.passwords_unchecked:
        lines.append("OS の資格情報の保管庫が使えず、パスワードがあるかを確かめられませんでした")
    return "\n".join(lines)


def render_import_json(preview: Any, outcome: Any) -> str:
    data: dict[str, Any] = {"preview": preview.as_dict(), "imported": outcome is not None}
    if outcome is not None:
        data["outcome"] = outcome.as_dict()
    return _dump(data)


# ---- 覚え方のモード（REQ-33） ----


def render_storage(storage: Any) -> str:
    """今のモードと前回のファイルの場所（読むだけ）。"""
    lines = [f"保存モード：{storage.mode}（{MODE_LABELS.get(storage.mode, storage.mode)}）"]
    if storage.mode == "file":
        lines.append(f"前回のファイル：{safe(storage.last_file) if storage.last_file else '（まだありません）'}")
    return "\n".join(lines)


def render_storage_json(storage: Any) -> str:
    return _dump({"mode": storage.mode, "last_file": storage.last_file})


def render_switch_plan(plan: Any) -> str:
    """切り替えの計画（端末に出す。画面の切り替えの窓と同じ中身）。"""
    lines = [f"保存モードを変えます：{MODE_LABELS[plan.before]} → {MODE_LABELS[plan.after]}"]
    if plan.confirm:
        lines.append(plan.confirm)
    if plan.inventory is not None:
        lines.append("今、手元にあるもの：")
        lines.extend(f"  {line}" for line in plan.inventory.lines())
        lines.append("先に config export で書き出すことを勧めます。" + plan.advice)
    return "\n".join(lines)


def render_switch(result: Any) -> str:
    lines = [f"保存モードを変えました：{MODE_LABELS[result.before]} → {MODE_LABELS[result.after]}"]
    if result.file:
        lines.append(f"ファイル：{safe(result.file)}")
    if result.removed:
        lines.append("手元の設定を消しました" if not result.remaining else "手元の設定を消しました（消せなかったものがあります）")
    return "\n".join(lines)


def render_switch_json(result: Any) -> str:
    return _dump(result.as_dict())
