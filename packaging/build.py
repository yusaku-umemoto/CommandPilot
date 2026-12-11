"""配布物（Mac の ``CommandPilot.app``・Windows の ``CommandPilot\\``）を作り、Mac は dmg に、Windows は ZIP にする（REQ-68・REQ-89。ADR-0005）。

``python packaging/build.py``（リポジトリの直下から。Mac は Mac で、Windows は Windows で動かす。手順は packaging/README.md）。

順番：
1. PyInstaller があるかを確かめる（無ければ入れ方を出して止まる）。入っている依存の版が固定の一覧（``packaging/constraints.txt``）と同じかを照らす
   （決定者 2026-12-09。違えば入れ直し方を出して止まる）
2. 依存のライセンスの一覧（THIRD_PARTY_LICENSES.txt）を作る（全文が見つからない依存があれば止まる）
3. 配る物のアイコン（ピクセル風の ``CommandPilot_Business.icns``・``.ico``・``_1024.png``。REQ-76）が、あり、SHA-256 が期待の値と同じかを確かめる
   （spec が .icns・.ico を直接指す。作らない）
4. PyInstaller の onedir を動かす（作業の場所 ``build/pyinstaller/``、出力 ``dist/``。どちらも .gitignore 済み）
5. 配る物にする。Mac は ``.app`` と3つの文書（LICENSE・NOTICE・THIRD_PARTY_LICENSES.txt）を入れた dmg（``hdiutil create``。shell は使わず引数の一覧で呼ぶ。
   ``.app`` は ``ditto`` で写し、リンクと実行の権限を保つ）。Windows は Python の ``zipfile`` で ZIP。
   名前は ``CommandPilot-<版>-macos-arm64.dmg``・``CommandPilot-<版>-windows-x64.zip``
6. 配布物の中身を確かめる（check_dist.py。dmg は ``hdiutil attach -readonly -nobrowse`` でつないで見て、外す）
7. 版なしの写し（``CommandPilot-macos-arm64.dmg``・``CommandPilot-windows-x64.zip``）と、版つきの1つだけを書いた ``SHA256SUMS.txt`` を ``dist/`` に作る
   （署名と、版つきの2つをそろえた SHA256SUMS は tools/release/sign_release.py。docs/notes/release-process.md）

作る機械の種類を、名前と合わせる（Mac は arm64、Windows は AMD64・x86_64 のときだけ。違えば PyInstaller の前に止める）。
公証はしない（決定者 2026-11-22）。作った .app は、初めて開くとき macOS に止められる（README の入れ方）。
署名（REQ-69）：Mac は、キーチェーンにある「コード署名」の証明書の名前を受け取ったときだけ、PyInstaller の後・dmg の前に ``.app`` を署名する
（dmg の中の ``.app`` が署名された物になる。名前の受け口は環境変数 ``COMMANDPILOT_CODESIGN_IDENTITY``、無ければ git に入れない ``packaging/signing.local.toml`` の ``identity``）。
名前が無ければ署名せず（ad-hoc）、「版を入れ替えるたびにキーチェーンの確認が出ます」と知らせる。署名は強化ランタイムなし（``--options runtime`` を付けない。
公証をしないので要らない）。署名した ``.app`` の designated requirement（``codesign -d -r-``）は、作り直しても同じになる（README で確かめる）。
"""

from __future__ import annotations

import importlib.metadata
import importlib.util
import os
import shutil
import stat
import subprocess
import sys
import tomllib
import zipfile
from collections.abc import Callable
from pathlib import Path

try:
    import release_common as rc
except ImportError:  # pragma: no cover
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import release_common as rc

import check_dist
import third_party_licenses


class BuildError(RuntimeError):
    """作れない。文は日本語で、直し方まで書く。"""


def pyinstaller_available() -> bool:
    return importlib.util.find_spec("PyInstaller") is not None


def require_pyinstaller() -> None:
    if not pyinstaller_available():
        raise BuildError(
            "PyInstaller が入っていません。次で入れてから、もう一度流してください：\n"
            f"  {sys.executable} -m pip install -r packaging/requirements-build.txt -c packaging/constraints.txt")


def _installed_version(name: str) -> str | None:
    try:
        return importlib.metadata.version(name)
    except importlib.metadata.PackageNotFoundError:
        return None


