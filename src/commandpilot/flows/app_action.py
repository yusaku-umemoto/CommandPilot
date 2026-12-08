"""AI の欄から頼む「アプリの操作」の、見分けと解決（REQ-96。ADR-0046 決定1・2・4・5）。画面を知らない流れの層。

画面の側（``gui/app_actions.py``・``gui/ai_pane.py``）が、タブの事実と機器一覧を渡して呼ぶ。ここは次を持つ。

1. **操作らしい言葉の確かめ**（``looks_like_app_request``。接続中のタブだけで使う）：文字の形をそろえ（NFKC）・小文字にして、接続・つなぐ・再接続・もう1つ・タブ・絞り込みなどの言葉が
   あるときだけ、新しい部品（``app_action``）を1回呼ぶ。言葉が無ければ、LLM を呼ばず、今までどおり調査へ進む（ADR-0046 決定5「AI が見分ける」への例外。決定者 2026-12-05）。
   「ログ」「記録」は、切り替・一時停止・再開・表示・フォルダなどと一緒のときだけ数える（「ログを調べて」は調査のまま）
2. **AI に渡す一覧を作る**（``build_lists``）：使うプロファイルを許可しているフォルダの機器だけ（``allowed``）。タブも、その機器のタブだけ。並べ方はフォルダのパス順・名前順。
   上限（``MAX_DEVICES``＝200台）を超えたら、依頼の言葉が名前・フォルダ・ホスト・機種に含まれる機器を先に残し、省いた台数を AI に伝える。
   許可していないフォルダの機器は、番号も名前も送らない。依頼の文に機器名・フォルダ名がそのまま入っているときだけ、手元で照らして候補に足す（``local_candidates``）
3. **部品を1回呼ぶ**（``decide``）：関所（``Gateway.ask``）を通す（伏せ字・上限・作業記録）。失敗したら理由を返す（接続中のタブでは、呼ぶ側が今までどおりの調査にする）
4. **解決**（``resolve``）：AI の答えの番号を、タブの通し番号・機器の名前とフォルダに直す。一覧に無い番号・6つ以上は、何もせずに断る。行う直前に ``recheck`` で、
   タブが今もあって機器名が同じか・機器が今も同じ名前・同じフォルダにあるかを確かめ直す
5. **接続の決め方**（``connect_plan``）：1台を頼まれて候補も1台→すぐつなぐ／1台を頼まれて候補が複数→チェックの一覧（初めはどれも選ばない）／複数を頼まれた→チェックの一覧
   （初めは全部選ぶ）／候補が0台→つながず、近い名前を出す

6. **機器一覧の編集（REQ-98）**：手元の言葉の確かめ（``looks_like_list_edit_request``）に、機器一覧・フォルダの編集の言葉と、変更を戻す言葉を足した。フォルダの一覧（``PromptLists.folders``。許可しているフォルダだけ）を
   AI に渡し、機器・フォルダの番号を直す（``resolve``）。許可していないフォルダは、依頼の文の言葉で手元で探す（``local_folder_candidates``・``folder_matches``）。
   1つの依頼に入れられる機器一覧の変更（区分 C）は1つまで。表の見せ方・値の確かめ・行う処理は ``flows/device_edit.py`` と ``gui/app_edit.py``

7. **登録コマンド・表示・接続とログの既定値・画面を開く・使い方の質問（REQ-99）**：手元の言葉の確かめ（``looks_like_settings_request``・``looks_like_screen_request``・``looks_like_usage_request``）を
   ``looks_like_app_request`` に足した。使い方の質問は、問いの言葉とアプリの言葉が**両方**あるときだけ（「このエラーって何？」「nginx の設定を確認して」は調査のまま。機器のログを指す言い方は除く）。
   **貼り付けた一覧かの見分けには、REQ-98 までの言葉だけを使う**（``_legacy_app_request``。show の出力・設定の貼り付けは今までどおり調査へ）。例外は「登録コマンド」の言葉
   （複数行の登録コマンドの頼みが一覧のような行を含むとき：AI には送らず、設定の［登録コマンド］で作るよう答える）。``resolve`` は、同じ設定の操作を1回の依頼に2つ入れたものを断る
   （別の設定どうしは順に表を出す）。表の見せ方・値の確かめ・保存は ``flows/app_settings.py`` と ``gui/app_settings.py``。画面を開く案内の文は ``parts/app_ops.SCREENS``（コードが持つ）、
   使い方の答えは ``flows/usage_guide.py`` と ``gui/app_usage.py``

操作を作る元は、利用者が打った文だけ（機器の出力・添付・検索の結果・前の調査の答えは、この部品に渡さない。呼ぶ側が決まりとして守る）。
作業記録（``Journal``）は依頼1つに1つ。必ず終わり（``task_finished``）まで書く。種類は ``app_action_*``（調査の作業の ``request_received`` は書かない。会話・再起動後の読み直しの対象にならない）。
"""

from __future__ import annotations

import difflib
import re
import unicodedata
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any, Final

from commandpilot.flows.hop_devices import host_text, platform_text
from commandpilot.llm.gateway import Gateway, GatewayRequest, GatewayResult, Preview
from commandpilot.llm.gateway.permission import PermissionSource
from commandpilot.llm.gateway.reason_texts import reason_sentence
from commandpilot.parts import app_ops
from commandpilot.parts.app_ops import MAX_ACTIONS, MAX_DEVICES, AppAction
from commandpilot.parts.loader import LoadedPart, load_part_by_name, run_part
from commandpilot.parts.runtime import PartDone, PartHalted
from commandpilot.parts.spec import PartError, PartPlaces
from commandpilot.safety.masking import mask_text
from commandpilot.settings.devices.model import Device, folder_text
from commandpilot.tasks.record import TaskRecord, TaskRecordError

PART_NAME: Final = "app_action"
MAX_LOCAL_CANDIDATES: Final = 20  # 手元で照らして足す候補の上限（許可していないフォルダの機器。多すぎる照合は、人が選ぶ一覧を埋めるだけになるため）
MAX_NEAREST: Final = 3  # 候補が無いとき、近い名前として出す数
NEAREST_CUTOFF: Final = 0.5  # difflib の近さの下限

