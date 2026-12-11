"""バグ調査の直し（2回目）：更新と配布の穴（決定者 2026-12-09）。

1. 古い版への巻き戻しを防ぐ。署名の合った SHA256SUMS.txt の中の名前には版が入っている（CommandPilot-<版>-...）。
   アプリは、署名を確認した**後**に、その名前の版で「今の版より新しいか」「Release の版と同じか」を確かめ直す（prepare.check_signed_version）。
   SHA256SUMS.txt の形は変えない（0.1.0・0.1.1 の読み手 = verify.parse_sums は、形の違う行が1つでもあると全体を断るため）。
2. 配布物を作るときの依存の版を固定する（packaging/constraints.txt。build.py が作る前に照らす）。

偽の値と一時の Ed25519 の鍵だけ。ネットワークにはつながない。本物の鍵・本物のビルドは使わない。
"""

from __future__ import annotations

import importlib.metadata as metadata
import re
import tomllib
from functools import partial
from pathlib import Path

import pytest

from commandpilot import __version__
from commandpilot.update import prepare, verify
from commandpilot.update import download as download_mod
from commandpilot.update.check import UpdateStatus, parse_version
from commandpilot.update.errors import IntegrityError, NotNewerError, not_newer_text
from tests.dev_tree import dev_tree_only
from tests.packaging_support import ROOT, load
from tests.test_update_req90 import GOOD_ZIP_ENTRIES, NEW, OLD, Release, make_zip, new_key, signed, sums_of

rc = load("release_common.py", "release_common")
build = load("build.py", "cp_packaging_build")
export_public = load("export_public.py", "cp_packaging_export_public")

OLDER = "0.0.9"  # 今の版より古い、架空の「弱点のある古い版」


def old_windows_release(version: str = OLDER, **kw) -> Release:
    """署名の合った、古い版の Release（決定者の鍵で署名した本物の古い一覧を、配る場所を握った者が出し直す形）。"""
    return Release(f"CommandPilot-{version}-windows-x64.zip", make_zip(GOOD_ZIP_ENTRIES), **kw)


def run(release: Release, target: Path, *, latest: str = NEW, **kw):
    options = {
        "kind": "windows_zip",
        "target": target,
        "pid": 4242,
        "keys": release.keys(),
        "download": partial(download_mod.download, urlopen=release.urlopen),
        "machine": "arm64",
    }
    options.update(kw)
    return prepare.prepare_update(release.status(latest), **options)


@pytest.fixture
def target(tmp_path: Path) -> Path:
    folder = tmp_path / "CommandPilot"
    folder.mkdir()
    return folder


# ---- 1. 巻き戻し：今の作りでも通らない道（署名の外の tag_name を書き換えても、署名の合った一覧の名前に版がある） ----


def replayed(old: str, shown: str) -> Release:
    """配る場所を握った者が、署名の合った古い版の一覧・署名・配る物を、Release の情報（署名の外）では新しい版の名前で出す形。"""
    package = make_zip(GOOD_ZIP_ENTRIES)
    key, public = new_key()
    old_sums = sums_of({f"CommandPilot-{old}-windows-x64.zip": package, f"CommandPilot-{old}-macos-arm64.dmg": b"dmg"})
    return Release(f"CommandPilot-{shown}-windows-x64.zip", package, key=(key, public), sums=old_sums, sig=signed(key, old_sums))


def test_an_old_signed_release_under_a_newer_tag_is_refused(target):
    """古い版の一覧と配る物を、新しい版の tag_name と名前で出し直しても、署名の合った一覧に新しい版の名前が無いので止まる。"""
    release = replayed(OLDER, NEW)
    with pytest.raises(IntegrityError):
        run(release, target, latest=NEW)
    assert release_folders(target) == []
    # 一覧と署名だけを取ってきて止まる（配る物は取ってこない）
    assert [url.rsplit("/", 1)[-1] for url in release.urlopen.urls()] == [verify.SUMS_NAME, verify.SIG_NAME]


def test_an_old_signed_release_under_its_own_tag_is_refused(target):
    with pytest.raises(NotNewerError):
        run(old_windows_release(), target, latest=OLDER)
    assert release_folders(target) == []


def release_folders(target: Path) -> list[str]:
    root = target / "_update"
    return sorted(p.name for p in root.iterdir() if p.is_dir()) if root.is_dir() else []


