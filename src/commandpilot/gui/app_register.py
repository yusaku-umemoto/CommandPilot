"""AI の欄から頼む機器の一括登録と、その戻しを、画面の側で行う（REQ-97。ADR-0046 決定1・2（区分 C）・3・4・6、ADR-0005・0017・0018・0037・0038）。
見分け・読み・案・確かめ・戻す計算は ``flows/device_register.py``（画面を知らない）、ここは「聞いて、行う所」。``gui/app_actions.py`` の流れが呼ぶ。

流れ（どれも、人が押すまで先へ進まない。押すまで、何も送らない・何も書かない）：

1. 一覧を読む（``flows/device_register.py``。REQ-101：何も捨てず、伏せ字もかけない）。見出しが今のひな形か UnisonPilot の台帳で、頼みが「登録して」だけなら、LLM を呼ばず 6 へ
2. **送る前の確認**（会話の中のカード ``register_send``）：送り先・**実際に送る文の全文（伏せ字なし）**・パスワード・ユーザー名などらしい語の注意（あれば）・送らない行の数。1つの頼みで1回だけ。
   ［送る］のときは見せた内容の照合値が要る。この確認の前に、一覧の中身は1文字も送らない。［やめる］なら何も送らず何も書かない。
   REQ-102：表は、送る列を選べる（初めは全部。選び直すたびに、本体が文・注意・照合値を作り直して出し直す。外した列は見出しも値も送らず、登録の値にも使わない。全部外すと送れない）。
   画像は1枚（メタデータを除き縮めた後のもの）を確認の画面に出し、伏せ字が効かないことを示す。画像を送れない接続の形式なら、確認も送信もせず理由を出す
3. 部品 ``device_list`` を呼ぶ（関所を通す）。送るたびに、確認した中身と送り先の指紋を直前に作り直して比べる（違えば送らない）
4. 聞き返し（2回まで。今の選択肢つきの問い）・直してもらう（3回まで。文で頼む）。推測で埋めない
5. AI の答えを登録の案に直し（値の写しはコードが元の表から行う）、今の取り込みの計画づくりで確かめる
6. **確かめの表**（カード ``register_table``）：登録する機器（チェック）・作るフォルダ・登録しない行と理由・既にある機器・足りない認証情報。機種を選べる行は、選ぶと計画を作り直す（LLM は呼ばない）
7. ［<N> 台を登録］：選んだ行だけで計画を作り直し、機器一覧が確かめの後に変わっていたら出し直す。監査ログ（``ai_app_action``）に「行う前」を書いてから、
   取り込みの口（AI 用の ``DeviceImport``。出どころは import・``requested_by`` は ai）へ渡す（監査ログが先 → devices.json）。保護された設定の確認が要る計画は、今の確認の窓へ渡す
8. 直前の登録は、メモリの中だけに持つ（アプリを終えると消える。戻せるのは1回だけ）。［元に戻す］・「さっきの登録を戻して」は、戻す物を見せるカード
   （``undo_confirm``）を出し、人が押してから、機器の削除・フォルダの削除をまとめた1回の直しとして共通の流れへ渡す

REQ-98：直前の変更を覚える入れ物（``RegistrationStore``）は、登録か、機器一覧の変更（``flows/device_edit.ListChange``。``gui/app_edit.py``）の1つだけを持つ（新しい物が前の物と入れ替わる）。

AI が返せるのは読み方（表）か行（文）か聞くことか「できない」だけ。一覧の中の文は値として読むだけで、操作・許可・承認の設定が起きる道は無い。
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any, Final

from commandpilot.flows import app_action as app_flow
from commandpilot.flows import device_edit as de
from commandpilot.flows import device_register as reg
from commandpilot.flows.hop_devices import platform_text
from commandpilot.flows.human import ASK_BEFORE, AiQuestionSet, AskedQuestion
from commandpilot.gui import ai_view
from commandpilot.gui.ai_asker import RegisterAnswer
from commandpilot.llm.gateway import Gateway
from commandpilot.llm.gateway.connect import traits_of
from commandpilot.llm.gateway.permission import PermissionSource
from commandpilot.parts import app_ops
from commandpilot.parts.device_list.part import MAX_REVISIONS
from commandpilot.parts.spec import PartPlaces
from commandpilot.settings.devices import model
from commandpilot.settings.devices.model import Device, DeviceList
from commandpilot.tasks.record import TaskRecord

STOP_DONE: Final = "app_action_register_done"
STOP_CANCELLED: Final = "app_action_register_cancelled"
STOP_REFUSED: Final = "app_action_register_refused"
STOP_FAILED: Final = "app_action_register_failed"
STOP_CONFIRM: Final = "app_action_register_protected_confirm"
STOP_UNDONE: Final = "app_action_undo_done"
STOP_INTERRUPTED: Final = "app_action_interrupted"

TEXT_STOPPED: Final = "中止しました。何も登録していません"
TEXT_CANCELLED: Final = "登録をやめました。何も登録していません"
TEXT_SEND_CANCELLED: Final = "一覧は送らずに、やめました。何も登録していません"
TEXT_NOTHING: Final = "登録できる機器がありません。何も登録していません"
TEXT_IMAGES_UNSUPPORTED: Final = "「{name}」は画像を送れない形式（CLI・custom-http-json）なので、画像は送れません。何も送っていません"
TEXT_DEVICES_UNREADABLE: Final = "機器一覧を読めないため、登録しません"
TEXT_FINGERPRINT: Final = "送り先か送る中身が、確認したときと変わったため、送りません。もう一度頼んでください。何も登録していません"
TEXT_ASK_LIMIT: Final = "聞き返しの上限（2回）に達したため、登録の案を作れませんでした。何も登録していません"
TEXT_NO_PROFILE: Final = "送り先の情報を読めないため、送りません。何も登録していません"
TEXT_AUDIT_FAILED: Final = "監査ログに書けないため、登録しません。何も登録していません"
TEXT_BOTH: Final = "貼り付けた一覧と添付のファイルは、一緒には使えません。どちらか一方にしてください"
TEXT_DEFAULT_REQUEST: Final = "登録して"  # 貼り付けた文に依頼の行が無いときの依頼の文（一覧の本文を、依頼の文として作業記録・監査ログへ回さない）
TEXT_CHANGED: Final = "機器一覧が確認した後に変わりました。確認の表を作り直しました"
TEXT_PROTECTED: Final = ("保護された設定の確認が要ります。確認ダイアログで［変更する］を押すと登録されます（押さなければ、何も登録されません）。"
                         "登録した後は、「さっきの登録を戻して」で戻せます")
TEXT_UNDO_NOTHING: Final = "戻せる変更がありません（アプリを終えると、戻せなくなります。戻せるのは直前の1回だけです）"
TEXT_UNDO_EMPTY: Final = "戻す物がありません"
TEXT_UNDO_CANCELLED: Final = "戻すのをやめました。何も消していません"
TEXT_UNDO_CHANGED: Final = "機器一覧が確認の後に変わったため、戻しません。もう一度頼んでください"
TEXT_UNDO_PROTECTED: Final = "保護された設定の確認が要ります。確認ダイアログで［変更する］を押すと、戻されます"
TEXT_UNDO_LIVE: Final = "接続している機器があっても、接続中のセッションは切断されません"
TEXT_NOT_ALLOWED_NOTE: Final = "新しいフォルダには、LLM の許可がありません。AI にこの機器の名前は送りません。許可はフォルダの設定で人がします"
TEXT_INHERIT_NOTE: Final = "新しい機器は、親のフォルダの LLM の許可を引き継ぎます（許可しているプロファイルには、機器の名前などを送ることがあります）"
TEXT_UNDO_NOTE: Final = "アプリを終えると戻せません"
TEXT_TABLE_UNDO_NOTE: Final = "登録した後、［元に戻す］で1回だけ戻せます（アプリを終えると戻せません）"

# 監査ログの phase
PHASE_SEND: Final = "send_confirm"
PHASE_BEFORE: Final = "before"
PHASE_UNDO: Final = "undo_before"


class RegistrationStore:
    """直前の AI からの登録、または機器一覧の変更（REQ-98。編集・複製・移動・削除・フォルダの操作）（メモリの中だけ。アプリを終えると消える）。戻せるのは1回だけ（新しい変更が前の物と入れ替わる）。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._item: reg.Registration | de.ListChange | None = None

    def get(self) -> reg.Registration | de.ListChange | None:
        with self._lock:
            return self._item

    def set(self, item: reg.Registration | de.ListChange) -> None:
        with self._lock:
            self._item = item

    def clear(self) -> None:
        with self._lock:
            self._item = None

    def clear_if(self, item: reg.Registration | de.ListChange) -> None:
        """覚えている物が ``item`` のときだけ消す（戻しの確認の窓を後で押したとき、その間にした新しい変更の記録を消さない。公開前のレビューで見つけた）。"""
        with self._lock:
            if self._item is item:
                self._item = None


