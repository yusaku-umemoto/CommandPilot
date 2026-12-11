"""監査ログの kind の表（CommandPilot が書いた。写し元は jsonschema とスキーマのファイルで検査していた）。

kind ごとに「書ける入口」「必須の欄」「省ける欄」を、この1か所に置く。表に無い欄・秘密の欄名・決めた入口以外は断る。
欄が足りなければ、その依頼がこの表を直す（REQ-25：device_placed と、host_key_replaced・host_key_auto_accepted の省ける欄 stage・in_device_list）。

入口（誰が書く口か）：
- ``gui``：画面（人の操作）
- ``cli``：commandpilot-cli
- ``pilot_call``：シリーズの他のソフトからの呼び出し

ホスト鍵の受け入れ・受け入れ直しと、保護された設定の変更は、人が確かめる操作なので、画面と、人が TTY で確かめたあとの CLI だけ
（ADR-0005 決定4・ADR-0027 決定6・ADR-0006 決定4 の注記「画面と CLI に差を作らない」。REQ-17・REQ-32・REQ-34）。
TTY でない CLI・AI の流れ・シリーズの他のソフト（pilot_call）は、この種類を書けない（呼ぶ口が TTY の確かめを要求する）。
- REQ-32：設定の取り込みの protected_setting_changed と host_key_accepted（取り込みで足した記録。source が import）
- REQ-34：host_key_replaced・folder_moved も CLI から書ける。host_key_removed（記録を消した。画面には無く CLI だけ）を足した
自動で許可は、接続を開く入口（画面・CLI）。pilot_call は機器に接続しないので書けない。
手で書き換えられたことを起動時に見つけた記録は、人の確認の記録ではないので、どの入口からでも書ける。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from commandpilot.safety.audit.errors import AuditError

GUI = "gui"
CLI = "cli"
PILOT_CALL = "pilot_call"
ENTRANCES = (GUI, CLI, PILOT_CALL)

# 欄の型
TEXT = "text"  # 空でない文字
TEXT_OR_NULL = "text_or_null"  # 文字か無し（null）
VALUE = "value"  # 文字・真偽・整数・無し・文字の並び（保護された設定の値）
BOOL_OR_NULL = "bool_or_null"  # 真偽か無し（null）
COUNTS = "counts"  # 件数の表：種類 → 名前 → 0以上の整数（REQ-61。ファイルの名前は入れない）
ENTRIES = "entries"  # 行の並び：辞書（名前 → 文字・整数・真偽・無し）の並び（REQ-72。資料の名前・SHA-256・件数、送り先の部品・プロファイル・モデル）

_HOST_KEY = {"target": TEXT, "key_type": TEXT, "fingerprint": TEXT}
_HOST_KEY_REPLACED = {**_HOST_KEY, "old_key_type": TEXT, "old_fingerprint": TEXT}
# REQ-25：踏み台のとき、どの段の鍵か（"2/3段目（jump1・192.0.2.10:22）" の形の文）。省ける
_STAGE = {"stage": TEXT_OR_NULL}


@dataclass(frozen=True)
class KindSpec:
    entrances: frozenset[str]
    required: Mapping[str, str]
    optional: Mapping[str, str]
    # REQ-97：省ける欄のうち、書かないときは欄そのものを作らないもの（ふつうの省ける欄は、行の形をそろえるため null で持つ）。
    # 今ある行の1文字も変えないため、あとから足した省ける欄に使う
    absent_ok: frozenset[str] = frozenset()


# REQ-97（決定者 2026-12-05 の事前の質問の回答）：AI から頼まれた登録・その戻しで書く記録の印（値は ``REQUESTED_BY_AI``）。ほかの入口の記録には欄を作らない
REQUESTED_BY: str = "requested_by"
REQUESTED_BY_AI: str = "ai"


KINDS: Mapping[str, KindSpec] = {
    # REQ-32：設定の取り込みで足した記録は、入口が CLI のこともある（TTY で確かめたとき）。source は取り込みのとき import
    "host_key_accepted": KindSpec(frozenset({GUI, CLI}), _HOST_KEY, {"device": TEXT_OR_NULL, "source": TEXT_OR_NULL}),
    # REQ-34：CLI の hostkeys replace（人が TTY で機器の名前を打ったあと）も書く
    "host_key_replaced": KindSpec(frozenset({GUI, CLI}), _HOST_KEY_REPLACED, {"device": TEXT_OR_NULL, **_STAGE}),
    # in_device_list：機器一覧にある接続か（その場で打つ接続は false。全体の設定で自動許可したことが分かるように）
    "host_key_auto_accepted": KindSpec(
        frozenset({GUI, CLI}), _HOST_KEY_REPLACED, {"device": TEXT_OR_NULL, **_STAGE, "in_device_list": BOOL_OR_NULL}),
    # REQ-32：設定の取り込みで保護された設定が変わるときは、CLI でも、人が TTY で確かめたあとに書く（画面と CLI に差を作らない。ADR-0006 決定4 の注記）
    "protected_setting_changed": KindSpec(
        frozenset({GUI, CLI}), {"place": TEXT, "setting": TEXT, "before": VALUE, "after": VALUE}, {REQUESTED_BY: TEXT_OR_NULL},
        absent_ok=frozenset({REQUESTED_BY})),
    # REQ-84：コマンドの分類の上書き（user-rules/overrides.json。場所は rules:<OS>、名前は overrides）を変えた記録。前と後は、上書きを1件ずつ決まった形の
    # JSON 文字列にした並び（protected_setting_changed と同じ前後の値。最後に保存した値として読む）。os は機種、changes は変更の行ごとの（action＝add・change・remove、
    # ファイル・区分・項目の文・元の分類・新しい分類・ident・weakening＝軽くなる向きか）。ファイルより先に書き、書けなければファイルは書かない。画面と、人が TTY で確かめた CLI だけ
    "rule_override_changed": KindSpec(
        frozenset({GUI, CLI}), {"place": TEXT, "setting": TEXT, "before": VALUE, "after": VALUE, "os": TEXT, "changes": ENTRIES}, {}),
    "protected_setting_manual_edit_found": KindSpec(
        frozenset({GUI, CLI, PILOT_CALL}), {"place": TEXT, "setting": TEXT, "saved": VALUE, "found": VALUE}, {}),
    # REQ-25：機器をどのフォルダに置いたかの記録（機器のフォルダは保護された設定。取り込み = cli、画面 = gui）。source は import か screen
    "device_placed": KindSpec(frozenset({GUI, CLI}), {"device": TEXT, "folder": TEXT, "source": TEXT}, {REQUESTED_BY: TEXT_OR_NULL},
                              absent_ok=frozenset({REQUESTED_BY})),
    # REQ-30：フォルダを別のフォルダの中（か最上位）へ移した記録（前のパスと後のパス。「東京/本社」の形）。人が確認（画面の窓か、CLI の TTY）で確かめる操作。
    # 中の機器の置き場所の変更は、機器ごとに protected_setting_changed が別に残る。効く値の計算には使わない
    # REQ-98：AI から頼まれたフォルダの移動・その戻しだけ、省ける欄 requested_by（値 ai）を足す（無いときは欄を作らない。古い記録・画面・CLI の記録は1文字も変わらない）
    "folder_moved": KindSpec(frozenset({GUI, CLI}), {"old_path": TEXT, "new_path": TEXT}, {REQUESTED_BY: TEXT_OR_NULL}, absent_ok=frozenset({REQUESTED_BY})),
    # REQ-32：設定の書き出し・取り込み。ファイルは名前だけ（場所は入れない）。contents は入れた種類（devices・credentials・passwords・host_keys・commands）。
    # 中身・合言葉は残さない。画面と CLI から書ける
    "config_exported": KindSpec(frozenset({GUI, CLI}), {"file": TEXT, "contents": VALUE, "encrypted": BOOL_OR_NULL}, {}),
    "config_imported": KindSpec(frozenset({GUI, CLI}), {"file": TEXT, "contents": VALUE, "encrypted": BOOL_OR_NULL},
                                {"backup": TEXT_OR_NULL}),
    # 機器一覧（TSV・CSV・Excel・台帳）の取り込み：足した機器の数・作ったフォルダの数・変えた既存の機器の数（今は常に 0。取り込みは既存の機器を変えない）・
    # 中身が同じで飛ばした数。機器の名前は device_placed が1台ずつ残す。ファイルの中身・パスワードは残さない。入口（gui・cli）は actor に入る
    "devices_imported": KindSpec(frozenset({GUI, CLI}), {"added": VALUE, "changed": VALUE, "folders_added": VALUE, "skipped": VALUE}, {}),
    # REQ-33：設定の覚え方（①persistent・②file・③memory）。モードを変えたこと（手元を消したか・②のファイルの名前）、②で前回のファイルを読んだこと、
    # ②でファイルへ書き戻した（書き出した）こと。ファイルは名前だけ（場所は入れない）。中身・合言葉は残さない。画面と CLI から書ける
    "storage_mode_changed": KindSpec(frozenset({GUI, CLI}), {"before": TEXT, "after": TEXT, "local_removed": BOOL_OR_NULL},
                                     {"file": TEXT_OR_NULL}),
    "storage_file_loaded": KindSpec(frozenset({GUI, CLI}), {"file": TEXT, "contents": VALUE, "encrypted": BOOL_OR_NULL}, {}),
    # reason：切り替え・変更・作り直し・閉じるとき（なぜ書いたか）
    "storage_file_written": KindSpec(frozenset({GUI, CLI}), {"file": TEXT, "contents": VALUE, "encrypted": BOOL_OR_NULL},
                                     {"reason": TEXT_OR_NULL}),
    # REQ-34：ホスト鍵の記録を消した（commandpilot-cli hostkeys remove。人が TTY で機器の名前を打ったあと）。消すと「鍵が変わった」警告が働かなくなり、
    # 次の接続は初めての鍵になる。画面にこの操作は無いので CLI だけ。欄は消した記録の場所（ホスト:ポート）・鍵の種類・指紋。機器名は省ける
    "host_key_removed": KindSpec(frozenset({CLI}), _HOST_KEY, {"device": TEXT_OR_NULL}),
    # REQ-42：AI の1手の承認の答え（OK か断ったか）。**コマンドの文は入れない**（監査ログは消せない鎖なので、秘密が混ざると残り続ける。決定者の回答 2026-11-17）。
    # 入れるのは、機器名・ホスト名・承認の結び付けのハッシュ・段階と単位・行ごとの分類と印・コマンドへの承認か確認の質問への答えへの承認か（subject）・
    # まとまりか・オフにしている必ず承認の項目。何を承認したかは、作業の ID でつなぐ作業記録（伏せ字の後の文）で追う。承認は人だけなので、画面と CLI だけ
    "command_approval": KindSpec(
        frozenset({GUI, CLI}),
        {"device": TEXT, "hostname": TEXT_OR_NULL, "binding_hash": TEXT, "approved": BOOL_OR_NULL, "stage": TEXT, "unit": TEXT,
         "lines": VALUE, "subject": TEXT, "batch": BOOL_OR_NULL, "must_off": VALUE},
        {},
    ),
    # REQ-42：接続先の確認（プロンプトのホスト名と機器一覧のホスト名の比べ）。送る前と送った後に書く。入口は全部（シリーズの他のソフトからの呼び出しを含む）。
    # result は match・mismatch・mismatch_continued（合わないまま続けた）・unverified（ホスト名が未登録で確かめていない）、phase は before・after
    "target_checked": KindSpec(
        frozenset({GUI, CLI, PILOT_CALL}),
        {"device": TEXT, "result": TEXT, "phase": TEXT, "prompt_host": TEXT_OR_NULL, "registered_host": TEXT_OR_NULL},
        {},
    ),
    # REQ-61：作業の記録の退避の4つの操作（pilot-call の records-list・records-export・records-delete・records-import。ADR-0034 決定1）。
    # 入口は pilot_call だけ。入れるのは、呼んだソフト・correlation_id・操作・結果（ok・review・rejected・stopped）・断ったときの code・種類ごとの件数
    # （消した・残した・使用中など）。**ファイルの名前は入れない**
    "records_operation": KindSpec(
        frozenset({PILOT_CALL}),
        {"caller": TEXT, "caller_version": TEXT_OR_NULL, "correlation_id": TEXT, "operation": TEXT, "outcome": TEXT,
         "error": TEXT_OR_NULL, "counts": COUNTS},
        {},
    ),
    # REQ-75（ADR-0039 決定5）：AI が自分で検索した案件資料の箇所を、部品（LLM）へ渡す前に書く（書けなければ、その回の箇所は渡さない）。入口は gui と cli
    # （CLI の flow run investigate も検索する。常に伏せる）。phase は intake・next_step・report、number はこの作業の何回目の検索か、terms は検索の言葉（関所の伏せ字をかけたもの）、
    # cases は検索した案件の名前、mode は masked（秘密の印のセルを伏せた）か raw（原文）、documents は渡した箇所ごとの（案件・出典・文字数・SHA-256・印のセルの数）。**本文は入れない**
    "rag_documents_found": KindSpec(
        frozenset({GUI, CLI}),
        {"phase": TEXT, "number": VALUE, "terms": VALUE, "cases": VALUE, "mode": TEXT, "documents": ENTRIES},
        {},
    ),
    # REQ-72：AI の欄で、利用者が確認の画面で確かめた資料を、LLM へ送り始める前に書く（書けなければ送らない。入口は gui）。
    # 案件資料の箇所を人が選んで送る形（REQ-74）は REQ-75 でやめたので、CLI からは書かない（入口 cli は、前に書いた記録の読み取りのために残す）。
    # documents は資料ごとの（名前・SHA-256・文字数・区切りの数・出どころ・引き継ぎか。案件の箇所なら案件・出典・印のセルの数）、mode は masked（機密候補を伏せた）か raw（原文）、
    # images_sent・image_count は画像を送ったか、destinations は送り先の（部品・プロファイルの id・モデル）。**本文・画像・パスは入れない**
    "llm_attachments_sent": KindSpec(
        frozenset({GUI, CLI}),
        {"documents": ENTRIES, "mode": TEXT, "images_sent": BOOL_OR_NULL, "image_count": VALUE, "destinations": ENTRIES},
        {},
    ),
    # REQ-80（ADR-0041 決定2）：接続欄から直接つないだシリアルのタブで、AI の調査を始める前に書く（書けなければ、何も送らずに断る。入口は gui だけ）。
    # 「シリアル」フォルダの LLM の許可・承認必須の決まりを当てたことの記録。device は決まりを当てた保存しない仮の機器の名前、port はシリアルのポート（ホストの値）、
    # baud は速さ、prompt_name は調査を始めたときのプロンプトの名前（読めなければ null）、folder は決まりを当てたフォルダ（シリアル）、platform は人が選んだ機種（linux・cisco-ios）。
    # AI の作業の ID（作業記録とつなぐ）は、行の task_id に入れる。**画面の中身・コマンド・秘密は入れない**
    "direct_serial_policy_applied": KindSpec(
        frozenset({GUI}),
        {"device": TEXT, "port": TEXT, "baud": VALUE, "prompt_name": TEXT_OR_NULL, "folder": TEXT, "platform": TEXT},
        {},
    ),
    # REQ-96（ADR-0046 決定1・2。決定者 2026-12-05 の事前の質問の回答）：AI の欄で頼まれたアプリの操作を、**行う前**と、**人が接続の一覧で機器を選んだ後**に書く
    # （書けなければ、その操作は行わない。入口は gui だけ）。phase は before（行う前）・picked（人が一覧で選んだ・やめた）、request は頼まれた文（今の伏せ字をかけた後。認証情報は入れない）、
    # op は操作の名前（parts/app_ops.py の表）、category は区分（A・B）、target はタブ・機器の番号などの短い文（名前の文字は入れない。無ければ null）、
    # devices は人が選んだ機器の名前の並び（picked のときだけ。ほかは空）、outcome は planned（行う）・picked（選んだ）・cancelled（やめた）。AI の作業の ID は、行の task_id に入れる
    # REQ-97：phase に send_confirm（機器一覧を LLM へ送る確認の結果。outcome は sent・cancelled。target は一覧の名前・行数・SHA-256 の先頭12文字だけで、一覧の中身は入れない）・
    # before（一括登録を行う前。devices は登録する機器名。outcome は planned）・undo_before（直前の登録を戻す前。devices は消す機器名）を足した。欄は変えていない
    # REQ-102：省ける欄を2つ足した（書かないときは欄を作らない。今ある行は1文字も変わらない）。excluded_columns は、送る前の確認で使う人が外した表の列の名前
    # （見出しの行がはっきりしているときだけ見出しの文字。それ以外は「シート 1・列 3」。伏せ字をかけた後。値は入れない）の並び。
    # image は、送る画像1枚の名前・バイト数・幅・高さ・SHA-256 の行（画像の中身は入れない）
    "ai_app_action": KindSpec(
        frozenset({GUI}),
        {"phase": TEXT, "request": TEXT, "op": TEXT, "category": TEXT, "target": TEXT_OR_NULL, "devices": VALUE, "outcome": TEXT},
        {"excluded_columns": VALUE, "image": ENTRIES},
        absent_ok=frozenset({"excluded_columns", "image"}),
    ),
}
AUDIT_KINDS = tuple(KINDS)

# 秘密の欄名：小文字にして「-」を「_」にそろえてから見る
_SECRET_PARTS = ("password", "passwd", "passphrase", "secret", "token", "apikey", "api_key", "private_key")
_SECRET_NAMES = frozenset({"pass", "pw", "pwd", "key", "enable"})


def is_secret_field_name(name: str) -> bool:
    folded = name.lower().replace("-", "_")
    return folded in _SECRET_NAMES or any(part in folded for part in _SECRET_PARTS)


def _spec(kind: str) -> KindSpec:
    spec = KINDS.get(kind) if isinstance(kind, str) else None
    if spec is None:
        raise AuditError("unknown_kind", "知らない kind です（使える kind は kinds.py の表にあります）")
    return spec


def check_entrance(kind: str, entrance: str) -> None:
    """決めた入口以外から書こうとしたら `entrance_not_allowed`。"""
    spec = _spec(kind)
    if entrance not in spec.entrances:
        allowed = "・".join(name for name in ENTRANCES if name in spec.entrances)
        raise AuditError("entrance_not_allowed", f"{kind} は入口 {allowed} からだけ書けます（入口 {entrance} からは書けません）")


def _type_ok(field_type: str, value: Any) -> bool:
    if field_type == TEXT:
        return isinstance(value, str) and bool(value)
    if field_type == TEXT_OR_NULL:
        return value is None or isinstance(value, str)
    if field_type == BOOL_OR_NULL:
        return value is None or isinstance(value, bool)
    if field_type == ENTRIES:
        return isinstance(value, list | tuple) and all(
            isinstance(row, dict)
            and all(
                isinstance(key, str) and (cell is None or isinstance(cell, str | int | bool)) for key, cell in row.items()
            )
            for row in value
        )
    if field_type == COUNTS:
        return isinstance(value, dict) and all(
            isinstance(name, str)
            and isinstance(table, dict)
            and all(isinstance(key, str) and isinstance(number, int) and not isinstance(number, bool) and number >= 0
                    for key, number in table.items())
            for name, table in value.items())
    if value is None or isinstance(value, (str, bool, int)):
        return True
    return isinstance(value, (list, tuple)) and all(isinstance(item, str) for item in value)


_EXPECTED = {TEXT: "空でない文字", TEXT_OR_NULL: "文字か無し", BOOL_OR_NULL: "真偽か無し", VALUE: "文字・真偽・整数・無し・文字の並びのどれか",
             COUNTS: "種類ごとの件数の表（名前 → 0以上の整数）", ENTRIES: "行（名前 → 文字・整数・真偽・無し）の並び"}


def check_field_names(kind: str, fields: Mapping[str, Any]) -> None:
    """秘密の欄名を断る。ほかの検査より先に行う（誤りの種類は必ず `secret_field` になる）。文には欄名だけを入れる。"""
    _spec(kind)
    for name in fields:
        if is_secret_field_name(str(name)):
            raise AuditError("secret_field", f"{kind}: 欄名 {name} は秘密の欄に見えるので書けません（秘密は監査ログに入れません）")


def validate_payload(kind: str, fields: Mapping[str, Any]) -> dict[str, Any]:
    """表に合う欄だけの辞書を返す（並びは list にそろえる）。合わなければ `payload_invalid`。文に値は入れない。"""
    spec = _spec(kind)
    unknown = sorted(str(name) for name in fields if name not in spec.required and name not in spec.optional)
    if unknown:
        raise AuditError("payload_invalid", f"{kind}: 表に無い欄があります: {', '.join(unknown)}")
    missing = [name for name in spec.required if name not in fields]
    if missing:
        raise AuditError("payload_invalid", f"{kind}: 必須の欄がありません: {', '.join(missing)}")
    out: dict[str, Any] = {}
    for name, value in fields.items():
        field_type = spec.required.get(name) or spec.optional[name]
        if not _type_ok(field_type, value):
            raise AuditError("payload_invalid", f"{kind}: 欄 {name} は{_EXPECTED[field_type]}にしてください")
        out[name] = [dict(row) if isinstance(row, dict) else row for row in value] if isinstance(value, (list, tuple)) else value
    for name in spec.optional:  # 省ける欄は、書かなくても行の形を同じにするため null で持つ（``absent_ok`` の欄は、書かないときは作らない）
        if name not in spec.absent_ok:
            out.setdefault(name, None)
    return out