# ---- 1. 巻き戻し：署名の後の値で確かめ直す（名前の作り方が変わっても、署名の合った名前の版で決める） ----


def test_the_version_in_the_signed_name_decides_even_if_the_asset_name_goes_wrong(target, monkeypatch):
    """配る物の名前の作り方が版を取り違えても（tag は新しい版・探す名前は古い版）、署名の合った名前の版が古ければ入れない。

    直す前は、署名の外の tag_name だけで「新しい」と決めていたので、古い版の配る物の準備ができてしまった。
    """
    monkeypatch.setattr(download_mod, "asset_name", lambda kind, version: f"CommandPilot-{OLDER}-windows-x64.zip")
    release = old_windows_release()
    with pytest.raises(NotNewerError) as caught:
        run(release, target, latest=NEW)
    assert caught.value.message == not_newer_text(__version__)
    assert release_folders(target) == []
    # 一覧と署名だけを取ってきて止まる（配る物は取ってこない）
    assert [url.rsplit("/", 1)[-1] for url in release.urlopen.urls()] == [verify.SUMS_NAME, verify.SIG_NAME]


def test_a_signed_name_that_disagrees_with_the_release_version_is_refused(target, monkeypatch):
    other = "9.9.9"
    monkeypatch.setattr(download_mod, "asset_name", lambda kind, version: f"CommandPilot-{other}-windows-x64.zip")
    release = Release(f"CommandPilot-{other}-windows-x64.zip", make_zip(GOOD_ZIP_ENTRIES))
    with pytest.raises(IntegrityError):
        run(release, target, latest=NEW)
    assert release_folders(target) == []


def test_the_signed_version_check_passes_a_newer_one_and_returns_it():
    assert prepare.check_signed_version(f"CommandPilot-{NEW}-windows-x64.zip", NEW, "windows_zip") == NEW
    assert prepare.check_signed_version(f"CommandPilot-{NEW}-macos-arm64.dmg", NEW, "mac_app") == NEW


@pytest.mark.parametrize(
    ("name", "kind"),
    [
        (f"CommandPilot-{NEW}-macos-arm64.dmg", "windows_zip"),  # 入れ方と違う配る物
        (f"CommandPilot-v{NEW}-windows-x64.zip", "windows_zip"),
        ("CommandPilot-９.８.７-windows-x64.zip", "windows_zip"),  # 全角の数字
        ("CommandPilot-1234567890.0.0-windows-x64.zip", "windows_zip"),  # 桁が多い
        ("CommandPilot-windows-x64.zip", "windows_zip"),  # 版なしの写し（SUMS には載せない）
        (f"DriftPilot-{NEW}-windows-x64.zip", "windows_zip"),
    ],
)
def test_odd_signed_names_are_refused(name, kind):
    with pytest.raises(IntegrityError):
        prepare.check_signed_version(name, NEW, kind)


@pytest.mark.parametrize("version", [OLD, OLDER])
def test_a_signed_name_of_the_same_or_an_older_version_is_not_newer(version):
    with pytest.raises(NotNewerError):
        prepare.check_signed_version(f"CommandPilot-{version}-windows-x64.zip", version, "windows_zip")


def test_the_plan_carries_the_signed_version(target):
    prepared = run(Release(f"CommandPilot-{NEW}-windows-x64.zip", make_zip(GOOD_ZIP_ENTRIES)), target)
    assert prepared.to_version == NEW and prepared.staging.name == NEW


# ---- 1. 互換：SHA256SUMS.txt の形は変えない ----


def test_sums_with_an_extra_kind_of_line_would_break_the_reader_of_0_1_0_and_0_1_1():
    """0.1.0・0.1.1 の読み手（今の verify.parse_sums と同じ。写し元とロジックが同じことは tests/vendor/test_self_update.py が見る）は、
    形の違う行が1つでもあると一覧を丸ごと断る。だから通し番号などの行は足さず、名前の中の版で巻き戻しを防ぐ。"""
    sums = sums_of({f"CommandPilot-{NEW}-windows-x64.zip": b"zip"})
    assert verify.parse_sums(sums)
    for extra in (b"sequence: 3\n", b"# serial 3\n", b"3\n"):
        with pytest.raises(IntegrityError):
            verify.parse_sums(sums + extra)