# 部品の出力の種類（part.py の KIND_* と同じ文字。部品は part.toml の場所から読み込む決まりなので、ここでは import しない）
KIND_ACTIONS: Final = "actions"
KIND_ASK: Final = "ask"
KIND_INVESTIGATE: Final = "investigate"

# 結果の種類
STATUS_ACTIONS: Final = "actions"
STATUS_ASK: Final = "ask"
STATUS_INVESTIGATE: Final = "investigate"
STATUS_CANNOT: Final = "cannot"
STATUS_FAILED: Final = "failed"  # 部品が使えなかった（送らなかった・上限・失敗・番号が一覧に無い）。接続中のタブでは、呼ぶ側が調査として扱う

# 操作らしい言葉（NFKC・小文字にしたあとの文に含まれるか）
HINT_WORDS: Final = ("接続", "つな", "繋", "再接続", "つなぎ直", "もう1つ", "開いて", "開く", "タブ", "絞り", "絞込", "絞って", "絞る")  # 「絞って」「絞る」は Claude が足した言い方
LOG_WORDS: Final = ("ログ", "記録")
# 「ログ」「記録」と一緒のときだけ数える言葉
LOG_WITH: Final = ("切り替", "切替", "一時停止", "止め", "再開", "表示", "見せ", "フォルダ")

# 機器の一括登録（REQ-97）。登録の言葉・戻すの言葉・フォルダの言葉（どれも NFKC・小文字にしたあとの文に含まれるか）
REGISTER_WORDS: Final = ("一括登録", "機器一覧に", "機器一覧へ", "登録して", "登録したい", "登録する", "登録お願い", "取り込んで", "取り込みたい", "取り込む")
UNDO_WORDS: Final = ("登録を戻", "登録を取り消", "登録を元に")
FOLDER_WORDS: Final = ("フォルダ", "分けて", "ごとに")
# 機器一覧の編集（REQ-98。Claude の判断：決定者に未確認）。どれも NFKC・小文字にしたあとの文に含まれるか。
# 「いつも当てる言葉」は、それだけで機器一覧・フォルダの変更らしい言葉。「動きの言葉」は、文に「機器」もあるときだけ当てる
# （「ユーザー ops を削除して」「VLAN 10 を消して」「インターフェースの名前を変えて」「ファイルを移して」は当たらず、調査のまま）
LIST_EDIT_WORDS: Final = ("機器一覧の", "機器一覧から", "フォルダを", "フォルダの名前", "フォルダ名", "フォルダに移", "フォルダへ移", "複製", "ホストを")
LIST_EDIT_ACTION_WORDS: Final = ("名前を変え", "名前を変更", "リネーム", "移して", "移動", "消して", "削除", "作って", "作成")
LIST_EDIT_DEVICE_WORD: Final = "機器"
CHANGE_UNDO_WORDS: Final = ("変更を戻", "変更を取り消", "変更を元に", "操作を戻", "削除を戻", "削除を取り消", "移動を戻")
# REQ-99（Claude の判断：決定者に未確認）。登録コマンド・表示・接続とログの既定値・画面を開く・使い方の質問の、手元の言葉（NFKC・小文字にしたあとの文に含まれるか）。
# 設定の言葉・画面の言葉は、CommandPilot に特有の言い方だけ（「既定」「デフォルト」「切断」「アップデート」「プロファイル」「書き出」「文字コード」「{{」「テーマ」の単独は、機器の調査にも出るので当てない。
# レビューの指摘：ふだんの調査の依頼が、見分けの部品（LLM）を呼ぶようにならないこと）。使い方の言葉は、「問いの言葉」と「アプリの言葉」が両方あるときだけ当てる
# （「このエラーって何？」「nginx の設定を確認して」「ログに何が出てる？」には当たらず、調査のまま）。偽にしたい文は tests/flows/test_app_action_req99.py が持つ
SETTINGS_WORDS: Final = ("登録コマンド", "{{device}}", "{{host}}", "文字の大きさ", "文字サイズ", "フォントサイズ", "フォントを", "フォントの", "フォント名", "配色", "ダークモード", "ライトモード",
                         "テーマを変", "テーマを切", "バックスペースを", "既定の文字コード", "デフォルトの文字コード", "文字コードの既定", "接続の既定", "接続のデフォルト", "接続の初期値",
                         "enter の改行", "enterの改行", "端末ログの", "ログの名前", "ログ名", "ログファイル名", "ログのファイル名", "ファイル名の形式", "ログの保存先", "ログの保存場所", "ログの置き場所")
SETTINGS_PATTERNS: Final = (
    re.compile(r"文字を\s*\d+(?:\s*(?:pt|px|ポイント))?\s*に"),  # 「文字を 16 にして」の形
    re.compile(r"改行(?:コード)?を\s*(?:crlf|lf|cr)\b"),  # 「改行を CRLF にして」
    re.compile(r"文字コードを\s*(?:utf-?8|shift[_-]?jis|sjis|euc-?jp)"),  # 「文字コードを shift_jis に」
)
SCREEN_WORDS: Final = ("api キー", "apiキー", "api key", "承認モード", "承認必須", "常に許可の", "常に許可を", "llm プロファイル", "llmプロファイル", "既定のプロファイル",
                       "ホストキーを", "ホストキーの", "ホスト鍵を", "ホスト鍵の", "設定を書き出", "設定の書き出", "設定を取り込", "設定の取り込", "設定をエクスポート", "設定をインポート",
                       "保存モード", "アプリの更新", "アプリのアップデート", "アプリを更新", "アプリをアップデート", "古い ssh", "古いssh", "レガシー ssh", "legacy ssh", "フォルダの設定",
                       "claude を使え", "llm を使え", "ai を使え", "パスワードを変えたい", "パスワードを入れたい", "認証情報", "機器のパスワード")
