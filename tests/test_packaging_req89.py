"""REQ-89 §2：配る物の名前・SHA256SUMS の形・Mac の dmg（作る・中身の確かめ）・機械の種類・公開の書き出しに署名の道具が入らないこと。

本物の hdiutil で小さな dmg を作って確かめるテストは Mac だけ（作れない環境では skip）。ネットワークには出ない。
"""

from __future__ import annotations

from commandpilot import __version__

import contextlib
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from tests.packaging_support import ROOT, load
from tests.test_packaging_req68 import mac_files, make_tree

rc = load("release_common.py", "release_common")
build = load("build.py")
check_dist = load("check_dist.py")
ex = load("export_public.py")

DIGEST_A = "a" * 64
DIGEST_B = "0123456789abcdef" * 4


# ---- 名前 ----


def test_the_asset_names_follow_the_series_form():
    assert rc.asset_name("0.1.0", "mac") == "CommandPilot-0.1.0-macos-arm64.dmg"
    assert rc.asset_name("0.1.0", "windows") == "CommandPilot-0.1.0-windows-x64.zip"
    assert rc.latest_asset_name("mac") == "CommandPilot-macos-arm64.dmg"
    assert rc.latest_asset_name("windows") == "CommandPilot-windows-x64.zip"
    with pytest.raises(ValueError):
        rc.asset_name("0.1.0", "linux")
    with pytest.raises(ValueError):
        rc.latest_asset_name("linux")
    assert rc.SUMS_NAME == "SHA256SUMS.txt" and rc.SIG_NAME == "SHA256SUMS.txt.sig"


def test_the_old_zip_name_function_is_gone():
    assert not hasattr(rc, "zip_name")


def test_the_name_pattern_matches_only_the_versioned_names_and_gives_the_version():
    for name in (rc.asset_name("0.1.0", "mac"), rc.asset_name("12.34.56", "windows")):
        found = rc.ASSET_NAME_PATTERN.fullmatch(name)
        assert found is not None and found.group(1) == name.split("-")[1]
    for name in (rc.latest_asset_name("mac"), rc.latest_asset_name("windows"), "CommandPilot-0.1.0-mac.zip", "CommandPilot-0.1-macos-arm64.dmg",
                 "CommandPilot-0.1.0-macos-arm64.dmg.sig", "x-CommandPilot-0.1.0-macos-arm64.dmg", "SHA256SUMS.txt", "CommandPilot-v0.1.0-windows-x64.zip"):
        assert rc.ASSET_NAME_PATTERN.fullmatch(name) is None, name


# ---- SHA256SUMS の行の形 ----


def test_the_sums_text_is_digest_two_spaces_name_lf_sorted_by_name_and_ascii():
    entries = {"CommandPilot-0.1.0-windows-x64.zip": DIGEST_B, "CommandPilot-0.1.0-macos-arm64.dmg": DIGEST_A}
    body = rc.sums_bytes(entries)
    assert body == (f"{DIGEST_A}  CommandPilot-0.1.0-macos-arm64.dmg\n{DIGEST_B}  CommandPilot-0.1.0-windows-x64.zip\n").encode("ascii")
    assert b"\r" not in body and body.endswith(b"\n") and not body.endswith(b"\n\n")
    assert rc.sums_bytes(list(entries.items())) == body  # 並び（タプル）でも同じ
    assert rc.sums_bytes(reversed(list(entries.items()))) == body  # 渡す順に関わらず名前の順
    for line in body.decode("ascii").splitlines():
        assert re.fullmatch(r"[0-9a-f]{64}  CommandPilot-\d+\.\d+\.\d+-(macos-arm64\.dmg|windows-x64\.zip)", line)


@pytest.mark.parametrize("digest", ["A" * 64, "a" * 63, "a" * 65, "g" * 64, ""])
def test_a_bad_digest_is_refused(digest: str):
    with pytest.raises(ValueError):
        rc.sums_bytes({"CommandPilot-0.1.0-macos-arm64.dmg": digest})


def test_a_name_with_odd_characters_is_refused():
    with pytest.raises(ValueError):
        rc.sums_bytes({"a b\nc": DIGEST_A})


def test_sha256_file_matches_hashlib(tmp_path: Path):
    import hashlib

    data = os.urandom(3 * 1024 * 1024 + 7)
    (tmp_path / "x.bin").write_bytes(data)
    assert rc.sha256_file(tmp_path / "x.bin") == hashlib.sha256(data).hexdigest()


