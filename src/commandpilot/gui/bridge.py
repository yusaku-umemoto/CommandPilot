"""画面と Python のつなぎ（ADR-0009 決定2）。要求を作って結果を描くだけにして、処理は core（terminal/・settings/）に任せる。

- 画面 → Python：`Api` の公開メソッド（`window.pywebview.api.<名前>`）。返すのは JSON にできる dict で、
  成功は `{"ok": true, ...}`、失敗は `{"ok": false, "code": <理由>, "message": <利用者向けの文>, ...}`
- Python → 画面：`ScreenNotifier`（notifier.py）の1本のスレッドから `window.commandpilot.receive(event)` だけ

pywebview は読まない（画面を開かずにテストできる）。pywebview は js_api の `_` で始まらない属性を画面に出すので、
**公開するのは `PUBLIC_NAMES` の138だけ**にして、中の値と関数はすべて `_` で始める。

**セッションの ID とタブ（REQ-20）**：接続するたびに振る通し番号（`gen`）を、そのままセッションの ID にする。窓の中で重ならず、
つなぎ直すと新しい番号になる。Python が知っているのは「番号 → 開いた端末」の表だけで、どのタブがどの番号かは画面が覚える。
接続は同時に何本でも開ける。Python からの知らせにはすべて `gen` を付ける（質問の知らせだけは、接続の途中で番号を画面が知らないので、
画面が接続の要求に付けたタブの印 `tab` をそのまま返す）。表に無い番号の呼び出し（閉じたタブへの打鍵など）は無視する。

ホスト鍵：「知らない鍵」は、機器のホスト・ポート・指紋（`SHA256:…`）・合言葉を返す。人が「受け入れて接続」を押したときだけ
（合言葉と指紋が覚えているものと同じときに限り）記録して開き直す。
確認待ちは合言葉ごとに覚える（複数のタブが同時に待てる。最大 `MAX_PENDING` 件で、超えたら古いものから捨てる）。
「違う鍵」（REQ-25）は、古い鍵と新しい鍵の指紋・どの段か・打つ名前・合言葉を返して断る。人が「受け入れ直す」で機器の名前を打ち、
一致したときだけ `replace_and_connect` が記録を差し替えて開き直す（名前は前後の空白と大文字・小文字を見ない。3回間違えたら確認を捨てる。
合言葉が違えば覚えている確認をすべて捨てる）。この口は画面からだけ（AI・依頼のファイル・pilot-call・TTY でない CLI からは呼べない）。
CLI の `hostkeys accept`・`replace`・`remove` は、人が TTY で確かめた後だけ、同じホスト鍵の中核（safety/hostkeys/operations.py。人が確かめた印が要る。REQ-34）を呼ぶ。
画面もこの中核を通して記録を書く（監査ログの記録の中身は同じ。入口だけが gui と cli で違う）。
自動許可：その段の機器自身のフォルダの効く値（その場で打つ接続は全体の効く値）がオンなら、違う鍵を差し替えて開き直す
（初めての鍵には効かない。1回の接続につき各段1回まで。監査ログに書けなければ差し替えずに断る）。
保護された設定（REQ-25）：設定の窓（`settings_view`）・フォルダの設定（`folder_settings`）・変更の計画（`protected_plan`）・
確認で押した「変更する」（`protected_apply`）。下げる変更は確認の画面を通さないと書かない。変える口は画面のこの4つと、人が TTY で確かめた後の CLI だけ
（REQ-34。効く値・フォルダの設定・変更の計画・確認の中身・書く口は、画面と CLI が同じ中核 safety/protected/operations.py を呼ぶ。確認が要る変更は、
人が確かめた印が無ければ書かない）。
資格情報（REQ-23）：一覧・足す・直す・秘密の入れ直し・消すの口を持つ。秘密は受け取ったら中心の処理（settings/credentials/book.py）に
渡すだけで、覚えない。返り値・知らせ・誤りの文に入れない。消すのは、1回目に「使っている機器の名前と確かめの合言葉」を返し、2回目に合言葉が
合ったときだけ（貼り付けの確認と同じやり方）。特権のパスワードを送るかの確認（`privileged`）の答えは `privileged_answer` で返す。
登録コマンド（REQ-26）：使える一覧（全体とフォルダ。出どころ付き）・場所ごとの一覧・保存・消す・送る前の確認（変数を置き換え、見せる中身と札を返す）・
送る（札が合うときだけ。見せた中身そのものを送る）・中止（「次を送らない」と「Ctrl+C も送る」）の7つの口を持つ。送るのは送信の口だけで、
AI の番・送信の止め・ほかの登録コマンドの途中なら断る。画面から送る口は、この確認を通した「送る」だけ（CLI・AI・依頼のファイルには送る口が無い）。
表示とキー（REQ-27）：設定の `[comfort]` の字体・字の大きさ・色・Ctrl+V・選んだらコピー・右クリックで貼り付けは、Python が手元に持つ
（`app_info`・`settings_view` が画面へ返す）。キーの判断は `input_action`（画面は押したキーと「選んでいるか」を渡し、返ってきた
「コピー・貼り付け・送った・何もしない」のとおりに動く。送るときは Python が人の打鍵として送る）。`comfort_save` は、この6つの欄だけを
config.toml へ保存し、手元の設定をすぐ入れ替える（開いているセッションにつなぎ直さずに効く。保護された設定ではないので監査ログには書かない）。
機器一覧の編集（REQ-28）：機器の欄と選べるフォルダ・今効いている安全の設定を返す（`device_detail`）・機器を足す／直す（`device_save`）・
消す・複製する・フォルダを足す・名前を変える・消す、の7つの口を持つ。誤りは欄ごとの理由（`errors`）を返して何も書かない。機器のフォルダを移す・
前に無かった聞く形を足すときは、書かずに確認の札と、移す機器ごとの前と後・警告・聞く形の一覧を返し、確認の窓で押した「変更する」を
`protected_apply`（札は1回だけ）が書く。書くのは保護された設定の書き込み（change.py）だけで、devices.json を書く口は同じ鍵の中で順に書く。
直した・消した機器につないでいるタブには、「次につなぎ直したときから効く」と知らせる（つないだままの接続は変えない）。
画面の整理（REQ-30）：フォルダを別のフォルダの中（か最上位）へ移す口（`folder_move`。下のフォルダ・機器・登録コマンドごと移る。必ず確認の札と、
フォルダの行・中の機器ごとの前と後・警告を返し、確認の窓の「移す」を `protected_apply` が書く。自分の下へは入れない・同じ名前は断る）と、
「接続」「端末ログ」のタブ・機器一覧の幅の保存（`comfort_extra_save`。この欄だけを config.toml へ書き、手元の設定と端末ログの設定をすぐ入れ替える。
端末ログは次の接続から効く。保護された設定ではないので監査ログには書かない）。起動の情報（`app_info`）と設定の窓（`settings_view`）は、
この欄の今の値を `comfort_extra` で返す。
設定の書き出し・取り込み（REQ-32）：書き出す・中身を見る・取り込む・取りやめる・ファイルを選ぶの5つの口（中身は gui/config_transfer.py）。合言葉は使うだけで覚えない。
取り込みは、保護された設定が変わる・ホスト鍵の記録を足すときは、1回目の `config_import` が確認の中身を返し、確認の窓で押した2回目（`confirmed: true`）でだけ書く。
窓のメニュー「設定」から「保存」のタブを開く知らせは `_menu_open_settings`（launch.py のメニューが呼ぶ）。
設定の覚え方（REQ-33）：モード（①完全に覚える・②ファイルがあれば覚える・③閉じたら必ず忘れる）の状態・②の合言葉・初期状態で始める・ファイルを作る・
切り替えの計画と適用・もう一度書く・ファイルの場所を開く・閉じるの9つの口（`storage_*`。中身は gui/storage_control.py）。合言葉は使うだけで覚えない。
窓を閉じる操作は `_on_closing`（launch.py が窓の「閉じる前」の知らせに渡す）：②は1回目に最新の中身を書き出して知らせ、閉じるのを止める。
更新（REQ-89・REQ-90）：「更新」タブの確認の3つの口（`update_check` など）と、［更新する］の4つの口（`update_start`・`update_cancel`・`update_answer`・
`update_launch_notice`。中身は gui/update_control.py）。［更新する］は配布版で、最後の確認の結果が「新しい版がある」のときだけ動き、画面から URL・パス・版は受けない。
［入れ替える］のときは、②なら先に書き戻し（ふつうに閉じるときと同じ処理）、書けたときだけ新しい版を起動して今の版を閉じる（②でも閉じるときのダイアログで止まらない）。
端末の使い勝手（REQ-31）：貼り付けの確認は設定（`paste_confirm`、既定オフ。オンのときだけ、改行を含む貼り付けで確認の札を返す。確認の画面で直した中身は
`paste_answer` の `text` で受け、人の貼り付けとして送る）。右クリックの貼り付けは Python の側でクリップボードを読む（`paste_clipboard`。
WKWebView が画面の側の読み取りを断るため）。切断でタブを閉じるかは Python が決め（`close_tab_on_disconnect`。人が切ったときは `disconnect` の答えの
`close_tab`、機器の側から切られたときは `closed` の知らせの `close_tab`。つながらなかったとき・AI の番の途中・自動ログインが終わっていないとき・
まだ何も送っていないときは閉じない）、画面は印に従うだけ。端末ログの一時停止・再開・ファイルの切り替え（`log_pause`・`log_resume`・
`log_switch_defaults`・`log_switch`・`log_choose_folder`）は、そのタブの端末ログへ頼む。状態が変わると `log_state` の知らせを出す。
パスワードは Python に持たない（開く処理へ渡したら捨てる）。「知らない鍵」の確認の間だけ、画面の入力欄に残り、受け入れたら画面が
もう一度送る。機器一覧から選んだ接続は、パスワードを先には聞かず、認証で要るときだけ小さな窓で聞く（asker.py）。
AI に頼む欄（REQ-45）：依頼の確かめ（`ai_options`）・始める（`ai_start`）・中止（`ai_stop`）・手動で操作（`ai_manual`。作業は終わらせず人の番で待つ）・AI に戻す（`ai_resume`）・会話（`ai_conversations`・`ai_open_conversation`・`ai_new_conversation`・`ai_conversation_report`。REQ-86）・人の答え（`ai_answer`）・描き終えた合図（`ai_drawn`。2026-12-09）・
再起動の後の記録（`ai_unfinished`・`ai_record_close`）・報告の書き出し（`ai_report_export`）の口を持つ（中身は gui/ai_pane.py・ai_asker.py・ai_view.py）。
**承認を受ける口は `ai_answer` だけ**：そのタブの、画面に出した問いの ID と一致する答え（承認はさらに照合値が一致するもの）だけを受ける。
LLM が機器へ直接打つことはなく、機器へ送るのは送信ゲートを通したものだけ。切断・タブを閉じる・アプリを閉じるとき、そのタブの AI を取り消す。
AI にアプリの操作を頼む（REQ-96。ADR-0046）：接続していないタブでも AI の欄を使える。**欄の番号**（接続の通し番号と同じ数え方で `ai_app_options` が振る。重ならない）で呼ぶ3つの口
（`ai_app_options`＝選べるプロファイル・送り先と欄の番号、`ai_app_start`＝依頼を始める、`ai_app_forget`＝タブを閉じた・つないだときに番号を捨てる）。接続中のタブは、今の `ai_start` が、
操作らしい言葉があるときだけアプリの操作かを見分ける（部品 `app_action` を1回）。操作は、画面のボタンと同じ処理を通す（ログは今の口の中身。タブの切り替え・絞り込み・接続・再接続は知らせ `ai_app_do` で
画面の今の関数に頼み、接続の結果は接続の呼び出しに付いた頼みの印 `app_request` で受ける。印は接続の設定には渡さない）。接続の一覧への答えも、承認と同じ `ai_answer`（別の種類の問い `connect_pick`）で受ける
（**承認の答えとしては使えない**）。`ai_answer`・`ai_stop` は欄の番号も受ける。
AI の欄の音声入力（REQ-59。ADR-0032）：`voice_open`（AI の欄を開いたとき。PartsPilot の `voice-serve` を窓に1つ起こす）・`voice_start`・`voice_stop`・
`voice_cancel`・`voice_view`・`voice_settings_save`（設定の窓の「音声入力」タブ）の6つの口を持つ（中身は gui/voice.py）。**文字は入力欄に入れるだけで送らない**
（依頼を始めるのは `ai_start` で、音声入力からは呼ばない）。部品から来た文は信用しないデータ。LLM で直すときは関所を通し、その AI の欄の主のプロファイルだけに送る。
LLM のプロファイルの登録と役割ごとのプロファイル（REQ-57。設定の窓の「AI」タブ）：`llm_profiles_view`・`llm_profile_select`・`llm_profile_save`・
`llm_profile_add`・`llm_profile_duplicate`・`llm_profile_delete`・`llm_profile_use`・`llm_profile_answer`・`llm_key_save`・`llm_key_delete`・`llm_key_check`（REQ-69。そのキー1つだけを読んで確かめる）・`llm_check`・
`llm_choose_cli`・`llm_roles_save`・`llm_limits_save`（REQ-62。縛り方・上限の値・読める量・単価・為替を llm-usage.toml に書く）・
`llm_profiles_export`・`llm_profiles_import`（REQ-91。プロファイルをファイルに書き出す・取り込む。**パスを受け取る口は無い**。ファイルは Python が OS の窓で選び、API キーは入らない）の17の口（中身は gui/llm_settings.py）。**キーの値は画面へ返さない・Python に持たない**（保管庫に入れて捨てる）。
確かめ（保存していない変更・3択・削除・キーの置き換え・接続テストの送る前の確認・書き出し・取り込みの確認）の答えは `llm_profile_answer` が、待っている確かめの札と合うときだけ受ける。
接続テストは、送る前に確認の窓を出し、「送る」の答えで中身を組み立て直して、確認の文が変わっていれば聞き直す。
置き場所の欄（REQ-58。設定の窓の「設定の覚え方」タブ）：`locations_view`（設定のフォルダ・データのフォルダ・端末ログのフォルダと、覚え方のモードの1行・
LLM のプロファイルの注記を返す。何も作らず、何も書かない）と `locations_open`（場所の種類 `settings`・`data`・`logs` の文字だけを受け、開く場所は
Python が決める。無いフォルダは作らずに、いちばん近い今あるフォルダを開く。画面からパスの文字は受けない）の2つの口。
資料の添付と前の資料の引き継ぎ（REQ-72・REQ-74・REQ-75）：添付は、依頼の欄へのドラッグと貼り付けで、画面の JS が読んだ名前と中身（base64）を `ai_attach_file` へ渡す（**パスは受けない**。
形式・大きさ・名前は Python が中身を戻す前に確かめる。「資料を添付…」のファイルを選ぶ窓は無い）。`ai_carry_remove` は前の資料を外す。添付・前の資料は、確認の窓・札を通る
（`ai_attach_preview`・`ai_start` の `use_carry`）。
AI が自分で案件資料を検索する（REQ-75。ADR-0039）：人が検索して選ぶ口（REQ-74 の `ai_project_*`）は無い。`ai_start` の `rag`（AI の欄の「PartsPilot-RAG」のチェック。偽にできるだけで、
案件を足す口は無い）と、`ai_options` の戻りの `rag_cases`（機器のフォルダに結んだ案件の名前）だけ。フォルダの設定の窓の「RAG で検索する案件」のために、`rag_cases`（案件の一覧を
PartsPilot から読む）と `rag_index`（索引を更新。渡せる案件は一覧にある名前だけ）の2つの口を持つ（中身は gui/rag_folder.py と pilot_call/rag.py）。PartsPilot の CLI は音声入力と同じ設定。
"""

from __future__ import annotations

import secrets
import sys
import threading
from collections import OrderedDict
from collections.abc import Callable
import os
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Final

from commandpilot import __version__
from commandpilot.gui import ai_view
from commandpilot.gui.ai_pane import ATTENTION_APPROVAL, ATTENTION_QUESTION, ATTENTION_STOPPED, AiHooks, AiPanes, AppPaneTarget
from commandpilot.flows.app_action import TabInfo
from commandpilot.gui.ai_tabs import AiTabs
from commandpilot.gui.app_actions import AppHost
from commandpilot.gui.asker import ANSWER_TIMEOUT_SECONDS, PromptBroker
from commandpilot.gui.character import CHARACTER_NAME
from commandpilot.gui.clipboard import read_clipboard_text
from commandpilot.gui.fonts import monospace_font_choices
from commandpilot.gui.config_transfer import ConfigTransfer, FileChooser, bad_token as _bad_token
from commandpilot.gui.config_transfer import bad_request as _config_bad_request
from commandpilot.gui.credential_use import wrap_prompts
from commandpilot.gui.device_import import DeviceImport
from commandpilot.gui.device_request import (
    device_marks,
    PARAM_DEVICE_NAME,
    PARAM_SERIAL_OVERRIDE,
    is_device_request,
    request_from_device,
)
from commandpilot.gui.folders import nearest_existing_folder, open_existing_folder, open_file, open_folder
from commandpilot.gui.storage_control import StorageControl
from commandpilot.gui.form import ConnectionRequest, FormError, parse_request
from commandpilot.gui.llm_settings import LlmSettings
from commandpilot.gui.notifier import ScreenNotifier
from commandpilot.gui.voice import VoiceHooks, VoiceHub
from commandpilot.gui.rag_folder import RagFolderOps
from commandpilot.pilot_call.rag import RagService
from commandpilot.gui.title import AUTO_ACCEPTED_MARK, approve_off_text, lowered_marks, lowered_text, make_title, window_title
from commandpilot.safety.audit import AuditError, AuditLog
from commandpilot.safety.audit.kinds import REQUESTED_BY_AI
from commandpilot.safety.classify.loader import SUPPORTED_OS
from commandpilot.safety.hostkeys import operations as hostkeys_ops
from commandpilot.safety.protected import change, describe, guard, operations, placement, values
from commandpilot.safety.protected.confirmed import HOW_SCREEN, human_confirmed
from commandpilot.safety.protected.guard import ProtectedPaths
from commandpilot.safety.storage.session import StorageSession
from commandpilot.safety.transfer.common import TransferPaths
from commandpilot.settings.config import (
    CONNECT_BACKSPACES,
    CONNECT_ENCODINGS,
    CONNECT_ENTERS,
    PANE_WIDTH_MAX,
    PANE_WIDTH_MIN,
    VOICE_FIELDS,
    ApprovalStage,
    Comfort,
    Config,
    ConfigError,
    Gui,
    default_font_families,
    font_stack,
    load_config,
)
from commandpilot.flows import app_settings as app_settings_flow
from commandpilot.settings.credentials.book import Credential, CredentialBook, CredentialsInputError
from commandpilot.settings.credentials.errors import CredentialError, SecretValueRejected
from commandpilot.settings.credential_text import SECRET_KIND_LABELS, SECRET_UNKNOWN_NOTE, credential_text, secret_state_label
from commandpilot.settings.secret_index import SecretIndex
from commandpilot.settings.storage.memory_secrets import SwitchableSecretStore
from commandpilot.settings.credentials.store import SecretStore
from commandpilot.settings.paths import Locations
from commandpilot.tasks import unfinished
from commandpilot.tasks.archive import archive_name, task_arcname
from commandpilot.tasks.in_use import InUseMarker
from commandpilot.settings import comfort_edit
from commandpilot.settings import llm_profile_editor
from commandpilot.settings.devices import editing, importer
from commandpilot.settings.devices.listing import TreeFolder
from commandpilot.settings.devices.listing import device_tree as build_device_tree
from commandpilot.settings.devices import model as devices_model
from commandpilot.settings.devices.store import DevicesFileError, load_devices
from commandpilot.settings.registered import editing as commands_editing
from commandpilot.settings.registered import model as registered_model
from commandpilot.settings.registered.available import ORIGIN_GLOBAL, Available, AvailableCommand, available_for
from commandpilot.settings.registered.model import CommandError, RegisteredCommand
from commandpilot.settings.registered.store import RegisteredFileError, load_commands
from commandpilot.terminal import keys as terminal_keys
from commandpilot.terminal.connect_text import screen_text
from commandpilot.terminal.errors import HostKeyMismatch, LoginFailed, TerminalError, Unreachable
from commandpilot.terminal import reach as reach_module
from commandpilot.terminal.hostkeys import HostKeyInfo
from commandpilot.terminal.known_hosts import KnownHostsError
from commandpilot.terminal.logs import LogSwitchError
from commandpilot.terminal.logs.naming import log_stem
from commandpilot.terminal.logs.writer import local_now
from commandpilot.terminal.open_terminal import LogSettings, OpenedTerminal, open_terminal
from commandpilot.terminal.paste import check_paste
from commandpilot.terminal import serial_ports
from commandpilot.terminal.registered_run import REASON_START, RegisteredRun, RunSpec
from commandpilot.terminal.sendport import (
    LOGIN,
    KIND_AI_TURN,
    KIND_AUTOLOGIN,
    KIND_CLOSED,
    KIND_INPUT_DROPPED,
    KIND_PRIVILEGED,
    KIND_RECEIVER_FAILED,
    KIND_REGISTERED,
    KIND_TERMINAL_LOG,
    LOG_LOW_SPACE,
    LOG_RECOVERED,
    LOG_SWITCHED,
    LOG_USER_PAUSED,
    LOG_USER_RESUMED,
    LOG_WRITE_FAILED,
    PRIVILEGED_ASK,
    PRIVILEGED_CLOSE,
    TerminalEvent,
)
from commandpilot.terminal.session import (
    CLOSED_DISCONNECTED,
    RECEIVER_SCREEN,
    SerialTarget,
    SshTarget,
    TelnetTarget,
    TerminalSession,
)
from commandpilot.terminal.ssh_errors import ChangedHostKey, StageInfo, UnknownHostKey
from commandpilot.gui.update_control import UpdateControl, UpdateHooks, storage_notes
from commandpilot.update.check import (
    REASON_FAILED,
    RELEASES_PAGE_URL,
    STATE_NEWER,
    UpdateStatus,
    check_latest,
    install_kind,
    INSTALL_SOURCE,
    is_release_page,
    open_release_page,
)

# 画面から呼べる名前。これ以外を公開しない（tests/gui/test_static.py が見張る）
PUBLIC_NAMES: Final = (
    "app_info",
    "connect",
    "accept_and_connect",
    "cancel_host_key",
    "send_input",
    "resize",
    "display_done",
    "disconnect",
    "open_log_folder",
    "open_log_file",
    "device_tree",
    "paste",
    "paste_answer",
    "prompt_answer",
    "set_window_title",
    "credentials_list",
    "credentials_add",
    "credentials_update",
    "credentials_set_secret",
    "credentials_remove",
    "credentials_check",
    "privileged_answer",
    "replace_and_connect",
    "settings_view",
    "folder_settings",
    "protected_plan",
    "protected_apply",
    "commands_available",
    "commands_places",
    "commands_save",
    "commands_remove",
    "command_prepare",
    "command_send",
    "command_stop",
    "input_action",
    "comfort_save",
    "device_detail",
    "device_save",
    "device_remove",
    "device_duplicate",
    "folder_add",
    "folder_rename",
    "folder_remove",
    "folder_move",
    "devices_import_choose_file",
    "devices_template_save",
    "devices_import_preview",
    "devices_import",
    "comfort_extra_save",
    "paste_clipboard",
    "log_pause",
    "log_resume",
    "log_switch_defaults",
    "log_switch",
    "log_choose_folder",
    "config_export",
    "config_import_preview",
    "config_import",
    "config_import_cancel",
    "config_choose_file",
    "storage_view",
    "storage_unlock",
    "storage_start_empty",
    "storage_create_file",
    "storage_mode_plan",
    "storage_mode_apply",
    "storage_retry",
    "storage_open_folder",
    "storage_close",
    "ai_options",
    "ai_attach_file",
    "ai_attach_remove",
    "ai_attach_options",
    "ai_attach_preview",
    "ai_attach_cancel",
    "ai_carry_remove",
    "ai_start",
    "ai_stop",
    "ai_manual",
    "ai_resume",
    "ai_conversations",
    "ai_open_conversation",
    "ai_new_conversation",
    "ai_conversation_report",
    "ai_insert_command",
    "ai_answer",
    "ai_drawn",  # 2026-12-09：承認などの問いを描き終えた合図（1秒はここから数える）
    "ai_always_plan",
    "folder_always_remove",
    "rules_row",
    "rules_search",
    "rules_overrides",
    "rules_override_plan",
    "ai_unfinished",
    "ai_record_close",
    "ai_report_export",
    "log_name_suggest",
    "serial_probe_speed",
    "llm_profiles_view",
    "llm_profile_select",
    "llm_profile_save",
    "llm_profile_add",
    "llm_profile_duplicate",
    "llm_profile_delete",
    "llm_profile_use",
    "llm_profile_answer",
    "llm_key_save",
    "llm_key_delete",
    "llm_key_check",
    "llm_check",
    "llm_choose_cli",
    "llm_cli_check",
    "llm_profiles_export",
    "llm_profiles_import",
    "llm_roles_save",
    "llm_limits_save",
    "locations_view",
    "locations_open",
    "voice_open",
    "voice_start",
    "voice_stop",
    "voice_cancel",
    "voice_view",
    "voice_settings_save",
    "ai_tab_cancel",
    "ai_app_options",  # REQ-96：接続していないタブの AI の欄（アプリの操作を頼む）。選べるプロファイルと、欄の番号
    "ai_app_start",
    "ai_app_forget",
    "ai_app_undo",  # REQ-97：登録を戻す［元に戻す］（欄の番号・接続の通し番号のどちらも受ける。戻す物を見せるカードを出す）
    "rag_cases",
    "rag_index",
    "update_check",  # REQ-89：新しい版の確認（設定の「更新」タブ）
    "update_open_releases",
    "update_startup_check",
    "update_start",  # REQ-90：［更新する］（取ってくる・署名を確認する・展開する）
    "update_cancel",
    "update_answer",  # 確認の画面の答え（［入れ替える］で新しい版を起動して閉じる）
    "update_launch_notice",  # 起動のときの結果（「更新しました」・「更新できなかった」）を1回だけ
)