@dataclass
class RegisterContext:
    """流れが使うもの（依頼1つぶん）。line・send・audit・stopped は、呼ぶ側（``AppActionRunner``）の口。戻すだけのときは、LLM 関係の欄は None。"""

    pane: Any
    gen: int
    request: str
    journal: app_flow.Journal
    host: Any  # AppHost
    store: RegistrationStore
    line: Callable[[str, str], None]  # (文, level)
    send: Callable[[dict[str, Any]], None]
    audit: Callable[..., bool]  # (op, phase, outcome, target, devices, excluded_columns=(), image=None) → 書けたか。外した列・画像は、送る前の確認の記録だけが足す（REQ-102）
    stopped: Callable[[], bool]
    llm_note: Callable[[Sequence[str]], str]
    gateway: Gateway | None = None
    profile_id: str = ""
    permission: PermissionSource | None = None
    profile_name: str = ""
    places: PartPlaces | None = None
    allowed: Callable[[Device], bool] = field(default=lambda device: False)
    devices: Sequence[Device] = ()
    calls: list[int] = field(default_factory=list)
    known_secrets: tuple[str, ...] = ()  # REQ-101：資格情報ストアの値。LLM の答えの記録・依頼の文の伏せ字に使う（送る一覧の文には使わない）
    folder_allowed: Callable[[tuple[str, ...]], bool] = field(default=lambda path: False)  # REQ-98：このフォルダは、使うプロファイルを許可しているか（許可していないフォルダは手元で探す）
    values_text: str = ""  # 編集・設定の新しい値を確かめる文：依頼の文＋この依頼で AI の問いに利用者が答えた文（決定者 2026-12-08。空なら request）。LLM には送らない


# ---------------------------------------------------------------- 一覧を集める


