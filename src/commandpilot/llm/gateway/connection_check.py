"""``commandpilot-cli llm check`` 用の、関所の小さな入口（REQ-04。決定者の回答で llm check を関所の内側へ移した）。

LLM につながるかを、固定の1行の問い合わせ1回で確かめる。型はそろえず、作業記録は書かない（作業ではない）。
処理：許可の確認（利用者が明示して選んだ扱い）→ 伏せ字 → PC 全体の回数とそのプロファイルの月の上限を確かめて数える → 今の口（ask）で1回送る
→ 返ってきたトークン数と料金（単価が分かれば）を月の合計に足す（2026-12-09。接続の確認も上限をすり抜けない・使った分を数える）。
月の上限は、そのプロファイルの縛り方が今使えるときだけ確かめる（使えない縛り方を直すための確認を止めない）。
精算されていない「送信中」の記録では止めない（送信中の印も付けない）。応答の文は残さない（見るのは、文があったか・空白だけか・
トークン数があったかだけ。トークン数が返るかは、プロファイルごとの縛り方を決めるために覚える。REQ-62）。

- 送る文は DriftPilot（73f3faf）の connection_check.py の CONNECTION_CHECK_PROMPT と同じ（vendor.toml に書いてある）
- 1回だけ送り、送り直さない（再試行の回数は 0）
- 結果に入れるのは、プロファイルの情報・理由の種類・状態コード・待つ秒・上限の種類と数だけ。
  キー・接続先・応答の中身・API のエラーの文は入れない
"""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

from commandpilot.llm.clients import LLMError, LLMResponseError, server_props
from commandpilot.llm.gateway import reasons
from commandpilot.llm.gateway.connect import (
    ClientFactory,
    ProfileInfo,
    Refused,
    classify_error,
    info_of,
    open_connection,
)
from commandpilot.llm.gateway.permission import PermissionSource, check_permission
from commandpilot.llm.gateway.usage import LimitHit, UsageFileError, UsageStore, usage_file_path
from commandpilot.safety.masking import mask_text
from commandpilot.settings.llm_limits import effective_price, is_local_llm, resolve_limit
from commandpilot.settings.llm_profiles import CHAT_COMPLETIONS, LlmProfile
from commandpilot.settings.llm_usage import LlmUsageSettings

# 送る文（固定の1行。DriftPilot connection_check.py の CONNECTION_CHECK_PROMPT と一字一句同じ）
CONNECTION_CHECK_PROMPT = "This is a connection test. Reply with the single word OK."


@dataclass(frozen=True)
class ConnectionOutcome:
    """接続の確認の結果。sent が偽なら LLM に何も届いていない。"""

    reason: str
    sent: bool
    profile: ProfileInfo | None = None
    status_code: int | None = None
    retry_after: int | None = None
    limit: LimitHit | None = None  # 上限に来たとき
    detail: str | None = None  # 数えるファイルの場所など（秘密・応答の中身は入らない）
    tokens_reported: bool | None = None  # つながったとき：応答に入力と出力のトークン数が両方あったか（応答の文は持たない）
    server_context_tokens: int | None = None  # サーバーから分かった読める量（手元の chat-completions で、分かったときだけ）
    server_context_queried: bool = False  # サーバーへ読める量を問い合わせたか（問い合わせて返らなければ、覚えていた値を消す）

    @property
    def ok(self) -> bool:
        return self.reason == reasons.OK