@pytest.mark.parametrize("app_version", ["0.1.2", "0.2.0"])
@pytest.mark.parametrize("published", ["0.1.0", "0.1.1"])
def test_a_newer_app_does_not_install_the_published_0_1_0_or_0_1_1(target, monkeypatch, app_version, published):
    """次の版からのアプリは、公開済みの 0.1.0・0.1.1 の一覧（版の名前は署名の中にある）を、古い版として入れない。"""
    monkeypatch.setattr(prepare, "__version__", app_version)
    release = old_windows_release(published)
    with pytest.raises(NotNewerError) as caught:
        run(release, target, latest=published)
    assert caught.value.message == not_newer_text(app_version)
    with pytest.raises(IntegrityError):  # tag と名前だけ新しくしても、署名の合った一覧にその名前が無い
        run(replayed(published, "9.9.9"), target, latest="9.9.9")
    assert release_folders(target) == []


def test_an_old_app_reads_the_sums_of_the_next_release(target, monkeypatch):
    """次の版の一覧は、今と同じ形（名前の順・LF・ASCII。release_common.sums_bytes）。今の読み手で読めて、0.1.1 からの準備が通る。"""
    monkeypatch.setattr(prepare, "__version__", "0.1.1")
    package = make_zip(GOOD_ZIP_ENTRIES)
    names = {f"CommandPilot-0.1.2-windows-x64.zip": package, f"CommandPilot-0.1.2-macos-arm64.dmg": b"dmg"}
    sums = rc.sums_bytes({name: rc.sha256_hex(data) for name, data in names.items()})
    assert sums == sums_of(names)
    key, public = new_key()
    release = Release("CommandPilot-0.1.2-windows-x64.zip", package, key=(key, public), sums=sums, sig=signed(key, sums))
    prepared = run(release, target, latest="0.1.2")
    assert prepared.to_version == "0.1.2"


# ---- 2. 依存の版の固定 ----

CONSTRAINTS = ROOT / "packaging" / "constraints.txt"
# この一覧を作った Mac の .venv には入っていないので、まだ版を固定していない Windows だけの依存（Windows で作るときに足す。constraints.txt の説明）
WINDOWS_ONLY_UNPINNED = {"pythonnet", "clr-loader", "pywin32-ctypes"}


