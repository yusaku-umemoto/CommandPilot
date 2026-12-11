"""vendor.toml（ADR-0003 決定2）と NOTICE が、写した部品と合っていることを確かめる。"""

from __future__ import annotations

import tomllib
from pathlib import Path

import pytest

from tests.dev_tree import IS_DEV_TREE, dev_tree_only

ROOT = Path(__file__).resolve().parent.parent
MANIFEST = tomllib.loads((ROOT / "vendor.toml").read_text(encoding="utf-8"))
PARTS = {part["name"]: part for part in MANIFEST["part"]}
REQUIRED_FIELDS = {"name", "owner", "source", "commit", "dest", "license", "local_changes", "contract_tests"}
COPIED = (
    "client",
    "api_error",
    "wire",
    "http_json",
    "anthropic_client",
    "openai_client",
    "openai_http_client",
    "custom_http",
    "custom_http_client",
    "cli_client",
)
SOURCE_DIR = ROOT / "third_party_src" / "driftpilot-7921456" / "src" / "driftpilot" / "llm_analyzer"


def test_the_llm_clients_part_is_recorded():
    part = PARTS["driftpilot-llm-clients"]
    assert set(part) == REQUIRED_FIELDS
    assert part["owner"] == "DriftPilot" and part["commit"] == "7921456" and part["license"] == "Apache-2.0"
    assert part["source"] == "driftpilot-dev:src/driftpilot/llm_analyzer/"
    assert part["dest"] == "src/commandpilot/llm/clients/"


def _not_published(dest: str) -> bool:
    """行き先が、公開の書き出し（packaging/public-tree.toml）の入れない物の一覧（never）か除く物の一覧（exclude）にあるか。"""
    tree = tomllib.loads((ROOT / "packaging" / "public-tree.toml").read_text(encoding="utf-8"))["tree"]
    return any(dest.startswith(entry) for entry in (*tree["never"], *tree["exclude"]) if entry.endswith("/"))


def test_every_part_has_its_fields_and_files():
    for part in MANIFEST["part"]:
        assert REQUIRED_FIELDS <= set(part), part["name"]
        assert part["license"] == "Apache-2.0" and isinstance(part["local_changes"], list) and part["local_changes"]
        if IS_DEV_TREE or not _not_published(part["dest"]):  # 開発のリポジトリでは今までどおり必ず確かめる。公開の木では、書き出しから外した行き先（tools/ など）だけ外す
            assert (ROOT / part["dest"]).is_dir(), part["dest"]
        assert part["contract_tests"], part["name"]
        for test_file in part["contract_tests"]:
            assert (ROOT / test_file).is_file(), test_file


def test_the_local_changes_mention_the_small_fixes():
    text = "\n".join(PARTS["driftpilot-llm-clients"]["local_changes"])
    for word in ("import", "i18n", "register_line_scrubber", "エラーの文を出さない", "__init__.py", "10ファイル", "CONNECTION_CHECK_PROMPT", "--tools"):
        assert word in text, word


def test_the_five_contract_tests_are_the_driftpilot_ones():
    assert sorted(PARTS["driftpilot-llm-clients"]["contract_tests"]) == [
        "tests/vendor/test_anthropic_client.py",
        "tests/vendor/test_llm_cli_client.py",
        "tests/vendor/test_llm_openai_client.py",
        "tests/vendor/test_llm_openai_wire.py",
        "tests/vendor/test_llm_wire.py",
    ]


def test_exactly_the_ten_connection_files_plus_init_and_reply_are_in_the_clients_folder():
    """写したのは10ファイル。CommandPilot が書いたのは __init__.py・reply.py（REQ-04。型付き・使用量付きの呼び出しの値と読み方）・
    server_props.py（REQ-62。手元のサーバーの読める量を1回読む）。"""
    dest = ROOT / PARTS["driftpilot-llm-clients"]["dest"]
    found = sorted(path.name for path in dest.glob("*.py"))
    assert found == sorted([f"{name}.py" for name in COPIED] + ["__init__.py", "reply.py", "server_props.py"])
    assert not (dest / "masking.py").exists() and not (dest / "mask_patterns.py").exists()  # 伏せ字は REQ-03
    assert not (dest / "i18n.py").exists()


@pytest.mark.parametrize("name", ["client", "wire", "http_json", "custom_http"])
def test_files_without_a_local_fix_differ_from_the_source_only_by_the_import_rewrite(name):
    """ロジックを直していない写しは、写し元と import の書き換えだけが違う。"""
    ours = (ROOT / "src" / "commandpilot" / "llm" / "clients" / f"{name}.py").read_text(encoding="utf-8")
    theirs = (SOURCE_DIR / f"{name}.py").read_text(encoding="utf-8")
    assert ours == theirs.replace("driftpilot.llm_analyzer", "commandpilot.llm.clients")


@pytest.mark.parametrize("name", ["custom_http_client", "anthropic_client"])
def test_files_with_only_the_typed_call_added_keep_every_line_of_the_source(name):
    """REQ-04 で型付き・使用量付きの呼び出し（ask_typed）を足しただけの写しは、写し元の行を順番どおり全部残している。"""
    ours = (ROOT / "src" / "commandpilot" / "llm" / "clients" / f"{name}.py").read_text(encoding="utf-8").splitlines()
    theirs = (
        (SOURCE_DIR / f"{name}.py").read_text(encoding="utf-8").replace("driftpilot.llm_analyzer", "commandpilot.llm.clients")
    ).splitlines()
    position = 0
    for line in theirs:
        while position < len(ours) and ours[position] != line:
            position += 1
        assert position < len(ours), f"写し元の行が消えています: {line}"
        position += 1
    assert "def ask_typed" in "\n".join(ours)


def test_the_source_copy_in_third_party_src_is_untouched():
    """third_party_src/ の写しは直さない：写し元に、CommandPilot の名前が混じっていない。"""
    for name in COPIED:
        text = (SOURCE_DIR / f"{name}.py").read_text(encoding="utf-8")
        assert "commandpilot" not in text, name


def test_notice_names_driftpilot_the_commit_and_the_copyright():
    notice = (ROOT / "NOTICE").read_text(encoding="utf-8")
    assert "CommandPilot" in notice and "Apache License, Version 2.0" in notice
    assert "DriftPilot" in notice and "7921456" in notice
    assert "Copyright 2026 Yusaku Umemoto" in notice  # 写し元の NOTICE のとおり
    assert "src/commandpilot/llm/clients/" in notice


def test_notice_copyright_line_matches_the_source_notice():
    source = (ROOT / "third_party_src" / "driftpilot-7921456" / "NOTICE").read_text(encoding="utf-8")
    line = next(line for line in source.splitlines() if line.startswith("Copyright"))
    assert line in (ROOT / "NOTICE").read_text(encoding="utf-8")