# ---- 機械の種類 ----


@pytest.mark.parametrize("platform, machine", [("mac", "arm64"), ("windows", "AMD64"), ("windows", "x86_64")])
def test_the_machine_that_matches_the_name_is_accepted(platform: str, machine: str):
    rc.check_machine(platform, machine)


@pytest.mark.parametrize("platform, machine", [("mac", "x86_64"), ("mac", "AMD64"), ("windows", "arm64"), ("windows", "ARM64"), ("windows", "x86")])
def test_a_machine_that_does_not_match_the_name_is_refused(platform: str, machine: str):
    with pytest.raises(RuntimeError, match="作れません"):
        rc.check_machine(platform, machine)


def test_build_stops_on_the_wrong_machine_before_anything_else(monkeypatch):
    called: list[str] = []
    monkeypatch.setattr(build, "require_pyinstaller", lambda: called.append("pyinstaller"))
    with pytest.raises(RuntimeError, match="作れません"):
        build.build("darwin", machine="x86_64")
    assert called == []


# ---- make_dmg：hdiutil の引数と作業の場所（_run を偽にする） ----


@pytest.fixture
def fake_dist_env(tmp_path: Path, monkeypatch):
    dist, work = tmp_path / "dist", tmp_path / "work"
    (dist / "CommandPilot.app" / "Contents" / "MacOS").mkdir(parents=True)
    work.mkdir()
    licenses = work / "THIRD_PARTY_LICENSES.txt"
    licenses.write_text("pyte\nparamiko\nGNU LESSER GENERAL PUBLIC LICENSE\n", encoding="utf-8")
    monkeypatch.setattr(rc, "DIST_DIR", dist)
    monkeypatch.setattr(rc, "WORK_DIR", work)
    monkeypatch.setattr(rc, "LICENSES_TEXT_PATH", licenses)
    return dist


def test_make_dmg_calls_ditto_and_hdiutil_with_argument_lists_and_stages_the_three_documents(fake_dist_env: Path, monkeypatch):
    calls: list[list[str]] = []
    monkeypatch.setattr(build, "_run", lambda argv, **kw: (calls.append(list(argv)), "")[1])
    (rc.WORK_DIR / "dmg").mkdir()
    (rc.WORK_DIR / "dmg" / "old-leftover").write_text("x", encoding="utf-8")  # 前の作業の残りは消える
    out = build.make_dmg("0.1.0")
    staging = rc.WORK_DIR / "dmg"
    assert out == fake_dist_env / "CommandPilot-0.1.0-macos-arm64.dmg"
    assert calls == [
        ["ditto", str(fake_dist_env / "CommandPilot.app"), str(staging / "CommandPilot.app")],
        ["hdiutil", "create", "-volname", "CommandPilot 0.1.0", "-srcfolder", str(staging), "-ov", "-format", "UDZO", str(out)],
    ]
    assert all(isinstance(part, str) for call in calls for part in call)  # 引数の一覧（shell の文字列ではない）
    assert sorted(p.name for p in staging.iterdir()) == ["LICENSE", "NOTICE", "THIRD_PARTY_LICENSES.txt"]  # .app は偽の ditto なので入らない。残りは消えた
    assert (staging / "LICENSE").read_bytes() == (ROOT / "LICENSE").read_bytes()
    assert not (staging / "Applications").exists()  # Applications へのリンクは入れない


def test_make_dmg_removes_an_old_dmg_and_needs_the_app_and_the_documents(fake_dist_env: Path, monkeypatch):
    monkeypatch.setattr(build, "_run", lambda argv, **kw: "")
    old = fake_dist_env / "CommandPilot-0.1.0-macos-arm64.dmg"
    old.write_bytes(b"old")
    build.make_dmg("0.1.0")
    assert not old.exists()  # 偽の hdiutil は作らない。古い物が残って新しい物と取り違えられない
    rc.LICENSES_TEXT_PATH.unlink()
    with pytest.raises(build.BuildError, match="ライセンスの文書がありません"):
        build.make_dmg("0.1.0")
    import shutil

    shutil.rmtree(fake_dist_env / "CommandPilot.app")
    with pytest.raises(build.BuildError, match="できていません"):
        build.make_dmg("0.1.0")


def test_the_build_source_has_no_shell(monkeypatch):
    text = (ROOT / "packaging" / "build.py").read_text(encoding="utf-8")
    assert "shell=True" not in text and "os.system" not in text


