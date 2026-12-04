"""AI の欄の音声入力の、画面の側の取りまとめ（ADR-0032。REQ-59）。ブリッジが窓に1つ持つ。

PartsPilot の音声入力（``pilot_call/voice.py`` の子プロセス1つ）を、窓のどのタブの AI の欄からも使う。録音は窓全体で同時に1つ。
**文字は入力欄に入れるだけで、送らない**（依頼を始めるのは、人が「始める」を押したときだけ。このモジュールは ``ai_start`` を呼ばない）。
端末（機器へ打つ所）には付けない。送信ゲート・承認・分類は触らない。

- 状態：使えない／準備中（探している・ready 待ち）／待ち／録音中（どのタブか）／文字にしている／LLM で直している／落ちた（理由）
- 起動：AI の欄を初めて開いたとき（``open``）に、別のスレッドで相手の CLI を探して ``voice-serve`` を1つ起こす。設定の「音声入力を使う」がオフ・
  ``voice-serve`` が無い・見つからないときは「使えない」（ボタンを出さない）。落ちたら、ボタンを押せなくして理由を出し、次の ``open`` で1回だけ起こし直す
- 止める：窓を閉じる（``shutdown``）とき必ず止める。設定を保存したときも止める（次に開いたときから新しい設定で動く）
- 録音：そのタブの AI の作業が動いている間は始めない。止めるとき、設定「LLM で文脈を踏まえて直す」がオンで、機器のフォルダにその主のプロファイルの許可があれば
  ``correct: true`` と ``context``（そのタブの直近の依頼の文と報告の文）を付ける。許可が無ければ ``correct: false`` で、理由を出す
- ``llm_request``：**自分が直しを頼んだ発話の id のときだけ**受ける。それ以外・形が違うものは、送らずに ``error`` を戻す。関所は別のスレッドで呼び、30 秒で
  返らない・失敗・取り消しのときも ``error`` を戻す（遅れて来た返事は捨てる）
- 部品から来た文は信用しないデータ：画面へは見えない文字の直しと長さの上限（``ai_view.shown``）を当てた文字だけを知らせる。コマンドとして動かさない
"""

from __future__ import annotations

import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Final, Protocol

from commandpilot.flows import serial_direct
from commandpilot.flows import voice_correct as vc
from commandpilot.gui import ai_view
from commandpilot.pilot_call import peer as peer_mod
from commandpilot.pilot_call.voice import VoiceService
from commandpilot.settings import comfort_edit
from commandpilot.settings.config import VOICE_FIELDS, Comfort
from commandpilot.settings.paths import Locations

PRODUCT: Final = "PartsPilot"
OPERATION: Final = "voice-serve"
REPLY_TIMEOUT_SECONDS: Final = 30.0
CONTEXT_ITEMS: Final = 12
CONTEXT_CHARS: Final = 4000
CANCEL_WAIT_SECONDS: Final = 5.0

# 状態
UNAVAILABLE: Final = "unavailable"  # 使えない（ボタンを出さない）
INITIAL: Final = "initial"  # まだ探していない
SEARCHING: Final = "searching"  # 相手の CLI を探している
STARTING: Final = "starting"  # 起こした。ready 待ち（ボタンは押せない）
IDLE: Final = "idle"  # 待ち（押せる）
RECORDING: Final = "recording"
TRANSCRIBING: Final = "transcribing"  # stop 〜 text
CORRECTING: Final = "correcting"  # text（correcting: true）〜 text_corrected
CANCELLING: Final = "cancelling"  # 取り消した。部品の返事待ち
CRASHED: Final = "crashed"  # 落ちた（ボタンを押せない。次の open で1回だけ起こし直す）

# 使えない理由（reason）
REASON_DISABLED: Final = "disabled"
REASON_NOT_FOUND: Final = "not_found"
REASON_NO_VOICE: Final = "no_voice"

