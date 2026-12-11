"""commandpilot-cli の入口（ADR-0006）。引数を読んで振り分け、結果を書き出すだけにする。

結果は標準出力、知らせと使い方は標準エラー。``--json`` で標準出力を1つの JSON にする。
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, TextIO

from commandpilot.cli import pilot_call_cmd, render, render_audit, render_commands, render_devices, render_logs, render_part, render_serial
from commandpilot.cli.ask_tty import TtyHuman
from commandpilot.cli.exit_codes import ExitCode
from commandpilot.flows import logs_investigate, part_tryout
from commandpilot.flows.human import HumanPort, NoHuman
from commandpilot.llm.check import run_llm_check
from commandpilot.parts.spec import PartPlaces
from commandpilot.settings.comfort_edit import WRITABLE_FIELDS
from commandpilot.settings.config import ConfigError, load_config
from commandpilot.settings.devices import importer as devices_importer
from commandpilot.settings.devices.listing import FolderNotFound, list_devices
from commandpilot.settings.devices.store import DevicesFileError, devices_path, load_devices
from commandpilot.settings.paths import audit_log_path, resolve_locations
from commandpilot.settings.registered.available import available_for
from commandpilot.settings.registered.store import RegisteredFileError, commands_path, load_commands
from commandpilot.settings.selfcheck import run_selfcheck


class _UsageError(Exception):
    pass


class _Parser(argparse.ArgumentParser):
    def error(self, message: str):  # argparse は自分で終了するので、こちらで受けて終了コード 2 にする
        raise _UsageError(f"{self.format_usage()}{self.prog}: エラー: {message}")


def _build_parser() -> argparse.ArgumentParser:
    parser = _Parser(prog="commandpilot-cli", description="CommandPilot の CLI")
    parser.add_argument("--version", action="store_true", help="版を1行で出す")
    parser.add_argument("--json", action="store_true", help="標準出力を1つの JSON にする")
    sub = parser.add_subparsers(dest="command", parser_class=_Parser, metavar="コマンド")
    selfcheck = sub.add_parser("selfcheck", help="設定とデータの置き場所・config.toml が使えるかを確かめる")
    # サブコマンドの後ろに置いても受け付ける。省略したとき、前に付けた指定を上書きしない
    selfcheck.add_argument(
        "--json", action="store_true", default=argparse.SUPPRESS, help="標準出力を1つの JSON にする"
    )
    llm = sub.add_parser("llm", help="LLM の接続の確認")
    llm_sub = llm.add_subparsers(dest="llm_command", parser_class=_Parser, metavar="サブコマンド")
    llm_check = llm_sub.add_parser("check", help="短い問い合わせを1回送って、LLM につながるかを確かめる")
    llm_check.add_argument("--profile", metavar="ID", default=None, help="使うプロファイルの ID（省略すると active）")
    llm_check.add_argument(
        "--json", action="store_true", default=argparse.SUPPRESS, help="標準出力を1つの JSON にする"
    )
    llm_key = llm_sub.add_parser("key", help="API キー（OS の認証情報ストアに置く）の確かめ")
    llm_key_sub = llm_key.add_subparsers(dest="llm_key_command", parser_class=_Parser, metavar="サブコマンド")
    llm_key_check = llm_key_sub.add_parser(
        "check", help="プロファイルの API キーが保存済みかを、そのキー1つだけ読んで確かめる（LLM には送らない。キーの値は出さない）")
    llm_key_check.add_argument("--profile", metavar="ID", default=None, help="使うプロファイルの ID（省略すると active）")
    llm_key_check.add_argument(
        "--json", action="store_true", default=argparse.SUPPRESS, help="標準出力を1つの JSON にする"
    )
    llm_usage = llm_sub.add_parser("usage", help="精算されていない LLM の呼び出し（送信中のまま残った記録）の一覧と精算")
    llm_usage_sub = llm_usage.add_subparsers(dest="llm_usage_command", parser_class=_Parser, metavar="サブコマンド")
    llm_usage_list = llm_usage_sub.add_parser("list", help="精算されていない呼び出しの一覧（何も変えない）")
    llm_usage_settle = llm_usage_sub.add_parser(
        "settle", help="送った・送ったか分からない呼び出しを精算する（使用量を指定しなければ、その月は上限に達したとみなす）")
    llm_usage_settle.add_argument("usage_id", metavar="印", help="llm usage list に出る印")
    llm_usage_settle.add_argument("--input-tokens", type=int, default=None, metavar="数", help="確かめた入力のトークン数")
    llm_usage_settle.add_argument("--output-tokens", type=int, default=None, metavar="数", help="確かめた出力のトークン数")
    llm_usage_settle.add_argument("--cost-yen", type=float, default=None, metavar="円", help="確かめた料金（円）")
    llm_usage_release = llm_usage_sub.add_parser("release", help="送られていなかったと確かめた呼び出しを、数えずに外す")
    llm_usage_release.add_argument("usage_id", metavar="印", help="llm usage list に出る印")
    for one in (llm_usage_list, llm_usage_settle, llm_usage_release):
        one.add_argument("--json", action="store_true", default=argparse.SUPPRESS, help="標準出力を1つの JSON にする")
    part = sub.add_parser("part", help="部品（LLM を1回呼ぶ単位）を動かす・採点する・一覧にする")
    part_sub = part.add_subparsers(dest="part_command", parser_class=_Parser, metavar="サブコマンド")
    part_run = part_sub.add_parser("run", help="部品を1つ動かす（--dry-run は送る中身を出すだけ）")
    part_run.add_argument("part", metavar="部品", help="部品の名前")
    part_run.add_argument("--input", metavar="ファイル", default=None, help="部品の入力の型の JSON のファイル")
    part_run.add_argument("--profile", metavar="ID", default=None, help="本物に送るプロファイルの ID（--confirm と一緒に）")
    part_run.add_argument("--confirm", action="store_true", help="このプロファイルへ送ってよい、と確認する")
    part_run.add_argument("--dry-run", action="store_true", help="伏せ字を当てた後に送る中身を出すだけ（送らない）")
    part_eval = part_sub.add_parser("eval", help="cases/ を流して採点する（既定は偽の LLM）")
    part_eval.add_argument("part", metavar="部品", help="部品の名前")
    part_eval.add_argument("--profile", metavar="ID", default=None, help="本物で流すプロファイルの ID（--confirm と一緒に）")
    part_eval.add_argument("--confirm", action="store_true", help="このプロファイルへ送ってよい、と確認する")
    part_eval.add_argument("--repeat", metavar="N", type=int, default=1, help="各ケースを N 回流す（1〜20）")
    part_list = part_sub.add_parser("list", help="部品の名前・版・断片の版・モデルの種類を出す")
    for leaf in (part_run, part_eval, part_list):
        leaf.add_argument(
            "--json", action="store_true", default=argparse.SUPPRESS, help="標準出力を1つの JSON にする"
        )
    logs = sub.add_parser("logs", help="ログのファイルを読んで調べる（機器には何も送らない）")
    logs_sub = logs.add_subparsers(dest="logs_command", parser_class=_Parser, metavar="サブコマンド")
    investigate = logs_sub.add_parser("investigate", help="ログだけを読んで、依頼に答える報告を出す")
    investigate.add_argument("logs", nargs="+", metavar="ログ", help="ログのファイル（複数なら時刻順か指定した順につなぐ）")
    investigate.add_argument("--ask", metavar="依頼の文", required=True, help="調べたいこと")
    investigate.add_argument("--device", metavar="機器", default=None, help="（使えません。ログだけを調べます）")
    investigate.add_argument("--profile", metavar="ID", default=None, help="送るプロファイルの ID（--confirm と一緒に）")
    investigate.add_argument("--confirm", action="store_true", help="このプロファイルへ送ってよい、と確認する")
    investigate.add_argument("--encoding", metavar="名前", default=None, help="ログの文字コード（省略すると自動で見分ける）")
    investigate.add_argument("--dry-run", action="store_true", help="伏せ字を当てた後に送る中身を出すだけ（送らない）")
    investigate.add_argument(
        "--json", action="store_true", default=argparse.SUPPRESS, help="標準出力を1つの JSON にする"
    )
    flow = sub.add_parser("flow", help="機器につないだまま AI が調べる流れ（参照系のコマンドだけを、送信ゲートを通して打つ）")
    flow_sub = flow.add_subparsers(dest="flow_command", parser_class=_Parser, metavar="サブコマンド")
    flow_run = flow_sub.add_parser("run", help="流れを動かす（今は investigate＝調査だけ）")
    flow_run_sub = flow_run.add_subparsers(dest="flow_name", parser_class=_Parser, metavar="流れ")
    flow_investigate = flow_run_sub.add_parser("investigate", help="機器につないで、参照系のコマンドを AI に考えさせて調べ、報告を出す")
    flow_investigate.add_argument("--device", metavar="機器", required=True, help="機器一覧の機器の名前")
    flow_investigate.add_argument("--ask", metavar="依頼の文", required=True, help="調べたいこと")
    flow_investigate.add_argument("--profile", metavar="ID", default=None, help="使う LLM のプロファイルの ID（機器のフォルダが許可しているもの。省略は、許可が1つのときだけ）")
    flow_investigate.add_argument("--dry-run", action="store_true", help="機器にも LLM にもつながず、依頼の整理に送る中身（伏せ字の後）を出すだけ")
    flow_investigate.add_argument("--no-rag", action="store_true", help="案件資料の自動の検索（機器に結んだ案件。常に伏せて送る）を使わない")
    flow_investigate.add_argument(
        "--json", action="store_true", default=argparse.SUPPRESS, help="標準出力を1つの JSON にする"
    )
    attach = sub.add_parser("attach", help="案件資料を人が端末で確かめる（今は search＝案件資料の検索・索引の更新。PartsPilot が要る。LLM には何も送らない。AI の検索は flow run investigate が自動でする）")
    attach_sub = attach.add_subparsers(dest="attach_command", parser_class=_Parser, metavar="サブコマンド")
    attach_search = attach_sub.add_parser("search", help="案件資料の検索（PartsPilot-rag）：案件の一覧・索引の更新・検索")
    attach_search_sub = attach_search.add_subparsers(dest="search_command", parser_class=_Parser, metavar="操作")
    search_cases = attach_search_sub.add_parser("cases", help="案件の一覧を出す（未索引・索引が古い・読めない資料あり の印つき）")
    search_index = attach_search_sub.add_parser("index", help="案件の索引を更新する（PartsPilot の索引の更新を呼ぶだけ）")
    search_index.add_argument("--case", metavar="案件", required=True, help="案件の名前（cases の一覧にあるもの）")
    search_query = attach_search_sub.add_parser("query", help="案件を検索する（候補は最大8件。箇所の番号つき）")
    search_query.add_argument("--case", metavar="案件", required=True, help="案件の名前（cases の一覧にあるもの）")
    search_query.add_argument("--text", metavar="語", action="append", default=None, required=True, help="検索語（1回に1語。1〜5 回）")
    for leaf in (search_cases, search_index, search_query):
        leaf.add_argument("--json", action="store_true", default=argparse.SUPPRESS, help="標準出力を1つの JSON にする")
    pilot = sub.add_parser("pilot-call", help="シリーズの他のソフトから呼ばれる入口（標準出力は1行1つの JSON。--json は無い）")
    pilot_sub = pilot.add_subparsers(dest="pilot_command", parser_class=_Parser, metavar="サブコマンド")
    pilot_sub.add_parser("capabilities", help="できることを JSON 1行で出す")
    for records_name, records_help in (
        ("records-list", "作業の記録（作業記録・端末ログ）の数・大きさ・消せる数を返す（何も変えない）"),
        ("records-export", "作業の記録を output_dir の CommandPilot.zip に書き出す（元のファイルは消さない）"),
        ("records-delete", "作業の記録を消す（監査ログ・送れたか不明・終わっていない作業・使用中は残す）"),
        ("records-import", "書き出した ZIP を元の場所へ戻す（今ある物は消さない・上書きしない）"),
    ):
        records_parser = pilot_sub.add_parser(records_name, help=records_help)
        records_parser.add_argument("--request", metavar="ファイル", required=True, help="依頼のファイル（pilot.call-request）")
    devices = sub.add_parser("devices", help="機器一覧（フォルダの木）を見る・TSV や Excel から取り込む・取り込み用のひな形を書く")
    devices_sub = devices.add_subparsers(dest="devices_command", parser_class=_Parser, metavar="サブコマンド")
    devices_list = devices_sub.add_parser("list", help="機器の一覧を出す（--json は効いている許可と必ず承認も出す）")
    devices_list.add_argument("--folder", metavar="パス", default=None, help="このフォルダとその下の機器だけ出す（例: 東京/本社）")
    devices_import = devices_sub.add_parser("import", help="TSV・CSV か Excel（.xlsx）から機器を取り込む。UnisonPilot の台帳の CSV も読める（フォルダの許可は変えない）")
    devices_import.add_argument("file", metavar="ファイル", help="取り込む TSV・CSV（.csv はカンマ区切り）か .xlsx のファイル")
    devices_import.add_argument("--folder", metavar="パス", default=None, help="フォルダの列が空の行を入れるフォルダ（例: 東京/本社）。UnisonPilot の台帳では、unclassified の行はここに、それ以外はこの下のフォルダに入る")
    devices_import.add_argument("--dry-run", action="store_true", help="何を作る・足すかを出すだけ（書かない）")
    devices_template = devices_sub.add_parser(
        "template", help="取り込み用のひな形（見出しと今の機器一覧）を書く。.xlsx か .csv（既にあるファイルは上書きしない。設定は書かない）")
    devices_template.add_argument("file", metavar="ファイル", help="書き出すファイル。名前の終わりを .xlsx か .csv にする（.xlsx は2枚目に列の説明、3枚目に記入例がつく）")
    _add_devices_edit(devices_sub)
    for leaf in (devices_list, devices_import, devices_template):
        leaf.add_argument(
            "--json", action="store_true", default=argparse.SUPPRESS, help="標準出力を1つの JSON にする"
        )
    credentials = sub.add_parser(
        "credentials", help="機器の資格情報（名前で参照。パスワードは OS の保管庫にだけ置く）の一覧・足す・入れ直し・消す")
    credentials_sub = credentials.add_subparsers(dest="credentials_command", parser_class=_Parser, metavar="サブコマンド")
    credentials_list = credentials_sub.add_parser(
        "list", help="名前・ユーザー名・種類と、秘密が保存済みか（控えから。鍵は読まない）を出す（秘密は出さない）")
    credentials_list.add_argument(
        "--json", action="store_true", default=argparse.SUPPRESS, help="標準出力を1つの JSON にする"
    )
    credentials_check = credentials_sub.add_parser(
        "check", help="この資格情報の秘密が保存済みかを、その1つだけ読んで確かめる（秘密の値は出さない）")
    credentials_check.add_argument("name", metavar="名前", help="資格情報の名前")
    credentials_add = credentials_sub.add_parser("add", help="資格情報を足す（人が端末で打つ。パスワードは伏せて2回聞く）")
    credentials_add.add_argument("name", metavar="名前", help="資格情報の名前（日本語・英数字・. _ - の64文字まで）")
    credentials_set = credentials_sub.add_parser("set-password", help="パスワードを入れ直す（人が端末で打つ）")
    credentials_set.add_argument("name", metavar="名前", help="資格情報の名前")
    credentials_set.add_argument("--enable", action="store_true", help="特権のパスワード（enable など）を入れ直す")
    credentials_remove = credentials_sub.add_parser("remove", help="資格情報を消す（使っている機器を見せて、y を打ったときだけ）")
    credentials_remove.add_argument("name", metavar="名前", help="資格情報の名前")
    config = sub.add_parser(
        "config", help="設定（機器一覧・資格情報・登録コマンドなど）を、暗号化したファイルに書き出す・取り込む（人が端末で打つ）")
    config_sub = config.add_subparsers(dest="config_command", parser_class=_Parser, metavar="サブコマンド")
    config_export = config_sub.add_parser(
        "export", help="設定を .cpconf のファイルに書き出す（既定は暗号化。パスワードは入れない。パスフレーズは端末で伏せて2回聞く）")
    config_export.add_argument("file", metavar="ファイル", help="書き出すファイル（拡張子 .cpconf を足します）")
    config_export.add_argument("--with-passwords", action="store_true", help="資格情報のパスワード（と特権のパスワード）も入れる")
    config_export.add_argument("--exclude", metavar="種類", action="append", default=None,
                               choices=("devices", "credentials", "host_keys", "commands"),
                               help="この種類を入れない（devices・credentials・host_keys・commands。何度でも指定できる）")
    config_export.add_argument("--no-encrypt", action="store_true", help="暗号化しない（中身がそのまま読めます）")
    config_import = config_sub.add_parser(
        "import", help="書き出したファイルを取り込む（手元の設定はファイルの中身で置き換わる。控えを残す。人が端末で打つ）")
    config_import.add_argument("file", metavar="ファイル", help="取り込む .cpconf のファイル")
    config_import.add_argument("--dry-run", action="store_true", help="何が足される・変わるかを見るだけ（何も書かない）")
    config_mode = config_sub.add_parser(
        "mode", help="設定の保存モード（persistent＝ローカルに保存・file＝指定したファイルに保存・memory＝保存しない）を見る・変える"
                     "（変えるのは人が端末で打つときだけ。引数なしは今のモードを出すだけ）")
    config_mode.add_argument("mode", metavar="モード", nargs="?", default=None, choices=("persistent", "file", "memory"),
                             help="変えた先（persistent・file・memory）。省略すると今のモードを出す")
    config_mode.add_argument("file", metavar="ファイル", nargs="?", default=None,
                             help="file にするときのファイル（拡張子 .cpconf を足します。省略すると端末で聞きます）")
    config_mode.add_argument("--with-passwords", action="store_true", help="file にするとき、資格情報のパスワード（と特権のパスワード）もファイルに入れる")
    config_mode.add_argument("--exclude", metavar="種類", action="append", default=None,
                             choices=("devices", "credentials", "host_keys", "commands"),
                             help="file にするとき、この種類をファイルに入れない（何度でも指定できる）")
    config_mode.add_argument("--no-encrypt", action="store_true", help="file にするとき、暗号化しない（中身がそのまま読めます）")
    for leaf in (config_export, config_import, config_mode):
        leaf.add_argument(
            "--json", action="store_true", default=argparse.SUPPRESS, help="標準出力を1つの JSON にする"
        )
    _add_config_edit(config_sub)
    serial = sub.add_parser("serial", help="シリアルのポートを調べる（ポートは開かず、何も送らない）")
    serial_sub = serial.add_subparsers(dest="serial_command", parser_class=_Parser, metavar="サブコマンド")
    serial_ports = serial_sub.add_parser(
        "ports", help="今つながっているシリアルのポートと、機器一覧のホストに書ける指定（usb:…）を出す"
    )
    serial_ports.add_argument(
        "--json", action="store_true", default=argparse.SUPPRESS, help="標準出力を1つの JSON にする"
    )
    audit = sub.add_parser("audit", help="監査ログ（ハッシュの連鎖。追記だけ）の鎖を確かめる・一覧にする（読むだけ）")
    audit_sub = audit.add_subparsers(dest="audit_command", parser_class=_Parser, metavar="サブコマンド")
    verify_help = ("鎖が切れていないか確かめる（切れていれば切れた行の番号を出して終了コード1）。"
                   "限界：最後の行を消された場合・ファイルごと消された場合は見つけられない")
    list_help = "記録を1行ずつ一覧にする（読むだけ。ハッシュは確かめない。改ざんの確かめは audit verify）"
    audit_verify = audit_sub.add_parser("verify", help=verify_help, description=verify_help)
    audit_list = audit_sub.add_parser("list", help=list_help, description=list_help)
    audit_list.add_argument("--kind", metavar="種類", default=None, help="この種類の記録だけ出す（例: host_key_accepted）")
    audit_list.add_argument("--last", metavar="N", type=int, default=None, help="最後の N 件だけ出す（1以上）")
    for leaf in (audit_verify, audit_list):
        leaf.add_argument(
            "--json", action="store_true", default=argparse.SUPPRESS, help="標準出力を1つの JSON にする"
        )
    commands = sub.add_parser("commands", help="登録コマンド（全体とフォルダごとの一覧）を見る（読むだけ。機器へは何も送らない）")
    commands_sub = commands.add_subparsers(dest="commands_command", parser_class=_Parser, metavar="サブコマンド")
    commands_list = commands_sub.add_parser(
        "list", help="登録コマンドの一覧を出す（機器を指定しなければ全体の一覧だけ。--device でその機器で使える一覧を出どころ付きで）")
    commands_list.add_argument("--device", metavar="機器", default=None, help="この機器で使える一覧を出す（フォルダの一覧を引き継ぐ）")
    commands_list.add_argument(
        "--json", action="store_true", default=argparse.SUPPRESS, help="標準出力を1つの JSON にする（中身も出す）"
    )
    _add_commands_edit(commands_sub)
    hostkeys = sub.add_parser(
        "hostkeys", help="ホスト鍵の記録を見る・受け入れる・受け入れ直す・消す（見る以外は人が端末で打つとき（TTY）だけ）")
    hostkeys_sub = hostkeys.add_subparsers(dest="hostkeys_command", parser_class=_Parser, metavar="サブコマンド")
    _add_hostkeys(hostkeys_sub)
    rules = sub.add_parser("rules", help="コマンドの分類の一覧を確かめる（読むだけ。機器にも LLM にもつながない）")
    rules_sub = rules.add_subparsers(dest="rules_command", parser_class=_Parser, metavar="サブコマンド")
    _add_rules_check(rules_sub)
    return parser


# TTY が要る操作の --help に書く文（REQ-34。ADR-0006 決定4 の注記）
TTY_NOTE = "人が端末で打つときだけ（TTY が要ります。TTY でなければ何も変えずに終了コード2）"
TTY_MAYBE_NOTE = ("機器やフォルダを移す・効く安全が下がる・自動ログインの聞く形を足す・変える・消す（機器ごと消す・空にするを含む）ときは、人が端末で打つときだけ（TTY が要ります。"
                  "TTY でなければ何も変えずに終了コード2）。そうでない直しは、端末でなくてもそのまま書きます")


def _leaf(sub, name: str, help_text: str, *, json: bool = False):  # noqa: ANN001, ANN202
    """サブコマンドを足す（説明は --help にも出す）。``json`` が真なら --json も受ける。"""
    leaf = sub.add_parser(name, help=help_text, description=help_text)
    if json:
        leaf.add_argument("--json", action="store_true", default=argparse.SUPPRESS, help="標準出力を1つの JSON にする")
    return leaf


# config set の項目の説明（項目の並びは、保存できる欄の表 WRITABLE_FIELDS から作る。ここに無い項目も、名前だけで必ず出る）
_COMFORT_ITEM_NOTES = {
    "prompt_color": "cyan|green|yellow|magenta|blue",
    "character": "キャラクターを画面に出す。on|off",
    "auto_update_check": "起動したときに新しい版を確認する。on|off",
}


def _comfort_items_text() -> str:
    return "・".join(f"{name}（{_COMFORT_ITEM_NOTES[name]}）" if name in _COMFORT_ITEM_NOTES else name for name in WRITABLE_FIELDS)


def _add_config_edit(config_sub) -> None:  # noqa: ANN001
    """config show・set・adopt・revert（REQ-34）。"""
    _leaf(config_sub, "show", "設定の今の値を出す（安全の設定：今効いている値・ファイルの値・最後に確かめて保存した値・確かめ待ち、手での書き換え、"
          "使い勝手の設定）。読むだけ", json=True)
    set_leaf = _leaf(
        config_sub, "set",
        f"設定を1つ変える。使い勝手の項目（{_comfort_items_text()}）はそのまま書く。"
        f"保護された設定（safety.approval_stage・safety.host_key_auto_accept・safety.llm_profiles_default。最後の値は none・all・ID,ID）は、{TTY_NOTE}。"
        "前と後・承認なしで送られるようになる例・警告を出し、yes と打ったときだけ変える。"
        f"llm_local:<LLM プロファイルの id> on|off は、そのプロファイルを「機密情報を送付可能な LLM」として扱う印（付けたプロファイルだけが送り先のとき、資料を伏せずに送る。{TTY_NOTE}）", json=True)
    set_leaf.add_argument("item", metavar="項目", help="設定の項目の名前（llm_local:<LLM プロファイルの id> も使えます）")
    set_leaf.add_argument("value", metavar="値", help="設定する値")
    for name, text in (("adopt", "手で書き換えた値を、確かめて「この値を使う」にする"), ("revert", "手で書き換えた値を、保存した値へ「元に戻す」")):
        leaf = _leaf(config_sub, name, f"{text}（{TTY_NOTE}）", json=True)
        leaf.add_argument("place", metavar="場所", help="config.toml・folder:<パス>・device:<機器> のどれか（config show の手での書き換えの一覧にある）")
        leaf.add_argument("name", metavar="名前", help="設定の名前（例：safety.approval_stage）")
    override = _leaf(
        config_sub, "rule-override",
        "コマンドの分類の一覧の1項目の分類を上書きする（REQ-84。画面の「コマンドの分類ルール」のダイアログと同じ）。同梱の一覧のファイルは書き換えず、"
        "設定のフォルダの user-rules/overrides.json に上書きを持つ。項目の識別子は rules check（決めたもの・パターン）か rules overrides で分かる。"
        "新しい分類は read（参照系）・change（変更）・unknown（分類不明）・danger（危険）・remove（上書きを消して同梱の分類に戻す）。"
        f"保護された設定なので、重くする向きも {TTY_NOTE}。前と後・当たるコマンドの例・警告を出し、yes と打ったときだけ変える（軽くする向きは監査ログに残る）", json=True)
    override.add_argument("os", metavar="機種", help="linux か cisco-ios")
    override.add_argument("ident", metavar="識別子", help="項目の識別子（16桁の16進数）")
    override.add_argument("category", metavar="分類", help="read・change・unknown・danger・remove のどれか")


def _add_devices_edit(devices_sub) -> None:  # noqa: ANN001
    """devices add・edit・remove・copy・move・folder・folder-settings・login-prompts（REQ-34）。"""
    fields = ("欄の名前は devices.json と同じ（host・kind・port・username・encoding・hostname・folder・key_file・jump_hosts・keepalive・legacy_ssh・"
              "data_bits・parity・stop_bits・flow_control・dtr・rts・enter・backspace・no_resize_notice・shell・no_marker・platform・credential・login_username・login_password・hop_vrf・hop_source）")
    add = _leaf(devices_sub, "add", f"機器を足す。{fields}。--set に無い文字コード・Enter の改行・BS/DEL・古いSSH は、全体の既定（config.toml の "
                 f"[comfort] default_*）が最初の値になる（--set が優先。作った後の機器の値は、既定を変えても変わらない）。{TTY_MAYBE_NOTE}", json=True)
    add.add_argument("name", metavar="名前", help="機器の名前")
    add.add_argument("--set", metavar="欄=値", action="append", default=None, help="欄の値（何度でも指定できる）")
    edit = _leaf(devices_sub, "edit", f"機器の欄を直す（渡した欄だけを上書きする。名前を変える・folder を変える（移動）を含む）。{fields}。{TTY_MAYBE_NOTE}",
                 json=True)
    edit.add_argument("device", metavar="機器", help="直す機器の名前")
    edit.add_argument("--set", metavar="欄=値", action="append", default=None, help="欄の値（何度でも指定できる）")
    remove = _leaf(devices_sub, "remove", f"機器を消す（ほかの機器の踏み台に使われているときは断る）。{TTY_MAYBE_NOTE}", json=True)
    remove.add_argument("device", metavar="機器", help="消す機器の名前")
    copy = _leaf(devices_sub, "copy", f"機器を元に、名前だけ変えて足す（同じフォルダに入る）。{TTY_MAYBE_NOTE}", json=True)
    copy.add_argument("device", metavar="機器", help="元にする機器の名前")
    copy.add_argument("new_name", metavar="新しい名前", help="足す機器の名前")
    move = _leaf(devices_sub, "move", f"機器を別のフォルダへ移す。移した先で効く許可・必ず承認・ホスト鍵の自動許可が変わるので、{TTY_NOTE}。"
                 "前と後を出し、yes と打ったときだけ移す", json=True)
    move.add_argument("device", metavar="機器", help="移す機器の名前")
    move.add_argument("folder", metavar="フォルダ", help="移す先のフォルダ（例：東京/本社）")
    folder = devices_sub.add_parser("folder", help="フォルダを足す・名前を変える・消す・移す（移すときは人が端末で打つとき（TTY）だけ）",
                                    description="フォルダを足す・名前を変える・消す・移す（移すときは TTY が要ります）")
    folder_sub = folder.add_subparsers(dest="folder_command", parser_class=_Parser, metavar="サブコマンド")
    fadd = _leaf(folder_sub, "add", "フォルダを足す（許可などの保護された設定は、すべて親を引き継ぐ）。親が最上位なら空の文字（\"\"）", json=True)
    fadd.add_argument("parent", metavar="親", help="親のフォルダ（最上位なら \"\"）")
    fadd.add_argument("name", metavar="名前", help="足すフォルダの名前")
    frename = _leaf(folder_sub, "rename", "フォルダの名前を変える（下のフォルダと、中の機器のフォルダの欄も直る）", json=True)
    frename.add_argument("path", metavar="パス", help="フォルダ（例：東京/本社）")
    frename.add_argument("new_name", metavar="新しい名前", help="新しい名前")
    fremove = _leaf(folder_sub, "remove", "フォルダを消す（中に機器かフォルダがあれば断る。そのフォルダの登録コマンドは一緒に消える）", json=True)
    fremove.add_argument("path", metavar="パス", help="フォルダ（例：東京/本社）")
    fmove = _leaf(folder_sub, "move",
                  f"フォルダを別のフォルダの中（か最上位）へ移す（中の機器・下のフォルダ・登録コマンドごと移る）。{TTY_NOTE}。前と後を出し、yes と打ったときだけ移す",
                  json=True)
    fmove.add_argument("path", metavar="パス", help="移すフォルダ")
    fmove.add_argument("new_parent", metavar="新しい親", help="移す先の親のフォルダ（最上位なら \"\"）")
    settings = _leaf(
        devices_sub, "folder-settings",
        "フォルダの許可・必ず承認・ホスト鍵の自動許可・AI 用のシェルの設定・覚えた「常に承認」を見る・変える。指定が無ければ見るだけ。"
        f"変えるときは、{TTY_NOTE}。前と後・承認なしで送られるようになる例・警告を出し、yes と打ったときだけ変える", json=True)
    settings.add_argument("folder", metavar="フォルダ", help="フォルダ（例：東京/本社）")
    settings.add_argument("--llm-profiles", metavar="inherit|none|all|ID,…", default=None, help="使ってよい LLM プロファイル（all はすべてのプロファイル。あとから追加したものも許す）")
    settings.add_argument("--must-approve", metavar="項目=on|off|inherit", action="append", default=None,
                          help="必ず承認（項目：unknown・outbound・disconnect_risk・dangerous・hop。何度でも指定できる）")
    settings.add_argument("--host-key-auto-accept", metavar="on|off|inherit", default=None, help="ホスト鍵が違っても自動で許可するか")
    settings.add_argument("--inherit-env", metavar="on|off|inherit", default=None,
                          help="AI のシェルに利用者の環境変数を引き継ぐか（オンにすると、利用者の別名・関数・スクリプトが効く。保護された設定）")
    settings.add_argument("--load-shell-rc", metavar="on|off|inherit", default=None,
                          help="AI のシェルで利用者のシェルの設定（.bashrc など）を読み込むか（オンにすると、利用者の別名・関数が効く。保護された設定）")
    settings.add_argument("--always-remove", metavar="番号", type=int, action="append", default=None,
                          help="覚えた「常に承認」を外す（見るだけのときに出る番号。何度でも指定できる。足す口は無い：足せるのは AI の承認の問いからだけ）")
    prompts = _leaf(
        devices_sub, "login-prompts",
        "自動ログインの聞く形（ユーザー名・パスワードを聞かれる行の正規表現）を見る・変える。指定が無ければ見るだけ。"
        f"変えるときは、{TTY_NOTE}（パスワードを送る形なので）", json=True)
    prompts.add_argument("device", metavar="機器", nargs="?", default=None, help="機器の名前（フォルダなら --folder）")
    prompts.add_argument("--folder", metavar="パス", default=None, help="フォルダの聞く形を扱う（機器の代わりに）")
    prompts.add_argument("--username", metavar="形", action="append", default=None, help="ユーザー名を聞く形（何度でも。渡すと置き換える）")
    prompts.add_argument("--password", metavar="形", action="append", default=None, help="パスワードを聞く形（何度でも。渡すと置き換える）")
    prompts.add_argument("--clear", action="store_true",
                         help="聞く形を消す（機器は空に、フォルダは親を引き継ぐ形に戻す）")


def _add_commands_edit(commands_sub) -> None:  # noqa: ANN001
    """commands add・edit・remove（REQ-34。TTY は要らない。機器へは何も送らない）。"""

    def fields(leaf, *, rename: bool = False) -> None:  # noqa: ANN001
        leaf.add_argument("name", metavar="名前", help="登録コマンドの名前")
        leaf.add_argument("--folder", metavar="パス", default=None, help="フォルダの登録コマンドを扱う（省くと全体）")
        if rename:
            leaf.add_argument("--rename", metavar="新しい名前", default=None, help="名前を変える")
        leaf.add_argument("--body", metavar="文", default=None, help="中身（改行で行を分ける）")
        leaf.add_argument("--body-file", metavar="ファイル", default=None, help="中身を入れた UTF-8 のファイル")
        leaf.add_argument("--description", metavar="文", default=None, help="説明")
        leaf.add_argument("--mode", metavar="送り方", default=None, choices=("prompt", "wait", "continuous"),
                          help="送り方（prompt・wait・continuous）")
        leaf.add_argument("--wait-seconds", metavar="秒", type=float, default=None, help="待つ秒")
        leaf.add_argument("--line-interval-ms", metavar="ミリ秒", type=int, default=None, help="行と行の間（ミリ秒）")
        leaf.add_argument("--prompt-timeout-seconds", metavar="秒", type=int, default=None, help="プロンプトを待つ秒")

    note = "TTY は要りません。機器へは何も送りません（一覧のファイルを書き換えるだけ）"
    fields(_leaf(commands_sub, "add", f"登録コマンドを足す。{note}", json=True))
    fields(_leaf(commands_sub, "edit", f"登録コマンドを直す（渡した欄だけを上書きする）。{note}", json=True), rename=True)
    remove = _leaf(commands_sub, "remove", f"登録コマンドを消す。{note}", json=True)
    remove.add_argument("name", metavar="名前", help="登録コマンドの名前")
    remove.add_argument("--folder", metavar="パス", default=None, help="フォルダの登録コマンドを扱う（省くと全体）")


def _add_hostkeys(hostkeys_sub) -> None:  # noqa: ANN001
    """hostkeys list・accept・replace・remove（REQ-34）。"""
    _leaf(hostkeys_sub, "list", "ホスト鍵の記録（ホスト:ポート・機器・鍵の種類・指紋・日時）を出す。読むだけ", json=True)
    accept = _leaf(
        hostkeys_sub, "accept",
        f"機器の段（踏み台 → 機器）をたどり、記録の無い段の指紋を出して、確かめて記録する（鍵交換だけ。最後の機器にはログインしない。踏み台にはログインする）。"
        f"{TTY_NOTE}。1回に1段ずつ。yes と打ったときだけ記録する")
    accept.add_argument("device", metavar="機器", help="機器一覧の機器の名前")
    replace = _leaf(
        hostkeys_sub, "replace",
        f"記録と違う段の、古い指紋と新しい指紋を並べ、機器の名前を打ったときだけ差し替える。{TTY_NOTE}")
    replace.add_argument("device", metavar="機器", help="機器一覧の機器の名前")
    remove = _leaf(
        hostkeys_sub, "remove",
        f"ホスト鍵の記録を消す（消すと鍵が変わった警告が働かなくなり、次の接続は初めての鍵になる）。機器の名前を打ったときだけ消す。{TTY_NOTE}")
    remove.add_argument("ref", metavar="機器またはホスト:ポート", help="機器の名前か、記録のホスト:ポート")


def _add_rules_check(rules_sub) -> None:  # noqa: ANN001
    """rules check（REQ-36）。読むだけ。機器・LLM・監査ログ・送信の口には何もつなげない。"""
    check = _leaf(
        rules_sub, "check",
        "コマンド1行（または --file の1行1コマンドのファイル）を、決まった一覧で分類する。分類（参照系・変更・危険・わからない）・印"
        "（接続が切れるおそれ・外への送信・秘密ファイル・高負荷の参照系・終わらない）・理由・終わらない形の例を出す。"
        "利用者の追加（設定のフォルダの user-rules/）の誤りも出す。終了コード 0 分類できた／1 利用者の追加に誤りがあった（分類は出す）"
        "か既定の一覧が壊れていた／2 引数の誤りかファイルを読めない", json=True)
    check.add_argument("line", metavar="コマンド", nargs="?", default=None, help="分類する1行のコマンド（--file と一緒には指定できません）")
    check.add_argument("--file", metavar="ファイル", default=None, help="1行1コマンドの UTF-8 のファイル（空の行と # で始まる行は飛ばす）")
    check.add_argument("--os", metavar="OS", default="linux", help="OS の種類・機種（linux・cisco-ios）")
    check.add_argument("--mgmt", metavar="unknown", default=None, choices=("unknown",),
                       help="管理の経路が分からない（踏み台・シリアル・未取得）。省略したときも同じ（IF・経路・ファイアウォールに触る変更は全部「接続が切れるおそれ」）")
    check.add_argument("--mgmt-if", metavar="IF", default=None, help="管理の経路：接続元へ向かう IF の名前（例 eth0）")
    check.add_argument("--mgmt-address", metavar="IP", action="append", default=None, help="管理の経路：自分の側のアドレス（何度でも指定できる）")
    check.add_argument("--mgmt-gateway", metavar="IP", default=None, help="管理の経路：ゲートウェイ")
    overrides = _leaf(
        rules_sub, "overrides",
        "コマンドの分類の上書き（user-rules/overrides.json。REQ-84）の一覧を出す。効いているもの・確かめ待ち（手で書き足した軽くする上書きなど）・使えないもの"
        "（対象が見つからない・元の分類が今と違う）。読むだけ（機器にも LLM にも監査ログにも送信の口にもつながない）。上書きを変えるのは config rule-override（人が端末で打つとき）",
        json=True)
    overrides.add_argument("--os", metavar="OS", default="linux", help="OS の種類・機種（linux・cisco-ios）")


def _rules(args: argparse.Namespace, environ: Mapping[str, str] | None, out: TextIO, err: TextIO) -> int:
    """rules check。読むだけ（機器・LLM・監査ログ・送信の口には何もつなげない）。分類の部品と PyYAML は、ここで読み込む。"""
    from commandpilot.cli import rules_cmd

    return rules_cmd.run(args, resolve_locations(environ=environ), out, err)


def _is_tty(stream: object) -> bool:
    isatty = getattr(stream, "isatty", None)
    try:
        return bool(isatty()) if callable(isatty) else False
    except (OSError, ValueError):
        return False


def _logs(
    args: argparse.Namespace,
    environ: Mapping[str, str] | None,
    out: TextIO,
    err: TextIO,
    places: PartPlaces | None,
    human: HumanPort | None,
) -> int:
    """logs investigate。終了コードは flows/logs_investigate.py の説明のとおり。"""
    locations = resolve_locations(environ=environ)
    if human is None:
        # 人に聞けるのは、標準入力と標準出力の両方が端末のときだけ（ADR-0006 決定4）
        human = TtyHuman(sys.stdin, err) if _is_tty(sys.stdin) and _is_tty(out) else NoHuman()
    request = logs_investigate.InvestigateRequest(
        logs=tuple(Path(item) for item in args.logs),
        ask=args.ask,
        device=args.device,
        profile_id=args.profile,
        confirm=args.confirm,
        encoding=args.encoding,
        dry_run=args.dry_run,
    )
    outcome = logs_investigate.run_investigate(
        request,
        locations=locations,
        environ=environ,
        human=human,
        places=places,
    )
    if args.json:
        print(render_logs.render_json(outcome), file=out)
    else:
        text = render_logs.render_human(outcome)
        if text:
            print(text, file=out)
    notice = render_logs.render_notice(outcome)
    if notice:
        print(notice, file=err)
    return outcome.exit_code


def _part(
    args: argparse.Namespace,
    environ: Mapping[str, str] | None,
    out: TextIO,
    err: TextIO,
    places: PartPlaces | None,
) -> int:
    """part run / part eval / part list。終了コードは flows/part_tryout.py の説明のとおり。"""
    locations = resolve_locations(environ=environ)
    if args.part_command == "list":
        listed = part_tryout.list_parts(places or PartPlaces())
        print(render_part.render_list_json(listed) if args.json else render_part.render_list(listed), file=out)
        notice = render_part.list_notice(listed)
        if notice:
            print(notice, file=err)
        return listed.exit_code
    if args.part_command == "run":
        outcome = part_tryout.run_part_command(
            args.part,
            None if args.input is None else Path(args.input),
            profile_id=args.profile,
            confirm=args.confirm,
            dry_run=args.dry_run,
            locations=locations,
            environ=environ,
            places=places,
        )
        print(render_part.render_run_json(outcome) if args.json else render_part.render_run(outcome), file=out)
        notice = render_part.run_notice(outcome)
        if notice:
            print(notice, file=err)
        return outcome.exit_code
    evaluated = part_tryout.eval_part_command(
        args.part,
        profile_id=args.profile,
        confirm=args.confirm,
        repeat=args.repeat,
        locations=locations,
        environ=environ,
        places=places,
    )
    print(render_part.render_eval_json(evaluated) if args.json else render_part.render_eval(evaluated), file=out)
    notice = render_part.eval_notice(evaluated)
    if notice:
        print(notice, file=err)
    return evaluated.exit_code


def _enter(kind: str, environ: Mapping[str, str] | None, out: TextIO, err: TextIO, stdin: TextIO | None,
           secret_prompt: Callable[[str], str] | None):
    """設定の覚え方（REQ-33）：手元の設定を読み書きするコマンドの最初で呼ぶ。②③のときは、手元に書くコマンドを断り、読むコマンドを手元のファイルなしで動かす。"""
    from commandpilot.cli import credentials_cmd, storage_guard

    source = stdin if stdin is not None else sys.stdin
    return storage_guard.enter(
        kind, resolve_locations(environ=environ), err, stdin=source, tty=_is_tty(source) and _is_tty(out),
        secret_prompt=secret_prompt if secret_prompt is not None else credentials_cmd.default_secret_prompt)


def _terminal(out: TextIO, err: TextIO, stdin: TextIO | None, secret_prompt: Callable[[str], str] | None):  # noqa: ANN202
    """人が打つ入力の口（REQ-34）。TTY は、標準入力と標準出力の両方が端末のとき。伏せて読む関数の既定は getpass（テストだけが差し替える）。"""
    from commandpilot.cli import confirm_tty

    return confirm_tty.Terminal(stdin if stdin is not None else sys.stdin, out, err, secret_prompt)


def _devices_edit(args: argparse.Namespace, environ: Mapping[str, str] | None, out: TextIO, err: TextIO,
                  stdin: TextIO | None, secret_prompt: Callable[[str], str] | None) -> int:
    """devices add・edit・remove・copy・move・folder …・folder-settings・login-prompts（REQ-34）。"""
    from commandpilot.cli import devices_edit_cmd

    command = args.devices_command
    if command == "folder" and not args.folder_command:
        print("devices folder のサブコマンドを指定してください（add・rename・remove・move）", file=err)
        return int(ExitCode.REJECTED)
    changing = not (
        (command == "folder-settings" and not devices_edit_cmd._changing(args))
        or (command == "login-prompts" and not (args.username or args.password or args.clear)))
    guard = _enter("write" if changing else "read", environ, out, err, stdin, secret_prompt)
    if guard.code is not None:
        return guard.code
    try:
        return devices_edit_cmd.run(args, resolve_locations(environ=environ), out, err,
                                    term=_terminal(out, err, stdin, secret_prompt))
    finally:
        guard.close()


def _devices_template(args: argparse.Namespace, environ: Mapping[str, str] | None, out: TextIO, err: TextIO) -> int:
    """devices template（REQ-95）。今の機器一覧を入れたひな形を書く。書けたら 0、断ったら 2（理由はエラー出力）。"""
    from commandpilot.settings.devices import template

    try:
        devices = load_devices(devices_path(resolve_locations(environ=environ))).devices
        written = template.write_template(Path(args.file).expanduser(), devices)
    except (template.TemplateError, DevicesFileError) as exc:
        print(exc, file=err)
        return int(ExitCode.REJECTED)
    print(render_devices.render_template_json(written) if args.json else render_devices.render_template(written), file=out)
    return int(ExitCode.OK)


def _devices(args: argparse.Namespace, environ: Mapping[str, str] | None, out: TextIO, err: TextIO) -> int:
    """devices list / devices import。終了コード 0 問題なし／2 受け付けなかった（エラー・読めないファイル）。"""
    locations = resolve_locations(environ=environ)
    if args.devices_command == "list":
        try:
            rows = list_devices(load_devices(devices_path(locations)), args.folder,
                                load_config(locations.config_file).safety.llm_profiles_default)  # REQ-70：全体の既定（ファイルの値）
        except (DevicesFileError, FolderNotFound, ConfigError) as exc:
            print(exc, file=err)
            return int(ExitCode.REJECTED)
        print(render_devices.render_list_json(rows, args.folder) if args.json else render_devices.render_list(rows), file=out)
        return int(ExitCode.OK)
    # REQ-60 と同じ：空の欄（文字コード・Enter の改行・BS/DEL・古いSSH）は、全体の既定（config.toml の [comfort] default_*）
    from commandpilot.cli import devices_edit_cmd

    defaults = devices_edit_cmd.import_defaults(locations, err)
    if isinstance(defaults, int):
        return defaults
    outcome = devices_importer.run_import(
        Path(args.file), locations, default_folder=args.folder, dry_run=args.dry_run, defaults=defaults
    )
    print(render_devices.render_import_json(outcome) if args.json else render_devices.render_import(outcome), file=out)
    if outcome.written:
        _record_placements(outcome, locations, err)
    return outcome.exit_code


def _commands(args: argparse.Namespace, environ: Mapping[str, str] | None, out: TextIO, err: TextIO) -> int:
    """commands list。読むだけ（ファイルは作らない・書かない）。終了コード 0 出した／2 受け付けなかった（知らない機器・読めないファイル）。"""
    locations = resolve_locations(environ=environ)
    try:
        global_commands = load_commands(commands_path(locations))
        if args.device is None:
            print(render_commands.render_global_json(global_commands) if args.json else render_commands.render_global(global_commands),
                  file=out)
            return int(ExitCode.OK)
        devices = load_devices(devices_path(locations))
    except (RegisteredFileError, DevicesFileError) as exc:
        print(exc, file=err)
        return int(ExitCode.REJECTED)
    device = devices.find_device(args.device)
    if device is None:
        print(f"機器一覧に「{args.device.strip()}」がありません", file=err)
        return int(ExitCode.REJECTED)
    available = available_for(global_commands, devices, device)
    print(render_commands.render_available_json(available, device.name) if args.json else render_commands.render_available(available),
          file=out)
    return int(ExitCode.OK)


def _record_placements(outcome: devices_importer.ImportOutcome, locations, err: TextIO) -> None:  # noqa: ANN001
    """取り込みで足した機器ごとに、置き場所を監査ログに残す（REQ-25。機器のフォルダは保護された設定。取り込みは人が CLI で行う正しい入口）。
    監査ログに書けなければ、エラーの出力に知らせる（機器一覧は書けているので、終了コードは変えない。画面で確かめるまで初期値で動く）。"""
    from commandpilot.safety.audit import AuditError, AuditLog
    from commandpilot.settings.devices.model import folder_text

    log = AuditLog(audit_log_path(locations), entrance="cli")
    try:
        plan = outcome.plan
        log.record("devices_imported", added=len(plan.add), changed=0, folders_added=len(plan.new_folders), skipped=len(plan.skipped))
        for device in plan.add:
            log.record("device_placed", device=device.name, folder=folder_text(device.folder), source="import")
    except AuditError as exc:
        print(f"機器の置き場所を監査ログに記録できませんでした（{exc}）。機器一覧には書けています。"
              "画面で確かめるまで、必ず承認などの安全の設定は初期値で動きます", file=err)


def _credentials(
    args: argparse.Namespace,
    environ: Mapping[str, str] | None,
    out: TextIO,
    err: TextIO,
    stdin: TextIO | None,
    secret_prompt: Callable[[str], str] | None,
    store=None,  # noqa: ANN001 - 入口の守り（storage_guard）の保管庫。②③はメモリの保管庫（OS の確認が出ない）。①は None
) -> int:
    """credentials list / check / add / set-password / remove。add・set-password・remove は、標準入力と標準出力の両方が端末のときだけ。
    資格情報の部品と keyring は、ここで（このサブコマンドを使うときに）読み込む。秘密を受ける引数・環境変数・パイプの口は無い。"""
    from commandpilot.cli import credentials_cmd

    source = stdin if stdin is not None else sys.stdin
    return credentials_cmd.run(
        args, resolve_locations(environ=environ), out, err, stdin=source,
        stdin_is_tty=_is_tty(source), stdout_is_tty=_is_tty(out),
        secret_prompt=secret_prompt if secret_prompt is not None else credentials_cmd.default_secret_prompt, store=store)


def _config(
    args: argparse.Namespace,
    environ: Mapping[str, str] | None,
    out: TextIO,
    err: TextIO,
    stdin: TextIO | None,
    secret_prompt: Callable[[str], str] | None,
) -> int:
    """config export / import（REQ-32）。書き出しと取り込みは、標準入力と標準出力の両方が端末のときだけ（取り込みの --dry-run は、暗号化していないファイルなら端末なしでも）。
    取り込みの部品と保管庫は、ここで（このサブコマンドを使うときに）読み込む。合言葉を受ける引数・環境変数・パイプの口は無い。"""
    from commandpilot.cli import config_cmd

    source = stdin if stdin is not None else sys.stdin
    prompt = secret_prompt if secret_prompt is not None else config_cmd.default_secret_prompt
    command = args.config_command
    if command in ("show", "set", "adopt", "revert", "rule-override"):  # REQ-34：設定の窓の操作（画面と同じ中核の口）。rule-override は REQ-84
        return _config_settings(args, environ, out, err, stdin, secret_prompt)
    guard = None
    if command != "mode":  # config mode は、モードを見る・変える口なので、モードの扱いは中で決める
        kind = "write" if command == "import" and not args.dry_run else "read"
        guard = _enter(kind, environ, out, err, stdin, secret_prompt)
        if guard.code is not None:
            return guard.code
    try:
        return config_cmd.run(
            args, resolve_locations(environ=environ), out, err, stdin=source,
            stdin_is_tty=_is_tty(source), stdout_is_tty=_is_tty(out), secret_prompt=prompt,
            store=guard.store if guard is not None else None, in_memory=guard is not None and guard.session is not None)
    finally:
        if guard is not None:
            guard.close()


def _config_settings(args: argparse.Namespace, environ: Mapping[str, str] | None, out: TextIO, err: TextIO,
                     stdin: TextIO | None, secret_prompt: Callable[[str], str] | None) -> int:
    """config show・set・adopt・revert（REQ-34）。show は読むだけ。set・adopt・revert は手元の設定を書くので、覚え方が②③のときは断る。"""
    from commandpilot.cli import settings_cmd

    guard = _enter("read" if args.config_command == "show" else "write", environ, out, err, stdin, secret_prompt)
    if guard.code is not None:
        return guard.code
    try:
        return settings_cmd.run(args, resolve_locations(environ=environ), out, err, term=_terminal(out, err, stdin, secret_prompt))
    finally:
        guard.close()


def _commands_edit(args: argparse.Namespace, environ: Mapping[str, str] | None, out: TextIO, err: TextIO,
                   stdin: TextIO | None, secret_prompt: Callable[[str], str] | None) -> int:
    """commands add・edit・remove（REQ-34。TTY は要らない。機器へは何も送らない）。"""
    from commandpilot.cli import commands_edit_cmd

    guard = _enter("write", environ, out, err, stdin, secret_prompt)
    if guard.code is not None:
        return guard.code
    try:
        return commands_edit_cmd.run(args, resolve_locations(environ=environ), out, err)
    finally:
        guard.close()


def _hostkeys(args: argparse.Namespace, environ: Mapping[str, str] | None, out: TextIO, err: TextIO,
              stdin: TextIO | None, secret_prompt: Callable[[str], str] | None) -> int:
    """hostkeys list・accept・replace・remove（REQ-34）。list は読むだけ。ほかは人が TTY で確かめたときだけ書く（TTY でなければ、つながずに断る）。"""
    from commandpilot.cli import hostkeys_cmd

    guard = _enter("read" if args.hostkeys_command == "list" else "write", environ, out, err, stdin, secret_prompt)
    if guard.code is not None:
        return guard.code
    try:
        return hostkeys_cmd.run(args, resolve_locations(environ=environ), out, err,
                                term=_terminal(out, err, stdin, secret_prompt), store=guard.store)
    finally:
        guard.close()


def _flow(args: argparse.Namespace, environ: Mapping[str, str] | None, out: TextIO, err: TextIO, stdin: TextIO | None,
          secret_prompt: Callable[[str], str] | None, human: HumanPort | None, hooks: Any) -> int:
    """flow run investigate（REQ-38）。機器へ送るのは送信ゲートだけ。承認は人に聞く口（TTY のときだけキーボード）からだけ。"""
    from commandpilot.cli import flow_cmd

    guard = _enter("read", environ, out, err, stdin, secret_prompt)
    if guard.code is not None:
        return guard.code
    try:
        return flow_cmd.run(args, resolve_locations(environ=environ), environ, out, err, stdin=stdin if stdin is not None else sys.stdin,
                            term=_terminal(out, err, stdin, secret_prompt), human=human, hooks=hooks, store=guard.store)
    finally:
        guard.close()


def _serial(args: argparse.Namespace, out: TextIO, err: TextIO) -> int:
    """serial ports。ポートを開かず、何も送らない（一覧を読むだけ）。0 出した／1 一覧を読めなかった。"""
    # 端末の部品（paramiko も読む）は、このコマンドを使うときだけ読み込む。呼ぶのは一覧の処理だけで、送信の口には触れない
    from commandpilot.terminal.link import SerialPortListError, list_serial_ports

    try:
        ports = list_serial_ports()
    except SerialPortListError as exc:
        print(exc, file=err)
        return int(ExitCode.ANOMALY)
    print(render_serial.render_ports_json(ports) if args.json else render_serial.render_ports(ports), file=out)
    return int(ExitCode.OK)


def _audit(args: argparse.Namespace, environ: Mapping[str, str] | None, out: TextIO, err: TextIO) -> int:
    """audit verify / audit list。監査ログは読むだけ（書く口は呼ばない）。
    verify：0 鎖が続いている（ファイルが無いときも）／1 切れている・読めない。list：0 出した／1 読めない行があった・読めない／2 引数の誤り。"""
    # 監査ログの部品は、このサブコマンドを使うときだけ読み込む
    from commandpilot.safety.audit import AUDIT_KINDS, AuditError, read_audit_log, verify_audit_log

    path = audit_log_path(resolve_locations(environ=environ))
    if args.audit_command == "verify":
        try:
            if not path.exists():
                print(render_audit.render_verify_json(None, path) if args.json else render_audit.render_verify_missing(path), file=out)
                return int(ExitCode.OK)
            result = verify_audit_log(path)
        except AuditError as exc:
            print(render_audit.render_verify_failed_json(path, str(exc)) if args.json else exc, file=out if args.json else err)
            return int(ExitCode.ANOMALY)
        print(render_audit.render_verify_json(result, path) if args.json else render_audit.render_verify(result, path), file=out)
        return int(ExitCode.OK if result.status == "ok" else ExitCode.ANOMALY)
    if args.kind is not None and args.kind not in AUDIT_KINDS:
        print(f"知らない種類です: {render_audit.safe(args.kind)}（{'・'.join(AUDIT_KINDS)}）", file=err)
        return int(ExitCode.REJECTED)
    if args.last is not None and args.last < 1:
        print("--last は1以上の数にしてください", file=err)
        return int(ExitCode.REJECTED)
    try:
        reading = read_audit_log(path)
    except AuditError as exc:
        print(exc, file=err)
        return int(ExitCode.ANOMALY)
    entries = [entry for entry in reading.entries if args.kind is None or entry.kind == args.kind]
    if args.last is not None:
        entries = entries[-args.last:]
    if args.json:
        print(render_audit.render_list_json(entries, path), file=out)
    elif not path.exists():
        print(render_audit.render_list_missing(path), file=out)
    else:
        print(render_audit.render_list(entries), file=out)
    if reading.unreadable_lines:
        print(render_audit.unreadable_notice(path, reading.unreadable_lines), file=err)
        return int(ExitCode.ANOMALY)
    return int(ExitCode.OK)


def _llm_check(args: argparse.Namespace, environ: Mapping[str, str] | None, out: TextIO, err: TextIO) -> int:
    """llm check：固定の短い問い合わせを1回送る。0 つながった／1 送ったが失敗／2 送らなかった。"""
    if args.llm_command == "key":
        from commandpilot.cli import llm_key_cmd

        return llm_key_cmd.run(args, resolve_locations(environ=environ), out, err)
    result = run_llm_check(resolve_locations(environ=environ), args.profile, environ=environ)
    print(render.render_llm_check_json(result) if args.json else render.render_llm_check(result), file=out)
    notice = render.llm_check_notice(result)  # 失敗の知らせと、料金を数えない接続（custom）の知らせ
    if notice:
        print(notice, file=err)
    return result.exit_code


def main(
    argv: Sequence[str] | None = None,
    *,
    environ: Mapping[str, str] | None = None,
    stdout: TextIO | None = None,
    stderr: TextIO | None = None,
    part_places: PartPlaces | None = None,
    human: HumanPort | None = None,
    stdin: TextIO | None = None,
    secret_prompt: Callable[[str], str] | None = None,
    stdin_watch_factory: Callable[[Any], Any] | None = None,
    flow_hooks: Any = None,
) -> int:
    """終了コードを返す。``environ``・``stdout``・``stderr``・``part_places``（部品・断片・versions.lock の置き場所）・
    ``human``（上限に来たときに人に聞く口）は差し替え用。

    part_places・human は CLI の公開の引数にはしない（利用者やデバッグ中の LLM が、任意のフォルダの part.py を動かしたり、
    人の答えを引数から通したりできないように）。human を渡さないときは、標準入力と標準出力の両方が端末のときだけ人に聞く。
    stdin・secret_prompt（伏せて読む関数。既定は getpass）も差し替え用で、credentials の人の入力のテストだけが使う（CLI の引数にはしない）。
    pilot-call の records-* は、stdin を「止める合図（閉じられたか）」の見張り役に渡す。stdin_watch_factory（stdin → 見張り役）は
    テストが見張り役を取り出して待つための差し替え用（CLI の引数にはしない）。
    """
    out = stdout if stdout is not None else sys.stdout
    err = stderr if stderr is not None else sys.stderr
    args_list = list(sys.argv[1:] if argv is None else argv)
    parser = _build_parser()
    try:
        try:
            args = parser.parse_args(args_list)
            if args.version and args.command:
                raise _UsageError("--version はコマンドと一緒に指定できません")
            if not args.version and not args.command:
                raise _UsageError(f"コマンドを指定してください\n{parser.format_usage()}")
            if args.command == "llm" and not args.llm_command:
                raise _UsageError(f"llm のサブコマンドを指定してください（check・key・usage）\n{parser.format_usage()}")
            if args.command == "llm" and args.llm_command == "usage" and not args.llm_usage_command:
                raise _UsageError(f"llm usage のサブコマンドを指定してください（list・settle・release）\n{parser.format_usage()}")
            if args.command == "llm" and args.llm_command == "key" and not args.llm_key_command:
                raise _UsageError(f"llm key のサブコマンドを指定してください（check）\n{parser.format_usage()}")
            if args.command == "part" and not args.part_command:
                raise _UsageError(f"part のサブコマンドを指定してください（run・eval・list）\n{parser.format_usage()}")
            if args.command == "devices" and not args.devices_command:
                raise _UsageError(
                    "devices のサブコマンドを指定してください"
                    f"（list・import・template・add・edit・remove・copy・move・folder・folder-settings・login-prompts）\n{parser.format_usage()}")
            if args.command == "credentials" and not args.credentials_command:
                raise _UsageError(
                    f"credentials のサブコマンドを指定してください（list・check・add・set-password・remove）\n{parser.format_usage()}")
            if args.command == "config" and not args.config_command:
                raise _UsageError(
                    f"config のサブコマンドを指定してください（export・import・mode・show・set・adopt・revert・rule-override）\n{parser.format_usage()}")
            if args.command == "commands" and not args.commands_command:
                raise _UsageError(f"commands のサブコマンドを指定してください（list・add・edit・remove）\n{parser.format_usage()}")
            if args.command == "hostkeys" and not args.hostkeys_command:
                raise _UsageError(f"hostkeys のサブコマンドを指定してください（list・accept・replace・remove）\n{parser.format_usage()}")
            if args.command == "serial" and not args.serial_command:
                raise _UsageError(f"serial のサブコマンドを指定してください（ports）\n{parser.format_usage()}")
            if args.command == "audit" and not args.audit_command:
                raise _UsageError(f"audit のサブコマンドを指定してください（verify・list）\n{parser.format_usage()}")
            if args.command == "rules" and not args.rules_command:
                raise _UsageError(f"rules のサブコマンドを指定してください（check・overrides）\n{parser.format_usage()}")
            if args.command == "flow" and not args.flow_command:
                raise _UsageError(f"flow のサブコマンドを指定してください（run）\n{parser.format_usage()}")
            if args.command == "flow" and not args.flow_name:
                raise _UsageError(f"flow run の流れを指定してください（investigate）\n{parser.format_usage()}")
            if args.command == "pilot-call" and not args.pilot_command:
                raise _UsageError(f"pilot-call のサブコマンドを指定してください（capabilities・records-list・records-export・records-delete・records-import）\n{parser.format_usage()}")
            if args.command == "attach" and not args.attach_command:
                raise _UsageError(f"attach のサブコマンドを指定してください（search）\n{parser.format_usage()}")
            if args.command == "attach" and not args.search_command:
                raise _UsageError(f"attach search の操作を指定してください（cases・index・query）\n{parser.format_usage()}")
            if args.command == "logs" and not args.logs_command:
                raise _UsageError(f"logs のサブコマンドを指定してください（investigate）\n{parser.format_usage()}")
        except _UsageError as exc:
            print(exc, file=err)
            if args_list[:1] == ["pilot-call"]:  # 他のソフトから呼ばれる入口は、標準出力にも error の1行を出す
                pilot_call_cmd.usage_error(out, str(exc), args_list)
            return int(ExitCode.REJECTED)
        except SystemExit as exc:  # --help
            return int(exc.code or 0)

        if args.version:
            print(render.render_version_json() if args.json else render.render_version(), file=out)
            return int(ExitCode.OK)

        if args.command == "llm" and args.llm_command == "usage":
            from commandpilot.cli import llm_usage_cmd

            return llm_usage_cmd.run(args, resolve_locations(environ=environ), out, err,
                                     term=_terminal(out, err, stdin, secret_prompt))
        if args.command == "llm":
            return _llm_check(args, environ, out, err)
        if args.command == "part":
            return _part(args, environ, out, err, part_places)
        if args.command == "hostkeys":
            return _hostkeys(args, environ, out, err, stdin, secret_prompt)
        if args.command == "devices" and args.devices_command not in ("list", "import", "template"):
            return _devices_edit(args, environ, out, err, stdin, secret_prompt)
        if args.command == "commands" and args.commands_command != "list":
            return _commands_edit(args, environ, out, err, stdin, secret_prompt)
        if args.command == "devices":
            guard = _enter("read" if args.devices_command in ("list", "template") else "write", environ, out, err, stdin, secret_prompt)
            if guard.code is not None:
                return guard.code
            try:
                if args.devices_command == "template":
                    return _devices_template(args, environ, out, err)
                return _devices(args, environ, out, err)
            finally:
                guard.close()
        if args.command == "credentials":
            guard = _enter("read" if args.credentials_command in ("list", "check") else "write", environ, out, err, stdin, secret_prompt)
            if guard.code is not None:
                return guard.code
            try:
                return _credentials(args, environ, out, err, stdin, secret_prompt, guard.store)
            finally:
                guard.close()
        if args.command == "config":
            return _config(args, environ, out, err, stdin, secret_prompt)
        if args.command == "commands":
            guard = _enter("read", environ, out, err, stdin, secret_prompt)
            if guard.code is not None:
                return guard.code
            try:
                return _commands(args, environ, out, err)
            finally:
                guard.close()
        if args.command == "rules":
            return _rules(args, environ, out, err)
        if args.command == "serial":
            return _serial(args, out, err)
        if args.command == "audit":
            return _audit(args, environ, out, err)
        if args.command == "attach":
            from commandpilot.cli import attach_cmd  # noqa: PLC0415 - 案件資料の検索を使うときだけ読み込む

            return attach_cmd.run(args, resolve_locations(environ=environ), out, err)
        if args.command == "logs":
            return _logs(args, environ, out, err, part_places, human)
        if args.command == "flow":
            return _flow(args, environ, out, err, stdin, secret_prompt, human, flow_hooks)
        if args.command == "pilot-call":
            return pilot_call_cmd.run(args, environ, out, err, stdin=stdin, watch_factory=stdin_watch_factory)

        result = run_selfcheck(resolve_locations(environ=environ))
        print(
            render.render_selfcheck_json(result) if args.json else render.render_selfcheck(result),
            file=out,
        )
        if not result.ok:
            print("使えない項目があります", file=err)
        return int(ExitCode.OK if result.ok else ExitCode.ANOMALY)
    except KeyboardInterrupt:
        print("中断しました", file=err)
        return int(ExitCode.INTERRUPTED)
    except Exception as exc:  # noqa: BLE001 - 思わぬ例外。Python のトレースバック（パス・値を含み得る）は出さず、型の名前だけを出す
        print(f"内部エラーが起きました（{type(exc).__name__}）", file=err)
        return int(ExitCode.REJECTED)  # 内部の誤り用の終了コードは表に無い。1（異常を見つけた）とは重ならない2で終える（pilot-call の内部エラーと同じ）


if __name__ == "__main__":
    sys.exit(main())
