"""相手の Pilot の CLI を探す（合意 v1.1 の10章「相手の CLI を探す順番」。ADR-0025・ADR-0032。REQ-59）。

相手のソフトの名前を引数にとる形（``PEERS`` の表に、相手ごとのフォルダ・CLI の名前・.app の名前・bundle identifier を持つ）。
この依頼で表に載せるのは PartsPilot だけ（UnisonPilot・DriftPilot は、それぞれを呼ぶ依頼書で足す）。

探す順番：
- 開発のとき（凍結していない実行）：設定の場所だけ
- Windows（凍結した exe）：設定の場所 → 自分のフォルダの1つ上の ``<相手のフォルダ>\\<相手の CLI>``
- Mac（凍結した .app）：設定の場所 → 自分の .app と同じフォルダ → ``/Applications``・``~/Applications`` と、それぞれの ``PilotSeries/`` →
  bundle identifier で Launch Services に聞く
- 見つからなければ「CLI の場所を設定してください」と案内する

見つけたら ``pilot-call capabilities`` を呼び、``product`` が相手の名前と同じか確かめる（違えば使わず、次を探す）。
自動で見つけた場所は設定に書かない。どこで見つけたかは ``logging`` に残す（作業記録の作業ではないので、アプリのログ）。
子プロセスを起こす・まとめて止める小さな部品（``spawn``・``kill_tree``）もここに持つ（llm/clients は関所しか import できないため、
音声入力の子プロセスはこのモジュールを使う）。
"""

from __future__ import annotations

import json
import logging
import os
import signal
import stat
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final

LOGGER = logging.getLogger("commandpilot.pilot_call.peer")

FOUND_SETTINGS: Final = "settings"
FOUND_BESIDE: Final = "beside"
FOUND_APPLICATIONS: Final = "applications"
FOUND_LAUNCH_SERVICES: Final = "launch_services"
FOUND_LABELS: Final = {
    FOUND_SETTINGS: "設定の場所",
    FOUND_BESIDE: "このソフトの隣",
    FOUND_APPLICATIONS: "アプリのフォルダ",
    FOUND_LAUNCH_SERVICES: "macOS に聞いた場所",
}

CAPABILITIES_TIMEOUT_SECONDS: Final = 10.0
CAPABILITIES_MAX_BYTES: Final = 1024 * 1024  # 1MiB
KILL_WAIT_SECONDS: Final = 5.0

NOT_FOUND_MESSAGE: Final = "{product} の CLI のパスを設定してください（設定ダイアログの「音声入力」タブ）"


@dataclass(frozen=True)
class PeerSpec:
    """相手のソフトの名前と、置き場所の表の値（合意 v1.1 の10章）。"""

    product: str
    folder: str  # Windows の PilotSeries\ の下のフォルダ名
    windows_cli: str
    mac_app: str
    mac_cli: str
    bundle_id: str


PEERS: Final[dict[str, PeerSpec]] = {
    "PartsPilot": PeerSpec(
        product="PartsPilot",
        folder="PartsPilot",
        windows_cli="partspilot-cli.exe",
        mac_app="PartsPilot.app",
        mac_cli="partspilot-cli",
        bundle_id="io.github.yusaku-umemoto.partspilot",
    ),
}


@dataclass(frozen=True)
class PeerCli:
    """見つけた相手の CLI。operations は capabilities の operations の名前の並び。"""

    product: str
    cli: Path
    found_by: str  # FOUND_*
    version: str | None
    component_version: str | None
    operations: tuple[str, ...]
    # REQ-75：capabilities の各操作の features（操作の名前 → 機能の名前の並び。PartsPilot-rag 0.2.7 から case_id・allowed_cases、0.3.0 から pdf）。無ければ空
    features: tuple[tuple[str, tuple[str, ...]], ...] = ()

    def has(self, operation: str) -> bool:
        return operation in self.operations

    def has_feature(self, operation: str, feature: str) -> bool:
        """その操作の features に、その機能があるか（features の無い古い相手は偽）。"""
        return any(name == operation and feature in found for name, found in self.features)

    @property
    def found_label(self) -> str:
        return FOUND_LABELS.get(self.found_by, self.found_by)


@dataclass(frozen=True)
class PeerNotFound:
    """見つからなかった。message は人に見せる案内。tried は（どこ, 理由）の並び（案内の補助。ログ用）。"""

    product: str
    message: str
    tried: tuple[tuple[str, str], ...] = ()