NO_VOICE_MESSAGE: Final = "PartsPilot で音声入力を追加してください"
DISABLED_MESSAGE: Final = "音声入力は設定でオフになっています"
PREPARING_MESSAGE: Final = "音声入力を準備しています"
ENGINE_NOTE: Final = "エンジンとマイクは PartsPilot のウィンドウで選択します"
REPLY_TIMEOUT_MESSAGE: Final = "LLM の応答が30秒以内に返らなかったため、補正していません"
CANCEL_MESSAGE: Final = "取り消されたため、補正していません"
LIMIT_NOTICE: Final = "録音が上限の60秒に達したため、自動で停止しました"
NOT_ASKED_MESSAGE: Final = "補正を依頼していない発話のため、送信しません"
CRASH_MESSAGE: Final = "音声入力が止まりました（PartsPilot の音声入力が終了しました）。次に AI パネルを開いたときに、もう一度起動します"
CODE_NOT_READY: Final = "voice_not_ready"
CODE_BUSY: Final = "voice_busy"
CODE_AI_RUNNING: Final = "ai_running"
CODE_NO_TAB: Final = "no_tab"
CODE_NOT_RECORDING: Final = "not_recording"
CODE_WRITE_FAILED: Final = "voice_write_failed"

Notify = Callable[[dict[str, Any]], None]


def guidance(code: object, message: object, *, platform: str) -> str:
    """部品の ``code`` の案内（calling.md の5章）。知らない code は、code と部品の文（見えない文字の直しと長さの上限つき）を出す。"""
    mac = platform == "darwin"
    if code == "operation_not_supported":
        return "PartsPilot のウィンドウで音声入力を追加してください"
    if code == "model_not_found":
        return "PartsPilot のウィンドウで音声入力のモデルを追加してください"
    if code == "microphone_unavailable":
        if mac:
            return "マイクが接続されているか、システム設定 → プライバシーとセキュリティ → マイクで、CommandPilot を許可しているか確認してください"
        return "マイクが接続されているか、Windows の設定 → プライバシー → マイクで、デスクトップ アプリのアクセスを許可しているか確認してください"
    if code == "microphone_silent":
        return "システム設定 → プライバシーとセキュリティ → マイクで、CommandPilot を許可してください"
    if code == "audio_too_short":
        return "録音が短すぎます"
    shown_code = ai_view.shown(code, 80) if isinstance(code, str) and code else "unknown"
    text = ai_view.shown(message, 300) if isinstance(message, str) and message else ""
    return f"音声入力でエラーが発生しました（{shown_code}）{'：' + text if text else ''}"


class TargetLike(Protocol):
    device_name: str
    in_device_list: bool
    closed: bool


class PaneLike(Protocol):
    running: bool
    task: Any
    history: list[tuple[str, str]]


@dataclass
class VoiceHooks:
    """テスト用の差し替え（画面の引数にはしない）。"""

    find: Callable[[str, str], peer_mod.PeerCli | peer_mod.PeerNotFound] = lambda product, configured: peer_mod.find_peer(product, configured=configured)
    service_factory: Callable[..., Any] = VoiceService
    env: vc.VoiceEnv = field(default_factory=vc.VoiceEnv)
    reply_timeout: float = REPLY_TIMEOUT_SECONDS
    stop_wait: float | None = None
    platform: str = field(default_factory=lambda: sys.platform)
    cancel_wait: float = CANCEL_WAIT_SECONDS


@dataclass
class _Utterance:
    """1回の録音（始める〜直しまで）。"""

    gen: int
    correct: bool = False  # この発話で直しを頼んだか
    eligible: vc.Eligible | None = None
    id: str | None = None  # 部品が text で付ける発話の id
    discard: bool = False  # 取り消した（来る文字を捨てる）
    request_taken: bool = False  # llm_request を受けた
    responded: bool = False  # llm_response を戻した
    cancel_event: threading.Event = field(default_factory=threading.Event)


