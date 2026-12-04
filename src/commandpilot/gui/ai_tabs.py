"""AI が新しいタブを開く（ADR-0036 決定1・4。REQ-67 の4・8）。経路 A（登録の経路で新しく接続する）の、画面の側の口。

調査の流れ（``flows/hop_route.py``）が ``open_new`` を呼ぶと、ここがタブを作らせて接続させ、結果を流れへ返す。今の ``PromptBroker`` （``asker.py``）と同じ作りで、
流れのスレッドが頼みの番号を作って待ち、画面からの答えで目を覚ます。

1. ``open_new``：頼みの番号を作り、画面へ ``ai_open_tab``（頼みの番号・機器名・元のタブ）を送る。
2. 画面は後ろでタブを作り、頼みの番号つきで機器一覧の接続をする（``Api.connect`` の引数 ``ai_request``）。元のタブの表示は奪わない。
3. ブリッジの接続の処理（``bridge.py``）が結果をここへ答える
   - 開けた：``opened``（接続の通し番号）。流れ側は、最初のプロンプトを30秒待ってから ``OpenedDevice`` を受け取る。
   - 知らないホストキー：``waiting``。確認の帯は新しいタブに出る（今と同じ画面）。流れ側の待ちは5分まで（人の入力を待つ上限）。元のタブの AI の欄に待ちの文を出す。
   - 違うホストキー・ほかの失敗：``failed``（見分けの結果つき）。届かないなら、一度もつながらなかった空のタブは閉じる。
   - 断る・帯を閉じる・タブを閉じる：画面が ``ai_tab_cancel`` で知らせる。これは「止める」答えになる。
4. 使い回し：``find_open``（機器一覧の X から開いたタブで、つながっていて、AI が動いていなくて、ほかの作業が使用中にしていなくて、AI の番でなくて、
   画面の確認が通るもの。複数あれば通し番号の小さいもの）。**端末ログが一時停止中のタブは使い回さない**（REQ-79。ADR-0036 決定1 への例外。
   ``has_paused`` が、一時停止中のタブがあるかを答える）。
5. ``give_back``：AI の番と帯を返す。**タブとつながりは残す**。新しいタブへは何も送らない（exit も送らない）。
6. 見失った：人が新しいタブを閉じた・つながりが切れたとき ``lost()`` が真になる。

承認・質問・中止は、流れが元のタブの「人に聞く口」を使うので、元のタブの AI の欄に出る。
"""

from __future__ import annotations

import secrets
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any, Final

from commandpilot.flows.hop_support import OpenedDevice, OpenFailure, OpenRequest
from commandpilot.safety.gate import first_prompt
from commandpilot.safety.gate import hop as hop_module
from commandpilot.safety.gate.link import GateLink
from commandpilot.safety.gate.screen import check_screen
from commandpilot.settings.devices.model import Device
from commandpilot.terminal import reach as reach_module

Notify = Callable[[dict[str, Any]], None]

HUMAN_WAIT_SECONDS: Final = 300.0  # 人の入力（知らないホストキーの確認など）を待つ上限（REQ-65 の人の入力を待つ上限と同じ5分）
PROMPT_TIMEOUT_SECONDS: Final = 30.0  # つながった後、最初のプロンプトを待つ上限
QUIET_SECONDS: Final = 0.5  # 受け取った文字がこれだけ増えなければ「出力が止まった」
POLL_SECONDS: Final = 1.0  # 中止の印を見る間隔
PROMPT_POLL_SECONDS: Final = 0.1

HOSTKEY_WAIT_TEXT: Final = "新しいタブ {device} のホストキーの確認を待っています"
CANCELLED_TEXT: Final = "新しいタブでの接続が取り消されました"

_REASON_CANCELLED: Final = "cancelled"


@dataclass
class _Request:
    request_id: str
    origin_gen: int
    device: str
    request: OpenRequest
    event: threading.Event = field(default_factory=threading.Event)
    result: tuple[Any, ...] | None = None  # ("opened", gen) | ("failed", reason, unreachable, 人に見せる文)
    waiting: bool = False
    jump_hosts: tuple[str, ...] = ()  # 登録の踏み台（機器名。作業記録に出す）
    done: bool = False  # 流れの側が待つのをやめた（答えが終わった・時間切れ・中止）。以後の答えは無視する