def pinned_version_problems(path: Path | None = None, *, version_of: Callable[[str], str | None] = _installed_version,
                            sys_platform: str | None = None) -> list[str]:
    """固定の一覧（packaging/constraints.txt）のうち、この OS に当たる行について、入っている版との食い違いを文にして返す（無ければ空）。

    ``version_of`` は名前から入っている版（無ければ None）を返す関数、``sys_platform`` は OS（どちらも試験で差し替える）。"""
    problems = []
    for pin in rc.read_constraints(rc.CONSTRAINTS_PATH if path is None else path):
        if not pin.applies(sys_platform):
            continue
        found = version_of(pin.name)
        if found is None:
            problems.append(f"{pin.name}：入っていません（固定した版 {pin.version}）")
        elif found != pin.version:
            problems.append(f"{pin.name}：入っている版 {found}・固定した版 {pin.version}")
    return problems


def check_pinned_versions(path: Path | None = None, *, version_of: Callable[[str], str | None] = _installed_version,
                          sys_platform: str | None = None) -> None:
    """依存の版が固定の一覧と同じかを確かめる（決定者 2026-12-09。作るたびに中身が変わらないように）。違えば、入れ直し方を添えて ``BuildError``。"""
    try:
        problems = pinned_version_problems(path, version_of=version_of, sys_platform=sys_platform)
    except (OSError, ValueError) as exc:
        raise BuildError(f"依存の版の固定の一覧（packaging/constraints.txt）を読めません：{exc}") from None
    if problems:
        raise BuildError(
            "入っている依存の版が、固定の一覧（packaging/constraints.txt）と違います：\n"
            + "\n".join(f"  - {p}" for p in problems)
            + "\n次で入れ直してから、もう一度流してください（リポジトリの直下で）：\n"
            f"  {sys.executable} -m pip install -e . -c packaging/constraints.txt\n"
            f"  {sys.executable} -m pip install -r packaging/requirements-build.txt -c packaging/constraints.txt\n"
            "版を上げたいときは、一覧を直してから入れ直す（一覧の先頭の説明）")


def check_app_icons(icon_dir: Path | None = None) -> None:
    """配る物のアイコン（ピクセル風の Business 版。REQ-76）が、あり、SHA-256 が期待の値（release_common.ICON_SHA256）と同じかを確かめる。
    動いている間に使うアイコン（REQ-95。release_common.RUNNING_ICON_SHA256）も同じに確かめる。
    無いとき・違うときは、直し方を添えて ``BuildError``（PyInstaller の前に置く。DesignSheet の Business 版のバイトをそのまま使う）。"""
    folder = rc.ICON_DIR if icon_dir is None else icon_dir
    for name, expected in rc.ICON_SHA256.items():
        path = folder / name
        if not path.is_file():
            raise BuildError(f"アイコンのファイルがありません：{path}（DesignSheet の CommandPilot/App_Icons/ の {name} を src/commandpilot/gui/icons/ へ写してください）")
        if rc.sha256_hex(path.read_bytes()) != expected:
            raise BuildError(f"アイコンのファイルが、ピクセル風（DesignSheet の Business 版）と違います：{path}"
                             "（配る物のアイコンはいつもピクセル風です。DesignSheet の同じ名前のファイルをそのまま写してください）")
    # REQ-95：動いている間に使うアイコン（Mac 用のキャラクター版を含む）も、期待のバイトと照らす
    for name, expected in rc.RUNNING_ICON_SHA256.items():
        path = folder / name
        if not path.is_file():
            raise BuildError(f"動いている間に使うアイコンのファイルがありません：{path}"
                             "（Mac 用のキャラクター版は python packaging/mac_running_icon.py で作れます）")
        if rc.sha256_hex(path.read_bytes()) != expected:
            raise BuildError(f"動いている間に使うアイコンのファイルが、期待のバイトと違います：{path}"
                             "（icons/README.md と release_common.py の RUNNING_ICON_SHA256 を、変えた意図があるなら一緒に直してください）")


def _run(argv: list[str], *, capture: bool = False, cwd: Path | None = None, env: dict[str, str] | None = None) -> str:
    """コマンドを動かす。``capture`` が真なら、標準出力と標準エラーをまとめて返す（偽なら空の文字）。"""
    try:
        done = subprocess.run(argv, check=True, cwd=cwd, env=env, stdout=subprocess.PIPE if capture else None,
                              stderr=subprocess.STDOUT if capture else None, text=True)
        return done.stdout or ""
    except FileNotFoundError:
        raise BuildError(f"コマンドが見つかりません：{argv[0]}") from None
    except subprocess.CalledProcessError as exc:
        detail = f"\n{exc.stdout}" if exc.stdout else ""
        raise BuildError(f"コマンドが失敗しました（終了コード {exc.returncode}）：{' '.join(argv)}{detail}") from None