def _default_launch_services(bundle_id: str) -> Path | None:
    """bundle identifier で .app の場所を Launch Services に聞く（Mac だけ。AppKit は関数の中で読む）。"""
    try:
        from AppKit import NSWorkspace  # type: ignore[import-not-found]  # noqa: PLC0415 - Mac 以外・未導入でも読み込めるように
    except ImportError:
        return None
    try:
        url = NSWorkspace.sharedWorkspace().URLForApplicationWithBundleIdentifier_(bundle_id)
    except Exception:  # noqa: BLE001 - 聞けなければ見つからなかったことにする
        return None
    if url is None:
        return None
    path = url.path()
    return Path(str(path)) if path else None


def _no_window_flags() -> int:
    return getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0


def _features_of(operations: object) -> tuple[tuple[str, tuple[str, ...]], ...]:
    """capabilities の operations から、操作ごとの features（文字の並び）を取り出す。形が違うものは無いものとして扱う。"""
    if not isinstance(operations, dict):
        return ()
    found: list[tuple[str, tuple[str, ...]]] = []
    for name, spec in operations.items():
        features = spec.get("features") if isinstance(spec, dict) else None
        if isinstance(features, list):
            found.append((str(name), tuple(item for item in features if isinstance(item, str))))
    return tuple(found)


def _child_env() -> dict[str, str]:
    """子に渡す環境変数：API キーの類を除いたもの（相手のソフトに LLM のキーを渡さない）。"""
    from commandpilot.llm.cli_env import cli_env  # noqa: PLC0415 - 循環を避けて使うときに読む

    return cli_env()


def _session_kwargs() -> dict[str, Any]:
    """子をまとめて止められるよう、Windows は新しいプロセスグループ、Mac・Linux は新しいセッションで起こす引数。"""
    if sys.platform == "win32":
        return {"creationflags": _no_window_flags() | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)}
    return {"start_new_session": True}


CAPABILITIES_READER_GRACE_SECONDS: Final = 0.5  # 直の子が終わってから、標準出力の残りを待つ時間（孫が出力を持ち続けても、ここで切る）


def _kill_group(process: subprocess.Popen[bytes]) -> None:
    """子のまとめ（孫を含む）を終わらせる。直の子が先に終わっていても、同じグループの孫を止める（Mac・Linux）。"""
    if sys.platform == "win32":
        kill_tree(process)
        return
    try:
        os.killpg(process.pid, signal.SIGKILL)  # start_new_session で起こしたので、グループの番号は子のプロセスの番号
    except (ProcessLookupError, PermissionError, OSError):
        pass
    if process.poll() is None:
        try:
            process.kill()
        except OSError:
            pass


