"""CLI の出力を書き出す。表と JSON の形だけを持ち、確かめる処理は持たない。"""

from __future__ import annotations

import json
import unicodedata

from commandpilot import PRODUCT_NAME, __version__
from commandpilot.llm import check as llm_check
from commandpilot.llm.check import CheckResult
from commandpilot.llm.limits_view import ProfileLimitsView
from commandpilot.settings.selfcheck import CONFIG_FILE, DATA_DIR, SETTINGS_DIR, SelfcheckResult

_LABELS = {
    SETTINGS_DIR: "設定のフォルダ",
    DATA_DIR: "データのフォルダ",
    CONFIG_FILE: "設定ファイル（config.toml）",
}
_HEADER = ("項目", "結果", "場所／理由")


def _dump(obj: object) -> str:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


def _width(text: str) -> int:
    return sum(2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1 for ch in text)


def _pad(text: str, width: int) -> str:
    return text + " " * (width - _width(text))


def render_version() -> str:
    return f"{PRODUCT_NAME} {__version__}"


def render_version_json() -> str:
    return _dump({"product": PRODUCT_NAME, "version": __version__})


def render_selfcheck(result: SelfcheckResult) -> str:
    rows = [_HEADER] + [
        (_LABELS.get(check.item, check.item), "OK" if check.ok else "NG", check.detail)
        for check in result.checks
    ]
    widths = [max(_width(row[i]) for row in rows) for i in range(2)]
    return "\n".join(
        f"{_pad(row[0], widths[0])}  {_pad(row[1], widths[1])}  {row[2]}".rstrip() for row in rows
    )


_LLM_REASONS = {
    llm_check.OK: "つながりました",
    llm_check.PROFILES_MISSING: "llm-profiles.json がありません（プロファイルが無いので送りませんでした）",
    llm_check.PROFILES_INVALID: "llm-profiles.json を読めません",
    llm_check.PROFILE_NOT_FOUND: "指定したプロファイルがありません",
    llm_check.MODEL_MISSING: "モデルが設定されていません",
    llm_check.KEY_MISSING: "API キーが OS の資格情報保管にありません",
    llm_check.KEY_VAULT_UNAVAILABLE: "OS の資格情報保管が使えません",
    llm_check.KEY_INVALID: "API キーの形が送れません（改行・空白などが入っています）",
    llm_check.SETTING_INVALID: "送り方の決まりに反しています（接続先・送る名前・custom の定義などを確かめてください）",
    llm_check.CLIENT_UNAVAILABLE: llm_check.CLIENT_UNAVAILABLE_TEXT,
    llm_check.CONNECTION_ERROR: "つながりません（名前解決・接続・時間切れ）",
    llm_check.API_ERROR: "API がエラーを返しました",
    llm_check.BAD_RESPONSE: "答えの形が違います",
    llm_check.EMPTY_ANSWER: "答えが空でした",
    llm_check.CLI_LOGIN: "CLI のログインが無いか、切れています（ターミナルで claude auth login か codex login）",
    llm_check.LIMIT_REACHED: "呼び出し回数の上限に来ました（送りませんでした）",
    "limit_kind_unavailable": "選んだ縛り方が使えません（設定画面の AI タブで選び直してください。送りませんでした）",
    "price_missing": "費用で縛るのにモデルの単価が分かりません（送りませんでした）",
    llm_check.USAGE_SETTINGS_INVALID: "llm-usage.toml を読めません（上限の設定が読めないので送りませんでした）",
    llm_check.USAGE_FILE_BROKEN: "回数を数えるファイル（llm-usage.json）が壊れているか使えません（自動では作り直しません）",
}
_LIMIT_NAMES = {
    "per_minute": "1分あたりの回数（PC 全体）",
    "per_hour": "1時間あたりの回数（PC 全体）",
    "per_day": "1日あたりの回数（PC 全体）",
}


def _llm_reason(result: CheckResult) -> str:
    return _LLM_REASONS.get(result.reason, result.reason)


def _number(value: float | None) -> str:
    if value is None:
        return "?"
    return str(int(value)) if float(value).is_integer() else str(value)


def _limit_text(result: CheckResult) -> str | None:
    """上限に来たときの1行（どの上限か・上限の値・今の数）。"""
    if result.limit is None:
        return None
    name = _LIMIT_NAMES.get(result.limit, result.limit)
    return f"{name}：上限 {_number(result.limit_value)}・今 {_number(result.limit_current)}"


def llm_reason_text(reason: str) -> str:
    """理由の名前を、日本語の文にする（知らない名前はそのまま）。part run・part eval も使う。"""
    return _LLM_REASONS.get(reason, reason)