def test_no_driftpilot_import_remains_in_the_product_source():
    import ast

    for path in sorted((ROOT / "src" / "commandpilot").rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            names: list[str] = []
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module]
            for name in names:
                assert name.split(".")[0] != "driftpilot", f"{path.relative_to(ROOT)}: {name}"


def test_cli_client_keeps_the_tool_stopping_arguments_of_the_source():
    """CLI の LLM の道具を止める指定は、写し元から変えていない（ADR-0018 決定4）。"""
    ours = (ROOT / "src" / "commandpilot" / "llm" / "clients" / "cli_client.py").read_text(encoding="utf-8")
    theirs = (SOURCE_DIR / "cli_client.py").read_text(encoding="utf-8")

    def section(text: str, start: str, end: str) -> str:
        return text[text.index(start) : text.index(end)]

    assert section(ours, "def _codex_args", "def _claude_stream_args") == section(
        theirs, "def _codex_args", "def _claude_stream_args"
    )
    for flag in ('"--tools"', '"--safe-mode"', '"--sandbox"', '"read-only"', '"--disable"', '"shell_tool"', '"--ignore-user-config"'):
        assert flag in ours
    assert 'prefix="driftpilot-cli-"' in ours


# --- 伏せ字（driftpilot-masking。REQ-03）---

MASKING = "driftpilot-masking"
MASKING_SOURCE_FILES = (
    SOURCE_DIR / "masking.py",
    SOURCE_DIR / "mask_patterns.py",
    SOURCE_DIR.parent / "coverage_report" / "fold.py",
)


def test_the_masking_part_is_recorded():
    part = PARTS[MASKING]
    assert set(part) == REQUIRED_FIELDS
    assert part["owner"] == "DriftPilot" and part["commit"] == "7921456" and part["license"] == "Apache-2.0"
    assert part["dest"] == "src/commandpilot/safety/masking/"
    assert "coverage_report/fold.py" in part["source"] and "llm_analyzer" in part["source"]


def test_exactly_the_five_masking_files_are_in_the_destination():
    dest = ROOT / PARTS[MASKING]["dest"]
    assert sorted(path.name for path in dest.glob("*.py")) == [
        "__init__.py",
        "apply.py",
        "fold.py",
        "mask_patterns.py",
        "masking.py",
    ]


def test_the_masking_local_changes_mention_the_points():
    text = "\n".join(PARTS[MASKING]["local_changes"])
    for word in ("import", "i18n", "fold_word", "<既知の秘密>", "部分の文字列", "4文字", "3文字以下", "空白を含む", "3bc1c0537251faaa", "写さなかったテスト"):
        assert word in text, word


def test_the_masking_contract_tests_are_the_driftpilot_ones_and_the_fingerprint_one():
    assert sorted(PARTS[MASKING]["contract_tests"]) == [
        "tests/vendor/test_llm_masking.py",
        "tests/vendor/test_masking_fingerprint.py",
        "tests/vendor/test_req278_masking_multivendor.py",
        "tests/vendor/test_req279_masking_remaining.py",
        "tests/vendor/test_req291_masking_linux_forms.py",
        "tests/vendor/test_req295_masking_aoscx_ospfv3.py",
        "tests/vendor/test_req296_masking_iosxr.py",
        "tests/vendor/test_req306_masking_log_line_prefix.py",
        "tests/vendor/test_req315_masking_midline_headers_options.py",
        "tests/vendor/test_req316_masking_remaining_holes.py",
        "tests/vendor/test_req317_masking_shell_separators_hash_lead.py",
        "tests/vendor/test_req318_split_secret_groups_chain.py",
        "tests/vendor/test_req335_huawei_masking.py",
        "tests/vendor/test_req348_irule_set_secret.py",
        "tests/vendor/test_req375_linux_lines.py",
    ]


def test_the_masking_source_files_have_no_commandpilot_name():
    """third_party_src/ の写し元は直さない。"""
    for path in MASKING_SOURCE_FILES:
        assert path.is_file(), path
        assert "commandpilot" not in path.read_text(encoding="utf-8"), path.name


def test_notice_lists_the_masking_part():
    notice = (ROOT / "NOTICE").read_text(encoding="utf-8")
    assert "src/commandpilot/safety/masking/" in notice
    assert "coverage_report/fold.py" in notice


# --- ConvoyPilot の接続の部品（convoypilot-link。REQ-11）---

LINK = "convoypilot-link"
CONVOY_SRC = ROOT / "third_party_src" / "convoypilot-2e09088" / "src" / "convoypilot" / "core"
CONVOY_LINK_SRC = CONVOY_SRC / "drivers" / "link"
LINK_DEST = ROOT / "src" / "commandpilot" / "terminal" / "link"
CONVOY_SOURCE_FILES = (
    *(CONVOY_LINK_SRC / f"{name}.py" for name in ("channel", "ssh", "telnet", "serial_link", "serial_device", "errors", "hostkey")),
    CONVOY_SRC / "engine" / "errors.py",
    CONVOY_SRC / "credentials" / "host_keys.py",
    CONVOY_SRC / "drivers" / "base.py",
)


def _link_rewrite(text: str) -> str:
    """写し元の import の行を、写し先の名前に書き換える（これだけが、直していない写しとの違い）。"""
    text = text.replace(
        "from convoypilot.core.credentials import sha256_fingerprint",
        "from commandpilot.terminal.hostkeys import sha256_fingerprint",
    )
    text = text.replace(
        "from convoypilot.core.drivers.base import HostKeyInfo", "from commandpilot.terminal.hostkeys import HostKeyInfo"
    )
    text = text.replace("convoypilot.core.drivers.link", "commandpilot.terminal.link")
    return text.replace("convoypilot.core.engine.errors", "commandpilot.terminal.errors")


def _keeps_every_line(ours: str, theirs: str, allowed_missing: tuple[str, ...] = ()) -> None:
    """写し元の行（allowed_missing を除く）が、順番どおり全部残っている。"""
    lines = ours.splitlines()
    position = 0
    for line in theirs.splitlines():
        if line in allowed_missing:
            continue
        while position < len(lines) and lines[position] != line:
            position += 1
        assert position < len(lines), f"写し元の行が消えています: {line}"
        position += 1


def test_the_link_part_is_recorded():
    part = PARTS[LINK]
    assert set(part) == REQUIRED_FIELDS
    assert part["owner"] == "ConvoyPilot" and part["commit"] == "2e09088" and part["license"] == "Apache-2.0"
    assert part["name"] == "convoypilot-link" and part["dest"] == "src/commandpilot/terminal/link/"
    assert part["source"].startswith("ConvoyPilot-dev:src/convoypilot/core/drivers/link/")
    for mention in ("errors.py", "host_keys.py", "base.py"):
        assert mention in part["source"]


