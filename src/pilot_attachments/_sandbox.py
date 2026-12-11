"""子プロセスで読む（時間とメモリの上限）。

- 子は ``multiprocessing`` の spawn で起こす（PyInstaller で凍結した exe では、入口の ``freeze_support()`` が効く）。
- メモリの上限は OS ごとに本当に効かせる：
  - Linux：子が自分に ``RLIMIT_AS`` を付ける。
  - Windows：子がジョブオブジェクト（``JOB_OBJECT_LIMIT_PROCESS_MEMORY``）を作って自分を入れる（ctypes）。
  - Mac：``setrlimit`` は効かないので、親が ``proc_pid_rusage``（ctypes）で子の使用メモリ（phys_footprint）を
    ``MAC_WATCH_INTERVAL`` ごとに見て、上限を超えたら子だけを止めて ``memory_limit`` にする。親（アプリ）は止めない。
  - Linux も、RLIMIT_AS に加えて、親が ``/proc/<pid>/statm`` の常駐メモリを同じ間隔で見る（C のライブラリが確保に失敗して落ちるときは、MemoryError にならない）。
- 子から親への結果は、pickle ではなく JSON（``_encode``・``_decode``。知っている型だけ）で送る。親は、子の送ったものを pickle として読まない
  （壊れた資料を読む子が乗っ取られても、親の中でコードが動かないように）。
- 時間の上限を過ぎたら子を止めて ``timeout`` にする。止めた子は必ず join して片付ける。子の標準出力・標準エラーは使わない。
"""

from __future__ import annotations

import base64
import ctypes
import dataclasses
import json
import multiprocessing
import os
import sys
import time
from multiprocessing.connection import Connection
from typing import Any, Callable, Final

from .errors import AttachmentError
from .limits import Limits
from .types import Document, Image, Section, Source

MAC_WATCH_INTERVAL: Final = 0.02  # Mac・Linux で、親が子の使用メモリを見る間隔（秒）。急に確保する子を、上限を大きく超える前に止める
_POLL_INTERVAL: Final = 0.1
_MAX_RESULT_BYTES: Final = 256 * 1024 * 1024  # 子が送る結果（JSON）の上限。画像（base64）を含めても、これを超えたら断る
_WINDOWS_MEMORY_EXIT_CODES: Final = frozenset({0xC0000017, 0xC000012D, 0xC0000044})  # NO_MEMORY・COMMITMENT_LIMIT・QUOTA_EXCEEDED


# ---- 子の中：メモリの上限 ------------------------------------------------------------------------------------------


def _limit_memory_linux(memory_bytes: int) -> None:
    import resource  # noqa: PLC0415 （Linux・Mac だけにある）

    _soft, hard = resource.getrlimit(resource.RLIMIT_AS)
    target = memory_bytes if hard == resource.RLIM_INFINITY else min(memory_bytes, hard)
    resource.setrlimit(resource.RLIMIT_AS, (target, hard))


def _limit_memory_windows(memory_bytes: int) -> None:
    from ctypes import wintypes  # noqa: PLC0415

    class IoCounters(ctypes.Structure):
        _fields_ = [(name, ctypes.c_ulonglong) for name in (
            "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
            "ReadTransferCount", "WriteTransferCount", "OtherTransferCount",
        )]  # fmt: skip

    class BasicLimits(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_longlong),
            ("PerJobUserTimeLimit", ctypes.c_longlong),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        ]

    class ExtendedLimits(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", BasicLimits),
            ("IoInfo", IoCounters),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    kernel32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    job = kernel32.CreateJobObjectW(None, None)
    if not job:
        raise OSError(ctypes.get_last_error(), "CreateJobObjectW")
    info = ExtendedLimits()
    info.BasicLimitInformation.LimitFlags = 0x00000100 | 0x00002000  # PROCESS_MEMORY | KILL_ON_JOB_CLOSE
    info.ProcessMemoryLimit = memory_bytes
    JOB_OBJECT_EXTENDED_LIMIT_INFORMATION = 9
    if not kernel32.SetInformationJobObject(job, JOB_OBJECT_EXTENDED_LIMIT_INFORMATION, ctypes.byref(info), ctypes.sizeof(info)):
        raise OSError(ctypes.get_last_error(), "SetInformationJobObject")
    if not kernel32.AssignProcessToJobObject(job, kernel32.GetCurrentProcess()):
        raise OSError(ctypes.get_last_error(), "AssignProcessToJobObject")
    _KEEP.append(job)  # 閉じない（閉じると KILL_ON_JOB_CLOSE で自分が止まる）


_KEEP: list[Any] = []


def _apply_memory_limit(memory_bytes: int) -> None:
    """子が自分に OS のメモリの上限を付ける。Mac は親が見張る（ここでは何もしない）。"""
    if sys.platform.startswith("linux"):
        _limit_memory_linux(memory_bytes)
    elif sys.platform == "win32":
        _limit_memory_windows(memory_bytes)


# ---- 子と親の間の結果の形（JSON。pickle は使わない） ------------------------------------------------------------------

_DATACLASSES: Final = {cls.__name__: cls for cls in (Document, Section, Image, Source)}


def _encode(value: Any) -> Any:
    """結果を JSON にできる形にする。知っている型（数・文字・bytes・タプル・リスト・辞書・Document など4つ）だけ。それ以外は TypeError。"""
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, (bytes, bytearray)):
        return {"$b": base64.b64encode(bytes(value)).decode("ascii")}
    if isinstance(value, tuple):
        return {"$t": [_encode(item) for item in value]}
    if isinstance(value, list):
        return [_encode(item) for item in value]
    if isinstance(value, dict):
        if not all(isinstance(key, str) for key in value):
            raise TypeError("dict key")
        return {"$m": {key: _encode(item) for key, item in value.items()}}
    cls = type(value)
    if cls in _DATACLASSES.values():
        return {"$d": cls.__name__, "f": {field.name: _encode(getattr(value, field.name)) for field in dataclasses.fields(value)}}
    raise TypeError(cls.__name__)


