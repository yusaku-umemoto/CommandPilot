"""資料の読み取りの誤りの符号・警告の符号を、製品の日本語の文言にする（REQ-72 §1）。

共通部品 ``pilot_attachments`` は文言を持たない（符号と数だけ）。画面に出す文は、ここで符号から作る。
読み取りを断った理由（``AttachmentError.code``）と、切り詰めなどの印（``Document.warnings``）の全部に文言がある
（足りない符号があれば試験が落ちる）。パスや資料の中身は文に入れない（名前と数だけ）。
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Final

from pilot_attachments.errors import ERROR_CODES, WARNING_CODES

# 製品の側で足す、読む前の断り（共通部品の符号とは別）
CODE_DUPLICATE: Final = "duplicate"  # 同じ中身の資料がすでにある
CODE_TOO_MANY_TOTAL: Final = "total_too_large"  # 添えた資料の大きさの合計が上限を超える
CODE_NOT_FOUND: Final = "attachment_not_found"  # 外す・範囲を直す資料の番号が無い
CODE_READ_FAILED: Final = "read_failed"  # ファイルを読めなかった（開けない・途中で消えた）
CODE_BAD_RANGE: Final = "bad_range"  # 範囲の書き方が違う

ERROR_TEXTS: Final[Mapping[str, str]] = {
    "invalid_name": "ファイルの名前が使えません（空・長すぎる・制御文字・パスの区切りを含む）",
    "unsupported_type": "この形式の資料は読めません（読めるのは PDF・Word・Excel・PowerPoint・Visio・CSV・TSV・テキスト・JSON・YAML・XML・画像です）",
    "empty_file": "空のファイルです",
    "file_too_large": "ファイルが大きすぎるので読みません（1ファイル 20 MiB まで）",
    "too_many_files": "一度に添えられる資料の数を超えました（10 個まで）",
    "invalid_options": "読み方の指定が正しくありません",
    "type_mismatch": "中身がファイルの形式（拡張子）と合っていません",
    "broken_file": "壊れていて読めないファイルです",
    "encrypted": "パスワード付き・暗号化されたファイルは読めません",
    "macro": "マクロ付きのファイルは読みません",
    "zip_too_many_entries": "ファイルの中の項目が多すぎるので読みません",
    "zip_too_large": "展開すると大きすぎるファイルなので読みません",
    "zip_bad_path": "ファイルの中に危険な名前の項目があるので読みません",
    "xml_forbidden": "XML に使えない記述（DOCTYPE・ENTITY）があるので読みません",
    "too_deep": "入れ子が深すぎて読めません",
    "too_many_pages": "PDF のページ数が多すぎるので読みません",
    "decode_failed": "文字コードを判定できません（UTF-8・UTF-16・Shift_JIS 系のどれでもありません）",
    "image_too_large": "画像が大きすぎる（または収められない）ので読みません",
    "dependency_missing": "資料を読むためのライブラリ（pypdfium2 か Pillow）が入っていません",
    "timeout": "読むのに時間がかかりすぎたので止めました",
    "memory_limit": "読むのに使うメモリが上限を超えたので止めました",
    "worker_failed": "読み取りの途中で想定外の失敗がありました",
    CODE_DUPLICATE: "同じ中身の資料がすでに添えられています",
    CODE_TOO_MANY_TOTAL: "添えた資料の大きさの合計が上限を超えます（合計 64 MiB まで）",
    CODE_NOT_FOUND: "その資料は添えられていません",
    CODE_READ_FAILED: "ファイルを読めませんでした",
    CODE_BAD_RANGE: "範囲の書き方が正しくありません",
}

WARNING_TEXTS: Final[Mapping[str, str]] = {
    "chars_truncated": "文字数の上限で、後ろを切り詰めました",
    "sections_truncated": "区切りの数の上限で、後ろを捨てました",
    "pdf_pages_truncated": "文字を読む PDF のページを、上限で切り詰めました",
    "images_truncated": "画像の枚数の上限で、後ろを捨てました",
    "image_downscaled": "画像を縮めました",
    "depth_truncated": "入れ子が深い所を、印に置き換えました",
    "elements_truncated": "XML の要素の数の上限で、後ろを捨てました",
    "control_chars_removed": "制御文字などを取り除きました",
    "hidden_sheet": "隠しシートを読みました",
    "hidden_rows": "隠し行を読みました",
    "formula_without_value": "保存された値の無い数式があります（値は空です）",
    "external_links_ignored": "外を指すリンクは辿りませんでした",
    "page_out_of_range": "指定したページが範囲外でした",
    "image_page_failed": "指定したページを画像にできませんでした",
    "sheet_not_found": "指定したシートが見つかりませんでした",
}

assert set(ERROR_CODES) <= set(ERROR_TEXTS), "文言の無い誤りの符号があります"
assert set(WARNING_CODES) <= set(WARNING_TEXTS), "文言の無い警告の符号があります"


# --- 案件資料の検索（REQ-74）：pilot_call/rag.py の誤りの符号・壊れた箇所の理由の符号の文言 ---

RAG_TEXTS: Final[Mapping[str, str]] = {
    "not_found": "PartsPilot の CLI が見つかりません。設定の「音声入力」タブの「PartsPilot の CLI のパス」で指定してください（音声入力と同じ設定です）",
    "no_rag": "PartsPilot に案件資料の検索（PartsPilot-rag）が入っていません",
    "timeout": "PartsPilot が時間内に終わらなかったので止めました",
    "too_large": "PartsPilot の結果が大きすぎるので使いません。検索語や案件を絞ってください",
    "bad_output": "PartsPilot の結果を読み取れませんでした（形が正しくありません）",
    "index_not_found": "この案件はまだ索引がありません。「この案件の索引を更新」を押してください",
    "input_not_found": "その案件が PartsPilot の資料のフォルダに見つかりません。案件の一覧を読み直してください",
    "config_invalid": "PartsPilot が依頼を受け付けませんでした（設定または依頼の形）",
    "internal_error": "PartsPilot の中で想定外の失敗がありました",
    "spawn_failed": "PartsPilot の CLI を起動できませんでした。設定の「音声入力」タブの「PartsPilot の CLI のパス」を見直してください",
    "cancelled": "取り消しました",
    "bad_input": "案件の名前または検索語が使えません（検索語は 1〜5 行・合計 500 文字まで）",
    "unknown_case": "その案件は一覧にありません。案件の一覧を読み直してください",
    "case_not_allowed": "その案件は、結んだ案件に入っていないため、PartsPilot が断りました",
    "case_id_duplicate": "同じ識別子の案件が複数あります（PartsPilot でフォルダーを写した案件です）。PartsPilot の側で直してください",
    "busy": "ほかの案件資料の操作が動いています。終わってからもう一度してください",
}
STALE_NOTICE: Final = "索引が古い可能性があります。「この案件の索引を更新」で新しくなります"
INDEX_REVIEW_NOTICE: Final = "索引を更新しましたが、読めない資料がありました（PartsPilot の側で確認してください）"
SKIPPED_CASES_TEMPLATE: Final = "名前が使えない案件 {count} 件は、一覧から除きました"

PROJECT_PROBLEM_TEXTS: Final[Mapping[str, str]] = {
    "broken_table": "表の形が壊れているので、この箇所は送れません",
    "secret_unverified": "秘密として印が付いたセルを特定できないので、この箇所は送れません",
    "hit_too_large": "この箇所は長すぎる（200,000 文字を超える）ので、選べません",
    "hit_empty": "この箇所は内容が空です",
    "too_many": "1つの依頼で使える箇所は 20 個までです",
    "unknown_hit": "その箇所は、最後の検索の候補にありません。もう一度検索してください",
    "duplicate_hit": "その箇所はすでに選んであります",
}

CARRY_DESTINATION_CHANGED: Final = "送り先（プロファイル・モデル）が前の依頼と違うので、前の資料は使いません"
CARRY_DEVICE_CHANGED: Final = "接続先の機器が変わったので、前の資料は使いません"


def rag_text(code: str) -> str:
    """案件資料の検索の誤りの符号から、画面・CLI に出す文を作る。知らない符号は汎用の文（中身は入れない）。"""
    return RAG_TEXTS.get(code, "案件資料の検索で失敗しました")


def project_problem_text(code: str) -> str:
    return PROJECT_PROBLEM_TEXTS.get(code, "この箇所は使えません")


def error_text(code: str, params: Mapping[str, object] | None = None) -> str:
    """誤りの符号から文を出す。知らない符号は、符号だけを添えた汎用の文（値や中身は入れない）。"""
    base = ERROR_TEXTS.get(code, "資料を読めませんでした")
    if code == "too_many_files" and params and isinstance(params.get("limit"), int):
        return f"一度に添えられる資料の数を超えました（{params['limit']} 個まで）"
    if code == "invalid_options" and params and isinstance(params.get("field"), str):
        return f"{base}（{params['field']}）"
    return base


def warning_text(code: str) -> str:
    return WARNING_TEXTS.get(code, "読み取りで注意があります")
