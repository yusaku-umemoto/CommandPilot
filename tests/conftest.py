"""テスト共通の部品。偽の CLI（Claude Code・Codex の代わり）を置く。

DriftPilot（73f3faf）の conftest.py は写しに入っていないので、CommandPilot が自分で書いた。
写したテスト（tests/vendor/test_llm_cli_client.py）と tests/test_llm_check.py が使う。値はすべて架空。
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

import pytest

# リポジトリ直下を import の探し先に足す（lab/ のテストが ``import lab`` できるように。pyproject.toml の pythonpath は src だけ）
_REPO_ROOT = str(Path(__file__).resolve().parent.parent)
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

# 偽の CLI のスクリプト（一時フォルダに書き出して動かす）。届いた引数・作業フォルダ・標準入力・
# キーの環境変数の名前を record.json に記録する。設定は config.json（FakeCli.set が書く）。
_SCRIPT = r'''
import json
import os
import subprocess
import sys
import time

base = os.path.dirname(os.path.abspath(__file__))

if os.environ.get("FAKE_CLI_TICK") == "1":  # 孫のプロセス。止められるまで一定の間隔で印を足す
    while True:
        with open(os.path.join(base, "ticks.txt"), "a") as f:
            f.write("x")
        time.sleep(0.05)

try:
    with open(os.path.join(base, "config.json"), encoding="utf-8") as f:
        cfg = json.load(f)
except OSError:
    cfg = {}

open(os.path.join(base, "started"), "w").close()  # 動き始めた印（標準入力を読む前に付ける）
stdin = sys.stdin.buffer.read().decode("utf-8")
args = sys.argv[1:]
key_names = ("DRIFTPILOT_LLM_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY")
keys = sorted(
    n for n in os.environ if n.upper() in key_names or n.upper().startswith("DRIFTPILOT_LLM_API_KEY_")
)
record = {
    "args": args,
    "cwd": os.getcwd(),
    "stdin": stdin,
    "keys": keys,
    "keep": os.environ.get("DRIFTPILOT_TEST_KEEP"),
}
with open(os.path.join(base, "record.json"), "w", encoding="utf-8") as f:
    json.dump(record, f, ensure_ascii=False)

if cfg.get("answer_file") is not None and "--output-last-message" in args:
    with open(args[args.index("--output-last-message") + 1], "w", encoding="utf-8") as f:
        f.write(cfg["answer_file"])
if cfg.get("stdout"):
    sys.stdout.write(cfg["stdout"])
    sys.stdout.flush()
if cfg.get("stderr"):
    sys.stderr.write(cfg["stderr"])
    sys.stderr.flush()

if cfg.get("kind") == "sleep":  # 時間切れの確認用。孫のプロセスを起こして、長く眠る
    env = dict(os.environ, FAKE_CLI_TICK="1")
    subprocess.Popen(
        [sys.executable, os.path.abspath(__file__)],
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    time.sleep(60)

sys.exit(int(cfg.get("exit", 0)))
'''


class FakeCli:
    """偽の CLI。``path`` を cli_path に渡して使う。"""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        folder.mkdir(parents=True, exist_ok=True)
        script = folder / "fake_cli.py"
        script.write_text(_SCRIPT, encoding="utf-8")
        if os.name == "nt":  # Windows は .cmd から Python を呼ぶ
            self.path = folder / "fake-cli.cmd"
            self.path.write_text(f'@"{sys.executable}" "{script}" %*\r\n', encoding="utf-8")
        else:
            self.path = folder / "fake-cli"
            self.path.write_text(f"#!{sys.executable}\n{_SCRIPT}", encoding="utf-8")
            self.path.chmod(0o755)

    def set(
        self,
        *,
        stdout: str | None = None,
        stderr: str | None = None,
        answer_file: str | None = None,
        exit: int = 0,  # noqa: A002
        kind: str = "normal",
    ) -> None:
        """次からの振る舞いを決める（前の設定は捨てる）。answer_file は Codex の回答のファイルに書く文。"""
        config = {"stdout": stdout, "stderr": stderr, "answer_file": answer_file, "exit": exit, "kind": kind}
        (self.folder / "config.json").write_text(json.dumps(config, ensure_ascii=False), encoding="utf-8")

    def has_record(self) -> bool:
        return (self.folder / "record.json").exists()

    def record(self) -> dict:
        return json.loads((self.folder / "record.json").read_text(encoding="utf-8"))

    def wait_started(self, seconds: float = 10.0) -> bool:
        """偽の CLI が動き始めるのを待つ。"""
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            if (self.folder / "started").exists():
                return True
            time.sleep(0.02)
        return False

    def ticks(self) -> int:
        """孫のプロセスが足した印の数（止まったかを見る）。"""
        ticks = self.folder / "ticks.txt"
        return len(ticks.read_text()) if ticks.exists() else 0


@pytest.fixture
def fake_cli(tmp_path: Path) -> FakeCli:
    return FakeCli(tmp_path / "fake-cli-dir")


@pytest.fixture(autouse=True)
def memory_keyring(monkeypatch, request):
    """keyring の backend を、テストごとに新しいメモリの keyring にする（REQ-23）。テストが OS の本物の資格情報の保管に触れないようにする。

    ``keyring.set_keyring()`` と同じ効果で、テストの後に元へ戻る。``device``・``llm`` の印のテストでは差し替えない。
    テストが中身を見る・失敗を起こすときは、この fixture の返り値（MemoryKeyring）を使う。
    """
    if request.node.get_closest_marker("device") is not None or request.node.get_closest_marker("llm") is not None:
        return None
    import keyring.core

    from tests.vendor.convoypilot_credentials.helpers import MemoryKeyring

    backend = MemoryKeyring()
    monkeypatch.setattr(keyring.core, "_keyring_backend", backend)
    return backend


@pytest.fixture(autouse=True)
def no_common_cli_dirs(monkeypatch):
    """CLI の「よくある入れ場所」（~/.local/bin など。REQ-81）を、テストでは空にする。

    テストを流す Mac に本物の claude・codex が入っていることがあり、探し方がそれを見つけて動かしてしまうのを防ぐ。
    入れ場所の探し方を確かめるテストだけ、tmp_path の偽のフォルダを ``common=`` で渡す。
    """
    from commandpilot.llm import cli_locate

    monkeypatch.setattr(cli_locate, "common_dirs", lambda environ=None, platform=None: [])


@pytest.fixture(autouse=True)
def memory_place_reset():
    """メモリの置き場所（REQ-33。プロセスに1つ）を、テストごとに空に戻す（登録・中身・書き込みの知らせの受け手を捨てる）。"""
    from commandpilot.settings.storage import memory

    memory.reset()
    yield
    memory.reset()


@pytest.fixture(autouse=True)
def isolated_data_dir(monkeypatch, tmp_path_factory, request):
    """既定のデータ・設定の置き場所を、テストごとの空のフォルダにする（本物の ~/Library/Application Support を読み書きしない）。

    ``resolve_locations()`` を引数なしで呼ぶと、開発（凍結していない）の動きでは環境変数 ``COMMANDPILOT_DATA`` の下を使う。
    それを tmp に向ける。テストが自分で setenv・delenv するときは、この fixture の後に動くのでテスト側が勝つ。
    「環境変数が無いときの既定の場所」を確かめるテストは、自分で ``delenv`` するか、``@pytest.mark.real_data_dir`` を付けて外す。
    """
    if request.node.get_closest_marker("real_data_dir") is not None:
        return None
    from commandpilot.settings.paths import ENV_DATA

    place = tmp_path_factory.mktemp("commandpilot-data")
    monkeypatch.setenv(ENV_DATA, str(place))
    return place


@pytest.fixture(autouse=True)
def close_log_writers(monkeypatch):
    """端末ログの書き手（ファイルを開いたままにする）を、テストの終わりに必ず閉じる（閉じ忘れの ResourceWarning を防ぐ）。"""
    from tests.terminal.logs.helpers import close_writers, track_writers

    created = track_writers(monkeypatch)
    yield
    close_writers(created)


def _refuse_github(url):
    raise OSError(f"テストでは本物の GitHub に接続しません: {url}")


@pytest.fixture(autouse=True)
def no_update_network(monkeypatch):
    """新しい版の確認（REQ-89）の既定の接続関数を、接続せずに失敗する関数にする安全網。

    手元の本物の設定で「起動時に新しい版を確認する」がオンでも、テストは GitHub に接続しない。
    既定の接続関数そのものを確かめるテストは、モジュールを読んだときの default_fetch を直接呼び、開く部品を差し替える。
    """
    monkeypatch.setattr("commandpilot.update.check.default_fetch", _refuse_github)


def _refuse_download(request, timeout):
    raise RuntimeError(f"テストでは本物の GitHub に接続しません: {request.full_url}")


@pytest.fixture(autouse=True)
def no_update_download(monkeypatch):
    """新しい版を取ってくる処理（REQ-90）の既定の接続関数を、接続せずに失敗する関数にする安全網。

    ``download.download`` は、つなぐ関数（urlopen）を渡されなければ ``default_urlopen`` を使う。テストは必ず偽の urlopen を渡す
    （渡し忘れても本物の GitHub には接続せず、この例外で落ちる。OSError にしないのは、取ってこられない扱いに隠れて見落とさないため）。
    既定のつなぎ方そのもの（build_opener）を確かめるテストは、開く部品を差し替える。
    """
    monkeypatch.setattr("commandpilot.update.download.default_urlopen", _refuse_download)


PROXY_VARS = ("http_proxy", "https_proxy", "all_proxy", "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY")


@pytest.fixture
def llm_server(monkeypatch):
    """127.0.0.1 の偽の LLM のサーバー。プロキシの環境変数は外す（127.0.0.1 へ直接つなぐ）。"""
    from tests.fake_llm_server import FakeLlmServer

    for name in PROXY_VARS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    monkeypatch.setenv("no_proxy", "127.0.0.1,localhost")
    server = FakeLlmServer()
    yield server
    server.close()