# ---- 版なしの写しと SHA256SUMS ----


def test_write_release_files_makes_the_unversioned_copy_and_a_sums_with_only_this_build(fake_dist_env: Path):
    fake_dist_env.mkdir(exist_ok=True)
    dmg = fake_dist_env / rc.asset_name("0.1.0", "mac")
    dmg.write_bytes(b"dmg-bytes")
    (fake_dist_env / rc.SUMS_NAME).write_text("stale\n", encoding="utf-8")
    made = build.write_release_files(dmg, "mac")
    latest = fake_dist_env / "CommandPilot-macos-arm64.dmg"
    assert made == [latest, fake_dist_env / "SHA256SUMS.txt"]
    assert latest.read_bytes() == b"dmg-bytes"
    assert (fake_dist_env / "SHA256SUMS.txt").read_bytes() == rc.sums_bytes({dmg.name: rc.sha256_file(dmg)})
    assert (fake_dist_env / "SHA256SUMS.txt").read_text(encoding="ascii").count("\n") == 1  # 作った版つきの1つだけ（版なしの写しは書かない）


def test_the_windows_pipeline_ends_with_the_windows_names(fake_dist_env: Path):
    zipped = fake_dist_env / rc.asset_name("0.1.0", "windows")
    zipped.write_bytes(b"zip-bytes")
    build.write_release_files(zipped, "windows")
    assert (fake_dist_env / "CommandPilot-windows-x64.zip").read_bytes() == b"zip-bytes"
    assert "windows-x64.zip" in (fake_dist_env / "SHA256SUMS.txt").read_text(encoding="ascii")


# ---- check_tree ----


def test_check_tree_accepts_a_good_mac_tree_and_stops_on_a_bad_one(tmp_path: Path):
    good = make_tree(tmp_path / "good", mac_files())
    assert check_dist.check_tree(good, "mac") == []
    body = mac_files()
    body["CommandPilot.app/Contents/Resources/lab/run.py"] = "x"
    problems = check_dist.check_tree(make_tree(tmp_path / "bad", body), "mac")
    assert any("lab" in p for p in problems)


def test_check_tree_ignores_what_macos_puts_in_a_mounted_volume(tmp_path: Path):
    body = mac_files()
    body.update({".fseventsd/x": "x", ".Trashes/y": "y", ".DS_Store": "z"})
    assert check_dist.check_tree(make_tree(tmp_path / "t", body), "mac") == []


def test_check_tree_does_not_follow_a_link_to_a_folder(tmp_path: Path):
    outside = tmp_path / "outside"
    (outside / "tests").mkdir(parents=True)
    (outside / "tests" / "test_x.py").write_text("x", encoding="utf-8")
    tree = make_tree(tmp_path / "t", mac_files())
    (tree / "CommandPilot.app" / "Contents" / "Frameworks" / "linked").symlink_to(outside, target_is_directory=True)
    assert check_dist.check_tree(tree, "mac") == []  # 先の tests/ は見ない（リンクの名前だけ見る）


def test_check_tree_does_not_read_a_file_outside_through_a_link(tmp_path: Path):
    tree = make_tree(tmp_path / "t", mac_files())
    icon = tree / "CommandPilot.app" / "Contents" / "Resources" / rc.APP_ICON_MAC
    outside = tmp_path / "outside.icns"
    outside.write_bytes(icon.read_bytes())  # 中身は正しいが、フォルダの外
    icon.unlink()
    icon.symlink_to(outside)
    problems = check_dist.check_tree(tree, "mac")
    assert problems and any("フォルダの外" in p for p in problems), problems


def test_check_tree_on_a_missing_folder(tmp_path: Path):
    assert "フォルダがありません" in check_dist.check_tree(tmp_path / "none", "mac")[0]


# ---- check_dmg（つなぐ処理は差し替える） ----


class FakeMount:
    """つなぐ・外すを記録する偽のつなぐ処理。中で例外が出ても、外すが必ず呼ばれることを見る。"""

    def __init__(self, folder: Path):
        self.folder, self.events = folder, []

    @contextlib.contextmanager
    def __call__(self, path: Path):
        self.events.append(("attach", path.name))
        try:
            yield self.folder
        finally:
            self.events.append(("detach", path.name))