def test_the_link_contract_tests_are_the_five_convoypilot_ones_and_exist():
    assert sorted(PARTS[LINK]["contract_tests"]) == [
        "tests/vendor/convoypilot_link/test_compat.py",
        "tests/vendor/convoypilot_link/test_errors.py",
        "tests/vendor/convoypilot_link/test_link_channel.py",
        "tests/vendor/convoypilot_link/test_serial_device.py",
        "tests/vendor/convoypilot_link/test_telnet_link.py",
    ]
    for test_file in PARTS[LINK]["contract_tests"]:
        assert (ROOT / test_file).is_file(), test_file


def test_the_link_local_changes_mention_the_points():
    text = "\n".join(PARTS[LINK]["local_changes"])
    for word in (
        "import の書き換え",
        "TerminalError",
        "terminal/errors.py",
        "terminal/hostkeys.py",
        "serial_device_not_found",
        "normalize_serial_device",
        "ASCII の英数字と「.」「_」「-」だけ",
        "term・width・height",
        "resize",
        "read_bytes",
        "__init__.py は CommandPilot が書いた",
        "LinkConnection",
        "test_default_port_is_23",
        "test_connection_for_returns_link_connection",
        "test_no_send.py",
    ):
        assert word in text, word


def test_exactly_the_seven_copied_files_plus_init_and_ssh_auth_are_in_the_link_folder():
    # ssh_auth.py は CommandPilot が書いた（REQ-17。写し元に無い。vendor.toml の ssh_auth.py の項）
    assert sorted(path.name for path in LINK_DEST.glob("*.py")) == sorted(
        [f"{name}.py" for name in ("channel", "ssh", "telnet", "serial_link", "serial_device", "errors", "hostkey")]
        + ["__init__.py", "ssh_auth.py", "serial_probe.py", "ssh_kinds.py"]  # serial_probe.py も CommandPilot が書いた（2026-11-20。シリアルの速度を探す）。ssh_kinds.py も（REQ-67。paramiko の例外の種類を言い当てる）
    )
    for not_copied in ("connection.py", "session.py", "base.py"):  # ADR-0003 決定3「使わない」
        assert not (LINK_DEST / not_copied).exists()


@dev_tree_only
@pytest.mark.parametrize("name", ["errors"])
def test_link_files_without_a_local_fix_differ_from_the_source_only_by_the_import_rewrite(name):
    ours = (LINK_DEST / f"{name}.py").read_text(encoding="utf-8")
    theirs = (CONVOY_LINK_SRC / f"{name}.py").read_text(encoding="utf-8")
    expected = _link_rewrite(theirs)
    if name == "errors":  # 親の名前だけ EngineError から TerminalError に変えた
        expected = expected.replace("EngineError", "TerminalError")
    assert ours == expected


@dev_tree_only
@pytest.mark.parametrize("name", ["channel", "ssh", "serial_device", "serial_link", "telnet", "hostkey"])
def test_link_files_with_additions_keep_every_line_of_the_source(name):
    ours = (LINK_DEST / f"{name}.py").read_text(encoding="utf-8")
    theirs = _link_rewrite((CONVOY_LINK_SRC / f"{name}.py").read_text(encoding="utf-8"))
    allowed: tuple[str, ...] = ()
    if name == "telnet":  # REQ-14：交渉の設定・鍵・大きさの変更の足しで、次の行だけが変わった（vendor.toml の telnet.py の項）
        allowed = (
            '    """開いた Telnet の接続。`sock` はソケット。"""',
            "    def __init__(self, sock: socket.socket) -> None:",
            "    def open(cls, host: str, port: int) -> TelnetLink:",
            "        return cls(sock)",
            "        self._sock.sendall(data.replace(IAC, IAC + IAC))",
            "        self._sock.sendall(IAC + BRK)",
            "                self._refuse(DONT if command in (WILL, WONT) else WONT, c)",
            "            self._sock.sendall(IAC + reply + option)",
            "        sock = socket.create_connection((host, port), timeout=CONNECT_TIMEOUT)",  # REQ-67：待ちを引数 connect_timeout で渡す
            "            while not self._ended and select.select([self._sock], [], [], 0)[0]:",  # 2026-12-09：届いているかは _readable（poll が使えれば poll。fd が 1024 以上でも落ちない）で見る
        )
    if name == "ssh":  # REQ-17 までの足しで、次の行だけが変わった（vendor.toml の ssh.py の項）
        allowed = (
            "from commandpilot.terminal.errors import NotSupported",
            "    def __init__(self, client: paramiko.SSHClient, channel: paramiko.Channel) -> None:",
            "    def open(cls, host: str, port: int, *, username: str, password: str, accepted_key: paramiko.PKey,",
            "             legacy: bool) -> SshLink:",
            '        """接続・認証・端末を開くまで。失敗は `map_establish_error` で写した例外を投げる。"""',
            "                hostname=host, port=port, username=username, password=password,",
            "                banner_timeout=BANNER_TIMEOUT, sock=None, transport_factory=transport_factory,",
            "            channel = client.invoke_shell(term=SSH_TERM, width=SSH_WIDTH, height=SSH_HEIGHT)",
            "            transport.set_keepalive(SSH_KEEPALIVE_SECONDS)",
            "            raise map_establish_error(exc, offered_kex=offered) from exc",
            "        return cls(client, channel)",
            "        for closer in (self._channel, self._client):",
            "                disabled_algorithms=None, timeout=CONNECT_TIMEOUT, auth_timeout=None,",  # REQ-67：待ちを引数 connect_timeout で渡す
        )
    if name == "hostkey":  # REQ-17：fetch_ssh_host_key に前の段のチャネル（sock）を受ける引数を足した
        allowed = (
            "from typing import Final",
            "def fetch_ssh_host_key(host: str, port: int, *, legacy: bool = False) -> HostKeyInfo:",
            "        sock = socket.create_connection((host, port), timeout=CONNECT_TIMEOUT)",
            "        transport.start_client(timeout=CONNECT_TIMEOUT)",  # REQ-67：待ちを引数 connect_timeout で渡す
        )
    if name == "serial_link":  # REQ-18：SerialLink.open の宣言の1行だけが変わった（settings を受ける引数を足した。vendor.toml の serial_link.py の項）
        allowed = ("    def open(cls, device: str, baudrate: int) -> SerialLink:",)
    if name == "serial_device":  # normalize_serial_device の import を、同じファイルの中の関数にした
        allowed = ("from convoypilot.core.ledger.csv_io import normalize_serial_device",)
    _keeps_every_line(ours, theirs, allowed)
    marker = {"channel": "def read_bytes", "ssh": "class SshHop", "serial_device": "def normalize_serial_device",
              "telnet": "class TelnetNegotiation", "hostkey": "sock: Any = None", "serial_link": "class SerialSettings"}[name]
    assert marker in ours


