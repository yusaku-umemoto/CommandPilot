"""相手の CLI を探す順番（合意 v1.1 の10章。REQ-59）。設定・隣・/Applications・Launch Services は偽物に差し替える。値はすべて架空。"""

from __future__ import annotations

import logging
import os
import stat
import sys
from pathlib import Path

import pytest

from commandpilot.pilot_call import peer
from commandpilot.pilot_call.peer import (
    FOUND_APPLICATIONS,
    FOUND_BESIDE,
    FOUND_LAUNCH_SERVICES,
    FOUND_SETTINGS,
    Environment,
    PeerCli,
    PeerNotFound,
    find_peer,
)
from commandpilot.settings.config import Config, save_config

FAKE_CLI = Path(__file__).resolve().parent.parent / "fixtures" / "partspilot" / "fake_partspilot_cli.py"


class World:
    """偽のファイルの世界。files に置いたファイルだけがあり、probe は files の値（capabilities）を返す。"""

    def __init__(self, **more) -> None:
        self.files: dict[Path, dict | None] = {}
        self.probed: list[Path] = []
        self.asked: list[str] = []
        self.launch: Path | None = None
        self.more = more

    def put(self, path: str | Path, product: str = "PartsPilot", operations=("voice-serve",)) -> Path:
        path = Path(path)
        self.files[path] = {
            "product": product,
            "version": "1.2.3",
            "operations": {name: {"component_version": "0.1.0"} if name == "voice-serve" else {} for name in operations},
        }
        return path

    def env(self, **more) -> Environment:
        def probe(path: Path):
            self.probed.append(path)
            return self.files.get(path)

        def launch(bundle_id: str):
            self.asked.append(bundle_id)
            return self.launch

        values = {"frozen": True, "platform": "darwin", "executable": Path("/Users/tester/Apps/CommandPilot.app/Contents/MacOS/commandpilot-gui"),
                  "home": Path("/Users/tester"), "launch_services": launch, "probe": probe, "is_file": lambda p: p in self.files,
                  "trusted": lambda cli, container: None}  # 偽の場所は、持ち主・書き込み権の確かめを通さない（確かめは test_bughunt_peer_trust.py）
        values.update(self.more)
        values.update(more)
        return Environment(**values)


MAC_CLI = "PartsPilot.app/Contents/MacOS/partspilot-cli"


def test_mac_order_is_settings_beside_applications_then_launch_services():
    world = World()
    settings = Path("/opt/custom/partspilot-cli")
    beside = world.put(f"/Users/tester/Apps/{MAC_CLI}")
    world.put(f"/Applications/{MAC_CLI}")
    found = find_peer("PartsPilot", configured=str(settings), env=world.env())
    assert isinstance(found, PeerCli) and found.cli == beside and found.found_by == FOUND_BESIDE  # 設定の場所には無いので、隣へ進む
    world.put(settings)
    found = find_peer("PartsPilot", configured=str(settings), env=world.env())
    assert isinstance(found, PeerCli) and found.cli == settings and found.found_by == FOUND_SETTINGS  # 設定が先


def test_mac_looks_in_applications_user_applications_and_their_pilot_series_in_that_order():
    world = World()
    wanted = [
        f"/Applications/{MAC_CLI}", f"/Applications/PilotSeries/{MAC_CLI}",
        f"/Users/tester/Applications/{MAC_CLI}", f"/Users/tester/Applications/PilotSeries/{MAC_CLI}",
    ]
    for index, path in enumerate(wanted):
        world = World()
        world.put(path)
        found = find_peer("PartsPilot", env=world.env())
        assert isinstance(found, PeerCli) and found.cli == Path(path) and found.found_by == FOUND_APPLICATIONS
        assert world.asked == [], index  # 見つかったので、Launch Services には聞かない


def test_mac_asks_launch_services_last_with_the_bundle_identifier():
    world = World()
    world.launch = Path("/Volumes/Disk/PartsPilot.app")
    world.put(f"/Volumes/Disk/{MAC_CLI}")
    found = find_peer("PartsPilot", env=world.env())
    assert isinstance(found, PeerCli) and found.found_by == FOUND_LAUNCH_SERVICES and found.cli == Path(f"/Volumes/Disk/{MAC_CLI}")
    assert world.asked == ["io.github.yusaku-umemoto.partspilot"]


def test_windows_order_is_settings_then_the_folder_one_level_above():
    world = World(platform="win32", executable=Path("C:/PilotSeries/CommandPilot/commandpilot-gui.exe"))
    beside = world.put(Path("C:/PilotSeries/CommandPilot").parent / "PartsPilot" / "partspilot-cli.exe")
    found = find_peer("PartsPilot", env=world.env())
    assert isinstance(found, PeerCli) and found.cli == beside and found.found_by == FOUND_BESIDE
    custom = world.put(Path("D:/tools/partspilot-cli.exe"))
    found = find_peer("PartsPilot", configured=str(custom), env=world.env())
    assert isinstance(found, PeerCli) and found.found_by == FOUND_SETTINGS and found.cli == custom
    assert world.asked == []  # Windows では Launch Services に聞かない


def test_a_cli_whose_product_differs_is_skipped_and_the_next_place_is_tried():
    world = World()
    other = world.put("/opt/other/cli", product="DriftPilot")
    beside = world.put(f"/Users/tester/Apps/{MAC_CLI}")
    found = find_peer("PartsPilot", configured=str(other), env=world.env())
    assert isinstance(found, PeerCli) and found.cli == beside
    assert world.probed[:2] == [other, beside]