SCREEN_PATTERNS: Final = (
    re.compile(r"接続を切断|接続を切(?:って|りたい)|切断したい|切断してください"),
    re.compile(r"^切断して[。.!！]?$"),  # 「切断して」だけの短い頼み。「BGP が切断された原因を調べて」のような調査には当てない
)
USAGE_QUESTION_WORDS: Final = ("使い方", "どこに", "どこへ", "って何", "とは", "どうやって", "どうすれば", "どうしたら", "方法", "?")
USAGE_APP_WORDS: Final = ("commandpilot", "コマンドパイロット", "このアプリ", "ai の欄", "ai の入力欄", "登録コマンド", "機器一覧", "端末ログ", "承認モード", "承認の画面", "承認の設定",
                          "設定の画面", "設定画面", "設定のタブ", "ログの保存先", "ログの保存場所")
USAGE_APP_PATTERNS: Final = (
    re.compile(r"ログ[はがをも]?どこ(?:に|へ)?(?:保存|記録|残)"),  # 「ログはどこに保存される？」（「ログはどこに出力される？」には当てない）
    re.compile(r"タブ.{0,10}(?:閉じ|開き|開け|切り替え)"),  # 「タブはどうやって閉じる？」
)
USAGE_DEVICE_LOG_PHRASES: Final = ("このログ", "そのログ", "あのログ", "機器のログ", "サーバーのログ", "エラーログ")
COMMAND_WORD: Final = "登録コマンド"
TEXT_COMMAND_LIST_NOT_SENT: Final = "一覧のような行を含むため、AI には送っていません。設定の［登録コマンド］で作ってください"
TEXT_SAME_SETTING: Final = "同じ設定の操作は、1回の依頼に1つずつにしてください。何も行っていません"
MAX_FOLDERS_LISTED: Final = app_ops.MAX_FOLDERS  # AI に渡すフォルダの一覧の数の上限
MAX_LOCAL_FOLDERS: Final = 20  # 手元で照らして足すフォルダの候補の上限
MIN_PASTED_LINES: Final = 3  # 貼り付けた一覧と見る、空でない行の数の下限
MIN_LIST_LINES: Final = 2  # 一覧らしい入力と見る、区切り（かアドレス）を持つ行の数の下限（接続中のタブ）
MIN_UNCONNECTED_LINES: Final = 2  # 接続していないタブで、一覧らしい入力と見る、空でない行の数の下限（REQ-101。1行だけの入力は見分けの部品へ行く）
MIN_UNCONNECTED_HITS: Final = 1  # 同じく、区切り（かアドレス・ドメイン）を持つ行の数の下限（REQ-101）

_ASCII_WORD = re.compile(r"[0-9a-z_]")
_TOKEN = re.compile(r"[0-9a-z._\-]{2,}|[ァ-ヶー]{2,}|[一-龠々]{2,}")


def normalize(text: str) -> str:
    """文字の形をそろえる（NFKC・小文字）。全角と半角・大文字と小文字の違いで見落とさないため。"""
    return unicodedata.normalize("NFKC", text).casefold()


def looks_like_register_request(text: str) -> bool:
    """利用者の文に、登録（一括登録・登録して・取り込んで など）か登録を戻す言葉があるか。「登録状況を見て」「登録を確認して」はどれにも当たらない。"""
    folded = normalize(text)
    return any(word in folded for word in (*REGISTER_WORDS, *UNDO_WORDS))


_DELIMITED_LINE = re.compile(r"[\t,;|]| {2,}|　{2,}")
_ADDRESS_LINE = re.compile(
    r"\d{1,3}(?:\.\d{1,3}){3}"  # IPv4
    r"|(?<![0-9A-Za-z])[0-9A-Fa-f]{0,4}(?::[0-9A-Fa-f]{0,4}){2,7}(?![0-9A-Za-z:])"  # IPv6
    r"|(?<![0-9A-Za-z._-])[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?)+\.[A-Za-z]{2,}(?![0-9A-Za-z-])"  # ドメイン
)


def _list_like(text: str, addresses: bool, *, min_lines: int = MIN_PASTED_LINES, min_hits: int = MIN_LIST_LINES) -> bool:
    """一覧らしいか（手元の確かめ。LLM を呼ばない）：空でない行が ``min_lines`` 行以上あり、そのうち ``min_hits`` 行以上が、区切り（タブ・``,``・``;``・``|``・2つ以上続く空白）を持つか、
    ``addresses`` が真のときだけ、アドレス（IPv4・IPv6）かドメインを含む（Claude の判断：区切りの数え方と、アドレス・ドメインの形）。
    既定は3行・2行（接続中のタブ）。接続していないタブは2行・1行（REQ-101：一覧を確認の前に見分けの部品へ送らないため、広く見る）。"""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if len(lines) < min_lines:
        return False
    hits = sum(1 for line in lines if _DELIMITED_LINE.search(line) or (addresses and _ADDRESS_LINE.search(line)))
    return hits >= min_hits


def looks_like_pasted_list(text: str, *, connected: bool) -> bool:
    """貼り付けた一覧か（見分けの部品を呼ばず、すぐ一括登録の流れに入る）。次のどれかなら真。
    - 登録の言葉があり、空でない行が3行以上ある（今までの決まり）
    - 接続していないタブ（調査は無く、見分けの部品か一括登録だけ）：登録の言葉が無くても、広く見分けた一覧らしい入力（空でない行が2行以上あり、区切りの行か、アドレス・ドメインを含む行が1行以上。REQ-101）。
      確認の前に、一覧を見分けの部品（LLM）へ送らないため。1行だけの入力は偽（見分けの部品へ。そこでは今の伏せ字がかかる）
    - 接続中のタブ：操作らしい言葉（``looks_like_app_request``）があるとき**だけ**、区切りの行が2行以上のもの（アドレスだけの行は数えない）。
      操作らしい言葉が無ければ偽（調査へ進む。show の出力・ログ・設定の貼り付けは今までどおり。決定者 2026-12-06）"""
    if any(word in normalize(text) for word in REGISTER_WORDS) and sum(1 for line in text.splitlines() if line.strip()) >= MIN_PASTED_LINES:
        return True
    if not connected:
        return _list_like(text, addresses=True, min_lines=MIN_UNCONNECTED_LINES, min_hits=MIN_UNCONNECTED_HITS)
    # REQ-99：設定・画面・使い方の言葉は、一覧かの見分けには使わない（show の出力・ログ・設定の貼り付けは今までどおり調査へ）。例外は「登録コマンド」の言葉
    # （複数行の登録コマンドの頼みが、一覧のような行を含むとき。一括登録の確認の流れには入れず、呼ぶ側が「AI には送っていません」と答える）
    return (_legacy_app_request(text) or mentions_registered_command(text)) and _list_like(text, addresses=False)