SECRET_ERRORS: Final = {
    "empty": "空にできません",
    "too_large": "長すぎます（1024 文字まで）",
    "forbidden_char": "改行・タブ・制御文字は使用できません",
    "not_text": "内部エラー：要求の形式が正しくありません（コード：value）",
    "reserved": "この値はパスワードとして使用できません",
}
AI_CONNECT_TIMEOUT_SECONDS: Final = 5.0  # AI が新しいタブを開くときの、TCP の接続の待ち（段ごと。ADR-0036 決定1）
MAX_PENDING: Final = 16  # 同時に覚えるホスト鍵の確認待ちの数
MAX_NAME_ATTEMPTS: Final = 3  # 受け入れ直しで機器の名前を打ち間違えてよい回数（3回目の間違いで確認を捨てる）
MAX_PLANS: Final = 8  # 同時に覚える、確認待ちの保護された設定の変更の数
MAX_RULE_COMMAND_CHARS: Final = 2000  # コマンドの分類ルールの窓で、当たる行を探すコマンドの長さの上限（REQ-84）
MAX_DISPLAY_DONE_CHARS: Final = 1 << 24  # 画面が「描き終えた」と知らせる1回の文字の数の上限（これより大きい・負の数は受けない）
MAX_LOG_NAME_WISH_CHARS: Final = 2000  # 端末ログのファイル名の規則を LLM に頼むときの、希望の文の長さの上限
MAX_LOG_FILE_NAME_CHARS: Final = 200  # ログの切り替えで受ける新しいファイルの名前の長さの上限
MAX_APP_PANES: Final = 64  # 接続していないタブの AI の欄の番号を覚える数の上限（超えたら、動いていない古いものから捨てる）
MAX_CLOSED_REPORTS: Final = 16  # 閉じた接続の AI の欄を捨てた後も、報告の書き出しのために覚えておく報告の数
SHUTDOWN_AI_WAIT_SECONDS: Final = 5.0  # 閉じるとき、取り消した AI の作業が終わるのを待つ上限（作業記録・監査ログの終わりの行を書かせるため）
SHUTDOWN_CLOSE_WAIT_SECONDS: Final = 5.0  # 閉じるとき、端末（セッション・端末ログの書き手）を閉じ終わるのを待つ上限
SHUTDOWN_WAIT_SECONDS: Final = SHUTDOWN_AI_WAIT_SECONDS + SHUTDOWN_CLOSE_WAIT_SECONDS + 2.0  # 後始末を2回目に呼んだ側が、1回目の終わりを待つ上限
PANE_RETIRE_POLL_SECONDS: Final = 0.2  # 閉じた接続の AI の作業が止まったかを見る間隔（止まってから欄を捨てる）
MAX_CHOSEN_LOG_PLACES: Final = 16  # ログの切り替えの［参照］で選んだ場所を覚える数
# 画面へ「ログの状態」を知らせる端末ログの知らせ（人が止めた・再開した・切り替えた・書けなくなった・書けるようになった）
LOG_STATE_REASONS: Final = (LOG_USER_PAUSED, LOG_USER_RESUMED, LOG_SWITCHED, LOG_WRITE_FAILED, LOG_RECOVERED)
MAX_TAB_TOKEN: Final = 64  # 画面のタブの印の長さの上限
# 機器一覧を直したとき、その機器につないでいるタブへの知らせ（REQ-28。つないだままの接続は変えない）
DEVICE_EDITED_NOTICE: Final = "機器の設定を更新しました。次回の接続から適用されます（現在の接続には影響しません）"
DEVICE_REMOVED_NOTICE: Final = "機器一覧から削除しました。接続中のセッションは切断されません"
LOCATION_KINDS: Final = ("settings", "data", "logs")  # 置き場所の欄で開ける場所の種類（REQ-58）
LOCATIONS_FILE_LINE: Final = "設定はメモリ上と次のファイルにあります：{file}（ローカルの設定フォルダには書き込みません）"
LOCATIONS_FILE_MISSING_LINE: Final = "設定はメモリ上のみにあります。保存先のファイルがまだありません（ローカルの設定フォルダには書き込みません）"
LOCATIONS_MEMORY_LINE: Final = "設定はメモリ上のみにあります。終了すると失われます"
CLIPBOARD_UNREADABLE: Final = "クリップボードを読み取れませんでした（空、またはテキスト以外が入っています）"

Opener = Callable[..., OpenedTerminal]
FolderOpener = Callable[[Path], None]
FileOpener = Callable[[Path], None]  # REQ-85：ファイルを OS の既定のアプリで開く（folders.open_file）
PlaceOpener = Callable[[Path], None]  # 置き場所の欄の「開く」（作らずに開く部品。テストでは偽物。REQ-58）
ClipboardReader = Callable[[], "str | None"]
FolderChooser = Callable[[str], "str | None"]
TitleSetter = Callable[[str], object]
TextSaver = Callable[[str], "str | None"]  # 報告のテキストの保存先を決める窓（既定のファイル名を渡す。選ばずに閉じたら None。launch.py が渡す。REQ-45）


def _log_name_example(name_format: str) -> str:
    """ファイル名の規則の例（今の時刻・登録名 core-sw01・SSH）。読めなければ空。"""
    try:
        return log_stem(local_now(), "core-sw01", "192.0.2.1", "ssh", name_format) + ".log"
    except ValueError:
        return ""


def platform_name(platform: str | None = None) -> str:
    """OS の名前（mac・windows・other）。画面が ⌘ と Ctrl を出し分ける（REQ-70）。"""
    platform = sys.platform if platform is None else platform
    if platform == "darwin":
        return "mac"
    if platform in ("win32", "cygwin"):
        return "windows"
    return "other"


# REQ-82 件31：シリアルが開けなかった理由のうち、ほかの候補のポートを案内するもの（つながらない・見つからない・2つ当たる・ほかのアプリが使用中）
_SERIAL_RETRY_REASONS = frozenset({"connect_failed", "serial_device_not_found", "serial_device_ambiguous", "com_port_busy"})


# 入力を捨てた知らせに足す、人の答えを待つ場所（REQ-83。AI の欄の注意の印ごと）
_WAITING_PLACE: dict[str, str] = {
    ATTENTION_APPROVAL: "AI の欄で承認を待っています",
    ATTENTION_QUESTION: "AI の欄で答えを待っています",
    ATTENTION_STOPPED: "AI の欄に止まった通知があります",
}


def failure(code: str, message: str, **extra: Any) -> dict[str, Any]:
    return {"ok": False, "code": code, "message": message, **extra}


def ensure_serial_folder(paths: ProtectedPaths, audit: AuditLog | None) -> str:
    """起動の準備が呼ぶ（REQ-80。ADR-0041 決定1）：機器一覧に「シリアル」フォルダが無ければ作る（あれば何もしない）。保護された設定を書く口
    （operations）を呼ぶのは画面（このファイル）だけ、という決まりを保つため、起動の準備（launch.py）はここを通る。
    作れなかったときは理由の文、作れた・あったときは空の文字を返す（作れなくても窓は開く。AI の欄が「シリアル」フォルダが無いと断る）。"""
    try:
        operations.ensure_serial_folder(paths, audit)
    except change.ChangeError as exc:
        return exc.message
    return ""


def _place_key(place: Path) -> str:
    """場所を比べるための形（シンボリックリンクと大文字・小文字の扱いを OS に合わせてそろえる）。"""
    try:
        resolved = place.resolve(strict=False)
    except (OSError, RuntimeError):
        resolved = Path(os.path.abspath(place))
    return os.path.normcase(str(resolved))


def _log_file_name_ok(name: str) -> bool:
    """ログの切り替えの新しいファイルの名前として受けてよいか：空白だけでない・長すぎない・区切り（/・\\）・``..``・制御文字を含まない。"""
    if not name.strip() or len(name) > MAX_LOG_FILE_NAME_CHARS:
        return False
    if "/" in name or "\\" in name or ".." in name:
        return False
    return not any(ord(ch) < 0x20 or 0x7F <= ord(ch) <= 0x9F or ch in "  " for ch in name)


def _bad_request(code: str) -> dict[str, Any]:
    """画面側のバグでしか出ない「要求の形が違う」誤り。内部向けの文をそのまま出さず、1つの利用者向けの文にまとめ、英語のコード名（引数の名前）を付ける。"""
    return _config_bad_request(code)


def _stage_view(stage: StageInfo) -> dict[str, Any]:
    """踏み台のときにどの段かを見せるための値（段が1つだけなら画面は出さない）。"""
    return {"index": stage.index, "count": stage.count, "device": stage.device, "target": stage.target,
            "label": stage.label()}


def _split_target(target: str) -> tuple[str, int | None]:
    """`ホスト:ポート`（IPv6 は `[アドレス]:ポート`）をホストとポートに分ける。"""
    host, _, port = target.rpartition(":")
    if not host:
        return target, None
    if host.startswith("[") and host.endswith("]"):
        host = host[1:-1]
    return host, int(port) if port.isdigit() else None


def _kind_of(target: object) -> str:
    if isinstance(target, SshTarget):
        return "ssh"
    if isinstance(target, TelnetTarget):
        return "telnet"
    if isinstance(target, SerialTarget):
        return "serial"
    return "ssh"


def _credential_view(item: Credential) -> dict[str, Any]:
    """画面へ返す資格情報の1件（秘密は持たない）。"""
    return {"name": item.name, "username": item.username, "auth": item.auth, "key_file": item.key_file,
            "has_enable": item.has_enable}


def _secret_columns(item: Credential, states: dict[str, str]) -> dict[str, Any]:
    """一覧の「パスワード」「特権のパスワード」の列に出す状態と文（REQ-69）。鍵ファイルはパスフレーズの状態（未設定は「なし」。任意のため）。
    状態は secret_states（控えだけ）か check（確かめたとき）の結果。秘密の値は入っていない。"""
    first = "ssh_key_passphrase" if item.auth == "key_file" else "login"
    first_state = states.get(first, "unknown")
    password_text = "なし" if item.auth == "key_file" and first_state == "missing" else secret_state_label(first_state)
    enable_state = states.get("enable") if item.has_enable else None
    enable_text = "なし" if enable_state is None else secret_state_label(enable_state)
    return {"secrets": dict(states), "password_state": first_state, "password_text": password_text,
            "enable_state": enable_state, "enable_text": enable_text}


def _check_text(states: dict[str, str]) -> str:
    return "・".join(f"{SECRET_KIND_LABELS.get(kind, kind)}：{secret_state_label(state)}" for kind, state in states.items())


STAGE_CHOICES: Final = (
    {"value": "manual", "label": describe.STAGE_LABELS["manual"],
     "description": "すべてのコマンドを承認後に送信します。"},
    {"value": "semi_auto", "label": describe.STAGE_LABELS["semi_auto"],
     "description": "参照系コマンド（show running-config など）は承認なしで送信し、変更・危険・分類不明のコマンドは承認を求めます。"},
    {"value": "auto", "label": describe.STAGE_LABELS["auto"],
     "description": "変更と分類されたコマンドも承認なしで送信します（承認必須の項目に該当するものを除く）。このバージョンの AI は調べるだけで、機器の設定を変える流れはありません。ただし、この設定では、AI が提案したコマンドでも、変更と分類されたものは承認なしで送信されます（LLM には参照系コマンドだけを提案するよう指示していますが、変更コマンドを止める仕組みではありません）。"},
)


def _text(value: object) -> str:
    return value if isinstance(value, str) else ""


def _optional_text(value: object) -> str | None:
    return value if isinstance(value, str) and value.strip() else None


def _secret_or_none(value: object, *, empty_is_missing: bool) -> str | None:
    """画面から来た秘密。空の文字は、持たない（empty_is_missing）か、空のまま渡して中心の処理に断らせる。"""
    if value is None or (empty_is_missing and value == ""):
        return None
    return value if isinstance(value, str) else ""


def _credential_failure(exc: CredentialError) -> dict[str, Any]:
    """資格情報の誤りを返り値にする。文に秘密は入っていない（入力の誤りの文・保管庫の項目名・検査のコードだけ）。"""
    if isinstance(exc, SecretValueRejected):
        reasons = "・".join(SECRET_ERRORS.get(code, code) for code in exc.errors)
        return failure("secret_rejected", f"秘密の値を使用できません（{reasons}）")
    if isinstance(exc, CredentialsInputError):
        return failure("invalid_input", str(exc))
    return failure("credentials_error", credential_text(str(exc)))  # 写し元の例外の文は、画面の言葉に直して出す


def _tab_token(params: object) -> str:
    value = params.get("tab") if isinstance(params, dict) else None
    return value if isinstance(value, str) and len(value) <= MAX_TAB_TOKEN else ""


class _CommandsProblem(Exception):
    """登録コマンドの一覧を決められない（読めない・場所が無い）。画面へ返す失敗を持つ。"""

    def __init__(self, result: dict[str, Any]) -> None:
        self.result = result
        super().__init__(result.get("message", ""))


_COMMAND_FIELD_LABELS: Final = {"name": "名前", "description": "説明", "mode": "送信方法", "body": "コマンド", "wait_seconds": "待ち時間",
                                "line_interval_ms": "行の間隔", "prompt_timeout_seconds": "プロンプト待ちのタイムアウト"}


def _command_problem(exc: CommandError) -> tuple[str, str]:
    """登録コマンドの誤りを、画面の欄（name・body など）と、画面の言葉の文にする（``command.name`` のような中の名前は出さない）。"""
    field = exc.where.rsplit(".", 1)[-1]
    label = _COMMAND_FIELD_LABELS.get(field)
    if label is None:
        return "", "入力内容を読み取れません"
    if exc.reason.startswith("は空にできません") or exc.reason == "がありません":
        return field, f"{label}を入力してください"
    return field, f"「{label}」{exc.reason}"


def _command_view(command: RegisteredCommand) -> dict[str, Any]:
    """画面へ返す登録コマンド1件（欄は省いた値を既定で埋めて返す。何を書いたかは wait_seconds などが None かで分かる）。"""
    return {"name": command.name, "description": command.description, "body": command.body, "mode": command.mode,
            "mode_label": registered_model.MODE_LABELS[command.mode], "wait_seconds": command.wait_seconds,
            "line_interval_ms": command.effective_line_interval_ms, "prompt_timeout_seconds": command.effective_prompt_timeout,
            "lines": len(registered_model.split_lines(command.body))}


def _available_view(item: AvailableCommand) -> dict[str, Any]:
    return {**_command_view(item.command), "origin": item.origin, "is_global": item.is_global, "hidden_by": item.hidden_by or ""}


def _tree_data(folders: tuple[TreeFolder, ...], devices: devices_model.DeviceList | None = None,
               prefix: tuple[str, ...] = ()) -> list[dict[str, Any]]:
    """画面へ返すフォルダの木。フォルダごとに、パスと登録コマンドの件数（フォルダを消すと一緒に消える）も返す（REQ-28）。"""
    result: list[dict[str, Any]] = []
    for f in folders:
        path = (*prefix, f.name)
        folder = devices.folder(path) if devices is not None else None
        result.append({"name": f.name, "path": devices_model.folder_text(path),
                       "command_count": len(folder.commands) if folder is not None else 0,
                       "devices": [{"name": d.name, "kind": d.kind, "host": d.host} for d in f.devices],
                       "children": _tree_data(f.children, devices, path)})
    return result


@dataclass
class _Pending:
    """人の確認を待っている「知らない鍵」1件（合言葉と組）。

    例外そのものは覚えない（例外には呼び出しの記録が付き、その途中の処理が持つパスワードまで Python の中に残るため）。
    覚えるのは、段の情報・ホスト鍵・機器名だけ。受け入れるときに、これから「知らない鍵」の例外を作り直す。
    """

    passcode: str
    stage: StageInfo
    host_key: HostKeyInfo
    device_name: str | None
    target: object  # 確認を出したときの接続先（受け入れのときに同じかを確かめる）

    @property
    def fingerprint(self) -> str:
        return self.host_key.fingerprint

    def unknown(self) -> UnknownHostKey:
        """受け入れの口に渡す「知らない鍵」の例外を作り直す（投げない。呼び出しの記録は付かない）。"""
        return UnknownHostKey(self.stage, self.host_key, self.device_name)


@dataclass
class _PendingReplace:
    """人の確認を待っている「違う鍵」1件（受け入れ直しの確認）。例外そのものは覚えない（「知らない鍵」の確認待ちと同じ理由）。
    覚えるのは、段・古い指紋と種類・取り直した新しい鍵・機器名・記録の場所・打つ名前・間違えた回数。"""

    passcode: str
    stage: StageInfo
    expected_fingerprint: str
    expected_key_type: str | None
    host_key: HostKeyInfo
    device_name: str | None
    known_hosts: Path
    target: object  # 確認を出したときの接続先
    type_name: str  # 人が打つ名前（機器一覧の機器なら機器名、その場の接続ならホスト:ポート）
    attempts: int = 0

    def changed(self) -> ChangedHostKey:
        """差し替えの口に渡す「違う鍵」の例外を作り直す（投げない。呼び出しの記録は付かない）。"""
        return ChangedHostKey(self.stage, expected_fingerprint=self.expected_fingerprint,
                              actual_fingerprint=self.host_key.fingerprint, known_hosts=self.known_hosts,
                              host_key=self.host_key, device_name=self.device_name,
                              expected_key_type=self.expected_key_type)


def _name_key(text: str) -> str:
    """打った名前を比べる形（前後の空白と大文字・小文字を見ない）。"""
    return text.strip().casefold()


@dataclass
class _CommandPlan:
    """確認の画面に見せた登録コマンド1件（札と、見せた中身そのもの）。「送る」で札が合ったときだけ、この中身を送る（ファイルは読み直さない）。"""

    token: str
    spec: RunSpec


@dataclass
class _Live:
    """開いた端末1本（セッションの ID = `gen`）と、題の文に要る値。"""

    gen: int
    kind: str
    name: str
    marks: tuple[str, ...]  # 下げた設定の印（承認：自動・必ず承認オフ：…・鍵の自動許可・鍵を自動で許可）
    opened: OpenedTerminal | None = None
    ai_turn: bool = False  # AI の番の間だけ真（題に ` [AI 操作中]` を付ける）
    closed: bool = False  # 切断の知らせを見た
    paste_token: str | None = None  # 確認待ちの貼り付けの札（1件だけ。新しい貼り付けで置き換える）
    paste_text: str = ""
    auto_accepted: tuple[str, ...] = ()  # この接続で自動で許可した段（「2/3段目（…）」の文）
    device_alias: str | None = None  # 機器一覧で名前を変えたときの、新しい機器名（つなぎ直しで使う名前。REQ-28）
    command_plan: _CommandPlan | None = None  # 確認の画面に見せた登録コマンド（1件だけ。新しい確認で置き換える。REQ-26）
    run: RegisteredRun | None = None  # 今送っている登録コマンドの流れ
    sent_any: bool = False  # この接続で、人・貼り付け・登録コマンド・AI がもう何か送った（自動ログインの送信は数えない。REQ-31）
    login_problem: bool = False  # 自動ログインの失敗・取りやめの知らせを見た（REQ-31。切断でタブを閉じない理由の1つ）
    close_tab: bool = False  # 機器の側から切られたときに、画面がタブを閉じてよいか（Python が決める。REQ-31）
    in_device_list: bool = False  # 機器一覧から開いた接続か（AI に頼めるのはこの接続だけ。REQ-45）
    label: str = ""  # 接続先の文（ホスト:ポート。AI の欄の送り先の表示に使う）
    ai_opened: bool = False  # AI が登録の経路で新しく開いたタブ（題に「AI が開いた」を付ける。戻った後も残す。REQ-67）
    borrowed: bool = False  # AI が使用中（このタブでは AI 調査を始められない。REQ-67）
    # REQ-80：接続欄から直接つないだシリアルのポートと速さ（機器一覧から開いた接続・SSH・Telnet は空と 0。AI の欄が「シリアル」フォルダの決まりで使えるタブの目印）
    serial_port: str = ""
    serial_baud: int = 0
    resize_follows_global: bool = False  # 窓の大きさの知らせを全体の設定で決めた接続（機器の列が空・その場で打った接続）。全体の設定を保存すると、開いているタブにもすぐ効かせる

    @property
    def device_name(self) -> str:
        """機器一覧の機器の名前（名前を変えたときは新しい名前。その場で打った接続は空）。AI の欄が使う（``ai_pane.Target``）。"""
        if self.device_alias:
            return self.device_alias
        return self.opened.info.device_name if self.opened is not None else ""

    @property
    def running(self) -> bool:
        return self.run is not None and not self.run.finished

    def title(self, *, ai_turn: bool | None = None) -> str:
        return make_title(self.name, self.kind, ai_turn=self.ai_turn if ai_turn is None else ai_turn, marks=self.marks, ai_opened=self.ai_opened)


