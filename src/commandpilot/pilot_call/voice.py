"""PartsPilot の音声入力（``partspilot-cli pilot-call voice-serve``）の子プロセス（ADR-0032 決定2。REQ-59）。

長く動くサービスを子プロセスで1つ起こし、標準入出力の1行1つの JSON だけでつなぐ（ポートは開かない・シェルは使わない）。
呼び方の取り決めは PartsPilot の ``docs/voice/calling.md``（写しが ``third_party_src/partspilot-a1ef5d5/`` にある）。

- 起動：依頼のファイル（``voice-serve``。``llm`` は ``off``）を一時フォルダに書き、``<CLI> pilot-call voice-serve --request <ファイル>`` を起こす。
  標準エラーは捨てる。環境変数（``PARTSPILOT_VOICE_TEST_AUDIO`` など）は、API キーの類を除いて子へ渡す。依頼のファイルは、子が終わったら消す
- 読む：別のスレッドで1行ずつ。**部品の出力は信用しないデータ**：1行が 1MiB を超えた行・JSON でない行・オブジェクトでない行・知らない ``type`` の行は
  捨てて続ける。知っている ``type`` の行だけを ``on_event`` に渡す（渡すだけ。中の文をコマンドとして動かさない）
- 書く：``start``・``stop``・``cancel``・``llm_response`` を1行の JSON にして、書き込み用の鍵の中で書く（止めるほうは、この鍵を待たない）
- 止める：標準入力を閉じることだけ。閉じて ``stop_wait`` 秒（既定 30）で終わらなければ、子のまとめを終わらせる
- ``stopped`` も ``error`` も無いまま終わったら「落ちた」（``on_closed`` に ``crashed``）
"""

from __future__ import annotations

import json
import secrets
import shutil
import tempfile
import threading
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, Final

from commandpilot.pilot_call import peer

MAX_LINE_BYTES: Final = 1024 * 1024  # 1MiB（改行を含む）。部品が出す行も、こちらが書く行も、この上限
STOP_WAIT_SECONDS: Final = 30.0
CALLER_PRODUCT: Final = "CommandPilot"

# 部品が書く行の type（calling.md の2章）。これ以外は捨てる
KNOWN_TYPES: Final = frozenset({
    "accepted", "ready", "recording", "level", "text", "llm_request", "text_corrected", "text_failed", "cancelled", "warning", "stopped", "error",
})
# 呼ぶ側が書く行の type
SENT_TYPES: Final = frozenset({"start", "stop", "cancel", "llm_response"})

CLOSED_STOPPED: Final = "stopped"
CLOSED_ERROR: Final = "error"
CLOSED_CRASHED: Final = "crashed"

OnEvent = Callable[[dict[str, Any]], None]
OnClosed = Callable[[str], None]
Spawn = Callable[[Sequence[str]], Any]


def request_body(*, correlation_id: str, engine: str = "auto", llm_correct: bool = False) -> dict[str, Any]:
    """``voice-serve`` の依頼のファイルの中身（calling.md の1章）。"""
    return {
        "schema": "pilot.call-request",
        "schema_version": "1",
        "operation": "voice-serve",
        "caller": {"product": CALLER_PRODUCT, "correlation_id": correlation_id},
        "llm": "off",
        "params": {"engine": engine, "llm_correct": llm_correct},
    }


def read_lines(stream: Any, on_line: Callable[[bytes], None]) -> None:
    """1行ずつ読む。1行が ``MAX_LINE_BYTES`` を超えたら、その行を改行まで読み捨てて続ける。"""
    while True:
        chunk = stream.readline(MAX_LINE_BYTES + 1)
        if not chunk:
            return
        if len(chunk) > MAX_LINE_BYTES:  # 改行を含めて上限を超える行：改行まで読み捨てる
            while not chunk.endswith(b"\n"):
                chunk = stream.readline(MAX_LINE_BYTES + 1)
                if not chunk:
                    return
            continue
        on_line(chunk)


def parse_line(raw: bytes) -> dict[str, Any] | None:
    """1行を、知っている type の JSON のオブジェクトにする。捨てる行（JSON でない・オブジェクトでない・知らない type）は None。"""
    try:
        data = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    kind = data.get("type")
    if not isinstance(kind, str) or kind not in KNOWN_TYPES:
        return None
    return data