def gather(pane: Any, ask: str, *, pasted: bool) -> tuple[str, reg.Source | reg.Refusal]:
    """頼みの文と一覧を集める。貼り付けた一覧（``pasted``）は、頼みの行（3行まで）と一覧に分ける（一覧の本文は、頼みの文には入れない）。
    添付は1回に1つだけ（表は CSV・TSV・Excel、文は PDF・Word・テキストなど、画像は1枚。REQ-102）。貼り付けと添付が両方あれば断る。"""
    items = pane.attachments.items() if pane is not None else ()
    if pasted:
        request, body = reg.request_lines_of(ask)
        if items:
            return request or TEXT_DEFAULT_REQUEST, reg.Refusal(TEXT_BOTH)
        if not body.strip():
            return request or TEXT_DEFAULT_REQUEST, reg.Refusal(reg.TEXT_NO_LIST)
        return request or TEXT_DEFAULT_REQUEST, reg.load_pasted(body)
    if not items:
        return ask, reg.Refusal(reg.TEXT_NO_LIST)
    if len(items) > 1:
        return ask, reg.Refusal(reg.TEXT_TOO_MANY_FILES)
    item = items[0]
    document = item.document
    kind = document.kind if document is not None else ""
    text = "\n".join(section.text for section in document.sections) if document is not None else ""
    images = document.images if document is not None else ()  # REQ-102：画像は、読み取りがメタデータを除き縮めて作り直した1枚目を使う
    return ask, reg.load_attachment(item.name, kind, item.data, text, images)


# ---------------------------------------------------------------- 送る前の確認


def _destination(ctx: RegisterContext) -> list[str] | None:
    """送り先（プロファイルの名前・モデル・接続先）。読めなければ None。"""
    gateway = ctx.gateway
    if gateway is None:
        return None
    summary, info = gateway.profile_summary(ctx.profile_id), gateway.profile_info(ctx.profile_id)
    if summary is None or info is None:
        return None
    return [summary[0], info.model or "", summary[1]]


def _target_text(source: reg.Source) -> str:
    if source.form == reg.FORM_IMAGE:
        return f"{source.name}・画像・{source.sha256[:12]}"
    return f"{source.name}・{source.rows}行・{source.sha256[:12]}"


def _image_record(image: reg.ImageData | None) -> dict[str, Any] | None:
    """作業記録・監査ログに残す画像の情報（名前・バイト数・幅・高さ・SHA-256。画像の中身は残さない）。"""
    if image is None:
        return None
    return {"name": image.name, "bytes": len(image.data), "width": image.width, "height": image.height, "sha256": image.sha256}


@dataclass(frozen=True)
class Confirmation:
    """送る前の確認の結果。status は ``sent``（送ってよい）・``cancelled``（やめた）・``stopped``（中止・確認できなかった。呼ぶ側が止める）。
    source・rendered・fingerprint は、人が確認した（外す列を取り除いた）一覧・送る文・指紋。excluded は外した列（シート, 列）、excluded_names はその名前（記録用。まだ伏せ字をかける前）。"""

    status: str
    source: reg.Source
    rendered: reg.Rendered | None = None
    fingerprint: str = ""
    excluded: tuple[reg.ColumnKey, ...] = ()
    excluded_names: tuple[str, ...] = ()


def _prints(source: reg.Source, rendered: reg.Rendered, destination: Sequence[str], excluded: Sequence[reg.ColumnKey]) -> str:
    image_sha256 = source.image.sha256 if source.image is not None else ""
    if not excluded and not image_sha256:  # 外した列も画像も無いときは、今までと同じ呼び方・同じ値
        return reg.fingerprint(rendered.text, destination)
    return reg.fingerprint(rendered.text, destination, excluded=excluded, image_sha256=image_sha256)


def _columns_view(original: reg.Source, excluded: frozenset[reg.ColumnKey]) -> list[dict[str, Any]] | None:
    """確認の画面の列の一覧（表のとき。表でなければ None）。初めは全部選ぶ。"""
    sheets = reg.column_infos(original)
    if original.form != reg.FORM_TABLE:
        return None
    return [{"sheet": sheet.number, "name": ai_view.shown(sheet.name, 100),
             "columns": [ai_view.register_column_item(column=info.column, header=info.header, example=info.example, selected=(info.sheet, info.column) not in excluded,
                                                      warning_words=info.warning_words) for info in sheet.columns]} for sheet in sheets]