def _legacy_app_request(text: str) -> bool:
    """REQ-96〜98 までの操作らしい言葉（接続・タブ・絞り込み・ログの操作・登録・機器一覧の編集）。一覧らしい貼り付けの見分けは、今までどおりこれだけを使う。"""
    folded = normalize(text)
    if any(word in folded for word in HINT_WORDS) or looks_like_register_request(text) or looks_like_list_edit_request(text):
        return True
    return any(word in folded for word in LOG_WORDS) and any(word in folded for word in LOG_WITH)


def looks_like_app_request(text: str) -> bool:
    """利用者の文に、操作らしい言葉があるか（接続中のタブで、新しい部品を呼ぶかの手元の確かめ）。偽なら LLM を呼ばず、今までどおり調査へ進む。"""
    folded = normalize(text)
    if any(word in folded for word in HINT_WORDS) or looks_like_register_request(text) or looks_like_list_edit_request(text):
        return True
    if looks_like_settings_request(text) or looks_like_screen_request(text) or looks_like_usage_request(text):  # REQ-99
        return True
    return any(word in folded for word in LOG_WORDS) and any(word in folded for word in LOG_WITH)


def looks_like_settings_request(text: str) -> bool:
    """CommandPilot の設定（登録コマンド・表示・接続とログの既定値）の言葉があるか（REQ-99。接続中のタブで、見分けの部品を呼ぶかの手元の確かめ）。"""
    folded = normalize(text)
    return any(word in folded for word in SETTINGS_WORDS) or any(pattern.search(folded) for pattern in SETTINGS_PATTERNS)


def looks_like_screen_request(text: str) -> bool:
    """画面を開いて案内する頼み（API キー・承認・ホストキー・書き出し・更新・切断・古い SSH の方式など）の言葉があるか（REQ-99）。CommandPilot に特有の言い方だけ
    （「切断」「アップデート」「プロファイル」「書き出」の単独は当てない。接続中のタブで、短い「切断して」以外の切断の頼みは、今までどおり調査に進む）。"""
    folded = normalize(text).strip()
    return any(word in folded for word in SCREEN_WORDS) or any(pattern.search(folded) for pattern in SCREEN_PATTERNS)


def looks_like_usage_request(text: str) -> bool:
    """CommandPilot の使い方を聞く文らしいか（REQ-99）：問いの言葉と、アプリの言葉が**両方**あるときだけ。「このエラーって何？」「nginx の設定を確認して」は偽。"""
    folded = normalize(text)
    for phrase in USAGE_DEVICE_LOG_PHRASES:  # 「このログのエラーって何？」の「ログ」は、機器のログを指す（調査）。アプリの言葉に数えない
        folded = folded.replace(phrase, " ")
    if not any(word in folded for word in USAGE_QUESTION_WORDS):
        return False
    return any(word in folded for word in USAGE_APP_WORDS) or any(pattern.search(folded) for pattern in USAGE_APP_PATTERNS)


def mentions_registered_command(text: str) -> bool:
    """文に「登録コマンド」があるか（REQ-99。複数行の登録コマンドの頼みが、機器の一覧の貼り付けと重なったときの見分け）。"""
    return COMMAND_WORD in normalize(text)


def looks_like_list_edit_request(text: str) -> bool:
    """機器一覧の編集（REQ-98：機器の編集・複製・移動・削除、フォルダの操作）か、その変更を戻す言葉があるか（接続中のタブで、見分けの部品を呼ぶかの手元の確かめ）。
    いつも当てる言葉（機器一覧の・フォルダを・複製・ホストを など）か、文に「機器」があるときの動きの言葉（名前を変え・移して・消して など）か、戻す言葉（変更を戻 など）。
    ふだんの調査の依頼（「ユーザー ops を削除して」「VLAN 10 を消して」「インターフェースの名前を変えて」）には当たらない。"""
    folded = normalize(text)
    if any(word in folded for word in (*LIST_EDIT_WORDS, *CHANGE_UNDO_WORDS)):
        return True
    return LIST_EDIT_DEVICE_WORD in folded and any(word in folded for word in LIST_EDIT_ACTION_WORDS)


# ---------------------------------------------------------------- 一覧


@dataclass(frozen=True)
class TabInfo:
    """画面のタブ1つの事実（接続の通し番号 ``gen``・機器一覧の機器名（空はその場で打った接続・接続前）・ログの状態（recording・paused・failed。接続前は空）・接続しているか）。"""

    gen: int
    device: str
    log_state: str = ""
    connected: bool = False


@dataclass(frozen=True)
class PromptLists:
    """AI に渡した一覧（番号は1から。AI の答えの番号をここから引く）。"""

    tabs: tuple[TabInfo, ...] = ()
    devices: tuple[Device, ...] = ()
    omitted: int = 0  # 上限で省いた台数
    current_number: int | None = None  # 今のタブの、tabs の中の番号（一覧に無ければ None）
    folders: tuple[tuple[str, ...], ...] = ()  # REQ-98：AI に渡したフォルダの一覧（番号は1から。使うプロファイルを許可しているフォルダのパス。パスの順）
    folders_omitted: int = 0  # 上限で省いたフォルダの数


def _tokens(text: str) -> tuple[str, ...]:
    return tuple(dict.fromkeys(_TOKEN.findall(normalize(text))))


def _haystack(device: Device) -> str:
    return normalize(" ".join((device.name, folder_text(device.folder), host_text(device), platform_text(device.platform))))


def _order_key(device: Device) -> tuple[str, str, str]:
    return (folder_text(device.folder).casefold(), device.name.casefold(), device.name)