def test_the_telnet_additions_are_recorded_in_the_local_changes():
    text = "\n".join(PARTS[LINK]["local_changes"])
    for word in ("TelnetNegotiation", "negotiation", "SB NAWS", "SB TTYPE IS", "RFC 1143", "SB_LIMIT", "resize",
                 "threading.Lock", "約束のテスト", "ConvoyPilot へ返す候補"):
        assert word in text, word


def test_the_serial_additions_are_recorded_in_the_local_changes():
    """REQ-18：serial_link.py・serial_device.py・channel.py に足した点が local_changes に書いてある。"""
    text = "\n".join(PARTS[LINK]["local_changes"])
    for word in ("serial_link.py（REQ-18", "SerialSettings", "SerialLink.open の宣言の1行だけ", "_open_with", "set_dtr", "set_rts",
                 "do_not_open", "list_serial_ports", "usb_device_present", "SerialPortListError", "channel.py（REQ-18",
                 "ConvoyPilot へ返す候補"):
        assert word in text, word
    assert "serial_link.py は import 以外を変えていない" not in text


def test_serial_link_open_without_settings_keeps_the_source_call():
    """settings を渡さないときに通る、写し元の呼び出し（8N1・フロー制御なし）が、そのまま残っている。"""
    ours = (LINK_DEST / "serial_link.py").read_text(encoding="utf-8")
    assert (
        "port = serial.serial_for_url(device, baudrate=baudrate, bytesize=serial.EIGHTBITS,\n"
        "                                     parity=serial.PARITY_NONE, stopbits=serial.STOPBITS_ONE)"
    ) in ours


@dev_tree_only
def test_channel_read_is_unchanged_from_the_source():
    """read() の復号（読めないバイトは捨てる）は写し元のまま。"""

    def section(text: str) -> str:
        start = text.index("    def read(self)")
        return text[start : text.index("    def ", start + 1)]

    ours = (LINK_DEST / "channel.py").read_text(encoding="utf-8")
    theirs = (CONVOY_LINK_SRC / "channel.py").read_text(encoding="utf-8")
    assert section(ours) == section(theirs)
    assert 'errors="ignore"' in ours


@dev_tree_only
def test_ssh_constants_are_the_source_values():
    """約束のテストを変えないため、既定の端末の種類と大きさは写し元のまま（vt100・511×1000）。"""
    ours = (LINK_DEST / "ssh.py").read_text(encoding="utf-8")
    theirs = (CONVOY_LINK_SRC / "ssh.py").read_text(encoding="utf-8")
    for line in theirs.splitlines():
        if line.startswith(("SSH_", "RECV_SIZE", "DEFAULT_PORT")):
            assert line in ours.splitlines(), line
    assert 'SSH_TERM: Final = "vt100"' in ours
    assert "SSH_WIDTH: Final = 511" in ours and "SSH_HEIGHT: Final = 1000" in ours


@dev_tree_only
def test_the_link_source_files_have_no_commandpilot_name():
    """third_party_src/ の写し元は直さない。"""
    for path in CONVOY_SOURCE_FILES:
        assert path.is_file(), path
        assert "commandpilot" not in path.read_text(encoding="utf-8"), path.name


@dev_tree_only
def test_terminal_errors_keep_the_source_reasons():
    """理由の一覧は写し元のまま（serial_device_not_found・serial_device_ambiguous を含む）。"""
    from commandpilot.terminal import errors

    theirs = (CONVOY_SRC / "engine" / "errors.py").read_text(encoding="utf-8")
    ours = (ROOT / "src" / "commandpilot" / "terminal" / "errors.py").read_text(encoding="utf-8")
    for line in theirs.splitlines():
        if line.startswith(("SERIAL_DEVICE_REASONS", "UNREACHABLE_REASONS", "LOGIN_FAILED_KINDS")):
            assert line in ours.splitlines(), line
    assert errors.SERIAL_DEVICE_REASONS == ("serial_device_not_found", "serial_device_ambiguous")
    assert {"connect_failed", "com_port_busy", *errors.SERIAL_DEVICE_REASONS} == errors.UNREACHABLE_REASONS
    for name in ("Unreachable", "LoginFailed", "HostKeyMismatch", "ChannelClosed", "NotSupported"):
        assert issubclass(getattr(errors, name), errors.TerminalError)
    for not_copied in ("UnplannedSend", "SecretValueInvalid", "LockLost", "EngineError"):
        assert not hasattr(errors, not_copied), not_copied


@dev_tree_only
def test_terminal_hostkeys_are_the_source_helpers_without_the_database():
    from commandpilot.terminal import hostkeys

    ours = (ROOT / "src" / "commandpilot" / "terminal" / "hostkeys.py").read_text(encoding="utf-8")
    source = (CONVOY_SRC / "credentials" / "host_keys.py").read_text(encoding="utf-8")
    for name in ("sha256_fingerprint", "host_key_target"):
        body = source[source.index(f"def {name}") : source.index("\n\n\n", source.index(f"def {name}"))]
        assert body in ours, name
    base = (CONVOY_SRC / "drivers" / "base.py").read_text(encoding="utf-8")
    info = base[base.index("class HostKeyInfo") : base.index("\n\n\n", base.index("class HostKeyInfo"))]
    assert info.split('"""', 2)[0] in ours  # 型の宣言（名前とフィールド）
    import ast

    imported = {
        (node.module if isinstance(node, ast.ImportFrom) else alias.name).split(".")[0]
        for node in ast.walk(ast.parse(ours))
        for alias in (node.names if isinstance(node, (ast.Import, ast.ImportFrom)) else [])
    }
    assert imported <= {"__future__", "base64", "hashlib", "dataclasses"}, imported  # paramiko・データベースは読まない
    assert not hasattr(hostkeys, "HostKeyRow")


def test_no_convoypilot_import_remains_in_the_product_source():
    import ast

    for path in sorted((ROOT / "src" / "commandpilot").rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            names: list[str] = []
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module]
            for name in names:
                assert name.split(".")[0] != "convoypilot", f"{path.relative_to(ROOT)}: {name}"


def test_notice_names_convoypilot_the_commit_and_the_copyright():
    notice = (ROOT / "NOTICE").read_text(encoding="utf-8")
    assert "ConvoyPilot" in notice and "2e09088" in notice and "Apache License, Version 2.0" in notice
    for place in ("src/commandpilot/terminal/link/", "src/commandpilot/terminal/errors.py", "src/commandpilot/terminal/hostkeys.py"):
        assert place in notice, place
    source = (ROOT / "third_party_src" / "convoypilot-2e09088" / "NOTICE").read_text(encoding="utf-8")
    line = next(line for line in source.splitlines() if line.startswith("Copyright"))
    assert line == "Copyright 2026 Yusaku Umemoto" and line in notice


# --- ConvoyPilot の文字の整え方（convoypilot-normalize。REQ-12）と pyte の記載 ---