class Api:
    """画面から呼べるメソッド。端末は番号（`gen`）ごとに何本でも持てる。"""

    def __init__(self, *, known_hosts: Path, log_settings: LogSettings, notifier: ScreenNotifier,
                 opener: Opener = open_terminal, folder_opener: FolderOpener = open_folder,
                 file_opener: FileOpener = open_file,
                 config_error: str = "", devices_file: Path | None = None,
                 paste_delays: tuple[int, int] = (0, 0), title_setter: TitleSetter | None = None,
                 answer_timeout: float = ANSWER_TIMEOUT_SECONDS, credentials_file: Path | None = None,
                 secret_store: SecretStore | None = None, audit_file: Path | None = None,
                 config_file: Path | None = None, profiles_file: Path | None = None,
                 detection_error: str = "", commands_file: Path | None = None,
                 run_options: dict[str, Any] | None = None, comfort: Comfort | None = None,
                 log_directory: Callable[[str], Path] | None = None,
                 clipboard_reader: ClipboardReader = read_clipboard_text,
                 folder_chooser: FolderChooser | None = None, file_chooser: FileChooser | None = None,
                 storage_session: StorageSession | None = None, window_closer: Callable[[], None] | None = None,
                 locations: Locations | None = None, text_saver: TextSaver | None = None,
                 ai_hooks: AiHooks | None = None, cli_chooser: Callable[[str], "str | None"] | None = None,
                 table_chooser: Callable[[str], "str | None"] | None = None,
                 template_chooser: Callable[[str], "str | None"] | None = None,
                 profiles_file_chooser: Callable[[str], "str | None"] | None = None,
                 place_opener: PlaceOpener = open_existing_folder, voice_hooks: VoiceHooks | None = None,
                 font_lister: Callable[[], list[str]] = monospace_font_choices,
                 platform: str | None = None, gui: Gui | None = None,
                 icon_follow: Callable[[bool], None] | None = None,
                 update_checker: Callable[[], UpdateStatus] | None = None,
                 release_opener: Callable[[str], Any] | None = None,
                 update_hooks: UpdateHooks | None = None, update_started: str | None = None,
                 update_failed: str | None = None) -> None:
        self._known_hosts = known_hosts
        # REQ-89：新しい版の確認（check_latest を呼ぶ関数）と、Releases のページを開く関数（テストでは偽物）。
        # 起動時の確認は1つの起動の中で1回だけ（鍵つきの印）。確認の結果のページの URL は、開いてよい頭のものだけ覚える（画面から URL は受けない）
        self._update_checker = update_checker if update_checker is not None else (lambda: check_latest(__version__))
        self._release_opener = release_opener
        self._update_lock = threading.Lock()
        self._update_startup_done = False
        self._update_page_url = RELEASES_PAGE_URL
        self._update_last: UpdateStatus | None = None  # 最後の確認の結果（［更新する］は、これが「新しい版がある」のときだけ動く。画面からは受けない。REQ-90）
        self._window_closer = window_closer
        # REQ-76：キャラクターの設定（``[gui] character``）と、動いている間のアイコンを切り替える関数（launch.py が渡す。保存で値が変わったときだけ呼ぶ）
        self._gui: Gui = gui if gui is not None else Gui()
        self._icon_follow = icon_follow
        # REQ-70：フォント名のプルダウン（等幅のフォントの一覧。OS から初めて集めたときに覚える。テストでは偽物）と、OS の名前（mac・windows・other。⌘ と Ctrl の出し分け）
        self._font_lister = font_lister
        self._font_choices: list[str] | None = None
        self._platform = platform_name(platform)
        self._place_opener = place_opener
        # REQ-45：AI に頼む欄。データ・設定の置き場所（作業記録・LLM の設定を読む）と、報告のテキストの保存先を決める窓（launch.py が渡す）。
        # ai_hooks は時計・LLM の接続などの差し替え（テスト用。画面の引数にはしない）
        self._locations = locations
        # REQ-61：使用中の印（いま書いている端末ログ・AI の作業記録の一覧。データのフォルダの in-use/<プロセスの番号>.json）。
        # 作業の記録の退避の4つの操作が、ここに挙がっているファイルを消さない。置き場所が決まっていなければ置かない
        self._in_use = InUseMarker(locations.data_dir) if locations is not None else None
        self._text_saver = text_saver
        # REQ-75：案件資料の検索（PartsPilot-rag）の呼び出し口。CLI の場所は、音声入力と同じ設定（comfort.voice_partspilot_cli）。
        # フォルダの設定の窓の案件の一覧・索引の更新（``RagFolderOps``）は窓に1つ。AI が検索する作業は、作業のたびに ``RagService`` を1つ作る（AiPanes の中）
        self._rag = (getattr(ai_hooks, 'rag', None) if ai_hooks is not None else None) or RagService(lambda: self._comfort.voice_partspilot_cli)
        self._rag_ops = RagFolderOps(self._rag)
        self._app_panes: set[int] = set()  # REQ-96：接続していないタブの AI の欄の番号（接続の通し番号と同じ数え方で振る。重ならない）
        self._ai = AiPanes(notifier.event, locations, audit_file, ai_hooks, rag_cli=lambda: self._comfort.voice_partspilot_cli,
                           book_provider=lambda: self._book,  # 乗り込みの自動ログインも、画面の保管庫を使う（REQ-65）
                           tabs_provider=lambda: self._ai_tabs,  # 経路 A（AI が新しいタブを開く）の口（REQ-67）
                           app_host=AppHost(  # REQ-96：AI の欄から頼むアプリの操作が通る、画面のボタンと同じ処理への口（ログの口の中身はそのまま呼ぶ）
                               tabs=self._app_tabs, devices=self._app_devices, log_pause=self.log_pause, log_resume=self.log_resume,
                               log_switch_defaults=self.log_switch_defaults, log_switch=self._log_switch_requested, open_log_file=self.open_log_file,
                               open_log_folder=self.open_log_folder, blocked=self._app_blocked,
                               # REQ-97：機器の一括登録・戻し。登録は画面の取り込みと別の確認待ち（AI 用）を使い、どちらも出どころ import・requested_by ai で共通の流れへ渡す
                               device_list=self._app_device_list, defaults=self._import_defaults, known_credentials=self._app_known_credentials,
                               known_secrets=self._app_known_secrets,  # REQ-101：作業記録・監査ログ・LLM の答えの記録の伏せ字に使う、資格情報ストアの値（送る一覧には効かせない）
                               devices_import=lambda: self._ai_device_import,
                               edit_devices=lambda operate: self._edit_devices(operate, placement.SOURCE_SCREEN, REQUESTED_BY_AI),
                               after_confirm=self._after_confirm,
                               # REQ-98：今ある機器・フォルダの編集・戻し。試しの計画（札を作らない）と、最後に保存した値を引く口（どちらも内部の口。画面からは呼べない）
                               preview_edit=self._app_preview_edit, saved_lookup=self._app_saved_lookup,
                               # REQ-99：登録コマンド・表示・接続とログの既定値。今の設定を読み直す口と、画面の保存と同じ3つの口（内部の口。画面の JS からは呼べない）
                               settings_state=self._app_settings_state, commands_save=self.commands_save, comfort_save=self.comfort_save,
                               comfort_extra_save=self.comfort_extra_save))
        self._ai_tabs = AiTabs(notifier.event, live_of=self._live_of, candidates=self._device_lives, close_live=self._close_live,
                               pane_running=self._pane_running)
        # REQ-31：クリップボードを Python の側で読む関数（テストでは偽物）と、ログの置き場所を選ぶ窓（pywebview。launch.py が渡す）
        self._clipboard_reader = clipboard_reader
        self._folder_chooser = folder_chooser
        # 端末ログの置き場所を、設定の値（空なら既定）から決める関数（REQ-30。「端末ログ」のタブで保存したら、次の接続から効かせる）
        self._log_directory = log_directory
        # 表示とキー（REQ-27）。`comfort_save` が保存したら、ここをすぐ入れ替える（開いているセッションにも効く）
        self._comfort: Comfort = comfort if comfort is not None else Comfort()
        # 起動のときの置き場所が既定（設定の値が空）だったなら、それを覚える。決める関数を渡されていなくても、置き場所を空にしたら既定へ戻せる
        self._default_log_directory: Path | None = log_settings.directory if not self._comfort.terminal_log_dir else None
        # 登録コマンド（REQ-26）。全体の一覧は commands.toml、フォルダの一覧は devices.json。run_options は送る流れの時計などの差し替え（テスト用）
        self._commands_file = commands_file
        self._run_options = dict(run_options or {})
        # 保護された設定（REQ-25）。効く値はファイルと監査ログから決める。変える口は `protected_plan`・`protected_apply` だけ
        self._paths = ProtectedPaths(config_file, devices_file, audit_file)
        self._profiles_file = profiles_file
        self._detection_error = detection_error  # 起動時の検出で、監査ログに書けなかったときの文
        self._stage_lock = threading.Lock()
        self._stage_announced: str | None = self._read_stage()  # REQ-86：全タブへ最後に知らせた承認モード（変わったときだけ ai_stage_changed を送る）
        self._plans: OrderedDict[str, change.ChangePlan] = OrderedDict()
        # REQ-63：承認の画面の「常に承認」で作った変更の札 → (接続の通し番号, 問いの ID)。確認の画面で人が「変更する」を押して書けたときだけ、その問いに「保存が済んだ」と知らせる
        self._always_tokens: dict[str, tuple[int, str]] = {}
        # 監査ログ（REQ-24）。ホスト鍵を受け入れたときに host_key_accepted を書く。場所が無いときは受け入れを断る
        self._audit = AuditLog(audit_file, entrance="gui") if audit_file is not None else None
        self._log_settings = log_settings
        self._notifier = notifier
        self._opener = opener
        self._folder_opener = folder_opener
        self._file_opener = file_opener
        self._config_error = config_error
        self._devices_file = devices_file
        self._paste_line_delay_ms, self._paste_char_delay_ms = paste_delays
        self._title_setter = title_setter
        if secret_store is None:
            # 控え（REQ-69）は資格情報の一覧と同じフォルダの secret-index.json。場所が決まっていなければ控えなし
            secret_store = SwitchableSecretStore(index=SecretIndex.beside(credentials_file) if credentials_file is not None else None)  # 覚え方のモードで、OS の保管庫とメモリの保管庫を入れ替えられる（REQ-33）
        self._book: CredentialBook | None = None
        if credentials_file is not None:  # 資格情報（REQ-23）。keyring はつなぐ・使うときに読む
            self._book = CredentialBook(credentials_file, devices_file, secret_store)
        self._credentials_file = credentials_file
        # 設定の書き出し・取り込み（REQ-32）。場所が1つでも決まっていなければ、口は断る。ファイルを選ぶ窓は launch.py が渡す
        transfer_paths = None
        if (config_file is not None and devices_file is not None and credentials_file is not None and commands_file is not None
                and audit_file is not None):
            transfer_paths = TransferPaths(config_file, devices_file, credentials_file, commands_file, known_hosts, audit_file,
                                           config_file.parent / "backup")
        self._transfer = ConfigTransfer(transfer_paths, self._audit, secret_store, file_chooser)
        # 設定の覚え方（REQ-33）。launch.py がモードに合わせて始めたものを渡す。渡されなければ、①（完全に覚える）の状態にする
        self._storage_session = storage_session
        if self._storage_session is None and transfer_paths is not None:
            self._storage_session = StorageSession(
                transfer_paths, self._audit, secret_store if isinstance(secret_store, SwitchableSecretStore) else None)
        self._storage: StorageControl | None = None
        if self._storage_session is not None:
            self._transfer.set_session(self._storage_session)
            self._storage = StorageControl(self._storage_session, self._transfer, event=notifier.event,
                                           folder_opener=folder_opener, window_closer=window_closer,
                                           before_close=self._shutdown)
        # REQ-90：［更新する］の流れ（gui/update_control.py）。起動の引数（--update-started・--update-failed）は launch.py が渡す
        self._update = UpdateControl(event=notifier.event, status=lambda: self._update_last, counts=self._update_counts,
                                     notes=lambda: storage_notes(self._storage_session), save_before_close=self._update_save_before_close,
                                     close_app=self._update_close_app, hooks=update_hooks, update_started=update_started,
                                     update_failed=update_failed)
        # REQ-57：設定の窓の「AI」タブ（LLM のプロファイルの登録・役割ごとのプロファイル）。窓ごとの状態は gui/llm_settings.py が持つ
        self._llm = LlmSettings(locations, event=notifier.event, hooks=getattr(self._ai, "_hooks", None), cli_chooser=cli_chooser,
                                profiles_file_chooser=profiles_file_chooser,
                                storage_mode=lambda: str(self._storage_state().get("mode", "persistent")))
        # REQ-59：AI の欄の音声入力（PartsPilot の voice-serve の子プロセスを窓に1つ。中身は gui/voice.py）。voice_hooks は差し替え（テスト用）
        self._voice = VoiceHub(notify=notifier.event, locations=locations, comfort=lambda: self._comfort, target_of=self._ai_live,
                               pane_of=self._ai.pane, config_file=config_file, on_comfort_saved=self._voice_saved, hooks=voice_hooks)
        # REQ-78：機器一覧の取り込み（UnisonPilot の台帳の CSV を含む）。ファイルを選ぶ窓（launch.py が渡す）・確認・取り込みの3つの口
        self._device_import = DeviceImport(
            devices_file=devices_file, credentials_file=credentials_file, defaults=self._import_defaults,
            table_chooser=table_chooser, template_chooser=template_chooser, edit_devices=lambda operate: self._edit_devices(operate, placement.SOURCE_IMPORT))
        # REQ-97：AI の欄の一括登録が使う取り込みの口（確認待ちは、画面の取り込みとは別に1つ。書くときの出どころは import、requested_by は ai。ファイルを選ぶ窓は持たない）
        self._ai_device_import = DeviceImport(
            devices_file=devices_file, credentials_file=credentials_file, defaults=self._import_defaults, table_chooser=None,
            edit_devices=lambda operate: self._edit_devices(operate, placement.SOURCE_IMPORT, REQUESTED_BY_AI))
        self._plan_hooks: dict[str, Callable[[dict[str, Any]], None]] = {}  # 確認の窓で書けたときに呼ぶ処理（確認の札 → 処理。AI の登録・戻しが、書けたことを覚えるため）
        self._remove_ask: tuple[str, str] | None = None  # 消す確認の（名前, 合言葉）。1件だけ
        self._asker = PromptBroker(notifier.event, timeout=answer_timeout)
        self._lock = threading.Lock()
        self._live: dict[int, _Live] = {}
        self._generation = 0
        self._pending: OrderedDict[str, _Pending] = OrderedDict()
        self._replace_pending: OrderedDict[str, _PendingReplace] = OrderedDict()
        self._chosen_log_places: list[str] = []  # ログの切り替えの［参照］で人が選んだ場所（切り替えの保存先として受けるのは、ここと今・設定の置き場所だけ）
        # 閉じた接続の AI の欄は、作業が止まってから捨てる（添付の原文などを終了まで持たない）。捨てた後も、報告の書き出しのために報告の文だけ覚える
        self._closed_reports: OrderedDict[int, tuple[str, str]] = OrderedDict()  # 接続の通し番号 → (作業の ID, 報告の文)
        self._shutdown_started = False
        self._shutdown_done = threading.Event()  # 閉じるときの後始末が終わった印（launch.py がこれを待ってから終わる）

    # ------------------------------------------------------------ 画面から呼ぶもの（PUBLIC_NAMES）

    def app_info(self) -> dict[str, Any]:
        """起動の情報：ログのフォルダ・設定ファイルの誤りなどを返す。"""
        edits, problem = self._manual_edit_view()
        return {"ok": True, "version": __version__, "platform": self._platform,
                "log_directory": str(self._log_settings.directory), "config_error": self._config_error,
                "can_connect": not self._config_error,
                "devices_file": str(self._devices_file) if self._devices_file is not None else "",
                # REQ-25：手での書き換え（画面で確かめるまで、下げた値は効いていない）と、監査ログの問題
                "manual_edits": edits, "manual_edit_count": len(edits), "audit_problem": problem,
                "detection_error": self._detection_error,
                # REQ-27：表示とキー（画面が開いている全部のタブに当てる）
                "display": self._display_view(),
                # REQ-30：接続の既定値・機器一覧の幅・端末ログの設定
                "comfort_extra": self._comfort_extra_view(),
                # REQ-33：設定の覚え方（モード・状態・ファイルの場所・書き戻していないか）
                "storage": self._storage_state()}

    def connect(self, params: dict[str, Any]) -> dict[str, Any]:
        """接続する（同時に何本でも開ける）。SSH のホスト鍵が記録に無ければ `code: host_key_unknown`（指紋と合言葉つき）を返す。

        `params` は、その場で打つ接続（kind・host・…）か、機器一覧から選んだ接続（`device_name`・columns・rows）。
        """
        return self._connect(params, None)

    def accept_and_connect(self, params: dict[str, Any], passcode: str, fingerprint: str) -> dict[str, Any]:
        """人が指紋を確かめて「受け入れて接続」を押したとき。合言葉と指紋が、覚えているものと同じときだけ記録して開き直す。"""
        return self._connect(params, (passcode, fingerprint))

    def cancel_host_key(self, passcode: str) -> dict[str, Any]:
        """「知らない鍵」の確認を取り消す（その合言葉を捨てる）。"""
        with self._lock:
            self._take_pending(passcode)
            if isinstance(passcode, str):
                found = self._find_replace(passcode)
                if found is not None:
                    self._replace_pending.pop(found.passcode, None)  # 受け入れ直しの確認も、同じ口で取り消せる
        return {"ok": True}

    def send_input(self, gen: int, text: str) -> dict[str, Any]:
        """打った文字を送る（人の打鍵）。ちょうど Ctrl+C の1文字は、送信の口が優先の口へ回す。"""
        if isinstance(gen, bool) or not isinstance(gen, int):
            return _bad_request("session_id")
        live = self._live_of(gen)
        if live is None or live.opened is None:
            return failure("not_connected", "接続していません")
        if not isinstance(text, str):
            return _bad_request("text")
        live.opened.session.send_keys(text)
        return {"ok": True}

    def input_action(self, gen: int, key: str, selected: bool) -> dict[str, Any]:
        """キーの判断（REQ-27）。`key` は ctrl_c・ctrl_v・right_click・selection、`selected` は文字を選んでいるか。
        手元の設定で、`action` に「copy（コピー）・paste（貼り付け）・sent（機器へ送った）・none（何もしない）」を返す。
        送る動き（選ばずに Ctrl+C・`ctrl_v = send` の Ctrl+V）は、ここで人の打鍵として送る（Ctrl+C は優先の口を通る）。
        接続していないセッションには送らず、貼り付けにもせず、何もしない（コピーは、端末に残った文字のために返す）。"""
        if isinstance(gen, bool) or not isinstance(gen, int):
            return _bad_request("session_id")
        if not isinstance(key, str) or key not in terminal_keys.KEYS:
            return _bad_request("key")
        if not isinstance(selected, bool):
            return _bad_request("selected")
        comfort = self._comfort  # 呼び出しの間に設定が入れ替わっても、同じ値で決める
        action = terminal_keys.decide(key, selected=selected, ctrl_v=comfort.ctrl_v.value,
                                      copy_on_select=comfort.copy_on_select, right_click_paste=comfort.right_click_paste)
        if action == terminal_keys.ACTION_COPY:
            return {"ok": True, "action": "copy"}
        live = self._live_of(gen)
        if live is None or live.opened is None:
            return {"ok": True, "action": "none"}
        if action == terminal_keys.ACTION_PASTE:
            return {"ok": True, "action": "paste"}
        if action == terminal_keys.ACTION_SEND:
            char = terminal_keys.CTRL_C_CHAR if key == terminal_keys.KEY_CTRL_C else terminal_keys.CTRL_V_CHAR
            live.opened.session.send_keys(char)
            return {"ok": True, "action": "sent"}
        return {"ok": True, "action": "none"}

    def comfort_save(self, values: dict[str, Any]) -> dict[str, Any]:
        """設定の窓の「表示とキー」の保存（REQ-27）。`values` は font_family・font_size・color_scheme・ctrl_v・copy_on_select・
        right_click_paste のうち、保存する欄。渡された欄だけを確かめ、config.toml のその欄だけを書き換える（安全の欄は、ファイルにある値のまま）。
        保存できたら手元の設定をすぐ入れ替え、新しい値（`display`）を返す。知らない欄・誤った値・設定ファイルの場所が無い・ファイルが読めない・
        書けないときは、ファイルを書かずに誤りを返す。保護された設定ではないので、監査ログには書かない。"""
        try:  # 保存の処理は settings/comfort_edit.py（CLI の config set と共有。REQ-34）
            updated, _parsed = comfort_edit.save_display(self._paths.config_file, values)
        except comfort_edit.ComfortEditError as exc:
            return failure(exc.code, exc.message)
        self._comfort = updated.comfort
        self._gui_saved(updated.gui)  # REQ-76：キャラクターの設定（[gui]）
        return {"ok": True, "display": self._display_view()}

    def _gui_saved(self, gui: Gui) -> None:
        """``[gui]`` を保存したあと：手元の値を入れ替え、値が変わったときだけ、動いている間のアイコンを切り替える。
        切り替えが失敗しても保存は成功のまま（例外は外へ出さず、知らせもしない）。"""
        changed = gui.character != self._gui.character  # REQ-89：auto_update_check だけが変わったときは切り替えない
        self._gui = gui
        if changed and self._icon_follow is not None:
            try:
                self._icon_follow(gui.character)
            except Exception:  # noqa: BLE001 - 替えられないときは何も知らせない
                pass

    def comfort_extra_save(self, values: dict[str, Any]) -> dict[str, Any]:
        """設定の窓の「接続」「端末ログ」のタブと、機器一覧の幅の保存（REQ-30）。`values` は default_legacy_ssh・default_encoding・
        default_enter・default_backspace・terminal_log_dir・terminal_log_timestamp・terminal_log_omit_pager・devices_pane_width のうち、
        保存する欄。渡された欄だけを確かめ、config.toml のその欄だけを書き換える（安全の欄と表示とキーは、ファイルにある値のまま）。
        保存できたら手元の設定をすぐ入れ替え、端末ログの設定は次の接続から効かせる（開いている接続のログは変えない。ログファイルを切り替えたときは、新しいファイルから効く）。新しい値（`comfort_extra`）を返す。
        知らない欄（表示とキー・安全の欄を含む）・誤った値・設定ファイルの場所が無い・ファイルが読めない・書けないときは、ファイルを書かずに誤りを返す。
        保護された設定ではないので、監査ログには書かない。"""
        try:  # 保存の処理は settings/comfort_edit.py（CLI の config set と共有。REQ-34）
            updated, parsed = comfort_edit.save_extra(self._paths.config_file, values)
        except comfort_edit.ComfortEditError as exc:
            return failure(exc.code, exc.message)
        self._comfort = replace(self._comfort, **{key: getattr(updated.comfort, key) for key in parsed})
        if "paste_line_delay_ms" in parsed or "paste_char_delay_ms" in parsed:  # 次の貼り付けから効く
            self._paste_line_delay_ms = self._comfort.paste_line_delay_ms
            self._paste_char_delay_ms = self._comfort.paste_char_delay_ms
        if "resize_notice_after_connect" in parsed:  # 「すべての接続に適用される設定」：開いているタブにも、次の窓の大きさの変更から効かせる（機器の列で決めた接続は、その列のまま）
            with self._lock:
                sessions = [live.opened.session for live in self._live.values()
                            if live.resize_follows_global and live.opened is not None and not live.closed]
            for session in sessions:
                session.set_notify_resize(self._comfort.resize_notice_after_connect)
        if any(key.startswith("terminal_log_") for key in parsed):
            comfort = self._comfort
            self._log_settings = replace(self._log_settings, directory=self._resolve_log_directory(comfort.terminal_log_dir),
                                         timestamps=comfort.terminal_log_timestamp, omit_pager=comfort.terminal_log_omit_pager,
                                         name_format=comfort.terminal_log_name_format, plain=comfort.terminal_log_plain)
        return {"ok": True, "comfort_extra": self._comfort_extra_view()}

    def _resolve_log_directory(self, configured: str) -> Path:
        if self._log_directory is not None:
            return self._log_directory(configured)
        if configured:
            return Path(os.path.expanduser(configured))
        # 空は既定へ。起動のときも既定だったならその場所、そうでなければ（起動のとき置き場所が書いてあり、関数も無い）今の場所のまま
        return self._default_log_directory if self._default_log_directory is not None else self._log_settings.directory

    def _comfort_extra_view(self) -> dict[str, Any]:
        """画面へ返す、接続の既定値・機器一覧の幅・端末ログの設定と、選べる値（`log_directory` は次の接続から使う置き場所）。"""
        comfort = self._comfort
        return {"default_legacy_ssh": comfort.default_legacy_ssh, "default_encoding": comfort.default_encoding,
                "default_enter": comfort.default_enter, "default_backspace": comfort.default_backspace,
                "close_tab_on_disconnect": comfort.close_tab_on_disconnect,
                "resize_notice_after_connect": comfort.resize_notice_after_connect,
                "paste_line_delay_ms": self._paste_line_delay_ms, "paste_char_delay_ms": self._paste_char_delay_ms,
                "devices_pane_width": comfort.devices_pane_width, "terminal_log_dir": comfort.terminal_log_dir,
                "terminal_log_timestamp": comfort.terminal_log_timestamp, "terminal_log_omit_pager": comfort.terminal_log_omit_pager,
                "terminal_log_name_format": comfort.terminal_log_name_format, "terminal_log_plain": comfort.terminal_log_plain,
                "log_name_example": _log_name_example(comfort.terminal_log_name_format),
                "log_directory": str(self._log_settings.directory),
                "choices": {"encodings": list(CONNECT_ENCODINGS), "enters": list(CONNECT_ENTERS),
                            "backspaces": list(CONNECT_BACKSPACES)},
                "pane_width_min": PANE_WIDTH_MIN, "pane_width_max": PANE_WIDTH_MAX}

    def _display_view(self) -> dict[str, Any]:
        """画面へ返す「表示とキー」の値：書いてある字体の名前・実際に使う字体の指定・OS の既定の字体の名前・ほかの6つ（貼り付けの確認を含む）。"""
        comfort = self._comfort
        return {"font_family": comfort.font_family, "font_stack": font_stack(comfort.font_family),
                "default_fonts": list(default_font_families()), "font_size": comfort.font_size,
                "color_scheme": comfort.color_scheme.value, "ctrl_v": comfort.ctrl_v.value,
                "copy_on_select": comfort.copy_on_select, "right_click_paste": comfort.right_click_paste,
                "paste_confirm": comfort.paste_confirm, "scrollback_lines": comfort.scrollback_lines, "cursor_style": comfort.cursor_style,
                # REQ-82 件33：プロンプトの色（画面の側で、表示の直前にだけ付ける）
                "prompt_color_enabled": comfort.prompt_color_enabled, "prompt_color": comfort.prompt_color,
                # REQ-76：キャラクターを出すか（[gui] character）と、その名前（名前は gui/character.py の1か所だけ）
                "character": self._gui.character, "character_name": CHARACTER_NAME}

    def resize(self, gen: int, columns: int, rows: int) -> dict[str, Any]:
        """窓の大きさ（桁・行）をそのセッションへ渡す（SSH は窓の大きさの変更、Telnet は NAWS）。"""
        if isinstance(gen, bool) or not isinstance(gen, int):
            return _bad_request("session_id")
        live = self._live_of(gen)
        if live is None or live.opened is None:
            return {"ok": True}
        try:
            live.opened.session.resize(columns, rows)
        except ValueError:
            return _bad_request("columns, rows")
        except Exception as exc:  # noqa: BLE001 - 切れかけの接続で窓の大きさを伝えられないことがある
            return failure("resize_failed", f"ウィンドウサイズを機器に通知できませんでした（{type(exc).__name__}）")
        return {"ok": True}

    def display_done(self, count: int, generation: int) -> dict[str, Any]:
        """画面が描き終えた文字の数。接続の通し番号が開いているセッションのものと同じときだけ、そのセッションの水位に渡す。"""
        if (isinstance(count, bool) or not isinstance(count, int) or isinstance(generation, bool)
                or not 0 <= count <= MAX_DISPLAY_DONE_CHARS):  # 負の数・あり得ない大きさは、水位を狂わせないよう受けない
            return _bad_request("count, generation")
        live = self._live_of(generation) if isinstance(generation, int) else None
        if live is not None and live.opened is not None:
            live.opened.session.display_done(count)
        return {"ok": True}

    def disconnect(self, gen: int) -> dict[str, Any]:
        """そのセッションを閉じる（セッションを閉じてから端末ログを閉じる。機器へは何も書かない）。何度呼んでもよい。"""
        if isinstance(gen, bool) or not isinstance(gen, int):
            return _bad_request("session_id")
        live = self._live_of(gen)
        # REQ-31：人が切ったら、設定がオンならタブを閉じる印を返す（画面は印に従う）。AI の番の途中は閉じない（結果と理由を見せるため）
        close_tab = self._comfort.close_tab_on_disconnect and not (live is not None and live.ai_turn)
        self._asker.cancel_gen(gen)
        result: dict[str, Any] = {"ok": True, "close_tab": close_tab}
        if live is not None and live.ai_turn:  # AI の番の途中で切った：「AI 操作中」を外した題を返す（後から送る題の知らせは、画面が古い番号として捨てる。REQ-93）
            result["title"] = live.title(ai_turn=False)
        self._close_live(gen)
        return result

    def open_log_folder(self, gen: int | None = None) -> dict[str, Any]:
        """端末ログのフォルダを OS のファイル管理アプリで開く。`gen` を渡すと、そのタブの今のログのフォルダ（切り替えた後は新しい置き場所）。
        渡さない・開いていないタブなら、設定の置き場所。"""
        directory = self._log_settings.directory
        live = self._live_of(gen) if isinstance(gen, int) and not isinstance(gen, bool) else None
        if live is not None and live.opened is not None:
            directory = live.opened.log.directory
        try:
            self._folder_opener(directory)
        except OSError as exc:
            return failure("open_folder_failed", f"ログフォルダを開けませんでした：{directory}"
                                                 f"（{exc.strerror or exc}）")
        return {"ok": True}

    def open_log_file(self, gen: int) -> dict[str, Any]:
        """そのタブの今の生ログ（①）のファイルを、OS の既定のアプリで開く（REQ-85「ログを表示」）。開くのは Python が持っている場所だけで、
        画面からパスは受けない。接続していなければ `not_connected`、生ログがまだ無ければ `log_not_found`、開けなければ `open_file_failed`。"""
        target = self._log_target(gen)
        if isinstance(target, dict):
            return target
        _, opened = target
        path = opened.raw_log_path
        if path is None:
            return failure("log_not_found", "ログファイルがまだありません")
        try:
            self._file_opener(path)
        except OSError as exc:
            return failure("open_file_failed", f"ログファイルを開けませんでした：{path}（{exc.strerror or exc}）")
        return {"ok": True}

    # ---- 端末ログの一時停止・再開・ファイルの切り替え（REQ-31）

    def _log_target(self, gen: object) -> tuple[_Live, OpenedTerminal] | dict[str, Any]:
        if isinstance(gen, bool) or not isinstance(gen, int):
            return _bad_request("session_id")
        live = self._live_of(gen)
        if live is None or live.opened is None:
            return failure("not_connected", "接続していません")
        return live, live.opened

    @staticmethod
    def _log_view(opened: OpenedTerminal) -> dict[str, Any]:
        """画面へ返す端末ログの状態：``state``（recording・paused・failed）・今の置き場所・①②のファイル名。"""
        return {"state": opened.log.state, "directory": str(opened.log.directory), **Api._log_names(opened)}

    def log_pause(self, gen: int) -> dict[str, Any]:
        """そのタブの端末ログを一時停止する（人が止める）。先に AI の送信だけを止め、そのあと①②への書き込みを止める。
        人のキー入力・貼り付け・登録コマンドは止めない。もう止めていれば何もしない。"""
        target = self._log_target(gen)
        if isinstance(target, dict):
            return target
        _, opened = target
        try:
            opened.log.pause()
        except (LogSwitchError, TimeoutError) as exc:
            return failure("log_error", f"端末ログを停止できませんでした（{getattr(exc, 'message', None) or exc}）")
        return {"ok": True, "log": self._log_view(opened)}

    def log_resume(self, gen: int) -> dict[str, Any]:
        """一時停止を終わらせる（止めていた時間が②に1行残り、AI の送信を再開できる）。止めていなければ何もしない。"""
        target = self._log_target(gen)
        if isinstance(target, dict):
            return target
        _, opened = target
        try:
            opened.log.resume()
        except (LogSwitchError, TimeoutError) as exc:
            return failure("log_error", f"端末ログを再開できませんでした（{getattr(exc, 'message', None) or exc}）")
        return {"ok": True, "log": self._log_view(opened)}

    def serial_probe_speed(self, port: str, data_bits: int = 8, parity: str = "none", stop_bits: int = 1) -> dict[str, Any]:
        """シリアルの速度を自動で探す（画面のボタン。よく使う速度で順に開き、Enter を1回ずつ送って、答えが読める速度を返す）。
        シリアルでつないでいるタブがあるときは断る（同じポートを2つで開いて、つないでいる機器へ Enter を送らないため）。"""
        if not isinstance(port, str) or not port.strip():
            return failure("invalid_input", "シリアルポートを選択してください")
        if data_bits not in (7, 8) or stop_bits not in (1, 2) or parity not in ("none", "even", "odd", "mark", "space"):
            return failure("invalid_input", "データビット・パリティ・ストップビットの値を読み取れません")
        if any(opened.info.kind == "serial" for opened in self._opened.values()):  # _opened は属性（呼ばない）
            return failure("serial_in_use", "シリアルで接続中のタブがあります。切断してから検出してください")
        from commandpilot.terminal.errors import Unreachable
        from commandpilot.terminal.link import resolve_serial_device
        from commandpilot.terminal.link.serial_probe import best_speed, probe_speeds

        try:
            device = resolve_serial_device(port.strip())
        except Unreachable as exc:
            return failure("serial_not_found", screen_text(str(exc)))
        tries = probe_speeds(device, data_bits=data_bits, parity=parity, stop_bits=stop_bits)
        best = best_speed(tries)
        errors = sorted({item.error for item in tries if item.error})
        return {"ok": True, "speed": best, "errors": errors,
                "tries": [{"speed": item.speed, "received": item.received, "readable": item.readable,
                           "ratio": round(item.readable_ratio, 2)} for item in tries]}

    def log_name_suggest(self, wish: str) -> dict[str, Any]:
        """端末ログのファイル名の規則を、今使う LLM のプロファイルに考えてもらう（設定の窓のボタン。送るのは希望の文だけ。保存はしない）。"""
        if self._locations is None:
            return failure("no_settings", "設定フォルダが決まっていないため、AI アシスタントを開始できません")
        from commandpilot.flows.log_name_suggest import suggest

        if not isinstance(wish, str):
            return _bad_request("wish")
        if len(wish) > MAX_LOG_NAME_WISH_CHARS:
            return failure("invalid_input", f"希望の文が長すぎます（{MAX_LOG_NAME_WISH_CHARS} 文字まで）")
        hooks = self._ai_hooks_for_llm()
        result = suggest(self._locations, wish, **hooks)
        if not result.get("ok"):
            return failure(str(result.get("code") or "llm_failed"), str(result.get("message") or "ファイル名の形式を作成できませんでした"))
        example = _log_name_example(result["rule"])
        return {"ok": True, "rule": result["rule"], "explanation": result["explanation"], "profile": result["profile"], "example": example}

    def _ai_hooks_for_llm(self) -> dict[str, Any]:
        hooks = getattr(self._ai, "_hooks", None)
        if hooks is None:
            return {}
        return {"environ": hooks.environ, "key_loader": hooks.key_loader, "client_factory": hooks.client_factory, "places": hooks.places}

    def log_switch_defaults(self, gen: int) -> dict[str, Any]:
        """ログのファイルの切り替えの窓の初めの値：新しい名前（今の設定のファイル名の形式で、切り替える時刻のもの）と、今の設定の保存先
        （接続した後に設定で変えていれば、変えた先。2026-12-08）。止めているときだけ。"""
        target = self._log_target(gen)
        if isinstance(target, dict):
            return target
        _, opened = target
        if opened.log.state != "paused":
            return failure("log_not_paused", "記録中はログファイルを切り替えられません。先にログを一時停止してください")
        info = opened.info
        try:
            suggested = log_stem(local_now(), info.device_name, info.host, info.kind, self._log_settings.name_format)
        except ValueError:
            suggested = log_stem(local_now(), info.device_name, info.host, info.kind)
        return {"ok": True, "name": suggested,
                "directory": str(self._log_settings.directory)}

    def log_switch(self, gen: int, name: str, directory: str) -> dict[str, Any]:
        """止めている間に、新しい①②へ切り替えて再開する。`name` は新しいファイルの名前（拡張子なし。使えない文字は ``_`` に直す）、
        `directory` は置き場所（絶対パス。空なら今の置き場所）。上書きしない（同じ名前なら ``_2``）。記録中・名前が使えない・作れないときは、
        止めたまま・古いファイルもそのままで、誤りを返す。
        画面から受ける保存先は、今の置き場所・設定の置き場所・［参照］（Python のフォルダを選ぶ窓）で選んだ場所だけ（画面の申告だけで好きな場所へ書かせない）。"""
        return self._switch_log(gen, name, directory, check_place=True)

    def _log_switch_requested(self, gen: int, name: str, directory: str) -> dict[str, Any]:
        """AI の欄から頼まれたログの切り替え（REQ-96。内部の口。画面の JS からは呼べない）。保存先は、利用者が依頼の文（か AI の問いへの答え）に
        書いた道だけを、呼ぶ側（gui/app_actions.py）が確かめて渡すので、［参照］で選んだ場所に限る確かめはしない。名前の確かめは画面と同じ。"""
        return self._switch_log(gen, name, directory, check_place=False)

    def _switch_log(self, gen: int, name: str, directory: str, *, check_place: bool) -> dict[str, Any]:
        target = self._log_target(gen)
        if isinstance(target, dict):
            return target
        _, opened = target
        if not isinstance(name, str) or not isinstance(directory, str):
            return _bad_request("name, directory")
        if not _log_file_name_ok(name):
            return failure("invalid_input", "ファイル名に使えない文字（/・\\・..・制御文字）が含まれているか、空です")
        chosen = Path(os.path.expanduser(directory.strip())) if directory.strip() else opened.log.directory
        if not chosen.is_absolute():
            return failure("invalid_input", "保存先は絶対パスで入力してください")
        if check_place and not self._log_place_allowed(chosen, opened):
            # 画面（や AI の頼み）が渡した好きな場所へは書かない。受けるのは、今の置き場所・設定の置き場所・［参照］で選んだ場所だけ
            return failure("invalid_input", "保存先は、今の保存先・設定の保存先か、［参照］で選んだフォルダにしてください")
        try:
            settings = self._log_settings  # 新しいファイルは、今の設定（時刻・プレーンテキスト・ページャ）で書く
            opened.log.switch_files(name, chosen, timestamps=settings.timestamps, plain=settings.plain, omit_pager=settings.omit_pager)
        except LogSwitchError as exc:
            return failure("log_switch_failed", exc.message)
        except TimeoutError as exc:
            return failure("log_error", f"ログファイルを切り替えられませんでした（{exc}）")
        self._refresh_in_use()  # 書くファイルが変わった
        return {"ok": True, "log": self._log_view(opened)}

    def log_choose_folder(self, gen: int) -> dict[str, Any]:
        """置き場所を選ぶ窓（フォルダを選ぶ窓）を開く。選んだ絶対パスを ``directory`` に返す（選ばずに閉じたら None）。"""
        target = self._log_target(gen)
        if isinstance(target, dict):
            return target
        _, opened = target
        if self._folder_chooser is None:
            return failure("not_supported", "この画面ではフォルダ選択ダイアログを開けません。保存先を入力してください")
        try:
            chosen = self._folder_chooser(str(opened.log.directory))
        except Exception as exc:  # noqa: BLE001 - 窓が開けなかっただけ
            return failure("not_supported", f"フォルダ選択ダイアログを開けませんでした（{type(exc).__name__}）")
        picked = chosen if isinstance(chosen, str) and chosen else None
        if picked is not None:
            with self._lock:  # ［参照］で人が選んだ場所だけを、切り替えの保存先として受けるために覚える
                self._chosen_log_places.append(_place_key(Path(os.path.expanduser(picked))))
                del self._chosen_log_places[:-MAX_CHOSEN_LOG_PLACES]
        return {"ok": True, "directory": picked}

    def _log_place_allowed(self, place: Path, opened: OpenedTerminal) -> bool:
        """ログの切り替えの保存先として受けてよいか：今の置き場所・設定の置き場所・［参照］で選んだ場所のどれか。"""
        key = _place_key(place)
        if key in (_place_key(opened.log.directory), _place_key(self._log_settings.directory)):
            return True
        with self._lock:
            return key in self._chosen_log_places

    def device_tree(self, query: str = "") -> dict[str, Any]:
        """機器一覧（フォルダの木と機器）。呼ばれるたびに devices.json を読み直す。`query` は機器名の部分一致の絞り込み。"""
        if self._devices_file is None:
            return failure("devices_error", "機器一覧のパスが決まっていません")
        if not isinstance(query, str):
            return _bad_request("query")
        try:
            devices = load_devices(self._devices_file)
        except DevicesFileError as exc:
            return failure("devices_error", f"機器一覧を読み込めません：{exc}", devices_file=str(self._devices_file))
        return {"ok": True, "folders": _tree_data(build_device_tree(devices, query), devices),
                "devices_file": str(self._devices_file)}

    def paste(self, gen: int, text: str) -> dict[str, Any]:
        """貼り付け。確認の設定（`paste_confirm`。既定オフ）がオフなら、改行を含んでいても確かめずに、送信の口の「貼り付け」として送る
        （行ごと・文字ごとの待ち時間は効く）。オンのとき、改行を含まない1行は同じく送り、改行を含むときは送らずに、
        確認の札・行数・中身を返す（画面が見せて、`paste_answer` で「送る」「やめる」を返す）。"""
        if isinstance(gen, bool) or not isinstance(gen, int) or not isinstance(text, str):
            return _bad_request("session_id, text")
        live = self._live_of(gen)
        if live is None or live.opened is None:
            return failure("not_connected", "接続していません")
        checked = check_paste(text)
        if not (self._comfort.paste_confirm and checked.needs_confirm):
            self._send_paste(live, text)
            return {"ok": True, "confirm": False}
        token = secrets.token_urlsafe(12)
        with self._lock:
            live.paste_token, live.paste_text = token, text  # 新しい貼り付けが、前の確認待ちを置き換える
        return {"ok": True, "confirm": True, "token": token, "lines": checked.lines, "text": text}

    def paste_clipboard(self, gen: int) -> dict[str, Any]:
        """クリップボードの文字を Python の側で読んで、貼り付けの流れ（`paste`。確認の設定・待ち時間）へ渡す（REQ-31）。右クリックの貼り付けと、
        画面の側で読めなかったときの Ctrl+V が使う。空・文字でないとき・読めないときは、知らせて何も送らない。"""
        if isinstance(gen, bool) or not isinstance(gen, int):
            return _bad_request("session_id")
        live = self._live_of(gen)
        if live is None or live.opened is None:
            return failure("not_connected", "接続していません")
        try:
            text = self._clipboard_reader()
        except Exception:  # noqa: BLE001 - 読めなかったことだけを知らせる
            text = None
        if not isinstance(text, str) or not text:
            return failure("clipboard_unreadable", CLIPBOARD_UNREADABLE)
        return self.paste(gen, text)

    def paste_answer(self, gen: int, token: str, send: bool, text: str | None = None) -> dict[str, Any]:
        """貼り付けの確認の答え。札が合って `send` が真のときだけ送る。偽（やめる）なら捨てる。札が違えば何も送らない。
        `text` を渡すと、確認の画面で人が直した中身を送る（REQ-31。人の貼り付けとして今までどおり送り、端末ログの②にも直した中身が残る）。
        空の文字なら送らず、札も残す（もう一度答えられる）。渡さなければ、見せた元の中身を送る。"""
        if isinstance(gen, bool) or not isinstance(gen, int) or not isinstance(token, str):
            return _bad_token()
        if text is not None and not isinstance(text, str):
            return _bad_request("text")
        live = self._live_of(gen)
        if live is None or live.opened is None:
            return failure("not_connected", "接続していません")
        with self._lock:
            held = live.paste_token
            if held is None or not secrets.compare_digest(held.encode(), token.encode()):
                return failure("paste_invalid", "貼り付けの確認が見つかりません。もう一度貼り付けてください")
            if send is True and text is not None and text == "":
                return failure("paste_empty", "貼り付ける内容が空です。内容を入力するか、［キャンセル］を押してください")
            original = live.paste_text
            live.paste_token, live.paste_text = None, ""
        if send is True:
            self._send_paste(live, original if text is None else text)
        return {"ok": True}

    def prompt_answer(self, prompt_id: str, answers: list[str] | None) -> dict[str, Any]:
        """小さな窓の答え（パスフレーズ・パスワード・keyboard-interactive の答え）。`answers` が None なら「やめる」。"""
        self._asker.answer(prompt_id, answers)
        del answers  # 答えは持たない
        return {"ok": True}

    # ------------------------------------------------------------ 資格情報（REQ-23）

    def credentials_list(self) -> dict[str, Any]:
        """資格情報の一覧（名前・ユーザー名・認証の種類・鍵ファイル・特権のパスワードの有無）。秘密は返さない。"""
        book = self._book
        if book is None:
            return failure("credentials_error", "認証情報の保存先が決まっていません")
        try:
            items = book.list()
        except CredentialError as exc:
            return failure("credentials_error", f"認証情報の一覧を読み込めません：{exc}")
        # パスワード・特権のパスワードが保存済みかは、秘密でない控えだけから出す。OS の保管庫の鍵は読まない（REQ-69）
        rows = [{**_credential_view(item), **_secret_columns(item, book.secret_states_of(item))} for item in items]
        return {"ok": True, "credentials": rows, "file": str(self._credentials_file), "unknown_note": SECRET_UNKNOWN_NOTE}

    def credentials_check(self, name: str) -> dict[str, Any]:
        """「確かめる」（REQ-69）：この資格情報の秘密を、**その1つだけ**（当てはまる種類だけ）OS の保管庫から読んで、保存済みかを返す。
        読んだ結果で控えを直す。秘密の値は返さない。人が押したときだけ読む（一覧を開く・選ぶでは読まない）。"""
        book = self._book
        if book is None:
            return failure("credentials_error", "認証情報の保存先が決まっていません")
        if not isinstance(name, str):
            return failure("invalid_input", "入力内容を読み取れません")
        try:
            item = book.get(name)
            if item is None:
                return failure("invalid_input", "その名前の認証情報がありません")
            states = book.check(item.name)
        except CredentialError as exc:
            return _credential_failure(exc)
        return {"ok": True, "credential": {**_credential_view(item), **_secret_columns(item, states)},
                "message": f"認証情報「{item.name}」を確認しました（{_check_text(states)}）"}

    def credentials_add(self, params: dict[str, Any]) -> dict[str, Any]:
        """資格情報を足す。params は name・username・auth（password か key_file）・key_file・secret（パスワード。鍵ファイルならパスフレーズ）・
        enable（特権のパスワード。空なら持たない）。秘密は中心の処理に渡すだけで、覚えない。"""
        book = self._book
        if book is None:
            return failure("credentials_error", "認証情報の保存先が決まっていません")
        if not isinstance(params, dict):
            return failure("invalid_input", "入力内容を読み取れません")
        secret = params.pop("secret", None)  # 呼び出しの入れ物にも残さない
        enable = params.pop("enable", None)
        no_password = params.get("no_password") is True  # パスワードなし（Enter だけでログインする機器。決定者 2026-12-09）
        try:
            auth = params.get("auth")
            key_file = params.get("key_file")
            created = book.add(
                _text(params.get("name")), _text(params.get("username")), auth if isinstance(auth, str) else "",
                _secret_or_none(secret, empty_is_missing=auth != "password"),
                key_file=_text(key_file) if auth == "key_file" else None,
                enable=_secret_or_none(enable, empty_is_missing=True), no_password=no_password)
        except CredentialError as exc:
            return _credential_failure(exc)
        finally:
            del secret, enable
        return {"ok": True, "credential": _credential_view(created)}

    def credentials_update(self, name: str, changes: dict[str, Any]) -> dict[str, Any]:
        """名前・ユーザー名・鍵ファイルのパスを直す（changes の new_name・username・key_file）。名前を変えると、機器一覧の参照も書き換える。
        古い名前の秘密を消せなかったときは、残った項目を知らせる。"""
        book = self._book
        if book is None:
            return failure("credentials_error", "認証情報の保存先が決まっていません")
        if not isinstance(name, str) or not isinstance(changes, dict):
            return failure("invalid_input", "入力内容を読み取れません")
        try:
            with change.DEVICES_WRITE_LOCK:  # 名前を変えると機器の参照を devices.json に書く。機器一覧の保存と同じ鍵の中で書く（REQ-28）
                result = book.update(name, new_name=_optional_text(changes.get("new_name")),
                                     username=_optional_text(changes.get("username")),
                                     key_file=_optional_text(changes.get("key_file")))
        except CredentialError as exc:
            return _credential_failure(exc)
        return {"ok": True, "credential": _credential_view(result.credential), "devices_updated": list(result.devices_updated),
                "leftover": list(result.leftover), "notes": list(result.notes)}

    def credentials_set_secret(self, name: str, kind: str, value: str) -> dict[str, Any]:
        """秘密を入れ直す。kind は password（パスワードの資格情報はログインのパスワード、鍵ファイルの資格情報はパスフレーズ）か
        enable（特権のパスワード）か no_password（ログインのパスワードを「パスワードなし」にする。value は空）。
        value が空のとき、特権のパスワードとパスフレーズは持たない状態に戻す。"""
        book = self._book
        if book is None:
            return failure("credentials_error", "認証情報の保存先が決まっていません")
        if not isinstance(name, str) or kind not in ("password", "enable", "no_password") or not isinstance(value, str):
            return failure("invalid_input", "入力内容を読み取れません")
        try:
            updated = book.set_secret(name, value if value else None, enable=kind == "enable", no_password=kind == "no_password")
        except CredentialError as exc:
            return _credential_failure(exc)
        finally:
            del value
        return {"ok": True, "credential": _credential_view(updated)}

    def credentials_remove(self, name: str, token: str | None = None) -> dict[str, Any]:
        """資格情報を消す。1回目（token なし）は消さずに、使っている機器の名前と確かめの合言葉を返す。2回目に、その合言葉と同じ名前が
        合ったときだけ消す。"""
        book = self._book
        if book is None:
            return failure("credentials_error", "認証情報の保存先が決まっていません")
        if not isinstance(name, str) or (token is not None and not isinstance(token, str)):
            return failure("invalid_input", "入力内容を読み取れません")
        if token is None:
            try:
                found = book.get(name)
            except CredentialError as exc:  # credentials.toml が壊れている：場所つきの誤りを返す（ほかの口と同じ）
                return _credential_failure(exc)
            if found is None:
                return failure("not_found", "その名前の認証情報はありません")
            devices, unchecked = book.devices_using_report(name)
            passcode = secrets.token_urlsafe(12)
            with self._lock:
                self._remove_ask = (name, passcode)
            return {"ok": True, "confirm": True, "token": passcode, "devices": list(devices),
                    "devices_error": unchecked or ""}  # 機器一覧を読めないときは文を返す（使っている機器がない、と見せない）
        with self._lock:
            ask, self._remove_ask = self._remove_ask, None
        if ask is None or ask[0] != name or not secrets.compare_digest(ask[1].encode(), token.encode()):
            return failure("remove_invalid", "削除の確認が見つかりません。もう一度、削除を押してください")
        try:
            removed = book.remove(name)
        except CredentialError as exc:
            return _credential_failure(exc)
        return {"ok": True, "removed": True, "name": removed.name}

    def privileged_answer(self, gen: int, ask_id: int, send: bool) -> dict[str, Any]:
        """特権のパスワードを送るかの確認の答え。送る（send が真）ときも、番号・人の打鍵・AI の番・画面の形をもう一度確かめてから送る。"""
        if isinstance(gen, bool) or not isinstance(gen, int) or isinstance(ask_id, bool) or not isinstance(ask_id, int):
            return _bad_request("session_id, ask_id")
        live = self._live_of(gen)
        watch = live.opened.login_watch if live is not None and live.opened is not None else None
        if watch is None:
            return failure("not_connected", "接続していません")
        return {"ok": True, "result": watch.answer(ask_id, send is True)}

    # ------------------------------------------------------------ 登録コマンド（REQ-26）

    def commands_available(self, gen: int) -> dict[str, Any]:
        """そのセッションの機器で使える登録コマンドの一覧（出どころ付き。同じ名前は近いフォルダが勝つ）と、隠れた件。
        機器の無い接続（その場で打った接続）・セッションが無いときは、全体の一覧だけ。"""
        if isinstance(gen, bool) or not isinstance(gen, int):
            return _bad_request("session_id")
        live = self._live_of(gen)
        try:
            available = self._available_for(live)
        except _CommandsProblem as exc:
            return exc.result
        return {"ok": True, "device": self._device_name_of(live), "has_device": bool(self._device_name_of(live)),
                "commands": [_available_view(item) for item in available.visible],
                "hidden": [_available_view(item) for item in available.hidden], "running": live is not None and live.running}

    def commands_places(self) -> dict[str, Any]:
        """編集の窓のための、場所ごとの一覧（全体と、機器一覧の全フォルダ）。"""
        try:
            listed = commands_editing.list_places(self._commands_file, self._devices_file)
        except commands_editing.CommandsEditError as exc:
            return failure(exc.code, exc.message)
        places: list[dict[str, Any]] = [{"place": item.place, "label": ORIGIN_GLOBAL if not item.place else item.label,
                                         "commands": [_command_view(c) for c in item.commands]} for item in listed]
        return {"ok": True, "places": places, "file": str(self._commands_file)}

    def commands_save(self, place: str, original_name: str | None, command: dict[str, Any]) -> dict[str, Any]:
        """登録コマンドを足す（original_name が空）か直す（original_name の件を置き換える）。place は「」（全体）かフォルダのパス。"""
        if not isinstance(place, str) or not isinstance(command, dict) or not (original_name is None or isinstance(original_name, str)):
            return failure("invalid_input", "入力内容を読み取れません")
        command = {key: value for key, value in command.items() if value is not None}  # 画面が書かなかった欄は null で来ることがある
        try:
            item = registered_model.command_from_mapping(command, "command")
        except CommandError as exc:
            field, text = _command_problem(exc)
            return {**failure("invalid_input", text), "field": field}
        return self._edit_commands(place, lambda items: commands_editing.replace_command(items, original_name or None, item),
                                   {"name": item.name})

    def commands_remove(self, place: str, name: str) -> dict[str, Any]:
        """登録コマンドを消す（画面が確かめてから呼ぶ）。"""
        if not isinstance(place, str) or not isinstance(name, str):
            return failure("invalid_input", "入力内容を読み取れません")
        return self._edit_commands(place, lambda items: commands_editing.remove_command(items, name), {"name": name})

    def command_prepare(self, gen: int, origin: str, name: str) -> dict[str, Any]:
        """送る前の確認。選んだ登録コマンドの変数（{{device}}・{{host}}）を置き換え、検査して、送る先・送り方・中身の全文と札を返す。
        知らない変数があれば札を出さない。送らない（送るのは、人が確認で「送る」を押して `command_send` を呼んだときだけ）。"""
        if isinstance(gen, bool) or not isinstance(gen, int) or not isinstance(origin, str) or not isinstance(name, str):
            return _bad_request("session_id, origin, name")
        live = self._live_of(gen)
        if live is None or live.opened is None:
            return failure("not_connected", "接続していません")
        refusal = self._send_refusal(live)
        if refusal is not None:
            return refusal
        try:
            available = self._available_for(live)
        except _CommandsProblem as exc:
            return exc.result
        key = registered_model.name_key(name)
        found = next((item for item in available.visible if item.origin == (origin or ORIGIN_GLOBAL)
                      and registered_model.name_key(item.command.name) == key), None)
        if found is None:
            hidden = next((item for item in available.hidden if item.origin == (origin or ORIGIN_GLOBAL)
                           and registered_model.name_key(item.command.name) == key), None)
            if hidden is not None:
                return failure("command_hidden", f"「{name}」は、{hidden.hidden_by} の同名の登録コマンドが優先されています")
            return failure("command_not_found", "その登録コマンドが見つかりません。一覧を開き直してください")
        info = live.opened.info
        command = found.command
        try:
            text = registered_model.render_body(command.body, device_name=info.device_name or None, host=info.host or None)
            lines = registered_model.split_lines(text)
            spec = RunSpec(command.name, lines, command.mode, command.wait_seconds, command.effective_line_interval_ms,
                           command.effective_prompt_timeout)
        except CommandError as exc:
            return failure("command_invalid", f"登録コマンド「{command.name}」は送信できません：{_command_problem(exc)[1]}")
        except ValueError:
            return failure("command_invalid", f"登録コマンド「{command.name}」は送信できません（送信方法の設定が正しくありません）")
        token = secrets.token_urlsafe(12)
        with self._lock:
            live.command_plan = _CommandPlan(token, spec)  # 新しい確認が、前の確認待ちを置き換える
        view = _command_view(command)
        return {"ok": True, "token": token, "name": command.name, "origin": found.origin, "target": info.device_name or live.name,
                "tab": live.title(), "mode": spec.mode, "mode_label": registered_model.MODE_LABELS[spec.mode],
                "text": "\n".join(spec.lines), "lines": len(spec.lines), "wait_seconds": view["wait_seconds"],
                "line_interval_ms": spec.line_interval_ms, "prompt_timeout_seconds": spec.prompt_timeout_seconds,
                "warning": registered_model.UNCHECKED_WARNING if spec.mode != registered_model.MODE_PROMPT else ""}

    def command_send(self, gen: int, token: str) -> dict[str, Any]:
        """確認の画面で「送る」を押したとき。札が合うときだけ、見せた中身そのものを送り始める（札は1回だけ使える）。
        AI の番・送信の止め・ほかの登録コマンドを送っている途中なら断る。"""
        if isinstance(gen, bool) or not isinstance(gen, int) or not isinstance(token, str):
            return _bad_token()
        live = self._live_of(gen)
        if live is None or live.opened is None:
            return failure("not_connected", "接続していません")
        with self._lock:
            plan = live.command_plan
            if plan is None or not secrets.compare_digest(plan.token.encode(), token.encode()):
                return failure("command_invalid_token", "送信前の確認が見つかりません。もう一度、登録コマンドを選択してください")
            live.command_plan = None
        refusal = self._send_refusal(live)
        if refusal is not None:
            return refusal
        run = RegisteredRun(live.opened.session, live.opened.screen, plan.spec, **self._run_options)
        with self._lock:
            if live.running:
                return failure("command_running", "ほかの登録コマンドを送信中です。終了するか中止してから送信してください")
            live.run = run
        run.start()
        return {"ok": True, "started": True, "name": plan.spec.name, "lines": len(plan.spec.lines)}

    def command_stop(self, gen: int, send_ctrl_c: bool) -> dict[str, Any]:
        """登録コマンドの中止（優先の口）。「次を送らない」（send_ctrl_c が偽）と「Ctrl+C も送る」（真）の2つ（ADR-0010 決定4）。"""
        if isinstance(gen, bool) or not isinstance(gen, int):
            return _bad_request("session_id")
        live = self._live_of(gen)
        if live is None or live.opened is None:
            return failure("not_connected", "接続していません")
        live.opened.session.abort(send_ctrl_c is True)
        return {"ok": True}

    def _send_refusal(self, live: _Live) -> dict[str, Any] | None:
        """登録コマンドを送れない状態のときの断り（送れるなら None）。"""
        assert live.opened is not None
        session = live.opened.session
        if live.running:
            return failure("command_running", "ほかの登録コマンドを送信中です。終了するか中止してから送信してください")
        if session.is_ai_turn:
            return failure("ai_turn", "AI がコマンドを実行中のため、登録コマンドは送信できません。先に［手動で操作］か［中止］を押してください")
        if session.is_held:
            return failure("send_held", "送信が停止中のため、登録コマンドを送信できません（端末ログへの書き込みエラーを含む）")
        return None

    @staticmethod
    def _device_name_of(live: _Live | None) -> str:
        if live is None or live.opened is None:
            return ""
        return live.device_alias or live.opened.info.device_name

    def _load_devices_for_commands(self) -> devices_model.DeviceList:
        if self._devices_file is None:
            return devices_model.DeviceList()
        return load_devices(self._devices_file)

    def _available_for(self, live: _Live | None) -> Available:
        if self._commands_file is None:
            raise _CommandsProblem(failure("commands_error", "登録コマンドのパスが決まっていません"))
        try:
            global_commands = load_commands(self._commands_file)
        except RegisteredFileError as exc:
            raise _CommandsProblem(failure("commands_error", f"登録コマンドを読み込めません：{exc}")) from None
        device_name = self._device_name_of(live)
        if not device_name:
            return available_for(global_commands, None, None)
        try:
            devices = self._load_devices_for_commands()
        except DevicesFileError as exc:
            raise _CommandsProblem(failure("devices_error", f"機器一覧を読み込めません：{exc}")) from None
        return available_for(global_commands, devices, devices.find_device(device_name))

    def _edit_commands(self, place: str, change_items: Callable[[tuple[RegisteredCommand, ...]], tuple[RegisteredCommand, ...]],
                       extra: dict[str, Any]) -> dict[str, Any]:
        """全体（place が空）かフォルダの一覧を読み、change_items で変えて書く。devices.json のほかの欄はそのまま残る。
        書く処理は settings/registered/editing.py（CLI の ``commands add``・``edit``・``remove`` と共有。REQ-34）。"""
        try:
            written = commands_editing.edit_commands(self._commands_file, self._devices_file, place, change_items)
        except commands_editing.CommandsEditError as exc:
            return failure(exc.code, exc.message)
        return {"ok": True, "place": written, **extra}

    # ------------------------------------------------------------ 保護された設定（REQ-25）

    def _manual_edit_view(self) -> tuple[list[dict[str, Any]], str]:
        """(手での書き換えの一覧, 監査ログの問題の文)。設定ファイルが読めないときは見つけない（空）。書き込みはしない。"""
        return operations.manual_edit_view(self._paths)

    def settings_view(self) -> dict[str, Any]:
        """設定の窓の「安全」の欄：承認の段階・ホスト鍵の自動許可（全体）の、今効いている値・ファイルの値・
        最後に画面で保存した値。手での書き換え（画面で確かめるまで下げた値は効かない）の一覧と、監査ログの問題も返す。"""
        try:
            state = operations.safety_state(self._paths)  # 効く値の組み立ては中核（CLI の config show と同じ口。REQ-34）
        except change.ChangeError as exc:
            return failure(exc.code, exc.message)
        return {"ok": True, "safety": state["safety"], "stages": list(STAGE_CHOICES), "config_file": str(self._paths.config_file),
                "manual_edits": state["manual_edits"],
                "audit_problem": state["audit_problem"], "detection_error": self._detection_error,
                "display": self._display_view(),  # REQ-27：「表示とキー」の欄の今の値
                "font_choices": self._font_choices_view(),  # REQ-70：その PC の等幅のフォント（フォント名のプルダウン）
                "profile_choices": operations.profile_choices(self._profiles_file),  # REQ-70：全体の既定の LLM プロファイルの選び先
                "comfort_extra": self._comfort_extra_view(),  # REQ-30：「接続」「端末ログ」のタブの今の値
                "update": self._update_view()}  # REQ-89：「更新」タブ（今の版・ソースから動かしているか・起動時の確認）

    def _update_view(self) -> dict[str, Any]:
        return {"version": __version__, "source": install_kind() == INSTALL_SOURCE,
                "auto_update_check": self._gui.auto_update_check}

    def update_check(self) -> dict[str, Any]:
        """設定の「更新」タブの［更新を確認］（REQ-89）。GitHub の最新の Release の版の番号だけを読み（送るのは版の番号だけ）、
        `state`（latest・newer・unavailable）・`latest`・`published`・`notes`・`reason` を返す。LLM の関所は通さず、作業記録・監査ログには残さない。
        画面から呼ばれた関数は別のスレッドで動くので、最大10秒の待ちはここで待ってよい。"""
        try:
            status = self._update_checker()
        except Exception:  # noqa: BLE001 - 想定外の例外でも画面は「確認できませんでした」にする
            return {"ok": True, "state": "unavailable", "latest": None, "published": None, "notes": "",
                    "reason": REASON_FAILED, "current": __version__}
        self._update_last = status
        self._update_page_url = status.page_url if is_release_page(status.page_url) else RELEASES_PAGE_URL
        return {"ok": True, "state": status.state, "current": status.current, "latest": status.latest,
                "published": status.published, "notes": status.notes, "reason": status.reason}

    def update_open_releases(self) -> dict[str, Any]:
        """［Releases のページを開く］（REQ-89）。引数は受けない（画面から URL の文字は受けない）。直前の確認で覚えたページか、
        決まった Releases のページだけを、既定のブラウザーで開く。"""
        url = self._update_page_url if is_release_page(self._update_page_url) else RELEASES_PAGE_URL
        try:
            opened = open_release_page(url, self._release_opener)
        except Exception:  # noqa: BLE001 - ブラウザーを開けない
            opened = False
        if not opened:
            return failure("open_failed", "ページを開けませんでした")
        return {"ok": True}

    def update_startup_check(self) -> dict[str, Any]:
        """起動したときの新しい版の確認（REQ-89）。画面が起動の最後に1回だけ聞く（Python から画面への知らせは、画面ができる前だと消えるため、画面から聞く形）。
        設定がオフなら、何にも接続せず `{"state": "off"}`。オンなら1つの起動の中で1回だけ確認し、2回目からは `{"state": "done"}`。
        新しい版があるときだけ `{"state": "newer", "latest": 版}`。最新・確認できなかった・想定外の例外では知らせない（`state: "none"`）。"""
        if not self._gui.auto_update_check:
            return {"ok": True, "state": "off"}
        with self._update_lock:
            if self._update_startup_done:
                return {"ok": True, "state": "done"}
            self._update_startup_done = True
        try:
            status = self._update_checker()
        except Exception:  # noqa: BLE001 - 確認できなかったときは知らせない
            return {"ok": True, "state": "none"}
        if status.state != STATE_NEWER or not status.latest:
            return {"ok": True, "state": "none"}
        self._update_last = status
        self._update_page_url = status.page_url if is_release_page(status.page_url) else RELEASES_PAGE_URL
        return {"ok": True, "state": "newer", "latest": status.latest}

    def update_start(self) -> dict[str, Any]:
        """［更新する］（REQ-90）。配布版（Windows の zip・Mac の dmg）で、最後の確認の結果が「新しい版がある」のときだけ動く（ソースからのときは何もしない）。
        画面から URL・パス・版は受けない。取ってくる・署名と SHA-256 を確認する・展開するのは裏のスレッドで行い、進み具合・確認の画面の中身・止めた理由は
        画面への知らせ（update_progress・update_ready・update_failed・update_cancelled）で返す。"""
        return self._update.start()

    def update_cancel(self) -> dict[str, Any]:
        """準備の途中の［やめる］（REQ-90）。取ってきた物を捨てる。何も入れ替えない。"""
        return self._update.cancel()

    def update_answer(self, yes: bool) -> dict[str, Any]:
        """確認の画面の答え（REQ-90）。真（［入れ替える］）のときだけ、②なら先に書き戻し、書けたら新しい版を起動して今の版を閉じる。
        書けなかった・起動できなかったときは入れ替えず、取ってきた物を捨てて理由を返す。偽（［やめる］）は取ってきた物を捨てる。"""
        return self._update.answer(yes)

    def update_launch_notice(self) -> dict[str, Any]:
        """起動のときの結果（「X.Y.Z に更新しました」・「更新できなかったので、元の版に戻しました。記録：…」）を1回だけ返す（REQ-90）。
        画面が読み終わったときに聞く。2回目からは何も返さない。"""
        return self._update.launch_notice()

    def _update_counts(self) -> tuple[int, int]:
        """確認の画面の数：(接続中の端末のタブ, 実行中の AI の作業)。開いていて閉じていない接続と、動いている・予約されている AI の欄。"""
        with self._lock:
            lives = list(self._live.values())
        tabs = sum(1 for live in lives if live.opened is not None and not live.closed)
        ai_runs = sum(1 for live in lives if self._pane_running(live.gen))
        return tabs, ai_runs

    def _update_save_before_close(self) -> str | None:
        """［入れ替える］の直後の書き戻し（②。ふつうに閉じるときと同じ処理）。書けた・②でないときは None。書けなかった・書き戻し先が無いときは、
        ふつうに閉じるときと同じ決まった文（設定や認証情報の値は入らない）を返す。"""
        if self._storage is None:
            return None
        report = self._storage.close_report()
        if report is None or report.saved:
            return None
        return report.message

    def _update_close_app(self) -> None:
        """今の版を閉じる。保存の流れの「閉じる」と同じ道（②でも閉じるときのダイアログで止まらない。後始末は今のとおり）。"""
        if self._storage is not None:
            self._storage.close()
            return
        closer = self._window_closer

        def finish() -> None:
            try:
                self._shutdown()
            except Exception:  # noqa: BLE001 - 後始末の失敗で、窓を閉じられなくしない
                pass
            if closer is not None:
                closer()

        threading.Thread(target=finish, daemon=True).start()

    def _font_choices_view(self) -> list[str]:
        """等幅のフォントの一覧。初めて聞かれたときに OS から集めて覚える（起動の情報では集めない）。集められなければ既定の候補。"""
        if self._font_choices is None:
            try:
                self._font_choices = [str(name) for name in self._font_lister()]
            except Exception:  # noqa: BLE001 - 集められなかったら今の既定の候補だけを出す
                self._font_choices = list(default_font_families())
        return list(self._font_choices)

    def folder_settings(self, path: str) -> dict[str, Any]:
        """機器一覧のフォルダの設定：使ってよい LLM プロファイル・必ず承認の4つ・ホスト鍵の自動許可。それぞれ、フォルダ自身の値
        （親を引き継ぐ もある）・今効いている値・引き継ぎ元のフォルダ・確かめ待ちの値を返す。"""
        if not isinstance(path, str):
            return _bad_request("path")
        try:
            return {"ok": True, **operations.folder_settings_view(self._paths, self._profiles_file, path)}
        except change.ChangeError as exc:
            return failure(exc.code, exc.message)

    def protected_plan(self, request: dict[str, Any]) -> dict[str, Any]:
        """保護された設定を変える計画。`request` は `{"mode": "set", "changes": [{"place", "setting", "value"}]}`、
        手での書き換えを確かめる `{"mode": "adopt" か "revert", "items": [{"place", "setting"}]}`。

        上げる変更（安全側）は、確認なしですぐ書く（`applied: true`）。下げる変更は、書かずに確認の札・変わる中身・例と警告を返す
        （`confirm: true`）。画面が見せて、人が「変更する」を押したら `protected_apply` に札を渡す。"""
        if not isinstance(request, dict):
            return failure("invalid_input", "入力内容を読み取れません")
        changes = request.get("changes")
        if request.get("mode") == "set" and isinstance(changes, list) and any(
                isinstance(item, dict) and item.get("setting") == values.F_ALWAYS_APPROVE for item in changes):
            # REQ-63：「常に承認」を足せるのは、承認の画面（ai_always_plan）からだけ。外すのは folder_always_remove。設定の窓の一般の口からは書かない
            return failure("invalid_input", "許可リスト（常に許可）への追加は承認ダイアログからのみ行えます。フォルダの設定ダイアログの一覧では削除だけできます")
        if request.get("mode") == "set" and isinstance(changes, list) and any(
                isinstance(item, dict) and isinstance(item.get("place"), str) and item["place"].startswith(values.RULES_PREFIX) for item in changes):
            # REQ-84：分類の上書きは、コマンドの分類ルールの窓（rules_override_plan。機種・識別子・新しい分類だけを受け、中身は Python が今の一覧から引き直す）からだけ変える
            return failure("invalid_input", "コマンドの分類の上書きは、コマンドの分類ルールのダイアログからだけ変えられます")
        try:
            plan = operations.plan_request(self._paths, request)
        except change.ChangeError as exc:
            return failure(exc.code, exc.message)
        if not plan.items:
            return {"ok": True, "applied": True, "items": 0}
        if not plan.needs_confirm:
            return self._apply(plan)
        with self._lock:
            self._plans[plan.token] = plan
            self._drop_old_plans()
        return {"ok": True, "applied": False, "confirm": True, "token": plan.token, **operations.protected_confirm_view(plan)}

    def protected_apply(self, token: str) -> dict[str, Any]:
        """確認の画面で「変更する」を押したとき。札が合う計画だけ、監査ログに書いてからファイルを書く。札は1回だけ使える。"""
        if not isinstance(token, str):
            return _bad_token()
        origin: tuple[int, str] | None = None
        with self._lock:
            plan = None
            for key in list(self._plans):
                if secrets.compare_digest(key.encode(), token.encode()):
                    plan = self._plans.pop(key)
                    origin = self._always_tokens.pop(key, None)
                    break
        if plan is None:
            return failure("plan_invalid", "確認が見つかりません。もう一度、設定の変更からやり直してください")
        result = self._apply(plan, confirmed=True)  # 確認の窓で人が押した「変更する」「移す」
        if origin is not None and result.get("ok"):  # 承認の画面の「常に承認」：書けた（監査ログ→機器一覧）ので、その問いに「保存が済んだ」と知らせる
            result["standing_saved"] = self._ai.mark_standing_saved(*origin)
        return result

    def _apply(self, plan: change.ChangePlan, *, confirmed: bool = False) -> dict[str, Any]:
        """書く（先に監査ログ）。確認が要る計画は、人が確認の窓で押したとき（``confirmed``）だけ書ける（中核が印を見る）。"""
        try:
            applied = operations.write_plan(self._paths, plan, self._audit,
                                            confirmed=human_confirmed(HOW_SCREEN) if confirmed else None)
        except change.ChangeError as exc:
            return failure(exc.code, exc.message)
        result: dict[str, Any] = {"ok": True, "applied": True, "items": applied.items}
        self._announce_stage()  # REQ-86：承認モードが変わっていたら、開いている全部のタブの枠とタイトルの印・AI の欄の選択を直させる
        self._refresh_marks()  # 下げた設定の印（必ず承認オフ・AI シェル・常に承認・分類ルールの上書きなど）も、開いているタブの題と枠で直す
        if plan.edit is not None:  # 機器一覧の画面の直し（REQ-28）：開いているタブに知らせる
            result.update(operations.edit_result(plan.edit))
            result["notified"] = self._notify_edit(plan.edit)
        with self._lock:
            hook = self._plan_hooks.pop(plan.token, None)
        if hook is not None:  # REQ-97：AI の登録・戻しの確認の窓で人が押して、書けた
            try:
                hook(result)
            except Exception:  # noqa: BLE001 - 覚えの失敗で、書けた結果を壊さない
                pass
        return result

    def _read_stage(self) -> str | None:
        """今効いている承認モード（全体。ファイルと監査ログから決める保護された設定の値）。読めなければ None。"""
        try:
            return guard.load_effective(self._paths).approval_stage.value
        except Exception:  # noqa: BLE001 - 設定が読めないときは知らせない（画面は設定の読み出しで直す）
            return None

    def _refresh_marks(self) -> None:
        """安全の設定を書いた後：開いているタブの下げた設定の印を今効いている値で作り直し、変わったタブだけ題と枠を送り直す
        （2026-12-08：つなぎ直すまで古い印のままだった。AI の判定は、もとから作業ごとに今の値を読む）。この接続で自動で許可した印は残す。
        読めなければ何もしない（今の印のまま）。"""
        try:
            effective = guard.load_effective(self._paths)
        except (ConfigError, DevicesFileError):
            return
        with self._lock:
            lives = [live for live in self._live.values() if live.opened is not None and not live.closed]
        for live in lives:
            if live.in_device_list:
                device = effective.devices.find_device(live.device_name)
                if device is None:  # 機器一覧から消した・名前が分からない：今の印のまま
                    continue
                fresh = device_marks(effective, effective.devices, device)
            else:  # その場で打った接続：全体の効く値（鍵の自動許可は SSH だけ）
                fresh = lowered_marks(stage_auto=effective.approval_stage is ApprovalStage.AUTO,
                                      auto_accept=live.kind == "ssh" and effective.host_key_auto_accept)
            if live.auto_accepted:
                fresh = (*fresh, AUTO_ACCEPTED_MARK)
            with self._lock:
                if fresh == live.marks:
                    continue
                live.marks = fresh
            self._notifier.event({**self._title_event(live), "lowered": lowered_text(fresh)})

    def _announce_stage(self) -> None:
        """承認モードが前に知らせた値から変わっていたら、全タブへ ``ai_stage_changed`` を送る（gen なし。REQ-86）。実行中の作業には、
        AI の欄が作業ごとに持つ読み直しの口が、次のコマンドの判定から効かせる（ここでは何もしない）。"""
        now = self._read_stage()
        with self._stage_lock:
            if now is None or now == self._stage_announced:
                return
            self._stage_announced = now
        self._notifier.event({"type": "ai_stage_changed", "stage": now, "label": describe.STAGE_LABELS.get(now, now)})

    # ------------------------------------------------------------ 機器一覧の編集（REQ-28）

    def device_detail(self, name: str) -> dict[str, Any]:
        """機器の編集の窓のための値：機器の全部の欄・選べるフォルダの一覧・資格情報の名前・今効いている安全の設定（確かめ待ちかどうかを含む）。
        `name` が空なら、新しい機器の既定の値（安全の設定は、まだ無い）。聞く形は、1行に1つの文字にして返す。"""
        if not isinstance(name, str):
            return _bad_request("name")
        if self._devices_file is None:
            return failure("devices_error", "機器一覧のパスが決まっていません")
        try:
            effective = guard.load_effective(self._paths)
        except (ConfigError, DevicesFileError) as exc:
            return failure("config_error", f"機器一覧を読み込めません：{exc}")
        devices = effective.devices
        safety: dict[str, Any] | None = None
        if name.strip():
            device = devices.find_device(name)
            if device is None:
                return failure("not_found", "その機器は機器一覧にありません（一覧を再読み込みしてください）")
            raw = editing.device_to_raw(device)
            safety = operations.device_safety_view(effective, device)
        else:
            try:
                defaults = operations.new_device_defaults(self._paths)  # REQ-60：新しい機器の最初の値は、全体の既定（config.toml）
            except change.ChangeError as exc:
                return failure(exc.code, exc.message)
            raw = editing.new_device_raw(devices, defaults)
        for key in ("login_username", "login_password"):
            raw[key] = "\n".join(raw[key])
        return {"ok": True, "new": safety is None, "fields": raw, "original": raw["name"] if safety is not None else "",
                "folders": [devices_model.folder_text(path) for path in devices.folder_paths()],
                "credentials": self._credential_names(), "safety": safety,
                "choices": {"kinds": list(devices_model.KINDS), "encodings": list(devices_model.ENCODINGS),
                            "parities": list(devices_model.PARITIES), "flow_controls": list(devices_model.FLOW_CONTROLS),
                            "data_bits": list(devices_model.DATA_BITS), "stop_bits": list(devices_model.STOP_BITS),
                            "enters": list(devices_model.ENTERS), "backspaces": list(devices_model.BACKSPACES)},
                "max_login_patterns": devices_model.MAX_LOGIN_PATTERNS, "serial_ports": self._serial_ports()}

    @staticmethod
    def _serial_ports() -> list[dict[str, str]]:
        """今つながっているシリアルのポート（Tera Term のように「COM3: USB Serial Port」と見せる）。ポートは開かない。読めなければ空。
        value は機器一覧に書く形（USB の変換器でシリアル番号があれば usb:…。COM の番号が変わっても追える。無ければ port:<名前>）、
        device は OS のポート名（その場で打つ接続の欄に入れる）。
        REQ-82：USB シリアルを先、シリアルではない口（Bluetooth-Incoming-Port など）を後ろに並べ、group（usb・other・not_serial）を付ける。"""
        try:
            from commandpilot.terminal.link import SerialPortListError, list_serial_ports

            ports = list_serial_ports()
        except (SerialPortListError, ImportError):
            return []
        return [{"value": port.spec, "device": port.device, "group": serial_ports.port_group(port),
                 "label": f"{port.device}: {port.description}" if port.description and port.description != "n/a" else port.device}
                for port in serial_ports.order_ports(ports)]

    @classmethod
    def _other_port_hint(cls, tried: str) -> str:
        """シリアルが開けなかったときの案内（REQ-82 件31）：ほかの候補のポート（試したポートを除く）と、選び直しの入口。"""
        others = [port for port in cls._serial_ports() if tried not in (port["value"], port["device"])]
        if not others:
            return "ほかに接続されているシリアルポートは見つかりません"
        items = "、".join(port["label"] for port in others[:8])
        return f"ほかの候補のポート：{items}。タブの右クリックの［ポートを変えて再接続…］で選び直せます"

    def _credential_names(self) -> list[str]:
        if self._book is None:
            return []
        try:
            return [item.name for item in self._book.list()]
        except CredentialError:
            return []

    def device_save(self, original: str | None, fields: dict[str, Any]) -> dict[str, Any]:
        """機器を足す（`original` が空）か直す（`original` の機器を置き換える。名前を変える・フォルダを移すを含む）。`fields` は
        機器の欄（devices.json と同じ名前。聞く形は login_username・login_password の1行に1つ）。誤りは欄ごとの理由（`errors`）を返して
        何も書かない。フォルダを移す・前に無かった聞く形を足すときは、書かずに確認（`confirm: true`・札・移す機器ごとの前と後・警告・聞く形）を
        返し、人が押した「変更する」で `protected_apply` が書く。"""
        if not (original is None or isinstance(original, str)) or not isinstance(fields, dict):
            return failure("invalid_input", "入力内容を読み取れません")
        source = (original or "").strip()
        defaults = None
        if not source:  # REQ-60：新しい機器で画面が送らなかった欄には、全体の既定（config.toml）が入る
            try:
                defaults = operations.new_device_defaults(self._paths)
            except change.ChangeError as exc:
                return failure(exc.code, exc.message)
        return self._edit_devices(
            lambda devices: editing.update_device(devices, source, fields) if source
            else editing.add_device(devices, fields, defaults))

    def device_remove(self, name: str) -> dict[str, Any]:
        """機器を消す（画面が確かめてから呼ぶ）。ほかの機器の踏み台に使われているときは、使っている機器の名前を返して断る。"""
        if not isinstance(name, str):
            return _bad_request("name")
        return self._edit_devices(lambda devices: editing.remove_device(devices, name))

    def device_duplicate(self, name: str, new_name: str) -> dict[str, Any]:
        """選んだ機器を元に、名前だけ変えて足す（同じフォルダに入る）。"""
        if not isinstance(name, str) or not isinstance(new_name, str):
            return _bad_request("name, new_name")
        return self._edit_devices(lambda devices: editing.duplicate_device(devices, name, new_name))

    def folder_add(self, parent: str, name: str) -> dict[str, Any]:
        """フォルダを足す（`parent` が空なら最上位）。保護された設定はすべて「親を引き継ぐ」。"""
        if not isinstance(parent, str) or not isinstance(name, str):
            return _bad_request("parent, name")
        try:
            parent_path = devices_model.parse_folder_path(parent) if parent.strip() else ()
        except devices_model.FieldError as exc:
            return failure("invalid_input", str(exc))
        return self._edit_devices(lambda devices: editing.add_folder(devices, parent_path, name))

    def folder_rename(self, path: str, new_name: str) -> dict[str, Any]:
        """フォルダの名前を変える。下のフォルダと、中の機器のフォルダの欄も新しい名前に直る。"""
        if not isinstance(path, str) or not isinstance(new_name, str):
            return _bad_request("path, new_name")
        try:
            folder_path = devices_model.parse_folder_path(path)
        except devices_model.FieldError as exc:
            return failure("invalid_input", str(exc))
        return self._edit_devices(lambda devices: editing.rename_folder(devices, folder_path, new_name))

    def folder_move(self, path: str, new_parent: str) -> dict[str, Any]:
        """フォルダを別のフォルダの中へ移す（`new_parent` が空なら最上位。REQ-30。画面のドラッグ）。下のフォルダ・機器・登録コマンドごと移り、
        中の機器のフォルダの欄も新しいパスに直る。自分自身と自分の下のフォルダへは入れない・移す先に同じ名前のフォルダがあれば断る。
        今の親へ落としたときは何もしない（`changed: false`）。移すときは、書かずに必ず確認（`confirm: true`・札・フォルダの行・中の機器ごとの前と後・警告）を返し、
        人が押した「移す」で `protected_apply` が書く（先に監査ログへ folder_moved を1件、保存した値の引き継ぎ、機器ごとの移動の順）。"""
        if not isinstance(path, str) or not isinstance(new_parent, str):
            return _bad_request("path, new_parent")
        try:
            folder_path = devices_model.parse_folder_path(path)
            parent_path = devices_model.parse_folder_path(new_parent) if new_parent.strip() else ()
        except devices_model.FieldError as exc:
            return failure("invalid_input", str(exc))
        return self._edit_devices(lambda devices: editing.move_folder(devices, folder_path, parent_path))

    def folder_remove(self, path: str) -> dict[str, Any]:
        """フォルダを消す（画面が確かめてから呼ぶ）。中に機器かフォルダがあれば断る（残っている数を返す）。そのフォルダの登録コマンドは、
        フォルダと一緒に消える（消した件数を `commands_removed` で返す）。"""
        if not isinstance(path, str):
            return _bad_request("path")
        try:
            folder_path = devices_model.parse_folder_path(path)
        except devices_model.FieldError as exc:
            return failure("invalid_input", str(exc))
        commands = 0
        if self._devices_file is not None:
            try:
                folder = load_devices(self._devices_file).folder(folder_path)
            except DevicesFileError:
                folder = None
            commands = len(folder.commands) if folder is not None else 0
        result = self._edit_devices(lambda devices: editing.remove_folder(devices, folder_path))
        if result.get("ok"):
            result["commands_removed"] = commands
        return result

    def _edit_devices(self, operate: Callable[[devices_model.DeviceList], editing.EditResult],
                      source: str = placement.SOURCE_SCREEN, requested_by: str | None = None) -> dict[str, Any]:
        """機器一覧の直しの共通の流れ：計画（何も書かない）→ 確認が要らなければすぐ書く／要るなら札と中身を返す。
        source は足した機器の置き場所の記録の出どころ（画面の取り込みは import。REQ-78）。requested_by は AI から頼まれた登録・戻しの印（ai。REQ-97）。"""
        # 取り込みで足す機器が、保存済みの認証情報を使うときは確認を出す（保存したパスワードを、ファイルの用意した接続先へ送らせないため。Python 側で決める）
        check = importer.saved_credential_check(self._credentials_file) if source == placement.SOURCE_IMPORT else None
        try:
            plan = change.plan_devices_edit(self._paths, operate, source, requested_by, check)
        except change.ChangeError as exc:
            return failure(exc.code, exc.message, errors=exc.errors, **exc.extra)
        if not plan.devices_changed and not plan.records:
            return {"ok": True, "applied": True, "changed": False, "items": 0}
        if not plan.needs_confirm:
            return self._apply(plan)
        with self._lock:
            self._plans[plan.token] = plan
            self._drop_old_plans()
        return {"ok": True, "applied": False, "confirm": True, "token": plan.token, **operations.edit_confirm_view(plan)}

    def _drop_old_plans(self) -> None:
        """確認待ちの計画が上限を超えたら、古いものから捨てる（鍵の中で呼ぶ）。その札に結んだ「常に承認」の印と、書けたときの処理も一緒に捨てる。"""
        while len(self._plans) > MAX_PLANS:
            dropped, _ = self._plans.popitem(last=False)
            self._always_tokens.pop(dropped, None)
            self._plan_hooks.pop(dropped, None)

    def _after_confirm(self, token: str, callback: Callable[[dict[str, Any]], None]) -> None:
        """機器一覧の直しの確認の札に、書けたときに呼ぶ処理を結ぶ（札が使われず捨てられたら、処理も捨てる。呼ぶのは ``_apply`` が書けた後だけ）。"""
        with self._lock:
            if token in self._plans:
                self._plan_hooks[token] = callback
                while len(self._plan_hooks) > MAX_PLANS:
                    self._plan_hooks.pop(next(iter(self._plan_hooks)), None)

    def _app_device_list(self) -> devices_model.DeviceList | None:
        if self._devices_file is None:
            return None
        try:
            return load_devices(self._devices_file)
        except DevicesFileError:
            return None

    def _app_preview_edit(self, operate: Callable[[devices_model.DeviceList], editing.EditResult]) -> dict[str, Any]:
        """REQ-98：AI の欄の機器一覧の編集の「試しの計画」（内部の口。画面の JS からは呼べない）。共通の流れの計画づくり（``plan_devices_edit``）だけを行い、
        **札を作らず・何も書かない**。返すのは、確認の窓が出るか・LLM の許可・承認の決まりが実際に変わる機器の名前・フォルダの保護された設定が消える（戻る）か・誤りの理由。"""
        try:
            plan = change.plan_devices_edit(self._paths, operate, placement.SOURCE_SCREEN, REQUESTED_BY_AI)
        except change.ChangeError as exc:
            return failure(exc.code, exc.message)
        changed = {move.device for move in plan.moves if move.before != move.after}
        for item in plan.lowerings:
            changed.update(item.devices)
        return {"ok": True, "confirm": plan.needs_confirm, "changed_devices": sorted(changed), "folder_settings": bool(plan.folder_settings),
                "empty": not plan.devices_changed and not plan.records}

    def _app_saved_lookup(self) -> Callable[[str, str], Any] | None:
        """REQ-98：最後に画面で保存した値（監査ログから読む。確かめ済みの値）を引く関数。消す前の値を覚え、戻すときに同じ値が効くようにするため。読めなければ None。"""
        try:
            return guard.load_effective(self._paths).saved.get
        except (ConfigError, DevicesFileError):
            return None

    def _app_settings_state(self) -> app_settings_flow.SettingsState | None:
        """REQ-99：AI の欄の設定の変更が使う「今の設定の写し」。config.toml・登録コマンド（commands.toml と devices.json のフォルダの一覧）を**読み直す**
        （保存の処理もファイルを読み直すため。手元の値の写しは使わない）。選べるフォントの一覧と、ログの名前の例も添える。読めなければ None（内部の口。画面の JS からは呼べない）。"""
        if self._paths.config_file is None:
            return None
        try:
            comfort = load_config(self._paths.config_file).comfort
            listed = commands_editing.list_places(self._commands_file, self._devices_file)
        except (ConfigError, commands_editing.CommandsEditError):
            return None
        values = tuple((name, getattr(getattr(comfort, name), "value", getattr(comfort, name))) for name in app_settings_flow.FIELD_LABELS)
        places = tuple(app_settings_flow.CommandPlace(item.place, ORIGIN_GLOBAL if not item.place else item.label, item.commands,
                                                      devices_model.parse_folder_path(item.place) if item.place else ()) for item in listed)
        return app_settings_flow.SettingsState(values, places, tuple(self._font_choices_view()), _log_name_example)

    def _app_known_credentials(self) -> tuple[str, ...] | None:
        return importer.registered_credential_names(self._credentials_file)

    def _app_known_secrets(self) -> tuple[str, ...]:
        """資格情報ストアにある、全部の秘密の値（パスワード・パスフレーズ・特権のパスワード。読めた分だけ。読めなければ空）。
        一括登録の依頼のときだけ読む（REQ-101）。作業記録・監査ログ・LLM の答えの記録の伏せ字に使う。送る一覧の文には使わない（一覧は伏せずに送る）。"""
        book = self._book
        if book is None:
            return ()
        try:
            names = [item.name for item in book.list()]
        except CredentialError:
            return ()
        found: list[str] = []
        for name in names:
            for value in book.known_secrets(name):
                if value not in found:
                    found.append(value)
        return tuple(found)

    def _notify_edit(self, edit: editing.EditChange) -> int:
        """直した・移した・消した機器につないでいるタブに、帯で知らせる（つないだままの接続・題・枠は変えない）。名前を変えたときは、
        知らせに新しい名前（`renamed_to`）を付け、そのタブのつなぎ直しで使う名前を替える。知らせたタブの数を返す。"""
        edited = {devices_model.name_key(old): new for old, new in edit.edited}
        renamed = {devices_model.name_key(old): new for old, new in edit.renamed}
        if not edited:
            return 0
        with self._lock:
            lives = [live for live in self._live.values() if live.opened is not None]
        count = 0
        for live in lives:
            name = self._device_name_of(live)
            key = devices_model.name_key(name)
            if not name or key not in edited:
                continue
            new = edited[key]
            event: dict[str, Any] = {"type": "notice", "gen": live.gen, "code": "device_edited", "level": "warning",
                                     "device": name}
            if new is None:
                event.update(code="device_removed", message=DEVICE_REMOVED_NOTICE)
            else:
                event["message"] = DEVICE_EDITED_NOTICE
                if key in renamed:
                    event["renamed_to"] = renamed[key]
                    event["message"] = f"{DEVICE_EDITED_NOTICE}（機器名は「{renamed[key]}」に変更されました）"
                    with self._lock:
                        live.device_alias = renamed[key]
            self._notifier.event(event)
            count += 1
        return count

    # ------------------------------------------------------------ 機器一覧の取り込み（REQ-78）

    def _import_defaults(self) -> editing.NewDeviceDefaults | dict[str, Any]:
        """取り込みで空の欄に入れる、新しい機器の最初の値（REQ-60）。設定ファイルが読めなければ、画面に返す失敗。"""
        try:
            return operations.new_device_defaults(self._paths)
        except change.ChangeError as exc:
            return failure(exc.code, exc.message)

    def devices_import_choose_file(self, current: str = "") -> dict[str, Any]:
        """取り込む表のファイル（.csv・.tsv・.xlsx）を選ぶ窓。選ばなければ `path: null`。窓が開けないときは `code: unavailable`（パスを直接入力する）。"""
        return self._device_import.choose_file(current)

    def devices_template_save(self) -> dict[str, Any]:
        """取り込みの窓の［ひな形を保存…］（REQ-95）。保存先を選ぶ窓を Python が開き、見出しと今の機器一覧を入れた表（.xlsx か .csv）を書く。
        保存先のパスは Python の中だけで持つ（画面から渡す口は無い）。選ばずに閉じたら `path: null`。同じ名前のファイルは、ダイアログで置き換えを選んだときだけ置き換わる。
        窓が開けないときは `code: unavailable`。"""
        return self._device_import.save_template()

    def devices_import_preview(self, request: dict[str, Any]) -> dict[str, Any]:
        """取り込みの確認（何も書かない）。`request` は `{file, folder, platforms}`（機器一覧の登録先フォルダ。機種が分からない行の機種の選び方は 行の番号 → linux か cisco-ios）。
        何台入るか・入らない行と理由・使わない列・無い認証情報・作るフォルダ・エラーを返す。エラーが無く足すものがあるときだけ札を返す。"""
        return self._device_import.preview(request)

    def devices_import(self, token: str) -> dict[str, Any]:
        """確認で押した「取り込む」。札が合う確認だけ、1回だけ書く（監査ログに先に書き、次に devices.json。出どころは import）。
        確認のあとに機器一覧が変わっていれば断って何も書かない。確認の窓が要る計画なら `confirm: true` と札を返す（`protected_apply` で書く）。"""
        return self._device_import.apply(token)

    # ------------------------------------------------------------ 設定の書き出し・取り込み（REQ-32）

    def config_choose_file(self, mode: str, current: str = "") -> dict[str, Any]:
        """保存（`save`）・開く（`open`）の窓で、設定のファイル（.cpconf）の場所を選ぶ。選ばなければ `path: null`。"""
        return self._transfer.choose_file(mode, current)

    def config_export(self, request: dict[str, Any]) -> dict[str, Any]:
        """設定を書き出す。`request` は `{file, kinds, encrypt, passphrase, passphrase_again, confirm_plain, overwrite}`。合言葉は使うだけで覚えない。
        同じ名前のファイルがあれば `code: exists` で断る（画面が聞いて、`overwrite: true` でもう一度）。暗号化しないときは `confirm_plain: true` が要る。"""
        return self._transfer.export(request)

    def config_import_preview(self, request: dict[str, Any]) -> dict[str, Any]:
        """取り込むファイルを読んで、何が足される・変わる・消えるかを返す（何も書かない。秘密は返さない）。`request` は `{file, passphrase}`。"""
        return self._transfer.preview(request)

    def config_import(self, token: str, confirmed: bool = False) -> dict[str, Any]:
        """見た中身を取り込む。確認が要る（保護された設定が変わる・ホスト鍵の記録を足す）ときは、1回目は書かずに確認の中身を返し（`confirm: true`）、
        確認の窓で押した「取り込む」の2回目（`confirmed: true`）でだけ書く。"""
        return self._transfer.apply(token, confirmed)

    def config_import_cancel(self) -> dict[str, Any]:
        """見た中身を捨てる（取りやめ）。"""
        return self._transfer.cancel()

    # ------------------------------------------------------------ 設定の覚え方（REQ-33）

    def _storage_state(self) -> dict[str, Any]:
        if self._storage is None:
            return {"mode": "persistent", "state": "persistent", "needs_choice": False, "needs_target": False, "unsaved": False,
                    "in_memory": False, "error": "", "warning": "", "file": "", "last_file": "", "audit_problem": ""}
        return self._storage.state()

    @staticmethod
    def _storage_missing() -> dict[str, Any]:
        return failure("settings_error", "設定ファイルの場所が決まっていません")

    def storage_view(self) -> dict[str, Any]:
        """今の覚え方（モード・状態・ファイルの場所・書き戻していないか）。合言葉・秘密は返さない。"""
        return self._storage.view() if self._storage is not None else {"ok": True, **self._storage_state()}

    def storage_unlock(self, passphrase: str) -> dict[str, Any]:
        """②の起動で、合言葉を使って前回のファイルを読む。違う・壊れている・書き換えられているときは、何も読まずに理由を返す。合言葉は覚えない。"""
        return self._storage.unlock(passphrase) if self._storage is not None else self._storage_missing()

    def storage_start_empty(self) -> dict[str, Any]:
        """②の起動で、前回のファイルを読まずに、初期状態で始める（書き戻し先は無い。読めなかったファイルは上書きしない）。"""
        return self._storage.start_empty() if self._storage is not None else self._storage_missing()

    def storage_create_file(self, request: dict[str, Any]) -> dict[str, Any]:
        """②で、今のメモリの中身で新しいファイルを作る（書き出しと同じ欄）。書けたら、そのファイルへ書き戻す。"""
        return self._storage.create_file(request) if self._storage is not None else self._storage_missing()

    def storage_mode_plan(self, after: str) -> dict[str, Any]:
        """モードの切り替えの計画（何も書かない）。聞くこと・消すものの一覧・確かめの文と、1回だけ使える札を返す。"""
        return self._storage.mode_plan(after) if self._storage is not None else self._storage_missing()

    def storage_mode_apply(self, request: dict[str, Any]) -> dict[str, Any]:
        """確かめた切り替えを行う（札は1回だけ）。②③から①へ戻すときは、確認が要れば1回目が確認の中身を返す（`confirm: true`）。"""
        return self._storage.mode_apply(request) if self._storage is not None else self._storage_missing()

    def storage_retry(self) -> dict[str, Any]:
        """書き戻せなかったものを、もう一度書く。"""
        return self._storage.retry() if self._storage is not None else self._storage_missing()

    def storage_open_folder(self) -> dict[str, Any]:
        """②のファイルの場所（フォルダ）を開く。"""
        return self._storage.open_folder() if self._storage is not None else self._storage_missing()

    def storage_close(self) -> dict[str, Any]:
        """閉じるときの知らせの「閉じる」。窓を閉じる。"""
        return self._storage.close() if self._storage is not None else {"ok": True}

    # ------------------------------------------------------------ 置き場所の欄（REQ-58）

    def _place_dirs(self) -> dict[str, Path] | None:
        """場所の種類（settings・data・logs）→ 今の場所。場所が決まっていなければ None。何も作らない。
        端末ログは、今の設定で実際に書く場所（空の設定ならデータのフォルダの下の logs、設定してあればその場所）。"""
        if self._locations is None:
            return None
        return {"settings": self._locations.settings_dir, "data": self._locations.data_dir, "logs": self._log_settings.directory}

    def _mode_line(self) -> str:
        """覚え方のモードの1行（②③のときだけ。①は空）。Python が作り、画面は出すだけ。"""
        state = self._storage_state()
        mode = state.get("mode")
        if mode == "memory":
            return LOCATIONS_MEMORY_LINE
        if mode == "file":
            file = state.get("file") or ""
            return LOCATIONS_FILE_LINE.format(file=file) if file else LOCATIONS_FILE_MISSING_LINE
        return ""

    def locations_view(self) -> dict[str, Any]:
        """置き場所の欄に出す、設定のフォルダ・データのフォルダ・端末ログのフォルダ（今の設定で書く場所）と、モードの1行・LLM のプロファイルの注記。
        何も作らず、何も書かない。"""
        places = self._place_dirs()
        if places is None:
            return failure("no_locations", "設定・データの保存先が決まっていません")
        return {"ok": True, "settings_dir": str(places["settings"]), "data_dir": str(places["data"]), "logs_dir": str(places["logs"]),
                "mode_line": self._mode_line(), "profile_note": llm_profile_editor.STORAGE_NOTE}

    def locations_open(self, kind: str) -> dict[str, Any]:
        """場所の種類（文字の `settings`・`data`・`logs` だけ）を受け、その場所を OS のファイル管理アプリで開く。開く場所は Python が決める
        （画面からパスの文字は受けない）。フォルダがまだ無ければ作らずに、いちばん近い今あるフォルダを開く（`missing: true`）。"""
        if not isinstance(kind, str) or kind not in LOCATION_KINDS:
            return _bad_request("kind")
        places = self._place_dirs()
        if places is None:
            return failure("no_locations", "設定・データの保存先が決まっていません")
        wanted = places[kind]
        nearest = nearest_existing_folder(wanted)
        if nearest is None:
            return failure("open_folder_failed", f"開けるフォルダがありません：{wanted}")
        try:
            self._place_opener(nearest)
        except OSError as exc:
            return failure("open_folder_failed", f"フォルダを開けませんでした：{nearest}（{exc.strerror or exc}）")
        return {"ok": True, "kind": kind, "opened": str(nearest), "requested": str(wanted),
                "missing": nearest != Path(os.path.abspath(wanted))}

    # ------------------------------------------------------------ AI に頼む欄（REQ-45）

    def _ai_live(self, gen: object) -> _Live | None:
        if isinstance(gen, bool) or not isinstance(gen, int):
            return None
        return self._live_of(gen)

    def ai_options(self, gen: int) -> dict[str, Any]:
        """このタブで AI に頼めるか（頼めないときは理由）と、選べる LLM のプロファイル・送り先の接続先。何も送らない。"""
        return self._ai.options(self._ai_live(gen))

    def _attach_target(self, gen: object) -> Any:
        """資料の添付の口が受ける番号：つないでいるタブは接続の通し番号、接続していないタブは、ブリッジが振った欄の番号（REQ-97。振っていない番号は受けない）。"""
        live = self._ai_live(gen)
        if live is not None:
            return live
        if self._is_app_pane(gen):
            assert isinstance(gen, int)
            return AppPaneTarget(gen)
        return None

    def ai_attach_file(self, gen: int, name: str, data: str) -> dict[str, Any]:
        """依頼の欄へドラッグ・貼り付けされたファイル1つを、添付の一覧へ足す（REQ-75）。画面の JS が読んだ名前と中身（base64 の文字）だけを受ける
        （**パスは受けない**。形式・大きさ・名前は、中身を戻す前に Python が確かめる）。足せたかは `results` の1行目。画面へ返すのは、要約と縮小画像だけ。
        接続していないタブは、欄の番号でも受ける（REQ-97。機器の一覧を渡して登録を頼むため）。"""
        return self._ai.attach_file(self._attach_target(gen), name, data)

    def rag_cases(self) -> dict[str, Any]:
        """フォルダの設定の窓の「RAG で検索する案件」：PartsPilot から案件の一覧を読む（索引が古い・未索引・読めない資料があるの印つき。時間の上限 30 秒）。
        PC の中だけで動き、LLM は使わない。読めなければ理由の文と符号（`rag_code`）を返す。"""
        return self._rag_ops.cases()

    def rag_index(self, case: str) -> dict[str, Any]:
        """「索引を更新」。案件は、最後に読んだ一覧にある名前だけ渡せる（画面から来た文字は、そのまま PartsPilot へ渡さない）。"""
        return self._rag_ops.index(case)

    def ai_attach_remove(self, gen: int, item_id: int) -> dict[str, Any]:
        """添付の一覧から1つ外す。接続していないタブは、欄の番号でも受ける（REQ-97）。"""
        return self._ai.attach_remove(self._attach_target(gen), item_id)

    def ai_attach_options(self, gen: int, item_id: int, options: dict[str, Any]) -> dict[str, Any]:
        """範囲の指定（PDF は文字を読むページと画像にするページ、xlsx はシートとセルの範囲、テキスト系は行の範囲）を変えて読み直す。"""
        return self._ai.attach_options(self._ai_live(gen), item_id, options)

    def ai_attach_preview(self, gen: int, ask: str, profile_id: str | None = None, raw: bool | None = None,
                          send_images: bool = False, use_carry: bool = False, platform: str | None = None) -> dict[str, Any]:
        """送る前の確認の画面に出す中身を作る（送らない）：送り先・実際に送る文・画像・伏せた件数と、1回だけ使える札。
        添付のほか、使う印の入った前の資料（``use_carry``。REQ-74）も同じ確認に載せる。
        選択（伏せる／原文・画像）を変えるたびに呼び直す（前の札は使えなくなる）。"""
        return self._ai.attach_preview(self._ai_live(gen), ask, profile_id, raw=raw, send_images=send_images, use_carry=use_carry,
                                       platform=platform)

    def ai_carry_remove(self, gen: int, key: str) -> dict[str, Any]:
        """前の依頼の資料を1つ外す（外したものは、その場で捨てる）。"""
        return self._ai.carry_remove(self._ai_live(gen), key)

    def ai_attach_cancel(self, gen: int) -> dict[str, Any]:
        """確認の画面の「キャンセル」。札を捨てる。何も送らない。"""
        return self._ai.attach_cancel(self._ai_live(gen))

    def ai_start(self, gen: int, ask: str, profile_id: str | None = None, token: str | None = None, use_carry: bool = False,
                 rag: bool = True, hop_in_session: bool = False, platform: str | None = None) -> dict[str, Any]:
        """依頼を始める。始める前の確かめ（開いているタブ・切れていない・機器一覧から開いた接続・そのタブで AI が動いていない・フォルダの許可・
        プロファイル・画面の状態）に外れたら、何も送らず理由を返す。機器へ送るのは送信ゲートを通したものだけで、承認は `ai_answer` からだけ。
        資料（添付・使う印の入った前の資料 ``use_carry``）があるときは、確認の画面で出した札（``token``）が要る（REQ-72・REQ-74。無ければ ``confirm_required``）。
        ``hop_in_session``（REQ-79。AI の欄の「ほかの機器へは、今の機器から乗り込む」のチェック。タブごと・既定は偽）：真そのものだけをオンとして受ける。
        ``platform``（REQ-80。AI の欄で選んだ機種 cisco-ios・linux）：接続欄から直接つないだシリアルのタブだけが見る（選ばれていなければ ``platform_required`` で断る。ほかのタブでは見ない）。"""
        result = self._ai.start(self._ai_live(gen), ask, profile_id, token, use_carry, rag, hop_in_session, platform)
        if result.get("ok"):
            self._refresh_in_use()  # 始めた作業の記録を、使用中の印に載せる
        return result

    def ai_tab_cancel(self, request_id: str) -> dict[str, Any]:
        """AI が開いたタブの接続を取り消す（知らないホストキーの確認を断る・帯を閉じる・タブを閉じる）。AI の作業には「止める」答えになる
        （知らないホストキーを受け入れない）。待っていない頼みの番号なら何もしない。"""
        if not isinstance(request_id, str):
            return _bad_request("request_id")
        return {"ok": True, "cancelled": self._ai_tabs.cancel(request_id)}

    def ai_stop(self, gen: int) -> dict[str, Any]:
        """中止：待っている問いを取り消し、その1手の結果を受け取ってから止める。端末へ Ctrl+C は送らない。接続していないタブの欄の番号（REQ-96）も受ける。"""
        return self._ai.stop(gen) if self._ai_live(gen) is not None or self._is_app_pane(gen) else failure("not_connected", "接続していません")

    # ---- 接続していないタブの AI の欄（REQ-96。ADR-0046 決定5）

    def _is_app_pane(self, pane_id: object) -> bool:
        if isinstance(pane_id, bool) or not isinstance(pane_id, int):
            return False
        with self._lock:
            return pane_id in self._app_panes

    def ai_app_options(self, pane_id: int = 0) -> dict[str, Any]:
        """接続していないタブの AI の欄：選べるプロファイル（全部。初めは「今使う設定」）と、送り先の名前・接続先（送る前から欄に見せる）。何も送らない。
        欄の番号を 0 で渡すと、番号を振る（接続の通し番号と同じ数え方なので、接続の番号と重ならない）。渡した番号は、振ったものだけ受ける。"""
        if isinstance(pane_id, bool) or not isinstance(pane_id, int):
            return _bad_request("pane_id")
        result = self._ai.app_options()
        if not result.get("ok"):
            return result
        stale: list[int] = []
        with self._lock:
            if pane_id == 0:
                self._generation += 1
                pane_id = self._generation
                self._app_panes.add(pane_id)
                if len(self._app_panes) > MAX_APP_PANES:  # 上限を超えた：動いていない古い番号から捨てる（番号は増える一方なので、小さいほど古い）
                    stale = sorted(self._app_panes - {pane_id})
            elif pane_id not in self._app_panes:
                return failure("no_tab", "このタブは開いていません")
        excess = len(stale) + 1 - MAX_APP_PANES
        for old in stale:
            if excess <= 0:
                break
            pane = self._ai.pane(old)
            if pane is not None and not self._pane_idle(pane):
                continue  # 動いている欄は捨てない
            self._ai.forget(old)
            with self._lock:
                self._app_panes.discard(old)
            excess -= 1
        return {**result, "pane": pane_id}

    def ai_app_start(self, pane_id: int, ask: str, profile_id: str | None = None) -> dict[str, Any]:
        """接続していないタブから、アプリの操作（接続・ログ・タブの切り替え・機器一覧の絞り込み）を頼む。機器の調査は頼めない（接続してから）。
        送る先のプロファイルは、人が欄で選んだもの。送る前の確かめ・関所（伏せ字・上限・作業記録）・監査ログは、接続中のタブと同じ。"""
        if not self._is_app_pane(pane_id):
            return failure("no_tab", "このタブは開いていません")
        result = self._ai.app_start(pane_id, ask, profile_id)
        if result.get("ok"):
            self._refresh_in_use()
        return result

    def ai_app_undo(self, gen: int) -> dict[str, Any]:
        """［元に戻す］（REQ-97）：直前の AI からの登録を戻す。接続していないタブの欄の番号と、接続の通し番号のどちらも受ける（ブリッジが振った・開いている番号だけ）。
        戻す物を見せるカードが AI の欄に出て、人が［元に戻す］を押してから、機器・フォルダの削除をまとめた1回の直しとして共通の流れ（監査ログが先）で戻す。
        戻せる登録（直前の1回だけ・アプリを終えると消える）が無ければ、何もせずに理由を返す。LLM は使わない。"""
        if self._ai_live(gen) is None and not self._is_app_pane(gen):
            return failure("no_tab", "このタブは開いていません")
        assert isinstance(gen, int)
        result = self._ai.app_undo(gen)
        if result.get("ok"):
            self._refresh_in_use()
        return result

    def ai_app_forget(self, pane_id: int) -> dict[str, Any]:
        """タブを閉じた・つないだとき、欄の番号を捨てる（動いていれば、先に取り消す）。"""
        if not self._is_app_pane(pane_id):
            return {"ok": True, "forgot": False}
        self._ai.forget(pane_id)
        with self._lock:
            self._app_panes.discard(pane_id)
        return {"ok": True, "forgot": True}

    # ---- AI の欄から頼むアプリの操作が使う、画面と同じ処理への口（AppHost。REQ-96）

    def _app_tabs(self) -> list[TabInfo]:
        with self._lock:
            lives = list(self._live.values())
        tabs: list[TabInfo] = []
        for live in lives:
            opened = live.opened
            connected = opened is not None and not live.closed
            state = str(opened.log.state) if connected and opened is not None else ""
            tabs.append(TabInfo(live.gen, live.device_name if live.in_device_list else "", state, connected))
        return tabs

    def _app_devices(self) -> list[devices_model.Device] | None:
        if self._devices_file is None:
            return None
        try:
            return list(load_devices(self._devices_file).devices)
        except DevicesFileError:
            return None

    def _app_blocked(self, gen: int, origin: int) -> str:
        """再接続・もう1つ開くを断る理由（行えるなら空）：AI の作業中・別の作業が使用中・人の番・AI の番のタブ。頼んだ欄のタブ自身は、自分の作業を数えない。"""
        live = self._live_of(gen)
        if live is None or live.opened is None or live.closed:
            return "そのタブは閉じられたか、接続していません"
        pane = self._ai.pane(gen)
        if gen != origin and pane is not None and (pane.running or pane.reserved):
            return "そのタブでは AI の作業が動いています。終わってから頼んでください"
        if live.borrowed or self._ai_tabs.is_borrowed(gen):
            return "そのタブは、別の AI の作業が使用中です"
        if gen != origin and pane is not None and (pane.human_waiting or pane.waiting_for_human):
            return "そのタブは、人の番（承認や質問の待ち）です。先に答えてください"
        if live.ai_turn:
            return "そのタブは、AI が操作中です"
        return ""

    def ai_manual(self, gen: int) -> dict[str, Any]:
        """［手動で操作］（REQ-86）：人に渡し（AI の番を外す）、作業は終わらせず「人の番」で待つ（``ai_human_turn`` の start が届く）。
        戻すのは ``ai_resume``。人の番のまま中止・タブを閉じる・アプリを閉じると、作業は中断で終わる。"""
        return self._ai.manual(gen) if self._ai_live(gen) is not None else failure("not_connected", "接続していません")

    def ai_resume(self, gen: int) -> dict[str, Any]:
        """［AI に戻す］（REQ-86）：人の番で待っている同じ作業を続けさせる。戻す前に、AI を始める前と同じ画面の確かめ（画面が読める・プロンプトにいる・
        入力途中の文字が無い・全画面のアプリでない）を通す。通らなければ人の番のままにして、理由（``message``）を返す。人の番の間に人が打ったコマンドと結果は、
        流れが端末ログから読み、伏せ字をかけて調査メモの事実にする。承認を通す口ではない。"""
        return self._ai.resume(gen) if self._ai_live(gen) is not None else failure("not_connected", "接続していません")

    def ai_conversations(self, gen: int) -> dict[str, Any]:
        """このタブの機器の前の会話の一覧（REQ-86。新しい順・10件まで。作業記録から毎回作る。画面は、このタブの会話がまだ空のときに［前の会話を開く］で使う）。"""
        return self._ai.conversations(self._ai_live(gen))

    def ai_open_conversation(self, gen: int, conversation_id: str) -> dict[str, Any]:
        """前の会話を開く（REQ-86）：やり取り（依頼・答えの数行）を返す。次の質問は、その会話の続き（前の作業の事実を引き継いだ新しい作業）。
        止まった作業を途中から動かす口ではない（ADR-0022 決定3）。"""
        return self._ai.open_conversation(self._ai_live(gen), conversation_id)

    def ai_new_conversation(self, gen: int) -> dict[str, Any]:
        """［新しい会話］（REQ-86）：このタブの会話を捨てる（作業記録には残る）。動いている作業があれば断る。"""
        return self._ai.new_conversation(self._ai_live(gen))

    def ai_conversation_report(self, gen: int, task_id: str) -> dict[str, Any]:
        """会話の中の作業1つの［詳しいレポート］（REQ-86）：作業記録から報告を読み直して返す（再起動の後の会話でも使う）。"""
        return self._ai.conversation_report(self._ai_live(gen), task_id)

    def ai_insert_command(self, gen: int, text: str) -> dict[str, Any]:
        """報告の［端末に入れる］（REQ-83）：報告の「次にできること」にあった1行のコマンドを、端末の入力の行に**文字だけ**入れる。
        Enter は送らない（機器で動くのは、人が Enter を押したときだけ）。人の打鍵と同じ口（``send_input`` と同じ ``send_keys``）で送る。
        報告を出したときに覚えた一覧に、ちょうど入っている文字だけを受ける。接続していない・AI の番・調査が動いている・承認や質問を待っている・
        改行や制御文字を含む・一覧に無い、のどれかなら断り、何も送らない。"""
        if isinstance(gen, bool) or not isinstance(gen, int):
            return _bad_request("session_id")
        if not isinstance(text, str):
            return _bad_request("text")
        live = self._live_of(gen)
        if live is None or live.opened is None:
            return failure("not_connected", "接続していません")
        pane = self._ai.pane(gen)
        if text not in (pane.insertable if pane is not None else ()):
            return failure("not_listed", "報告に書かれたコマンドではないので、端末に入れません")
        if not text or any(ord(ch) < 0x20 or 0x7F <= ord(ch) <= 0x9F or ch in "\u2028\u2029" for ch in text):
            return failure("bad_text", "改行や制御文字を含むため、端末に入れません")
        session = live.opened.session
        if session.is_ai_turn or live.ai_turn:
            return failure("ai_turn", "AI が操作中なので、端末に入れません。AI の操作が終わってから押してください")
        if pane is not None and (pane.running or pane.reserved):
            return failure("running", "AI が調査中なので、端末に入れません。終わってから押してください")
        if pane is not None and pane.waiting_for_human:
            return failure("waiting", "AI の欄で承認や質問を待っているので、端末に入れません。先に答えてください")
        session.send_keys(text)
        return {"ok": True}

    def ai_answer(self, gen: int, question_id: str, answer: str | list[dict[str, Any]], binding_hash: str | None = None) -> dict[str, Any]:
        """画面の人の答え。**承認を受ける口はこれだけ**（AI・CLI の引数・依頼のファイルからは通せない）。そのタブの、いま画面に出している問いの ID と
        一致する答えだけを受ける（違う ID・古い ID・選べない答えは断る）。承認は、画面に出した中身の照合値が、問いの照合値と一致するときだけ受け、
        違えば断って、新しい ID で出し直す。AI の質問（REQ-73）への答えは、文字ではなく、問いごとに選んだもの（`{"choice": 番号}` か `{"other": 文}`）の並びで、
        AI の質問のときだけ受ける（承認などほかの問いに並びの答えを渡したら断る。確かめは gui/ai_asker.py）。"""
        if self._ai_live(gen) is None and not self._is_app_pane(gen):  # 接続していないタブの欄の番号（REQ-96）も受ける
            return failure("not_connected", "接続していません")
        return self._ai.answer(gen, question_id, answer, binding_hash)

    def ai_drawn(self, gen: int, question_id: str) -> dict[str, Any]:
        """画面が問いを描き終えた合図（2026-12-09 決定者）。承認などの問いの「1秒は押せない」は、ここで受けた時刻から数える（合図が来ていない問いの答えは
        ``ai_answer`` が断る）。画面から受けるのはタブと問いの ID だけ（時刻は受けない）。問いごとに最初の1回だけ効く。知らない ID・古い ID は捨てる（gui/ai_asker.py）。"""
        if self._ai_live(gen) is None and not self._is_app_pane(gen):  # 接続していないタブの欄の番号（REQ-96）も受ける
            return failure("not_connected", "接続していません")
        return self._ai.drawn(gen, question_id)

    def ai_always_plan(self, gen: int, question_id: str, boundary: int) -> dict[str, Any]:
        """承認の画面で「常に承認」を押したとき。画面から受けるのは、タブ・問いの ID・**境目の番号（先頭から何語までを同じとするか）だけ**。
        覚える語の並びは、待っている問いの申し出（ゲートが作ったもの）から作る（画面から語の文字は受けない）。
        保護された設定の変更の案を作り、確認の中身と札を返す（下げる向きなので、確認の画面を通さないと書かない。書くのは `protected_apply`）。
        確認で書けたら、その問いは「常に承認」の答えを受けるようになる。すでに同じものを覚えていれば、確認なしで「保存が済んだ」にする。"""
        if self._ai_live(gen) is None:
            return failure("not_connected", "接続していません")
        if isinstance(boundary, bool) or not isinstance(boundary, int) or boundary < 1:
            return _bad_request("boundary")
        offer = self._ai.standing_offer_of(gen, question_id)
        if offer is None:
            return failure("no_question", "［今後も許可］を選べる確認が、現在はありません")
        try:
            entry = devices_model.AlwaysApprove.from_boundary(offer.words, boundary)
            plan = operations.plan_always_add(self._paths, offer.folder, entry)
        except devices_model.FieldError as exc:
            return failure("invalid_input", str(exc))
        except change.ChangeError as exc:
            return failure(exc.code, exc.message)
        if operations.is_noop(plan):  # すでに覚えている：確認は要らない
            return {"ok": True, "applied": True, "saved": self._ai.mark_standing_saved(gen, question_id), "items": 0}
        if not plan.needs_confirm:
            result = self._apply(plan)
            if result.get("ok"):
                result["saved"] = self._ai.mark_standing_saved(gen, question_id)
            return result
        with self._lock:
            self._plans[plan.token] = plan
            self._always_tokens[plan.token] = (gen, question_id)
            self._drop_old_plans()
        return {"ok": True, "applied": False, "confirm": True, "token": plan.token, "folder": offer.folder, "entry": entry.display(),
                **operations.protected_confirm_view(plan)}

    def folder_always_remove(self, path: str, indexes: list[int]) -> dict[str, Any]:
        """フォルダの設定の窓の「常に承認」の一覧から外す（外すのは厳しくする向きなので、確認の画面は要らない。すぐ書く）。`indexes` は、
        `folder_settings` の `always_approve.own` の `index`。引き継いだ件（親のフォルダの件）は、親のフォルダの設定の窓から外す。"""
        if not isinstance(path, str) or not isinstance(indexes, list):
            return _bad_request("path, indexes")
        try:
            plan = operations.plan_always_remove(self._paths, path, indexes)
        except change.ChangeError as exc:
            return failure(exc.code, exc.message)
        if plan.needs_confirm:  # 外すのは確認なしのはず。確認が要る計画になったら、書かずに断る（安全側）
            return failure("invalid_input", "この変更は、この操作からは行えません")
        return self._apply(plan)

    # ------------------------------------------------------------ コマンドの分類ルールの窓（REQ-84）

    def rules_row(self, os_kind: str, ident: str) -> dict[str, Any]:
        """承認の画面の「パターン」ボタンが押されたとき：機種と識別子から、今の一覧の項目を引き直して返す（画面から受けるのは、この2つだけ）。
        項目が今の一覧に無ければ断る（同梱の一覧が改訂された・識別子が違う）。読むだけで、何も書かない。"""
        if not isinstance(os_kind, str) or not isinstance(ident, str):
            return _bad_request("os, ident")
        try:
            return {"ok": True, "row": operations.rule_row(self._paths, os_kind, ident), "oses": list(SUPPORTED_OS)}
        except change.ChangeError as exc:
            return failure(exc.code, exc.message)

    def rules_search(self, os_kind: str, command: str) -> dict[str, Any]:
        """コマンドを入れて、当たる行を探す（コマンドが空なら、一覧の最初の部分）。実際に分類して、当たった項目だけを返す。読むだけ。"""
        if not isinstance(os_kind, str) or not isinstance(command, str):
            return _bad_request("os, command")
        if len(command) > MAX_RULE_COMMAND_CHARS:
            return failure("invalid_input", f"コマンドが長すぎます（{MAX_RULE_COMMAND_CHARS} 文字まで）")
        try:
            return {"ok": True, **operations.rule_search(self._paths, os_kind, command)}
        except change.ChangeError as exc:
            return failure(exc.code, exc.message)

    def rules_overrides(self, os_kind: str) -> dict[str, Any]:
        """その機種の上書きの一覧（効いているもの・確かめ待ち・使えないもの）。読むだけ。"""
        if not isinstance(os_kind, str):
            return _bad_request("os")
        try:
            return {"ok": True, "oses": list(SUPPORTED_OS), **operations.rule_overrides_state(self._paths, os_kind)}
        except change.ChangeError as exc:
            return failure(exc.code, exc.message)

    def rules_override_plan(self, os_kind: str, ident: str, new: str) -> dict[str, Any]:
        """項目の分類を上書きする（または ``remove`` で上書きを消す）計画。画面から受けるのは、機種・識別子・新しい分類（read・change・unknown・danger・remove）だけ。
        上書きの中身（ファイル・区分・項目の文・元の分類）は、Python が今の一覧から引き直して作る。軽くなる向きは、書かずに確認の札・当たるコマンドの例・警告を返す
        （`confirm: true`。人が確認の窓で「変更する」を押したら `protected_apply` に札を渡す）。重くする向きは確認なしですぐ書く。"""
        if not isinstance(os_kind, str) or not isinstance(ident, str) or not isinstance(new, str):
            return _bad_request("os, ident, new")
        try:
            plan = operations.plan_rule_override(self._paths, os_kind, ident, new)
        except change.ChangeError as exc:
            return failure(exc.code, exc.message)
        if operations.is_noop(plan):
            return {"ok": True, "applied": True, "items": 0}
        if not plan.needs_confirm:
            return self._apply(plan)
        with self._lock:
            self._plans[plan.token] = plan
            self._drop_old_plans()
        return {"ok": True, "applied": False, "confirm": True, "token": plan.token, **operations.protected_confirm_view(plan)}

    def ai_unfinished(self) -> dict[str, Any]:
        """再起動の後に見せる、終わっていない作業（作業記録から毎回計算する）。続きから動かす口は無い。この起動で動いている作業は含めない。"""
        if self._locations is None:
            return {"ok": True, "items": []}
        running = {pane.task_id for pane in self._ai.panes().values() if pane.running}
        items = [item for item in unfinished.find_unfinished(self._locations.data_dir) if item.task_id not in running]
        return {"ok": True, "items": [ai_view.unfinished_view(item) for item in items]}

    def ai_record_close(self, task_id: str, choice: str) -> dict[str, Any]:
        """再起動の後の記録を閉じる（「記録を閉じる」「新しく頼む」）。作業記録に「記録を閉じた」を追記するだけ（前の行は変えない）。
        書けなければ理由を返し、記録はそのまま残す。"""
        if self._locations is None:
            return failure("no_locations", "データフォルダが決まっていないため、記録を閉じられません")
        if not isinstance(task_id, str) or choice not in unfinished.CHOICES:
            return _bad_request("task_id, choice")
        if any(pane.running and pane.task_id == task_id for pane in self._ai.panes().values()):
            return failure("task_running", "実行中の作業の記録は閉じられません")
        try:
            unfinished.close_task(self._locations.data_dir, task_id, choice=choice, source=unfinished.CLOSE_FROM_GUI)
        except Exception as exc:  # noqa: BLE001 - 書けなかった理由を出して、記録はそのまま残す
            return failure("record_close_failed", f"記録を閉じられませんでした（{ai_view.shown(str(exc), 300)}）。記録はそのまま残っています")
        return {"ok": True, "task_id": task_id, "choice": choice}

    def ai_report_export(self, gen: int) -> dict[str, Any]:
        """報告のテキストを、保存先を決める窓で選んだファイルへ書く。書く中身は Python が持っている報告（画面から受けた文字は書かない）。"""
        if isinstance(gen, bool) or not isinstance(gen, int):
            return failure("no_report", "保存できるレポートがまだありません")
        pane = self._ai.pane(gen)
        if pane is not None:
            task_id, report_text = pane.task_id or "", pane.report_text
        else:  # 閉じた接続の欄は捨てた後：覚えておいた報告の文を使う
            with self._lock:
                task_id, report_text = self._closed_reports.get(gen, ("", ""))
        if not report_text:
            return failure("no_report", "保存できるレポートがまだありません")
        if self._text_saver is None:
            return failure("no_saver", "保存先を選択するダイアログを使用できません")
        try:
            chosen = self._text_saver(f"{task_id or 'report'}.txt")
        except Exception:  # noqa: BLE001
            return failure("save_failed", "保存先を選択できませんでした")
        if not chosen:
            return {"ok": True, "saved": False}
        try:
            Path(chosen).write_text(report_text + "\n", encoding="utf-8")
        except OSError as exc:
            return failure("save_failed", f"保存できませんでした（{exc.strerror or type(exc).__name__}）")
        return {"ok": True, "saved": True, "file": Path(chosen).name}

    # ------------------------------------------------------------ AI の欄の音声入力（REQ-59。中身は gui/voice.py）

    def voice_open(self) -> dict[str, Any]:
        """AI の欄を開いたとき。まだ起動していなければ、別のスレッドで PartsPilot の CLI を探して音声入力（voice-serve）を窓に1つ起こす。
        落ちた後は、開くたびに1回だけ起こし直す。今の状態（`state`・ボタンを出すか `available`・押せるか `ready`）を返す。**文字を入力欄に入れるだけで、送らない**"""
        return self._voice.open()

    def voice_start(self, gen: int) -> dict[str, Any]:
        """録音を始める（窓全体で同時に1つ。そのタブの AI の作業が動いている間・ready の前は断る）。"""
        return self._voice.start(gen)

    def voice_stop(self, gen: int, profile_id: str | None = None) -> dict[str, Any]:
        """録音を止める。設定「LLM で文脈を踏まえて直す」がオンで、機器のフォルダにこの主のプロファイルの許可があるときだけ、直しを頼む。"""
        return self._voice.stop(gen, profile_id)

    def voice_cancel(self, gen: int | None = None) -> dict[str, Any]:
        """Esc：録音を捨てる・直しを取り消す。"""
        return self._voice.cancel(gen)

    def voice_view(self, check: bool = False) -> dict[str, Any]:
        """音声入力の今の状態と、設定の窓の「音声入力」タブの値（4項目・今使えるか・見つけた場所・部品の版）。読むだけ。"""
        return self._voice.view(check=bool(check))

    def voice_settings_save(self, values: dict[str, Any]) -> dict[str, Any]:
        """「音声入力」タブの保存（音声入力を使う・LLM で文脈を踏まえて直す・ボタンの押し方・PartsPilot の CLI の場所）。
        保存したら、動いている音声入力を止める（次に AI の欄を開いたときから新しい設定で動く）。"""
        return self._voice.settings_save(values)

    def _voice_saved(self, comfort: Any) -> None:
        self._comfort = replace(self._comfort, **{name: getattr(comfort, name) for name in VOICE_FIELDS})

    # ------------------------------------------------------------ 設定の窓の「AI」タブ（REQ-57。中身は gui/llm_settings.py）

    def llm_profiles_view(self, selected_id: str | None = None) -> dict[str, Any]:
        """「LLM のプロファイル」欄と「役割ごとのプロファイル」欄に出す値を返す（読むだけ。ファイルを作らない・書かない）。キーの値は返さない。"""
        if self._locations is None:
            return failure("no_settings", "設定フォルダが決まっていません")
        return {"ok": True, "view": self._llm.view(selected_id if isinstance(selected_id, str) else None)}

    def llm_profile_select(self, current_id: str, typed: dict[str, Any], target_id: str) -> dict[str, Any]:
        """別のプロファイルを選ぶ。保存していない変更があるときは、書かずに「変更を捨てて、別のプロファイルを選びますか？」の確かめを返す。"""
        return self._llm.select(current_id, typed, target_id)

    def llm_profile_save(self, current_id: str, typed: dict[str, Any]) -> dict[str, Any]:
        """「保存」。名前・形式・接続先を変えるときは、書かずに3択（新しいプロファイルとして保存・書き換える・キャンセル）の確かめを返す。"""
        return self._llm.save(current_id, typed)

    def llm_profile_add(self, current_id: str, typed: dict[str, Any], template: str) -> dict[str, Any]:
        """「新規作成」（ひな形を選んで1件足す）。保存していない変更があるときは、先に3択の確かめを返す。"""
        return self._llm.add(current_id, typed, template)

    def llm_profile_duplicate(self, current_id: str, typed: dict[str, Any]) -> dict[str, Any]:
        """「複製」（キーは写さない）。保存していない変更があるときは、先に3択の確かめを返す。"""
        return self._llm.duplicate(current_id, typed)

    def llm_profile_delete(self, current_id: str) -> dict[str, Any]:
        """「削除…」。使用中・最後の1つは断る。消せるときは、保管庫のキーも消す旨の確かめを返す。"""
        return self._llm.delete(current_id)

    def llm_profile_use(self, current_id: str, typed: dict[str, Any]) -> dict[str, Any]:
        """「このプロファイルを使う」（llm-profiles.json の active を変える）。保存していない変更があるときは断る。"""
        return self._llm.use(current_id, typed)

    def llm_profile_answer(self, token: str, choice: str, typed: dict[str, Any] | None = None) -> dict[str, Any]:
        """確かめの答え。待っている確かめの札と答えが合うときだけ行う（画面の側から確かめを飛ばして書かせない）。"""
        return self._llm.answer(token, choice, typed)

    def llm_key_save(self, profile_id: str, key: str, token: str | None = None) -> dict[str, Any]:
        """「保管庫に保存」。もうキーがあるときは、1回目は置き換えの確かめを返し、2回目（札つき）でだけ入れる。キーは返さない・持たない。"""
        return self._llm.key_save(profile_id, key, token)

    def llm_key_delete(self, profile_id: str) -> dict[str, Any]:
        """キーの「削除…」。確かめを返し、答えの「はい」で保管庫から消す。"""
        return self._llm.key_delete(profile_id)

    def llm_key_check(self, profile_id: str) -> dict[str, Any]:
        """キーの「確かめる」（REQ-69）。そのプロファイルのキー1つだけを OS の認証情報ストアから読み、控えを直して、状態を返す。キーの値は返さない。"""
        return self._llm.key_check(profile_id)

    def llm_check(self, current_id: str, typed: dict[str, Any]) -> dict[str, Any]:
        """「AI 接続テスト」。送る前に、接続先・モデル・送る文・キーの読み元の確かめを返す。答えの「送る」で、固定の1行を1回だけ送る。"""
        return self._llm.check(current_id, typed)

    def llm_cli_check(self, api_format: str, cli_path: str = "") -> dict[str, Any]:
        """CLI のパスの「確認」（REQ-81）。空欄なら PATH とよくある入れ場所から探し、入っていればその場所で、CLI が動くか（版が取れるか）を返す。何も書かない・キーを使わない。"""
        return self._llm.cli_check(api_format, cli_path)

    def llm_choose_cli(self, current: str = "") -> dict[str, Any]:
        """CLI の場所を選ぶ窓（OS のファイルの窓）を開く。選んだ場所を `path` に返す。"""
        return self._llm.choose_cli(current)

    def llm_profiles_export(self, current_id: str, typed: dict[str, Any]) -> dict[str, Any]:
        """「書き出す…」（REQ-91）。件数と「API キーは入りません」の確かめを返し、答えで OS の保存の窓を開いて書く。パスは受け取らない。"""
        return self._llm.export_(current_id, typed)

    def llm_profiles_import(self, current_id: str, typed: dict[str, Any]) -> dict[str, Any]:
        """「取り込む…」（REQ-91）。OS の開く窓でファイルを選び、足す名前・接続先の一覧の確かめを返す。答えで足す。パスは受け取らない。"""
        return self._llm.import_(current_id, typed)

    def llm_roles_save(self, roles: dict[str, Any]) -> dict[str, Any]:
        """「役割の設定を保存」（config.toml の `[llm]` だけを書く）。"""
        return self._llm.roles_save(roles)

    def llm_limits_save(self, current_id: str, request: dict[str, Any]) -> dict[str, Any]:
        """「上限を保存」（REQ-62）：縛り方・上限の値・読める量・このモデルの単価・為替を、llm-usage.toml に1回で書く。
        選べない縛り方（トークン数が返らないのに費用・トークン、手元の LLM で費用）は断る。"""
        return self._llm.limits_save(current_id, request)

    def _on_closing(self) -> bool:
        """窓の「閉じる前」の知らせ（launch.py が渡す）。②は1回目に閉じるのを止めて知らせる（偽を返す）。それ以外は後始末をして、閉じてよい（真）。"""
        if self._storage is not None and not self._storage.on_closing():
            return False
        self._shutdown()
        return True

    def _menu_open_settings(self, tab: str) -> None:
        """窓のメニュー「設定」から、設定の窓の「保存」のタブを開くよう、画面へ知らせる（pywebview の別のスレッドから呼ばれる）。"""
        self._notifier.event({"type": "open_settings", "tab": tab})

    def set_window_title(self, title: str) -> dict[str, Any]:
        """ウィンドウの題を今のタブの題にする（制御文字は除く。無ければ `CommandPilot`）。"""
        text = window_title(title)
        if self._title_setter is not None:
            try:
                self._title_setter(text)
            except Exception:  # noqa: BLE001 - 窓が閉じかけなど。題が変わらないだけ
                pass
        return {"ok": True}

    # ------------------------------------------------------------ 窓を閉じるとき（画面からは呼べない）

    def _shutdown(self) -> None:
        """閉じるときの後始末（何度呼んでもよい）。2回目からは、1回目が終わるのを上限つきで待つだけ。
        AI の作業は取り消した後、終わるまで（上限 ``SHUTDOWN_AI_WAIT_SECONDS``）待つ（作業記録・監査ログの終わりの行、LLM の「送信中」の印の片付け、
        CLI 型の LLM の子プロセスの後始末を、プロセスを終わらせる前に済ませるため）。端末を閉じる（端末ログの最後を書く）のも上限つきで待つ。"""
        with self._lock:
            first = not self._shutdown_started
            self._shutdown_started = True
        if not first:
            self._shutdown_done.wait(SHUTDOWN_WAIT_SECONDS)
            return
        try:
            self._voice.shutdown()  # 音声入力の子プロセスを必ず止める（残さない）
            self._ai.cancel_all()
            self._asker.cancel_all()
            self._ai.join_all(timeout=SHUTDOWN_AI_WAIT_SECONDS)  # 取り消した作業が終わりの行を書いて止まるまで待つ（固まっても上限で先へ進む）
            with self._lock:
                gens = list(self._live)
                self._pending.clear()
                self._replace_pending.clear()

            def close_all() -> None:
                for gen in gens:
                    try:
                        self._close_live(gen)
                    except Exception:  # noqa: BLE001 - 1つの後始末の失敗で、ほかの端末を閉じ損ねない
                        pass

            closer = threading.Thread(target=close_all, name="shutdown-close", daemon=True)
            closer.start()
            closer.join(SHUTDOWN_CLOSE_WAIT_SECONDS)  # セッション・端末ログの書き手が閉じ終わるまで（固まっても上限で先へ進む）
            marker, self._in_use = self._in_use, None  # 閉じた後に、遅れて来る切断の知らせが印を書き直さないよう、先に外す
            if marker is not None:
                marker.remove()  # 閉じるときに使用中の印を消す（REQ-61）
            self._notifier.stop()
        finally:
            self._shutdown_done.set()

    def _wait_shutdown(self, timeout: float) -> bool:
        """閉じるときの後始末が終わるまで待つ（launch.py が呼ぶ）。終わっていれば真。"""
        return self._shutdown_done.wait(timeout)

    # ------------------------------------------------------------ 使用中の印（REQ-61。画面からは呼べない）

    def _start_in_use(self) -> None:
        """窓が開いたら、使用中の印を置く（この時点では何も書いていない）。launch.py が呼ぶ。"""
        self._refresh_in_use()

    def _refresh_in_use(self) -> None:
        """いま書いている端末ログ（開いている接続の①②）と、開いているタブの AI の作業記録（動いていなくても、タブを閉じるまで。安全側）で、印を書き直す。
        書けなくても画面は止めない。"""
        marker = self._in_use
        locations = self._locations
        if marker is None or locations is None:
            return
        with self._lock:
            lives = list(self._live.items())
        names: list[str] = []
        for gen, live in lives:
            opened = live.opened
            if opened is not None:
                for path in (opened.raw_log_path, opened.events_log_path):
                    if path is not None:
                        names.append(archive_name(path, locations.data_dir))
            pane = self._ai.pane(gen)
            if pane is not None and pane.task_id:
                names.append(task_arcname(f"{pane.task_id}.jsonl"))
        marker.update(names)

    # ------------------------------------------------------------ 内部

    @property
    def _opened(self) -> dict[int, OpenedTerminal]:
        """開いている端末（番号 → 端末）。"""
        with self._lock:
            return {gen: live.opened for gen, live in self._live.items() if live.opened is not None}

    def _live_of(self, gen: int) -> _Live | None:
        with self._lock:
            return self._live.get(gen)

    def _device_lives(self, device_name: str) -> list[_Live]:
        """機器一覧のその機器から開いた接続の並び（AI が使い回せる候補。REQ-67）。"""
        with self._lock:
            return [live for live in self._live.values() if live.in_device_list and live.device_name == device_name]

    def _pane_running(self, gen: int) -> bool:
        pane = self._ai.pane(gen)
        return pane is not None and (pane.running or pane.reserved)

    def _close_live(self, gen: int) -> None:
        self._ai_tabs.forget_tab(gen)  # 使用中の印を捨てる（タブが閉じた・切れた。REQ-67）
        self._ai_tabs.cancel_origin(gen)  # このタブから出ている「新しいタブを開く」頼みも取り消す
        self._voice.tab_closed(gen)  # そのタブの録音・直しがあれば取り消す
        self._ai.cancel(gen, "closed")  # 切断・タブを閉じる・アプリを閉じる：そのタブの AI を取り消す（待っている問いは「答えなし」。終わった報告は残す）
        with self._lock:
            live = self._live.pop(gen, None)
        if live is not None and live.opened is not None:
            try:
                live.opened.close()
            except Exception:  # noqa: BLE001 - 後始末の失敗で止めない
                pass
        if live is not None:
            self._notifier.forget(gen)  # 画面への知らせの、この接続の文字の数え（もう使わない）
            self._retire_pane(gen)  # この接続の AI の欄は、作業が止まってから捨てる（添付の原文・前の資料・履歴を終了まで持たない）
        self._refresh_in_use()  # 接続を閉じた・捨てた

    @staticmethod
    def _pane_idle(pane: Any) -> bool:
        """AI の欄で、作業（調査・アプリの操作・始める前の確かめ）が動いていないか。"""
        thread = getattr(pane, "thread", None)
        return not pane.running and not pane.reserved and not (thread is not None and thread.is_alive())

    def _retire_pane(self, gen: int) -> None:
        """閉じた接続の AI の欄を捨てる。動いている間は捨てず（作業記録を書き終えるまで、欄の中身を使う）、止まってから捨てる（裏のスレッドで待つ）。
        捨てる前に、報告の文だけを覚える（切断の後も［レポートを保存］を使えるように。数に上限あり）。"""
        pane = self._ai.pane(gen)
        if pane is None:
            return
        if self._pane_idle(pane):
            self._forget_pane(gen, pane)
            return

        def wait_and_forget() -> None:
            while not self._pane_idle(pane):
                thread = getattr(pane, "thread", None)
                if thread is not None and thread.is_alive() and thread is not threading.current_thread():
                    thread.join(PANE_RETIRE_POLL_SECONDS)
                else:
                    threading.Event().wait(PANE_RETIRE_POLL_SECONDS)
            self._forget_pane(gen, pane)

        threading.Thread(target=wait_and_forget, name=f"ai-retire-{gen}", daemon=True).start()

    def _forget_pane(self, gen: int, pane: Any) -> None:
        if self._ai.pane(gen) is not pane:  # もう別の欄に入れ替わった・捨てた
            return
        with self._lock:
            if gen in self._live:  # 同じ番号の接続がまだある（ふつうは起きない）：捨てない
                return
            if pane.report_text:
                self._closed_reports[gen] = (pane.task_id or "", pane.report_text)
                while len(self._closed_reports) > MAX_CLOSED_REPORTS:
                    self._closed_reports.popitem(last=False)
        self._ai.forget(gen)

    def _send_paste(self, live: _Live, text: str) -> None:
        assert live.opened is not None
        live.opened.session.send_paste(text, self._paste_line_delay_ms, self._paste_char_delay_ms)

    def _take_pending(self, passcode: object) -> _Pending | None:
        """合言葉に合う確認待ちを取り出す（1回だけ使える。ロックの中で呼ぶ）。"""
        if not isinstance(passcode, str):
            return None
        for key in list(self._pending):
            if secrets.compare_digest(key.encode(), passcode.encode()):
                return self._pending.pop(key)
        return None

    def _connect(self, params: dict[str, Any], accept: tuple[str, str] | None) -> dict[str, Any]:
        if not isinstance(params, dict):  # 中身を読む前に形を確かめる（null・文字などで落ちない）
            return _bad_request("params")
        # REQ-67：AI が開いたタブの接続（頼みの番号つき）。**接続の準備の前に**頼みを受け付ける（準備での失敗も、待っている頼みに答えるため）。
        # 待っている頼みに当たるときだけ、TCP の待ちを5秒にして、結果を AI の作業へ答える
        ai_request = self._ai_tabs.claim(params.get("ai_request"), params.get(PARAM_DEVICE_NAME))
        # REQ-96：AI の欄から頼まれた接続（頼みの印 app_request つき）。結果は、頼みの印で待っている作業へ答える（印は接続の設定には渡さない）
        app = self._ai.app
        app_request = app.claim(params.get("app_request"), params.get(PARAM_DEVICE_NAME)) if app is not None else None
        try:
            result = self._connect_with(params, accept, ai_request)
        except BaseException as exc:
            if ai_request is not None:  # 想定外の誤りでも、AI の作業を5分待たせない
                self._ai_tabs.failed(ai_request, reach_module.OTHER, f"接続の準備で想定外の誤りが起きました（{type(exc).__name__}）")
            if app is not None and app_request is not None:
                app.connect_failed(app_request, f"接続の準備で想定外の誤りが起きました（{type(exc).__name__}）")
            raise
        if app is not None and app_request is not None:
            app.connect_result(app_request, result)
        return result

    def _connect_with(self, params: dict[str, Any], accept: tuple[str, str] | None, ai_request: str | None) -> dict[str, Any]:
        if self._config_error:
            return self._ai_failed(ai_request, failure("config_error", f"設定ファイルを読み込めないため接続できません：{self._config_error}"))
        if ai_request is not None and PARAM_SERIAL_OVERRIDE in params:  # AI が開くタブの頼みには、ポートの差し替えを付けられない（REQ-82）
            return self._ai_failed(ai_request, failure("invalid_input", "AI の作業としては、ポートを変えて開けません"))
        try:
            request = self._parse(params)
        except FormError as exc:
            return self._ai_failed(ai_request, failure("invalid_input", str(exc)))
        tab = _tab_token(params)
        with self._lock:
            self._generation += 1
            generation = self._generation
            pending = self._take_pending(accept[0]) if accept is not None else None  # 合言葉は1回だけ使える
            if accept is not None and pending is None:
                self._pending.clear()  # 合言葉が合わない受け入れは、覚えている確認を全部捨てる（当てずっぽうを許さない。出し直せる）
        if ai_request is not None and not request.in_device_list:
            return self._ai_failed(ai_request, failure("invalid_input", "機器一覧の機器ではないため、AI の作業としては開けません"))
        try:
            if accept is not None:
                refusal = self._accept(request, pending, *accept)
                if refusal is not None:
                    return self._ai_failed(ai_request, refusal)
            return self._ai_failed(ai_request, self._open(request, generation, tab, ai_request))
        finally:
            self._asker.cancel_gen(generation)  # 質問の窓が残っていれば閉じる（成功でも失敗でも）

    def _ai_failed(self, ai_request: str | None, result: dict[str, Any]) -> dict[str, Any]:
        """AI が開いたタブの接続が失敗したとき、見分けの結果で AI の作業へ答える（開けたときは ``_open`` が答えている）。
        知らないホストキーは待ち（帯は今と同じに新しいタブへ出る）。届かない失敗は、一度もつながらなかった空のタブを閉じる印（``ai_close``）を返す。"""
        if ai_request is None or result.get("ok"):
            return result
        code = result.get("code")
        if code == "host_key_unknown":
            self._ai_tabs.waiting(ai_request)
            return {**result, "ai_request": ai_request}
        reason = result.get("reach") or {"host_key_changed": reach_module.HOST_KEY_CHANGED, "login_failed": reach_module.AUTH}.get(code, reach_module.OTHER)
        answered = self._ai_tabs.failed(ai_request, str(reason), str(result.get("message") or ""))  # 本当の失敗の文で答える
        return {**result, "ai_close": bool(answered and reason in reach_module.UNREACHABLE_REASONS)}

    def _parse(self, params: dict[str, Any]) -> ConnectionRequest:
        if is_device_request(params):
            if self._devices_file is None:
                raise FormError("機器一覧のパスが決まっていません")
            return request_from_device(params, self._devices_file, self._book, self._paths)
        request = parse_request(params)
        if not isinstance(request.target, SshTarget):
            return replace(request, marks=self._adhoc_marks(False))
        # その場で打つ SSH 接続（機器一覧に無い）：自動許可は全体の効く値。必ず承認は初期値（すべてオン）
        auto = self._adhoc_effective().host_key_auto_accept
        return replace(request, marks=self._adhoc_marks(auto), stage_auto_accept=(auto,))

    def _adhoc_effective(self) -> guard.Effective:
        """機器一覧を通さない接続に当てる、全体の今効いている値。読めなければ、記録が無いものとして初期値。"""
        try:
            return guard.load_effective(self._paths)
        except (ConfigError, DevicesFileError):
            return guard.compute(Config(), devices_model.DeviceList(), guard.read_saved(self._paths.audit_file))

    def _adhoc_marks(self, auto_accept: bool) -> tuple[str, ...]:
        return lowered_marks(stage_auto=self._adhoc_effective().approval_stage is ApprovalStage.AUTO,
                             auto_accept=auto_accept)

    def _accept(self, request: ConnectionRequest, pending: _Pending | None, passcode: str,
                fingerprint: str) -> dict[str, Any] | None:
        """合言葉と指紋が覚えているものと同じときだけ、ホスト鍵を記録する。受け入れられないときは失敗の返り値。"""
        if (pending is None or not isinstance(passcode, str) or not isinstance(fingerprint, str)
                or fingerprint != pending.fingerprint):
            return failure("accept_invalid", "確認の有効期限切れ、またはフィンガープリントの不一致です。再接続してフィンガープリントを確認してください")
        if request.target != pending.target:
            return failure("accept_invalid", "接続先が変わりました。再接続してフィンガープリントを確認してください")
        try:  # 人が「受け入れて接続」を押した（指紋と合言葉が合った）あと。書くのはホスト鍵の中核（監査ログに先に書く。REQ-34）
            hostkeys_ops.accept(self._known_hosts, pending.unknown(), self._audit, confirmed=human_confirmed(HOW_SCREEN))
        except hostkeys_ops.HostKeyOperationError as exc:
            return failure(exc.code, exc.message)
        except AuditError as exc:  # 監査ログに書けなかったので、ホスト鍵も記録していない（記録された鍵は必ず監査に残す）
            return failure("audit_error", f"{exc}。SSH ホストキーは登録していません")
        except KnownHostsError as exc:
            return failure("known_hosts_error", str(exc))
        return None

    # ------------------------------------------------------------ ホスト鍵の受け入れ直し（REQ-25）

    def replace_and_connect(self, params: dict[str, Any], passcode: str, typed_name: str) -> dict[str, Any]:
        """人が「受け入れ直す」で、古い鍵と新しい鍵の指紋を確かめ、機器の名前を打って押したとき。名前が合ったときだけ、記録を新しい鍵に
        差し替えて開き直す。名前は前後の空白と大文字・小文字を見ない。打ち間違えたら差し替えない（3回間違えたら確認を捨てる）。
        合言葉が違えば、覚えている確認をすべて捨てる。"""
        if self._config_error:
            return failure("config_error", f"設定ファイルを読み込めないため接続できません：{self._config_error}")
        if not isinstance(params, dict) or not isinstance(passcode, str) or not isinstance(typed_name, str):
            return _bad_request("params, passcode, typed_name")
        try:
            request = self._parse(params)
        except FormError as exc:
            return failure("invalid_input", str(exc))
        tab = _tab_token(params)
        with self._lock:
            pending = self._find_replace(passcode)
            if pending is None:
                self._replace_pending.clear()  # 合言葉が合わない：覚えている確認を全部捨てる（当てずっぽうを許さない。出し直せる）
                return failure("replace_invalid", "確認の有効期限切れ、または確認コードの不一致です。再接続してフィンガープリントを確認してください")
            if request.target != pending.target:
                self._replace_pending.pop(pending.passcode, None)
                return failure("replace_invalid", "接続先が変わりました。再接続してフィンガープリントを確認してください")
            if _name_key(typed_name) != _name_key(pending.type_name):
                pending.attempts += 1
                if pending.attempts >= MAX_NAME_ATTEMPTS:
                    self._replace_pending.pop(pending.passcode, None)
                    return failure("replace_name_mismatch", f"機器名が{MAX_NAME_ATTEMPTS}回一致しなかったため、確認を取り消しました。"
                                   "再接続して、やり直してください", discarded=True, remaining=0)
                return failure("replace_name_mismatch", "機器名が一致しません。SSH ホストキーは再登録していません",
                               discarded=False, remaining=MAX_NAME_ATTEMPTS - pending.attempts)
            self._replace_pending.pop(pending.passcode, None)
            self._generation += 1
            generation = self._generation
        try:
            try:  # 人が機器の名前を打って合ったあと。書くのはホスト鍵の中核（監査ログに先に書く。REQ-34）
                hostkeys_ops.replace(self._known_hosts, pending.changed(), self._audit, confirmed=human_confirmed(HOW_SCREEN))
            except hostkeys_ops.HostKeyOperationError as exc:
                return failure(exc.code, exc.message)
            except AuditError as exc:  # 監査ログに書けなかったので、差し替えていない（差し替えた鍵は必ず監査に残す）
                return failure("audit_error", f"{exc}。SSH ホストキーは再登録していません")
            except KnownHostsError as exc:
                return failure("known_hosts_error", str(exc))
            return self._open(request, generation, tab)
        finally:
            self._asker.cancel_gen(generation)

    def _find_replace(self, passcode: str) -> _PendingReplace | None:
        """合言葉に合う受け入れ直しの確認待ち（取り出さない。ロックの中で呼ぶ）。"""
        for key, item in self._replace_pending.items():
            if secrets.compare_digest(key.encode(), passcode.encode()):
                return item
        return None

    def _auto_accept_applies(self, request: ConnectionRequest, exc: ChangedHostKey, done: list[int]) -> bool:
        """その段で、違う鍵を自動で許可してよいか（その段の機器の効く値がオン・新しい鍵を取り直せている・その段をまだ差し替えていない）。"""
        index = exc.stage.index
        flags = request.stage_auto_accept
        return 0 < index <= len(flags) and flags[index - 1] and exc.host_key is not None and index not in done

    def _auto_accept(self, request: ConnectionRequest, exc: ChangedHostKey) -> dict[str, Any] | None:
        """違う鍵を自動で許可する：監査ログに書いてから記録を差し替える。できなければ失敗の返り値（差し替えない）。"""
        try:  # 人が前もって決めた設定（人の確かめは要らない）。書くのはホスト鍵の中核（監査ログに先に書く。REQ-34）
            hostkeys_ops.auto_accept_changed(self._known_hosts, exc, self._audit, in_device_list=request.in_device_list)
        except hostkeys_ops.HostKeyOperationError as ops_exc:
            return failure(ops_exc.code, ops_exc.message)
        except AuditError as audit_exc:
            return failure("audit_error", f"{audit_exc}。SSH ホストキーは自動で受け入れていません")
        except KnownHostsError as known_exc:
            return failure("known_hosts_error", str(known_exc))
        return None

    def _open(self, request: ConnectionRequest, generation: int, tab: str, ai_request: str | None = None) -> dict[str, Any]:
        password = request.password
        request = replace(request, password="")  # 以後は持たない
        prompts = self._asker.prompts_for(generation, tab)
        extra: dict[str, Any] = {}
        use = request.credentials
        if use is not None:
            for message in use.notices:  # 資格情報が見つからない：知らせてから、人に任せる
                self._notifier.event({"type": "notice", "gen": generation, "code": "credential_missing",
                                     "level": "warning", "message": message})
            if use.read is not None and any(stage.name for stage in use.stages):
                prompts = wrap_prompts(prompts, use.stages, use.read, lambda message: self._notifier.event(
                    {"type": "notice", "gen": generation, "code": "credential_unavailable", "level": "warning",
                     "message": message}))
            if use.login is not None:
                extra["login"] = use.login
        # REQ-31：接続した後の窓の大きさの変更を機器へ知らせるか。機器の列があればそれ（知らせない＝真）、空なら全体の設定（その場で打つ接続は全体の設定）
        notify_resize = (not request.no_resize_notice if request.no_resize_notice is not None
                         else self._comfort.resize_notice_after_connect)
        auto_done: list[int] = []  # この接続で、自動で許可して差し替えた段（各段1回まで）
        auto_labels: list[str] = []
        # REQ-67：AI が開いたタブの接続だけ、TCP の接続の待ちを段ごとに5秒にする（人が押す接続の待ちは今のまま。引数を渡さない）
        extra_open: dict[str, Any] = {"connect_timeout": AI_CONNECT_TIMEOUT_SECONDS} if ai_request is not None else {}
        try:
            while True:
                marks = (*request.marks, AUTO_ACCEPTED_MARK) if auto_labels else request.marks
                direct_serial = (not request.in_device_list) and isinstance(request.target, SerialTarget)
                live = _Live(generation, _kind_of(request.target), request.name, marks, auto_accepted=tuple(auto_labels),
                             in_device_list=request.in_device_list, label=request.label,
                             serial_port=request.target.device if direct_serial else "",
                             serial_baud=request.target.baudrate if direct_serial else 0,
                             resize_follows_global=request.no_resize_notice is None)
                try:
                    opened = self._opener(
                        request.target, log_settings=self._log_settings, known_hosts=self._known_hosts, password=password,
                        device_name=request.device_name, prompts=prompts,
                        encoding=request.encoding, enter=request.enter, backspace=request.backspace, size=request.size,
                        notify_resize=notify_resize,
                        attach=lambda session, live=live: self._attach(session, live), **extra, **extra_open)
                except UnknownHostKey as exc:
                    return self._unknown_key(request, exc)
                except ChangedHostKey as exc:
                    if not self._auto_accept_applies(request, exc, auto_done):
                        return self._changed_key(request, exc)
                    refusal = self._auto_accept(request, exc)
                    if refusal is not None:
                        return refusal
                    auto_done.append(exc.stage.index)
                    auto_labels.append(exc.stage.label())
                    self._notifier.event({
                        "type": "notice", "gen": generation, "code": "host_key_auto_accepted", "level": "warning",
                        "message": f"{exc.stage.label()}の SSH ホストキーが登録済みのものと異なりましたが、設定に従い自動で受け入れて更新しました"
                                   f"（旧：{exc.expected_fingerprint}／新：{exc.actual_fingerprint}）"})
                    continue  # 差し替えた記録で、もう一度つなぐ（踏み台の先で再び認証が要るときは、もう一度聞くことがある）
                except TerminalError as exc:
                    return self._tried(self._with_reach(self._serial_retry(self._failure_of(exc), exc, request, ai_request), exc, ai_request), request)
                except KnownHostsError as exc:
                    return failure("known_hosts_error", str(exc))
                except ValueError as exc:
                    return failure("invalid_input", f"接続の設定が正しくありません（{exc}）")
                except OSError as exc:
                    return self._tried(self._with_reach(failure("error", f"接続できませんでした（{type(exc).__name__}）"), exc, ai_request), request)
                break
        finally:
            del password
        with self._lock:
            live.opened = opened
            self._live[generation] = live
            gone = live.closed
            live.ai_opened = ai_request is not None  # 題に「AI が開いた」を付ける（答えが間に合わなかったら、下で外す）
        if gone:  # 登録の前に切れた（切断の知らせが先に来た）
            self._close_live(generation)
            if ai_request is not None:  # AI の作業にも答える（答えないと、上限まで待たせる）
                self._ai_tabs.failed(ai_request, reach_module.OTHER, "登録の前に接続が閉じられました")
        else:
            self._refresh_in_use()  # 端末ログの組ができた
            if ai_request is not None and not self._ai_tabs.opened(ai_request, generation):
                live.ai_opened = False  # AI の作業は、もう待っていない（人が使うふつうのタブとして残す）
        result: dict[str, Any] = {
            "ok": True, "kind": opened.info.kind, "label": request.label, "generation": generation,
            "title": live.title(), "approve_off": approve_off_text(request.must_approve_off),
            "marks": list(live.marks), "lowered": lowered_text(live.marks), "auto_accepted": list(auto_labels),
            "log_directory": str(self._log_settings.directory), "log_state": opened.log.state, **self._log_names(opened)}
        if isinstance(request.target, SerialTarget):  # REQ-82 件31：［ポートを変えて再接続…］が今のポートと速さを見せるための値
            result["serial"] = {"device": request.target.device, "port": getattr(getattr(opened, "session", None), "serial_port", None) or "",
                                "baudrate": request.target.baudrate}
        return result

    @staticmethod
    def _tried(result: dict[str, Any], request: ConnectionRequest) -> dict[str, Any]:
        """失敗の返り値に、実際に試した方式と接続先を付ける（画面の帯に出す。機器一覧から開く接続は、接続欄で選んでいる方式を使わないため）。"""
        return {**result, "tried_kind": _kind_of(request.target), "tried_label": request.label}

    @classmethod
    def _serial_retry(cls, result: dict[str, Any], exc: TerminalError, request: ConnectionRequest,
                      ai_request: str | None) -> dict[str, Any]:
        """シリアルが開けなかったとき（つながらない・ほかのアプリが使用中）、文の後ろにほかの候補のポートを添え、serial_retry を付ける
        （画面は帯に［ポートを変えて再接続…］を出す。REQ-82 件31）。人が押す接続だけ（AI が開くタブの失敗の文には足さない）。"""
        if ai_request is not None or not isinstance(request.target, SerialTarget):
            return result
        if not isinstance(exc, Unreachable) or exc.reason not in _SERIAL_RETRY_REASONS:
            return result
        message = f"{result['message']}。{cls._other_port_hint(request.target.device)}"
        return {**result, "message": message, "serial_retry": True}

    @staticmethod
    def _with_reach(result: dict[str, Any], exc: BaseException, ai_request: str | None) -> dict[str, Any]:
        """AI が開いたタブの接続の失敗に、見分けの結果（届かないか）を付ける。人が押す接続の返り値は変えない。"""
        if ai_request is None:
            return result
        return {**result, "reach": reach_module.classify_reach(exc).reason}

    def _attach(self, session: TerminalSession, live: _Live) -> None:
        """セッションを始める前に、画面の受け手と事件の受け口をつなぐ（最初の出力を取りこぼさない）。"""
        notifier = self._notifier
        generation = live.gen
        session.add_receiver(RECEIVER_SCREEN, lambda text: notifier.output(text, generation))
        session.add_event_handler(lambda event: self._on_event(event, live))
        session.add_sent_handler(lambda source, text, name=None: self._on_sent(live, source))

    @staticmethod
    def _on_sent(live: _Live, source: str) -> None:
        """機器へ書けた文字の出どころ。自動ログインの送信以外が1つでもあれば、「もう何か送った」とする（REQ-31）。"""
        if source != LOGIN:
            live.sent_any = True

    @staticmethod
    def _log_names(opened: OpenedTerminal) -> dict[str, Any]:
        raw, events = opened.raw_log_path, opened.events_log_path
        return {"raw_log": raw.name if raw is not None else None, "events_log": events.name if events is not None else None}

    # ------------------------------------------------------------ セッションの事件 → 画面の知らせ

    def _on_event(self, event: TerminalEvent, live: _Live) -> None:
        generation = live.gen
        if event.kind == KIND_AI_TURN:
            self._on_ai_turn(event, live)
            return
        if event.kind == KIND_AUTOLOGIN:
            live.login_problem = True  # 自動ログインの知らせは失敗・取りやめだけ（文に秘密は入らない）
        if event.kind == KIND_CLOSED:
            live.close_tab = self._should_close_tab(event, live)  # AI の番の印は、次の `_on_closed` が外す前に見る
            self._on_closed(live)
        screen = self._screen_event(event, live)
        if screen is not None:
            self._notifier.event(screen)
        if event.kind == KIND_TERMINAL_LOG and event.reason in LOG_STATE_REASONS and live.opened is not None:
            self._notifier.event({"type": "log_state", "gen": generation, "message": event.message,
                                  **self._log_view(live.opened)})
        if event.kind == KIND_CLOSED:
            self._forget(generation)

    def _should_close_tab(self, event: TerminalEvent, live: _Live) -> bool:
        """機器の側から切られたとき、画面がタブを閉じてよいか（REQ-31）。人が閉じたとき（reason が user）は、`disconnect` の答えの印で決める。
        閉じないのは：設定がオフ・AI の番の途中・自動ログインがまだ終わっていない（失敗を含む）・この接続でまだ何も送っていない
        （つないだ直後に機器が断った。理由を読めるように残す）。"""
        if event.reason != CLOSED_DISCONNECTED or not self._comfort.close_tab_on_disconnect:
            return False
        if live.ai_turn or not live.sent_any:
            return False
        watch = live.opened.login_watch if live.opened is not None else None
        if watch is not None and watch.auto_enabled and (not watch.auto_finished or live.login_problem):
            return False
        return True

    def _on_ai_turn(self, event: TerminalEvent, live: _Live) -> None:
        """AI の番の始まりで題に ` [AI 操作中]` を付け、終わり・手動への切り替えで外す（変わったときだけ知らせる）。"""
        now = event.reason == "begin"
        if event.reason not in ("begin", "end", "manual") or live.ai_turn == now:
            return
        live.ai_turn = now
        self._notifier.event(self._title_event(live))

    def _on_closed(self, live: _Live) -> None:
        with self._lock:
            live.closed = True
        if live.ai_turn:  # AI の番の途中で切れたとき：切断の知らせの前に、外した題を送る
            live.ai_turn = False
            self._notifier.event(self._title_event(live))

    @staticmethod
    def _title_event(live: _Live) -> dict[str, Any]:
        return {"type": "title", "gen": live.gen, "title": live.title(), "ai_turn": live.ai_turn}

    def _screen_event(self, event: TerminalEvent, live: _Live) -> dict[str, Any] | None:
        kind, reason, message = event.kind, event.reason, event.message
        generation = live.gen
        if kind == KIND_CLOSED:
            return {"type": "closed", "gen": generation, "reason": reason, "message": message, "close_tab": live.close_tab}
        if kind == KIND_TERMINAL_LOG:
            if reason == LOG_WRITE_FAILED:
                return {"type": "notice", "gen": generation, "code": "log_write_failed", "level": "error",
                        "message": message}
            if reason == LOG_LOW_SPACE:
                return {"type": "notice", "gen": generation, "code": "log_low_space", "level": "warning",
                        "message": message}
            if reason == LOG_RECOVERED:
                names = self._log_names(live.opened) if live.opened is not None else {}
                return {"type": "log_recovered", "gen": generation, "message": message, **names}
            return None
        if kind == KIND_INPUT_DROPPED:
            return {"type": "notice", "gen": generation, "code": "input_dropped", "level": "warning",
                    "message": self._dropped_message(message, reason, generation)}
        if kind == KIND_AUTOLOGIN:  # 自動ログインの知らせ（文に秘密は入っていない）
            return {"type": "notice", "gen": generation, "code": f"autologin_{reason}", "level": "warning",
                    "message": message}
        if kind == KIND_PRIVILEGED:  # 特権のパスワードを送るかの確認（番号つき）
            if reason == PRIVILEGED_ASK:
                return {"type": "privileged", "gen": generation, "id": event.ref, "message": message}
            if reason == PRIVILEGED_CLOSE:
                return {"type": "privileged_close", "gen": generation, "id": event.ref, "reason": message}
            return None
        if kind == KIND_REGISTERED:  # 登録コマンドを送る流れの始まり・終わり・止まり（帯を出す・消す）
            return {"type": "registered", "gen": generation, "reason": reason, "message": message,
                    "running": reason == REASON_START,
                    "level": "info" if reason in (REASON_START, "done") else "warning"}
        if kind == KIND_RECEIVER_FAILED:
            return {"type": "notice", "gen": generation, "code": "receiver_failed", "level": "error",
                    "message": message}
        return None  # 水位の止め・再開、送信の止めなどは帯に出さない

    def _dropped_message(self, message: str, reason: str, generation: int) -> str:
        """入力を捨てた知らせの文（REQ-83）。AI の番で捨てたときは、自分で打つ方法と、人の答えを待つ場所を足す。"""
        if reason != "ai_turn":
            return message
        text = f"{message}。自分で打つときは［手動で操作］を押してください"
        pane = self._ai.pane(generation)
        where = _WAITING_PLACE.get(pane.attention, "") if pane is not None else ""
        return f"{text}。{where}" if where else text

    def _forget(self, generation: int) -> None:
        """切れた接続を持たない（相手が切ったとき）。端末ログも閉じる。"""
        self._close_live(generation)

    # ------------------------------------------------------------ 失敗 → 返り値

    def _unknown_key(self, request: ConnectionRequest, exc: UnknownHostKey) -> dict[str, Any]:
        passcode = secrets.token_urlsafe(16)
        with self._lock:
            self._pending[passcode] = _Pending(passcode, exc.stage, exc.host_key, exc.device_name, request.target)
            while len(self._pending) > MAX_PENDING:
                self._pending.popitem(last=False)  # 古いものから捨てる（もう一度接続すれば出し直せる）
        host, port = _split_target(exc.target)
        stage = exc.stage
        return failure(
            "host_key_unknown", "初めて接続するホストです。SSH ホストキーのフィンガープリントを確認してから受け入れてください",
            host=host, port=port, target=exc.target, key_type=exc.host_key.key_type,
            fingerprint=exc.host_key.fingerprint, stage=_stage_view(stage), passcode=passcode)

    def _changed_key(self, request: ConnectionRequest, exc: ChangedHostKey) -> dict[str, Any]:
        """違う鍵の失敗。新しい鍵を取り直せているときは、受け入れ直しの確認（合言葉・古い指紋・新しい指紋・打つ名前・どの段か）を付ける。"""
        result = self._failure_of(exc)
        info = exc.host_key
        if info is None:  # 取り直せなかった：受け入れ直しは出さない
            return {**result, "replace_available": False,
                    "message": result["message"] + "。現在のホストキーを取得できなかったため、再接続してください"}
        passcode = secrets.token_urlsafe(16)
        type_name = exc.device_name or exc.stage.target  # 機器一覧の機器なら機器名、その場の接続ならホスト:ポート
        with self._lock:
            self._replace_pending[passcode] = _PendingReplace(
                passcode, exc.stage, exc.expected_fingerprint or "", exc.expected_key_type, info, exc.device_name,
                exc.known_hosts, request.target, type_name)
            while len(self._replace_pending) > MAX_PENDING:
                self._replace_pending.popitem(last=False)  # 古いものから捨てる（もう一度接続すれば出し直せる）
        return {**result, "replace_available": True, "replace_passcode": passcode,
                "old_fingerprint": exc.expected_fingerprint, "new_fingerprint": info.fingerprint,
                "old_key_type": exc.expected_key_type or "", "new_key_type": info.key_type, "type_name": type_name}

    @staticmethod
    def _failure_of(exc: TerminalError) -> dict[str, Any]:
        if isinstance(exc, ChangedHostKey):
            host, port = _split_target(exc.stage.target)
            return failure(
                "host_key_changed",
                "SSH ホストキーが登録済みのものと異なるため、接続を中止しました。機器の交換、またはなりすましの可能性があります",
                host=host, port=port, target=exc.stage.target, expected_fingerprint=exc.expected_fingerprint,
                actual_fingerprint=exc.actual_fingerprint, stage=_stage_view(exc.stage),
                known_hosts=str(exc.known_hosts))
        if isinstance(exc, HostKeyMismatch):
            return failure("host_key_mismatch", exc.message or "SSH ホストキーを確認できませんでした")
        if isinstance(exc, LoginFailed):
            return failure("login_failed", exc.message or "認証に失敗しました", kind=exc.kind)
        if isinstance(exc, Unreachable):
            if exc.reason == "com_port_busy":
                return failure("com_port_busy", exc.message or "シリアルポートは別のアプリケーションが使用中です")
            return failure("unreachable", exc.message or "接続できません", reason=exc.reason)
        return failure("error", str(exc) or "接続できません")