def _folder_key(path: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(part.casefold() for part in path)


def _folder_list(request: str, folders: Iterable[tuple[str, ...]], folder_allowed: Callable[[tuple[str, ...]], bool] | None,
                 max_folders: int) -> tuple[tuple[tuple[str, ...], ...], int]:
    """AI に渡すフォルダの一覧（REQ-98）：使うプロファイルを許可しているフォルダだけを、パスの順に。上限を超えたら、依頼の言葉に当たるフォルダを先に残す。
    （省いた数）も返す。``folder_allowed`` が無ければ空。"""
    if folder_allowed is None:
        return (), 0
    eligible = sorted((path for path in folders if folder_allowed(path)), key=_folder_key)
    if len(eligible) <= max_folders:
        return tuple(eligible), 0
    words = _tokens(request)
    hit = [path for path in eligible if any(word in normalize(folder_text(path)) for word in words)]
    rest = [path for path in eligible if path not in hit]
    kept = sorted([*hit, *rest][:max_folders], key=_folder_key)
    return tuple(kept), len(eligible) - len(kept)


def build_lists(request: str, devices: Iterable[Device], tabs: Iterable[TabInfo], current_gen: int | None, allowed: Callable[[Device], bool],
                *, max_devices: int = MAX_DEVICES, folders: Iterable[tuple[str, ...]] = (),
                folder_allowed: Callable[[tuple[str, ...]], bool] | None = None, max_folders: int = MAX_FOLDERS_LISTED) -> PromptLists:
    """AI に渡す機器・タブの一覧。``allowed(機器)`` は、その機器のフォルダが、使うプロファイルを許可しているか。許可していない機器・そのタブは入れない。
    並べ方はフォルダのパス順・名前順。上限を超えたら、依頼の言葉に当たる機器を先に残す（残った機器は、並べ直す）。
    REQ-98：``folders``（機器一覧のフォルダのパス全部）と ``folder_allowed(パス)`` を渡すと、許可しているフォルダだけをフォルダの一覧にする（渡さなければ空。今までの呼び方は変わらない）。"""
    eligible = sorted((device for device in devices if allowed(device)), key=_order_key)
    omitted = 0
    if len(eligible) > max_devices:
        words = _tokens(request)
        hit = [device for device in eligible if any(word in _haystack(device) for word in words)]
        rest = [device for device in eligible if device not in hit]
        kept = sorted([*hit, *rest][:max_devices], key=_order_key)
        omitted = len(eligible) - len(kept)
        eligible = kept
    names = {device.name for device in eligible}
    listed = tuple(sorted((tab for tab in tabs if tab.connected and tab.device in names), key=lambda tab: tab.gen))
    number = next((index for index, tab in enumerate(listed, start=1) if tab.gen == current_gen), None)
    listed_folders, folders_omitted = _folder_list(request, folders, folder_allowed, max_folders)
    return PromptLists(listed, tuple(eligible), omitted, number, listed_folders, folders_omitted)


def _mentioned(folded: str, word: str) -> bool:
    """そろえた依頼の文に、名前がそのまま入っているか。英数字の名前は、別の名前の一部に当てない（「sw10」「core-sw1」に「sw1」を当てない）。"""
    return _appears(folded, word, "")


def named_exactly(request: str, name: str) -> bool:
    """依頼の文が、その機器の名前をひとまとまりで書いているか（漢字・カタカナの名前も、長い言葉の一部なら偽。「本社ルーター」と書いた文の「本社」など）。"""
    return _appears(normalize(request), normalize(name), "ァ-ヶー一-龠々")


def _appears(folded: str, word: str, joined: str) -> bool:
    if not word:
        return False
    before = r"(?<![0-9a-z_.\-])" if _ASCII_WORD.match(word[0]) else (f"(?<![{joined}])" if joined else "")
    after = r"(?![0-9a-z_]|[.\-][0-9a-z])" if _ASCII_WORD.match(word[-1]) else (f"(?![{joined}])" if joined else "")
    return re.search(before + re.escape(word) + after, folded) is not None


def local_candidates(request: str, devices: Iterable[Device], allowed: Callable[[Device], bool]) -> tuple[Device, ...]:
    """許可していないフォルダの機器のうち、依頼の文に機器名かフォルダ名がそのまま入っているもの。AI へは送らない（コードが手元で照らして、接続の候補に足す）。"""
    folded = normalize(request)
    found: list[Device] = []
    for device in sorted(devices, key=_order_key):
        if allowed(device):
            continue
        segments = [normalize(part) for part in device.folder if part]
        if _mentioned(folded, normalize(device.name)) or any(_mentioned(folded, segment) for segment in segments):
            found.append(device)
        if len(found) >= MAX_LOCAL_CANDIDATES:
            break
    return tuple(found)


Path = tuple[str, ...]


def local_folder_candidates(request: str, folders: Iterable[Path], folder_allowed: Callable[[Path], bool]) -> tuple[Path, ...]:
    """許可していないフォルダのうち、依頼の文に、道（「東京/本社」）か、フォルダの名前（いちばん下の名前）がそのまま入っているもの（REQ-98。20個まで）。
    AI へは送らない（コードが手元で照らして、フォルダの候補に足す）。"""
    folded = normalize(request)
    found: list[Path] = []
    for path in sorted(folders, key=_folder_key):
        if folder_allowed(path):
            continue
        if _mentioned(folded, normalize(folder_text(path))) or _mentioned(folded, normalize(path[-1])):
            found.append(path)
        if len(found) >= MAX_LOCAL_FOLDERS:
            break
    return tuple(found)


def folder_matches(name: str, folders: Iterable[Path]) -> tuple[Path, ...]:
    """AI が folder_name に入れた名前（依頼の文に書かれたもの）に当たるフォルダ（許可の有無は問わない。手元の照合）：道が同じか、いちばん下の名前が同じ
    （文字の形をそろえ、大文字と小文字は区別しない）。パスの順。"""
    key = normalize(name).strip().strip("/")
    if not key:
        return ()
    found: list[Path] = []
    for path in sorted(folders, key=_folder_key):
        if normalize(folder_text(path)) == key or normalize(path[-1]) == key:
            found.append(path)
    return tuple(found)


def folder_named_exactly(request: str, path: Path) -> bool:
    """依頼の文が、そのフォルダの道（「東京/本社」。1つだけの名前も）をひとまとまりで書いているか。「フォルダ」という言葉が名前に続いていてもよい
    （「旧拠点フォルダを消して」の「旧拠点」）。ほかの長い言葉の一部（「旧拠点ルーター」の「旧拠点」）は偽。"""
    folded = normalize(request).replace("フォルダ", " ")
    return _appears(folded, normalize(folder_text(path)), "ァ-ヶー一-龠々")


def nearest_names(request: str, devices: Iterable[Device], limit: int = MAX_NEAREST) -> tuple[str, ...]:
    """候補が1台も無いとき、依頼の言葉に近い機器名（画面だけに出す。LLM へは送らない）。許可の有無は問わない（手元の照合で、名前だけを画面に出す）。"""
    names = {normalize(device.name): device.name for device in devices}
    scored: dict[str, float] = {}
    for word in _tokens(request):
        for key in difflib.get_close_matches(word, list(names), n=limit, cutoff=NEAREST_CUTOFF):
            scored[names[key]] = max(scored.get(names[key], 0.0), difflib.SequenceMatcher(None, word, key).ratio())
    return tuple(name for name, _score in sorted(scored.items(), key=lambda item: (-item[1], item[0]))[:limit])


# ---------------------------------------------------------------- 作業記録


class Journal:
    """依頼1つにつき1つの作業記録（``app_action_*`` の行と、最後の ``task_finished``）。伏せ字の後の文だけを書く。書けなくても、操作の流れは止めない
    （監査ログに書けなければ行わない決まりは、監査ログの側）。``finish`` は何度呼んでも、終わりを1回だけ書く。"""

    def __init__(self, task: TaskRecord, *, secrets: Sequence[str] = ()) -> None:
        self.task = task
        self._secrets = tuple(secrets)
        self._finished = False
        self.calls = 0

    def _masked(self, text: str) -> str:
        return mask_text(text, self._secrets).text

    def write(self, event_type: str, /, **fields: Any) -> None:
        try:
            self.task.append(event_type, fields)
        except (TaskRecordError, OSError):
            pass

    def request(self, text: str, *, connected: bool, device: str) -> None:
        self.write("app_action_requested", ask=self._masked(text), connected=connected, device=device)

    def decided(self, kind: str, actions: Sequence[AppAction], *, detail: str = "") -> None:
        self.write("app_action_decided", kind=kind, actions=[{"op": a.op, "category": app_ops.category_of(a.op), "target": app_ops.target_text(a)} for a in actions],
                   detail=self._masked(detail) if detail else "")

    def chosen(self, devices: Sequence[str]) -> None:
        self.write("app_action_chosen", devices=[self._masked(name) for name in devices])

    def result(self, op: str, ok: bool, text: str) -> None:
        self.write("app_action_result", op=op, ok=ok, text=self._masked(text))

    def register_list(self, *, name: str, form: str, rows: int, sha256: str, secret_columns: Sequence[str], sent_rows: int = 0, omitted_rows: int = 0,
                      masked_lines: int = 0, sent: bool = False, excluded_columns: Sequence[str] = (), image: Mapping[str, Any] | None = None) -> None:
        """機器の一覧の一括登録（REQ-97）：渡された一覧の名前・形・行の数・SHA-256・確認の画面で注意を出した語（secret_columns。値ではない）・送った行と送らなかった行の数・LLM へ送ったか。
        REQ-102：使う人が外した列の名前（excluded_columns。伏せ字をかけた後。値は書かない）と、画像1枚の名前・バイト数・幅・高さ・SHA-256（image。画像の中身は書かない）を、あるときだけ足す。
        **一覧の本文は書かない**（添付の作業記録と同じ。ADR-0037 決定6）。"""
        extra: dict[str, Any] = {}
        if excluded_columns:
            extra["excluded_columns"] = [self._masked(item) for item in excluded_columns]
        if image is not None:
            extra["image"] = {"name": self._masked(str(image.get("name", ""))), "bytes": int(image.get("bytes", 0)), "width": int(image.get("width", 0)),
                              "height": int(image.get("height", 0)), "sha256": str(image.get("sha256", ""))}
        self.write("app_action_register_list", list_name=self._masked(name), form=form, rows=rows, sha256=sha256,
                   secret_columns=[self._masked(item) for item in secret_columns], sent_rows=sent_rows, omitted_rows=omitted_rows, masked_lines=masked_lines, sent=sent, **extra)

    def register_result(self, outcome: str, count: int = 0) -> None:
        """一括登録・戻しの結果（outcome：registered・cancelled・refused・applied_after_confirm・undone など。count は登録した台数・戻した台数）。"""
        self.write("app_action_register_result", outcome=outcome, count=count)

    def finish(self, stop_reason: str, *, exit_code: int = 0) -> None:
        if self._finished:
            return
        self._finished = True
        self.write("task_finished", exit_code=exit_code, stop_reason=stop_reason, calls=self.calls, rounds=0, waited_seconds=0)


# ---------------------------------------------------------------- 部品を呼ぶ


@dataclass(frozen=True)
class Decision:
    """部品の答え。status は STATUS_*。output は部品の出力（失敗のときは None）、text は失敗・できないときの人に見せる文。"""

    status: str
    output: Any = None
    lists: PromptLists = field(default_factory=PromptLists)
    text: str = ""
    calls: int = 0


def build_input(part: LoadedPart, *, request: str, connected: bool, lists: PromptLists, answers: Sequence[tuple[str, str, bool]] = (),
                can_ask: bool = True):  # noqa: ANN201
    """部品の入力（利用者の文・タブ・機器の一覧。ユーザー名・認証情報・ポート・踏み台は型に欄が無い）。answers は、聞いたことへの利用者の答え（問いの文・答え・「その他」か）。"""
    tabs = [{"number": number, "device": tab.device, "log_state": tab.log_state} for number, tab in enumerate(lists.tabs, start=1)]
    devices = [
        {"number": number, "name": device.name, "folder": folder_text(device.folder), "platform": platform_text(device.platform), "host": host_text(device)}
        for number, device in enumerate(lists.devices, start=1)
    ]
    user_answers = [{"question": question, "answer": answer, "other": other} for question, answer, other in answers]
    folders = [{"number": number, "path": folder_text(path)} for number, path in enumerate(lists.folders, start=1)]  # 版5（REQ-98）
    return part.input_model(request=request, connected=connected, current_tab=lists.current_number, tabs=tabs, devices=devices, devices_omitted=lists.omitted,
                            folders=folders, folders_omitted=lists.folders_omitted, user_answers=user_answers, can_ask=can_ask)


def decide(*, request: str, connected: bool, lists: PromptLists, gateway: Gateway, profile_id: str, permission: PermissionSource, task: TaskRecord,
           places: PartPlaces | None = None, journal: Journal | None = None, answers: Sequence[tuple[str, str, bool]] = (), can_ask: bool = True,
           known_secrets: Sequence[str] = ()) -> Decision:
    """部品を1回呼ぶ（関所を通す）。使えない答えのときは ``STATUS_FAILED`` と、人に見せる理由。LLM の答えの中身は理由に入れない。
    answers・can_ask は、聞き返した後の2回目の呼び出し用（聞いたことへの答えを渡し、もう聞かせない）。
    known_secrets は資格情報ストアの値（一括登録かもしれない依頼のときだけ渡る。REQ-101）。依頼の文に同じ値があれば伏せ、記録にも残さない。"""
    try:
        part = load_part_by_name(places or PartPlaces(), PART_NAME)
        value = build_input(part, request=request, connected=connected, lists=lists, answers=answers, can_ask=can_ask)
    except (PartError, ValueError):
        return Decision(STATUS_FAILED, lists=lists, text="アプリの操作の処理を読み込めませんでした")

    def send(gateway_request: GatewayRequest) -> GatewayResult | Preview:
        extra = tuple(secret for secret in known_secrets if secret)
        if extra:
            gateway_request = replace(gateway_request, known_secrets=(*gateway_request.known_secrets, *extra))
        return gateway.ask(gateway_request, profile_id=profile_id, permission=permission, task=task)

    try:
        result = run_part(part, value, send)
    except PartError:
        return Decision(STATUS_FAILED, lists=lists, text="アプリの操作の処理を使えませんでした")
    if isinstance(result, PartHalted):
        calls = int(result.answered.calls) if result.answered is not None else int(getattr(result.result, "calls", 0) or 0)
        if journal is not None:
            journal.calls += calls
        return Decision(STATUS_FAILED, lists=lists, text=_halt_text(result), calls=calls)
    assert isinstance(result, PartDone)
    calls = int(getattr(result.answered, "calls", 1) or 1)
    if journal is not None:
        journal.calls += calls
    output = result.output
    status = {KIND_ACTIONS: STATUS_ACTIONS, KIND_ASK: STATUS_ASK, KIND_INVESTIGATE: STATUS_INVESTIGATE}.get(output.kind, STATUS_CANNOT)
    return Decision(status, output, lists, text=output.reason if status == STATUS_CANNOT else "", calls=calls)


def _halt_text(halted: PartHalted) -> str:
    if halted.reason == "number_not_in_list":
        return "AI の答えの番号が、渡した一覧にありませんでした。何も行っていません"
    return f"アプリの操作を決められませんでした：{reason_sentence(halted.reason)}"


# ---------------------------------------------------------------- 解決


@dataclass(frozen=True)
class DeviceKey:
    """接続の候補1台（機器の名前と、いるフォルダ。行う直前に、機器一覧を読み直して同じものがあるかを確かめる）。"""

    name: str
    folder: tuple[str, ...]


@dataclass(frozen=True)
class Resolved:
    """番号を直した操作1つ。gen は対象のタブの通し番号（タブの無い操作は None）、tab_device はそのタブの決めたときの機器名（行う直前に同じか確かめる）。"""

    action: AppAction
    gen: int | None = None
    tab_device: str = ""
    candidates: tuple[DeviceKey, ...] = ()
    local: tuple[str, ...] = ()  # candidates のうち、手元で照らして足した（許可していないフォルダの）機器の名前
    # REQ-98：フォルダの対象。folder・to_folder は、AI が「フォルダの一覧」の番号で選んだフォルダのパス（決まっている）。
    # folder_name・to_folder_name は、AI が一覧に無いフォルダとして、依頼の文に書かれた名前をそのまま入れたもの（手元で照らして探す）
    folder: Path | None = None
    folder_name: str = ""
    to_folder: Path | None = None
    to_folder_name: str = ""


# 機器の番号を使う区分 C の操作（候補の機器を、接続と同じ手元の照合で決める）
DEVICE_LIST_OPS: Final = frozenset({app_ops.EDIT_DEVICE, app_ops.DUPLICATE_DEVICE, app_ops.MOVE_DEVICES, app_ops.DELETE_DEVICES})
TEXT_ONE_CHANGE: Final = "機器一覧の変更は、1回に1つずつ頼んでください。何も行っていません"


@dataclass(frozen=True)
class Refused:
    """断る（何も行わない）。text は人に見せる文。"""

    text: str


def _key(device: Device) -> DeviceKey:
    return DeviceKey(device.name, tuple(device.folder))


def resolve(actions: Sequence[AppAction], lists: PromptLists, *, current_gen: int | None, tabs_now: Callable[[int], TabInfo | None],
            local: Sequence[Device] = ()) -> list[Resolved] | Refused:
    """AI の答えの番号を、タブの通し番号・機器の名前とフォルダに直す。一覧に無い操作・番号・6つ以上・型の違いは、何もせずに断る。"""
    if not 1 <= len(actions) <= MAX_ACTIONS:
        return Refused(f"操作は1〜{MAX_ACTIONS}つまでです。何も行っていません")
    settings_ops = [action.op for action in actions if action.op in app_ops.SETTINGS_OPS]
    if len(settings_ops) != len(set(settings_ops)):  # REQ-99：同じ設定の操作を2回入れた依頼は断る（別の設定どうしは、順に表を出す）
        return Refused(TEXT_SAME_SETTING)
    if sum(1 for action in actions if action.op in app_ops.LIST_CHANGE_OPS) > 1:  # 戻せる1回と、表の1回を合わせるため（REQ-98）。接続・ログなどの A・B と一緒に入るのはよい
        return Refused(TEXT_ONE_CHANGE)
    resolved: list[Resolved] = []
    for action in actions:
        spec = app_ops.OPS.get(action.op)
        if spec is None:
            return Refused("頼める操作ではありません。何も行っていません")
        gen: int | None = None
        tab_device = ""
        if app_ops.FIELD_TAB in spec.fields:
            if action.tab is not None:
                if not 1 <= action.tab <= len(lists.tabs):
                    return Refused("AI が選んだタブが、一覧にありません。何も行っていません")
                info = lists.tabs[action.tab - 1]
            else:
                if current_gen is None:
                    return Refused("今のタブが分かりません。何も行っていません")
                found = tabs_now(current_gen)
                if found is None:
                    return Refused("今のタブが見つかりません。何も行っていません")
                info = found
            gen, tab_device = info.gen, info.device
        candidates: tuple[DeviceKey, ...] = ()
        local_names: tuple[str, ...] = ()
        folder: Path | None = None
        to_folder: Path | None = None
        if action.folder is not None or action.to_folder is not None:  # REQ-98：フォルダの番号を、パスに直す（一覧の外の番号は、何もせずに断る）
            if action.folder is not None:
                if not 1 <= action.folder <= len(lists.folders):
                    return Refused("AI が選んだフォルダが、一覧にありません。何も行っていません")
                folder = lists.folders[action.folder - 1]
            if action.to_folder is not None:
                if not 1 <= action.to_folder <= len(lists.folders):
                    return Refused("AI が選んだフォルダが、一覧にありません。何も行っていません")
                to_folder = lists.folders[action.to_folder - 1]
        if action.op == app_ops.CONNECT or action.op in DEVICE_LIST_OPS:
            picked: list[DeviceKey] = []
            for number in sorted(set(action.devices or ())):  # 並べ方は、AI の答えの順ではなく、渡した一覧の順（フォルダのパス順・名前順）
                if not 1 <= number <= len(lists.devices):
                    return Refused("AI が選んだ機器が、一覧にありません。何も行っていません")
                key = _key(lists.devices[number - 1])
                if key not in picked:
                    picked.append(key)
            local_names = tuple(device.name for device in local if _key(device) not in picked)
            picked.extend(_key(device) for device in local if _key(device) not in picked)
            candidates = tuple(picked)
        resolved.append(Resolved(action, gen, tab_device, candidates, local_names, folder, (action.folder_name or "").strip(), to_folder,
                                 (action.to_folder_name or "").strip()))
    return resolved


def recheck_tab(item: Resolved, tabs_now: Callable[[int], TabInfo | None]) -> str | None:
    """行う直前の確かめ：タブが今もあって、機器名が決めたときと同じか。違えば断る文。"""
    if item.gen is None:
        return None
    now = tabs_now(item.gen)
    if now is None:
        return "そのタブは閉じられました。行いませんでした"
    if now.device != item.tab_device:
        return "そのタブの機器が変わりました。行いませんでした"
    return None


def recheck_device(key: DeviceKey, devices_now: Sequence[Device]) -> Device | None:
    """行う直前の確かめ：機器一覧を読み直して、同じ名前・同じフォルダにある機器を返す（無ければ None）。"""
    for device in devices_now:
        if device.name == key.name and tuple(device.folder) == key.folder:
            return device
    return None


# ---------------------------------------------------------------- 接続の決め方

PLAN_AUTO: Final = "auto"  # 確認なしでつなぐ
PLAN_PICK: Final = "pick"  # チェックの一覧を出し、人が［N 台に接続］を押してからつなぐ
PLAN_NONE: Final = "none"  # 候補が1台も無い。つながない


@dataclass(frozen=True)
class ConnectPlan:
    kind: str
    candidates: tuple[DeviceKey, ...] = ()
    preselected: tuple[int, ...] = ()  # PLAN_PICK のとき、初めに選んでおく candidates の番号（0から）
    nearest: tuple[str, ...] = ()  # PLAN_NONE のとき、近い名前


def connect_plan(candidates: Sequence[DeviceKey], count: str, *, request: str = "", devices_now: Iterable[Device] = (),
                 local: Sequence[str] = ()) -> ConnectPlan:
    """接続の決め方。頼まれたのが1台で候補も1台→すぐつなぐ。1台を頼まれて候補が複数→一覧（初めはどれも選ばない）。複数を頼まれた→一覧（初めは全部選ぶ）。候補なし→つながず、近い名前。"""
    items = tuple(candidates)
    if not items:
        return ConnectPlan(PLAN_NONE, nearest=nearest_names(request, devices_now))
    if count == app_ops.COUNT_MANY:
        return ConnectPlan(PLAN_PICK, items, tuple(range(len(items))))
    if len(items) == 1 and (items[0].name not in local or named_exactly(request, items[0].name)):
        return ConnectPlan(PLAN_AUTO, items)
    # 手元で照らした機器（local。AI は見ていない）は、依頼の文が名前をそのまま書いているときだけすぐつなぐ。フォルダ名だけで当たった1台は、人が確かめる
    return ConnectPlan(PLAN_PICK, items, ())


__all__ = [
    "DEVICE_LIST_OPS",
    "PART_NAME",
    "PLAN_AUTO",
    "PLAN_NONE",
    "PLAN_PICK",
    "STATUS_ACTIONS",
    "STATUS_ASK",
    "STATUS_CANNOT",
    "STATUS_FAILED",
    "STATUS_INVESTIGATE",
    "TEXT_ONE_CHANGE",
    "ConnectPlan",
    "Decision",
    "DeviceKey",
    "Journal",
    "PromptLists",
    "Refused",
    "Resolved",
    "TabInfo",
    "build_input",
    "build_lists",
    "connect_plan",
    "decide",
    "folder_matches",
    "folder_named_exactly",
    "local_candidates",
    "local_folder_candidates",
    "looks_like_app_request",
    "looks_like_list_edit_request",
    "looks_like_screen_request",
    "looks_like_settings_request",
    "looks_like_usage_request",
    "mentions_registered_command",
    "TEXT_COMMAND_LIST_NOT_SENT",
    "TEXT_SAME_SETTING",
    "nearest_names",
    "normalize",
    "recheck_device",
    "recheck_tab",
    "resolve",
]