NORMALIZE = "convoypilot-normalize"
NORMALIZE_SOURCE = CONVOY_SRC / "engine" / "normalize.py"
NORMALIZE_TEST_SOURCE = ROOT / "third_party_src" / "convoypilot-2e09088" / "tests" / "core" / "engine" / "test_normalize.py"
NORMALIZE_TEST = ROOT / "tests" / "vendor" / "convoypilot_normalize" / "test_normalize.py"


def test_the_normalize_part_is_recorded():
    part = PARTS[NORMALIZE]
    assert set(part) == REQUIRED_FIELDS
    assert part["owner"] == "ConvoyPilot" and part["commit"] == "2e09088" and part["license"] == "Apache-2.0"
    assert part["source"] == "ConvoyPilot-dev:src/convoypilot/core/engine/normalize.py"
    assert part["dest"] == "src/commandpilot/terminal/"  # 写し先は1ファイルだが、台帳の dest はフォルダー
    assert part["contract_tests"] == ["tests/vendor/convoypilot_normalize/test_normalize.py"]
    text = "\n".join(part["local_changes"])
    for word in ("1ファイルだけ", "バイト単位で同じ", "読み込み先を書いた1行", "写さなかったテストは無い", "ADR-0011"):
        assert word in text, word


@dev_tree_only
def test_the_normalize_copy_is_the_source_byte_for_byte():
    assert NORMALIZE_SOURCE.is_file() and "commandpilot" not in NORMALIZE_SOURCE.read_text(encoding="utf-8")
    ours = (ROOT / "src" / "commandpilot" / "terminal" / "normalize.py").read_bytes()
    assert ours == NORMALIZE_SOURCE.read_bytes()


@dev_tree_only
def test_the_normalize_tests_are_all_the_source_tests_with_only_the_import_line_changed():
    ours = NORMALIZE_TEST.read_text(encoding="utf-8")
    theirs = NORMALIZE_TEST_SOURCE.read_text(encoding="utf-8")
    assert ours == theirs.replace("from convoypilot.core.engine import (", "from commandpilot.terminal.normalize import (")
    assert ours != theirs and ours.count("def test_") == theirs.count("def test_") > 0


def test_the_normalize_copy_does_not_read_anything_but_the_standard_re():
    import ast

    tree = ast.parse((ROOT / "src" / "commandpilot" / "terminal" / "normalize.py").read_text(encoding="utf-8"))
    imported = {
        (node.module if isinstance(node, ast.ImportFrom) else alias.name).split(".")[0]
        for node in ast.walk(tree)
        for alias in (node.names if isinstance(node, (ast.Import, ast.ImportFrom)) else [])
    }
    assert imported == {"__future__", "re"}, imported


def test_notice_lists_the_normalize_copy_and_pyte_under_the_lgpl():
    notice = (ROOT / "NOTICE").read_text(encoding="utf-8")
    assert "src/commandpilot/terminal/normalize.py" in notice and "core/engine/normalize.py" in notice
    assert "pyte" in notice and "LGPL-3.0" in notice and "0.8.2" in notice
    assert "not modified" in notice and "replace" in notice  # 改造せず、利用者が差し替えられる
    assert "wcwidth" in notice and "MIT" in notice


# ---- 資格情報の部品（REQ-23） ----

CREDENTIALS_SOURCE = ROOT / "third_party_src" / "convoypilot-2e09088" / "src" / "convoypilot" / "core" / "credentials"
CREDENTIALS_DEST = ROOT / "src" / "commandpilot" / "settings" / "credentials"


def test_the_credentials_part_is_recorded_with_the_commit_the_files_and_the_changes():
    part = PARTS["convoypilot-credentials"]
    assert set(part) == REQUIRED_FIELDS
    assert part["owner"] == "ConvoyPilot" and part["commit"] == "2e09088" and part["license"] == "Apache-2.0"
    assert part["dest"] == "src/commandpilot/settings/credentials/"
    assert "store.py" in part["source"] and "naming.py" in part["source"] and "errors.py" in part["source"]
    text = "\n".join(part["local_changes"])
    for word in ("service", "CommandPilot-dev", "日本語", "NFKC", "secretPromptPatterns", "test_store.py", "job:ftp-password"):
        assert word in text, word
    assert sorted(part["contract_tests"]) == ["tests/vendor/convoypilot_credentials/test_naming.py",
                                              "tests/vendor/convoypilot_credentials/test_store.py"]


@dev_tree_only
def test_errors_py_is_byte_identical_to_the_source_and_store_py_differs_only_in_the_import_and_the_mark():
    assert (CREDENTIALS_DEST / "errors.py").read_bytes() == (CREDENTIALS_SOURCE / "errors.py").read_bytes()
    ours = (CREDENTIALS_DEST / "store.py").read_text(encoding="utf-8")
    theirs = (CREDENTIALS_SOURCE / "store.py").read_text(encoding="utf-8")
    assert ours == theirs.replace("convoypilot.core.credentials", "commandpilot.settings.credentials").replace(
        "<convoypilot:empty-password>", "<commandpilot:empty-password>")
    assert ours != theirs


@dev_tree_only
def test_the_credentials_source_copy_is_untouched_and_the_service_is_not_shared():
    for name in ("errors.py", "store.py", "naming.py"):
        assert "commandpilot" not in (CREDENTIALS_SOURCE / name).read_text(encoding="utf-8").lower()
    naming = (CREDENTIALS_DEST / "naming.py").read_text(encoding="utf-8")
    assert 'SERVICE_FROZEN: Final = "CommandPilot"' in naming and 'SERVICE_DEV: Final = "CommandPilot-dev"' in naming
    assert 'SERVICE_FROZEN: Final = "ConvoyPilot"' not in naming and 'SERVICE_DEV: Final = "ConvoyPilot-dev"' not in naming


def test_the_credentials_folder_has_the_copied_files_and_the_ones_commandpilot_wrote():
    found = sorted(path.name for path in CREDENTIALS_DEST.glob("*.py"))
    assert found == ["__init__.py", "book.py", "errors.py", "naming.py", "store.py"]
    # 写していない部品（索引・送る直前の展開・ジョブの秘密など）は置いていない
    for name in ("index.py", "provider.py", "seal.py", "service.py", "expand.py", "job_secrets.py", "values.py"):
        assert not (CREDENTIALS_DEST / name).exists()


def test_notice_lists_the_credentials_copy():
    notice = (ROOT / "NOTICE").read_text(encoding="utf-8")
    assert "src/commandpilot/settings/credentials/" in notice and "src/convoypilot/core/credentials/" in notice


# ---- 監査ログの部品（REQ-24） ----

AUDIT = "convoypilot-audit"
AUDIT_SOURCE_ROOT = ROOT / "third_party_src" / "convoypilot-2e09088" / "src" / "convoypilot" / "core"
AUDIT_DEST = ROOT / "src" / "commandpilot" / "safety" / "audit"