def run_pyinstaller() -> None:
    argv = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--distpath", str(rc.DIST_DIR),
            "--workpath", str(rc.WORK_DIR), str(rc.SPEC_PATH)]
    # PyInstaller の控え（キャッシュ）は、利用者のホームではなく作業の場所の中に置く（ホームに書けない環境でも作れる。消しても作り直すだけ）
    env = {**os.environ, "PYINSTALLER_CONFIG_DIR": str(rc.WORK_DIR / "config")}
    _run(argv, cwd=rc.REPO_ROOT, env=env)


SIGN_ENV = "COMMANDPILOT_CODESIGN_IDENTITY"  # 署名の証明書の名前を渡す環境変数（REQ-69）
SIGN_SETTINGS_PATH = rc.PACKAGING_DIR / "signing.local.toml"  # 環境変数が無いときに読む設定（git に入れない。.gitignore 済み）
UNSIGNED_NOTICE = ("署名していないので、版を入れ替えるたびにキーチェーンの確認が出ます"
                   "（packaging/README.md の「自分で作った証明書で署名する」）")


def signing_identity(environ: dict[str, str] | None = None, settings_path: Path | None = None) -> str | None:
    """署名に使う証明書の名前。環境変数 ``COMMANDPILOT_CODESIGN_IDENTITY`` を先に見て、無ければ ``packaging/signing.local.toml`` の
    ``identity = "..."`` を見る。どちらも無い・空なら ``None``（署名しない）。設定ファイルの形が違えば ``BuildError``。"""
    value = (os.environ if environ is None else environ).get(SIGN_ENV, "").strip()
    if value:
        return value
    path = SIGN_SETTINGS_PATH if settings_path is None else settings_path
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        raise BuildError(f"署名の設定ファイルを読めません：{path}（{type(exc).__name__}）。"
                         '`identity = "証明書の名前"` の1行だけにしてください') from None
    identity = data.get("identity", "")
    if not isinstance(identity, str):
        raise BuildError(f'署名の設定ファイルの identity は文字にしてください：{path}（identity = "証明書の名前"）')
    return identity.strip() or None


def sign_app(app: Path, identity: str) -> str:
    """``.app`` を、キーチェーンの証明書で署名して確かめる。強化ランタイムは付けない（公証をしないため。権限ファイルも要らない）。
    署名した ``.app`` の designated requirement（``codesign -d -r-`` の出力）を返す。失敗したら、直し方を添えて ``BuildError``。"""
    try:
        _run(["codesign", "--force", "--deep", "--sign", identity, str(app)], capture=True)
        _run(["codesign", "--verify", "--deep", "--strict", str(app)], capture=True)
        requirement = _run(["codesign", "-d", "-r-", str(app)], capture=True)
    except BuildError as exc:
        raise BuildError(
            f"{exc}\n署名できませんでした。キーチェーンに「{identity}」という名前の「コード署名」の証明書があるかを確かめてください"
            "（`security find-identity -p codesigning` で名前が出ます。作り方は packaging/README.md）") from None
    lines = [line for line in requirement.splitlines() if line.startswith("designated")]
    return "\n".join(lines) if lines else requirement.strip()


def _extra_files(directory: Path) -> list[Path]:
    """配る物に、アプリと並べて入れる3つの文書（LICENSE・NOTICE・THIRD_PARTY_LICENSES.txt）。"""
    files = [rc.REPO_ROOT / "LICENSE", rc.REPO_ROOT / "NOTICE", rc.LICENSES_TEXT_PATH]
    missing = [str(path) for path in files if not path.is_file()]
    if missing:
        raise BuildError(f"配布物に入れるライセンスの文書がありません：{', '.join(missing)}")
    return files


def dmg_staging_dir() -> Path:
    """dmg にする物を集める作業の場所（作るたびに作り直す）。"""
    return rc.WORK_DIR / "dmg"


def make_dmg(version: str) -> Path:
    """``dist/CommandPilot.app`` と3つの文書を ``CommandPilot-<版>-macos-arm64.dmg`` にする。

    作業の場所 ``build/pyinstaller/dmg/`` を作り直し、``.app`` を ``ditto`` で写し（リンク・実行の権限・拡張属性を保つ。署名済みならそのまま署名つき）、
    3つの文書を置き、``hdiutil create -srcfolder … -format UDZO`` で固める（shell は使わない）。Applications へのリンクは入れない。"""
    app = rc.DIST_DIR / f"{rc.APP_NAME}.app"
    if not app.is_dir():
        raise BuildError(f".app ができていません：{app}")
    documents = _extra_files(rc.DIST_DIR)
    staging = dmg_staging_dir()
    shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir(parents=True)
    _run(["ditto", str(app), str(staging / app.name)])
    for path in documents:
        shutil.copy2(path, staging / path.name)
    out = rc.DIST_DIR / rc.asset_name(version, "mac")
    out.unlink(missing_ok=True)
    _run(["hdiutil", "create", "-volname", f"{rc.APP_NAME} {version}", "-srcfolder", str(staging), "-ov", "-format", "UDZO", str(out)])
    return out


