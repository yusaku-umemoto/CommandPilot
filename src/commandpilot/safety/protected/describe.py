"""確認の画面に出す、例と警告の文（REQ-25。ADR-0005 決定4）。

「下げる変更」で何が起きるかを、承認なしで送られるようになるコマンドの例などで見せる。影響する機器の名前は 20 台まで出し、
残りは件数にする。文はここで作り、画面は textContent で入れるだけ。例のコマンド・アドレスは架空の値。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

from commandpilot.safety.classify.overrides import category_label
from commandpilot.safety.protected import guard, values
from commandpilot.safety.protected.guard import Eff
from commandpilot.settings import rag_cases
from commandpilot.settings.config import ApprovalStage
from commandpilot.settings.devices import model as model_module
from commandpilot.settings.devices.model import (
    APPROVE_DANGEROUS,
    APPROVE_DISCONNECT_RISK,
    APPROVE_HOP,
    APPROVE_OUTBOUND,
    APPROVE_UNKNOWN,
    MUST_APPROVE_LABELS,
)

MAX_NAMES: Final = 20

STAGE_LABELS: Final = {
    ApprovalStage.MANUAL.value: "手動（すべて承認）",
    ApprovalStage.SEMI_AUTO.value: "半自動",
    ApprovalStage.AUTO.value: "自動",
}

READ_EXAMPLES: Final = ("show running-config", "df -h")
CHANGE_EXAMPLES: Final = ("systemctl restart nginx", "configure terminal")
MUST_APPROVE_EXAMPLES: Final = {
    APPROVE_UNKNOWN: ("分類不明のコマンド（例: 初めて見る独自のコマンド）",),
    APPROVE_OUTBOUND: ("外部への送信（例: ping 203.0.113.10、curl http://198.51.100.5/、scp backup.tgz 203.0.113.20:）",),
    APPROVE_DISCONNECT_RISK: ("接続が切れるおそれ（例: ip route replace default via 192.0.2.254、interface eth0 shutdown）",),
    APPROVE_HOP: ("ほかの機器への乗り込み（例: ssh core-sw02 が承認なしで送られます）",),
    APPROVE_DANGEROUS: ("危険（例: reload、erase startup-config、rm -rf /var/log）",),
}


@dataclass(frozen=True)
class Lowering:
    """下がる項目1つ。``setting`` は ``safety.…``（全体）か、``llm_profiles``・``must_approve.…``・``host_key_auto_accept``（機器・フォルダ）。"""

    setting: str
    devices: tuple[str, ...] = ()  # 影響する機器の名前
    folders: tuple[str, ...] = ()  # 影響するフォルダ（機器の無いフォルダも含む）
    added_profiles: tuple[str, ...] = ()  # LLM の許可が広がるとき、新しく送られるプロファイルの ID
    stage_from: str = ""
    stage_to: str = ""
    added_always: tuple[str, ...] = ()  # REQ-63：新しく承認なしで送られるようになる常に承認（``AlwaysApprove.to_text()`` の文字）
    all_profiles: bool = False  # REQ-70：「すべてのプロファイル」が新しく効く（あとから追加したプロファイルも許す）
    global_default: bool = False  # REQ-70：全体の既定の変更（影響する機器・フォルダは、継承で効く所）
    added_cases: tuple[str, ...] = ()  # REQ-75：RAG で検索する案件が広がるとき、新しく検索される案件の名前
    # REQ-84：分類の上書きで分類が軽くなる行（変更の行ごとの文）と、当たるコマンドの例
    rule_notes: tuple[str, ...] = ()
    rule_examples: tuple[str, ...] = ()


@dataclass(frozen=True)
class LoweringText:
    title: str
    examples: tuple[str, ...] = ()
    warning: str = ""
    notes: tuple[str, ...] = ()
    devices: str = ""  # 影響する機器（20 台まで）
    device_count: int = 0
    folders: str = ""

    def as_dict(self) -> dict[str, object]:
        return {"title": self.title, "examples": list(self.examples), "warning": self.warning, "notes": list(self.notes),
                "devices": self.devices, "device_count": self.device_count, "folders": self.folders}


def names_text(names: Sequence[str], limit: int = MAX_NAMES) -> str:
    """名前を 20 台まで出し、残りは件数にする。"""
    if not names:
        return ""
    shown = "、".join(names[:limit])
    return shown if len(names) <= limit else f"{shown}　ほか {len(names) - limit} 台"


def describe(lowering: Lowering) -> LoweringText:
    setting = lowering.setting
    devices = names_text(lowering.devices)
    base = {"devices": devices, "device_count": len(lowering.devices),
            "folders": names_text(lowering.folders)}
    if setting == values.S_APPROVAL_STAGE:
        to = lowering.stage_to
        label = STAGE_LABELS.get(to, to)
        if to == ApprovalStage.AUTO.value:
            return LoweringText(
                f"承認モードを「{label}」にする",
                (*READ_EXAMPLES, *CHANGE_EXAMPLES),
                "",
                ("参照系コマンドに加えて、変更コマンドも、承認なしで機器へ送信されるようになります。",
                 "「承認必須」の項目に該当するコマンドは、これまでどおり承認が必要です。"),
                **base)
        return LoweringText(
            f"承認モードを「{label}」にする",
            READ_EXAMPLES,
            "",
            ("参照系コマンドが、承認なしで機器へ送信されるようになります。",),
            **base)
    item = values.must_item(setting)
    if item is not None:
        label = MUST_APPROVE_LABELS[item]
        return LoweringText(
            f"承認必須「{label}」をオフにする",
            MUST_APPROVE_EXAMPLES[item],
            f"警告：次のような操作で、承認ダイアログが表示されなくなる場合があります（承認モードが自動のとき、承認なしで送信されます）。"
            f"「{label}」の安全確認が減ります。",
            (),
            **base)
    if setting in (values.F_LLM, values.S_LLM_DEFAULT):
        return _describe_llm(lowering, base)
    if setting in (values.F_AUTO_ACCEPT, values.S_AUTO_ACCEPT):
        notes = ["SSH ホストキーが登録済みのものと異なる場合のみ、自動で受け入れて更新します。初めて接続するホストは自動では受け入れません（これまでどおり人が確認して受け入れます）。"]
        if setting == values.S_AUTO_ACCEPT:
            notes.append("機器一覧にない、その場で入力した接続にも適用されます。")
        return LoweringText(
            "SSH ホストキーが登録済みのものと異なっても自動で受け入れる",
            (),
            "警告：機器の交換やなりすましがあっても、止まらずに接続します（監査ログには残ります）。",
            tuple(notes),
            **base)
    if setting == values.F_ALWAYS_APPROVE:
        return _describe_always(lowering, base)
    if setting == values.F_RAG_CASES:
        return _describe_rag_cases(lowering, base)
    if setting == values.P_LOCAL:
        return _describe_local(lowering, base)
    if setting == values.R_OVERRIDES:
        return _describe_rules(lowering, base)
    if setting == values.F_AI_SHELL_ENV:
        return LoweringText(
            "AI 用シェルにユーザーの環境変数を引き継ぐ",
            (),
            "警告：" + AI_SHELL_WARNING,
            (AI_SHELL_LLM_NOTE, "PATH もユーザーの値になるため、決まった4つの場所の外の自作スクリプトが、名前だけで呼び出されることがあります。"),
            **base)
    if setting == values.F_AI_SHELL_RC:
        return LoweringText(
            "AI 用シェルでユーザーのシェル設定（.bashrc など）を読み込む",
            (),
            "警告：" + AI_SHELL_WARNING,
            (AI_SHELL_LLM_NOTE, "クリーンな sh を起動せず、ユーザーのシェルで実行します。このフォルダでは許可リスト（常に許可）は適用されません。"),
            **base)
    return LoweringText(setting, **base)


# REQ-63：AI のシェルの設定をオンにするときの注意（依頼書の文のまま。画面は設定の欄の横と確認の画面に、この文をそのまま出す）
AI_SHELL_WARNING: Final = "オンにするとユーザーのエイリアス・関数・スクリプトが有効になり、AI のコマンドで意図しないスクリプトが実行される可能性があります。"
AI_SHELL_LLM_NOTE: Final = ("この設定は環境変数の値を LLM に送信するものではありません。LLM に送信されるのは従来どおりコマンドの出力だけです（マスキングは適用されます）。")
ALWAYS_APPROVE_WARNING: Final = ("警告：次回から、同じパターンのコマンドは「参照系」として扱われ、承認なしで機器へ送信されます。"
                                 "ただし、秘密ファイル・外部への送信・リダイレクトなどのフラグや、決まった一覧の名前には適用されません。")


def always_example(entry: model_module.AlwaysApprove) -> str:
    """確認の画面の「次から承認なしで送られるようになる例」の1行。後ろが続いてよいときは、最初の語の並びのあとに ``…`` を付ける。"""
    return entry.display()


ALL_PROFILES_WARNING_FOLDER: Final = "あとから追加したプロファイル（外の送り先を含む）にも、このフォルダの機器の出力が送られます。"
ALL_PROFILES_WARNING_GLOBAL: Final = "あとから追加したプロファイル（外の送り先を含む）にも、全体の既定を継承しているフォルダの機器の出力が送られます。"


def _describe_llm(lowering: Lowering, base: dict[str, object]) -> LoweringText:
    """LLM に送ってよい範囲が広がる確認の文（フォルダごと・全体の既定。REQ-70）。"""
    ids = "、".join(lowering.added_profiles) if lowering.added_profiles else "（なし）"
    is_global = lowering.global_default or lowering.setting == values.S_LLM_DEFAULT
    notes: list[str] = []
    if lowering.added_profiles:
        notes.append(f"次の機器の出力（マスキング後）が、プロファイル {ids} へ送信されるようになります。")
    if lowering.all_profiles:
        notes.append("「すべてのプロファイル」は、今あるプロファイルすべてと、あとから追加したプロファイルを許します。")
    if is_global:
        notes.append("フォルダの設定が「全体の既定に従う」、または「親フォルダから継承」で全体まで行き着くフォルダに当たります。途中のフォルダで値を決めているフォルダには当たりません。")
    if not notes:
        notes.append(f"次の機器の出力（マスキング後）が、プロファイル {ids} へ送信されるようになります。")
    warning = (ALL_PROFILES_WARNING_GLOBAL if is_global else ALL_PROFILES_WARNING_FOLDER) if lowering.all_profiles else ""
    title = "全体の既定で、LLM に送ってよい範囲を広げる" if is_global else "LLM に送ってよい範囲を広げる"
    return LoweringText(title, (), warning, tuple(notes), **base)  # type: ignore[arg-type]


RAG_CASES_WARNING: Final = ("警告：結んだ案件の資料（設計書など）が、検索のたびに LLM へ送られます。"
                            "別の顧客の案件を結ぶと、その顧客の資料がこのフォルダの機器の調査で LLM へ届きます。")


def _describe_rag_cases(lowering: Lowering, base: dict[str, object]) -> LoweringText:
    """RAG で検索する案件を広げる確認の文（REQ-75。ADR-0039 決定3）。足した案件の名前を出す。"""
    names = "、".join(rag_cases.case_labels(lowering.added_cases)) if lowering.added_cases else "（なし）"
    notes = (
        f"次の機器の調査で、AI が案件 {names} の資料を検索し、見つけた箇所が LLM へ送られるようになります。",
        "送る前の人の確認はありません。送り先が全部「機密情報を送付可能な LLM」のとき以外は、秘密の印のセルを伏せて送ります。",
    )
    return LoweringText("RAG で検索する案件を広げる", (), RAG_CASES_WARNING, notes, **base)  # type: ignore[arg-type]


LOCAL_LLM_NAME: Final = "機密情報を送付可能な LLM"  # REQ-75：「PC 内の LLM」の新しい名前（保存の値 local_llm・意味は同じ）
LOCAL_LLM_WARNING: Final = (
    f"警告：「{LOCAL_LLM_NAME}」にすると、資料（添付・案件資料の検索）を、伏せずに原文で送るようになります。"
    "この設定は、そのプロファイルの送り先が、機密情報を送ってよいところ（自分の PC の中など）のときだけ付けてください。"
)


def _describe_local(lowering: Lowering, base: dict[str, object]) -> LoweringText:
    """「機密情報を送付可能な LLM」の印を付ける確認の文（REQ-72。ADR-0037 決定3。REQ-75 で名前を変えた）。"""
    ids = "、".join(lowering.added_profiles) if lowering.added_profiles else "（なし）"
    notes = (
        f"プロファイル {ids} を、「{LOCAL_LLM_NAME}」として扱います。",
        "付けたプロファイルだけが送り先のとき、資料（添付・案件資料の検索）を伏せずに送ります（資料の中のパスワードやキーも伏せません）。",
        "送り先に、付けていないプロファイルが1つでもあれば、資料は伏せて送ります。添付の確認の画面では、毎回、伏せるか原文かを選べます。",
    )
    return LoweringText(f"プロファイルを「{LOCAL_LLM_NAME}」として扱う", (), LOCAL_LLM_WARNING, notes, **base)  # type: ignore[arg-type]


RULES_WARNING: Final = ("警告：この上書きに当たるコマンドは、より軽い分類として扱われ、承認なしで送られることがあります（承認モードが半自動・自動のとき）。"
                        "ただし、秘密ファイル・外部への送信などのフラグや、ほかの一覧の項目には、これまでどおり従います。")


def _describe_rules(lowering: Lowering, base: dict[str, object]) -> LoweringText:
    """コマンドの分類を軽くする上書きの確認の文（REQ-84。ADR-0014 への注記）。変更の行ごとの文と、当たるコマンドの例を出す。"""
    notes = (*lowering.rule_notes, "上書きが効くのは、次に始める調査・送信からです（待っている承認はそのまま残ります）。")
    return LoweringText("コマンドの分類を軽くする（上書き）", lowering.rule_examples, RULES_WARNING, notes, **base)  # type: ignore[arg-type]


def _describe_always(lowering: Lowering, base: dict[str, object]) -> LoweringText:
    entries: list[model_module.AlwaysApprove] = []
    for text in lowering.added_always:
        try:
            entries.append(model_module.AlwaysApprove.from_text(text))
        except model_module.FieldError:
            continue
    examples = tuple(always_example(entry) for entry in entries)
    notes = [f"「{entry.display()}」" + ("で始まるコマンドは、後ろの引数を問わず" if entry.rest else "と同じコマンドは")
             + "、承認なしで送信されます。" + (f"承認時になかった - で始まるオプションが増えた場合は、再度確認します。" if entry.rest else "")
             for entry in entries]
    notes.append("パイプ・;・&& で連結した行は、部分ごとに確認します。")
    return LoweringText("分類不明のコマンドを、承認なしで送信する（許可リスト）", examples, ALWAYS_APPROVE_WARNING, tuple(notes), **base)  # type: ignore[arg-type]


LLM_DEFAULT_LABEL: Final = "全体の既定の LLM プロファイル"
SETTING_LABELS: Final = {
    values.S_APPROVAL_STAGE: "承認モード",
    # 公開の前に画面・CLI から隠した設定（REQ-68）。過去の監査ログの記録を読めるように、名前の表示だけ残す（監査ログの表示だけに使う）
    "safety.target_check_mode": "接続先確認モード",
    values.S_AUTO_ACCEPT: "SSH ホストキーの自動受け入れ（全体）",
    values.F_LLM: "使用を許可する LLM プロファイル",
    values.S_LLM_DEFAULT: LLM_DEFAULT_LABEL,
    values.F_AUTO_ACCEPT: "SSH ホストキーの自動受け入れ",
    values.F_ALWAYS_APPROVE: "許可リスト（分類不明のコマンドを承認なしで送信するパターン）",
    values.F_AI_SHELL_ENV: "AI 用シェルにユーザーの環境変数を引き継ぐ",
    values.F_AI_SHELL_RC: "AI 用シェルでユーザーのシェル設定を読み込む",
    values.D_FOLDER: "所属フォルダ",
    values.F_RAG_CASES: "RAG で検索する案件",
    values.P_LOCAL: "「機密情報を送付可能な LLM」の設定",
    values.R_OVERRIDES: "コマンドの分類の上書き",
}


def setting_label(setting: str) -> str:
    item = values.must_item(setting)
    if item is not None:
        return f"承認必須「{MUST_APPROVE_LABELS.get(item, item)}」"
    return SETTING_LABELS.get(setting, setting)


def place_label(place: str) -> str:
    if place == values.CONFIG_PLACE:
        return "全体の設定"
    folder = values.parse_folder_place(place)
    if folder is not None:
        return "フォルダ " + "/".join(folder)
    profile = values.parse_llm_profile_place(place)
    if profile is not None:
        return f"LLM プロファイル {profile}"
    rules = values.parse_rules_place(place)
    if rules is not None:
        return f"コマンドの分類（{rules}）"
    device = values.parse_device_place(place)
    return f"機器 {device}" if device is not None else place


def value_text(setting: str, value: values.Value) -> str:
    """値を画面に出す文にする。"""
    if setting == values.S_APPROVAL_STAGE:
        return STAGE_LABELS.get(str(value), str(value))
    if setting == values.D_FOLDER:
        return "（記録なし）" if value is None else str(value)
    if setting in (values.F_LLM, values.S_LLM_DEFAULT):
        if value == "inherit":
            return "親フォルダから継承"
        if value == "none":
            return "許可しない"
        if value == "all":
            return ALL_PROFILES_TEXT
        if isinstance(value, list):
            return "、".join(value) if value else "許可しない"
        return str(value)
    if setting == values.F_RAG_CASES:
        if value == "inherit":
            return "親フォルダから継承"
        if value == "none" or (isinstance(value, list) and not value):
            return RAG_CASES_NONE_TEXT
        if isinstance(value, list):
            return "、".join(rag_cases.case_labels(value))
        return str(value)
    if setting == values.P_LOCAL:
        return "機密情報を送付可能な LLM として扱う" if value is True else "機密情報を送付可能な LLM として扱わない（既定）"
    if setting == values.R_OVERRIDES:
        shown_rules: list[str] = []
        for item in values.overrides_from_value(value):
            shown_rules.append(f"{item.item}：{category_label(item.original)}→{category_label(item.new)}")
        return "、".join(shown_rules) if shown_rules else "（上書きなし）"
    if setting == values.F_ALWAYS_APPROVE:
        if isinstance(value, list):
            shown: list[str] = []
            for item in value:
                try:
                    shown.append(model_module.AlwaysApprove.from_text(item).display())
                except model_module.FieldError:
                    shown.append("（読み取れない値）")
            return "、".join(shown) if shown else "（登録なし）"
        return "（登録なし）" if value == "inherit" else str(value)
    if value == "inherit":
        return "親フォルダから継承"
    if isinstance(value, bool):
        if setting.startswith(values.F_MUST_PREFIX):
            return "承認必須にする（オン）" if value else "承認必須にしない（オフ）"
        return "オン" if value else "オフ"
    return str(value)


def item_view(place: str, setting: str, before: values.Value, after: values.Value) -> dict[str, object]:
    """確認の画面・手での書き換えの一覧の1行（生の値と、読みやすい文の両方）。"""
    return {"place": place, "setting": setting, "label": f"{place_label(place)}：{setting_label(setting)}",
            "before": before, "after": after, "before_text": value_text(setting, before),
            "after_text": value_text(setting, after)}


# ---- 設定の取り込み：今の機器の接続先が変わる確認 ----
TARGET_CHANGE_TITLE: Final = "接続先が変わる機器（手元に保存したパスワードが、新しい接続先へ送られます）"
TARGET_CHANGE_WARNING: Final = ("警告：次の機器の接続先（ホスト・ポート・接続の種類・踏み台・認証情報）が、インポートするファイルの値に変わります。"
                                "このパソコンの OS の認証情報ストアに保存したパスワードは、認証情報の名前に付いているので、次に接続したとき新しい接続先へ送られます。"
                                "心当たりのない変更なら、インポートしないでください。")


def target_change_view(device: str, credential: str, rows: Sequence[tuple[str, str, str]]) -> dict[str, object]:
    """接続先が変わる機器1台の前と後（欄ごと）。"""
    return {"device": device, "credential": credential,
            "rows": [{"label": label, "before_text": before, "after_text": after} for label, before, after in rows]}


def target_change_lowering(changes: Sequence[dict[str, object]]) -> LoweringText:
    """接続先が変わる機器を、確認の窓の「下がる項目」と同じ形（題・警告・行）でまとめる（今の画面・CLI の確認の窓がそのまま出せるように）。"""
    notes: list[str] = []
    for change in changes:
        parts = "、".join(f"{row['label']} {row['before_text']} → {row['after_text']}" for row in change["rows"])  # type: ignore[union-attr]
        notes.append(f"{change['device']}（認証情報 {change['credential']}）：{parts}")
    names = [str(change["device"]) for change in changes]
    return LoweringText(TARGET_CHANGE_TITLE, (), TARGET_CHANGE_WARNING, tuple(notes), names_text(names), len(names))


# ---- 機器一覧の取り込み：新しく足す機器が、保存済みの認証情報を使う確認 ----
CREDENTIAL_ADD_TITLE: Final = "保存済みの認証情報を使う新しい機器（保存したパスワードが、この接続先へ送られます）"
CREDENTIAL_ADD_WARNING: Final = ("警告：次の新しい機器は、このパソコンの OS の認証情報ストアに保存済みの認証情報を使います。"
                                 "パスワードは認証情報の名前に付いているので、次に接続したとき、取り込むファイルに書かれた接続先へ送られます。"
                                 "心当たりのない接続先なら、取り込まないでください。")


def credential_add_lowering(changes: Sequence[dict[str, object]]) -> LoweringText:
    """保存済みの認証情報を使う新しい機器を、確認の窓の「下がる項目」と同じ形（題・警告・行）でまとめる。"""
    notes: list[str] = []
    for change in changes:
        parts = "、".join(f"{row['label']} {row['after_text']}" for row in change["rows"])  # type: ignore[union-attr]
        notes.append(f"新しく足す機器 {change['device']}（保存済みの認証情報 {change['credential']}）：{parts}")
    names = [str(change["device"]) for change in changes]
    return LoweringText(CREDENTIAL_ADD_TITLE, (), CREDENTIAL_ADD_WARNING, tuple(notes), names_text(names), len(names))


# ---- 機器一覧の画面（REQ-28）：機器のフォルダを移す確認・聞く形を足す確認 ----
LOGIN_PROMPT_WARNING: Final = "このパターンに一致する行でパスワードを送信します。範囲の広いパターンはバナーなどにも一致します。"
MOVE_NOTE: Final = "機器を移動すると、移動先のフォルダで有効な許可・承認必須・SSH ホストキーの自動受け入れが適用されます。"


FOLDER_MOVE_NOTE: Final = ("フォルダを移動すると、配下の機器・フォルダ・登録コマンドも一緒に移動します。移動先のフォルダから継承する許可・承認必須・"
                           "SSH ホストキーの自動受け入れが変わることがあります（変わらない場合も、確認してから移動します）。")


def folder_move_view(old_path: str, new_path: str, device_count: int) -> dict[str, object]:
    """フォルダを別のフォルダの中へ移す確認の1行（REQ-30）。``device_count`` は、中の機器の数（下のフォルダの中も数える）。"""
    return {"from": old_path, "to": new_path, "device_count": device_count}


ALL_PROFILES_TEXT: Final = "すべてのプロファイル"


def _permission_text(eff: Eff) -> str:
    if eff.llm_all:
        return ALL_PROFILES_TEXT
    return "、".join(eff.llm_profiles) if eff.llm_profiles else "許可しない"


RAG_CASES_NONE_TEXT: Final = "なし（検索しない）"


def _cases_text(eff: Eff) -> str:
    return "、".join(rag_cases.case_labels(eff.rag_cases)) if eff.rag_cases else RAG_CASES_NONE_TEXT


def _must_text(on: bool) -> str:
    return "承認必須にする（オン）" if on else "承認必須にしない（オフ）"


def _always_text(eff: Eff) -> str:
    shown = [source.entry.display() for source in eff.always_approve]
    return "、".join(shown) if shown else "（なし）"


def move_view(device: str, old_folder: str, new_folder: str, before: Eff, after: Eff) -> dict[str, object]:
    """機器1台の移動の前と後（今効いている値と、移した後に効く値）を、変わる所に印を付けた表にする。
    ``lowered`` が真の行は、移すと安全が下がる項目（今の警告と例は、確認ダイアログの「下がる項目」に出る）。"""
    lowered = set(guard.lowered_dimensions(before, after))
    rows: list[dict[str, object]] = []

    def row(label: str, setting: str, old: str, new: str) -> None:
        rows.append({"label": label, "before_text": old, "after_text": new, "changed": old != new,
                     "lowered": setting in lowered})

    row(SETTING_LABELS[values.F_LLM], values.F_LLM, _permission_text(before), _permission_text(after))
    for item in MUST_APPROVE_LABELS:
        setting = f"{values.F_MUST_PREFIX}{item}"
        row(f"承認必須「{MUST_APPROVE_LABELS[item]}」", setting, _must_text(before.must_approve[item]),
            _must_text(after.must_approve[item]))
    row(SETTING_LABELS[values.F_AUTO_ACCEPT], values.F_AUTO_ACCEPT, "オン" if before.host_key_auto_accept else "オフ",
        "オン" if after.host_key_auto_accept else "オフ")
    row(SETTING_LABELS[values.F_ALWAYS_APPROVE], values.F_ALWAYS_APPROVE, _always_text(before), _always_text(after))
    row(SETTING_LABELS[values.F_AI_SHELL_ENV], values.F_AI_SHELL_ENV, "オン" if before.ai_shell_inherit_env else "オフ",
        "オン" if after.ai_shell_inherit_env else "オフ")
    row(SETTING_LABELS[values.F_AI_SHELL_RC], values.F_AI_SHELL_RC, "オン" if before.ai_shell_load_rc else "オフ",
        "オン" if after.ai_shell_load_rc else "オフ")
    row(SETTING_LABELS[values.F_RAG_CASES], values.F_RAG_CASES, _cases_text(before), _cases_text(after))
    return {"device": device, "from": old_folder, "to": new_folder, "rows": rows, "lowered": bool(lowered),
            "changed": any(item["changed"] for item in rows)}


def prompt_view(device: str, before_user: Sequence[str], after_user: Sequence[str],
                before_pass: Sequence[str], after_pass: Sequence[str], *, before_source: str = "",
                after_source: str = "", devices: Sequence[str] = ()) -> dict[str, object]:
    """聞く形を足す・変える確認の1台分：ユーザー名用・パスワード用の、前・後・足す形の一覧と警告。
    フォルダの聞く形（REQ-34）は、前・後を「そのフォルダで効く形」にし、出所（``before_source``・``after_source``）と効く形が変わる機器（``devices``）を添える。"""
    view: dict[str, object] = {
        "device": device,
        "username": {"before": list(before_user), "after": list(after_user),
                     "added": [p for p in after_user if p not in before_user]},
        "password": {"before": list(before_pass), "after": list(after_pass),
                     "added": [p for p in after_pass if p not in before_pass]},
        "warning": LOGIN_PROMPT_WARNING,
    }
    if before_source or after_source:  # フォルダの聞く形のときだけ（機器・取り込みの確認の中身は変えない）
        view.update(before_source=before_source, after_source=after_source, devices=names_text(list(devices)))
    return view