def llm_limit_text(limit: str, value: float | None, current: float | None) -> str:
    """上限に来たときの1行（どの上限か・上限の値・今の数）。"""
    extra = {
        "per_task": "1作業あたりの回数",
        "monthly_yen": "月の上限額（円）",
        "monthly_tokens": "月のトークンの上限（入力＋出力）",
        "monthly_calls": "月の呼び出しの回数の上限",
    }
    name = _LIMIT_NAMES.get(limit) or extra.get(limit, limit)
    return f"{name}：上限 {_number(value)}・今 {_number(current)}"


def render_llm_check(result: CheckResult) -> str:
    """llm check の結果の表。キー・接続先・応答の中身は出さない。"""
    rows: list[tuple[str, str]] = []
    if result.profile is not None:
        rows += [
            ("プロファイル", f"{result.profile.name}（{result.profile.id}）"),
            ("形式", result.profile.api_format),
            ("モデル", result.profile.model or "（未設定）"),
        ]
    rows += [
        ("送信", "した" if result.sent else "しなかった"),
        ("結果", "OK" if result.ok else "NG"),
        ("理由", _llm_reason(result)),
    ]
    limit_text = _limit_text(result)
    if limit_text is not None:
        rows.append(("上限", limit_text))
    if result.status_code is not None:
        rows.append(("状態コード", str(result.status_code)))
    if result.retry_after is not None:
        rows.append(("待つ秒", str(result.retry_after)))
    if result.limits is not None:
        rows += limits_rows(result.limits)
    width = max(_width(label) for label, _ in rows)
    return "\n".join(f"{_pad(label, width)}  {value}" for label, value in rows)


def limits_rows(view: ProfileLimitsView) -> list[tuple[str, str]]:
    """プロファイルの上限の表（llm check と config show が同じ内容を出す）。キー・接続先は入らない。"""
    data = view.to_json()
    tokens = data["tokens"]
    choices = data["choices"]
    available = "・".join(c["label"] for c in choices if c["available"])
    unavailable = "／".join(f"{c['label']}（{c['reason']}）" for c in choices if not c["available"])
    kind_text = data["limit_kind_label"] + ("" if data["limit_kind_written"] else "（既定）")
    value = data["limit_value"]
    if value is not None:
        kind_text += f"・月の上限 {_number(value)}"
    rows = [
        ("トークン数", f"{'返る' if tokens['reported'] else '返らない'}（{tokens['source_text']}）"),
        ("単価", data["price_text"].removeprefix("単価：")),
        ("選べる縛り方", available + (f"　選べない：{unavailable}" if unavailable else "")),
        ("今の縛り方", kind_text),
        ("読める量", data["context"]["text"].removeprefix("コンテキスト長：")),
        ("今月の使用量", data["usage"]["line"]),
    ]
    if data["problem"]:
        rows.append(("縛り方の問題", data["problem"]))
    return rows


def render_llm_check_json(result: CheckResult) -> str:
    """selfcheck と同じ形（product・version・ok）に、sent・reason・profile・status_code・retry_after を足した JSON。"""
    profile = result.profile
    data: dict[str, object] = {
        "product": PRODUCT_NAME,
        "version": __version__,
        "ok": result.ok,
        "sent": result.sent,
        "reason": result.reason,
        "profile": None
        if profile is None
        else {"id": profile.id, "name": profile.name, "api_format": profile.api_format, "model": profile.model},
        "status_code": result.status_code,
        "retry_after": result.retry_after,
    }
    if result.limit is not None:  # 上限に来たときだけ足す
        data["limit"] = {"name": result.limit, "value": result.limit_value, "current": result.limit_current}
    if result.limits is not None:  # 縛り方・単価・読める量など（REQ-62）
        data["profile_limits"] = result.limits.to_json()
    return _dump(data)


def llm_check_notice(result: CheckResult) -> str:
    """標準エラーに出す知らせ。失敗の知らせ（つながったときは無し）と、料金を数えない接続（custom）の知らせ。"""
    lines: list[str] = []
    if not result.ok:
        lead = "送りましたが失敗しました" if result.sent else "送りませんでした"
        lines.append(f"{lead}: {_llm_reason(result)}")
        limit_text = _limit_text(result)
        if limit_text is not None:
            lines.append(limit_text)
        if result.detail:
            lines.append(result.detail)
    lines.extend(result.notes)
    if result.cost_notice:
        lines.append(result.cost_notice)
    return "\n".join(lines)


def render_selfcheck_json(result: SelfcheckResult) -> str:
    return _dump(
        {
            "product": PRODUCT_NAME,
            "version": __version__,
            "ok": result.ok,
            "checks": [
                {"item": check.item, "ok": check.ok, "detail": check.detail} for check in result.checks
            ],
        }
    )