class _Opened:
    """経路 A で開けた（か、使い回す）接続（``flows.hop_support.OpenedDevice``）。"""

    def __init__(self, tabs: AiTabs, gen: int, origin_gen: int, link: GateLink, *, reused: bool) -> None:
        self._tabs = tabs
        self.gen = gen
        self.origin_gen = origin_gen
        self.link = link
        self.reused = reused
        self.jump_hosts: tuple[str, ...] = ()
        self._given_back = False

    def lost(self) -> bool:
        """X を見失ったか（人がタブを閉じた・つながりが切れた）。"""
        return self._tabs.gone(self.gen)

    def give_back(self) -> None:
        """AI の番と「AI が使用中」の帯を返す。タブとつながりは残す。新しいタブへは何も送らない。"""
        if self._given_back:
            return
        self._given_back = True
        try:
            hop_module.release_turn(self.link)  # 番の口を呼んでよいのは送信ゲートの中だけ（import 規則）
        except Exception:  # noqa: BLE001 - 返す処理の失敗で止めない
            pass
        try:
            self.link.close()  # 受け手を外すだけ（セッションは閉じない）
        except Exception:  # noqa: BLE001
            pass
        self._tabs.release(self.gen)

    def close(self) -> None:
        """名前が合わなかったとき：新しく開いたタブを閉じる（使い回したものは閉じない）。"""
        self.give_back()
        if not self.reused:
            self._tabs.close_tab(self.gen)

    def notice_stuck(self, text: str) -> None:
        """AI 用のシェルを抜けられなかったとき：その接続（新しいタブ）の帯に出す。"""
        self._tabs.notice(self.gen, text)


