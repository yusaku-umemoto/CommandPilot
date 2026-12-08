"""関所と llm check が使う「送らなかった」「失敗」の理由の名前。

「送らなかった」（NOT_SENT_REASONS）は LLM に何も届いていない。「失敗」（FAILED_REASONS）は送ったが答えが使えない。
"""

from __future__ import annotations

OK = "ok"

# --- 送らなかった ---
PROFILES_MISSING = "profiles_missing"  # llm-profiles.json が無い
PROFILES_INVALID = "profiles_invalid"  # 読めない・形が違う
PROFILE_NOT_FOUND = "profile_not_found"  # プロファイルの ID が無い
MODEL_MISSING = "model_missing"  # CLI 以外でモデルが未設定
KEY_MISSING = "key_missing"  # 保管庫にキーが無い
KEY_VAULT_UNAVAILABLE = "key_vault_unavailable"  # 保管庫（keyring）が使えない
KEY_INVALID = "key_invalid"  # キーの形が送れない（改行・空白などがある）
SETTING_INVALID = "setting_invalid"  # 送り方の決まりに反している
CLIENT_UNAVAILABLE = "client_unavailable"  # openai や CLI が見つからない
NO_PERMISSION = "no_permission"  # 許可の出どころが無い
PROFILE_MISMATCH = "profile_mismatch"  # 許可したプロファイルと、使うプロファイルが違う
FOLDER_PERMISSION_UNAVAILABLE = "folder_permission_unavailable"  # フォルダの許可を確かめる口が差し込まれていない
FOLDER_NOT_ALLOWED = "folder_not_allowed"  # 機器のフォルダがこのプロファイルを許していない
PRICE_MISSING = "price_missing"  # 費用で縛るのに、モデルの単価が分からない
LIMIT_KIND_UNAVAILABLE = "limit_kind_unavailable"  # 選んだ縛り方が使えない（トークン数が返らない・手元の LLM で費用 など）
USAGE_SETTINGS_INVALID = "usage_settings_invalid"  # llm-usage.toml が読めない
USAGE_FILE_BROKEN = "usage_file_broken"  # data/llm-usage.json が壊れている・使えない
SETTLEMENT_PENDING = "settlement_pending"  # 送信中のまま精算されていない呼び出しがある（料金を数える形式は、精算が済むまで送らない）
LIMIT_REACHED = "limit_reached"  # 回数か月の上限額に来た
TOO_LONG = "too_long"  # 切っても長さの上限を超える
SECRET_REMAINS = "secret_remains"  # 伏せ字の後にも既知の秘密の語が残っている
BAD_REQUEST = "bad_request"  # 普通の文の依頼の形が違う（messages が空・役割や文が決まりに合わない）
ATTACHMENT_DESTINATION_CHANGED = "attachment_destination_changed"  # 資料の送り先が、確認の画面で見せたものと変わった（REQ-72）
ATTACHMENT_AUDIT_FAILED = "attachment_audit_failed"  # 資料を送ることの監査ログを書けなかった（REQ-72）
IMAGES_NOT_SUPPORTED = "images_not_supported"  # 画像を渡されたが、この形式（CLI・custom-http-json）は画像を送れない（REQ-72）
DEVICE_LIST_NOT_CONFIRMED = "device_list_not_confirmed"  # 一括登録の一覧が、確認の画面で見せた文と違う（か、一覧の区切りの形が決まりに合わない）（REQ-101）

# --- 送ったが失敗 ---
CONNECTION_ERROR = "connection_error"  # つながらない・時間切れ
API_ERROR = "api_error"  # API が状態コードのあるエラーを返した
BAD_RESPONSE = "bad_response"  # 答えの形が違う
EMPTY_ANSWER = "empty_answer"  # 答えが空（llm check）
SCHEMA_MISMATCH = "schema_mismatch"  # 型に合わない（1回直させても）
TRUNCATED = "truncated"  # 応答が長さの上限で切れた
CLI_LOGIN = "cli_login"  # 手元の CLI が、ログインが無い・切れたと言って終わった

NOT_SENT_REASONS = frozenset(
    {
        PROFILES_MISSING,
        PROFILES_INVALID,
        PROFILE_NOT_FOUND,
        MODEL_MISSING,
        KEY_MISSING,
        KEY_VAULT_UNAVAILABLE,
        KEY_INVALID,
        SETTING_INVALID,
        CLIENT_UNAVAILABLE,
        NO_PERMISSION,
        PROFILE_MISMATCH,
        FOLDER_PERMISSION_UNAVAILABLE,
        FOLDER_NOT_ALLOWED,
        PRICE_MISSING,
        LIMIT_KIND_UNAVAILABLE,
        USAGE_SETTINGS_INVALID,
        USAGE_FILE_BROKEN,
        SETTLEMENT_PENDING,
        LIMIT_REACHED,
        TOO_LONG,
        SECRET_REMAINS,
        BAD_REQUEST,
        IMAGES_NOT_SUPPORTED,
        ATTACHMENT_DESTINATION_CHANGED,
        ATTACHMENT_AUDIT_FAILED,
        DEVICE_LIST_NOT_CONFIRMED,
    }
)
FAILED_REASONS = frozenset({CONNECTION_ERROR, API_ERROR, BAD_RESPONSE, EMPTY_ANSWER, SCHEMA_MISMATCH, TRUNCATED, CLI_LOGIN})

# 上限の種類（LimitReached.limit）
LIMIT_PER_MINUTE = "per_minute"
LIMIT_PER_HOUR = "per_hour"
LIMIT_PER_DAY = "per_day"
LIMIT_PER_TASK = "per_task"
LIMIT_MONTHLY_YEN = "monthly_yen"
LIMIT_MONTHLY_TOKENS = "monthly_tokens"
LIMIT_MONTHLY_CALLS = "monthly_calls"
