"""REQ-69：Mac の .app を、自分で作った証明書で署名する（packaging/build.py）。

codesign は偽物に差し替える（本物の証明書・キーチェーンには触れない）。証明書の名前はすべて架空。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.dev_tree import dev_tree_only
from tests.packaging_support import ROOT, load

rc = load("release_common.py", "release_common")
build = load("build.py")

IDENTITY = "Example CommandPilot Signing"
REQUIREMENT = 'designated => identifier "io.github.example.commandpilot" and certificate leaf = H"0123456789abcdef"'


# ---- 名前の求め方：環境変数が先、設定ファイル、空、形の誤り ----


def test_the_environment_variable_comes_first(tmp_path: Path):
    settings = tmp_path / "signing.local.toml"
    settings.write_text('identity = "From File"\n', encoding="utf-8")
    assert build.signing_identity({build.SIGN_ENV: "  From Env  "}, settings) == "From Env"


def test_the_settings_file_is_used_when_there_is_no_environment_variable(tmp_path: Path):
    settings = tmp_path / "signing.local.toml"
    settings.write_text('identity = "From File"\n', encoding="utf-8")
    assert build.signing_identity({}, settings) == "From File"
    assert build.signing_identity({build.SIGN_ENV: "   "}, settings) == "From File"  # 空の環境変数は無いのと同じ


def test_no_name_anywhere_means_no_signing(tmp_path: Path):
    assert build.signing_identity({}, tmp_path / "none.toml") is None
    empty = tmp_path / "signing.local.toml"
    empty.write_text('identity = "  "\n', encoding="utf-8")
    assert build.signing_identity({}, empty) is None
    empty.write_text("# 名前なし\n", encoding="utf-8")
    assert build.signing_identity({}, empty) is None


def test_a_badly_shaped_settings_file_stops_with_how_to_fix_it(tmp_path: Path):
    settings = tmp_path / "signing.local.toml"
    settings.write_text("identity = [[[", encoding="utf-8")
    with pytest.raises(build.BuildError, match="署名の設定ファイルを読めません"):
        build.signing_identity({}, settings)
    settings.write_text("identity = 3\n", encoding="utf-8")
    with pytest.raises(build.BuildError, match="identity は文字にしてください"):
        build.signing_identity({}, settings)


@dev_tree_only  # .gitignore は公開用の木に無い
def test_the_real_settings_file_is_ignored_by_git_and_the_default_environment_is_the_process_one(monkeypatch):
    monkeypatch.setenv(build.SIGN_ENV, "From Process Env")
    assert build.signing_identity() == "From Process Env"
    assert "packaging/signing.local.toml" in (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()


# ---- 名前があるとき：codesign の呼び方 ----


class FakeCodesign:
    """``build._run`` の代わり。呼ばれた引数を記録し、``-d -r-`` には designated requirement を返す。"""

    def __init__(self, fail_on: str | None = None) -> None:
        self.calls: list[list[str]] = []
        self.fail_on = fail_on

    def __call__(self, argv: list[str], *, capture: bool = False, cwd=None, env=None) -> str:
        self.calls.append(list(argv))
        if self.fail_on is not None and self.fail_on in argv:
            raise build.BuildError(f"コマンドが失敗しました（終了コード 1）：{' '.join(argv)}")
        if argv[:3] == ["codesign", "-d", "-r-"]:
            return f"Executable=/x/CommandPilot.app/Contents/MacOS/CommandPilot\n{REQUIREMENT}\n"
        return ""


def test_sign_app_calls_codesign_in_order_without_the_hardened_runtime(monkeypatch, tmp_path: Path):
    fake = FakeCodesign()
    monkeypatch.setattr(build, "_run", fake)
    app = tmp_path / "CommandPilot.app"
    requirement = build.sign_app(app, IDENTITY)
    assert fake.calls == [
        ["codesign", "--force", "--deep", "--sign", IDENTITY, str(app)],
        ["codesign", "--verify", "--deep", "--strict", str(app)],
        ["codesign", "-d", "-r-", str(app)],
    ]
    assert all("--options" not in call and "--entitlements" not in call for call in fake.calls)  # 強化ランタイム・権限ファイルは使わない
    assert requirement == REQUIREMENT


@pytest.mark.parametrize("failing", ["--force", "--verify"])
def test_a_failing_codesign_stops_with_how_to_fix_it(monkeypatch, tmp_path: Path, failing: str):
    fake = FakeCodesign(fail_on=failing)
    monkeypatch.setattr(build, "_run", fake)
    with pytest.raises(build.BuildError) as caught:
        build.sign_app(tmp_path / "CommandPilot.app", IDENTITY)
    text = str(caught.value)
    assert IDENTITY in text and "security find-identity -p codesigning" in text and "コード署名" in text
    if failing == "--force":
        assert len(fake.calls) == 1  # 署名できなければ、確かめには進まない


# ---- build() の流れ：署名は PyInstaller の後・ZIP の前 ----


def _fake_pipeline(monkeypatch, tmp_path: Path, fake: FakeCodesign) -> list[str]:
    steps: list[str] = []
    monkeypatch.setattr(build, "require_pyinstaller", lambda: None)
    monkeypatch.setattr(build.third_party_licenses, "write", lambda path: steps.append("licenses"))
    monkeypatch.setattr(build, "check_app_icons", lambda: steps.append("icons"))
    monkeypatch.setattr(build, "run_pyinstaller", lambda: steps.append("pyinstaller"))
    monkeypatch.setattr(build, "make_dmg", lambda version: (steps.append("zip"), tmp_path / "x.dmg")[1])
    monkeypatch.setattr(build.check_dist, "check_dmg", lambda out, version: [])
    monkeypatch.setattr(build, "write_release_files", lambda out, platform: [])
    monkeypatch.setattr(build.check_dist, "check_zip", lambda out, platform, version: [])
    monkeypatch.setattr(rc, "DIST_DIR", tmp_path / "dist")
    monkeypatch.setattr(build, "_run", lambda argv, **kw: (steps.append("codesign " + argv[1]), fake(argv, **kw))[1])
    return steps


def test_with_a_name_build_signs_after_pyinstaller_and_before_the_zip(monkeypatch, tmp_path: Path, capsys):
    steps = _fake_pipeline(monkeypatch, tmp_path, FakeCodesign())
    build.build("darwin", identity=IDENTITY, machine="arm64")
    assert steps == ["licenses", "icons", "pyinstaller", "codesign --force", "codesign --verify", "codesign -d", "zip"]
    printed = capsys.readouterr().out
    assert REQUIREMENT in printed and build.UNSIGNED_NOTICE not in printed


def test_without_a_name_build_says_it_is_unsigned_and_does_not_call_codesign(monkeypatch, tmp_path: Path, capsys):
    fake = FakeCodesign()
    steps = _fake_pipeline(monkeypatch, tmp_path, fake)
    build.build("darwin", machine="arm64")
    assert steps == ["licenses", "icons", "pyinstaller", "zip"]
    assert fake.calls == []
    printed = capsys.readouterr().out
    assert "署名していないので、版を入れ替えるたびにキーチェーンの確認が出ます" in printed


def test_windows_never_signs(monkeypatch, tmp_path: Path, capsys):
    fake = FakeCodesign()
    steps = _fake_pipeline(monkeypatch, tmp_path, fake)
    monkeypatch.setattr(build, "zip_windows", lambda version: (steps.append("zip"), tmp_path / "x.zip")[1])
    build.build("win32", identity=IDENTITY, machine="AMD64")
    assert fake.calls == [] and "codesign" not in " ".join(steps)
    assert build.UNSIGNED_NOTICE not in capsys.readouterr().out  # Windows には Mac の知らせを出さない


def test_main_passes_the_name_it_found(monkeypatch):
    seen: dict[str, object] = {}
    monkeypatch.setattr(build, "signing_identity", lambda: IDENTITY)
    monkeypatch.setattr(build, "build", lambda *a, **kw: seen.update(kw))
    assert build.main([]) == 0
    assert seen == {"identity": IDENTITY}


def test_the_default_build_does_not_look_for_the_users_certificate():
    import inspect

    assert inspect.signature(build.build).parameters["identity"].default is None  # 名前を求めるのは main だけ