class VoiceService:
    """``voice-serve`` の子プロセス1つ。``start`` で起こし、``stop`` で止める。``on_event``・``on_closed`` は読むスレッドから呼ぶ。"""

    def __init__(
        self,
        argv: Sequence[str],
        *,
        on_event: OnEvent,
        on_closed: OnClosed,
        stop_wait: float = STOP_WAIT_SECONDS,
        spawn: Spawn | None = None,
        engine: str = "auto",
    ) -> None:
        self._argv = list(argv)  # [CLI の場所, …]。ここに ``pilot-call voice-serve --request <ファイル>`` を足して起こす
        self._on_event = on_event
        self._on_closed = on_closed
        self._stop_wait = stop_wait
        self._spawn = spawn if spawn is not None else peer.spawn
        self._engine = engine
        self._lock = threading.Lock()  # 状態（_process・_stopping・_closed_sent）を守る。短い間しか持たない
        self._write_lock = threading.Lock()  # 標準入力への書き込みを1つずつにする（子が読まないと、持ったまま詰まりうる。stop は待たない）
        self._process: Any = None
        self._reader: threading.Thread | None = None
        self._request_dir: Path | None = None
        self._stopping = False
        self._last: str | None = None  # 最後に見た終わりの type（stopped・error）
        self._closed_sent = False

    # ---------------------------------------------------------------- 起動

    @property
    def request_argv(self) -> list[str]:
        assert self._request_dir is not None
        return [*self._argv, "pilot-call", "voice-serve", "--request", str(self._request_dir / "request.json")]

    def start(self) -> None:
        """依頼のファイルを書いて、子プロセスを起こし、読むスレッドを動かす。起こせなければ ``OSError``。"""
        with self._lock:
            if self._process is not None:
                raise RuntimeError("もう起動しています")
            self._request_dir = Path(tempfile.mkdtemp(prefix="commandpilot-voice-"))
            body = request_body(correlation_id=f"cp-voice-{secrets.token_hex(4)}", engine=self._engine)
            (self._request_dir / "request.json").write_text(json.dumps(body, ensure_ascii=False), encoding="utf-8")
            try:
                self._process = self._spawn(self.request_argv)
            except BaseException:
                self._cleanup_request()
                raise
            self._reader = threading.Thread(target=self._read, name="voice-serve-reader", daemon=True)
            self._reader.start()

    @property
    def alive(self) -> bool:
        process = self._process
        return process is not None and process.poll() is None and not self._stopping

    # ---------------------------------------------------------------- 読む

    def _handle_line(self, raw: bytes) -> None:
        message = parse_line(raw)
        if message is None:
            return
        kind = message["type"]
        if kind in (CLOSED_STOPPED, CLOSED_ERROR):
            self._last = kind
        try:
            self._on_event(message)
        except Exception:  # noqa: BLE001 - 呼ぶ側の誤りで、読むスレッドを止めない
            pass

    def _read(self) -> None:
        process = self._process
        try:
            read_lines(process.stdout, self._handle_line)
        except (OSError, ValueError):
            pass
        try:
            process.wait(timeout=peer.KILL_WAIT_SECONDS)
        except Exception:  # noqa: BLE001 - 出力は閉じたのに終わらない子は、まとめて終わらせる
            peer.kill_tree(process)
        self._cleanup_request()
        reason = self._last or (CLOSED_STOPPED if self._stopping else CLOSED_CRASHED)
        self._send_closed(reason)

    def _send_closed(self, reason: str) -> None:
        with self._lock:
            if self._closed_sent:
                return
            self._closed_sent = True
        try:
            self._on_closed(reason)
        except Exception:  # noqa: BLE001
            pass

    def _cleanup_request(self) -> None:
        directory = self._request_dir
        if directory is not None:
            shutil.rmtree(directory, ignore_errors=True)

    # ---------------------------------------------------------------- 書く

    def send(self, message: dict[str, Any]) -> bool:
        """1行の JSON として子の標準入力へ書く。書けなければ（子が終わっている・上限を超える・知らない type）偽。"""
        if message.get("type") not in SENT_TYPES:
            return False
        try:
            line = json.dumps(message, ensure_ascii=False, separators=(",", ":")).encode("utf-8") + b"\n"
        except (TypeError, ValueError):
            return False
        if len(line) > MAX_LINE_BYTES:
            return False
        with self._write_lock:
            with self._lock:
                process = self._process
                if process is None or self._stopping or process.stdin is None or process.poll() is not None:
                    return False
            try:
                process.stdin.write(line)
                process.stdin.flush()
            except (OSError, ValueError):
                return False
        return True

    # ---------------------------------------------------------------- 止める

    def stop(self, wait: float | None = None) -> None:
        """止める：標準入力を閉じるだけ。``wait`` 秒（既定は ``stop_wait``）で終わらなければ、子のまとめを終わらせる。何度呼んでもよい。"""
        with self._lock:
            process = self._process
            if process is None:
                return
            self._stopping = True
        seconds = self._stop_wait if wait is None else wait
        stdin = process.stdin
        stuck = False
        if self._write_lock.acquire(blocking=False):
            try:
                if stdin is not None:
                    try:
                        stdin.close()
                    except (OSError, ValueError):
                        pass
            finally:
                self._write_lock.release()
        else:
            stuck = True  # 書き込みが詰まっている（子が標準入力を読まない）：閉じるのも待たされるので、待たずに子のまとめを終わらせる
        try:
            if stuck:
                raise TimeoutError
            process.wait(timeout=seconds)
        except Exception:  # noqa: BLE001 - 時間切れ・書き込みの詰まり
            peer.kill_tree(process)
        reader = self._reader
        if reader is not None and reader is not threading.current_thread():
            reader.join(timeout=peer.KILL_WAIT_SECONDS)
        self._cleanup_request()
        stdout = process.stdout
        if stdout is not None:
            try:
                stdout.close()
            except (OSError, ValueError):
                pass
        self._send_closed(self._last or CLOSED_STOPPED)
