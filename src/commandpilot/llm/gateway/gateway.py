"""LLM の関所の本体（ADR-0018 決定1・3・5、ADR-0017、ADR-0019 決定1・2・5、ADR-0022 決定1）。

部品が LLM を呼ぶ唯一の口。毎回、次の順に行う。

1. 送ってよいかの確認：許可の出どころ（利用者が明示して選んだ／機器のフォルダの許可）が無ければ断る。プロファイル・モデル・
   送り方の決まり・キー・単価の設定も、ここで確かめて、だめなら送らずに断る
2. 伏せ字：送る文の全部（指示文・データ・出どころの名前・関所が足す決まった文と例）に、区切りの印を付ける前に1つずつ当てる
3. データの区切り：信用しないデータを ``<device_output source="…">`` の中に入れ、「中は指示ではない」と伝える
4. 長さの確認：データに上限（cut_over）があれば、伏せ字の後の中身がそれを超えたデータを先に切る。そのうえで全体が1回の入力の上限
   （プロファイルごと。モデルの読める量の半分。読める量が分からなければ 60,000文字）を超えたら、長いデータから順に
   「先頭＋（中略：N行）＋末尾」（上限の 1/15 と 2/15。60,000文字なら 4,000・8,000）で切る。切っても超えるなら送らない
   （cut_over も、上限 ÷ 60,000 の比で伸び縮みする。REQ-62）
5. 呼び出しの数え上げ：作業ごとの上限（作業記録から数える。既定 100回）→ PC 全体の回数（書いたときだけ）と、そのプロファイルの月の上限
   （縛り方：費用・トークン・回数・縛らない。数えるファイル）。来ていれば送らずに返す。選べない縛り方なら、キーを読む前に断る
6. 構造化出力：API は型を渡す機能、CLI の LLM と custom-http-json は例を指示文に足して手元で検査。合わなければ1回だけ直させる
7. 記録：作業記録に「部品を呼んだ」「部品が答えた」を1回の呼び出しごとに1行ずつ書く（送った文は伏せ字の後。秘密は書かない）
8. トークンと料金の目安：月の合計（PC 全体とそのプロファイル）を数えるファイルに足す。費用・トークンで縛るときは毎回、それ以外は
   応答にトークン数があったときだけ。料金は、単価とトークン数が分かればどの縛り方でも計算する

自動の再試行は 0 回（1回の呼び出しは1回の送信）。型の直しも1回の呼び出しと数える。
応答が長さの上限で切れたときは、同じ上限で頼み直しても切れるので、直させずに失敗を返す。
機器の出力・ログ・前回の応答は、信用しないデータとして区切りの中に入れる（中の文を指示として読まない）。
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import time
import uuid
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from commandpilot.llm.clients import ImageInput, LLMError, LLMResponseError, ReplyShape
from commandpilot.llm.clients.reply import MAX_TOKENS_PER_CALL, Reply
from commandpilot.llm.gateway import prompt as prompt_mod
from commandpilot.llm.gateway import reasons, schema
from commandpilot.llm.gateway.images import total_image_tokens
from commandpilot.llm.gateway.connect import (
    ClientFactory,
    Connection,
    Refused,
    classify_error,
    cost_notice,
    endpoint_of,
    info_of,
    open_connection,
    ready_problem,
)
from commandpilot.llm.gateway.length import Cut, Fitted, cut_middle, fit_contents
from commandpilot.llm.gateway.permission import FolderPermission, PermissionSource, check_permission
from commandpilot.llm.gateway.prompt import GATEWAY_TEXT_VERSION, Block, neutralize
from commandpilot.llm.gateway.request import (
    Answered,
    AttachmentMark,
    ConfirmedDeviceList,
    DataBlock,
    Failed,
    GatewayRequest,
    GatewayResult,
    ImagePart,
    LimitReached,
    NotSent,
    Preview,
    PreviewAttachment,
    TaskLog,
    TaskTotals,
    TextAnswered,
    TextRequest,
    TextResult,
    TruncatedData,
    Value,
    one_line,
    task_totals,
)
from commandpilot.llm.gateway.schema import FieldError
from commandpilot.llm.gateway.usage import (
    MAX_COST_YEN,
    MonthTotals,
    UnsettledError,
    UsageFileError,
    UsageStore,
    usage_file_path,
)
from commandpilot.safety.masking import KNOWN_SECRET_MARK, mask_text
from commandpilot.settings.llm_profiles import LlmProfile, LlmProfilesError, load_profiles
from commandpilot.settings.llm_limits import (
    SOURCE_CHECKED,
    DEFAULT_INPUT_LIMITS,
    DEFAULT_MAX_INPUT_CHARS,
    InputLimits,
    effective_price,
    input_limits_of,
    resolve_limit,
    tokens_reported,
)
from commandpilot.settings.llm_usage import LIMIT_TOKENS, LIMIT_YEN, LlmUsageSettings
from commandpilot.settings.secret_index import SecretIndex

MIN_SECRET_CHECK_LENGTH = 4  # 伏せ字の最後の段が部分の文字列でも置き換える長さ（safety/masking の MIN_PARTIAL_LENGTH と同じ）
MISMATCH_FIELD_LIMIT = 50  # 記録に書く「合わなかった欄」の最大の数

RESULT_FIT = "fit"
RESULT_MISFIT = "misfit"
RESULT_TRUNCATED = "truncated"
RESULT_NO_ANSWER = "no_answer"  # 送ったが、答えの文が無い（拒否など。使用量は数える）
RESULT_SEND_FAILED = "send_failed"
RESULT_TEXT = "text"  # 普通の文の入口（ask_text）の成功
TEXT_ROLES = ("system", "user", "assistant")
ATTEMPT_FIRST = "first"
ATTEMPT_REPAIR = "repair"


@dataclass(frozen=True)
class _Prepared:
    """伏せ字を当て、区切りの無害化まで済ませた、1つの依頼の材料。"""

    secrets: tuple[str, ...]
    data_notice: str
    instruction: str
    blocks: tuple[Block, ...]
    example: str | None
    fingerprint: dict[str, Any]
    # 資料の区切りの印（blocks と同じ並び。資料でない区切りは None）。原文の資料の中身には伏せ字をかけていない（REQ-72）
    marks: tuple[AttachmentMark | None, ...] = ()
    # REQ-101：一括登録の一覧（確認で見せた文）を伏せずに送る1回。真のとき、資料の区切りの中身は、長さの確認で切らない（切ると、見せた文と送る文が違ってしまう。切るなら送らない）
    exact: bool = False


@dataclass
class _Tally:
    """1つの依頼の中の、送った回数・トークン・料金の合計。"""

    calls: int = 0
    input_tokens: int | None = None
    output_tokens: int | None = None
    cost_yen: float | None = None
    usage_saved: bool = True  # 月の合計に足せたか（足せなかった分は預かってあり、足せるまで後続の送信を止める）

    def add(self, input_tokens: int | None, output_tokens: int | None, cost_yen: float | None) -> None:
        if input_tokens is not None:
            self.input_tokens = (self.input_tokens or 0) + input_tokens
        if output_tokens is not None:
            self.output_tokens = (self.output_tokens or 0) + output_tokens
        if cost_yen is not None:
            self.cost_yen = (self.cost_yen or 0.0) + cost_yen


@dataclass(frozen=True)
class _Repair:
    previous_response: str
    fields: tuple[FieldError, ...]


@dataclass(frozen=True)
class _Reply:
    """1回送って返ってきたもの（型に合うかまで確かめた後）。"""

    outcome: str  # RESULT_FIT / RESULT_MISFIT / RESULT_TRUNCATED
    text: str  # 伏せ字を当てる前の応答
    value: BaseModel | None
    fields: tuple[FieldError, ...]


@dataclass(frozen=True)
class ProfileUsage:
    """プロファイル1件の、縛り方・月の上限・今月の使用量（画面・CLI・状態の帯が表示するための要約）。"""

    profile_id: str
    kind: str  # LIMIT_YEN / LIMIT_TOKENS / LIMIT_CALLS / LIMIT_NONE
    kind_written: bool  # 縛り方を人が書いたか（偽なら既定）
    limit_value: float | int | None  # 縛り方に合う月の上限（縛らないは None）
    calls: int
    input_tokens: int
    output_tokens: int
    cost_yen: float
    tokens_known: bool  # 応答にトークン数があるか（確かめた結果、無ければ形式から推した）
    problem: str | None = None  # 選んだ縛り方が使えないときの理由の名前

    @property
    def tokens(self) -> int:
        return self.input_tokens + self.output_tokens


class Gateway:
    """LLM の関所。時計と接続の作り方は差し替えられる（テスト用）。"""

    def __init__(
        self,
        *,
        profiles_file: Path,
        data_dir: Path,
        settings: LlmUsageSettings,
        clock: Callable[[], float] = time.time,
        environ: Mapping[str, str] | None = None,
        key_loader=None,
        client_factory: ClientFactory | None = None,
        folder_permission: FolderPermission | None = None,
    ) -> None:
        self._profiles_file = profiles_file
        self._data_dir = data_dir
        self._settings = settings
        self._clock = clock
        self._environ = environ
        self._key_loader = key_loader
        self._index = SecretIndex.beside(profiles_file)  # 使うときに読んだ結果で、秘密でない控えを直す（REQ-69）
        self._client_factory = client_factory
        self._folder_permission = folder_permission
        self._store = UsageStore(usage_file_path(data_dir), clock=clock)

    # --- 呼ぶ側が使う補助 ---

    def start_notice(self, profile_id: str) -> str | None:
        """作業の始めの知らせ（料金を数えない接続のときだけ。それ以外は None）。プロファイルが読めなければ None。"""
        profile = self._load_profile(profile_id)
        return cost_notice(profile) if isinstance(profile, LlmProfile) else None

    def profile_summary(self, profile_id: str) -> tuple[str, str] | None:
        """（プロファイルの名前, 接続先）。プロファイルが読めない・無いときは None。送らない・数えない・キーは読まない。"""
        profile = self._load_profile(profile_id)
        return (profile.name, endpoint_of(profile)) if isinstance(profile, LlmProfile) else None

    def profile_info(self, profile_id: str) -> ProfileInfo | None:
        """プロファイルの情報（id・名前・形式・モデル）。プロファイルが読めない・無いときは None。送らない・数えない・キーは読まない。"""
        profile = self._load_profile(profile_id)
        return info_of(profile) if isinstance(profile, LlmProfile) else None

    def can_send(self, profile_id: str, permission: PermissionSource, *, check_key: bool = True) -> str | None:
        """このプロファイルへ送れるかだけを確かめる（REQ-57。役割ごとのプロファイルを決める前に使う）。

        許可の確かめ → プロファイルを読む → 接続を作る前の検査（モデル・送り方の決まり・単価・キー）を、送るときと同じ順に行う。
        **送らない・回数に数えない・作業記録を書かない・接続を作らない。** 送れない理由（reasons の名前）を返し、送れるなら None。
        ``check_key`` が偽のときはキーを読まない（``--dry-run`` 用。存在と許可だけを見る）。
        """
        refusal = check_permission(permission, profile_id, self._folder_permission)
        if refusal is not None:
            return refusal
        profile = self._load_profile(profile_id)
        if isinstance(profile, NotSent):
            return profile.reason
        return ready_problem(
            profile, key_loader=self._key_loader, settings=self._settings, check_key=check_key, index=self._index)

    def month_totals(self, month: str | None = None, *, profile_id: str | None = None) -> MonthTotals:
        """月ごとの合計（数えるファイルから）。profile_id があれば、そのプロファイルの合計（無ければ PC 全体）。"""
        return self._store.month_totals(month, profile_id=profile_id)

    def usage_summary(self, profile_id: str) -> ProfileUsage | None:
        """そのプロファイルの縛り方・月の上限・今月の使用量。プロファイルが読めない・無いときは None。
        送らない・数えない・キーは読まない。数えるファイルが読めないときは使用量を 0 にして返す。"""
        profile = self._load_profile(profile_id)
        if not isinstance(profile, LlmProfile):
            return None
        resolved = resolve_limit(profile, self._settings)
        try:
            totals = self._store.month_totals(profile_id=profile_id)
            calls, tokens_in, tokens_out, cost = totals.calls, totals.input_tokens, totals.output_tokens, totals.cost_yen
        except UsageFileError:
            calls, tokens_in, tokens_out, cost = 0, 0, 0, 0.0
        reported, _source = tokens_reported(profile, self._settings.profile_limit(profile.id))
        return ProfileUsage(
            profile_id, resolved.kind, resolved.written, resolved.value, calls, tokens_in, tokens_out, cost, reported,
            resolved.problem,
        )

    def _money_checked(self, conn: Connection) -> bool:
        """費用・トークンで縛るか（真のとき、送信中の印を付け、精算が済むまで次を止める）。"""
        return resolve_limit(conn.profile, self._settings).kind in (LIMIT_YEN, LIMIT_TOKENS)

    def _reserve(self, conn: Connection, usage_id: str) -> Any:
        """上限の確かめと、この1回を数える（PC 全体とプロファイルの両方）。縛り方はプロファイルごと。"""
        resolved = resolve_limit(conn.profile, self._settings)
        return self._store.reserve(
            self._settings.limits,
            check_money=resolved.kind in (LIMIT_YEN, LIMIT_TOKENS),
            usage_id=usage_id,
            profile_id=conn.profile.id,
            limit_kind=resolved.kind,
            limit_value=resolved.value,
        )

    def _settle_usage(
        self, conn: Connection, reply: Reply, usage_id: str, reserved_at: float | None = None
    ) -> tuple[float | None, bool]:
        """答えを受けたあとの、トークンと料金の精算。(料金, 月の合計に足せたか)。

        費用・トークンで縛るときは毎回。それ以外は、応答にトークン数があったときだけ。
        料金は、単価とトークン数が分かればどの縛り方でも計算する（有限でない料金は MAX_COST_YEN として数える）。
        費用・トークンで縛るのに使用量が分からなかった（トークン数が欠けた・費用なのに料金が出せない）ときは、
        その縛り方を人が選んだか、接続の確認で「トークン数が返る」と分かっていれば、その月は上限に来たとみなす
        （assume_worst。数えずに送り続けて、月の上限をすり抜けないように。ADR-0019 決定3 で人に聞く）。
        縛り方が既定で、トークン数が返ると形式から推しただけ（確認していない）のときは、推しが外れたとみて止めず、
        「分からなかった呼び出し」に数える（ADR-0019 の注記：縛り方は接続の確認で分かったことに合わせて選ぶ。
        接続の確認をすれば、返らない接続先は回数で縛る形に変わる）。
        reserved_at は予約した時刻（月の合計を、回数を数えた月と同じ月に足す）。
        足すときのどんな失敗でも、預けて「送信中」の記録を残さない（次の起動から止まり続けないように）。
        """
        cost: float | None = None
        price = effective_price(conn.profile, self._settings)
        if price is not None and reply.input_tokens is not None and reply.output_tokens is not None:
            try:
                cost = float(price.price.cost_yen(reply.input_tokens, reply.output_tokens))
            except (ArithmeticError, TypeError, ValueError):  # 桁の大きすぎる数など
                cost = MAX_COST_YEN
            if math.isnan(cost):
                cost = None
            elif not math.isfinite(cost) or cost > MAX_COST_YEN:
                cost = MAX_COST_YEN  # 数えすぎの側
        resolved = resolve_limit(conn.profile, self._settings)
        kind = resolved.kind
        money = kind in (LIMIT_YEN, LIMIT_TOKENS)
        _reported, source = tokens_reported(conn.profile, self._settings.profile_limit(conn.profile.id))
        settled_basis = resolved.written or source == SOURCE_CHECKED  # 人が選んだ・確認で分かった縛り方
        worst = (
            money
            and settled_basis
            and (reply.input_tokens is None or reply.output_tokens is None or (kind == LIMIT_YEN and cost is None))
        )
        has_tokens = reply.input_tokens is not None or reply.output_tokens is not None
        if not (money or has_tokens):
            return cost, True
        profile_id = conn.profile.id
        try:
            self._store.add_usage(
                reply.input_tokens,
                reply.output_tokens,
                cost,
                when=reserved_at,
                usage_id=usage_id,
                profile_id=profile_id,
                assume_worst=worst,
            )
        except Exception:  # noqa: BLE001 - UsageFileError のほか、どんな失敗でも預ける
            # 月の合計に足せなかった。失わずに預け、次の確認で足せるまで後続の送信を止める（usage.py の defer_usage）。
            self._store.defer_usage(
                reply.input_tokens,
                reply.output_tokens,
                cost,
                when=reserved_at,
                usage_id=usage_id,
                profile_id=profile_id,
                assume_worst=worst,
            )
            return cost, False
        return cost, True

    @staticmethod
    def task_totals(task: TaskLog) -> TaskTotals:
        """作業ごとの合計（作業記録から計算する）。"""
        return task_totals(task.read())

    # --- 本体 ---

    def ask(
        self,
        request: GatewayRequest,
        *,
        profile_id: str,
        permission: PermissionSource,
        task: TaskLog,
    ) -> GatewayResult:
        return self._ask(request, profile_id=profile_id, permission=permission, task=task, exact=False)

    def ask_device_list_unmasked(
        self,
        request: GatewayRequest,
        *,
        confirmed: ConfirmedDeviceList,
        profile_id: str,
        permission: PermissionSource,
        task: TaskLog,
    ) -> GatewayResult:
        """**一括登録（部品 device_list）が、機器の一覧を伏せずに送る1回だけの口**（REQ-101。ADR-0046 決定3・4 の変更。決定者 2026-12-06）。

        一覧の形はさまざまで、パスワード・ユーザー名を見つけきれないので、見つけて消す・伏せる作りをやめ、人が確認の画面で全文を見て、送るかを決める。
        そのため、次を**全部**確かめて、外れたら送らない（``device_list_not_confirmed``）：
        - 部品の名前が ``device_list`` であること
        - 資料の印の付いた区切りがちょうど1つあり、その中身が ``confirmed.text``（確認の画面で見せた文）と同じで、区切りの印の無害化をかけても変わらないこと
        - 画像（REQ-102）：``confirmed.image_sha256`` があれば、依頼の画像がちょうど1枚で、その SHA-256 が3か所（確認した値・画像が持つ値・バイト列から計算し直した値）で同じこと。
          無ければ、依頼に画像が1枚も無いこと
        送るときは、その1つの区切りの中身にだけ、伏せ字（既知の秘密 ``KNOWN_SECRET_MARK`` の段も）と最後の漏れの確かめをかけない。依頼の文・フォルダの一覧・直してほしいこと・
        利用者の答え・指示文・区切りの名前は、今までどおり伏せる。一覧の区切りは、長さの確認で切らない（切るなら ``too_long`` で送らない）。
        作業記録には、一覧の名前・文字数・SHA-256 だけを書く（中身は書かない）。LLM の答えの記録は、今までどおり伏せ字をかけた写し。
        許可・プロファイル・接続・上限・回数・型の直し・記録の流れは ``ask`` と同じ（同じ処理を通る）。ほかの入口は、この口を呼ばない。
        """
        exact_request = _confirmed_request(request, confirmed)
        if exact_request is None:
            return NotSent(reasons.DEVICE_LIST_NOT_CONFIRMED)
        return self._ask(exact_request, profile_id=profile_id, permission=permission, task=task, exact=True)

    def _ask(
        self,
        request: GatewayRequest,
        *,
        profile_id: str,
        permission: PermissionSource,
        task: TaskLog,
        exact: bool,
    ) -> GatewayResult:
        # 1. 送ってよいかの確認
        refusal = check_permission(permission, profile_id, self._folder_permission)
        if refusal is not None:
            return NotSent(refusal)
        profile = self._load_profile(profile_id)
        if isinstance(profile, NotSent):
            return profile
        opened = open_connection(
            profile,
            environ=self._environ,
            key_loader=self._key_loader,
            index=self._index,
            client_factory=self._client_factory,
            settings=self._settings,
        )
        if isinstance(opened, Refused):
            return NotSent(opened.reason, profile=info_of(profile))
        conn = opened

        # 画像を送れない形式（CLI の2形式・custom-http-json）へは、送らずに断る（REQ-72）
        if request.images and not conn.traits.images:
            return NotSent(reasons.IMAGES_NOT_SUPPORTED, profile=conn.info)

        # 2・3. 伏せ字と区切り
        prepared = self._prepare(request, conn)
        if exact:
            prepared = replace(prepared, exact=True)
        tally = _Tally()

        first = self._round(request, conn, prepared, task, tally, repair=None)
        if not isinstance(first, _Reply):
            return first
        if first.outcome == RESULT_FIT:
            return self._answered(first, tally, task, conn, repaired=False)
        if first.outcome == RESULT_TRUNCATED:
            return Failed(
                reasons.TRUNCATED, raw_response=self._masked(first.text, prepared), calls=tally.calls, profile=conn.info
            )
        if first.outcome == RESULT_NO_ANSWER:  # 答えの文が無い（拒否など）。直させても変わらないので直させない
            return Failed(reasons.BAD_RESPONSE, calls=tally.calls, profile=conn.info)

        # 6. 型に合わない → 1回だけ直させる
        second = self._round(
            request, conn, prepared, task, tally, repair=_Repair(first.text, first.fields)
        )
        if not isinstance(second, _Reply):
            if isinstance(second, LimitReached):  # 直しの途中で上限に来た
                return LimitReached(
                    second.limit,
                    second.value,
                    second.current,
                    during_repair=True,
                    first_misfit=self._masked_fields(first.fields, prepared),
                    profile=conn.info,
                )
            if isinstance(second, NotSent):  # 1回目は送ってある。直しの送信だけを送らなかった（長すぎるなど）
                return replace(second, calls=1)
            return second
        if second.outcome == RESULT_FIT:
            return self._answered(second, tally, task, conn, repaired=True)
        if second.outcome == RESULT_TRUNCATED:
            return Failed(
                reasons.TRUNCATED,
                raw_response=self._masked(second.text, prepared),
                first_response=self._masked(first.text, prepared),
                calls=tally.calls,
                profile=conn.info,
            )
        if second.outcome == RESULT_NO_ANSWER:
            return Failed(
                reasons.BAD_RESPONSE,
                first_response=self._masked(first.text, prepared),
                calls=tally.calls,
                profile=conn.info,
            )
        return Failed(
            reasons.SCHEMA_MISMATCH,
            fields=self._masked_fields(second.fields, prepared),
            raw_response=self._masked(second.text, prepared),
            first_response=self._masked(first.text, prepared),
            calls=tally.calls,
            profile=conn.info,
        )

    def ask_text(
        self,
        request: TextRequest,
        *,
        profile_id: str,
        permission: PermissionSource,
        task: TaskLog,
    ) -> TextResult:
        """普通の文を返す入口（部品が自分で作った messages を通す。音声入力の直しなど）。

        順番は ``ask`` と同じ：許可の確認 → プロファイルと接続 → 伏せ字（文ごと）→ 長さの確認（切らない）→ 秘密が残っていないか →
        作業ごと・PC 全体の上限の数え上げと「部品を呼んだ」の記録（同じロックの中）→ 送る → 「部品が答えた」の記録 → 料金。
        型の確認・型の直しの再送はしない。長さの上限で切れた返事・文の無い返事は失敗にする。
        返事の文は、伏せ字を当てた後のものを返す。API の3形式は役割を保って送り、CLI の2形式・custom-http-json は
        文を空行でつないだ1つの文にして送る。
        """
        refusal = check_permission(permission, profile_id, self._folder_permission)
        if refusal is not None:
            return NotSent(refusal)
        profile = self._load_profile(profile_id)
        if isinstance(profile, NotSent):
            return profile
        opened = open_connection(
            profile,
            environ=self._environ,
            key_loader=self._key_loader,
            index=self._index,
            client_factory=self._client_factory,
            settings=self._settings,
        )
        if isinstance(opened, Refused):
            return NotSent(opened.reason, profile=info_of(profile))
        conn = opened

        if not request.messages or any(
            role not in TEXT_ROLES or not isinstance(content, str) for role, content in request.messages
        ):
            return NotSent(reasons.BAD_REQUEST, profile=conn.info)

        # 伏せ字：文ごとに1つずつ（役割は system・user・assistant のどれかに決めてあるので、当てない）
        secrets = tuple(s for s in (*request.known_secrets, conn.api_key) if s)
        fingerprint: dict[str, Any] = {}

        def mask(text: str) -> str:
            masked = mask_text(text, secrets)
            fingerprint.update({"digest": masked.fingerprint.digest, "count": masked.fingerprint.count})
            return masked.text

        messages = [{"role": role, "content": mask(content)} for role, content in request.messages]
        joined = "\n\n".join(item["content"] for item in messages)
        prepared = _Prepared(secrets, "", "", (), None, fingerprint)

        # 長さの確認（切らない。超えたら送らない）と、秘密が残っていないかの確認
        if sum(len(item["content"]) for item in messages) > input_limits_of(conn.profile, self._settings).max_chars:
            return NotSent(reasons.TOO_LONG, profile=conn.info)
        if any(_leaks_secret(item["content"], prepared) for item in messages):
            return NotSent(reasons.SECRET_REMAINS, profile=conn.info)

        tally = _Tally()
        usage_id = uuid.uuid4().hex
        with task.exclusive():
            called = sum(1 for r in task.read() if r.get("type") == "part_called")
            per_task = self._settings.limits.per_task
            if called >= per_task:
                return LimitReached(reasons.LIMIT_PER_TASK, per_task, called, profile=conn.info)
            reserved_at = self._clock()
            try:
                hit = self._reserve(conn, usage_id)
            except UnsettledError as exc:
                return NotSent(reasons.SETTLEMENT_PENDING, detail=str(exc), profile=conn.info)
            except UsageFileError as exc:
                return NotSent(reasons.USAGE_FILE_BROKEN, detail=str(exc), profile=conn.info)
            if hit is not None:
                return LimitReached(hit.limit, hit.value, hit.current, profile=conn.info)

            call_index = called + 1
            tally.calls += 1
            with self._release_on_error(conn, usage_id):
                task.append(
                    "part_called",
                    {
                        "call_index": call_index,
                        "attempt": ATTEMPT_FIRST,
                        "part": {"name": request.part_name, "version": request.part_version},
                        "fragment_version": None,
                        "purpose": request.purpose,
                        "prompt_version": request.prompt_version,
                        "requested_temperature": request.temperature,
                        "requested_max_tokens": request.max_tokens,
                        "model": conn.client.model_name,
                        "profile": {"id": conn.info.id, "name": conn.info.name},
                        "role": request.role,
                        "endpoint": mask_text(endpoint_of(conn.profile), secrets).text,
                        "api_format": conn.info.api_format,
                        "gateway_text_version": GATEWAY_TEXT_VERSION,
                        "masking_fingerprint": fingerprint,
                        "prompt": joined,
                        "message_roles": [item["role"] for item in messages],
                        "truncated_data": [],
                    },
                )

        # 送る：API の3形式は役割を保つ。CLI の2形式・custom-http-json（と、口を持たない接続）はつないだ1つの文
        error: LLMError | None = None
        unexpected = False
        try:
            send = getattr(conn.client, "ask_messages", None)
            if conn.traits.typed_api and send is not None:
                reply = send(messages)
            else:
                reply = conn.client.ask_typed(joined, None)
        except LLMError as exc:
            error = exc
        except Exception:  # noqa: BLE001 - 部品の決まりの外の例外も、「送信中」の記録を残さない
            unexpected = True
        except BaseException:  # Ctrl+C など：記録を外してから、そのまま出す
            self._release_quietly(conn, usage_id)
            raise
        if unexpected:
            error = LLMResponseError()  # 送れたか分からない：「送ったが失敗」に数える（結果不明を成功にしない）
        if error is not None:
            self._release(conn, usage_id)
            failure = classify_error(error)
            task.append(
                "part_answered",
                {
                    "call_index": call_index,
                    "result": RESULT_SEND_FAILED,
                    "response": None,
                    "input_tokens": None,
                    "output_tokens": None,
                    "finish_reason": None,
                    "cost_yen": None,
                    "misfit_fields": [],
                    "failure": {"kind": failure.reason, "status_code": failure.status_code},
                },
            )
            if not failure.sent:
                return NotSent(failure.reason, profile=conn.info)
            return Failed(
                failure.reason,
                status_code=failure.status_code,
                retry_after=failure.retry_after,
                calls=tally.calls,
                profile=conn.info,
            )

        reply = _sane_tokens(reply)
        cost, saved = self._settle_usage(conn, reply, usage_id, reserved_at)
        tally.add(reply.input_tokens, reply.output_tokens, cost)
        tally.usage_saved = saved

        if reply.truncated is True:
            outcome = RESULT_TRUNCATED
        elif not reply.has_text:
            outcome = RESULT_NO_ANSWER
        else:
            outcome = RESULT_TEXT
        answer = mask_response(reply.text, secrets)
        task.append(
            "part_answered",
            {
                "call_index": call_index,
                "result": outcome,
                "response": answer,
                "input_tokens": reply.input_tokens,
                "output_tokens": reply.output_tokens,
                "finish_reason": None
                if reply.finish_reason is None
                else mask_text(reply.finish_reason.replace("\n", " "), secrets).text,
                "cost_yen": cost,
                "usage_saved": saved,
                "misfit_fields": [],
                "failure": None,
            },
        )
        if outcome == RESULT_TRUNCATED:
            return Failed(reasons.TRUNCATED, raw_response=answer, calls=tally.calls, profile=conn.info)
        if outcome == RESULT_NO_ANSWER:
            return Failed(reasons.BAD_RESPONSE, calls=tally.calls, profile=conn.info)
        return TextAnswered(
            text=answer,
            input_tokens=tally.input_tokens,
            output_tokens=tally.output_tokens,
            cost_yen=tally.cost_yen,
            calls=tally.calls,
            task_calls=sum(1 for r in task.read() if r.get("type") == "part_called"),
            profile=conn.info,
            usage_recorded=saved,
        )

    # --- 内側 ---

    def _load_profile(self, profile_id: str) -> LlmProfile | NotSent:
        try:
            profiles = load_profiles(self._profiles_file)
        except LlmProfilesError as exc:
            return NotSent(reasons.PROFILES_INVALID, detail=str(exc))
        if profiles is None:
            return NotSent(reasons.PROFILES_MISSING)
        profile = profiles.get(profile_id)
        if profile is None:
            return NotSent(reasons.PROFILE_NOT_FOUND)
        return profile

    def _prepare(self, request: GatewayRequest, conn: Connection) -> _Prepared:
        """送る文の全部に、区切りの印を付ける前に1つずつ伏せ字を当てる。区切りの中の区切りの印は無害にする。"""
        secrets = tuple(s for s in (*request.known_secrets, conn.api_key) if s)
        return _prepare_request(request, secrets, typed_api=conn.traits.typed_api)

    def _masked(self, text: str, prepared: _Prepared) -> str:
        """LLM の応答に伏せ字を当てる（記録・失敗の結果・直しの依頼に入れる前）。応答が JSON なら、文字の値を1つずつ当てる。"""
        return mask_response(text, prepared.secrets)

    def _masked_fields(self, fields: tuple[FieldError, ...], prepared: _Prepared) -> tuple[FieldError, ...]:
        return tuple(
            FieldError(self._masked_line(f.location, prepared), self._masked_line(f.reason, prepared))
            for f in fields[:MISMATCH_FIELD_LIMIT]
        )

    def _masked_line(self, text: str, prepared: _Prepared) -> str:
        return mask_text(text.replace("\n", " "), prepared.secrets).text

    def _round(
        self,
        request: GatewayRequest,
        conn: Connection,
        prepared: _Prepared,
        task: TaskLog,
        tally: _Tally,
        *,
        repair: _Repair | None,
    ) -> _Reply | GatewayResult:
        """1回分：区切り → 長さ → 数え上げ → 記録 → 送る → 記録 → 型の確認。"""
        blocks = list(prepared.blocks)
        repair_text: str | None = None
        if repair is not None:
            # 前回の応答も、合わなかった欄・理由（応答の中の欄名に由来する文が入る）も、信用しないデータ。区切りの中に入れる
            previous = self._masked(repair.previous_response, prepared)
            blocks.append(Block(prompt_mod.PREVIOUS_RESPONSE_SOURCE, neutralize(previous)))
            fields = [f.as_pair() for f in self._masked_fields(repair.fields, prepared)]
            misfit = mask_text(prompt_mod.misfit_lines(fields), prepared.secrets).text
            blocks.append(Block(prompt_mod.MISFIT_SOURCE, neutralize(misfit)))
            repair_text = mask_text(prompt_mod.REPAIR_NOTICE, prepared.secrets).text

        # 4. 長さの確認・文の組み立て・秘密が残っていないかの確認（送らずに見るだけの口 preview_request と同じ処理）
        composed = _compose(
            request,
            prepared,
            blocks,
            repair_text,
            typed_api=conn.traits.typed_api,
            limits=input_limits_of(conn.profile, self._settings),
            images=request.images,
        )
        if isinstance(composed, str):
            return NotSent(composed, profile=conn.info)
        text, shape, fitted = composed.text, composed.shape, composed.fitted
        if prepared.exact and any(prepared.marks[cut.index] is not None for cut in fitted.cuts if cut.index < len(prepared.marks)):
            return NotSent(reasons.TOO_LONG, profile=conn.info)  # REQ-101：一覧の区切りを切ると、確認で見せた文と送る文が違う。切らずに送らない

        # 5. 呼び出しの数え上げ（作業ごと → PC 全体・月の上限額）と、7. 記録（部品を呼んだ）。
        # 作業ごとの回数を読んでから「部品を呼んだ」を追記するまでを、その作業の記録のロックの中で一体にする
        # （同じ作業へ同時に呼んでも、上限を超えず、呼び出し番号も重ならない）
        usage_id = uuid.uuid4().hex  # この呼び出しの印。「送信中」の記録・月の合計への加算・預け直しで同じ印を使い、二重には足さない
        with task.exclusive():
            called = sum(1 for r in task.read() if r.get("type") == "part_called")
            per_task = self._settings.limits.per_task
            if called >= per_task:
                return LimitReached(reasons.LIMIT_PER_TASK, per_task, called, profile=conn.info)
            reserved_at = self._clock()
            try:
                hit = self._reserve(conn, usage_id)
            except UnsettledError as exc:
                return NotSent(reasons.SETTLEMENT_PENDING, detail=str(exc), profile=conn.info)
            except UsageFileError as exc:
                return NotSent(reasons.USAGE_FILE_BROKEN, detail=str(exc), profile=conn.info)
            if hit is not None:
                return LimitReached(hit.limit, hit.value, hit.current, profile=conn.info)

            call_index = called + 1
            tally.calls += 1
            with self._release_on_error(conn, usage_id):
                called_record: dict[str, Any] = {
                    "call_index": call_index,
                    "attempt": ATTEMPT_REPAIR if repair is not None else ATTEMPT_FIRST,
                    "part": {"name": request.part_name, "version": request.part_version},
                    "fragment_version": request.fragment_version,
                    "model": conn.client.model_name,
                    "profile": {"id": conn.info.id, "name": conn.info.name},
                    "role": request.role,
                    # 接続先（ADR-0018 決定5）。キーなどの既知の秘密は伏せ字にしてから書く
                    "endpoint": mask_text(endpoint_of(conn.profile), prepared.secrets).text,
                    "api_format": conn.info.api_format,
                    "gateway_text_version": GATEWAY_TEXT_VERSION,
                    "masking_fingerprint": prepared.fingerprint,
                    # 資料の中身は書かない（名前・文字数・SHA-256 に置き換えた文）。REQ-72
                    "prompt": composed.record_text,
                    "truncated_data": [
                        {"source": blocks[cut.index].source, "omitted_lines": cut.omitted_lines} for cut in fitted.cuts
                    ],
                }
                if composed.attachments:
                    called_record["attachments"] = [
                        {"name": a.name, "chars": a.chars, "sha256": a.sha256, "raw": a.raw} for a in composed.attachments
                    ]
                if request.images:  # 画像は、枚数と SHA-256 だけ。中身も元の名前も書かない
                    called_record["images"] = {
                        "count": len(request.images),
                        "sha256": [image.sha256 for image in request.images],
                    }
                task.append("part_called", called_record)

        # 6. 送る（型を渡せる形式は型を渡す。それ以外は例が指示文に入っている）
        error: LLMError | None = None
        unexpected = False
        try:
            if request.images:  # 画像があるときだけ images を渡す（画像の無い呼び出しは今までどおり）
                reply = conn.client.ask_typed(
                    text, shape, images=tuple(ImageInput(image.mime, image.data) for image in request.images)
                )
            else:
                reply = conn.client.ask_typed(text, shape)
        except LLMError as exc:
            error = exc
        except Exception:  # noqa: BLE001 - 部品の決まりの外の例外も、「送信中」の記録を残さない
            unexpected = True
        except BaseException:  # Ctrl+C など：記録を外してから、そのまま出す
            self._release_quietly(conn, usage_id)
            raise
        if unexpected:
            error = LLMResponseError()  # 送れたか分からない：「送ったが失敗」に数える（結果不明を成功にしない）
        if error is not None:
            self._release(conn, usage_id)  # 答えが無いので金額は無い。「送信中」の記録を外す
            failure = classify_error(error)
            task.append(
                "part_answered",
                {
                    "call_index": call_index,
                    "result": RESULT_SEND_FAILED,
                    "response": None,
                    "input_tokens": None,
                    "output_tokens": None,
                    "finish_reason": None,
                    "cost_yen": None,
                    "misfit_fields": [],
                    "failure": {"kind": failure.reason, "status_code": failure.status_code},
                },
            )
            if not failure.sent:
                return NotSent(failure.reason, profile=conn.info)
            return Failed(
                failure.reason,
                status_code=failure.status_code,
                retry_after=failure.retry_after,
                calls=tally.calls,
                profile=conn.info,
            )

        return self._read_reply(request, conn, prepared, task, tally, call_index, reply, usage_id, reserved_at)

    def _release(self, conn: Connection, usage_id: str) -> None:
        """料金を数える形式の「送信中」の記録を、金額を足さずに外す。外せなければ預ける（足せるまで後続の送信を止める）。"""
        if not self._money_checked(conn):  # 送信中の印を付けたときだけ外す
            return
        try:
            self._store.release(usage_id)
        except UsageFileError:
            self._store.defer_usage(None, None, None, usage_id=usage_id, release=True)

    def _release_quietly(self, conn: Connection, usage_id: str) -> None:
        """_release と同じ。外せなくても例外を出さない（元の例外を優先するとき）。"""
        try:
            self._release(conn, usage_id)
        except Exception:  # noqa: BLE001 - 外せなくても、元の例外を優先する
            pass

    @contextmanager
    def _release_on_error(self, conn: Connection, usage_id: str) -> Iterator[None]:
        """送る前に失敗（記録を書けないなど）したとき、予約した「送信中」の記録を外してから、例外をそのまま出す。"""
        try:
            yield
        except BaseException:
            self._release_quietly(conn, usage_id)
            raise

    def _read_reply(
        self,
        request: GatewayRequest,
        conn: Connection,
        prepared: _Prepared,
        task: TaskLog,
        tally: _Tally,
        call_index: int,
        reply: Reply,
        usage_id: str,
        reserved_at: float | None = None,
    ) -> _Reply:
        # 8. トークンと料金の目安（足せなかった分は預け、次の確認で足せるまで後続の送信を止める。この回の答えは使う。
        # 作業記録には「保存できなかった」と残す）
        reply = _sane_tokens(reply)
        cost, saved = self._settle_usage(conn, reply, usage_id, reserved_at)
        tally.add(reply.input_tokens, reply.output_tokens, cost)
        tally.usage_saved = tally.usage_saved and saved

        # 6. 型の確認
        value: BaseModel | None = None
        fields: tuple[FieldError, ...] = ()
        if reply.truncated is True:
            outcome = RESULT_TRUNCATED
        elif not reply.has_text:
            outcome = RESULT_NO_ANSWER  # 答えの文が無い（拒否など）。使用量は上で数えてある
        else:
            body = reply.text if conn.traits.typed_api else schema.strip_fence(reply.text)
            value, fields = schema.check_reply(request.reply_model, body)
            outcome = RESULT_FIT if value is not None else RESULT_MISFIT

        task.append(
            "part_answered",
            {
                "call_index": call_index,
                "result": outcome,
                "response": self._masked(reply.text, prepared),
                "input_tokens": reply.input_tokens,
                "output_tokens": reply.output_tokens,
                # 終わりの理由は接続先から届いた任意の文字なので、応答の本文と同じく伏せ字を当てて書く
                "finish_reason": None
                if reply.finish_reason is None
                else self._masked_line(reply.finish_reason, prepared),
                "cost_yen": cost,
                "usage_saved": saved,
                "misfit_fields": [
                    {"field": f.location, "reason": f.reason} for f in self._masked_fields(fields, prepared)
                ],
                "failure": None,
            },
        )
        return _Reply(outcome, reply.text, value, fields)

    def _answered(self, reply: _Reply, tally: _Tally, task: TaskLog, conn: Connection, *, repaired: bool) -> Answered:
        assert reply.value is not None
        called = sum(1 for r in task.read() if r.get("type") == "part_called")
        return Answered(
            value=reply.value,
            text=reply.text,
            input_tokens=tally.input_tokens,
            output_tokens=tally.output_tokens,
            cost_yen=tally.cost_yen,
            calls=tally.calls,
            task_calls=called,
            repaired=repaired,
            profile=conn.info,
            usage_recorded=tally.usage_saved,
        )


def _sane_tokens(reply: Reply) -> Reply:
    """接続が返したトークン数のうち、0以上 MAX_TOKENS_PER_CALL 以下の整数でないものを「分からない」（None）にする
    （桁の大きすぎる数で、料金の計算・作業記録・数えるファイルが壊れないように。接続の部品の読み方 reply._count と同じ決まり）。"""

    def sane(value: object) -> int | None:
        if isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= MAX_TOKENS_PER_CALL:
            return value
        return None

    tokens_in, tokens_out = sane(reply.input_tokens), sane(reply.output_tokens)
    if (tokens_in, tokens_out) == (reply.input_tokens, reply.output_tokens):
        return reply
    return replace(reply, input_tokens=tokens_in, output_tokens=tokens_out)


# JSON の文字列のかたまり（" から " まで。\ の次の1文字は中身。末尾の1つだけの \ も中身）。
# 閉じる " が無いまま終わった（途中で切れた）ものも拾う
_STRING_LITERAL = re.compile(r'"((?:[^"\\]|\\.?)*)("|\Z)', re.DOTALL)
# \ の表記（サロゲートペアの \uXXXX\uXXXX・\uXXXX・\ と1文字・末尾の \）
_ESCAPE = re.compile(r"\\u[dD][89abAB][0-9a-fA-F]{2}\\u[dD][c-fC-F][0-9a-fA-F]{2}|\\u[0-9a-fA-F]{4}|\\.|\\\Z", re.DOTALL)
_SIMPLE_ESCAPES = {'"': '"', "\\": "\\", "/": "/", "b": "\b", "f": "\f", "n": "\n", "r": "\r", "t": "\t"}


def _unescape(inner: str) -> str:
    """文字列の中身の \\ の表記を、文字に戻す。1つずつ見るので、正しい表記と正しくない表記が混ざっていても、正しいものは戻る。
    正しくない表記（\\q・末尾の \\・対の無い \\uD800 など）は、そのままの文字として残す。"""

    def one(match: re.Match[str]) -> str:
        escape = match.group(0)
        if len(escape) == 12:  # サロゲートペア
            high, low = int(escape[2:6], 16), int(escape[8:12], 16)
            return chr(0x10000 + ((high - 0xD800) << 10) + (low - 0xDC00))
        if len(escape) == 6:  # \uXXXX
            code = int(escape[2:], 16)
            return escape if 0xD800 <= code <= 0xDFFF else chr(code)
        if len(escape) == 2 and escape[1] in _SIMPLE_ESCAPES:
            return _SIMPLE_ESCAPES[escape[1]]
        return escape

    return _ESCAPE.sub(one, inner)


def mask_response(text: str, secrets: tuple[str, ...]) -> str:
    """LLM の応答の文に伏せ字を当てる。JSON として読めるかどうかに頼らない。

    全文に当てるだけでは、JSON の文字列の中ほどにある ``API_KEY=値`` のような、行頭から探す規則の形が当たらず、秘密が残る。
    そこで、文の中の「" から " まで」の文字列のかたまりを、1つずつ（欄の名前・最上位の文字列・同じ名前で上書きされる前の値・
    閉じる " が無いまま切れた最後のかたまりも）、中身（\\ の表記を戻した文字）に伏せ字を当てて書き直す。
    末尾カンマ・途中切断・コードの囲みなど、JSON として読めない応答も同じ。変わったかたまりが無ければ、
    従来どおり全文に当てた文をそのまま返す（応答の書式を変えない）。変わったときは、書き直した文の全文にもう一度当てる。
    """

    def mask_literal(match: re.Match[str]) -> str:
        inner, close = match.group(1), match.group(2)
        value = _unescape(inner)
        masked = mask_text(value, secrets).text
        if masked == value:
            return match.group(0)
        encoded = json.dumps(masked, ensure_ascii=False)
        return encoded if close else encoded[:-1]

    rewritten = _STRING_LITERAL.sub(mask_literal, text)
    whole = mask_text(text, secrets).text
    if rewritten == text:
        return whole
    return mask_text(rewritten, secrets).text


def _confirmed_request(request: GatewayRequest, confirmed: ConfirmedDeviceList) -> GatewayRequest | None:
    """一括登録の一覧を、伏せずに送ってよい形か確かめ、一覧の区切りの印を「原文」にした依頼を返す（外れたら None）。
    部品の名前が device_list・資料の印の付いた区切りがちょうど1つ・その中身が確認した文と同じ（区切りの印の無害化で変わらない）・整形の文を持たないこと。"""
    if request.part_name != "device_list":
        return None
    marked = [index for index, block in enumerate(request.data) if block.attachment is not None]
    if len(marked) != 1:
        return None
    index = marked[0]
    block = request.data[index]
    assert block.attachment is not None
    if block.pieces is not None or block.content != confirmed.text or neutralize(confirmed.text) != confirmed.text:
        return None
    if confirmed.image_sha256:  # REQ-102：確認で見せた画像と同じ1枚だけ（印・画像が持つ値・バイト列から計算し直した値が、すべて同じ）
        if len(request.images) != 1:
            return None
        image = request.images[0]
        if not (image.sha256 == confirmed.image_sha256 == hashlib.sha256(image.data).hexdigest()):
            return None
    elif request.images:  # 画像を確認していないのに、画像が付いている
        return None
    data = list(request.data)
    data[index] = replace(block, attachment=replace(block.attachment, raw=True))
    return replace(request, data=tuple(data))


def _prepare_request(request: GatewayRequest, secrets: tuple[str, ...], *, typed_api: bool) -> _Prepared:
    """送る文の全部（指示文・データ・出どころの名前・関所が足す決まった文と例）に、区切りの印を付ける前に1つずつ伏せ字を当てる。

    本物の送信（Gateway.ask）と、送らずに見るだけの口（preview_request）が、同じこの処理を通る。
    """
    fingerprint: dict[str, Any] = {}

    def mask(text: str) -> str:
        masked = mask_text(text, secrets)
        fingerprint.update({"digest": masked.fingerprint.digest, "count": masked.fingerprint.count})
        return masked.text

    instruction = mask(request.instruction)
    data_notice = mask(prompt_mod.DATA_NOTICE)  # 関所が足す決まった文にも伏せ字を当てる（区切りの印は含まない）

    def mask_content(block: DataBlock) -> str:
        if block.attachment is not None and block.attachment.raw:
            # 利用者が「原文を送る」を選んだ資料の中身だけは、伏せ字をかけない（REQ-72、ADR-0037 決定3）。
            # 区切りの印の無害化（neutralize）は、このあと原文にもかかる。区切りの名前（source）には伏せ字をかける
            return block.content
        if block.pieces is None:
            return mask(block.content)
        # 整形の文は部品が決めた固定の文字。値は、整形の文を付ける前の形で1つずつ伏せ字にかける（行頭から探す規則が外れないように）
        return "".join(mask_value(piece) if isinstance(piece, Value) else piece for piece in block.pieces)

    def mask_value(value: Value) -> str:
        # 改行を含む元の文に伏せ字をかけてから、1行にそろえる（先に1行にすると、行頭から探す規則が外れて秘密が残る）
        if not value.parts:
            return one_line(mask(value.text))
        # 「項目名: 値」の形：まず部分（項目名・値）を単独で全行かけ（値の行頭の形を見つけるため）、
        # そのつなぎ直した文に、もう一度かける（項目名が秘密語のときに行を伏せるため）。
        # 一部が伏せられたことを「検査済み」にはしない（先頭の行が残り、後ろの行だけ伏せられる形を防ぐ）。
        # 2回目は伏せ字の後の文にかけるので、伏せる量が減ることはない
        joined = value.joiner.join(mask(part) for part in value.parts)
        return one_line(mask(joined))

    blocks = tuple(Block(mask(block.source), neutralize(mask_content(block))) for block in request.data)
    example = None
    if not typed_api:
        example = mask(f"{prompt_mod.EXAMPLE_NOTICE}\n{schema.example_json(request.reply_model)}")
    marks = tuple(block.attachment for block in request.data)
    return _Prepared(secrets, data_notice, instruction, blocks, example, fingerprint, marks)


@dataclass(frozen=True)
class _Composed:
    """長さの確認まで済んだ、送る文。shape は型を渡す形式のときに渡す型。fitted は切ったデータの記録。

    record_text は作業記録に書く文（資料の中身を名前・文字数・SHA-256 に置き換えたもの）。attachments は文に入った資料
    （切った後の文字数と SHA-256）。image_tokens は画像の見積もり（入力の上限から先に引いた分）。
    """

    text: str
    shape: ReplyShape | None
    fitted: Fitted
    record_text: str = ""
    attachments: tuple[PreviewAttachment, ...] = ()
    image_tokens: int = 0


def _record_placeholder(source: str, content: str) -> str:
    """資料の中身の代わりに記録へ書く文。名前・文字数・SHA-256 だけ（中身は記録しない）。"""
    digest = hashlib.sha256(content.encode("utf-8")).hexdigest()
    return f"［{source}・{len(content)}文字・SHA-256 {digest}（中身は記録しない）］"


def _compose(
    request: GatewayRequest,
    prepared: _Prepared,
    blocks: list[Block],
    repair_text: str | None,
    *,
    typed_api: bool,
    limits: InputLimits = DEFAULT_INPUT_LIMITS,
    images: tuple[ImagePart, ...] = (),
) -> _Composed | str:
    """長さの確認（切る）→ 文の組み立て → 秘密が残っていないかの確認。だめなら理由（reasons の名前）を返す。

    limits は1回の入力の上限と、切るときに残す先頭・末尾（既定は今の 60,000・4,000・8,000。REQ-62 でプロファイルごとに決まる）。
    images があれば、その見積もりのトークン（1トークン＝1文字）を、全体の長さの確認の前に入力の上限から引く（REQ-72）。
    画像には伏せ字をかけない（文字ではないので中を見られない）。

    資料の区切り（DataBlock.attachment）は、作業記録に書く文では中身を名前・文字数・SHA-256 に置き換える。
    最後の漏れの確かめ（既知の秘密の語の検査）は、「原文を送る」を選んだ資料の中身には当てない（そのほかの全部に当てる）。
    """

    def build(contents: list[str]) -> str:
        return prompt_mod.assemble(
            prepared.instruction,
            [Block(b.source, c) for b, c in zip(blocks, contents, strict=True)],
            data_notice=prepared.data_notice,
            repair=repair_text,
            example=prepared.example,
        )

    # データごとの上限（DataBlock.cut_over）：伏せ字を当てた後の中身を切る。全体の長さの確認より先に行う
    contents = [b.content for b in blocks]
    early_cuts: list[Cut] = []
    for index, data in enumerate(request.data):
        # 部品が決めた「この長さを超えたら切る」値は、上限 ÷ 60,000 の比で同じように伸び縮みさせる
        cut_over = None if data.cut_over is None else data.cut_over * limits.max_chars // DEFAULT_MAX_INPUT_CHARS
        if cut_over is not None and len(contents[index]) > cut_over:
            result = cut_middle(contents[index], limits.head_chars, limits.tail_chars)
            if result is not None:
                new, omitted_lines = result
                early_cuts.append(Cut(index, omitted_lines, len(contents[index]), len(new)))
                contents[index] = new
    image_tokens = total_image_tokens((image.width, image.height) for image in images)
    fit_limit = limits.max_chars - image_tokens
    if fit_limit <= 0:
        return reasons.TOO_LONG
    fitted = fit_contents(
        contents, lambda current: len(build(current)), fit_limit, limits.head_chars, limits.tail_chars
    )
    fitted = replace(fitted, cuts=[*early_cuts, *fitted.cuts])
    if not fitted.fits:
        return reasons.TOO_LONG
    text = build(fitted.contents)

    # 資料の区切りの印と、記録に書く文・漏れの確かめの文（資料の置き換え）
    marks = list(prepared.marks) + [None] * (len(blocks) - len(prepared.marks))
    record_contents = list(fitted.contents)
    check_contents = list(fitted.contents)
    attachments: list[PreviewAttachment] = []
    for index, mark in enumerate(marks):
        if mark is None:
            continue
        content = fitted.contents[index]
        placeholder = _record_placeholder(blocks[index].source, content)
        record_contents[index] = placeholder
        if mark.raw:
            check_contents[index] = placeholder  # 原文の資料の中身は、既知の秘密の語の検査に当てない
        attachments.append(
            PreviewAttachment(mark.name, len(content), hashlib.sha256(content.encode("utf-8")).hexdigest(), mark.raw)
        )
    record_text = build(record_contents) if attachments else text
    check_text = build(check_contents) if attachments else text

    # 念のための網：組み立てた後にも、既知の秘密の語が残っていないか（原文の資料の中身を除く）
    if _leaks_secret(prompt_mod.without_tags(check_text), prepared):
        return reasons.SECRET_REMAINS

    # 型を渡す形式は、API へ渡す型定義（欄の説明などの文章）も送る文の一部。同じ網にかける
    shape = ReplyShape(schema.api_schema(request.reply_model)) if typed_api else None
    if shape is not None and _schema_leaks(shape, prepared):
        return reasons.SECRET_REMAINS
    return _Composed(text, shape, fitted, record_text, tuple(attachments), image_tokens)


def preview_request(
    request: GatewayRequest,
    *,
    typed_api: bool,
    limits: InputLimits = DEFAULT_INPUT_LIMITS,
    images_supported: bool = True,
) -> Preview | NotSent:
    """送らずに、送る中身だけを組み立てる（``part run --dry-run`` 用）。

    伏せ字・区切り・区切りの印の無害化・長さの確認・秘密が残っていないかの確認は、本物の送信と同じ処理を通る。
    許可の確認・回数の数え上げ・作業記録・送信はしない（データのフォルダに何も書かない。接続もキーも読まない）。
    typed_api は、型を渡す機能を使う形式か（偽なら、指示文の後ろに例が足される）。
    長すぎる・秘密が残るときは NotSent（理由は reasons の名前）。

    REQ-72：画像（request.images）は、そのまま Preview.images に載せる（**伏せ字はかからない**）。images_supported が偽
    （画像を送れない形式）で画像があれば、本物の送信と同じく images_not_supported で断る。
    """
    if request.images and not images_supported:
        return NotSent(reasons.IMAGES_NOT_SUPPORTED)
    prepared = _prepare_request(request, tuple(s for s in request.known_secrets if s), typed_api=typed_api)
    composed = _compose(
        request, prepared, list(prepared.blocks), None, typed_api=typed_api, limits=limits, images=request.images
    )
    if isinstance(composed, str):
        return NotSent(composed)
    return Preview(
        prompt=composed.text,
        reply_schema=None if composed.shape is None else composed.shape.schema,
        example_included=prepared.example is not None,
        truncated_data=tuple(
            TruncatedData(prepared.blocks[cut.index].source, cut.omitted_lines) for cut in composed.fitted.cuts
        ),
        attachments=composed.attachments,
        images=request.images,
        image_tokens=composed.image_tokens,
        record_prompt=composed.record_text,
    )


def _leaks_secret(text: str, prepared: _Prepared) -> bool:
    """文に既知の秘密が（本文の伏せ字と同じ照合で）残っているか。

    単純な部分一致（大文字・小文字を無視）に加えて、本文の伏せ字（REQ-03）が秘密と見つける形（空白・タブの連なりの違い、
    改行された秘密の1行分など）も見つける：既知の秘密を渡して伏せ字を当てた結果が、既知の秘密を渡さずに当てた結果と
    違うなら（その文は秘密のせいで変わる＝秘密が残っている）、残っているとする。
    """
    lowered = text.lower()
    if any(len(s) >= MIN_SECRET_CHECK_LENGTH and s.lower() in lowered for s in prepared.secrets):
        return True
    with_secrets = mask_text(text, prepared.secrets).text
    if with_secrets.count(KNOWN_SECRET_MARK) > text.count(KNOWN_SECRET_MARK):
        return True
    return with_secrets != mask_text(text, ()).text


def _schema_leaks(shape: ReplyShape, prepared: _Prepared) -> bool:
    """API へ渡す型定義の中の文字（欄の名前・説明・列挙の値など全部）に、4文字以上の既知の秘密の語が入っているか。"""
    if not prepared.secrets:
        return False
    stack: list[Any] = [shape.schema, shape.name]
    while stack:
        node = stack.pop()
        if isinstance(node, str):
            if _leaks_secret(node, prepared):  # 本文の伏せ字と同じ照合
                return True
        elif isinstance(node, dict):
            stack.extend(node.keys())
            stack.extend(node.values())
        elif isinstance(node, list | tuple):
            stack.extend(node)
    return False