def run_capabilities(cli: Path) -> dict[str, Any] | None:
    """``<CLI> pilot-call capabilities`` を呼び、JSON のオブジェクトを返す。シェルは使わず、標準入力は空、10秒・1MiB まで。読めなければ None。

    新しいセッションで起こし、時間切れ・終わった後は孫も含めて止める（孫が標準出力を持ったままでも、上限の秒数で戻る）。"""
    try:
        process = subprocess.Popen(  # noqa: S603 - 引数の並びで呼ぶ（シェルを使わない）
            [str(cli), "pilot-call", "capabilities"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=_child_env(),
            **_session_kwargs(),
        )
    except (OSError, ValueError):
        return None
    chunks: list[bytes] = []
    reader_done = threading.Event()
    stream = process.stdout
    assert stream is not None

    def read_all() -> None:
        total = 0
        try:
            while total <= CAPABILITIES_MAX_BYTES:
                chunk = stream.read1(65536) if hasattr(stream, "read1") else stream.read(65536)
                if not chunk:
                    return
                chunks.append(chunk)
                total += len(chunk)
        except (OSError, ValueError):
            pass
        finally:
            reader_done.set()

    reader = threading.Thread(target=read_all, name="capabilities-reader", daemon=True)
    reader.start()
    deadline = time.monotonic() + CAPABILITIES_TIMEOUT_SECONDS
    timed_out = False
    try:
        process.wait(timeout=CAPABILITIES_TIMEOUT_SECONDS)
        reader_done.wait(timeout=max(0.0, min(CAPABILITIES_READER_GRACE_SECONDS, deadline - time.monotonic())))
    except subprocess.TimeoutExpired:
        timed_out = True
    finally:
        _kill_group(process)  # 直の子が終わっていても、標準出力を持ち続ける孫がいれば止める
        try:
            process.wait(timeout=KILL_WAIT_SECONDS)
        except subprocess.TimeoutExpired:
            pass
        reader.join(timeout=KILL_WAIT_SECONDS)
        try:
            stream.close()
        except (OSError, ValueError):
            pass
    if timed_out:
        return None
    raw = b"".join(chunks)
    if not raw or len(raw) > CAPABILITIES_MAX_BYTES:
        return None
    try:
        data = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return None
    return data if isinstance(data, dict) else None


def _untrusted_reason(cli: Path, *, container: Path | None, platform: str | None = None) -> str | None:
    """実行の前に確かめる：通常のファイルで、自動で見つけた場所なら実体が container の中にあり、持ち主が自分か root で、
    他人（group・other）が書けない（親フォルダも）。Windows は ACL なので見ない。問題があればその理由、なければ None。"""
    if (platform or sys.platform) == "win32":
        return None
    try:
        info = cli.stat()
        parent_info = cli.parent.stat()
    except OSError:
        return "ファイルを調べられません"
    if not stat.S_ISREG(info.st_mode):
        return "通常のファイルではありません"
    if container is not None:
        try:
            if not cli.resolve(strict=True).is_relative_to(container.resolve()):
                return "実体が探した場所の外にあります"
        except (OSError, RuntimeError):
            return "実体を調べられません"
    uid = os.geteuid()
    for what, entry in (("ファイル", info), ("親のフォルダ", parent_info)):
        if entry.st_uid not in (uid, 0):
            return f"{what}の持ち主が自分でも root でもありません"
        if entry.st_mode & (stat.S_IWGRP | stat.S_IWOTH) and not (what == "親のフォルダ" and entry.st_mode & stat.S_ISVTX):
            return f"{what}に他の人が書けます"
    return None


@dataclass
class Environment:
    """探し方が頼るもの（凍結しているか・OS・自分の場所・ホーム・Launch Services・capabilities の確かめ）。テストで偽物に差し替える。"""

    frozen: bool = field(default_factory=lambda: bool(getattr(sys, "frozen", False)))
    platform: str = field(default_factory=lambda: sys.platform)
    executable: Path = field(default_factory=lambda: Path(sys.executable))
    home: Path = field(default_factory=Path.home)
    launch_services: Callable[[str], Path | None] = _default_launch_services
    probe: Callable[[Path], dict[str, Any] | None] = run_capabilities
    is_file: Callable[[Path], bool] = lambda path: path.is_file()  # noqa: E731
    # 実行の前の確かめ（通常のファイル・持ち主・書き込み権・シンボリックリンクの行き先）。問題の理由か None を返す。第2引数は自動で見つけた場所の入れ物（設定の場所は None）
    trusted: Callable[[Path, Path | None], str | None] = lambda cli, container: _untrusted_reason(cli, container=container)  # noqa: E731


def _own_app(executable: Path) -> Path | None:
    """自分の ``.app``（Mac の凍結した実行の ``….app/Contents/MacOS/<実行ファイル>`` から）。"""
    for parent in executable.parents:
        if parent.suffix == ".app":
            return parent
    return None


def _candidates(spec: PeerSpec, configured: str, env: Environment) -> Iterator[tuple[str, Path]]:
    """（どこで見つけたか, CLI の場所）の候補を、探す順に1つずつ出す（前の候補で見つかれば、後の候補は作らない。Launch Services にも聞かない）。"""
    if configured.strip():
        chosen = Path(os.path.expanduser(configured))
        if env.platform == "darwin" and chosen.suffix == ".app":  # ファイルを選ぶ窓で .app そのものが選ばれたら、中の CLI に読み替える
            chosen = chosen / "Contents" / "MacOS" / spec.mac_cli
        yield FOUND_SETTINGS, chosen
    if not env.frozen:  # 開発のとき（凍結していない実行）は、設定の場所だけ
        return
    if env.platform == "win32":
        yield FOUND_BESIDE, env.executable.parent.parent / spec.folder / spec.windows_cli
        return
    if env.platform == "darwin":
        app = _own_app(env.executable)
        if app is not None:
            yield FOUND_BESIDE, app.parent / spec.mac_app / "Contents" / "MacOS" / spec.mac_cli
        for base in (Path("/Applications"), env.home / "Applications"):
            for folder in (base, base / "PilotSeries"):
                yield FOUND_APPLICATIONS, folder / spec.mac_app / "Contents" / "MacOS" / spec.mac_cli
        located = env.launch_services(spec.bundle_id)
        if located is not None:
            yield FOUND_LAUNCH_SERVICES, located / "Contents" / "MacOS" / spec.mac_cli


def _container(cli: Path) -> Path:
    """自動で見つけた CLI の入れ物：Mac は ``….app``、それ以外は CLI のあるフォルダ（シンボリックリンクの実体がこの中にあることを求める）。"""
    app = _own_app(cli)
    return app if app is not None else cli.parent


def _text_or_none(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None


def find_peer(product: str, *, configured: str = "", env: Environment | None = None) -> PeerCli | PeerNotFound:
    """相手の CLI を探す。見つけたら ``capabilities`` の ``product`` を確かめ、違えば次を探す。設定には何も書かない。

    ``configured`` は設定の場所（空なら自動で探す）。見つかった場所は ``logging`` に出す。
    """
    spec = PEERS.get(product)
    if spec is None:
        raise ValueError(f"知らない相手です：{product}")
    environment = env if env is not None else Environment()
    tried: list[tuple[str, str]] = []
    for where, cli in _candidates(spec, configured, environment):
        label = FOUND_LABELS[where]
        if not environment.is_file(cli):
            tried.append((label, "ファイルがありません"))
            continue
        container = None if where == FOUND_SETTINGS else _container(cli)
        problem = environment.trusted(cli, container)
        if problem is not None:
            tried.append((label, problem))
            continue
        data = environment.probe(cli)
        if data is None:
            tried.append((label, "capabilities を読めません"))
            continue
        if data.get("product") != spec.product:
            tried.append((label, "別のソフトです"))
            continue
        operations = data.get("operations")
        names = tuple(str(name) for name in operations) if isinstance(operations, dict) else ()
        component = None
        voice = operations.get("voice-serve") if isinstance(operations, dict) else None
        if isinstance(voice, dict):
            component = _text_or_none(voice.get("component_version"))
        if component is None:
            component = _text_or_none(data.get("component_version"))
        peer = PeerCli(spec.product, cli, where, _text_or_none(data.get("version")), component, names, _features_of(operations))
        LOGGER.info("%s の CLI を見つけました：%s（%s）", spec.product, cli, label)
        return peer
    message = NOT_FOUND_MESSAGE.format(product=spec.product)
    LOGGER.info("%s の CLI は見つかりませんでした（%s）", spec.product, "・".join(f"{where}：{why}" for where, why in tried) or "探す場所なし")
    return PeerNotFound(spec.product, message, tuple(tried))


# --- 子プロセス（まとめて止める） ---


def spawn(argv: Sequence[str | os.PathLike[str]], *, env: dict[str, str] | None = None) -> subprocess.Popen[bytes]:
    """標準入出力だけでつなぐ子プロセスを起こす（ポートは開かない・シェルは使わない・標準エラーは捨てる）。
    まとめて止められるよう、Windows は新しいプロセスグループ、Mac・Linux は新しいセッションで起こす。"""
    kwargs = _session_kwargs()
    return subprocess.Popen(  # noqa: S603 - 引数の並びで呼ぶ（シェルを使わない）
        [str(item) for item in argv],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        env=env if env is not None else _child_env(),  # 渡されなければ、API キーの類を除いた環境
        **kwargs,
    )


def _taskkill_path() -> str:
    """Windows の taskkill の絶対パス（PATH 上の同名のものは使わない）。"""
    root = os.environ.get("SystemRoot") or os.environ.get("SYSTEMROOT") or r"C:\Windows"
    return str(Path(root) / "System32" / "taskkill.exe")


def kill_tree(process: subprocess.Popen[bytes]) -> None:
    """子プロセスを、その子も含めて終わらせる（Windows は ``taskkill /T /F``、Mac・Linux はプロセスのグループ）。終わっていれば何もしない。"""
    if process.poll() is not None:
        return
    try:
        if sys.platform == "win32":
            subprocess.run(  # noqa: S603, S607
                [_taskkill_path(), "/T", "/F", "/PID", str(process.pid)],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=_no_window_flags(),
                timeout=KILL_WAIT_SECONDS,
                check=False,
            )
        else:
            try:
                os.killpg(os.getpgid(process.pid), signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                process.kill()
    except (OSError, subprocess.SubprocessError):
        try:
            process.kill()
        except OSError:
            pass
    try:
        process.wait(timeout=KILL_WAIT_SECONDS)
    except subprocess.TimeoutExpired:
        pass