def test_a_place_that_cannot_be_read_is_skipped_too():
    world = World()
    bad = Path("/opt/broken/cli")
    world.files[bad] = None  # ファイルはあるが capabilities を読めない
    beside = world.put(f"/Users/tester/Apps/{MAC_CLI}")
    found = find_peer("PartsPilot", configured=str(bad), env=world.env())
    assert isinstance(found, PeerCli) and found.cli == beside


def test_development_run_uses_only_the_configured_place():
    world = World(frozen=False)
    world.put(f"/Users/tester/Apps/{MAC_CLI}")
    world.put(f"/Applications/{MAC_CLI}")
    world.launch = Path("/Volumes/Disk/PartsPilot.app")
    found = find_peer("PartsPilot", env=world.env())
    assert isinstance(found, PeerNotFound) and "設定してください" in found.message
    assert world.probed == [] and world.asked == []  # 設定が空なら、何も探さない・何も呼ばない
    configured = world.put("/opt/dev/partspilot-cli")
    found = find_peer("PartsPilot", configured=str(configured), env=world.env())
    assert isinstance(found, PeerCli) and found.cli == configured and found.found_by == FOUND_SETTINGS


def test_not_found_gives_the_guidance_and_names_what_was_tried():
    world = World()
    found = find_peer("PartsPilot", env=world.env())
    assert isinstance(found, PeerNotFound)
    assert found.message == "PartsPilot の CLI のパスを設定してください（設定ダイアログの「音声入力」タブ）"
    assert len(found.tried) >= 5 and all(why for _, why in found.tried)


def test_the_result_carries_operations_and_versions():
    world = World()
    world.put(f"/Applications/{MAC_CLI}", operations=("investigate", "voice-serve"))
    found = find_peer("PartsPilot", env=world.env())
    assert isinstance(found, PeerCli)
    assert found.has("voice-serve") and found.has("investigate") and not found.has("serve")
    assert found.version == "1.2.3" and found.component_version == "0.1.0"
    world2 = World()
    world2.put(f"/Applications/{MAC_CLI}", operations=("investigate",))
    other = find_peer("PartsPilot", env=world2.env())
    assert isinstance(other, PeerCli) and not other.has("voice-serve") and other.component_version is None


def test_finding_a_place_does_not_write_the_settings(tmp_path: Path):
    config = tmp_path / "config.toml"
    save_config(Config(), config)
    before = config.read_bytes()
    world = World()
    world.put(f"/Applications/{MAC_CLI}")
    assert isinstance(find_peer("PartsPilot", env=world.env()), PeerCli)
    assert config.read_bytes() == before
    assert sorted(path.name for path in tmp_path.iterdir()) == ["config.toml"]


def test_where_it_was_found_goes_to_the_log(caplog: pytest.LogCaptureFixture):
    world = World()
    world.put(f"/Applications/{MAC_CLI}")
    with caplog.at_level(logging.INFO, logger="commandpilot.pilot_call.peer"):
        find_peer("PartsPilot", env=world.env())
    text = "\n".join(record.getMessage() for record in caplog.records)
    assert "PartsPilot" in text and f"/Applications/{MAC_CLI}" in text and "アプリのフォルダ" in text


def test_unknown_peers_are_refused_and_only_partspilot_is_in_the_table():
    assert set(peer.PEERS) == {"PartsPilot"}
    with pytest.raises(ValueError):
        find_peer("DriftPilot", env=World().env())


def test_the_real_capabilities_call_uses_an_argument_list_and_checks_the_product(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    if sys.platform == "win32":
        pytest.skip("シェルの台本を使うので Windows では流さない")
    script = tmp_path / "partspilot-cli"
    script.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{FAKE_CLI}" "$@"\n', encoding="utf-8")
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    env = Environment(frozen=False)
    found = find_peer("PartsPilot", configured=str(script), env=env)
    assert isinstance(found, PeerCli) and found.has("voice-serve") and found.component_version == "0.1.0-fake" and found.version == "9.9.9-fake"
    monkeypatch.setenv("FAKE_PRODUCT", "DriftPilot")
    assert isinstance(find_peer("PartsPilot", configured=str(script), env=env), PeerNotFound)
    monkeypatch.delenv("FAKE_PRODUCT")
    monkeypatch.setenv("FAKE_NO_VOICE", "1")
    found = find_peer("PartsPilot", configured=str(script), env=env)
    assert isinstance(found, PeerCli) and not found.has("voice-serve")


def test_a_tilde_in_the_configured_place_is_expanded(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    monkeypatch.setenv("HOME", str(tmp_path))
    world = World(frozen=False)
    expected = world.put(Path(os.path.expanduser("~/bin/partspilot-cli")))
    found = find_peer("PartsPilot", configured="~/bin/partspilot-cli", env=world.env())
    assert isinstance(found, PeerCli) and found.cli == expected


def test_a_chosen_app_bundle_is_read_as_the_cli_inside_it_on_mac():
    world = World(frozen=False)
    inside = world.put(f"/Users/tester/Desktop/{MAC_CLI}")
    found = find_peer("PartsPilot", configured="/Users/tester/Desktop/PartsPilot.app", env=world.env())
    assert isinstance(found, PeerCli) and found.cli == inside and found.found_by == FOUND_SETTINGS
    other = World(frozen=False, platform="win32")
    plain = other.put("/opt/dev/PartsPilot.app")  # Mac 以外では、読み替えない
    assert find_peer("PartsPilot", configured="/opt/dev/PartsPilot.app", env=other.env()).cli == plain