def write_release_files(out: Path, platform: str) -> list[Path]:
    """作った版つきの配る物から、版なしの写しと ``SHA256SUMS.txt``（作った版つきの1つだけ）を ``dist/`` に作る。作ったファイルを返す。"""
    latest = rc.DIST_DIR / rc.latest_asset_name(platform)
    latest.unlink(missing_ok=True)
    shutil.copy2(out, latest)
    sums = rc.DIST_DIR / rc.SUMS_NAME
    sums.write_bytes(rc.sums_bytes({out.name: rc.sha256_file(out)}))
    return [latest, sums]


def zip_windows(version: str) -> Path:
    """``dist/CommandPilot/`` と3つの文書を ``CommandPilot-<版>-windows-x64.zip`` にする（文書はフォルダの直下にも置く）。"""
    folder = rc.DIST_DIR / rc.APP_NAME
    if not folder.is_dir():
        raise BuildError(f"CommandPilot フォルダができていません：{folder}")
    for path in _extra_files(rc.DIST_DIR):
        shutil.copy2(path, folder / path.name)
    out = rc.DIST_DIR / rc.asset_name(version, "windows")
    out.unlink(missing_ok=True)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(folder.rglob("*")):
            arcname = f"{rc.APP_NAME}/{path.relative_to(folder).as_posix()}"
            if path.is_dir():
                archive.write(path, arcname + "/")
            else:
                info = zipfile.ZipInfo.from_file(path, arcname)
                info.compress_type = zipfile.ZIP_DEFLATED
                info.external_attr = (stat.S_IMODE(path.stat().st_mode) | stat.S_IFREG) << 16
                with path.open("rb") as handle:
                    archive.writestr(info, handle.read())
    return out


def build(sys_platform: str | None = None, *, identity: str | None = None, machine: str | None = None) -> Path:
    """配布物を作って、版つきの配る物（Mac は dmg、Windows は ZIP）のパスを返す。どこかで止まれば ``BuildError``（途中の物は消さずに残す）。

    ``identity`` は署名の証明書の名前（Mac だけ。無ければ署名せず、知らせを出す）。既定は名前なし（利用者の証明書で勝手に署名しない。
    名前を求めるのは ``main`` だけ）。Windows では何もしない。``machine`` は機械の種類（省くと今の機械。試験で差し替える）。
    機械の種類が名前と合わなければ（Mac が arm64 でない・Windows が 64 ビット x86 でない）、何も作らず ``RuntimeError``。"""
    platform = rc.platform_of(sys_platform or sys.platform)
    rc.check_machine(platform, machine)
    version = rc.read_version()
    require_pyinstaller()
    check_pinned_versions()
    print("依存の版が、固定の一覧（packaging/constraints.txt）と同じです")
    try:
        third_party_licenses.write(rc.LICENSES_TEXT_PATH)
    except third_party_licenses.LicenseError as exc:
        raise BuildError(f"ライセンスの一覧を作れません：{exc}") from None
    print(f"ライセンスの一覧を作りました：{rc.LICENSES_TEXT_PATH}")
    check_app_icons()
    run_pyinstaller()
    if platform == "mac":
        if identity:
            requirement = sign_app(rc.DIST_DIR / f"{rc.APP_NAME}.app", identity)
            print(f"署名しました（{identity}）。署名の確かめ（codesign --verify --deep --strict）に通りました")
            print(f"designated requirement（作り直しても同じ、が目印）：{requirement}")
        else:
            print(UNSIGNED_NOTICE)
    out = make_dmg(version) if platform == "mac" else zip_windows(version)
    print(f"{'dmg' if platform == 'mac' else 'ZIP'} を作りました：{out}")
    problems = check_dist.check_dmg(out, version) if platform == "mac" else check_dist.check_zip(out, platform, version)
    if problems:
        raise BuildError("配布物の中身の確かめに通りません：\n" + "\n".join(f"  - {p}" for p in problems))
    print("配布物の中身の確かめに通りました")
    for path in write_release_files(out, platform):
        print(f"作りました：{path}")
    return out


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if args:
        print("使い方：python packaging/build.py（引数なし。リポジトリの直下から）", file=sys.stderr)
        return 2
    os.chdir(rc.REPO_ROOT)
    try:
        build(identity=signing_identity())
    except (BuildError, RuntimeError) as exc:
        print(f"作れませんでした：{exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