def confirm_send(ctx: RegisterContext, original: reg.Source, first: reg.Rendered) -> Confirmation:
    """送る前の確認を出し、人の答えを待つ。表のときは、送る列を選び直すたびに、本体が（外す列を取り除いた）文・注意・指紋を作り直して同じ確認を出し直す
    （選び直したら、［送る］は出し直した確認でだけ受ける。全部の列を外すと、理由を出し、［送る］を受けない）。
    送ってよければ ``sent``、やめたなら ``cancelled``、中止・確認できなかったなら ``stopped``（呼ぶ側が止める）。``first`` は、全部の列を送るときの文。"""
    destination = _destination(ctx)
    if destination is None:
        ctx.line(TEXT_NO_PROFILE, "error")
        return Confirmation("stopped", original)
    excluded: frozenset[reg.ColumnKey] = frozenset()
    keys = reg.all_column_keys(original)
    image_view = (ai_view.register_image_view(name=original.image.name, mime=original.image.mime, data=original.image.data, width=original.image.width,
                                              height=original.image.height, sha256=original.image.sha256) if original.image is not None else None)
    while True:
        selected = reg.select_columns(original, excluded)
        reason = ""
        rendered: reg.Rendered | None = None
        if isinstance(selected, reg.Refusal):
            reason, selected = selected.text, original
        elif not excluded:
            rendered = first
        else:
            made = reg.render(selected)
            if isinstance(made, reg.Refusal):
                reason = made.text
            else:
                rendered = made
        fingerprint = _prints(selected, rendered, destination, sorted(excluded)) if rendered is not None else ""
        view = ai_view.register_send_view(
            list_name=original.name, profile=destination[0], model=destination[1], destination=destination[2], text=rendered.text if rendered is not None else "",
            warning_words=rendered.warning_words if rendered is not None else (), omitted_rows=rendered.omitted_rows if rendered is not None else 0,
            binding=fingerprint, columns=_columns_view(original, excluded), image=image_view, reason=reason)
        answer = ctx.pane.asker.ask_register_send(view, fingerprint, keys)
        if answer is None:
            return Confirmation("stopped", original)
        if answer.action == ai_view.REGISTER_COLUMNS_ACTION:
            excluded = frozenset(answer.excluded)
            continue
        sent = answer.action == "send" and rendered is not None
        names = reg.excluded_column_names(original, excluded)
        if not ctx.audit(app_ops.REGISTER_DEVICES, PHASE_SEND, "sent" if sent else "cancelled", _target_text(original), (), names, _image_record(original.image)):
            ctx.line(TEXT_AUDIT_FAILED, "error")
            return Confirmation("stopped", original)
        if not sent:
            return Confirmation("cancelled", original, excluded=tuple(sorted(excluded)), excluded_names=names)
        assert isinstance(selected, reg.Source) and rendered is not None
        return Confirmation("sent", selected, rendered, fingerprint, tuple(sorted(excluded)), names)


# ---------------------------------------------------------------- AI を呼ぶ


@dataclass
class _Ask:
    """AI を呼ぶ回ごとの状態。"""

    answers: list[tuple[str, str, bool]] = field(default_factory=list)
    revisions: list[str] = field(default_factory=list)
    asks: int = 0


def _call(ctx: RegisterContext, sent: Confirmation, state: _Ask) -> reg.ListDecision:
    """部品を1回呼ぶ。送る直前に、確認した中身（外した列・画像を含む）と送り先の指紋を作り直して比べる（違えば送らない）。"""
    source, rendered = sent.source, sent.rendered
    assert rendered is not None
    destination = _destination(ctx)
    if destination is None or _prints(source, rendered, destination, sent.excluded) != sent.fingerprint:
        return reg.ListDecision(reg.STATUS_FAILED, text=TEXT_FINGERPRINT)
    assert ctx.gateway is not None and ctx.permission is not None
    task: TaskRecord = ctx.journal.task
    calls: list[int] = []
    decision = reg.decide_list(request=ctx.request, source=source, rendered=rendered, folders=_folders(ctx), gateway=ctx.gateway, profile_id=ctx.profile_id,
                               permission=ctx.permission, task=task, places=ctx.places, calls=calls, answers=state.answers, revisions=state.revisions,
                               can_ask=state.asks < reg.MAX_ASKS, known_secrets=ctx.known_secrets)
    ctx.journal.calls += sum(calls)
    return decision


def _folders(ctx: RegisterContext) -> list[str]:
    """AI に渡す、許可しているフォルダのパス（使うプロファイルを許可している機器のフォルダ。「東京/本社」の形。重ねず・並べ替え・200まで）。"""
    paths = sorted({model.folder_text(device.folder) for device in ctx.devices if ctx.allowed(device) and device.folder})
    return paths[: reg.MAX_FOLDERS_SENT]


# ---------------------------------------------------------------- 登録