def test_the_audit_part_is_recorded_with_the_commit_the_files_and_the_changes():
    part = PARTS[AUDIT]
    assert set(part) == REQUIRED_FIELDS
    assert part["owner"] == "ConvoyPilot" and part["commit"] == "2e09088" and part["license"] == "Apache-2.0"
    assert part["dest"] == "src/commandpilot/safety/audit/"
    assert "evidence/audit.py" in part["source"] and "canonical.py" in part["source"]
    text = "\n".join(part["local_changes"])
    for word in ("SQLite", "JSONL", "jsonschema", "pilot_call", "mcp_client", "task_id", "not_in_transaction", "answer_sha256",
                 "secret_field", "audit.lock", "expect_head", "chain_broken", "写さなかったテスト", "最後の行", "entrance_not_allowed"):
        assert word in text, word
    assert part["contract_tests"] == ["tests/vendor/convoypilot_audit/test_audit.py"]
    assert (ROOT / "tests" / "vendor" / "convoypilot_audit" / "test_audit.py").is_file()


@dev_tree_only
def test_canonical_py_is_byte_identical_to_the_source():
    assert (AUDIT_DEST / "canonical.py").read_bytes() == (AUDIT_SOURCE_ROOT / "canonical.py").read_bytes()


@dev_tree_only
def test_the_chain_formula_and_the_genesis_value_are_the_sources():
    ours = (AUDIT_DEST / "audit.py").read_text(encoding="utf-8")
    theirs = (AUDIT_SOURCE_ROOT / "evidence" / "audit.py").read_text(encoding="utf-8")
    for line in ('GENESIS_PREV_HASH = "0" * 64',
                 "return sha256_hex(prev_hash.encode(\"ascii\") + record_json.encode(\"utf-8\"))"):
        assert line in ours and line in theirs, line


def test_the_audit_folder_has_only_the_decided_files():
    found = sorted(path.name for path in AUDIT_DEST.glob("*.py"))
    assert found == ["__init__.py", "audit.py", "canonical.py", "errors.py", "kinds.py"]
    assert sorted(p.name for p in AUDIT_DEST.iterdir() if p.is_file() and p.suffix != ".py") == []  # スキーマのファイルなどは置かない