class VoiceHub:
    """窓に1つの音声入力。公開の口（bridge.py の ``voice_*``）が呼ぶ。内側の状態は鍵で守る。"""

    def __init__(
        self,
        *,
        notify: Notify,
        locations: Locations | None,
        comfort: Callable[[], Comfort],
        target_of: Callable[[int], TargetLike | None],
        pane_of: Callable[[int], PaneLike | None],
        config_file: Any = None,
        on_comfort_saved: Callable[[Comfort], None] | None = None,
        hooks: VoiceHooks | None = None,
    ) -> None:
        self._notify = notify
        self._locations = locations
        self._comfort = comfort
        self._target_of = target_of
        self._pane_of = pane_of
        self._config_file = config_file
        self._on_saved = on_comfort_saved
        self._hooks = hooks or VoiceHooks()
        self._lock = threading.RLock()
        self._state = INITIAL
        self._reason = ""
        self._message = ""
        self._peer: peer_mod.PeerCli | None = None
        self._peer_checked = False  # 見つけ方の結果（見つからなかった場合も含む）を持っているか
        self._peer_message = ""
        self._service: Any = None
        self._token = 0
        self._active_gen: int | None = None
        self._utt: _Utterance | None = None
        self._restart_once = False  # 落ちた後の、次の open で1回だけ起こし直す印
        self._closed = False
        self._view_search = False
        self._prompt_version = ""
        self._seq = 0
        self._done_ids: list[str] = []

    # ---------------------------------------------------------------- 画面への知らせ

    def _send(self, event: dict[str, Any]) -> None:
        try:
            self._notify(event)
        except Exception:  # noqa: BLE001
            pass

    def _announce(self) -> None:
        self._send({"type": "voice_state", **self._state_view()})

    def _state_view(self) -> dict[str, Any]:
        with self._lock:
            comfort = self._comfort()
            # ボタンを出すのは、相手の CLI に voice-serve があると分かってから（無い環境で、押せないボタンがちらつかないように）
            available = self._state in (STARTING, IDLE, RECORDING, TRANSCRIBING, CORRECTING, CANCELLING, CRASHED)
            message = self._message
            if self._state in (INITIAL, SEARCHING, STARTING) and not message:
                message = PREPARING_MESSAGE
            self._seq += 1  # 画面は、通し番号が古い知らせ（後から届いた前の状態）を捨てる
            return {
                "seq": self._seq,
                "state": self._state,
                "available": available and comfort.voice_enabled,
                "ready": self._state == IDLE,
                "gen": self._active_gen,
                "reason": self._reason,
                "message": ai_view.shown(message),
                "button_mode": comfort.voice_button_mode,
                "llm_correct": comfort.voice_llm_correct,
            }

    def _set(self, state: str, *, message: str = "", reason: str = "") -> None:
        with self._lock:
            self._state = state
            self._message = message
            self._reason = reason
        self._announce()

    # ---------------------------------------------------------------- 見る

    def view(self, *, check: bool = False) -> dict[str, Any]:
        """今の状態と、設定の窓の「音声入力」タブに出す値（設定の4項目・今使えるか・見つけた場所・部品の版・案内）。読むだけ（起動はしない）。
        ``check`` が真で、まだ探していなければ、別のスレッドで相手の CLI を探すだけ（子プロセスは起こさない）。終わったら ``voice_state`` を知らせる。"""
        if check:
            self._check_in_background()
        comfort = self._comfort()
        state = self._state_view()
        with self._lock:
            peer = self._peer
            found: dict[str, Any] | None = None
            if peer is not None:
                found = {
                    "path": ai_view.shown(str(peer.cli), 500), "how": peer.found_by, "how_label": peer.found_label,
                    "version": ai_view.shown(peer.version or ""), "component_version": ai_view.shown(peer.component_version or ""),
                    "voice_serve": peer.has(OPERATION),
                }
            usable = self._state in (IDLE, RECORDING, TRANSCRIBING, CORRECTING, CANCELLING, STARTING)
            status = self._message if self._state in (UNAVAILABLE, CRASHED) else (self._peer_message if self._peer is None and self._peer_checked else "")
        return {
            "ok": True, **state,
            "settings": {name: getattr(comfort, name) for name in VOICE_FIELDS},
            "found": found, "usable": usable, "checked": self._peer_checked, "status": ai_view.shown(status),
            "engine_note": ENGINE_NOTE,
        }

    def _check_in_background(self) -> None:
        with self._lock:
            if self._peer_checked or self._view_search or self._closed or self._state in (SEARCHING, STARTING):
                return
            self._view_search = True
        threading.Thread(target=self._check_only, name="voice-check", daemon=True).start()

    def _check_only(self) -> None:
        try:
            found = self._hooks.find(PRODUCT, self._comfort().voice_partspilot_cli)
        except Exception:  # noqa: BLE001 - 探せなくても、設定の窓は開く
            found = peer_mod.PeerNotFound(PRODUCT, peer_mod.NOT_FOUND_MESSAGE.format(product=PRODUCT))
        with self._lock:
            self._view_search = False
            if self._closed:
                return
            if isinstance(found, peer_mod.PeerCli):
                self._peer, self._peer_checked, self._peer_message = found, True, ""
            else:
                self._peer, self._peer_checked, self._peer_message = None, True, found.message
        self._announce()

    # ---------------------------------------------------------------- 開く（AI の欄を開いたとき）

    def open(self) -> dict[str, Any]:
        """AI の欄を開いたとき。まだ起動していなければ、別のスレッドで探して起こす（窓に1つ）。落ちた後は、1回だけ起こし直す。"""
        with self._lock:
            if self._closed:
                return self.view()
            comfort = self._comfort()
            if not comfort.voice_enabled:
                self._state, self._reason, self._message = UNAVAILABLE, REASON_DISABLED, DISABLED_MESSAGE
            elif self._state == INITIAL or (self._state == CRASHED and self._restart_once):
                self._restart_once = False
                self._state, self._reason, self._message = SEARCHING, "", ""
                threading.Thread(target=self._boot, args=(comfort,), name="voice-boot", daemon=True).start()
        self._announce()
        return self.view()

    def _boot(self, comfort: Comfort) -> None:
        try:
            found = self._hooks.find(PRODUCT, comfort.voice_partspilot_cli)
        except Exception:  # noqa: BLE001
            found = peer_mod.PeerNotFound(PRODUCT, peer_mod.NOT_FOUND_MESSAGE.format(product=PRODUCT))
        with self._lock:
            if self._closed or self._state != SEARCHING:
                return
            if isinstance(found, peer_mod.PeerNotFound):
                self._peer, self._peer_checked, self._peer_message = None, True, found.message
                self._state, self._reason, self._message = UNAVAILABLE, REASON_NOT_FOUND, found.message
            else:
                self._peer, self._peer_checked, self._peer_message = found, True, ""
                if not found.has(OPERATION):  # 音声入力が入っていない環境では、今と何も変わらない（ボタンを出さない）
                    self._state, self._reason, self._message = UNAVAILABLE, REASON_NO_VOICE, NO_VOICE_MESSAGE
                else:
                    self._state, self._reason, self._message = STARTING, "", ""
        if self._state == UNAVAILABLE:
            self._announce()
            return
        self._start_service(found)

    def _start_service(self, found: peer_mod.PeerCli) -> None:
        with self._lock:
            if self._closed:
                return
            self._token += 1
            token = self._token
            self._done_ids.clear()  # 発話の id は、子プロセスを起こすたびに v1 から数え直す。前の起動の id は持ち越さない
            extra: dict[str, Any] = {}
            if self._hooks.stop_wait is not None:
                extra["stop_wait"] = self._hooks.stop_wait
            service = self._hooks.service_factory(
                [str(found.cli)],
                on_event=lambda event: self._on_event(token, event),
                on_closed=lambda reason: self._on_closed(token, reason),
                **extra,
            )
            self._service = service
        self._announce()
        try:
            service.start()
        except Exception:  # noqa: BLE001 - 起こせなかった
            with self._lock:
                if token != self._token:
                    return
                self._service = None
            self._crashed("音声入力を起動できませんでした（PartsPilot の CLI を起動できません）")

    # ---------------------------------------------------------------- 部品から来る行

    def _on_event(self, token: int, event: dict[str, Any]) -> None:
        with self._lock:
            if token != self._token or self._closed:
                return
        kind = event.get("type")
        if kind == "ready":
            llm = event.get("llm_correct")
            version = llm.get("prompt_version") if isinstance(llm, dict) else None
            with self._lock:
                if isinstance(version, str):
                    self._prompt_version = version
                if self._state == STARTING:
                    self._state, self._message, self._reason = IDLE, "", ""
            self._announce()
        elif kind == "level":
            self._on_level(event)
        elif kind == "text":
            self._on_text(event)
        elif kind == "llm_request":
            self._on_llm_request(event)
        elif kind == "text_corrected":
            self._on_corrected(event)
        elif kind == "text_failed":
            self._on_failed(event)
        elif kind == "cancelled":
            self._on_cancelled()
        elif kind == "error":
            self._crashed(guidance(event.get("code"), event.get("message"), platform=self._hooks.platform))
        # accepted・warning・stopped は画面に出さない（stopped は on_closed で扱う）

    def _on_level(self, event: dict[str, Any]) -> None:
        rms = event.get("rms")
        with self._lock:
            utt, gen, state = self._utt, self._active_gen, self._state
        if state != RECORDING or utt is None or utt.discard or gen is None:
            return
        value = float(rms) if isinstance(rms, int | float) and not isinstance(rms, bool) else 0.0
        self._send({"type": "voice_level", "gen": gen, "rms": max(0.0, min(1.0, value))})

    def _on_text(self, event: dict[str, Any]) -> None:
        with self._lock:
            utt = self._utt
            if utt is None:
                return
            if isinstance(event.get("id"), str):
                if event["id"] in self._done_ids:  # もう終えた発話の、遅れて来た文字：今の録音には使わない
                    return
                utt.id = event["id"]
            correcting = event.get("correcting") is True and utt.correct and not utt.discard
            discard = utt.discard
            gen = utt.gen
            if not correcting:
                self._finish_utterance()
        text = event.get("text")
        if not discard and isinstance(text, str) and text:
            self._send({
                "type": "voice_text", "gen": gen, "id": ai_view.shown(event.get("id") or "", 40), "text": ai_view.shown(text),
                "correcting": bool(correcting),
            })
        if event.get("limit") is True and not discard:  # 60 秒の上限で、部品が自分で止めた（こちらの stop を待たずに text が来る）
            self._send({"type": "voice_notice", "gen": gen, "message": LIMIT_NOTICE})
        if correcting:
            self._set(CORRECTING, message="LLM で補正しています")
        elif self._state in (RECORDING, TRANSCRIBING, CANCELLING):
            self._set(IDLE)  # 録音中のまま text が来る（上限で自動で止まった）ときも、待ちへ戻す

    def _finish_utterance(self) -> None:
        """発話を終える（鍵を持って呼ぶ）。終えた発話の id は覚えておく（遅れて来た知らせを、次の録音に使わないため）。"""
        if self._utt is not None and self._utt.id is not None:
            self._done_ids.append(self._utt.id)
            del self._done_ids[:-16]
        self._utt = None
        self._active_gen = None

    def _on_corrected(self, event: dict[str, Any]) -> None:
        with self._lock:
            utt = self._utt
            if utt is None or utt.id is None or event.get("id") != utt.id:
                return  # 今の発話の id と合わない（前の発話の遅れて来た知らせ）：今の録音を終わらせない
            gen = utt.gen if utt is not None else None
            discard = utt.discard if utt is not None else True
            self._finish_utterance()
        if gen is not None and not discard:
            text, before = event.get("text"), event.get("before")
            rejected = event.get("rejected")
            self._send({
                "type": "voice_corrected", "gen": gen, "id": ai_view.shown(event.get("id") or "", 40),
                "text": ai_view.shown(text) if isinstance(text, str) else "",
                "before": ai_view.shown(before) if isinstance(before, str) else "",
                "changed": event.get("changed") is True, "rejected": ai_view.shown(rejected, 40) if isinstance(rejected, str) else None,
            })
        self._set(IDLE)

    def _on_failed(self, event: dict[str, Any]) -> None:
        with self._lock:
            utt = self._utt
            gen = utt.gen if utt is not None else None
            discard = utt.discard if utt is not None else True
            self._finish_utterance()
        if gen is not None and not discard:
            code = event.get("code")
            if code == "audio_too_short":
                text = guidance(code, None, platform=self._hooks.platform)
            else:
                text = guidance(code, event.get("message"), platform=self._hooks.platform)
            self._send({"type": "voice_failed", "gen": gen, "code": ai_view.shown(code if isinstance(code, str) else "", 60), "message": text})
        self._set(IDLE)

    def _on_cancelled(self) -> None:
        with self._lock:
            if self._utt is not None and not self._utt.discard:
                return  # 今の録音の取り消しではない（前の録音の遅れて来た知らせ）
            self._finish_utterance()
        self._set(IDLE)

    # ---------------------------------------------------------------- 落ちた

    def _on_closed(self, token: int, reason: str) -> None:
        with self._lock:
            if token != self._token or self._closed:
                return
            already = self._state == CRASHED
        if not already:
            self._crashed(CRASH_MESSAGE)

    def _crashed(self, message: str) -> None:
        with self._lock:
            utt = self._utt
            if utt is not None:
                utt.cancel_event.set()
            self._utt = None
            gen = self._active_gen
            self._active_gen = None
            self._restart_once = True
            self._state, self._message, self._reason = CRASHED, message, ""
        if gen is not None:
            self._send({"type": "voice_failed", "gen": gen, "code": "service_down", "message": ai_view.shown(message)})
        self._announce()

    # ---------------------------------------------------------------- 画面からの操作

    def _tab_problem(self, gen: object) -> dict[str, Any] | None:
        if isinstance(gen, bool) or not isinstance(gen, int):
            return _failure(CODE_NO_TAB, "このタブは開いていません")
        target = self._target_of(gen)
        if target is None or target.closed:
            return _failure(CODE_NO_TAB, "このタブは開いていません")
        return None

    def start(self, gen: object) -> dict[str, Any]:
        """録音を始める。使える状態（ready 後・録音していない）で、そのタブの AI の作業が動いていないときだけ。"""
        problem = self._tab_problem(gen)
        if problem is not None:
            return problem
        assert isinstance(gen, int)
        pane = self._pane_of(gen)
        if pane is not None and pane.running:
            return _failure(CODE_AI_RUNNING, "AI の作業が実行中の間は、音声入力を使用できません")
        with self._lock:
            if self._state != IDLE or self._service is None:
                if self._state in (RECORDING, TRANSCRIBING, CORRECTING, CANCELLING):
                    return _failure(CODE_BUSY, "音声入力は使用中です（録音は同時に1つだけです）")
                return _failure(CODE_NOT_READY, self._message or PREPARING_MESSAGE)
            service = self._service
            self._utt = _Utterance(gen)
            self._active_gen = gen
            self._state, self._message, self._reason = RECORDING, "", ""
        if not service.send({"type": "start"}):
            with self._lock:
                self._utt = None
                self._active_gen = None
            self._crashed(CRASH_MESSAGE)
            return _failure(CODE_WRITE_FAILED, "音声入力に送信できませんでした")
        self._announce()
        return {"ok": True, **self._state_view()}

    def _context(self, gen: int) -> list[dict[str, str]]:
        pane = self._pane_of(gen)
        history = list(pane.history) if pane is not None else []
        items = history[-CONTEXT_ITEMS:]  # 直近の12件（新しい順に数えて切り、古い順に渡す）
        return [{"role": role, "content": text[:CONTEXT_CHARS]} for role, text in items if role in ("user", "assistant") and text]

    def stop(self, gen: object, profile_id: object = None) -> dict[str, Any]:
        """録音を止める。LLM で直す設定がオンで、機器のフォルダにこの主のプロファイルの許可があれば ``correct: true`` と ``context`` を付ける。"""
        problem = self._tab_problem(gen)
        if problem is not None:
            return problem
        assert isinstance(gen, int)
        with self._lock:
            utt = self._utt
            if self._state != RECORDING or utt is None or utt.gen != gen or self._service is None:
                return _failure(CODE_NOT_RECORDING, "録音していません")
            service = self._service
        comfort = self._comfort()
        message: dict[str, Any] = {"type": "stop", "correct": False}
        notice = ""
        eligible: vc.Eligible | None = None
        if comfort.voice_llm_correct:
            target = self._target_of(gen)
            device = target.device_name if target is not None and target.in_device_list else ""
            direct = serial_direct.direct_of(target) if target is not None else None  # REQ-80：直接つないだシリアルは「シリアル」フォルダの許可で決める
            if self._locations is None:
                notice = vc.FOLDER_MESSAGE
            else:
                chosen = profile_id if isinstance(profile_id, str) and profile_id else None
                checked = vc.check(self._locations, device, chosen, self._hooks.env, direct)
                if isinstance(checked, vc.Declined):
                    notice = checked.message
                else:
                    eligible = checked
            if eligible is not None:
                message = {"type": "stop", "correct": True, "context": self._context(gen)}
        with self._lock:
            utt.correct = eligible is not None
            utt.eligible = eligible
            self._state, self._message, self._reason = TRANSCRIBING, "テキストに変換しています", ""
        if not service.send(message):
            self._crashed(CRASH_MESSAGE)
            return _failure(CODE_WRITE_FAILED, "音声入力に送信できませんでした")
        if notice:
            self._send({"type": "voice_notice", "gen": gen, "message": ai_view.shown(notice)})
        self._announce()
        return {"ok": True, "correcting": eligible is not None, "notice": ai_view.shown(notice), **self._state_view()}

    def cancel(self, gen: object) -> dict[str, Any]:
        """Esc：録音中は ``cancel`` を送る。文字にしている間・直している間は、来る文字を捨て、直しの返事は ``error``（取り消し）で戻す。"""
        problem = self._tab_problem(gen) if gen is not None else None
        if problem is not None:
            return problem
        with self._lock:
            utt = self._utt
            state = self._state
            service = self._service
            if utt is None or state not in (RECORDING, TRANSCRIBING, CORRECTING) or (isinstance(gen, int) and utt.gen != gen):
                return {"ok": True, "cancelled": False}
            utt.discard = True
            utt.cancel_event.set()
            if state == RECORDING:
                self._state, self._message = CANCELLING, "取り消しています"
        if state == RECORDING and service is not None:
            service.send({"type": "cancel"})
            self._announce()
            timer = threading.Timer(self._hooks.cancel_wait, self._cancel_timeout, args=(utt,))
            timer.daemon = True
            timer.start()
        elif state in (TRANSCRIBING, CORRECTING):
            self._send({"type": "voice_notice", "gen": utt.gen, "message": "取り消しました"})
        return {"ok": True, "cancelled": True}

    def tab_closed(self, gen: int) -> None:
        """タブを閉じた・切断したとき：そのタブの録音・直しがあれば取り消す（文字は、閉じたタブへは入れない）。"""
        with self._lock:
            utt = self._utt
            mine = utt is not None and utt.gen == gen
        if mine:
            self.cancel(None)

    def _cancel_timeout(self, utt: _Utterance) -> None:
        """取り消したのに部品が返さないとき、待ちへ戻す。"""
        with self._lock:
            if self._utt is not utt or self._state != CANCELLING:
                return
            self._finish_utterance()
        self._set(IDLE)

    # ---------------------------------------------------------------- 直し（llm_request）

    def _on_llm_request(self, event: dict[str, Any]) -> None:
        with self._lock:
            utt = self._utt
            service = self._service
            allowed = (
                utt is not None and utt.correct and utt.eligible is not None and not utt.request_taken and not utt.discard
                and isinstance(event.get("id"), str) and event.get("id") == utt.id
            )
            if utt is not None and allowed:
                utt.request_taken = True
        if service is None:
            return
        request_id = event.get("id") if isinstance(event.get("id"), str) else ""
        if not allowed or utt is None:
            # 頼んでいない発話・形が違うもの・取り消し済みは、送らずに error を戻す（部品は直す前の文字を返す）
            reason = CANCEL_MESSAGE if utt is not None and utt.discard else NOT_ASKED_MESSAGE
            service.send({"type": "llm_response", "id": request_id, "error": reason})
            return
        threading.Thread(target=self._llm_worker, args=(service, utt, dict(event)), name="voice-correct", daemon=True).start()

    def _llm_worker(self, service: Any, utt: _Utterance, event: dict[str, Any]) -> None:
        assert utt.eligible is not None and self._locations is not None
        eligible, locations = utt.eligible, self._locations
        pane = self._pane_of(utt.gen)
        task = pane.task if pane is not None and pane.running else None
        peer = self._peer
        version = (peer.component_version or peer.version) if peer is not None else None
        holder: dict[str, vc.Correction] = {}
        done = threading.Event()

        def call() -> None:
            try:
                holder["result"] = vc.correct(eligible, event, locations=locations, task=task, env=self._hooks.env, part_version=version or vc.PART_VERSION)
            except Exception as exc:  # noqa: BLE001 - 想定外の誤りは、直さずに error にする
                holder["result"] = vc.Correction(False, vc.KIND_FAILED, error=f"補正の途中でエラーが発生しました（{type(exc).__name__}）")
            finally:
                done.set()

        threading.Thread(target=call, name="voice-correct-gateway", daemon=True).start()
        deadline = time.monotonic() + self._hooks.reply_timeout
        while not done.is_set():
            if utt.cancel_event.is_set() or time.monotonic() >= deadline:
                break
            done.wait(0.02)
        if done.is_set() and not utt.cancel_event.is_set():
            result = holder["result"]
            response: dict[str, Any] = {"type": "llm_response", "id": event.get("id")}
            if result.ok and result.content is not None:
                response["content"] = result.content
            else:
                response["error"] = result.error or "補正できませんでした"
                self._notify_error(utt.gen, result)
        elif utt.cancel_event.is_set():
            response = {"type": "llm_response", "id": event.get("id"), "error": CANCEL_MESSAGE}
        else:
            response = {"type": "llm_response", "id": event.get("id"), "error": REPLY_TIMEOUT_MESSAGE}
            self._send({"type": "voice_notice", "gen": utt.gen, "message": REPLY_TIMEOUT_MESSAGE})
        with self._lock:
            if utt.responded:
                return
            utt.responded = True
        service.send(response)  # 遅れて来た関所の返事は、ここでは読まない（捨てる）

    def _notify_error(self, gen: int, result: vc.Correction) -> None:
        self._send({"type": "voice_notice", "gen": gen, "message": ai_view.shown(result.error or "")})

    # ---------------------------------------------------------------- 設定の保存・止める

    def settings_save(self, values: object) -> dict[str, Any]:
        """設定の窓の「音声入力」タブの保存（4項目だけ）。保存したら、動いている子プロセスを止める（次に AI の欄を開いたときから新しい設定で動く）。"""
        try:
            updated, _parsed = comfort_edit.save_voice(self._config_file, values)
        except comfort_edit.ComfortEditError as exc:
            return _failure(exc.code, exc.message)
        if self._on_saved is not None:
            self._on_saved(updated.comfort)
        self._reset_for_new_settings()
        return self.view()

    def _reset_for_new_settings(self) -> None:
        with self._lock:
            service = self._service
            self._token += 1  # 古い子プロセスの知らせは捨てる
            self._done_ids.clear()  # 次の起動は id を v1 から数え直す
            self._service = None
            self._utt = None
            self._active_gen = None
            self._state, self._message, self._reason = INITIAL, "", ""
            self._peer, self._peer_checked, self._peer_message = None, False, ""
            self._restart_once = False
        if service is not None:
            threading.Thread(target=self._stop_quietly, args=(service,), name="voice-stop", daemon=True).start()
        self._announce()

    def _stop_quietly(self, service: Any) -> None:
        try:
            service.stop()
        except Exception:  # noqa: BLE001
            pass

    def shutdown(self) -> None:
        """窓を閉じるとき：必ず止める（子プロセスを残さない）。標準入力を閉じて待ち、終わらなければ子のまとめを終わらせる。"""
        with self._lock:
            self._closed = True
            service = self._service
            self._service = None
            self._token += 1
            utt = self._utt
            if utt is not None:
                utt.cancel_event.set()
        if service is not None:
            try:
                service.stop()
            except Exception:  # noqa: BLE001
                pass


def _failure(code: str, message: str, **extra: Any) -> dict[str, Any]:
    return {"ok": False, "code": code, "message": message, **extra}


__all__ = ["VoiceHooks", "VoiceHub", "guidance"]