def run_register(ctx: RegisterContext, source: reg.Source | reg.Refusal) -> str:
    """一覧から登録まで。終わった理由（``STOP_*``）を返す。人に見せる文は ``ctx.line`` で出す。"""
    if isinstance(source, reg.Refusal):
        ctx.line(source.text, "warning")
        ctx.journal.register_result("refused")
        return STOP_REFUSED
    current_list = ctx.host.device_list()
    if current_list is None:
        ctx.line(TEXT_DEVICES_UNREADABLE, "error")
        ctx.journal.register_result("refused")
        return STOP_REFUSED
    template_only = source.template is not None and reg.only_register_request(ctx.request)
    sent: Confirmation | None = None
    rendered: reg.Rendered | None = None
    if source.form == reg.FORM_IMAGE and not template_only and not _images_supported(ctx):
        # REQ-102：画像を送れない接続の形式・送り先は、理由を出して、確認も送信もしない（作業記録には「断った」とだけ残す）
        ctx.line(TEXT_IMAGES_UNSUPPORTED.format(name=ai_view.shown(ctx.profile_name or ctx.profile_id, 100)), "warning")
        ctx.journal.register_result("refused")
        return STOP_REFUSED
    if not template_only:
        made = reg.render(source)
        if isinstance(made, reg.Refusal):
            ctx.journal.register_list(name=source.name, form=source.form, rows=source.rows, sha256=source.sha256, secret_columns=())
            ctx.line(made.text, "warning")
            ctx.journal.register_result("refused")
            return STOP_REFUSED
        confirmation = confirm_send(ctx, source, made)
        shown_rendered = confirmation.rendered or made
        ctx.journal.register_list(name=source.name, form=source.form, rows=source.rows, sha256=source.sha256, secret_columns=shown_rendered.warning_words,
                                  sent_rows=shown_rendered.sent_rows, omitted_rows=shown_rendered.omitted_rows, masked_lines=shown_rendered.masked_lines,
                                  sent=confirmation.status == "sent", excluded_columns=confirmation.excluded_names, image=_image_record(source.image))
        if confirmation.status == "stopped":
            if ctx.stopped() or ctx.pane.asker.cancelled:
                ctx.line(TEXT_STOPPED, "warning")
                ctx.journal.register_result("interrupted")
                return STOP_INTERRUPTED
            ctx.journal.register_result("refused")
            return STOP_REFUSED
        if confirmation.status == "cancelled":
            ctx.line(TEXT_SEND_CANCELLED, "info")
            ctx.journal.register_result("cancelled")
            return STOP_CANCELLED
        sent = confirmation
        source, rendered = confirmation.source, confirmation.rendered  # 以降は、使う人が確認した（外す列を取り除いた）一覧だけを使う
    else:
        ctx.journal.register_list(name=source.name, form=source.form, rows=source.rows, sha256=source.sha256, secret_columns=())
    state = _Ask()
    proposal: reg.Proposal | None = None
    if template_only:
        proposal = reg.proposal_from_template(source)
    decision: reg.ListDecision | None = None
    if proposal is None:
        assert sent is not None
        decision = _call(ctx, sent, state)
    note = ""
    while True:
        if proposal is None:
            assert decision is not None and sent is not None
            made_proposal = _proposal_from(ctx, sent, state, decision)
            if isinstance(made_proposal, str):
                return made_proposal
            if isinstance(made_proposal, tuple):  # 聞き返しの後、もう1回呼んだ答え
                decision = made_proposal[0]
                continue
            proposal = made_proposal
        outcome = _table_loop(ctx, source, rendered, proposal, state, note, template_only)
        if isinstance(outcome, str):
            return outcome
        # 直してもらう：もう1回呼ぶ（同じ指紋。確認は出し直さない）
        assert sent is not None
        state.revisions.append(outcome[0])
        decision = _call(ctx, sent, state)
        proposal = None
        note = "直してもらった読み方で、確認の表を作り直しました"


def _images_supported(ctx: RegisterContext) -> bool:
    """使うプロファイルの接続の形式が、画像を送れるか（API の3形式だけ。CLI の2形式・custom-http-json は送れない）。プロファイルを読めなければ、ここでは止めない
    （確認の前に、送り先を読めない理由で止まる）。"""
    info = ctx.gateway.profile_info(ctx.profile_id) if ctx.gateway is not None else None
    return info is None or traits_of(info.api_format).images


def _proposal_from(ctx: RegisterContext, sent: Confirmation, state: _Ask, decision: reg.ListDecision) -> reg.Proposal | str | tuple[reg.ListDecision]:
    """AI の答えを登録の案にする。止まるときは終わった理由（文字）、聞き返したときはもう1回呼んだ答え（1つ組）、案になれば案。"""
    if decision.status == reg.STATUS_FAILED:
        ctx.line(decision.text or "一覧の読み方を決められませんでした。何も登録していません", "error")
        ctx.journal.register_result("failed")
        return STOP_FAILED
    if decision.status == reg.STATUS_CANNOT:
        ctx.line((decision.text or "この一覧は、機器の一覧として読めませんでした") + "。何も登録していません", "warning")
        ctx.journal.register_result("cannot")
        return STOP_REFUSED
    if decision.status == reg.STATUS_ASK:
        if state.asks >= reg.MAX_ASKS:
            ctx.line(TEXT_ASK_LIMIT, "warning")
            ctx.journal.register_result("refused")
            return STOP_REFUSED
        asked = tuple(AskedQuestion(item.text, tuple(item.choices), item.recommended) for item in decision.output.questions)
        state.asks += 1
        answers = ctx.pane.asker.ask_ai_questions(AiQuestionSet(ASK_BEFORE, state.asks, asked), app=True)
        if answers is None:
            ctx.line(TEXT_STOPPED, "warning")
            ctx.journal.register_result("interrupted")
            return STOP_INTERRUPTED
        for question, answer in zip(asked, answers, strict=True):
            if answer.other is not None:
                state.answers.append((question.text, answer.other, True))
            elif answer.choice is not None and 1 <= answer.choice <= len(question.choices):
                state.answers.append((question.text, question.choices[answer.choice - 1], False))
        return (_call(ctx, sent, state),)
    source = sent.source
    if decision.status == reg.STATUS_TABLE:
        result = reg.proposal_from_reading(source, decision.output.reading)
    elif source.form == reg.FORM_IMAGE:  # REQ-102：元の文が無いので、名前・ホストが元の文にあるかの確かめはしない（確かめの表で、画像と見比べる）
        result = reg.proposal_from_image_rows(source, decision.output.rows)
    else:
        result = reg.proposal_from_text_rows(source, decision.output.rows)
    if isinstance(result, reg.Refusal):
        ctx.line(result.text + "。何も登録していません", "warning")
        ctx.journal.register_result("refused")
        return STOP_REFUSED
    return result


