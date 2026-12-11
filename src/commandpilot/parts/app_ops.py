"""AI の欄から頼めるアプリの操作の一覧（REQ-96。ADR-0046 決定1・2）。**操作の名前・値の型・区分・画面に出す文は、この表の1か所だけ**。

部品（``parts/app_action``）と、画面の側（``flows/app_action.py``・``gui/app_actions.py``）の両方が、この表を読む。部品の層の外にも読まれるが、
標準ライブラリと pydantic しか使わない（端末・作業記録・安全の処理は知らない）。区分 C・D（REQ-97・98）は、この表に行を足すだけで済む作りにする。

- 区分：A＝すぐ行う、B＝接続（頼まれた台数と候補で、確認なしでつなぐか、チェックの一覧で人に選んでもらう）、C＝見せてから行う、D＝画面を開くだけ。
  REQ-96 で入れたのは A と B の9つ。REQ-97 で区分 C の2つ（``register_devices`` 機器の一括登録・``undo_registration`` 直前の登録を戻す）を足した。
  REQ-98 で区分 C の8つ（機器の編集・複製・移動・削除、フォルダの作成・名前変更・移動・削除）を足した。``undo_registration`` の意味は「直前の AI からの機器一覧の変更を戻す」に広げた（名前は変えない）。
  REQ-99 で区分 C の5つ（登録コマンドの追加・編集、表示、接続の既定値、ログの既定）と、区分 D の ``open_screen``（決まった画面を開くだけ。押す場所の文はこの表の ``SCREENS`` が持つ）と、
  区分 A の ``usage_question``（CommandPilot の使い方の質問。答えは別の部品 ``usage_answer``）を足した。パスワード・鍵・フォルダの LLM の許可・承認の設定を変える頼みは、
  値を持つ操作にせず、区分 D（画面を開いて押す場所を案内する）にする
- 操作の型（``AppAction``）は、この表の名前と値しか受けない：知らない操作名・知らない欄・型の違う値（真偽値など）・その操作に要らない欄に値があるもの・
  必要な値が無いものは、型の不一致（関所が1回だけ直させ、それでも合わなければ「失敗」）。機器・タブは、AI に渡した一覧の番号（1から）で選ばせる
  （番号が今の一覧にあるかは、部品の中と、行う直前に、コードが確かめ直す）
- LLM に求める答えは、操作1つを ``{"op": 名前, "values": [{"key": 欄の名前, "value": 文字}, …]}`` で返させる（REQ-104。``ReplyAction``）。値はいつも文字で、数・番号の並びは
  コードが文字から読む（読めなければ型の不一致）。使わない欄は組を入れない。こうすると、欄や操作を足しても、API に渡す型は大きくならない
- 1回に返せる操作は ``MAX_ACTIONS``（5つ）まで。順番どおり行う。この上限は、LLM に渡す型の定義（JSON Schema）には書かない
  （Anthropic の API の型を渡す機能は件数の上限 maxItems を受け付けず、400 のエラーになるため。intake の完了の条件と同じ）
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Final, Literal

from pydantic import BaseModel, ConfigDict, PrivateAttr, StrictFloat, StrictInt, ValidationError, model_validator

CATEGORY_A: Final = "A"  # すぐ行う。行ったことを会話に出す
CATEGORY_B: Final = "B"  # 接続。1台を頼まれて候補も1台ならすぐつなぐ。それ以外はチェックの一覧を出し、人が押してからつなぐ
CATEGORY_C: Final = "C"  # 見せてから行う（REQ-97）
CATEGORY_D: Final = "D"  # 画面を開くだけ（REQ-98）
CATEGORIES: Final = (CATEGORY_A, CATEGORY_B, CATEGORY_C, CATEGORY_D)

MAX_ACTIONS: Final = 5  # Claude の判断（決定者に未確認）：1回の依頼で返せる操作の数
MAX_DEVICES: Final = 200  # Claude の判断（決定者に未確認）：AI に渡す機器の一覧の台数の上限
MAX_FOLDERS: Final = 200  # REQ-98（Claude の判断）：AI に渡すフォルダの一覧の数の上限
MAX_QUERY_CHARS: Final = 100  # 機器一覧の絞り込みの言葉の長さ
MAX_NAME_CHARS: Final = 200  # ログの新しい名前の長さ
MAX_DIRECTORY_CHARS: Final = 500  # ログの保存先の長さ
# REQ-99（Claude の判断。決定者に未確認）：登録コマンドの名前・説明・中身の上限は、画面の登録コマンドと同じ（settings/registered/model.py）
MAX_COMMAND_NAME_CHARS: Final = 64
MAX_COMMAND_DESCRIPTION_CHARS: Final = 200
MAX_COMMAND_BODY_LINES: Final = 200
MAX_COMMAND_BODY_CHARS: Final = 20_000

# 操作の名前
SWITCH_TAB: Final = "switch_tab"
FILTER_DEVICES: Final = "filter_devices"
LOG_PAUSE: Final = "log_pause"
LOG_RESUME: Final = "log_resume"
LOG_SWITCH: Final = "log_switch"
LOG_SHOW: Final = "log_show"
LOG_OPEN_FOLDER: Final = "log_open_folder"
CONNECT: Final = "connect"
RECONNECT: Final = "reconnect"
OPEN_AGAIN: Final = "open_again"
REGISTER_DEVICES: Final = "register_devices"  # REQ-97（区分 C）
UNDO_REGISTRATION: Final = "undo_registration"  # REQ-97（区分 C）。REQ-98 で「直前の AI からの機器一覧の変更を戻す」に意味を広げた
# REQ-98（区分 C）：今ある機器・フォルダの変更。名前は Claude の判断（決定者に未確認）
EDIT_DEVICE: Final = "edit_device"
DUPLICATE_DEVICE: Final = "duplicate_device"
MOVE_DEVICES: Final = "move_devices"
DELETE_DEVICES: Final = "delete_devices"
ADD_FOLDER: Final = "add_folder"
RENAME_FOLDER: Final = "rename_folder"
MOVE_FOLDER: Final = "move_folder"
DELETE_FOLDER: Final = "delete_folder"
# REQ-99：登録コマンド・表示・接続とログの既定値（区分 C）、画面を開く（区分 D）、使い方の質問（区分 A）。名前は Claude の判断（決定者に未確認）
ADD_COMMAND: Final = "add_command"
EDIT_COMMAND: Final = "edit_command"
SET_DISPLAY: Final = "set_display"
SET_CONNECT_DEFAULTS: Final = "set_connect_defaults"
SET_LOG_DEFAULTS: Final = "set_log_defaults"
OPEN_SCREEN: Final = "open_screen"
USAGE_QUESTION: Final = "usage_question"

# 値の欄の名前
FIELD_TAB: Final = "tab"
FIELD_QUERY: Final = "query"
FIELD_NAME: Final = "name"
FIELD_DIRECTORY: Final = "directory"
FIELD_DEVICES: Final = "devices"
FIELD_COUNT: Final = "count"
# REQ-98：機器の新しい値と、フォルダの選び方。新しい値（名前・ホスト・ポート・ユーザー名・認証情報の名前・フォルダの名前）は、利用者が依頼の文に書いた文字そのままだけを使う
# （コードが確かめる。ADR-0046 決定1）。パスワード・鍵の欄は無い（区分 D）。フォルダは、AI に渡したフォルダの一覧の番号か、依頼の文に書かれた名前で選ぶ
FIELD_NEW_NAME: Final = "new_name"
FIELD_HOST: Final = "host"
FIELD_PORT: Final = "port"
FIELD_KIND: Final = "kind"
FIELD_PLATFORM: Final = "platform"
FIELD_USERNAME: Final = "username"
FIELD_CREDENTIAL: Final = "credential"
FIELD_FOLDER: Final = "folder"
FIELD_FOLDER_NAME: Final = "folder_name"
FIELD_TO_FOLDER: Final = "to_folder"
FIELD_TO_FOLDER_NAME: Final = "to_folder_name"
# REQ-99：登録コマンド（中身 body は、利用者が依頼の文に書いた文字そのままだけ。コードが確かめる）・表示・接続の既定値・ログの既定・開く画面
FIELD_COMMAND: Final = "command"
FIELD_DESCRIPTION: Final = "description"
FIELD_BODY: Final = "body"
FIELD_MODE: Final = "mode"
FIELD_WAIT_SECONDS: Final = "wait_seconds"
FIELD_FONT_FAMILY: Final = "font_family"
FIELD_FONT_SIZE: Final = "font_size"
FIELD_COLOR_SCHEME: Final = "color_scheme"
FIELD_ENCODING: Final = "encoding"
FIELD_ENTER: Final = "enter"
FIELD_BACKSPACE: Final = "backspace"
FIELD_NAME_FORMAT: Final = "name_format"
FIELD_SCREEN: Final = "screen"

KIND_VALUES: Final = ("ssh", "telnet", "serial")
PLATFORM_VALUES: Final = ("linux", "cisco-ios")
EDIT_VALUE_FIELDS: Final = (FIELD_NEW_NAME, FIELD_HOST, FIELD_PORT, FIELD_KIND, FIELD_PLATFORM, FIELD_USERNAME, FIELD_CREDENTIAL)  # 機器の編集で変えられる値（フォルダは移動で変える）
TEXT_FIELDS: Final = (FIELD_NEW_NAME, FIELD_HOST, FIELD_USERNAME, FIELD_CREDENTIAL, FIELD_FOLDER_NAME, FIELD_TO_FOLDER_NAME,
                      FIELD_COMMAND, FIELD_FONT_FAMILY, FIELD_NAME_FORMAT)  # REQ-99：command・font_family・name_format も、短い1行の文字
MODE_VALUES: Final = ("prompt", "wait", "continuous")  # 登録コマンドの送り方（settings/registered/model.py の MODES と同じ。試験で見張る）
COLOR_SCHEME_VALUES: Final = ("dark", "light")
ENCODING_VALUES: Final = ("utf-8", "shift_jis", "euc-jp")  # settings/config.py の CONNECT_ENCODINGS と同じ（試験で見張る）
ENTER_VALUES: Final = ("CR", "LF", "CRLF")
BACKSPACE_VALUES: Final = ("DEL", "BS")
DISPLAY_VALUE_FIELDS: Final = (FIELD_FONT_FAMILY, FIELD_FONT_SIZE, FIELD_COLOR_SCHEME)
CONNECT_VALUE_FIELDS: Final = (FIELD_ENCODING, FIELD_ENTER, FIELD_BACKSPACE)
LOG_VALUE_FIELDS: Final = (FIELD_NAME_FORMAT, FIELD_DIRECTORY)
COMMAND_EDIT_FIELDS: Final = (FIELD_NEW_NAME, FIELD_DESCRIPTION, FIELD_BODY, FIELD_MODE, FIELD_WAIT_SECONDS)  # 登録コマンドの編集で変えられる値

COUNT_ONE: Final = "one"  # 頼まれたのが1台
COUNT_MANY: Final = "many"  # 頼まれたのが複数（「コアスイッチ全部」「東京の機器に」「SW1 と SW2 に」）


@dataclass(frozen=True)
class OpSpec:
    """操作1つの決まり。fields は、この操作が持てる値の欄（これ以外の欄に値があれば型の不一致）。required は、無ければ型の不一致になる欄。
    line は、行ったあとに会話に出す文（``{device}`` などの名前を ``line_of`` が埋める）。meaning は、指示文・画面の説明に使う短い文。"""

    name: str
    category: str
    fields: tuple[str, ...]
    required: tuple[str, ...]
    line: str
    meaning: str


OPS: Final[dict[str, OpSpec]] = {
    spec.name: spec
    for spec in (
        OpSpec(SWITCH_TAB, CATEGORY_A, (FIELD_TAB,), (FIELD_TAB,), "{device} のタブに切り替えました", "タブの切り替え"),
        OpSpec(FILTER_DEVICES, CATEGORY_A, (FIELD_QUERY,), (FIELD_QUERY,), "機器一覧を「{query}」で絞り込みました", "機器一覧の絞り込み（言葉）"),
        OpSpec(LOG_PAUSE, CATEGORY_A, (FIELD_TAB,), (), "{device} の端末ログを一時停止しました", "ログの一時停止（タブを省くと今のタブ）"),
        OpSpec(LOG_RESUME, CATEGORY_A, (FIELD_TAB,), (), "{device} の端末ログを再開しました", "ログの再開（タブを省くと今のタブ）"),
        OpSpec(LOG_SWITCH, CATEGORY_A, (FIELD_TAB, FIELD_NAME, FIELD_DIRECTORY), (),
               "{device} の端末ログを切り替えました（{file}）",
               "ログの切り替え（止める → 新しい名前で再開。タブ・名前・保存先は省ける。名前を省くと今の形式、保存先を省くと今の場所）"),
        OpSpec(LOG_SHOW, CATEGORY_A, (FIELD_TAB,), (FIELD_TAB,), "{device} のログファイルを開きました", "ログを表示"),
        OpSpec(LOG_OPEN_FOLDER, CATEGORY_A, (FIELD_TAB,), (FIELD_TAB,), "{device} のログフォルダを開きました", "ログフォルダを開く"),
        OpSpec(CONNECT, CATEGORY_B, (FIELD_DEVICES, FIELD_COUNT), (FIELD_COUNT,), "{device} に接続しました", "登録済みの機器に接続（機器の番号の並びと、頼まれた台数）"),
        OpSpec(RECONNECT, CATEGORY_B, (FIELD_TAB,), (FIELD_TAB,), "{device} に再接続しました", "再接続"),
        OpSpec(OPEN_AGAIN, CATEGORY_B, (FIELD_TAB,), (FIELD_TAB,), "{device} をもう1つのタブで開きました", "同じ機器をもう1つのタブで開く"),
        # REQ-97：区分 C（見せてから行う）。値の欄は持たない（一覧の中身・フォルダの分け方などは、部品 device_list が読み方として返す）
        OpSpec(REGISTER_DEVICES, CATEGORY_C, (), (), "{count} 台を登録しました",
               "機器の一括登録（添付した・貼り付けた機器の一覧を、CommandPilot の機器一覧に登録する。「登録して」「東京と大阪でフォルダを分けて登録して」など。登録の案を人が表で確かめてから登録する）"),
        OpSpec(UNDO_REGISTRATION, CATEGORY_C, (), (), "さっきの変更を戻しました",
               "直前の AI からの機器一覧の変更（登録・編集・複製・移動・削除・フォルダの操作のどれか1回）を戻す（「さっきの登録を戻して」「さっきの変更を戻して」。戻す物を人が確かめてから戻す）"),
        # REQ-98：今ある機器・フォルダの変更。変わる所を表で見せ、人が［実行］を押してから行う
        OpSpec(EDIT_DEVICE, CATEGORY_C,
               (FIELD_DEVICES, FIELD_COUNT, FIELD_NEW_NAME, FIELD_HOST, FIELD_PORT, FIELD_KIND, FIELD_PLATFORM, FIELD_USERNAME, FIELD_CREDENTIAL),
               (FIELD_DEVICES, FIELD_COUNT), "{count} 台を編集しました",
               "機器の編集（機器の番号の並びと、頼まれた台数。変える値だけを入れる：new_name 新しい名前・host ホスト・port ポート・kind 接続方式 ssh/telnet/serial・platform 機種 linux/cisco-ios・"
               "username ユーザー名・credential 認証情報の名前。新しい値は依頼の文に書かれた文字そのままだけ。フォルダを変える頼みは move_devices。パスワード・鍵は変えられない）"),
        OpSpec(DUPLICATE_DEVICE, CATEGORY_C, (FIELD_DEVICES, FIELD_NEW_NAME, FIELD_HOST), (FIELD_DEVICES, FIELD_NEW_NAME), "{count} 台を複製しました",
               "機器の複製（元の機器の番号1つ・new_name 新しい機器の名前（依頼の文に書かれたもの）・host 新しいホスト（頼まれたときだけ。依頼の文に書かれたもの））"),
        OpSpec(MOVE_DEVICES, CATEGORY_C, (FIELD_DEVICES, FIELD_COUNT, FIELD_FOLDER, FIELD_FOLDER_NAME), (FIELD_DEVICES, FIELD_COUNT), "{count} 台を移動しました",
               "機器を別のフォルダへ移す（機器の番号の並びと、頼まれた台数。移す先は folder＝「フォルダの一覧」の番号か、folder_name＝依頼の文に書かれたフォルダの名前のどちらか1つ）"),
        OpSpec(DELETE_DEVICES, CATEGORY_C, (FIELD_DEVICES, FIELD_COUNT), (FIELD_DEVICES, FIELD_COUNT), "{count} 台を削除しました",
               "機器一覧から機器を削除する（機器の番号の並びと、頼まれた台数）"),
        OpSpec(ADD_FOLDER, CATEGORY_C, (FIELD_FOLDER, FIELD_FOLDER_NAME, FIELD_NEW_NAME), (FIELD_NEW_NAME,), "フォルダを作成しました",
               "フォルダの作成（new_name 新しいフォルダの名前（依頼の文に書かれたもの）。親のフォルダは folder か folder_name。省くと最上位）"),
        OpSpec(RENAME_FOLDER, CATEGORY_C, (FIELD_FOLDER, FIELD_FOLDER_NAME, FIELD_NEW_NAME), (FIELD_NEW_NAME,), "フォルダの名前を変更しました",
               "フォルダの名前の変更（対象は folder か folder_name のどちらか1つ。new_name 新しい名前（依頼の文に書かれたもの））"),
        OpSpec(MOVE_FOLDER, CATEGORY_C, (FIELD_FOLDER, FIELD_FOLDER_NAME, FIELD_TO_FOLDER, FIELD_TO_FOLDER_NAME), (), "フォルダを移動しました",
               "フォルダを別のフォルダの中へ移す（動かすフォルダは folder か folder_name のどちらか1つ。移す先は to_folder か to_folder_name。省くと最上位）"),
        OpSpec(DELETE_FOLDER, CATEGORY_C, (FIELD_FOLDER, FIELD_FOLDER_NAME), (), "フォルダを削除しました",
               "フォルダの削除（対象は folder か folder_name のどちらか1つ。中に機器・フォルダがあれば、それも一緒に消える。人が表で確かめてから行う）"),
        # REQ-99：登録コマンド・表示・接続とログの既定値（区分 C。設定の変更は、表で見せ、人が［実行］を押してから保存する。戻せない）
        OpSpec(ADD_COMMAND, CATEGORY_C,
               (FIELD_NEW_NAME, FIELD_DESCRIPTION, FIELD_BODY, FIELD_MODE, FIELD_WAIT_SECONDS, FIELD_FOLDER, FIELD_FOLDER_NAME),
               (FIELD_NEW_NAME, FIELD_BODY), "登録コマンドを追加しました",
               "登録コマンドの追加（機器へ送る定型のコマンドを、CommandPilot の登録コマンドに足す。「show run を送る登録コマンドを作って」。new_name 登録コマンドの名前（短く付けてよい）・"
               "description 説明（短く。省けば空）・body 機器へ送る中身（**依頼の文に書かれた文字をそのまま**。あなたは機器へ送る文を作らない。補ったり、書き換えたりしない。複数行は依頼の行をそのままの順で）・"
               "mode 送り方 prompt/wait/continuous（依頼に書かれたときだけ。省けば入れない）・wait_seconds 待つ秒数（依頼に書かれたときだけ）。置き場所は folder＝「フォルダの一覧」の番号か、"
               "folder_name＝依頼の文に書かれたフォルダの名前（どちらか1つ。両方入れなければ全体）。使える変数は {{device}}・{{host}} だけ。人が表で確かめてから追加する）"),
        OpSpec(EDIT_COMMAND, CATEGORY_C, (FIELD_COMMAND, FIELD_NEW_NAME, FIELD_DESCRIPTION, FIELD_BODY, FIELD_MODE, FIELD_WAIT_SECONDS), (FIELD_COMMAND,),
               "登録コマンドを編集しました",
               "登録コマンドの編集（command 今の登録コマンドの名前（依頼の文に書かれたもの）。変える値だけを入れる：new_name 新しい名前・description 説明・body 中身（依頼の文に書かれた文字そのまま）・"
               "mode・wait_seconds。置き場所は変えられない）"),
        OpSpec(SET_DISPLAY, CATEGORY_C, (FIELD_FONT_FAMILY, FIELD_FONT_SIZE, FIELD_COLOR_SCHEME), (), "表示を変更しました",
               "表示の変更（「文字を 16 にして」「明るい配色にして」。変える値だけを入れる：font_family フォントの名前（依頼の文に書かれたもの）・font_size 文字の大きさ（整数。8〜48）・"
               "color_scheme 配色 dark（暗い）か light（明るい）。人が表で確かめてから保存する）"),
        OpSpec(SET_CONNECT_DEFAULTS, CATEGORY_C, (FIELD_ENCODING, FIELD_ENTER, FIELD_BACKSPACE), (), "接続の既定値を変更しました",
               "接続の既定値の変更（次の新しい機器・次の接続の初めの値。「改行を CRLF にして」。変える値だけを入れる：encoding 文字コード utf-8/shift_jis/euc-jp・enter 改行 CR/LF/CRLF・backspace DEL/BS）。"
               "ポート・接続方式・ユーザー名の既定は無い（cannot）。古い SSH の方式の既定は、open_screen（legacy_ssh）"),
        OpSpec(SET_LOG_DEFAULTS, CATEGORY_C, (FIELD_NAME_FORMAT, FIELD_DIRECTORY), (), "端末ログの既定を変更しました",
               "端末ログの既定の変更（次の接続から効く。変える値だけを入れる：name_format ログのファイル名の形式（strftime の書式と {device}・{host}・{kind} で作る。例「日付_機器名」→ %Y%m%d_{device}。拡張子は付けない）・"
               "directory 保存先（依頼の文に書かれた道そのまま）。今のログを新しい名前に切り替える頼みは log_switch）"),
        # REQ-99：画面を開くだけ（区分 D）。値は何も変えない。開く画面は screen の決まった名前だけ（押す場所の文はコードが持つ）
        OpSpec(OPEN_SCREEN, CATEGORY_D, (FIELD_SCREEN, FIELD_FOLDER, FIELD_FOLDER_NAME), (FIELD_SCREEN,), "{screen} を開きました",
               "画面を開いて、押す場所を案内する（AI は値を変えない：パスワード・API キー・承認・フォルダの LLM の許可・プロファイル・ホストキー・設定の書き出し・保存モード・更新・切断・古い SSH の方式など）。"
               "screen は「画面の一覧」の名前から1つ。フォルダの設定のときだけ、folder（フォルダの一覧の番号）か folder_name（依頼の文に書かれたフォルダの名前）で、どのフォルダかを入れてよい"),
        OpSpec(USAGE_QUESTION, CATEGORY_A, (), (), "使い方の説明をもとに答えました",
               "CommandPilot の使い方の質問（「ログはどこに保存される？」「登録コマンドの {{host}} って何？」。答えは使い方の説明（guide）をもとに、別の処理が作る。値は何も入れない）"),
    )
}


@dataclass(frozen=True)
class ScreenSpec:
    """区分 D で開く画面1つ（REQ-99）。target は画面が開く先（設定のタブの名前・``folder``＝フォルダの設定の窓・``ai_stage``＝AI の欄の承認モード・``none``＝何も開かない）、
    where は会話に出す「どこを押すか」の文（**コードが持つ。AI に作らせない**。押す場所の言い間違いを防ぐ）。［…］の文字は ``index.html`` の実際の文字と同じにする（試験で見張る）。"""

    name: str
    title: str  # 画面の名前（AI へ渡す一覧に出す。``label`` の名は、LLM 側のコードが画面の表示名を読まない決まりの見張りに当たるため使わない）
    target: str
    where: str
    meaning: str


TARGET_FOLDER: Final = "folder"
TARGET_AI_STAGE: Final = "ai_stage"
TARGET_NONE: Final = "none"
SETTINGS_TABS: Final = ("display", "connect", "credentials", "commands", "log", "safety", "ai", "storage", "update")  # 画面が開ける設定のタブの名前（index.html の data-settings-tab）
SCREEN_TARGETS: Final = (*SETTINGS_TABS, TARGET_FOLDER, TARGET_AI_STAGE, TARGET_NONE)

SCREENS: Final[dict[str, ScreenSpec]] = {
    spec.name: spec
    for spec in (
        ScreenSpec("credentials", "機器のパスワード（認証情報）", "credentials",
                   "設定の［認証情報］を開きました。機器のパスワードは、そこで認証情報を選んで変えます。機器を右クリックして［編集］で変えることもできます。AI はパスワードを見ず、変えません",
                   "機器のパスワード・認証情報（「sw1 のパスワードを変えたい」）"),
        ScreenSpec("api_key", "API キー", "ai",
                   "設定の［AI］を開きました。API キーは、プロファイルを選び、キーを入力して［OS の認証情報ストアに保存］を押します。AI は API キーを見ず、入れません",
                   "LLM の API キーの入力（「API キーを入れたい」）"),
        ScreenSpec("approval_mode", "承認モード", "ai_stage",
                   "AI の欄の入力欄の横にある［承認モード］で切り替えます。承認の設定は AI からは変えられません（安全を下げる変更は、確認の画面と監査ログを通ります）",
                   "承認モードの切り替え（「承認モードを変えたい」「承認を減らしたい」）"),
        ScreenSpec("folder_settings", "フォルダの設定", "folder",
                   "機器一覧でフォルダを右クリックして［フォルダの設定（AI・承認）］を開き、LLM の許可・承認必須・ホストキーの自動受け入れを変えます。AI は許可を変えません",
                   "フォルダの LLM の許可・承認必須・常に許可の一覧（「このフォルダで Claude を使えるようにして」。フォルダが分かれば folder か folder_name）"),
        ScreenSpec("default_profile", "既定の LLM プロファイル", "safety",
                   "設定の［安全］を開きました。「全体の既定の LLM プロファイル」で選び、［保存］を押します。AI は変えません",
                   "全体の既定の LLM プロファイル（フォルダの設定が全体の既定に従うときの許可）"),
        ScreenSpec("llm_profiles", "LLM プロファイルの追加・編集", "ai",
                   "設定の［AI］を開きました。プロファイルは［新規作成］で足し、一覧から選んで編集します。AI は変えません",
                   "LLM プロファイルの追加・編集・削除"),
        ScreenSpec("host_keys", "SSH のホストキー", "safety",
                   "SSH のホストキーは、初めて接続するときに出る帯の［ホストキーを登録して接続］で受け入れます。鍵が変わったときの自動受け入れは、設定の［安全］を開きました。AI は受け入れません",
                   "SSH のホストキーの受け入れ・再登録・自動受け入れ"),
        ScreenSpec("storage", "設定の書き出し・取り込み・保存モード", "storage",
                   "設定の［保存モード］を開きました。書き出しは［エクスポート］、取り込みは［インポート］、保存モードの切り替えは［モードを変更］を押します。AI は行いません",
                   "設定の書き出し・取り込み・保存モード（「設定を書き出したい」）"),
        ScreenSpec("update", "アプリの更新", "update",
                   "設定の［更新］を開きました。新しい版の確認と更新は、そこの［更新する］を押します。AI は更新しません",
                   "アプリの更新の確認・実行"),
        ScreenSpec("disconnect", "切断", "none",
                   "切断は、状態の帯の［切断］を押します（上に並ぶセッションのタブの右クリックのメニューにも［切断］があります）。AI は切断しません",
                   "接続の切断（「切断して」。何も開かず、押す所だけを伝える）"),
        ScreenSpec("legacy_ssh", "古い SSH の方式の既定", "connect",
                   "設定の［接続］を開きました。古い SSH の方式を使う既定は、弱い暗号を許す設定なので、そこで人が変えます。AI は変えません",
                   "古い SSH の方式（弱い暗号）を使う既定"),
        ScreenSpec("commands", "登録コマンドの削除・並べ替え", "commands",
                   "設定の［登録コマンド］を開きました。登録コマンドの削除はそこで行います（消すと戻せないため、AI は消しません）",
                   "登録コマンドの削除（AI は消さない。画面で消す）"),
        ScreenSpec("display_keys", "表示・キーのその他の設定", "display",
                   "設定の［表示とキー］を開きました。AI に頼めない表示・キーの設定（貼り付けや右クリックの動き・カーソルなど）は、そこで変えます",
                   "AI に頼めない表示・キーの設定（Ctrl+V・選択でコピー・右クリック貼り付け・カーソル・スクロールの行数など）"),
        ScreenSpec("connect_settings", "接続のその他の設定", "connect",
                   "設定の［接続］を開きました。AI に頼めない接続の設定（切断したときにタブを閉じる・貼り付けの待ち時間など）は、そこで変えます",
                   "AI に頼めない接続の設定（切断でタブを閉じる・窓の大きさの知らせ・貼り付けの待ち時間など）"),
        ScreenSpec("log_settings", "端末ログのその他の設定", "log",
                   "設定の［端末ログ］を開きました。AI に頼めない端末ログの設定（時刻を付ける・ページャの行を除く・色などを除くなど）は、そこで変えます",
                   "AI に頼めない端末ログの設定（時刻・ページャの除外・プレーンテキストなど）"),
    )
}
ScreenName = Literal[
    "credentials", "api_key", "approval_mode", "folder_settings", "default_profile", "llm_profiles", "host_keys", "storage", "update", "disconnect",
    "legacy_ssh", "commands", "display_keys", "connect_settings", "log_settings",
]

# 操作の名前を、型（Literal）で見分ける。REQ-98 は、上の表に行を足して、ここの並びにも名前を足す
OpName = Literal[
    "switch_tab", "filter_devices", "log_pause", "log_resume", "log_switch", "log_show", "log_open_folder", "connect", "reconnect", "open_again",
    "register_devices", "undo_registration",
    "edit_device", "duplicate_device", "move_devices", "delete_devices", "add_folder", "rename_folder", "move_folder", "delete_folder",
    "add_command", "edit_command", "set_display", "set_connect_defaults", "set_log_defaults", "open_screen", "usage_question",
]
_ALL_FIELDS: Final = (FIELD_TAB, FIELD_QUERY, FIELD_NAME, FIELD_DIRECTORY, FIELD_DEVICES, FIELD_COUNT, FIELD_NEW_NAME, FIELD_HOST, FIELD_PORT, FIELD_KIND, FIELD_PLATFORM,
                      FIELD_USERNAME, FIELD_CREDENTIAL, FIELD_FOLDER, FIELD_FOLDER_NAME, FIELD_TO_FOLDER, FIELD_TO_FOLDER_NAME,
                      FIELD_COMMAND, FIELD_DESCRIPTION, FIELD_BODY, FIELD_MODE, FIELD_WAIT_SECONDS, FIELD_FONT_FAMILY, FIELD_FONT_SIZE, FIELD_COLOR_SCHEME,
                      FIELD_ENCODING, FIELD_ENTER, FIELD_BACKSPACE, FIELD_NAME_FORMAT, FIELD_SCREEN)
FIELD_NAMES: Final = _ALL_FIELDS
# REQ-104：LLM が返す「欄の名前」の一覧。``AppAction`` の欄と同じ（試験で見張る。欄を足したら、ここと ``_ALL_FIELDS`` と下の種類の分け方に足す）
FieldName = Literal[
    "tab", "query", "name", "directory", "devices", "count", "new_name", "host", "port", "kind", "platform",
    "username", "credential", "folder", "folder_name", "to_folder", "to_folder_name",
    "command", "description", "body", "mode", "wait_seconds", "font_family", "font_size", "color_scheme",
    "encoding", "enter", "backspace", "name_format", "screen",
]
# 欄の種類（LLM は値をいつも文字で返す。数・番号の並びはコードが文字から読む。そのほかの欄は、文字のまま ``AppAction`` に渡し、決まった言葉の欄はそこで確かめる）
INTEGER_FIELDS: Final = (FIELD_TAB, FIELD_PORT, FIELD_FOLDER, FIELD_TO_FOLDER, FIELD_FONT_SIZE)  # 半角の数字だけの整数
NUMBER_FIELDS: Final = (FIELD_WAIT_SECONDS,)  # 半角の数字か、小数点1つの数
NUMBER_LIST_FIELDS: Final = (FIELD_DEVICES,)  # 半角の数字をカンマで区切った並び（空の文字は空の一覧）
MAX_NUMBER_CHARS: Final = 18  # 数の文字の長さの上限（桁あふれ・無限大を避ける）
# 区分 C の設定の変更の操作（REQ-99。登録コマンド・表示・接続とログの既定値。表で見せ、人が［実行］を押してから保存する。戻せない）。機器一覧の変更とは別に、設定どうしは順に表を出せる
SETTINGS_OPS: Final = frozenset({ADD_COMMAND, EDIT_COMMAND, SET_DISPLAY, SET_CONNECT_DEFAULTS, SET_LOG_DEFAULTS})
# 区分 C の変更の操作（機器一覧を直す。1つの依頼に入れられるのは1つまで。REQ-98）
LIST_CHANGE_OPS: Final = frozenset({REGISTER_DEVICES, UNDO_REGISTRATION, EDIT_DEVICE, DUPLICATE_DEVICE, MOVE_DEVICES, DELETE_DEVICES, ADD_FOLDER, RENAME_FOLDER, MOVE_FOLDER,
                                    DELETE_FOLDER})

MSG_UNKNOWN_FIELD: Final = "その操作に使えない値の欄があります"
MSG_MISSING_FIELD: Final = "その操作に必要な値がありません"
MSG_BAD_TEXT: Final = "文字の値が長すぎるか、制御文字を含みます"
MSG_BAD_NUMBER: Final = "番号は1以上の整数にしてください"
MSG_NO_NEW_VALUE: Final = "編集で変える値が1つもありません"
MSG_ONE_DEVICE: Final = "複製できる機器は1台です"
MSG_FOLDER_CHOICE: Final = "フォルダは、番号か名前のどちらか1つで選んでください"
MSG_NO_SETTING_VALUE: Final = "変える値が1つもありません"
MSG_BAD_BODY: Final = "登録コマンドの中身は、タブと改行以外の制御文字を含まず、200行・2万文字までです"
MSG_BAD_WAIT: Final = "待つ秒数は、0 より大きい数にしてください"
MSG_FOLDER_ONLY_SETTINGS: Final = "フォルダを選べるのは、フォルダの設定を開くときだけです"
MSG_NOT_NUMBER: Final = "数の欄に数でない文字があります"  # REQ-104：LLM が返した文字から値を読めない（入力の値は入れない）
MSG_DUPLICATE_FIELD: Final = "同じ値の欄が2つあります"
MSG_BAD_LOG_NAME: Final = "ログの名前は、ファイル名だけにしてください（/・\\・.. を含めず、空白だけにしない）"

_CONTROL_CATEGORIES = frozenset({"Cc", "Cf", "Zl", "Zp"})


def has_control(text: str) -> bool:
    """制御文字（Cc・Cf・Zl・Zp。改行・タブ・見えない書式の文字・行と段落の区切りを含む）を含むか。"""
    return any(unicodedata.category(char) in _CONTROL_CATEGORIES for char in text)


class AppAction(BaseModel):
    """操作1つ（コードの中・画面・流れ・監査ログが読む形）。op は ``OPS`` の名前。値の欄は、この操作が持てるものだけに値が入り、ほかは None。
    知らない欄・型の違う値・その操作に要らない欄の値は受けない。**LLM には、この型をそのまま渡さない**（欄が全部そろった形で渡すと、欄が増えるたびに
    API の文法が大きくなり、Anthropic の API が断る。REQ-104）。LLM に求める形は、下の ``ReplyAction``（欄の名前と値の組の並び）で、読んでからこの型に通す。"""

    model_config = ConfigDict(extra="forbid")

    op: OpName
    tab: StrictInt | None = None  # タブの番号（AI に渡したタブの一覧の番号。1から）
    query: str | None = None  # 絞り込みの言葉
    name: str | None = None  # ログの新しい名前（拡張子なし）
    directory: str | None = None  # ログの保存先（絶対パス）
    devices: list[StrictInt] | None = None  # 機器の番号の並び（AI に渡した機器の一覧の番号。1から）。接続の候補が一覧に無いときは空
    count: Literal["one", "many"] | None = None  # 頼まれた台数
    # REQ-98：機器の新しい値（利用者が依頼の文に書いた文字そのまま。コードが確かめる）・フォルダの選び方（フォルダの一覧の番号か、依頼の文に書かれた名前）
    new_name: str | None = None  # 新しい機器の名前・フォルダの名前
    host: str | None = None
    port: StrictInt | None = None
    kind: Literal["ssh", "telnet", "serial"] | None = None
    platform: Literal["linux", "cisco-ios"] | None = None
    username: str | None = None
    credential: str | None = None  # 認証情報の名前（パスワード・鍵の値ではない）
    folder: StrictInt | None = None  # フォルダの一覧の番号（1から）
    folder_name: str | None = None  # 一覧に無いフォルダの、依頼の文に書かれた名前（「東京/本社」の道でもよい）
    to_folder: StrictInt | None = None
    to_folder_name: str | None = None
    # REQ-99：登録コマンド（body は依頼の文に書かれた文字そのまま。コードが確かめる）・表示・接続の既定値・ログの既定（directory は log_switch と同じ欄）・開く画面
    command: str | None = None  # 編集する今の登録コマンドの名前（依頼の文に書かれたもの）
    description: str | None = None
    body: str | None = None
    mode: Literal["prompt", "wait", "continuous"] | None = None
    wait_seconds: StrictInt | StrictFloat | None = None
    font_family: str | None = None
    font_size: StrictInt | None = None  # 範囲（8〜48）は、型ではなくコードが確かめる（外れたら理由を出して使わない）
    color_scheme: Literal["dark", "light"] | None = None
    encoding: Literal["utf-8", "shift_jis", "euc-jp"] | None = None
    enter: Literal["CR", "LF", "CRLF"] | None = None
    backspace: Literal["DEL", "BS"] | None = None
    name_format: str | None = None  # ログのファイル名の形式（strftime の書式と {device}・{host}・{kind}）
    screen: ScreenName | None = None

    @model_validator(mode="after")
    def _check_values(self) -> AppAction:
        spec = OPS[self.op]
        for field in _ALL_FIELDS:
            value = getattr(self, field)
            if field not in spec.fields:
                if value is not None:
                    raise ValueError(MSG_UNKNOWN_FIELD)
            elif field in spec.required and value is None:
                raise ValueError(MSG_MISSING_FIELD)
        if self.tab is not None and self.tab < 1:
            raise ValueError(MSG_BAD_NUMBER)
        if self.devices is not None and any(number < 1 for number in self.devices):
            raise ValueError(MSG_BAD_NUMBER)
        for field, limit in ((FIELD_QUERY, MAX_QUERY_CHARS), (FIELD_NAME, MAX_NAME_CHARS), (FIELD_DIRECTORY, MAX_DIRECTORY_CHARS)):
            text = getattr(self, field)
            if text is not None and (len(text) > limit or has_control(text)):
                raise ValueError(MSG_BAD_TEXT)
        if self.query is not None and not self.query.strip():
            raise ValueError(MSG_BAD_TEXT)
        if self.name is not None and not _log_name_ok(self.name):
            raise ValueError(MSG_BAD_LOG_NAME)
        for field in (FIELD_FOLDER, FIELD_TO_FOLDER):
            number = getattr(self, field)
            if number is not None and number < 1:
                raise ValueError(MSG_BAD_NUMBER)
        for field in TEXT_FIELDS:
            text = getattr(self, field)
            if text is not None and (len(text) > MAX_NAME_CHARS or has_control(text) or not text.strip()):
                raise ValueError(MSG_BAD_TEXT)
        self._check_new_ops()
        self._check_settings_ops()
        return self

    def _check_settings_ops(self) -> None:
        """REQ-99 の操作だけの決まり：文字の長さ・制御文字、変える値が1つ以上、登録コマンドの中身、フォルダを選べるのは登録コマンドの追加と、フォルダの設定を開くときだけ。"""
        if self.description is not None and (len(self.description) > MAX_COMMAND_DESCRIPTION_CHARS or has_control(self.description)):
            raise ValueError(MSG_BAD_TEXT)
        if self.new_name is not None and self.op in (ADD_COMMAND, EDIT_COMMAND) and len(self.new_name) > MAX_COMMAND_NAME_CHARS:
            raise ValueError(MSG_BAD_TEXT)
        if self.body is not None and not _body_ok(self.body):
            raise ValueError(MSG_BAD_BODY)
        if self.wait_seconds is not None and not self.wait_seconds > 0:
            raise ValueError(MSG_BAD_WAIT)
        values: dict[str, tuple[str, ...]] = {EDIT_COMMAND: COMMAND_EDIT_FIELDS, SET_DISPLAY: DISPLAY_VALUE_FIELDS, SET_CONNECT_DEFAULTS: CONNECT_VALUE_FIELDS,
                                              SET_LOG_DEFAULTS: LOG_VALUE_FIELDS}
        wanted = values.get(self.op)
        if wanted is not None and all(getattr(self, field) is None for field in wanted):
            raise ValueError(MSG_NO_SETTING_VALUE)
        if self.op == OPEN_SCREEN and self.screen != "folder_settings" and (self.folder is not None or self.folder_name is not None):
            raise ValueError(MSG_FOLDER_ONLY_SETTINGS)

    def _check_new_ops(self) -> None:
        """REQ-98 の操作だけの組み合わせの決まり：編集は新しい値が1つ以上、複製は1台まで、フォルダは番号か名前のどちらか1つ（省けるものは両方 null でもよい）。"""
        op = self.op
        if op == EDIT_DEVICE and all(getattr(self, field) is None for field in EDIT_VALUE_FIELDS):
            raise ValueError(MSG_NO_NEW_VALUE)
        if op == DUPLICATE_DEVICE and self.devices is not None and len(self.devices) > 1:
            raise ValueError(MSG_ONE_DEVICE)
        required_folder = op in (MOVE_DEVICES, RENAME_FOLDER, MOVE_FOLDER, DELETE_FOLDER)
        for number, text, needed in ((self.folder, self.folder_name, required_folder), (self.to_folder, self.to_folder_name, False)):
            both = number is not None and text is not None
            neither = number is None and text is None
            if both or (needed and neither):
                raise ValueError(MSG_FOLDER_CHOICE)


def _log_name_ok(name: str) -> bool:
    """ログの新しい名前（ファイル名。拡張子なし）として受けるか：空白だけでなく、道の区切り（/ と \\）と「..」を含まない（別の場所へ書かせない）。"""
    return bool(name.strip()) and "/" not in name and "\\" not in name and ".." not in name


_BODY_FORBIDDEN = frozenset({"Cc", "Cf", "Zl", "Zp"})
_LINE_BREAK = re.compile(r"\r\n|\r|\n")


def _body_ok(body: str) -> bool:
    """登録コマンドの中身として受けるか：空白だけでなく、タブと改行（CR・LF）以外の制御文字を含まず、200行・2万文字まで（画面の登録コマンドと同じ上限）。"""
    if not body.strip() or len(body) > MAX_COMMAND_BODY_CHARS:
        return False
    if any(unicodedata.category(char) in _BODY_FORBIDDEN and char not in "\t\n\r" for char in body):
        return False
    lines = _LINE_BREAK.split(body)
    if len(lines) > 1 and lines[-1] == "":
        lines.pop()
    return len(lines) <= MAX_COMMAND_BODY_LINES


_INTEGER_TEXT = re.compile(r"[0-9]+")
_NUMBER_TEXT = re.compile(r"[0-9]+(?:\.[0-9]+)?")


def _number_text(text: str) -> str:
    """前後の空白を除いた数の文字。長すぎるものは数でないとして断る。"""
    stripped = text.strip()
    if len(stripped) > MAX_NUMBER_CHARS:
        raise ValueError(MSG_NOT_NUMBER)
    return stripped


def read_value(field: str, text: str) -> str | int | float | list[int]:
    """LLM が返した文字から、欄の値を読む。数の欄は半角の数字だけ（全角・符号・小数は断る。待つ秒数だけ小数点1つの数も受ける）、
    機器の番号の並びは半角の数字のカンマ区切り（空の文字は空の一覧）。そのほかの欄は、文字のまま返す。読めなければ ``ValueError``（入力の値は文に入れない）。"""
    if field in INTEGER_FIELDS:
        stripped = _number_text(text)
        if not _INTEGER_TEXT.fullmatch(stripped):
            raise ValueError(MSG_NOT_NUMBER)
        return int(stripped)
    if field in NUMBER_FIELDS:
        stripped = _number_text(text)
        if not _NUMBER_TEXT.fullmatch(stripped):
            raise ValueError(MSG_NOT_NUMBER)
        return float(stripped) if "." in stripped else int(stripped)
    if field in NUMBER_LIST_FIELDS:
        if not text.strip():
            return []
        numbers = []
        for piece in text.split(","):
            stripped = _number_text(piece)
            if not _INTEGER_TEXT.fullmatch(stripped):
                raise ValueError(MSG_NOT_NUMBER)
            numbers.append(int(stripped))
        return numbers
    return text


class ValuePair(BaseModel):
    """値の組1つ：欄の名前（key。``FieldName`` の一覧のどれか）と、文字の値（value。数は半角の数字の文字、機器の番号の並びは「1,3」）。"""

    model_config = ConfigDict(extra="forbid")

    key: FieldName
    value: str


class ReplyAction(BaseModel):
    """LLM が返す操作1つ（REQ-104）：``op`` と、値の組の並び ``values``。使わない欄は組を入れない。
    読んで ``AppAction`` に通せたものだけを受ける（通せなければ型の不一致。関所が1回だけ直させる）。通した結果は ``action``。"""

    model_config = ConfigDict(extra="forbid")

    op: OpName
    values: list[ValuePair]
    _action: AppAction | None = PrivateAttr(default=None)

    @model_validator(mode="after")
    def _read(self) -> ReplyAction:
        fields: dict[str, object] = {}
        for pair in self.values:
            if pair.key in fields:
                raise ValueError(MSG_DUPLICATE_FIELD)
            fields[pair.key] = read_value(pair.key, pair.value)
        try:
            self._action = AppAction.model_validate({"op": self.op, **fields})
        except ValidationError as exc:  # 理由は、型の決まりの文だけ（入力の値は入れない）
            first = exc.errors(include_url=False, include_context=False, include_input=False)[0]
            raise ValueError(str(first["msg"]).removeprefix("Value error, ")) from None
        return self

    @property
    def action(self) -> AppAction:
        assert self._action is not None
        return self._action


def category_of(op: str) -> str:
    return OPS[op].category


def line_of(op: str, **names: str) -> str:
    """行ったあとに会話に出す1行。``names`` に ``device``・``query``・``file``・``count`` を渡す（足りない名前は空にする）。"""
    values = {"device": "", "query": "", "file": "", "count": "", "screen": ""}
    values.update(names)
    return OPS[op].line.format(**values)


def target_text(action: AppAction) -> str:
    """監査ログ・作業記録に残す、操作の対象の短い文（番号の並び・言葉。名前の文字は入れない）。"""
    pieces = []
    if action.tab is not None:
        pieces.append(f"tab={action.tab}")
    if action.devices is not None:
        pieces.append("devices=" + ",".join(str(number) for number in action.devices))
    if action.count is not None:
        pieces.append(f"count={action.count}")
    for label, number in (("folder", action.folder), ("to_folder", action.to_folder)):  # REQ-98：フォルダの番号（名前の文字は入れない）
        if number is not None:
            pieces.append(f"{label}={number}")
    # REQ-99：設定の名前だけを残す（値は入れない。登録コマンドの置き場所は、行う側が place=global|folder で足す）
    names = {SET_DISPLAY: {FIELD_FONT_FAMILY: "font_family", FIELD_FONT_SIZE: "font_size", FIELD_COLOR_SCHEME: "color_scheme"},
             SET_CONNECT_DEFAULTS: {FIELD_ENCODING: "default_encoding", FIELD_ENTER: "default_enter", FIELD_BACKSPACE: "default_backspace"},
             SET_LOG_DEFAULTS: {FIELD_NAME_FORMAT: "terminal_log_name_format", FIELD_DIRECTORY: "terminal_log_dir"}}.get(action.op)
    if names is not None:
        pieces.append("settings=" + ",".join(setting for field, setting in names.items() if getattr(action, field) is not None))
    elif action.op in (ADD_COMMAND, EDIT_COMMAND):
        pieces.append("commands")
    if action.op == OPEN_SCREEN and action.screen is not None:
        pieces.append(f"screen={action.screen}")
    return " ".join(pieces)


__all__ = [
    "ADD_COMMAND",
    "ADD_FOLDER",
    "BACKSPACE_VALUES",
    "COLOR_SCHEME_VALUES",
    "COMMAND_EDIT_FIELDS",
    "CONNECT_VALUE_FIELDS",
    "DISPLAY_VALUE_FIELDS",
    "EDIT_COMMAND",
    "ENCODING_VALUES",
    "ENTER_VALUES",
    "LOG_VALUE_FIELDS",
    "MAX_COMMAND_BODY_CHARS",
    "MAX_COMMAND_BODY_LINES",
    "MAX_COMMAND_DESCRIPTION_CHARS",
    "MAX_COMMAND_NAME_CHARS",
    "MODE_VALUES",
    "OPEN_SCREEN",
    "SCREENS",
    "SCREEN_TARGETS",
    "SETTINGS_OPS",
    "SETTINGS_TABS",
    "SET_CONNECT_DEFAULTS",
    "SET_DISPLAY",
    "SET_LOG_DEFAULTS",
    "TARGET_AI_STAGE",
    "TARGET_FOLDER",
    "TARGET_NONE",
    "USAGE_QUESTION",
    "ScreenSpec",
    "CATEGORIES",
    "CATEGORY_A",
    "CATEGORY_B",
    "CATEGORY_C",
    "CATEGORY_D",
    "CONNECT",
    "COUNT_MANY",
    "COUNT_ONE",
    "DELETE_DEVICES",
    "DELETE_FOLDER",
    "DUPLICATE_DEVICE",
    "EDIT_DEVICE",
    "EDIT_VALUE_FIELDS",
    "FILTER_DEVICES",
    "KIND_VALUES",
    "LIST_CHANGE_OPS",
    "LOG_OPEN_FOLDER",
    "LOG_PAUSE",
    "LOG_RESUME",
    "LOG_SHOW",
    "LOG_SWITCH",
    "MAX_ACTIONS",
    "MAX_DEVICES",
    "MAX_FOLDERS",
    "MAX_QUERY_CHARS",
    "MOVE_DEVICES",
    "MOVE_FOLDER",
    "OPEN_AGAIN",
    "OPS",
    "PLATFORM_VALUES",
    "RECONNECT",
    "RENAME_FOLDER",
    "REGISTER_DEVICES",
    "SWITCH_TAB",
    "UNDO_REGISTRATION",
    "AppAction",
    "FIELD_NAMES",
    "INTEGER_FIELDS",
    "NUMBER_FIELDS",
    "NUMBER_LIST_FIELDS",
    "FieldName",
    "OpSpec",
    "ReplyAction",
    "ValuePair",
    "category_of",
    "has_control",
    "line_of",
    "read_value",
    "target_text",
]