def _decode(value: Any) -> Any:
    """``_encode`` の逆。知らない印・型はエラー（ValueError）。"""
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, list):
        return [_decode(item) for item in value]
    if isinstance(value, dict) and len(value) in (1, 2):
        if "$b" in value and len(value) == 1 and isinstance(value["$b"], str):
            return base64.b64decode(value["$b"], validate=True)
        if "$t" in value and len(value) == 1 and isinstance(value["$t"], list):
            return tuple(_decode(item) for item in value["$t"])
        if "$m" in value and len(value) == 1 and isinstance(value["$m"], dict):
            return {key: _decode(item) for key, item in value["$m"].items()}
        if "$d" in value and "f" in value and isinstance(value["f"], dict):
            cls = _DATACLASSES.get(value["$d"])
            if cls is not None:
                return cls(**{key: _decode(item) for key, item in value["f"].items()})
    raise ValueError("unknown result shape")


def _send(conn: Connection, payload: tuple[Any, ...]) -> None:
    conn.send_bytes(json.dumps(_encode(payload), ensure_ascii=False, separators=(",", ":")).encode("utf-8"))


def _receive(conn: Connection) -> tuple[Any, ...]:
    """子が送った結果を JSON として読む。形が違えば ValueError。"""
    try:
        data = json.loads(conn.recv_bytes(_MAX_RESULT_BYTES).decode("utf-8"))
    except (UnicodeDecodeError, RecursionError) as exc:
        raise ValueError("bad result") from exc
    payload = _decode(data)
    if not isinstance(payload, tuple) or not payload or payload[0] not in ("ok", "error"):
        raise ValueError("bad result")
    if payload[0] == "error" and not (len(payload) == 3 and isinstance(payload[1], str) and isinstance(payload[2], dict)):
        raise ValueError("bad result")
    if payload[0] == "ok" and len(payload) != 2:
        raise ValueError("bad result")
    return payload


def _child_main(conn: Connection, function: Callable[..., Any], args: tuple[Any, ...], memory_bytes: int) -> None:
    """子の入口（spawn した先から import できる名前で置く）。結果を ``("ok", 値)`` か ``("error", 符号, params)`` で親へ送る。"""
    payload: tuple[Any, ...]
    try:
        _apply_memory_limit(memory_bytes)
        payload = ("ok", function(*args))
    except AttachmentError as exc:
        payload = ("error", exc.code, exc.params)
    except MemoryError:
        payload = ("error", "memory_limit", {})
    except RecursionError:
        payload = ("error", "too_deep", {})
    except BaseException as exc:  # noqa: BLE001 （子の中の想定外は、親へ符号で伝える）
        payload = ("error", "worker_failed", {"exception": type(exc).__name__})
    try:
        _send(conn, payload)
    except MemoryError:
        _send(conn, ("error", "memory_limit", {}))
    except BaseException:  # noqa: BLE001
        try:
            _send(conn, ("error", "worker_failed", {"exception": "send_failed"}))
        except BaseException:  # noqa: BLE001
            pass
    finally:
        conn.close()


# ---- 親：Mac の見張り ----------------------------------------------------------------------------------------------


class _RusageV0(ctypes.Structure):
    _fields_ = [
        ("ri_uuid", ctypes.c_uint8 * 16),
        ("ri_user_time", ctypes.c_uint64),
        ("ri_system_time", ctypes.c_uint64),
        ("ri_pkg_idle_wkups", ctypes.c_uint64),
        ("ri_interrupt_wkups", ctypes.c_uint64),
        ("ri_pageins", ctypes.c_uint64),
        ("ri_wired_size", ctypes.c_uint64),
        ("ri_resident_size", ctypes.c_uint64),
        ("ri_phys_footprint", ctypes.c_uint64),
        ("ri_proc_start_abstime", ctypes.c_uint64),
        ("ri_proc_exit_abstime", ctypes.c_uint64),
    ]