def _table_view(ctx: RegisterContext, source: reg.Source, proposal: reg.Proposal, evaluation: reg.Evaluation, rendered: reg.Rendered | None, revisions_left: int,
                note: str, folder_choices: Sequence[str] = ()) -> dict[str, Any]:
    rows = []
    for card in evaluation.rows:
        device = card.device
        rows.append({
            "index": card.index, "name": ai_view.shown(device.name), "host": ai_view.shown(device.host or ""), "kind": ai_view.shown(device.kind),
            "port": "" if device.port is None else str(device.port), "platform": ai_view.shown(device.platform or ""),
            "platform_label": ai_view.shown(platform_text(device.platform) if device.platform else ""), "folder": ai_view.shown(model.folder_text(device.folder)),
            "credential": ai_view.shown(device.credential or ""), "checked": not card.flag, "flagged": bool(card.flag), "flag_text": ai_view.shown(card.flag),
        })
    plan = evaluation.plan
    not_imported = [{"row": item.row, "name": ai_view.shown(item.name), "reason": ai_view.shown(item.reason, 400), "pickable": item.pickable,
                     "chosen": evaluation.picks.get(item.row, ""), "needs_folder": item.needs_folder,
                     "chosen_folder": ai_view.shown(evaluation.folder_picks.get(item.row, ""), 300), "picked": picked}
                    for item, picked in sorted(((*((found, False) for found in evaluation.excluded), *((found, True) for found in evaluation.picked))),
                                               key=lambda pair: pair[0].row)]  # picked：人が機種・フォルダを選んで表に入った行（見出しの「登録しない行」の数に入れない）
    existing = [{"name": ai_view.shown(item.name), "folder": ai_view.shown(model.folder_text(item.folder)), "requested_folder": ai_view.shown(model.folder_text(item.requested_folder)),
                 "moved": item.moved, "differing": [ai_view.shown(text, 100) for text in item.differing]} for item in plan.existing]
    missing = [{"name": ai_view.shown(item.name), "devices": [ai_view.shown(name) for name in item.devices], "message": ai_view.shown(item.message, 400)} for item in plan.missing_credentials]
    picture = proposal.image  # 画像から読んだ行のとき（REQ-102）：名前・ホストを人が見比べられるように、画像（送ったものと同じバイト列）を表のそばに出す
    image = (ai_view.register_image_view(name=picture.name, mime=picture.mime, data=picture.data, width=picture.width, height=picture.height, sha256=picture.sha256)
             if picture is not None else None)
    return ai_view.register_table_view(
        list_name=source.name, rows=rows, new_folders=[ai_view.shown(model.folder_text(path)) for path in plan.new_folders], not_imported=not_imported, existing=existing,
        missing_credentials=missing, secret_columns=proposal.secret_columns, omitted_rows=rendered.omitted_rows if rendered is not None else 0,
        revisions_left=revisions_left, undo_note=TEXT_TABLE_UNDO_NOTE, note=note, image=image, blank_rows=len(evaluation.blank_rows),
        folder_choices=[ai_view.shown(path, 300) for path in folder_choices], blank_folder_rows=len(evaluation.blank_folder_rows))


def _table_loop(ctx: RegisterContext, source: reg.Source, rendered: reg.Rendered | None, proposal: reg.Proposal, state: _Ask, note: str,
                template_only: bool) -> str | tuple[str]:
    """確かめの表を出して、人の答えを待つ。終わったら終わった理由（文字）、［直してもらう］なら直してほしい文の1つ組（呼ぶ側がもう1回呼ぶ）。"""
    picks: dict[int, str] = {}
    folder_picks: dict[int, str] = {}  # REQ-106：人が選んだフォルダ（行の番号 → 「東京/本社」の形。画面の中だけ。LLM には送らない）
    while True:
        current = ctx.host.device_list()
        if current is None:
            ctx.line(TEXT_DEVICES_UNREADABLE, "error")
            ctx.journal.register_result("refused")
            return STOP_REFUSED
        defaults = ctx.host.defaults()
        if isinstance(defaults, dict):
            ctx.line(str(defaults.get("message") or "新しい機器の最初の値を読めません。何も登録していません"), "error")
            ctx.journal.register_result("refused")
            return STOP_REFUSED
        evaluation = reg.evaluate(proposal, current, defaults, ctx.host.known_credentials(), picks=picks, folder_label="機器一覧の登録先フォルダ", folder_picks=folder_picks)
        if evaluation.problem:
            ctx.line(f"{evaluation.problem}。何も登録していません", "warning")
            ctx.journal.register_result("refused")
            return STOP_REFUSED
        if not evaluation.rows and not evaluation.can_pick:
            ctx.line(TEXT_NOTHING, "warning")
            for item in sorted(evaluation.excluded, key=lambda found: found.row):  # REQ-105：登録しない行の名前と理由を会話に出す（確かめの表の「登録しない行」と同じ文。画面への知らせだけで、記録には書かない）
                ctx.line(f"{ai_view.shown(item.name)}：{ai_view.shown(item.reason, 400)}", "warning")
            ctx.journal.register_result("refused")
            return STOP_REFUSED
        revisions_left = 0 if template_only else MAX_REVISIONS - len(state.revisions)
        folder_choices = sorted({model.folder_text(path) for path in current.folder_paths()} | set(evaluation.folder_picks.values()))
        view = _table_view(ctx, source, proposal, evaluation, rendered, revisions_left, note, folder_choices)
        answer = ctx.pane.asker.ask_register_table(view, [card.index for card in evaluation.rows], [item.row for item in (*evaluation.excluded, *evaluation.picked) if item.pickable], revisions_left, evaluation.blank_rows,
                                                   folder_rows=[item.row for item in (*evaluation.excluded, *evaluation.picked) if item.needs_folder], blank_folder_rows=evaluation.blank_folder_rows)
        note = ""
        if answer is None:
            ctx.line(TEXT_STOPPED, "warning")
            ctx.journal.register_result("interrupted")
            return STOP_INTERRUPTED
        if answer.action == "cancel":
            ctx.line(TEXT_CANCELLED, "info")
            ctx.journal.register_result("cancelled")
            return STOP_CANCELLED
        if answer.action == "platform":
            if answer.platform:
                picks[answer.row] = answer.platform
            else:
                picks.pop(answer.row, None)
            continue
        if answer.action == "platform_all":  # REQ-103：見せた表の「機種が空で、まだ選んでいない行」だけに入れる（行ごとに選んだ行は上書きしない）。LLM は呼ばず、作り直す
            for row in evaluation.blank_rows:
                picks.setdefault(row, answer.platform)
            continue
        if answer.action == "folder":  # REQ-106：行ごとにフォルダを選ぶ（空は取り消し）。LLM は呼ばず、作り直す
            if answer.folder:
                folder_picks[answer.row] = answer.folder
            else:
                folder_picks.pop(answer.row, None)
            continue
        if answer.action == "folder_all":  # REQ-106：見せた表の「フォルダが決まらず、まだ選んでいない行」だけに入れる（行ごとに選んだ行は上書きしない）
            for row in evaluation.blank_folder_rows:
                folder_picks.setdefault(row, answer.folder)
            continue
        if answer.action == "revise":
            return (answer.text,)
        outcome = _register(ctx, source, proposal, evaluation, answer, picks, folder_picks)
        if outcome is None:  # 機器一覧が確かめの後に変わった：表を作り直して出し直す
            note = TEXT_CHANGED
            continue
        return outcome