@dev_tree_only
def test_the_audit_source_copy_is_untouched_and_no_convoypilot_import_remains():
    for source in (AUDIT_SOURCE_ROOT / "canonical.py", AUDIT_SOURCE_ROOT / "evidence" / "audit.py"):
        assert "commandpilot" not in source.read_text(encoding="utf-8").lower(), source.name
    import ast

    for path in sorted(AUDIT_DEST.glob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"), filename=str(path))):
            names = [a.name for a in node.names] if isinstance(node, ast.Import) else (
                [node.module or ""] if isinstance(node, ast.ImportFrom) else [])
            for name in names:
                assert name.split(".")[0] != "convoypilot", f"{path.name}: {name}"


def test_no_jsonschema_dependency_was_added():
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert "jsonschema" not in text


def test_notice_lists_the_audit_copy():
    notice = (ROOT / "NOTICE").read_text(encoding="utf-8")
    assert "src/commandpilot/safety/audit/" in notice
    assert "src/convoypilot/core/evidence/audit.py" in notice and "src/convoypilot/core/canonical.py" in notice


# ---- 覚えたプロンプトの部品（REQ-35。ADR-0011 決定4） ----

PROMPT_PART = "convoypilot-prompt"
ENGINE_SOURCE = CONVOY_SRC / "engine"
ENGINE_TEST_SOURCE = ROOT / "third_party_src" / "convoypilot-2e09088" / "tests" / "core" / "engine"
PROMPT_DEST = ROOT / "src" / "commandpilot" / "terminal" / "completion"
PROMPT_TESTS = ROOT / "tests" / "vendor" / "convoypilot_prompt"


def test_the_prompt_part_is_recorded_with_the_commit_the_files_and_the_changes():
    part = PARTS[PROMPT_PART]
    assert set(part) == REQUIRED_FIELDS
    assert part["owner"] == "ConvoyPilot" and part["commit"] == "2e09088" and part["license"] == "Apache-2.0"
    assert part["dest"] == "src/commandpilot/terminal/completion/"
    assert part["contract_tests"] == [
        "tests/vendor/convoypilot_prompt/test_prompt.py",
        "tests/vendor/convoypilot_prompt/test_words.py",
    ]
    text = "\n".join(part["local_changes"])
    for word in (
        "4ファイル", "バイト単位で同じ", "make_group_key", "canonical.py は写していない", "3つの型", "3つの値",
        "interruptPattern", "test_words_and_time.py", "test_custom_prompt.py",
    ):
        assert word in text, word


@dev_tree_only
def test_the_prompt_words_copy_is_the_source_byte_for_byte():
    assert (PROMPT_DEST / "words.py").read_bytes() == (ENGINE_SOURCE / "words.py").read_bytes()


@dev_tree_only
def test_the_prompt_copy_differs_from_the_source_only_by_the_import_rewrite_and_the_group_key():
    theirs = (ENGINE_SOURCE / "prompt.py").read_text(encoding="utf-8")
    expected = theirs.replace("from convoypilot.core.canonical import canonical_str\n", "")
    for name in ("rules_spec", "types", "words"):
        expected = expected.replace(f"convoypilot.core.engine.{name}", f"commandpilot.terminal.completion.{name}")
    expected = expected.replace('GROUP_KEY_HOST: Final = "<HOST>"\n', "")
    expected = expected[: expected.index("\n\ndef make_group_key")] + "\n"
    assert (PROMPT_DEST / "prompt.py").read_text(encoding="utf-8") == expected
    assert "make_group_key" not in expected and "canonical" not in expected


@dev_tree_only
def test_the_prompt_types_copy_has_only_the_four_source_definitions():
    import ast

    theirs = (ENGINE_SOURCE / "types.py").read_text(encoding="utf-8")
    ours = (PROMPT_DEST / "types.py").read_text(encoding="utf-8")
    start = theirs.index("@dataclass(frozen=True)\nclass PromptMatch")
    end = theirs.index("@dataclass(frozen=True)\nclass PatternRule")
    assert theirs[start:end].rstrip("\n") + "\n" in ours  # 4つの定義は写し元と1文字も違わない
    tree = ast.parse(ours)
    names = [
        node.name if isinstance(node, ast.ClassDef) else node.target.id
        for node in tree.body
        if isinstance(node, (ast.ClassDef, ast.AnnAssign))
    ]
    assert names == ["PromptMatch", "PromptState", "INITIAL_PROMPT_STATE", "HostnameCandidate"]


@dev_tree_only
def test_the_prompt_rules_spec_values_are_the_source_values():
    import ast

    def rules(path: Path) -> dict:
        for node in ast.parse(path.read_text(encoding="utf-8")).body:
            if isinstance(node, ast.AnnAssign) and getattr(node.target, "id", "") == "ENGINE_RULES":
                return ast.literal_eval(node.value)
        raise AssertionError("ENGINE_RULES が無い")

    ours = rules(PROMPT_DEST / "rules_spec.py")
    theirs = rules(ENGINE_SOURCE / "rules_spec.py")
    assert set(ours) == {"prompt", "hostname_candidate", "login_question"}
    for key, value in ours.items():
        assert theirs[key] == value, key
    assert not (PROMPT_DEST / "canonical.py").exists()


def test_the_prompt_copy_files_and_the_ones_commandpilot_wrote_are_the_planned_ones():
    found = sorted(path.name for path in PROMPT_DEST.glob("*.py"))
    copied = ["prompt.py", "rules_spec.py", "types.py", "words.py"]
    wrote = ["__init__.py", "alt_screen.py", "classify.py", "defaults.py", "marker.py", "pager.py", "prompt_track.py",
             "shell_change.py", "watch.py"]
    assert found == sorted(copied + wrote)


@dev_tree_only
def test_the_prompt_tests_differ_from_the_source_tests_only_by_the_decided_lines():
    theirs = (ENGINE_TEST_SOURCE / "test_prompt.py").read_text(encoding="utf-8")
    ours = (PROMPT_TESTS / "test_prompt.py").read_text(encoding="utf-8")
    old_import = theirs[theirs.index("from convoypilot.core.engine import ("): theirs.index("\n\n\ndef _state")]
    new_import = ours[ours.index("from commandpilot.terminal.completion.prompt import ("): ours.index("\n\n\ndef _state")]
    # 読み込みの部分のほかは、1文字も違わない
    assert ours == theirs.replace(old_import, new_import)

    imported = [line.strip(" ,") for line in old_import.splitlines()[1:-1]]  # 写し元が読み込む名前
    assert "make_group_key" in imported and "make_group_key" not in new_import  # 外したのはこの1つだけ
    assert "make_group_key" not in theirs.replace(old_import, "")  # 写し元にも、その関数の試験は無い
    for name in imported:
        assert name == "make_group_key" or name in new_import, name
    assert ours.count("def test_") == theirs.count("def test_") > 0


@dev_tree_only
def test_the_prompt_words_tests_are_the_two_source_tests():
    theirs = (ENGINE_TEST_SOURCE / "test_words_and_time.py").read_text(encoding="utf-8")
    ours = (PROMPT_TESTS / "test_words.py").read_text(encoding="utf-8")
    body = theirs[theirs.index("def test_split_words"): theirs.index('@pytest.mark.parametrize("value,expected", [\n    (None, None)')]
    assert body.rstrip("\n") + "\n" in ours
    assert ours.count("def test_") == 2 and "parse_duration" not in ours


@dev_tree_only
def test_the_prompt_source_copy_is_untouched_and_no_convoypilot_import_remains():
    import ast

    for name in ("prompt.py", "types.py", "rules_spec.py", "words.py"):
        assert "commandpilot" not in (ENGINE_SOURCE / name).read_text(encoding="utf-8"), name
    for path in sorted(PROMPT_DEST.glob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"), filename=str(path))):
            names = [a.name for a in node.names] if isinstance(node, ast.Import) else (
                [node.module or ""] if isinstance(node, ast.ImportFrom) else [])
            for name in names:
                assert name.split(".")[0] != "convoypilot", f"{path.name}: {name}"


@dev_tree_only
def test_the_interrupt_pattern_default_is_the_source_one():
    from commandpilot.terminal.completion.defaults import INTERRUPT_PATTERN

    source = ROOT / "third_party_src" / "convoypilot-2e09088" / "src" / "convoypilot" / "core" / "drivers" / "device-strings.yaml"
    line = next(line for line in source.read_text(encoding="utf-8").splitlines() if line.startswith("interruptPattern:"))
    assert line == f"interruptPattern: '{INTERRUPT_PATTERN}'"


def test_notice_lists_the_prompt_copy():
    notice = (ROOT / "NOTICE").read_text(encoding="utf-8")
    assert "src/commandpilot/terminal/completion/" in notice
    assert "prompt.py, types.py, rules_spec.py, words.py" in notice and "src/convoypilot/core/engine/" in notice


# ---- 新しい版の確かめと署名の道具（REQ-89。DriftPilot 29bd154） ----

import hashlib  # noqa: E402

UPDATE_MATERIAL = ROOT / "third_party_src" / "driftpilot-29bd154"
# 写しの材料の SHA-256（git show 29bd154:<パス> の中身と同じ。直すと変わる）
UPDATE_MATERIAL_SHA256 = {
    "LICENSE": "cfc7749b96f63bd31c3c42b5c471bf756814053e847c10f3eb003417bc523d30",
    "NOTICE": "9f63afb0769b339f78e65b8a8032c67de817f97c3b2367c64ceaf9592661c42e",
    "src/driftpilot/update/__init__.py": "bd4db7d323598acf6f9c4e1ecd38add9c81e97ccac1748341000afb580bb30b4",
    "src/driftpilot/update/apply.py": "400f244e9a4ea17f280c682af1ed9130d5df38c2f5700d55b727c0dddc4197c6",
    "src/driftpilot/update/check.py": "db8750bd01471eb42c6dc87b0d518a82fdba6c1a1a172f2f3277c53c1c927ddc",
    "src/driftpilot/update/download.py": "7e33703c1b1f8e57c871bb2f641863a72352c39a9eb25a8128ecdee6c530a53d",
    "src/driftpilot/update/errors.py": "cf300f0fa4b89ceb7980420ee21266f88a600128f5264d85c3ccce709d2da547",
    "src/driftpilot/update/keys.py": "7993f32797ed5b10f3e1c174ae68b964b106106ec0fb861fd44d78e826045f77",
    "src/driftpilot/update/prepare.py": "e981aef0d4ec95eaa3a14e46e41628c052bd38f8b610fbcb6b82d6fdc6257b60",
    "src/driftpilot/update/verify.py": "b338b4a7bfb73827393a450cf1d64412a9ed574ea4d4db92f79c75925774d989",
    "packaging/gui_main.py": "572f9db4621d576bdd15a30e65d319ac6a7eca636ffada6af3e7377efe6a6bae",
    "tools/release/make_signing_key.py": "87998192b28eeff6a451b4051912fd941655d91f05f27eaa7f1c61675271d3c1",
    "tools/release/sign_release.py": "28430d6ba4e608bb938b1ecffa461a6b7d0d650581028caf7435a53b3e182ac5",
    "tests/test_req252_update_check.py": "c38747715196b331c5fe486367dca6cfde184429bd7da218ee02d7fcc7b2f1f5",
    "tests/test_req253_self_update.py": "e2e7dfef5b96f832c5cc89156c688bb7b2f7eeb57a083b94589284fdec39ba18",
}


def test_the_update_check_part_is_recorded():
    part = PARTS["driftpilot-update-check"]
    assert set(part) == REQUIRED_FIELDS
    assert part["owner"] == "DriftPilot" and part["commit"] == "29bd154" and part["license"] == "Apache-2.0"
    assert part["dest"] == "src/commandpilot/update/"
    assert part["contract_tests"] == ["tests/vendor/test_update_check.py"]
    text = "\n".join(part["local_changes"])
    for word in ("errors.py", "REQ-90", "ssl_context", "opener", "api.github.com/repos/yusaku-umemoto/CommandPilot", "CommandPilot/<版>", "確認できませんでした", "third_party_src/driftpilot-29bd154/"):
        assert word in text, word


def test_the_self_update_part_is_recorded():
    """REQ-90：取ってきて署名を確認し、その場で入れ替える部分（写しの材料は 29bd154 のフォルダーに足した）。"""
    part = PARTS["driftpilot-self-update"]
    assert set(part) == REQUIRED_FIELDS
    assert part["owner"] == "DriftPilot" and part["commit"] == "29bd154" and part["license"] == "Apache-2.0"
    assert part["dest"] == "src/commandpilot/update/"
    assert part["contract_tests"] == ["tests/vendor/test_self_update.py"]
    text = "\n".join(part["local_changes"])
    for word in ("apply.py", "download.py", "keys.py", "prepare.py", "verify.py", "errors.py", "packaging/entry_gui.py", "--apply-update", "TEXTS", "check.ssl_context",
                 "data", "settings・data・_update", "公開の鍵", "main・backup", "DriftPilot の鍵は入れない", "third_party_src/driftpilot-29bd154/",
                 "tests/test_req253_self_update.py"):
        assert word in text, word
    assert "driftpilot-self-update" in {name for name in PARTS}


def test_the_self_update_material_was_added_to_the_same_folder_without_touching_the_older_files():
    """29bd154 のフォルダーに足したのは apply・download・keys・prepare・verify・gui_main.py・写し元の試験。REQ-89 で置いた物はそのまま（指紋は上の表）。フォルダーは 6 のまま。"""
    for relative in ("src/driftpilot/update/apply.py", "src/driftpilot/update/download.py", "src/driftpilot/update/keys.py",
                     "src/driftpilot/update/prepare.py", "src/driftpilot/update/verify.py", "packaging/gui_main.py", "tests/test_req253_self_update.py"):
        assert (UPDATE_MATERIAL / relative).is_file(), relative
    assert len([p for p in (ROOT / "third_party_src").iterdir() if p.is_dir()]) == 6


def test_notice_lists_the_self_update_files():
    notice = (ROOT / "NOTICE").read_text(encoding="utf-8")
    for name in ("apply.py, download.py, keys.py, prepare.py, verify.py", "src/commandpilot/update/errors.py", "packaging/entry_gui.py"):
        assert name in notice, name
    assert "DriftPilot (commit 29bd154)" in notice


def test_the_release_tools_part_is_recorded():
    part = PARTS["driftpilot-release-tools"]
    assert set(part) == REQUIRED_FIELDS
    assert part["owner"] == "DriftPilot" and part["commit"] == "29bd154" and part["license"] == "Apache-2.0"
    assert part["dest"] == "tools/release/"
    assert part["contract_tests"] == ["tests/vendor/test_release_tools.py"]
    text = "\n".join(part["local_changes"])
    for word in ("--key-dir", "release_common.py", "公開鍵", "never", "check_windows_zip.py"):
        assert word in text, word


def test_the_new_material_is_the_source_byte_for_byte():
    """third_party_src/driftpilot-29bd154/ は直さない（写し元の指紋と同じ）。README.md だけは CommandPilot が書いた。
    材料の tools/（署名の道具）は公開の書き出しに入らない（packaging/public-tree.toml）ので、その2ファイルを見る部分は開発のリポジトリだけ。"""
    for relative, expected in UPDATE_MATERIAL_SHA256.items():
        if not IS_DEV_TREE and relative.startswith("tools/"):
            continue
        assert hashlib.sha256((UPDATE_MATERIAL / relative).read_bytes()).hexdigest() == expected, relative
    found = sorted(p.relative_to(UPDATE_MATERIAL).as_posix() for p in UPDATE_MATERIAL.rglob("*") if p.is_file() and "__pycache__" not in p.parts)
    expected_files = sorted([*UPDATE_MATERIAL_SHA256, "README.md"])
    if not IS_DEV_TREE:
        expected_files = [name for name in expected_files if not name.startswith("tools/")]
    assert found == expected_files
    assert "29bd154" in (UPDATE_MATERIAL / "README.md").read_text(encoding="utf-8")


def test_the_older_materials_were_left_alone():
    """足したのは新しいフォルダーだけ。今ある写しの材料のフォルダーはそのまま残っている。"""
    names = sorted(p.name for p in (ROOT / "third_party_src").iterdir() if p.is_dir())
    for kept in ("convoypilot-2e09088", "driftpilot-3eaf224", "driftpilot-7921456", "partspilot-a1ef5d5", "unisonpilot-bc5574b", "driftpilot-29bd154"):
        assert kept in names, kept
    assert PARTS["driftpilot-llm-clients"]["commit"] == "7921456"


def test_the_new_material_notice_is_the_same_as_the_older_driftpilot_one():
    assert (UPDATE_MATERIAL / "NOTICE").read_bytes() == (ROOT / "third_party_src" / "driftpilot-7921456" / "NOTICE").read_bytes()


@dev_tree_only
def test_the_copied_files_say_where_they_came_from_and_the_commit():
    for relative in ("src/commandpilot/update/check.py", "tools/release/make_signing_key.py", "tools/release/sign_release.py"):
        head = "\n".join((ROOT / relative).read_text(encoding="utf-8").splitlines()[:25])
        assert "DriftPilot" in head and "29bd154" in head, relative


@dev_tree_only
def test_only_the_two_release_tools_are_in_the_tools_folder():
    dest = ROOT / PARTS["driftpilot-release-tools"]["dest"]
    assert sorted(path.name for path in dest.glob("*.py")) == ["make_signing_key.py", "sign_release.py"]


def test_notice_lists_the_update_check_and_the_release_tools():
    notice = (ROOT / "NOTICE").read_text(encoding="utf-8")
    assert "DriftPilot (commit 29bd154)" in notice
    assert "src/commandpilot/update/check.py" in notice and "tools/release/" in notice
    assert "7921456" in notice  # 今まで写した部品の記載も残っている
    assert "Mac dmg" in notice and ".app zip" not in notice