def _canonical(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def test_the_constraints_file_reads_pins_and_platform_markers():
    pins = rc.read_constraints(CONSTRAINTS)
    assert pins, "constraints.txt が空です"
    names = [pin.name for pin in pins]
    assert len(names) == len(set(names))
    by_name = {pin.name: pin for pin in pins}
    assert by_name["pyinstaller"].version == "6.22.3"  # requirements-build.txt と同じ
    assert by_name["paramiko"].version == "5.1.0" and by_name["pyte"].version == "0.8.2"  # pyproject の == と同じ
    assert by_name["pyobjc-core"].platform == "darwin" and by_name["paramiko"].platform is None
    assert "pytest" not in by_name  # 開発だけの道具は入れない


@pytest.mark.parametrize(
    "line",
    ["openai>=3.31", "openai", "openai==3.51.0 ; python_version >= '3.14'", "-e .", "openai==3.51.0 --hash=sha256:00"],
)
def test_the_constraints_reader_refuses_lines_it_does_not_understand(tmp_path, line):
    path = tmp_path / "constraints.txt"
    path.write_text(f"# 説明\n{line}\n", encoding="utf-8")
    with pytest.raises(ValueError):
        rc.read_constraints(path)


def test_the_pinned_versions_agree_with_pyproject_and_the_build_requirements():
    pins = {pin.name: pin.version for pin in rc.read_constraints(CONSTRAINTS)}
    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    for dependency in pyproject["project"]["dependencies"]:
        name = _canonical(re.match(r"[A-Za-z0-9._-]+", dependency).group(0))
        assert name in pins, f"{name} が constraints.txt にありません"
        exact = re.search(r"==([0-9][^;,\s]*)", dependency)
        if exact:
            assert pins[name] == exact.group(1), name
    for line in (ROOT / "packaging" / "requirements-build.txt").read_text(encoding="utf-8").splitlines():
        if line.strip() and not line.lstrip().startswith("#"):
            name, version = line.strip().split("==")
            assert pins[_canonical(name)] == version


def test_pyproject_keeps_ranges_not_pins_for_the_library_install():
    """固定は constraints.txt で行う。pyproject の範囲はむやみに == にしない（今 == なのは、前から決めて固定している paramiko・pyte だけ）。"""
    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    pinned = {_canonical(re.match(r"[A-Za-z0-9._-]+", d).group(0)) for d in pyproject["project"]["dependencies"] if "==" in d.split(";")[0]}
    assert pinned == {"paramiko", "pyte"}


def _runtime_closure() -> dict[str, str]:
    """pyproject の実行時の依存と、その先の依存（この OS で当たる物だけ。extra は辿らない）の、入っている版。"""
    from packaging.requirements import Requirement

    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    found: dict[str, str] = {}
    stack = [Requirement(text) for text in pyproject["project"]["dependencies"]]
    while stack:
        requirement = stack.pop()
        if requirement.marker is not None and not requirement.marker.evaluate({"extra": ""}):
            continue
        name = _canonical(requirement.name)
        if name in found:
            continue
        found[name] = metadata.version(requirement.name)
        stack.extend(Requirement(text) for text in metadata.distribution(requirement.name).requires or [])
    return found


@dev_tree_only  # 公開の木を使う人の環境は、決定者の作る環境と版が違ってよい
def test_the_pinned_runtime_dependencies_match_the_venv():
    """実行時の依存とその先の依存が、全部 constraints.txt にあり、版が今の .venv と同じ（ずれたら、どちらかを直す）。"""
    pins = {pin.name: pin for pin in rc.read_constraints(CONSTRAINTS) if pin.applies()}
    problems = []
    for name, installed in sorted(_runtime_closure().items()):
        if name not in pins:
            if name not in WINDOWS_ONLY_UNPINNED:
                problems.append(f"{name} {installed}：constraints.txt にありません")
        elif pins[name].version != installed:
            problems.append(f"{name}：constraints.txt は {pins[name].version}、.venv は {installed}")
    assert problems == []


def test_the_build_stops_when_an_installed_version_differs_from_the_pins(tmp_path):
    path = tmp_path / "constraints.txt"
    path.write_text('alpha==1.0\nbeta==2.0\ngamma==3.0 ; sys_platform == "win32"\ndelta==4.0 ; sys_platform == "darwin"\n',
                    encoding="utf-8")
    installed = {"alpha": "1.0", "beta": "2.1", "delta": "4.0"}
    assert build.pinned_version_problems(path, version_of=installed.get, sys_platform="darwin") == [
        "beta：入っている版 2.1・固定した版 2.0",
    ]
    assert build.pinned_version_problems(path, version_of=installed.get, sys_platform="win32") == [
        "beta：入っている版 2.1・固定した版 2.0",
        "gamma：入っていません（固定した版 3.0）",
    ]
    with pytest.raises(build.BuildError) as caught:
        build.check_pinned_versions(path, version_of=installed.get, sys_platform="darwin")
    assert "-c packaging/constraints.txt" in str(caught.value)
    build.check_pinned_versions(path, version_of={**installed, "beta": "2.0"}.get, sys_platform="darwin")


def test_the_build_checks_the_pins_before_running_pyinstaller(monkeypatch):
    calls = []
    monkeypatch.setattr(build, "require_pyinstaller", lambda: calls.append("pyinstaller"))
    monkeypatch.setattr(build, "check_pinned_versions", lambda *a, **k: calls.append("pins") or (_ for _ in ()).throw(build.BuildError("x")))
    with pytest.raises(build.BuildError):
        build.build("darwin", machine="arm64")
    assert calls == ["pyinstaller", "pins"]


def test_the_build_docs_use_the_constraints():
    readme = (ROOT / "packaging" / "README.md").read_text(encoding="utf-8")
    assert "pip install -e . -c packaging/constraints.txt" in readme
    assert "pip install -r packaging/requirements-build.txt -c packaging/constraints.txt" in readme
    assert "constraints.txt" in (ROOT / "packaging" / "requirements-build.txt").read_text(encoding="utf-8")


def test_the_constraints_go_to_the_public_tree_and_have_nothing_local():
    config = export_public.load_config()
    assert export_public.selected(["packaging/constraints.txt"], config) == ["packaging/constraints.txt"]
    assert export_public.scan_text(CONSTRAINTS.read_text(encoding="utf-8"), config, ()) == []


def test_these_tests_expect_a_newer_fake_version():
    assert parse_version(OLDER) < parse_version(__version__) < parse_version(NEW)
    assert isinstance(UpdateStatus("newer", OLD), UpdateStatus)
