"""送信ゲートが止まる理由の表（ADR-0013 決定3：黙って止まらない）。

理由ごとに、短い名前・わかりやすい説明・次にできること（やり直す・承認する・人が操作する・中止する）を、この1か所に持つ。画面でも CLI でも、
同じ表の文を出す。理由の追加はここだけ（呼ぶ側に文を書かない）。止まるときは、どの場合も名前・説明・次にできることが空でない（試験が見る）。
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Final


class NextAction(Enum):
    """止まったあと、人または流れにできること。"""

    RETRY = "retry"
    APPROVE = "approve"
    HUMAN_OPERATES = "human_operates"
    ABORT = "abort"

    @property
    def label(self) -> str:
        return NEXT_ACTION_LABELS[self]


NEXT_ACTION_LABELS: Final = {
    NextAction.RETRY: "やり直す",
    NextAction.APPROVE: "承認する",
    NextAction.HUMAN_OPERATES: "手動で操作する",
    NextAction.ABORT: "中止する",
}


@dataclass(frozen=True)
class StopReason:
    """止まる理由1つ。``code`` は結果・作業記録・試験が使う名前、``title`` は短い名前、``explanation`` はわかりやすい説明。"""

    code: str
    title: str
    explanation: str
    next_actions: tuple[NextAction, ...]

    def to_dict(self) -> dict[str, object]:
        return {
            "code": self.code,
            "title": self.title,
            "explanation": self.explanation,
            "next_actions": [action.value for action in self.next_actions],
            "next_action_labels": [action.label for action in self.next_actions],
        }


EMPTY_COMMAND: Final = "empty_command"
MULTILINE_COMMAND: Final = "multiline_command"
CONTROL_CHARACTERS: Final = "control_characters"
HIDDEN_CHARACTERS: Final = "hidden_characters"  # REQ-44
NOT_AT_PROMPT: Final = "not_at_prompt"
UNSENT_TYPING: Final = "unsent_typing"
FULLSCREEN: Final = "fullscreen"
TARGET_MISMATCH: Final = "target_mismatch"
MASK_SYMBOL: Final = "mask_symbol"
NEVER_ENDS: Final = "never_ends"
DECLINED: Final = "declined"
AWAITING_APPROVAL: Final = "awaiting_approval"
NEEDS_HUMAN: Final = "needs_human"
RECONFIRM: Final = "reconfirm"
UNKNOWN_DEVICE: Final = "unknown_device"
RECONFIRM_NOT_WAITING: Final = "reconfirm_not_waiting"
RECONFIRM_NO_READ: Final = "reconfirm_no_read"
# REQ-42：実際に送る処理で足した理由
LOG_UNWRITABLE: Final = "log_unwritable"
LOG_PAUSED: Final = "log_paused"
NO_TURN: Final = "no_turn"
LINK_CLOSED: Final = "link_closed"
SCREEN_UNREADABLE: Final = "screen_unreadable"
RECORD_UNWRITABLE: Final = "record_unwritable"
AUDIT_UNWRITABLE: Final = "audit_unwritable"
PASSWORD_PROMPT: Final = "password_prompt"
CONFIRM_NO_REPLY: Final = "confirm_no_reply"
SAME_SCREEN_TWICE: Final = "same_screen_twice"
PAGER_MANUAL: Final = "pager_manual"
CONTINUATION: Final = "continuation"
LONG_STALL: Final = "long_stall"
ABORTED: Final = "aborted"
SEND_UNKNOWN: Final = "send_unknown"
NO_MARKER_SIGNAL: Final = "no_marker_signal"
SHELL_CHANGED: Final = "shell_changed"
PROMPT_CHANGED: Final = "prompt_changed"
TARGET_CHANGED: Final = "target_changed"
SEND_FAILED: Final = "send_failed"
# REQ-65：ほかの機器への乗り込み（ADR-0035）
HOP_NOT_LISTED: Final = "hop_not_listed"
HOP_AMBIGUOUS: Final = "hop_ambiguous"
HOP_SELF: Final = "hop_self"
HOP_NOT_ALONE: Final = "hop_not_alone"
HOP_LLM_NOT_ALLOWED: Final = "hop_llm_not_allowed"
HOP_USER_UNUSABLE: Final = "hop_user_unusable"
HOP_OPTION_UNUSABLE: Final = "hop_option_unusable"  # 登録の乗り込みオプションを足した文が、元の行き先と合わない（REQ-67）
HOP_ADDRESS_UNUSABLE: Final = "hop_address_unusable"  # 名前で当たった機器に、乗り込みに使える登録のホストが無い・置き換えた文が元の行き先と合わない（REQ-88）
HOP_ROUTE_FAILED: Final = "hop_route_failed"  # 登録の経路でつなげなかった（「届かない」以外の失敗。REQ-67）

_HUMAN: Final = (NextAction.HUMAN_OPERATES, NextAction.ABORT)

REASONS: Final = {
    reason.code: reason
    for reason in (
        StopReason(EMPTY_COMMAND, "コマンドが空", "送信するコマンドが空（空白だけ）です。何も送信していません。", (NextAction.RETRY, NextAction.ABORT)),
        StopReason(
            MULTILINE_COMMAND,
            "コマンドに改行がある",
            "1つのコマンドに改行が入っています。改行は機器へ2つ目のコマンドを送信してしまうため、送信していません。1行ずつに分けて指定してください（連続して送信する形式なら各行を分類します）。",
            (NextAction.RETRY, NextAction.ABORT),
        ),
        StopReason(
            CONTROL_CHARACTERS,
            "制御文字がある",
            "コマンドに制御文字（Esc や Ctrl+C を表す文字など）が入っています。機器の動きを変えてしまうので、送信していません。",
            (NextAction.RETRY, NextAction.ABORT),
        ),
        StopReason(
            HIDDEN_CHARACTERS,
            "見えない文字がある",
            "コマンド、または確認プロンプトへの応答に、人の目に見えない文字（幅のない空白・文字の向きを変える文字・行区切り・全角空白や NBSP などふつうの空白以外の空白）が入っています。"
            "承認の画面で人が見た文字と、機器が受け取る文字が違ってしまうので、承認しても送信しません。何も送信していません。見えない文字を取り除いて作り直してください。",
            (NextAction.RETRY, NextAction.HUMAN_OPERATES, NextAction.ABORT),
        ),
        StopReason(
            NOT_AT_PROMPT,
            "プロンプトに戻っていない",
            "画面の最後の行が、覚えているプロンプトではありません。前のコマンドが終わっていないか、機器の状態が変わっています。何も送信していません。",
            _HUMAN,
        ),
        StopReason(
            UNSENT_TYPING,
            "入力途中の文字列がある",
            "入力の途中に、人が入力した文字列が残っています。その続きに AI のコマンドが混ざるため、送信していません。",
            _HUMAN,
        ),
        StopReason(
            FULLSCREEN,
            "フルスクリーンアプリケーションの実行中",
            "端末がフルスクリーンアプリケーション（vi・less・top など）の実行中です。AI のコマンドはシェルに届かないため、送信していません。",
            _HUMAN,
        ),
        StopReason(
            TARGET_MISMATCH,
            "接続先が機器一覧と合わない",
            "画面のプロンプトのホスト名が、機器一覧に登録したホスト名と合いません。別の機器に接続しているかもしれないので、送信していません。",
            (NextAction.HUMAN_OPERATES, NextAction.RETRY, NextAction.ABORT),
        ),
        StopReason(
            MASK_SYMBOL,
            "マスク記号を含む",
            "コマンドにマスク記号（<secret:1> など）が含まれています。実際の値ではなく記号を機器へ送信することになるため、送信していません。",
            (NextAction.RETRY, NextAction.HUMAN_OPERATES, NextAction.ABORT),
        ),
        StopReason(
            NEVER_ENDS,
            "終了しない形式のコマンド（回数・時間の指定なし）",
            "このコマンドは自力では終了しない形式（回数や時間の指定がない）です。承認しても AI からは送信しません。回数や時間を付けた形に変更してください。人が端末で実行することはできます。",
            (NextAction.RETRY, NextAction.HUMAN_OPERATES, NextAction.ABORT),
        ),
        StopReason(DECLINED, "承認されなかった", "承認の確認に承認が返らなかった（拒否された）ため、送信していません。", (NextAction.RETRY, NextAction.ABORT)),
        StopReason(
            AWAITING_APPROVAL,
            "承認待ち",
            "このコマンドは人の承認が必要ですが、現在承認できる人がいません。承認が必要なコマンドの手前で停止しました。何も送信していません。",
            (NextAction.APPROVE, NextAction.ABORT),
        ),
        StopReason(NEEDS_HUMAN, "人の判断が要る", "現在承認できる人がいないか、承認が得られないため停止しました。何も送信していません。", _HUMAN),
        StopReason(
            RECONFIRM,
            "事前確認の再実行が必要",
            "承認してから時間がたっています。送信前に、事前確認（現在の状態を確認する参照系）を再実行してください。承認は残してあります。やり直したあとに同じ内容を渡すと、聞き直さずに進みます。",
            (NextAction.RETRY, NextAction.ABORT),
        ),
        StopReason(
            UNKNOWN_DEVICE,
            "機器が一覧に無い",
            "指定された機器が機器一覧にありません。機器の名前を確認してください。何も送信していません。",
            (NextAction.RETRY, NextAction.ABORT),
        ),
        StopReason(
            RECONFIRM_NOT_WAITING,
            "やり直しを待つ承認が無い",
            "「事前確認をやり直した」という通知を受けましたが、この機器に、やり直しを待っている承認がありません。何も変えていません。",
            (NextAction.RETRY, NextAction.ABORT),
        ),
        StopReason(
            RECONFIRM_NO_READ,
            "事前確認の参照系が終わっていない",
            "「事前確認をやり直した」という通知を受けましたが、やり直しを求めたあとに、この機器へ参照系が1つも終わっていません。何も変えていません。",
            (NextAction.RETRY, NextAction.ABORT),
        ),
        StopReason(
            LOG_UNWRITABLE,
            "端末ログに書き込めない",
            "端末ログに書き込めません。記録が残らない状態で送信しないよう、AI の送信を停止しています。何も送信していません。ログの保存先を修正すると、再び送信できます。",
            _HUMAN,
        ),
        StopReason(
            LOG_PAUSED,
            "端末ログを一時停止している",
            "人が端末ログを一時停止しているので、AI の送信を止めています（人のキー入力は送信できます）。何も送信していません。ログを再開すると、再び送信できます。",
            _HUMAN,
        ),
        StopReason(
            NO_TURN,
            "AI の操作権がない",
            "AI の操作権を取得できていないか、途中で解除されました（人が手動操作に切り替えた・すでに AI の操作権があった・接続が閉じた）。何も送信していません。続きは送信しません。",
            _HUMAN,
        ),
        StopReason(
            LINK_CLOSED,
            "接続が閉じている",
            "端末の接続が閉じています。何も送信していません。再接続してからやり直してください。",
            (NextAction.RETRY, NextAction.ABORT),
        ),
        StopReason(
            SCREEN_UNREADABLE,
            "画面のスナップショットを取得できない",
            "内部の画面バッファの更新が追いついていないか、読み取れませんでした。古い画面や誤った画面で判断しないよう、何も送信していません。",
            (NextAction.RETRY, NextAction.HUMAN_OPERATES, NextAction.ABORT),
        ),
        StopReason(
            RECORD_UNWRITABLE,
            "作業記録に書けない",
            "作業記録に書けなかったので、何も送信していません（記録に残らない操作は機器へ送信しません）。",
            (NextAction.RETRY, NextAction.ABORT),
        ),
        StopReason(
            AUDIT_UNWRITABLE,
            "監査ログに書けない",
            "監査ログに書けなかったので、何も送信していません（承認と接続先の確認は監査ログに残してから送ります）。",
            (NextAction.RETRY, NextAction.ABORT),
        ),
        StopReason(
            PASSWORD_PROMPT,
            "パスワードを聞かれている",
            "機器がパスワードを聞いています。AI は送信しません。AI の操作権を解除して手動に切り替えました。人が端末で入力してください。この画面の内容は LLM に送信しません。",
            (NextAction.HUMAN_OPERATES, NextAction.ABORT),
        ),
        StopReason(
            CONFIRM_NO_REPLY,
            "確認プロンプトへの応答が未指定",
            "機器が確認プロンプトを出しましたが、応答が指定されていません（応答はあらかじめ各ステップの内容に含めておく決まりです）。AI の操作権を解除して人に引き継ぎました。",
            _HUMAN,
        ),
        StopReason(
            SAME_SCREEN_TWICE,
            "同じ確認プロンプトが再表示された",
            "同じ画面（同じ確認プロンプト・同じページャ）が、応答したあとにもう一度表示されました。同じ画面には2回応答しません。AI の操作権を解除して人に引き継ぎました。",
            _HUMAN,
        ),
        StopReason(
            PAGER_MANUAL,
            "ページャで止まっている",
            "出力がページャで止まっています。ページャへの自動応答がオフ（または応答を送信できなかった）のため、人に引き継ぎました。",
            _HUMAN,
        ),
        StopReason(
            CONTINUATION,
            "続きの入力かフルスクリーンアプリケーション",
            "機器が続きの入力を求めているか、フルスクリーンアプリケーションの実行中です。AI は応答しません。AI の操作権を解除して人に引き継ぎました。",
            _HUMAN,
        ),
        StopReason(
            LONG_STALL,
            "出力の停止が続いたため中断",
            "出力が長く止まっています。タイムアウトにはしませんが、人が「手動で操作する」「中止する」を選んだか、確認できる人がいないため、AI の待機を停止しました。コマンドが機器で動き続けている可能性があります。",
            _HUMAN,
        ),
        StopReason(
            ABORTED,
            "中止された",
            "人が中止（または Ctrl+C）を押したので、続きを送らずに止めました。",
            (NextAction.RETRY, NextAction.ABORT),
        ),
        StopReason(
            SEND_UNKNOWN,
            "送信結果不明",
            "コマンドが機器へ届いたか分かりません。成功とは扱わず、自動では再送信しません（2回実行されると困るコマンドがあるため）。端末の画面で確認してください。再送信するなら、承認から取り直します。",
            _HUMAN,
        ),
        StopReason(
            NO_MARKER_SIGNAL,
            "終了マーカーなしでプロンプトに戻った",
            "終了マーカーを確認できないまま、元のプロンプトに戻りました。コマンドが終わったかは確認できないので、成功とは扱いません。",
            _HUMAN,
        ),
        StopReason(
            SHELL_CHANGED,
            "シェルが変わった",
            "コマンドの後で、シェルが変わったように見えます（su・ssh・exit など）。新しいプロンプトを記録し直しました。残りのステップを破棄し、状態を再確認してください。",
            (NextAction.RETRY, NextAction.HUMAN_OPERATES, NextAction.ABORT),
        ),
        StopReason(
            PROMPT_CHANGED,
            "プロンプトが変わった",
            "コマンドの後で、プロンプトが計画にない形に変わりました（ホスト名の変化など）。人に確認してください。残りのステップを破棄し、状態を再確認してください。",
            _HUMAN,
        ),
        StopReason(
            TARGET_CHANGED,
            "送信後に接続先が合わない",
            "コマンドを送信した後で、プロンプトのホスト名が機器一覧と合わなくなりました。別の機器に接続している可能性があります。人に確認してください。",
            _HUMAN,
        ),
        StopReason(
            SEND_FAILED,
            "送信できなかった",
            "機器へ送信できませんでした（送信処理で拒否されました）。何も送信していません。",
            (NextAction.RETRY, NextAction.HUMAN_OPERATES, NextAction.ABORT),
        ),
        StopReason(
            HOP_NOT_LISTED,
            "乗り込み先が機器一覧にない",
            "ssh・telnet の行き先が、機器一覧のどの機器のホスト・名前にも当たりません。乗り込めるのは、機器一覧にある機器だけです。何も送信していません。",
            (NextAction.RETRY, NextAction.ABORT),
        ),
        StopReason(
            HOP_AMBIGUOUS,
            "乗り込み先が複数の機器に当たる",
            "ssh・telnet の行き先が、機器一覧の2台以上の機器に当たります。どの機器か決められないので、送信していません。機器の名前で指定してください。",
            (NextAction.RETRY, NextAction.ABORT),
        ),
        StopReason(
            HOP_SELF,
            "乗り込み先が今の機器そのもの",
            "ssh・telnet の行き先が、接続中の機器そのものです。何も送信していません。",
            (NextAction.RETRY, NextAction.ABORT),
        ),
        StopReason(
            HOP_NOT_ALONE,
            "乗り込みのコマンドは1つだけで送る",
            "乗り込みのコマンドは、ほかのコマンドと続けて送ったり、確認の質問への答えとして送ったりできません。1回の案にそれ1つだけにしてください。何も送信していません。",
            (NextAction.RETRY, NextAction.ABORT),
        ),
        StopReason(
            HOP_LLM_NOT_ALLOWED,
            "行き先のフォルダが LLM の使用を許可していない",
            "乗り込み先の機器のフォルダが、いま使っている LLM のプロファイルを許可していません。何も送信していません。",
            (NextAction.RETRY, NextAction.ABORT),
        ),
        StopReason(
            HOP_USER_UNUSABLE,
            "登録のユーザー名が乗り込みの形に使えない",
            "乗り込み先に登録されているユーザー名に、乗り込みのコマンドに使えない文字が含まれているため、ユーザーを足せません。何も送信していません。",
            (NextAction.RETRY, NextAction.ABORT),
        ),
        StopReason(
            HOP_OPTION_UNUSABLE,
            "登録の乗り込みオプションを足した文が乗り込みの形に合わない",
            "乗り込み先に登録された VRF・送り元を足した文が、元の行き先と合いませんでした（足した後の文を、もう一度見分けた結果が違いました）。何も送信していません。",
            (NextAction.RETRY, NextAction.ABORT),
        ),
        StopReason(
            HOP_ADDRESS_UNUSABLE,
            "行き先の機器に、乗り込みに使える登録のアドレスがない",
            "乗り込み先がシリアルの機器であるか、登録のホストが乗り込みのコマンドに使えないか、アドレスに置き換えた文が元の行き先と合わないため、送れません。何も送信していません。",
            (NextAction.RETRY, NextAction.ABORT),
        ),
        StopReason(
            HOP_ROUTE_FAILED,
            "登録の経路でつなげなかった",
            "乗り込み先へ、機器一覧に登録した経路でつなげませんでした（届かない場合以外の失敗なので、今の機器からの乗り込みには切り替えていません）。今の機器には何も送信していません。",
            _HUMAN,
        ),
    )
}


# ---- 送信後に止まったときの理由（REQ-42）----
# 同じ理由でも、コマンドをもう機器へ送信したあとに止まったときは、「何も送信していません」と書いてはいけない（読んだ人が、変更のコマンドをもう一度流してしまう）。
# 送信後に起こりうる理由ごとに、「すでに送信されている」と書いた説明を持つ（コード名は ``<元のコード名>_after_sent``）。
_SENT_NOTE: Final = "コマンドはすでに機器へ送信されています。結果は確認していないので、成功とは扱わず、自動では再送信しません。端末の画面で確認してください。"
_AFTER_SENT_EXPLANATIONS: Final = {
    NO_TURN: "AI の操作権が途中で解除されました（人が手動操作に切り替えた・接続が閉じた）。続きは送信せずに停止しました。",
    LINK_CLOSED: "端末の接続が閉じています。続きは送信していません。",
    LOG_UNWRITABLE: "端末ログに書けなくなりました。AI の送信を止めています。続きは送信していません。",
    LOG_PAUSED: "人が端末ログを一時停止したので、AI の送信を止めました。続きは送信していません。",
    SEND_FAILED: "この行は機器へ送信できませんでした（送信処理で拒否されました）。",
    DECLINED: "確認プロンプトへの応答に承認が返らなかった（拒否された）ため、応答は送信していません（確認プロンプトは端末に残っています）。",
    AWAITING_APPROVAL: "確認プロンプトへの応答には人の承認が必要ですが、現在承認できる人がいません。応答は送信していません（確認プロンプトは端末に残っています）。",
    NEEDS_HUMAN: "現在承認できる人がいないか、承認が得られないため停止しました。確認プロンプトへの応答は送信していません。",
    RECORD_UNWRITABLE: "作業記録に書けなかったので、確認プロンプトへの応答は送信していません（記録に残らない操作は機器へ送信しません）。",
    AUDIT_UNWRITABLE: "監査ログに書けなかったので、確認プロンプトへの応答は送信していません（承認は監査ログに残してから使います）。",
}
AFTER_SENT_SUFFIX: Final = "_after_sent"
for _code, _text in _AFTER_SENT_EXPLANATIONS.items():
    _base = REASONS[_code]
    REASONS[_code + AFTER_SENT_SUFFIX] = StopReason(
        _code + AFTER_SENT_SUFFIX, _base.title + "（送信後）", f"{_text}{_SENT_NOTE}", _base.next_actions
    )


def reason(code: str) -> StopReason:
    return REASONS[code]


def after_sent(code: str) -> StopReason:
    """コマンドを送信したあとに止まったときの理由。説明は「すでに送信されている」と書く。送信後の形が無い理由は、そのまま返す。"""
    return REASONS.get(code + AFTER_SENT_SUFFIX, REASONS[code])