def check_connection(
    profile: LlmProfile,
    *,
    permission: PermissionSource,
    data_dir: Path,
    settings: LlmUsageSettings,
    environ: Mapping[str, str] | None = None,
    key_loader=None,
    index=None,
    clock: Callable[[], float] = time.time,
    client_factory: ClientFactory | None = None,
    read_server_context: Callable[[str | None], int | None] | None = None,
) -> ConnectionOutcome:
    """1つのプロファイルで固定の問い合わせを1回送る。送れない理由があれば送らずに返す。

    つながったときは、応答にトークン数があったかと、（手元の chat-completions だけ）サーバーが返す読める量を結果に付ける。
    read_server_context は、読める量を読む関数（接続先 → 読める量か None）。省略すると本物を使う（テストは差し替える）。
    """
    info = info_of(profile)
    refusal = check_permission(permission, profile.id, None)
    if refusal is not None:
        return ConnectionOutcome(refusal, False, info)
    opened = open_connection(profile, environ=environ, key_loader=key_loader, client_factory=client_factory, index=index)
    if isinstance(opened, Refused):
        return ConnectionOutcome(opened.reason, False, info)

    secrets = (opened.api_key,) if opened.api_key else ()
    sent_text = mask_text(CONNECTION_CHECK_PROMPT, secrets).text

    store = UsageStore(usage_file_path(data_dir), clock=clock)
    resolved = resolve_limit(profile, settings)
    usable = resolved.problem is None  # 使えない縛り方（単価が無いのに費用など）のときは、月の上限を見ない
    reserved_at = clock()
    try:
        hit = store.reserve(
            settings.limits,
            check_money=False,
            profile_id=profile.id,
            limit_kind=resolved.kind if usable else None,
            limit_value=resolved.value if usable else None,
        )
    except UsageFileError as exc:
        return ConnectionOutcome(reasons.USAGE_FILE_BROKEN, False, info, detail=str(exc))
    if hit is not None:
        return ConnectionOutcome(reasons.LIMIT_REACHED, False, info, limit=hit)

    error: LLMError | None = None
    unexpected = False
    try:
        reply = opened.client.ask_typed(sent_text, None)
    except LLMError as exc:
        error = exc
    except Exception:  # noqa: BLE001 - 部品の決まりの外の例外も、送ったが失敗として返す（落とさない）
        unexpected = True
    if unexpected:
        error = LLMResponseError()
    if error is not None:
        failure = classify_error(error)
        return ConnectionOutcome(
            failure.reason, failure.sent, info, status_code=failure.status_code, retry_after=failure.retry_after
        )
    _add_usage(store, profile, settings, reply.input_tokens, reply.output_tokens, reserved_at)
    # 応答の文は残さない。見るのは、文があったか・空白だけか・トークン数があったかだけ
    if not reply.has_text:
        return ConnectionOutcome(reasons.BAD_RESPONSE, True, info)
    if not reply.text.strip():
        return ConnectionOutcome(reasons.EMPTY_ANSWER, True, info)
    reported = reply.input_tokens is not None and reply.output_tokens is not None

    server_context: int | None = None
    queried = False
    if profile.api_format == CHAT_COMPLETIONS and is_local_llm(profile):
        # 手元の chat-completions だけ、サーバーが返す読める量を1回読む（ほかのサーバーへは問い合わせない）
        queried = True
        reader = read_server_context if read_server_context is not None else server_props.read_server_context
        server_context = reader(profile.base_url)
    return ConnectionOutcome(
        reasons.OK, True, info, tokens_reported=reported, server_context_tokens=server_context, server_context_queried=queried
    )


def _add_usage(
    store: UsageStore,
    profile: LlmProfile,
    settings: LlmUsageSettings,
    input_tokens: int | None,
    output_tokens: int | None,
    when: float,
) -> None:
    """接続の確認で使ったトークンと料金を、PC 全体とそのプロファイルの月の合計に足す（トークン数が返ったときだけ）。
    足せなければ預ける（次の確認で足す。関所と同じ）。"""
    if input_tokens is None and output_tokens is None:
        return
    cost: float | None = None
    price = effective_price(profile, settings)
    if price is not None and input_tokens is not None and output_tokens is not None:
        try:
            cost = float(price.price.cost_yen(input_tokens, output_tokens))
        except (ArithmeticError, TypeError, ValueError):
            cost = None  # 数えるファイルの側で、トークン数は足す
    try:
        store.add_usage(input_tokens, output_tokens, cost, when=when, profile_id=profile.id)
    except Exception:  # noqa: BLE001 - 足せなければ預ける
        store.defer_usage(input_tokens, output_tokens, cost, when=when, profile_id=profile.id)