class AiTabs:
    """AI が開くタブの頼み・答え・使用中の印を持つ。ブリッジが1つ持つ。

    ``live_of``：接続の通し番号から、ブリッジの接続（``bridge._Live``）を引く関数。``candidates``：機器一覧の機器名から、その機器の接続の並びを引く関数。
    ``pane_running``：そのタブで AI の作業が動いているか。``close_tab``：新しいタブを閉じる口（ブリッジが切断する）。
    """

    def __init__(
        self,
        notify: Notify,
        *,
        live_of: Callable[[int], Any],
        candidates: Callable[[str], Sequence[Any]],
        pane_running: Callable[[int], bool],
        close_live: Callable[[int], None],
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        human_wait: float = HUMAN_WAIT_SECONDS,
        prompt_timeout: float = PROMPT_TIMEOUT_SECONDS,
        poll: float = POLL_SECONDS,
    ) -> None:
        self._notify = notify
        self._live_of = live_of
        self._candidates = candidates
        self._pane_running = pane_running
        self._close_live = close_live
        self._clock = clock
        self._sleep = sleep
        self._human_wait = human_wait
        self._prompt_timeout = prompt_timeout
        self._poll = poll
        self._lock = threading.Lock()
        self._requests: dict[str, _Request] = {}
        self._borrowed: dict[int, int] = {}  # 使用中のタブの通し番号 → 元のタブの通し番号
        self._links: dict[int, GateLink] = {}  # 使用中のタブの通し番号 → 流れが使っているつなぎ（元のタブから手動に切り替えるときに使う）

    # ---------------------------------------------------------------- 流れから

    def open_new(self, origin_gen: int, device: Device, request: OpenRequest) -> OpenedDevice | OpenFailure:
        """X の登録どおりに新しいタブで接続する（流れのスレッドから）。開けたら ``OpenedDevice``、失敗なら ``OpenFailure``。"""
        item = _Request(secrets.token_urlsafe(9), origin_gen, device.name, request, jump_hosts=tuple(device.jump_hosts))
        with self._lock:
            self._requests[item.request_id] = item
        self._notify({
            "type": "ai_open_tab", "id": item.request_id, "device_name": device.name, "origin_gen": origin_gen,
            "origin_device": request.origin_device,
        })
        try:
            result = self._wait(item)
            answered = item.result
            if isinstance(result, OpenFailure) and answered is not None and answered[0] == "opened":
                self.release(int(answered[1]))  # 開けた答えの後で止まった（中止・時間切れ）：付けた使用中の印を返す
            return result
        finally:
            with self._lock:
                item.done = True
                self._requests.pop(item.request_id, None)

    def _wait(self, item: _Request) -> OpenedDevice | OpenFailure:
        deadline = self._clock() + self._human_wait
        was_waiting = False
        while True:
            if item.event.wait(self._poll):
                break
            if item.waiting and not was_waiting:  # 人の確認の待ちに入った：上限を数え直す
                was_waiting = True
                deadline = self._clock() + self._human_wait
            cancel = item.request.should_cancel
            if cancel is not None and _truthy(cancel):
                return OpenFailure(_REASON_CANCELLED, "中止されました", False)
            if self._clock() >= deadline:
                return OpenFailure(reach_module.OTHER, "新しいタブの接続を待つ上限（5分）に達しました", False)
        result = item.result
        if result is None:
            return OpenFailure(reach_module.OTHER, CANCELLED_TEXT, False)
        if result[0] == "failed":
            _kind, reason, unreachable, text = result
            return OpenFailure(reason, text or reach_module.REASON_TEXTS.get(reason, "接続できませんでした"), bool(unreachable))
        return self._after_opened(item, int(result[1]))

    def _after_opened(self, item: _Request, gen: int) -> OpenedDevice | OpenFailure:
        """開けたタブで、最初のプロンプトを待つ（30秒。出なければ「それ以外」で止める）。使用中の印は、答えた時点（opened）で付いている。"""
        live = self._live_of(gen)
        opened = getattr(live, "opened", None) if live is not None else None
        if opened is None:
            self.release(gen)
            return OpenFailure(reach_module.OTHER, "新しいタブが閉じられました", False)
        try:
            link = GateLink.of(opened)
        except Exception:  # noqa: BLE001 - つなぎを作れないタブは使わない
            self.release(gen)
            return OpenFailure(reach_module.OTHER, "新しいタブのつなぎを作れませんでした", False)
        failure = self._wait_for_prompt(item, link, opened)
        if failure is not None:
            link.close()
            self.release(gen)
            self.notice(gen, f"{failure.text}。AI は止まりました。画面を確認してください")
            return failure
        result = _Opened(self, gen, item.origin_gen, link, reused=False)
        result.jump_hosts = item.jump_hosts
        self._remember_link(gen, link)
        return result

    def _wait_for_prompt(self, item: _Request, link: GateLink, opened: Any) -> OpenFailure | None:
        """出力が止まり、画面の最後の行がプロンプトとして覚えられたら戻る。上限で出なければ失敗にする（何も送らない）。共通の処理は safety/gate/first_prompt.py。"""
        verdict = first_prompt.wait_for_first_prompt(
            link, opened.session, timeout=self._prompt_timeout, quiet=QUIET_SECONDS, poll=PROMPT_POLL_SECONDS, clock=self._clock,
            sleep=self._sleep, should_cancel=item.request.should_cancel,
        )
        if verdict == first_prompt.READY:
            return None
        if verdict == first_prompt.CLOSED:
            return OpenFailure(reach_module.OTHER, "最初のプロンプトの前に、接続が閉じられました", False)
        if verdict == first_prompt.CANCELLED:
            return OpenFailure(_REASON_CANCELLED, "中止されました", False)
        return OpenFailure(
            reach_module.NO_PROMPT, reach_module.REASON_TEXTS.get(reach_module.NO_PROMPT, "最初のプロンプトが出ません"), False,
        )

    def find_open(self, origin_gen: int, device: Device) -> OpenedDevice | None:
        """X のタブがもう開いていて使い回せるなら、その OpenedDevice。複数あれば通し番号の小さいもの。

        確かめと使用中の印付けは、1回のロックの中で行う（同じタブを別の作業が選ばない）。印を付けた後で、人が AI 調査を押していないかをもう一度見る
        （ai_pane の始めの側も、印を付けた後で使用中かを見る。どちらかが必ず相手に気づく）。"""
        for live in sorted(self._candidates(device.name), key=lambda item: item.gen):
            if live.gen == origin_gen or not self._reusable(live):
                continue
            if not self._reserve(live, origin_gen):
                continue
            if self._pane_running(live.gen) or live.ai_turn:  # 印を付けた後の見直し
                self._unreserve(live)
                continue
            link = None
            try:
                link = GateLink.of(live.opened)
                state = link.screen_state()
                usable = state is not None and check_screen(state).ok
            except Exception:  # noqa: BLE001 - 画面を読めないタブは使い回さない
                usable = False
            if not usable:
                self._unreserve(live)
                if link is not None:
                    link.close()
                continue
            self._announce_borrowed(live.gen, origin_gen, "")
            result = _Opened(self, live.gen, origin_gen, link, reused=True)
            result.jump_hosts = tuple(device.jump_hosts)
            self._remember_link(live.gen, link)
            return result
        return None

    @staticmethod
    def _log_paused(live: Any) -> bool:
        """そのタブの端末ログが、人に一時停止されているか。読めないときは偽（今までどおりの扱い）。"""
        try:
            return getattr(live.opened.log, "state", None) == "paused"
        except Exception:  # noqa: BLE001
            return False

    def has_paused(self, origin_gen: int, device: Device) -> bool:
        """X の、機器一覧から開いて今つながっているタブ（元のタブ自身を除く）に、端末ログが一時停止中のものがあるか（REQ-79）。"""
        for live in self._candidates(device.name):
            if live.gen == origin_gen or live.opened is None or live.closed or not live.in_device_list:
                continue
            if self._log_paused(live):
                return True
        return False

    def _reusable(self, live: Any) -> bool:
        """機器一覧の X から開いた・つながっている・AI が動いていない・AI の番ではない（使用中でないことは _reserve が見る）。"""
        if live.opened is None or live.closed or not live.in_device_list:
            return False
        if self._log_paused(live):  # 端末ログが一時停止中：使い回さない（REQ-79）
            return False
        return not (self._pane_running(live.gen) or live.ai_turn)

    def _reserve(self, live: Any, origin_gen: int) -> bool:
        """使用中でなければ、使用中の印を付ける（確かめと印付けを1回のロックの中で）。付けたら真。"""
        with self._lock:
            if live.gen in self._borrowed:
                return False
            self._borrowed[live.gen] = origin_gen
        live.borrowed = True
        return True

    def _unreserve(self, live: Any) -> None:
        """帯を出す前に付けた印を、黙って外す。"""
        with self._lock:
            self._borrowed.pop(live.gen, None)
        live.borrowed = False

    # ---------------------------------------------------------------- ブリッジから

    def claim(self, request_id: object, device_name: object) -> str | None:
        """接続の呼び出しに付いてきた頼みの番号が、待っている頼みに当たるときだけ、その番号を返す（機器名も合うこと）。
        接続の準備の前（機器の登録を読む前）に呼ぶ。device_name は、呼び出しの引数にあった機器名（文字でなければ当たらない）。"""
        if not isinstance(request_id, str) or not isinstance(device_name, str):
            return None
        with self._lock:
            item = self._requests.get(request_id)
            if item is None or item.done or item.device != device_name.strip():
                return None
            return item.request_id

    def opened(self, request_id: str, gen: int) -> bool:
        """開けた：その通し番号で頼みに答える。答えられたら真。答えたときに、使用中の印を付ける（最初のプロンプトを待つ間も、人や別の作業に取られない）。"""
        with self._lock:
            item = self._requests.get(request_id)
            if item is None or item.done or item.result is not None:
                return False
            item.result = ("opened", gen)
            self._borrowed[gen] = item.origin_gen
        live = self._live_of(gen)
        if live is not None:
            live.borrowed = True
        self._announce_borrowed(gen, item.origin_gen, item.request.origin_device)
        item.event.set()
        return True

    def failed(self, request_id: str, reason: str, text: str = "") -> bool:
        """開けなかった：見分けの結果（届かないか）と、本当の失敗の文つきで答える。答えられたら真。"""
        return self._answer(request_id, ("failed", reason, reason in reach_module.UNREACHABLE_REASONS, text))

    def waiting(self, request_id: str) -> bool:
        """知らないホストキーの確認待ち：元のタブの AI の欄に待ちの文を出す（流れが帯へ出す）。待っている頼みなら真。"""
        with self._lock:
            item = self._requests.get(request_id)
            if item is None or item.done:
                return False
            item.waiting = True
        text = HOSTKEY_WAIT_TEXT.format(device=item.device)
        callback = item.request.on_wait
        if callback is not None:
            try:
                callback(text)
            except Exception:  # noqa: BLE001 - 帯の表示の失敗で、接続を止めない
                pass
        return True

    def cancel(self, request_id: object) -> bool:
        """画面から：断る・帯を閉じる・タブを閉じる。これは「止める」答えになる（知らないホストキーを受け入れない）。"""
        if not isinstance(request_id, str):
            return False
        with self._lock:
            item = self._requests.get(request_id)
            hostkey = item is not None and item.waiting  # 知らないホストキーの確認を待っていたときだけ、その理由にする
        if hostkey:
            return self._answer(request_id, ("failed", reach_module.HOST_KEY_UNKNOWN, False, reach_module.REASON_TEXTS[reach_module.HOST_KEY_UNKNOWN]))
        return self._answer(request_id, ("failed", _REASON_CANCELLED, False, CANCELLED_TEXT))

    def cancel_origin(self, origin_gen: int) -> None:
        """元のタブが閉じた：そのタブから出ている頼みを取り消す。"""
        with self._lock:
            ids = [item.request_id for item in self._requests.values() if item.origin_gen == origin_gen]
        for request_id in ids:
            self._answer(request_id, ("failed", reach_module.OTHER, False, "元のタブが閉じられました"))

    def _answer(self, request_id: str, result: tuple[Any, ...]) -> bool:
        with self._lock:
            item = self._requests.get(request_id)
            if item is None or item.done or item.result is not None:
                return False
            item.result = result
        item.event.set()
        return True

    # ---------------------------------------------------------------- 使用中の印・帯

    def _remember_link(self, gen: int, link: GateLink) -> None:
        with self._lock:
            self._links[gen] = link

    def switch_to_manual_from(self, origin_gen: int) -> None:
        """元のタブで「手動に切り替える」が押された：その元のタブから借りている新しいタブのつなぎも、手動にする
        （AI の番を持ち続けない。作業の終わりに、新しいタブの AI 用のシェルへ exit を混ぜない。REQ-63）。"""
        with self._lock:
            links = [self._links[gen] for gen, origin in self._borrowed.items() if origin == origin_gen and gen in self._links]
        for link in links:
            try:
                link.switch_to_manual()
            except Exception:  # noqa: BLE001 - 手動への切り替えの失敗で、元のタブの切り替えを止めない
                pass

    def is_borrowed(self, gen: int) -> bool:
        with self._lock:
            return gen in self._borrowed

    def borrowed_from(self, gen: int) -> int | None:
        with self._lock:
            return self._borrowed.get(gen)

    def _announce_borrowed(self, gen: int, origin_gen: int, origin_device: str) -> None:
        """「AI が使用中」の帯を出す（印は _reserve・opened が付けている）。"""
        live = self._live_of(gen)
        if live is not None:
            live.borrowed = True
        if not origin_device:  # 使い回しのとき：元のタブの機器名を引く
            origin = self._live_of(origin_gen)
            origin_device = str(getattr(origin, "device_name", "") or "") if origin is not None else ""
        self._notify({"type": "ai_borrowed", "gen": gen, "active": True, "origin_gen": origin_gen, "origin_device": origin_device})

    def release(self, gen: int) -> None:
        """使用中の印と帯を返す（タブとつながりは残す）。"""
        with self._lock:
            was = self._borrowed.pop(gen, None)
            self._links.pop(gen, None)
        live = self._live_of(gen)
        if live is not None:
            live.borrowed = False
        if was is not None:
            self._notify({"type": "ai_borrowed", "gen": gen, "active": False, "origin_gen": was, "origin_device": ""})

    def forget_tab(self, gen: int) -> None:
        """タブが閉じた（切れた）：使用中の印を捨てる（画面のタブはもう無いので、帯の知らせは送らない）。"""
        with self._lock:
            self._borrowed.pop(gen, None)
            self._links.pop(gen, None)

    def gone(self, gen: int) -> bool:
        live = self._live_of(gen)
        if live is None or live.closed or live.opened is None:
            return True
        return bool(getattr(live.opened.session, "is_closed", False))

    def notice(self, gen: int, text: str) -> None:
        """そのタブの帯に文を出す（失敗の理由・AI 用のシェルを抜けられなかったこと）。"""
        self._notify({"type": "ai_tab_notice", "gen": gen, "level": "warning", "text": text})

    def close_tab(self, gen: int) -> None:
        self._close_live(gen)
        self._notify({"type": "ai_tab_closed", "gen": gen})


def _truthy(call: Callable[[], bool]) -> bool:
    try:
        return bool(call())
    except Exception:  # noqa: BLE001 - 印の見張りの誤りで、接続を止めも壊しもしない
        return False


__all__ = ["HOSTKEY_WAIT_TEXT", "HUMAN_WAIT_SECONDS", "PROMPT_TIMEOUT_SECONDS", "AiTabs"]