_libproc: Any = None


def _mac_footprint(pid: int) -> int | None:
    """Mac で、プロセスの使用メモリ（phys_footprint。バイト）。読めなければ None。"""
    global _libproc
    try:
        if _libproc is None:
            _libproc = ctypes.CDLL("/usr/lib/libproc.dylib", use_errno=True)
            _libproc.proc_pid_rusage.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_void_p]
            _libproc.proc_pid_rusage.restype = ctypes.c_int
        info = _RusageV0()
        if _libproc.proc_pid_rusage(pid, 0, ctypes.byref(info)) != 0:  # RUSAGE_INFO_V0
            return None
        return int(info.ri_phys_footprint)
    except (OSError, AttributeError):
        return None


def _linux_footprint(pid: int) -> int | None:
    """Linux で、プロセスの常駐メモリ（``/proc/<pid>/statm`` の2つ目 × ページの大きさ。バイト）。読めなければ None。"""
    try:
        with open(f"/proc/{pid}/statm", "rb") as file:
            resident = int(file.read().split()[1])
        return resident * os.sysconf("SC_PAGE_SIZE")
    except (OSError, ValueError, IndexError):
        return None


def _footprint(pid: int) -> int | None:
    if sys.platform == "darwin":
        return _mac_footprint(pid)
    if sys.platform.startswith("linux"):
        return _linux_footprint(pid)
    return None


# ---- 親：子を起こして待つ ------------------------------------------------------------------------------------------


def _stop(process: Any) -> None:
    """子を止めて、必ず片付ける。"""
    try:
        process.join(0.2)  # 結果を送り終えた子が、自分で終わるのを少しだけ待つ
        if process.is_alive():
            process.kill()
        process.join(5)
    except (OSError, ValueError):
        pass


def _exit_failure(process: Any) -> AttachmentError:
    code = process.exitcode
    if code is not None:
        if sys.platform == "win32" and (code & 0xFFFFFFFF) in _WINDOWS_MEMORY_EXIT_CODES:
            return AttachmentError("memory_limit")
        # Linux の RLIMIT_AS は SIGKILL にならない（確保が失敗して MemoryError になる）。-9 を memory_limit とは決めつけない（親の見張りが先に memory_limit にする）
    return AttachmentError("worker_failed", {"exit_code": code if code is not None else -1})


def _run(function: Callable[..., Any], args: tuple[Any, ...], limits: Limits) -> Any:
    """``function(*args)`` を子プロセスで動かして、値を返す（公開しない。試験の口でもある）。

    子の中の AttachmentError はそのまま、時間切れは ``timeout``、メモリの超過は ``memory_limit``、
    そのほかで子が落ちたら ``worker_failed`` にする。
    """
    context = multiprocessing.get_context("spawn")
    receiver, sender = context.Pipe(duplex=False)
    process = context.Process(target=_child_main, args=(sender, function, args, limits.memory_bytes), daemon=True)
    try:
        process.start()
    except OSError as exc:
        receiver.close()
        sender.close()
        raise AttachmentError("worker_failed", {"reason": "start"}) from exc
    sender.close()
    deadline = time.monotonic() + limits.timeout_seconds
    watch_memory = sys.platform == "darwin" or sys.platform.startswith("linux")
    next_watch = 0.0
    poll = MAC_WATCH_INTERVAL if watch_memory else _POLL_INTERVAL
    try:
        while True:
            if receiver.poll(poll):
                try:
                    payload = _receive(receiver)
                except (EOFError, OSError):
                    process.join(5)
                    raise _exit_failure(process) from None
                except (ValueError, TypeError, KeyError):  # JSON でない・形が違う
                    raise AttachmentError("worker_failed", {"exception": "bad_result"}) from None
                break
            if not process.is_alive():
                if receiver.poll(0):  # 終わる間際に送った分
                    continue
                process.join(5)
                raise _exit_failure(process)
            now = time.monotonic()
            if now >= deadline:
                raise AttachmentError("timeout", {"seconds": limits.timeout_seconds})
            if watch_memory and now >= next_watch:
                next_watch = now + MAC_WATCH_INTERVAL
                used = _footprint(process.pid)
                if used is not None and used > limits.memory_bytes:
                    raise AttachmentError("memory_limit", {"bytes": limits.memory_bytes})
    finally:
        _stop(process)
        receiver.close()
    if payload[0] == "ok":
        return payload[1]
    raise AttachmentError(payload[1], payload[2])