def _register(ctx: RegisterContext, source: reg.Source, proposal: reg.Proposal, shown: reg.Evaluation, answer: RegisterAnswer, picks: dict[int, str],
              folder_picks: dict[int, str] | None = None) -> str | None:
    """［<N> 台を登録］：選んだ行だけで計画を作り直し、確かめのときと同じなら、監査ログ → 取り込みの口へ。変わっていたら None（出し直す）。"""
    include = set(answer.rows)
    current = ctx.host.device_list()
    defaults = ctx.host.defaults()
    if current is None or isinstance(defaults, dict):
        ctx.line(TEXT_DEVICES_UNREADABLE, "error")
        ctx.journal.register_result("refused")
        return STOP_REFUSED
    final = reg.evaluate(proposal, current, defaults, ctx.host.known_credentials(), picks=picks, include=include, folder_label="機器一覧の登録先フォルダ", folder_picks=folder_picks)
    expected = [card.device for card in shown.rows if card.index in include]
    if final.problem or [card.device for card in final.rows] != expected or not final.rows:
        return None
    importer = ctx.host.devices_import()
    if importer is None:
        ctx.line("機器一覧の取り込みを使えません。何も登録していません", "error")
        ctx.journal.register_result("refused")
        return STOP_REFUSED
    assert final.loaded is not None
    held = importer.preview_loaded(final.loaded, None, final.picks)
    names = [card.device.name for card in final.rows]
    if not held.get("ok") or not held.get("token") or int(held.get("count") or 0) != len(names):
        ctx.line(f"登録の計画を作れませんでした：{ai_view.shown(str(held.get('message') or ''), 300)}。何も登録していません", "warning")
        ctx.journal.register_result("refused")
        return STOP_REFUSED
    if not ctx.audit(app_ops.REGISTER_DEVICES, PHASE_BEFORE, "planned", f"devices={len(names)}", names):
        ctx.line(TEXT_AUDIT_FAILED, "error")
        ctx.journal.register_result("refused")
        return STOP_REFUSED
    result = importer.apply(held["token"])
    return _after_apply(ctx, final, names, result)


def _after_apply(ctx: RegisterContext, final: reg.Evaluation, names: Sequence[str], result: dict[str, Any]) -> str | None:
    if result.get("code") == "stale":
        return None
    if result.get("ok") and result.get("applied"):
        _remember(ctx, final.plan.new_folders, names, announce=True)
        return STOP_DONE
    if result.get("ok") and result.get("confirm"):
        token = str(result.get("token") or "")
        ctx.host.after_confirm(token, lambda _result: _remember(ctx, final.plan.new_folders, names, announce=False))
        ctx.send({"type": "ai_app_protected_confirm", "result": result})
        ctx.line(TEXT_PROTECTED, "warning")
        ctx.journal.register_result("needs_protected_confirm", len(names))
        return STOP_CONFIRM
    ctx.line(f"登録できませんでした：{ai_view.shown(str(result.get('message') or '不明なエラー'), 300)}。何も登録していません", "error")
    ctx.journal.register_result("failed")
    return STOP_FAILED


def _remember(ctx: RegisterContext, new_folders: Sequence[tuple[str, ...]], names: Sequence[str], *, announce: bool) -> None:
    """登録できた：直前の登録を覚え（メモリの中だけ）、会話に出す。"""
    current = ctx.host.device_list()
    stored = tuple(found for found in (current.find_device(name) for name in names) if found is not None) if current is not None else ()
    folders = tuple(path for path in new_folders if current is not None and current.folder(path) is not None)
    snapshots = {path: reg.folder_snapshot(current.folder(path)) for path in folders if current is not None and current.folder(path) is not None}
    ctx.store.set(reg.Registration(stored, folders, snapshots, ctx.journal.task.task_id))
    if announce:  # 確認ダイアログで押した後（依頼はもう終わっている）は、作業記録に書き足さない
        ctx.journal.register_result("registered", len(stored))
        ctx.journal.result(app_ops.REGISTER_DEVICES, True, app_ops.line_of(app_ops.REGISTER_DEVICES, count=str(len(stored))))
        ctx.send({
            "type": "ai_app_registered", "count": len(stored), "folders": [ai_view.shown(model.folder_text(path)) for path in folders],
            "llm_note": ai_view.shown(ctx.llm_note([item.name for item in stored]), 400), "undo_available": True, "undo_label": "元に戻す", "undo_note": TEXT_UNDO_NOTE,
        })