def test_check_dmg_attaches_checks_and_always_detaches(tmp_path: Path):
    tree = make_tree(tmp_path / "t", mac_files())
    mount = FakeMount(tree)
    dmg = tmp_path / rc.asset_name(__version__, "mac")
    assert check_dist.check_dmg(dmg, __version__, mount=mount) == []
    assert mount.events == [("attach", dmg.name), ("detach", dmg.name)]


def test_check_dmg_reports_problems_and_still_detaches(tmp_path: Path):
    body = mac_files()
    del body["LICENSE"]
    mount = FakeMount(make_tree(tmp_path / "t", body))
    dmg = tmp_path / rc.asset_name("0.1.0", "mac")
    problems = check_dist.check_dmg(dmg, "0.1.0", mount=mount)
    assert any("LICENSE" in p for p in problems)
    assert [e[0] for e in mount.events] == ["attach", "detach"]


def test_check_dmg_detaches_even_when_the_check_raises(tmp_path: Path, monkeypatch):
    mount = FakeMount(make_tree(tmp_path / "t", mac_files()))
    monkeypatch.setattr(check_dist, "check_tree", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    with pytest.raises(RuntimeError, match="boom"):
        check_dist.check_dmg(tmp_path / rc.asset_name("0.1.0", "mac"), "0.1.0", mount=mount)
    assert [e[0] for e in mount.events] == ["attach", "detach"]


def test_check_dmg_refuses_a_wrong_name_without_attaching(tmp_path: Path):
    mount = FakeMount(tmp_path)
    problems = check_dist.check_dmg(tmp_path / "CommandPilot-0.0.1-macos-arm64.dmg", "0.1.0", mount=mount)
    assert "dmg の名前" in problems[0] and mount.events == []
    assert check_dist.check_dmg(tmp_path / "CommandPilot-0.1.0-mac.dmg", "0.1.0", mount=mount) and mount.events == []


def test_check_dmg_turns_a_mount_failure_into_a_problem(tmp_path: Path):
    @contextlib.contextmanager
    def failing(path: Path):
        raise check_dist.MountError("dmg をつなげません（終了コード 1）")
        yield  # pragma: no cover

    problems = check_dist.check_dmg(tmp_path / rc.asset_name("0.1.0", "mac"), "0.1.0", mount=failing)
    assert problems == ["dmg をつなげません（終了コード 1）"]


class FakeHdiutil:
    def __init__(self, fail: tuple[str, ...] = ()):
        self.calls: list[list[str]] = []
        self.fail = fail

    def __call__(self, args: list[str]):
        self.calls.append(list(args))
        code = 1 if args[0] in self.fail and "-force" not in args else 0
        return subprocess.CompletedProcess(["hdiutil", *args], code, "", "refused" if code else "")


def test_mount_dmg_attaches_read_only_without_browsing_and_detaches(monkeypatch, tmp_path: Path):
    fake = FakeHdiutil()
    monkeypatch.setattr(check_dist, "_hdiutil", fake)
    monkeypatch.setattr(check_dist.tempfile, "tempdir", str(tmp_path))
    with check_dist.mount_dmg(tmp_path / "x.dmg") as mountpoint:
        assert mountpoint.is_dir()
    attach, detach = fake.calls
    assert attach[:4] == ["attach", "-readonly", "-nobrowse", "-noautoopen"] and attach[4:] == ["-mountpoint", str(mountpoint), str(tmp_path / "x.dmg")]
    assert detach == ["detach", str(mountpoint)]
    assert not mountpoint.exists()  # つなぎ先の一時フォルダも消す


def test_mount_dmg_detaches_even_when_the_body_raises(monkeypatch, tmp_path: Path):
    fake = FakeHdiutil()
    monkeypatch.setattr(check_dist, "_hdiutil", fake)
    monkeypatch.setattr(check_dist.tempfile, "tempdir", str(tmp_path))
    with pytest.raises(KeyError):
        with check_dist.mount_dmg(tmp_path / "x.dmg"):
            raise KeyError("inside")
    assert [c[0] for c in fake.calls] == ["attach", "detach"]


def test_mount_dmg_forces_the_detach_once_when_the_first_detach_fails(monkeypatch, tmp_path: Path):
    fake = FakeHdiutil(fail=("detach",))
    monkeypatch.setattr(check_dist, "_hdiutil", fake)
    monkeypatch.setattr(check_dist.tempfile, "tempdir", str(tmp_path))
    with check_dist.mount_dmg(tmp_path / "x.dmg"):
        pass
    assert [c[:2] for c in fake.calls[1:]] == [["detach", fake.calls[1][1]], ["detach", "-force"]]
    assert len(fake.calls) == 3  # 強制は1回だけ


def test_mount_dmg_failure_raises_a_mount_error_and_does_not_detach(monkeypatch, tmp_path: Path):
    fake = FakeHdiutil(fail=("attach",))
    monkeypatch.setattr(check_dist, "_hdiutil", fake)
    monkeypatch.setattr(check_dist.tempfile, "tempdir", str(tmp_path))
    with pytest.raises(check_dist.MountError, match="つなげません"):
        with check_dist.mount_dmg(tmp_path / "x.dmg"):
            pytest.fail("つなげていないのに中に入った")
    assert [c[0] for c in fake.calls] == ["attach"]
    assert list(tmp_path.glob("commandpilot-dmg-*")) == []


# ---- main の振り分け ----


def test_main_sends_dmg_and_zip_to_their_checks(monkeypatch, tmp_path: Path, capsys):
    seen: list[tuple[str, str]] = []
    monkeypatch.setattr(check_dist, "check_dmg", lambda path, *a, **k: (seen.append(("dmg", path.name)), [])[1])
    monkeypatch.setattr(check_dist, "check_zip", lambda path, platform, *a, **k: (seen.append(("zip", f"{path.name}:{platform}")), [])[1])
    assert check_dist.main([str(tmp_path / "CommandPilot-0.1.0-macos-arm64.dmg")]) == 0
    assert check_dist.main([str(tmp_path / "CommandPilot-0.1.0-windows-x64.zip")]) == 0
    assert seen == [("dmg", "CommandPilot-0.1.0-macos-arm64.dmg"), ("zip", "CommandPilot-0.1.0-windows-x64.zip:windows")]


def test_main_reports_a_dmg_problem_with_exit_code_1(monkeypatch, tmp_path: Path, capsys):
    monkeypatch.setattr(check_dist, "check_dmg", lambda path, *a, **k: ["中身が違います"])
    assert check_dist.main([str(tmp_path / "CommandPilot-0.1.0-macos-arm64.dmg")]) == 1
    assert "NG：中身が違います" in capsys.readouterr().err


# ---- 本物の hdiutil（Mac だけ。作れない環境では skip） ----


@pytest.mark.skipif(sys.platform != "darwin", reason="hdiutil は Mac にだけある")
def test_a_small_real_dmg_is_attached_checked_and_detached(tmp_path: Path):
    src = make_tree(tmp_path / "src", mac_files())
    dmg = tmp_path / rc.asset_name(__version__, "mac")
    done = subprocess.run(["hdiutil", "create", "-volname", f"CommandPilot {__version__}", "-srcfolder", str(src), "-ov", "-format", "UDZO", str(dmg)],
                          capture_output=True, text=True, timeout=300)
    if done.returncode != 0:
        pytest.skip(f"dmg を作れない環境：{(done.stderr or done.stdout)[:200]}")
    mountpoints: list[Path] = []
    real_mount = check_dist.mount_dmg

    @contextlib.contextmanager
    def spy(path: Path):
        with real_mount(path) as folder:
            mountpoints.append(folder)
            yield folder

    try:
        problems = check_dist.check_dmg(dmg, __version__, mount=spy)
    except check_dist.MountError as exc:  # 外せない・つなげない環境も problems の形で返るはずだが、念のため
        pytest.skip(str(exc))
    if problems and any("つなげません" in p for p in problems):
        pytest.skip(problems[0][:200])
    assert problems == []
    assert mountpoints and not mountpoints[0].exists()  # 外して、つなぎ先も消えた
    info = subprocess.run(["hdiutil", "info"], capture_output=True, text=True, timeout=60).stdout
    assert str(mountpoints[0]) not in info


# ---- 公開の書き出し ----


def test_the_public_export_never_includes_the_signing_tools_or_the_changelog():
    config = ex.load_config()
    assert "tools/" in config.never and "CHANGELOG.md" in config.never
    assert ex.selected(["tools/release/make_signing_key.py", "tools/release/sign_release.py", "CHANGELOG.md"], config) == []
    assert ex.selected(["tests/tools/test_open_device.py"], config) == ["tests/tools/test_open_device.py"]  # tests/ の中の tools は今までどおり
    assert not (ROOT / "packaging" / "commandpilot.spec").read_text(encoding="utf-8").count("tools/release")  # 配る物にも入れない
