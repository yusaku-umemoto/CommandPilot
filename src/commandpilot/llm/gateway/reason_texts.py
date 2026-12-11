"""関所の理由の名前（``reasons.py``）を、画面・報告に出す日本語の文にする（REQ-93 の8）。

記録（JSON）に書く理由の名前は変えない。文にするのは、人が読む所だけ。理由の名前を足したら、ここにも足す
（足し忘れは tests/test_reason_texts_req93.py が見つける）。
"""

from __future__ import annotations

from typing import Final

from commandpilot.llm.gateway import reasons

# 「client_unavailable」（接続の部品を作れない。多くは CLI が見つからない）の、人の言葉と直し方
CLIENT_UNAVAILABLE_TEXT: Final = (
    "LLM に接続するパーツ（openai または CLI の Claude Code・Codex）を使えません。"
    "CLI の場合は、設定の AI タブの『CLI のパス』に場所を入れ、［確認］を押してください"
)
CLI_LOGIN_TEXT: Final = "CLI（Claude Code・Codex）のログインが無いか、切れています。ターミナルでログインし直してください"
NUMBER_NOT_IN_LIST: Final = "number_not_in_list"  # 部品の止まり方（parts/runtime.py の STOP_BAD_NUMBER）

REASON_TEXTS: Final[dict[str, str]] = {
    # 送らなかった
    reasons.PROFILES_MISSING: "LLM プロファイルがまだありません。設定の AI タブで追加してください",
    reasons.PROFILES_INVALID: "LLM プロファイルのファイルを読み込めません",
    reasons.PROFILE_NOT_FOUND: "使う LLM プロファイルが見つかりません。設定の AI タブで確認してください",
    reasons.MODEL_MISSING: "LLM プロファイルにモデルが設定されていません。設定の AI タブで入力してください",
    reasons.KEY_MISSING: "API キーが保存されていません。設定の AI タブで保存してください",
    reasons.KEY_VAULT_UNAVAILABLE: "OS の認証情報ストアを利用できないため、API キーを読み込めません",
    reasons.KEY_INVALID: "API キーの形式が不正です（改行・空白など）。設定の AI タブで入力し直してください",
    reasons.SETTING_INVALID: "LLM プロファイルの設定が送信ポリシーに違反しています（エンドポイント・パラメーター名などを確認してください）",
    reasons.CLIENT_UNAVAILABLE: CLIENT_UNAVAILABLE_TEXT,
    reasons.NO_PERMISSION: "この機器のデータを LLM に送信する許可がありません。フォルダの設定を確認してください",
    reasons.PROFILE_MISMATCH: "許可されている LLM プロファイルと、使おうとした LLM プロファイルが違います",
    reasons.FOLDER_PERMISSION_UNAVAILABLE: "フォルダの LLM 送信の許可を確認できませんでした",
    reasons.FOLDER_NOT_ALLOWED: "この機器のフォルダでは、この LLM プロファイルへの送信を許可していません。フォルダの設定を確認してください",
    reasons.PRICE_MISSING: "モデルの単価が分からないため、費用の上限を確認できません。設定の AI タブで単価か上限の種類を設定してください",
    reasons.LIMIT_KIND_UNAVAILABLE: "選んだ上限の種類は使用できません。設定の AI タブで選び直してください",
    reasons.USAGE_SETTINGS_INVALID: "LLM の使用量の上限の設定（llm-usage.toml）を読み込めません",
    reasons.USAGE_FILE_BROKEN: "LLM の使用量を記録するファイル（llm-usage.json）が破損しているか、読み書きできません",
    reasons.SETTLEMENT_PENDING: "使用量が確定していない前回の呼び出しがあります。ターミナルの commandpilot-cli llm usage list で確認し、確定してから、もう一度実行してください",
    reasons.LIMIT_REACHED: "LLM の使用量の上限に達しました",
    reasons.TOO_LONG: "LLM に送信する内容が長すぎます（入力の上限を超えました）",
    reasons.SECRET_REMAINS: "LLM に送信する内容に、マスクできない機密情報が残っているため送信しませんでした",
    reasons.BAD_REQUEST: "LLM への送信内容の形式が不正です",
    reasons.ATTACHMENT_DESTINATION_CHANGED: "添付資料の送信先が、確認した内容から変わったため送信しませんでした。もう一度確認してください",
    reasons.ATTACHMENT_AUDIT_FAILED: "監査ログに書き込めないため、添付資料を送信しませんでした",
    reasons.IMAGES_NOT_SUPPORTED: "この LLM プロファイルの形式では、画像を送信できません",
    reasons.DEVICE_LIST_NOT_CONFIRMED: "確認した一覧と送る一覧が違うため、送りませんでした",
    # 送ったが失敗
    reasons.CONNECTION_ERROR: "LLM に接続できませんでした（ネットワーク・タイムアウト）",
    reasons.API_ERROR: "LLM の API がエラーを返しました",
    reasons.BAD_RESPONSE: "LLM のレスポンスの形式が不正です（CLI がエラーで終了した場合も含みます）",
    reasons.EMPTY_ANSWER: "LLM のレスポンスが空でした",
    reasons.SCHEMA_MISMATCH: "LLM の回答が決められた形式に合いませんでした。もう一度実行するか、別のモデルを試してください",
    reasons.TRUNCATED: "LLM の回答が長さの上限に達し、途中で切れました",
    reasons.CLI_LOGIN: CLI_LOGIN_TEXT,
    # 部品の止まり方
    NUMBER_NOT_IN_LIST: "LLM の回答が、一覧に無い番号を指していました",
}


def reason_sentence(reason: str) -> str:
    """理由の名前なら、人が読む文にする。それ以外の文はそのまま返す。"""
    return REASON_TEXTS.get(reason, reason)


__all__ = ["CLIENT_UNAVAILABLE_TEXT", "CLI_LOGIN_TEXT", "REASON_TEXTS", "reason_sentence"]