# ---------------------------------------------------------------- 戻す


def run_undo(ctx: RegisterContext) -> str:
    """直前の登録を戻す：戻す物を見せるカードを出し、人が［元に戻す］を押してから、機器・フォルダの削除をまとめた1回の直しとして共通の流れへ渡す。"""
    registration = ctx.store.get()
    if not isinstance(registration, reg.Registration):  # 機器一覧の変更（REQ-98）の戻しは ``gui/app_edit.run_undo``（呼ぶ側が振り分ける）
        ctx.line(TEXT_UNDO_NOTHING, "warning")
        ctx.journal.register_result("undo_nothing")
        return STOP_REFUSED
    current = ctx.host.device_list()
    if current is None:
        ctx.line(TEXT_DEVICES_UNREADABLE, "error")
        return STOP_REFUSED
    plan = reg.plan_undo(registration, current)
    if plan.empty:
        ctx.line(TEXT_UNDO_EMPTY, "warning")
        for text in plan.keep:
            ctx.line(text, "info")
        ctx.store.clear()  # 戻す物が1つも残っていない：もう戻せない
        ctx.journal.register_result("undo_empty")
        return STOP_REFUSED
    view = ai_view.undo_confirm_view(devices=plan.devices, folders=[model.folder_text(path) for path in plan.folders], keep=plan.keep)
    answer = ctx.pane.asker.ask_undo_confirm(view)
    if answer is None:
        ctx.line(TEXT_STOPPED.replace("何も登録していません", "何も消していません"), "warning")
        ctx.journal.register_result("interrupted")
        return STOP_INTERRUPTED
    if answer.action != "undo":
        ctx.line(TEXT_UNDO_CANCELLED, "info")
        ctx.journal.register_result("undo_cancelled")
        return STOP_CANCELLED
    again = ctx.host.device_list()
    if again is None or reg.plan_undo(registration, again) != plan:
        ctx.line(TEXT_UNDO_CHANGED, "warning")
        ctx.journal.register_result("undo_changed")
        return STOP_REFUSED
    if not ctx.audit(app_ops.UNDO_REGISTRATION, PHASE_UNDO, "planned", f"devices={len(plan.devices)} folders={len(plan.folders)}", plan.devices):
        ctx.line(TEXT_AUDIT_FAILED.replace("登録しません。何も登録していません", "戻しません。何も消していません"), "error")
        return STOP_REFUSED
    edit = ctx.host.edit_devices
    if edit is None:
        ctx.line("機器一覧を直す口を使えません。何も消していません", "error")
        return STOP_REFUSED
    result = edit(reg.undo_operate(plan))
    if result.get("ok") and result.get("applied"):
        _undone(ctx, plan, result)
        return STOP_UNDONE
    if result.get("ok") and result.get("confirm"):
        ctx.host.after_confirm(str(result.get("token") or ""), lambda _result: ctx.store.clear_if(registration))
        ctx.send({"type": "ai_app_protected_confirm", "result": result})
        ctx.line(TEXT_UNDO_PROTECTED, "warning")
        ctx.journal.register_result("undo_needs_protected_confirm")
        return STOP_CONFIRM
    ctx.line(f"戻せませんでした：{ai_view.shown(str(result.get('message') or '不明なエラー'), 300)}。何も消していません", "error")
    ctx.journal.register_result("undo_failed")
    return STOP_FAILED


def _undone(ctx: RegisterContext, plan: reg.UndoPlan, result: dict[str, Any]) -> None:
    ctx.store.clear()  # 戻せるのは1回だけ
    ctx.journal.register_result("undone", len(plan.devices))
    ctx.journal.result(app_ops.UNDO_REGISTRATION, True, app_ops.line_of(app_ops.UNDO_REGISTRATION))
    ctx.line(f"さっきの登録を戻しました（機器 {len(plan.devices)} 台・フォルダ {len(plan.folders)} 個を消しました）", "info")
    for text in plan.keep:
        ctx.line(text, "info")
    if result.get("notified"):
        ctx.line(TEXT_UNDO_LIVE, "info")


def llm_note_text(permitted: bool) -> str:
    """登録した機器の LLM の許可についての1行。許可が無いとき／親のフォルダの許可を引き継ぐとき。"""
    return TEXT_INHERIT_NOTE if permitted else TEXT_NOT_ALLOWED_NOTE


def devices_of(current: DeviceList | None) -> list[Device]:
    return list(current.devices) if current is not None else []


__all__ = [
    "PHASE_BEFORE",
    "PHASE_SEND",
    "PHASE_UNDO",
    "STOP_CANCELLED",
    "STOP_CONFIRM",
    "STOP_DONE",
    "STOP_FAILED",
    "STOP_INTERRUPTED",
    "STOP_REFUSED",
    "STOP_UNDONE",
    "RegisterContext",
    "RegistrationStore",
    "gather",
    "llm_note_text",
    "run_register",
    "run_undo",
]
