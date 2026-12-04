"""新しい版が今の版の中身をその場で入れ替える（REQ-90 §4 / ADR-0043 決定3）と、起動時の掃除・新しい版の起動。

DriftPilot の tests/test_req253_self_update.py（third_party_src/driftpilot-29bd154/tests/ に材料として置いた）の、apply・掃除・start_applier の部分を
CommandPilot の値で書き直したもの。本物の CommandPilot・hdiutil・ditto は動かさない（起動・待つ・移す・写す・消すは偽物。Ops）。
入れ替えは一時フォルダーの偽の配る物で試す。版・名前・中身はすべて架空。

1. Windows の入れ替え（settings\\・data\\・置いた物は残る。新しい中身は写す）
2. Mac の入れ替え（ditto は偽物。.app を丸ごと・控えは .CommandPilot-<古い版>-backup.app）
3. plan.json（版・場所が合わなければ断る。古い版への更新を含む）
4. 掃除
5. 新しい版の起動（start_applier）
6. 起動したときの印（started-ok・記録のファイルの引数）
"""

import json
import os
import subprocess
import time
from pathlib import Path

import pytest

from commandpilot import __version__
from commandpilot.update import apply, prepare
from commandpilot.update import download as download_mod
from commandpilot.update.check import UpdateStatus, parse_version
from tests.test_update_req90 import NEW, OLD, mac_place, windows_release

# --- 7. Windows の入れ替え ---


OLD_TREE = {
    "CommandPilot.exe": b"old-exe",
    "commandpilot-cli.exe": b"old-cli",
    "_internal/base.dll": b"old-dll",
    "_internal/old-only.dll": b"old-only",
    "README.txt": b"old-readme",
    "settings/config.toml": b"[gui]\nuser = true\n",
    "settings/webview/state.bin": b"user-webview",
    "data/known_hosts.json": b"user-data",
    "my-notes.txt": b"mine",
    "_update/last-failed.log": b"old log",
}
NEW_TREE = {
    "CommandPilot.exe": b"new-exe",
    "commandpilot-cli.exe": b"new-cli",
    "_internal/base.dll": b"new-dll",
    "_internal/new-only.dll": b"new-only",
    "README.txt": b"new-readme",
    "LICENSE.txt": b"new-license",
}


def write_tree(root: Path, files: dict[str, bytes]) -> None:
    for name, data in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)


def read_tree(root: Path, skip: tuple[str, ...] = ()) -> dict[str, bytes]:
    found = {}
    for path in sorted(root.rglob("*")):
        rel = path.relative_to(root).as_posix()
        if path.is_file() and not any(rel == s or rel.startswith(s + "/") for s in skip):
            found[rel] = path.read_bytes()
    return found


def write_plan(folder: Path, /, **plan) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "plan.json"
    path.write_text(json.dumps(plan, ensure_ascii=False), encoding="utf-8")
    return path


def windows_place(tmp_path):
    target = tmp_path / "CommandPilot"
    write_tree(target, OLD_TREE)
    staging = target / "_update" / NEW
    write_tree(staging / "new" / "CommandPilot", NEW_TREE)
    plan = write_plan(
        staging,
        from_version=OLD,
        to_version=NEW,
        kind="windows_zip",
        target=str(target),
        staging=str(staging),
        pid=4242,
        key="main",
    )
    return target, staging, plan


class FakeClock:
    def __init__(self) -> None:
        self.t = 0.0
        self.sleeps: list[float] = []

    def now(self) -> float:
        return self.t

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.t += seconds


class FakeProcess:
    def __init__(self, code=None) -> None:
        self.code = code

    def poll(self):
        return self.code


class Launcher:
    """偽の起動。--update-started のとき、how が ok なら started-ok を書き、exit なら先に終わった物を返す。"""

    def __init__(self, how: str = "ok") -> None:
        self.how = how
        self.calls: list[tuple[list[str], str]] = []

    def __call__(self, argv, cwd):
        self.calls.append((list(argv), cwd))
        if argv[1] == "--update-started":
            if self.how == "ok":
                Path(argv[2]).write_bytes(b"")
                return FakeProcess()
            if self.how == "exit":
                return FakeProcess(3)
            if self.how == "raise":
                raise OSError("起動できない(架空)")
        return FakeProcess()


def make_ops(*, how="ok", alive=lambda pid: False, copy_in=None, clock=None):
    clock = clock or FakeClock()
    launcher = Launcher(how)
    ops = apply.Ops(
        is_alive=alive,
        launch=launcher,
        copy_in=copy_in,
        sleep=clock.sleep,
        clock=clock.now,
        now=lambda: "2026-11-11T10:00:00+09:00",
    )
    return ops, launcher, clock


def test_windows_apply_copies_the_new_contents_and_keeps_settings(tmp_path):
    target, staging, plan = windows_place(tmp_path)
    sources = []

    def copy_in(source, dest):
        sources.append(source)
        apply._copy_tree_or_file(source, dest)

    ops, launcher, _clock = make_ops(copy_in=copy_in)
    assert apply.main(plan, ops=ops, version=NEW) == 0
    tree = read_tree(target, skip=("_update",))
    assert tree == {
        "CommandPilot.exe": b"new-exe",
        "commandpilot-cli.exe": b"new-cli",
        "_internal/base.dll": b"new-dll",
        "_internal/new-only.dll": b"new-only",
        "README.txt": b"new-readme",
        "LICENSE.txt": b"new-license",
        # settings\ と利用者のファイルはそのまま(中身も)
        "settings/config.toml": b"[gui]\nuser = true\n",
        "settings/webview/state.bin": b"user-webview",
        "data/known_hosts.json": b"user-data",
        "my-notes.txt": b"mine",
    }
    assert (target / "_update" / "last-failed.log").read_bytes() == b"old log"  # _update\ の中の物にも触らない
    # 写したので、準備のフォルダーの新しい中身は元のまま残る。写す元は確かめを通った new\CommandPilot\ の直下だけ
    assert read_tree(staging / "new" / "CommandPilot") == NEW_TREE
    assert sources and all(source.parent == staging / "new" / "CommandPilot" for source in sources)
    assert sorted(source.name for source in sources) == sorted({name.split("/")[0] for name in NEW_TREE})
    # started-ok が書かれたので控えは消えた
    assert not (target / "_update" / f"backup-{OLD}").exists()
    assert (staging / "applier-ready").exists()
    [(argv, cwd)] = launcher.calls
    assert argv == [str(target / "CommandPilot.exe"), "--update-started", str(staging / "started-ok")]
    assert cwd == str(target)
    log = (staging / "update.log").read_text(encoding="utf-8")
    assert "backup\tCommandPilot.exe" in log and "copy\t_internal" in log and "done" in log


def test_windows_apply_with_the_default_copy(tmp_path):
    target, staging, plan = windows_place(tmp_path)
    ops, _launcher, _clock = make_ops()
    assert apply.main(plan, ops=ops, version=NEW) == 0
    assert (target / "_internal" / "new-only.dll").read_bytes() == b"new-only"
    assert not (target / "_internal" / "old-only.dll").exists()
    assert (target / "my-notes.txt").read_bytes() == b"mine"


def test_windows_apply_rolls_back_a_failed_copy(tmp_path):
    target, staging, plan = windows_place(tmp_path)
    before = read_tree(target)
    attempts = []

    def copy_in(source, dest):
        if source.name == "_internal":
            attempts.append(dest)
            dest.mkdir()
            (dest / "half.dll").write_bytes(b"half")  # 写しかけ
            raise PermissionError("使用中(架空)")
        apply._copy_tree_or_file(source, dest)

    ops, launcher, clock = make_ops(copy_in=copy_in)
    assert apply.main(plan, ops=ops, version=NEW) == 1
    assert len(attempts) == 10 and clock.sleeps == [0.5] * 9
    last = target / "_update" / "last-failed.log"
    after = read_tree(target, skip=("_update",))
    assert after == {k: v for k, v in before.items() if not k.startswith("_update/")}
    assert not (target / "_update" / f"backup-{OLD}").exists()
    assert "PermissionError" in last.read_text(encoding="utf-8")
    [(argv, cwd)] = launcher.calls
    assert argv == [str(target / "CommandPilot.exe"), "--update-failed", str(last)]


def test_windows_apply_retries_a_temporary_failure(tmp_path):
    target, staging, plan = windows_place(tmp_path)
    failures = {"n": 0}
    real_move = apply._move

    def move(source, dest):
        if source.name == "CommandPilot.exe" and failures["n"] < 3:
            failures["n"] += 1
            raise PermissionError("ウイルス対策ソフト(架空)")
        real_move(source, dest)

    ops, _launcher, clock = make_ops()
    ops.move = move
    assert apply.main(plan, ops=ops, version=NEW) == 0
    assert clock.sleeps[:3] == [0.5, 0.5, 0.5]
    assert (target / "CommandPilot.exe").read_bytes() == b"new-exe"


def test_windows_apply_rolls_back_when_the_new_version_exits_early(tmp_path):
    target, staging, plan = windows_place(tmp_path)
    before = read_tree(target, skip=("_update",))
    ops, launcher, _clock = make_ops(how="exit")
    assert apply.main(plan, ops=ops, version=NEW) == 1
    assert read_tree(target, skip=("_update",)) == before
    last = target / "_update" / "last-failed.log"
    assert [argv for argv, _cwd in launcher.calls] == [
        [str(target / "CommandPilot.exe"), "--update-started", str(staging / "started-ok")],
        [str(target / "CommandPilot.exe"), "--update-failed", str(last)],
    ]
    assert "new-exited" in last.read_text(encoding="utf-8")


def test_windows_apply_rolls_back_when_the_new_version_cannot_start(tmp_path):
    target, staging, plan = windows_place(tmp_path)
    before = read_tree(target, skip=("_update",))
    ops, launcher, _clock = make_ops(how="raise")
    assert apply.main(plan, ops=ops, version=NEW) == 1
    assert read_tree(target, skip=("_update",)) == before
    assert launcher.calls[-1][0][1] == "--update-failed"


def test_windows_apply_keeps_the_backup_after_120_seconds(tmp_path):
    target, staging, plan = windows_place(tmp_path)
    ops, launcher, clock = make_ops(how="hang")
    assert apply.main(plan, ops=ops, version=NEW) == 0
    assert clock.t >= 120
    assert (target / "CommandPilot.exe").read_bytes() == b"new-exe"
    assert (target / "_update" / f"backup-{OLD}" / "CommandPilot.exe").read_bytes() == b"old-exe"
    assert len(launcher.calls) == 1


def test_apply_waits_for_the_old_version_to_exit(tmp_path):
    target, staging, plan = windows_place(tmp_path)
    calls = []

    def alive(pid):
        calls.append(pid)
        return len(calls) < 4

    ops, _launcher, clock = make_ops(alive=alive)
    assert apply.main(plan, ops=ops, version=NEW) == 0
    assert calls == [4242] * 4


def test_apply_gives_up_when_the_old_version_keeps_running(tmp_path):
    target, staging, plan = windows_place(tmp_path)
    before = read_tree(target)
    ops, launcher, clock = make_ops(alive=lambda pid: True)
    assert apply.main(plan, ops=ops, version=NEW) == 1
    assert 60 <= clock.t < 61
    assert launcher.calls == []  # 古い版はまだ動いているので起動し直さない
    after = read_tree(target)
    assert {k: v for k, v in after.items() if not k.startswith("_update/")} == {
        k: v for k, v in before.items() if not k.startswith("_update/")
    }
    assert "old-still-running" in (target / "_update" / "last-failed.log").read_text(encoding="utf-8")


# --- 8. Mac の入れ替え ---


def mac_apply_place(tmp_path):
    target, home = mac_place(tmp_path)
    staging = home / "Library" / "Caches" / "CommandPilot" / "update" / NEW
    binary = staging / "new" / "CommandPilot.app" / "Contents" / "MacOS" / "CommandPilot"
    binary.parent.mkdir(parents=True)
    binary.write_bytes(b"new-mac")
    plan = write_plan(
        staging,
        from_version=OLD,
        to_version=NEW,
        kind="mac_app",
        target=str(target),
        staging=str(staging),
        pid=4242,
        key="backup",
    )
    return target, home, staging, plan


def fake_ditto(calls):
    import shutil

    def copy_in(source, dest):
        calls.append((source, dest))
        if dest.exists():
            raise FileExistsError(dest)
        shutil.copytree(source, dest, symlinks=True)

    return copy_in


def test_mac_apply_replaces_the_app(tmp_path):
    target, home, staging, plan = mac_apply_place(tmp_path)
    calls = []
    ops, launcher, _clock = make_ops(copy_in=fake_ditto(calls))
    assert apply.main(plan, ops=ops, version=NEW, home=home) == 0
    assert (target / "Contents" / "MacOS" / "CommandPilot").read_bytes() == b"new-mac"
    assert calls == [(staging / "new" / "CommandPilot.app", target)]
    assert not (target.parent / f".CommandPilot-{OLD}-backup.app").exists()
    [(argv, cwd)] = launcher.calls
    assert argv == [str(target / "Contents" / "MacOS" / "CommandPilot"), "--update-started", str(staging / "started-ok")]


def test_mac_apply_rolls_back_a_failed_copy(tmp_path):
    target, home, staging, plan = mac_apply_place(tmp_path)

    def copy_in(source, dest):
        dest.mkdir()
        raise OSError("ditto が 1 で終わりました")

    ops, launcher, clock = make_ops(copy_in=copy_in)
    assert apply.main(plan, ops=ops, version=NEW, home=home) == 1
    assert (target / "Contents" / "MacOS" / "CommandPilot").read_bytes() == b"old-mac"
    assert not (target.parent / f".CommandPilot-{OLD}-backup.app").exists()
    last = home / "Library" / "Caches" / "CommandPilot" / "update" / "last-failed.log"
    assert last.exists()
    assert launcher.calls[-1][0] == [str(target / "Contents" / "MacOS" / "CommandPilot"), "--update-failed", str(last)]


def test_mac_apply_keeps_the_backup_after_120_seconds_and_touches_it(tmp_path):
    target, home, staging, plan = mac_apply_place(tmp_path)
    backup = target.parent / f".CommandPilot-{OLD}-backup.app"
    os.utime(target, (1, 1))
    ops, _launcher, _clock = make_ops(how="hang", copy_in=fake_ditto([]))
    assert apply.main(plan, ops=ops, version=NEW, home=home) == 0
    assert (backup / "Contents" / "MacOS" / "CommandPilot").read_bytes() == b"old-mac"
    assert time.time() - backup.stat().st_mtime < 600  # 掃除の 10 分は控えに移した時から数える


def test_mac_default_copy_uses_ditto_with_a_list(tmp_path, monkeypatch):
    runs = []
    monkeypatch.setattr(apply.subprocess, "run", lambda argv, **kw: runs.append((argv, kw)) or subprocess.CompletedProcess(argv, 0))
    apply._ditto(tmp_path / "a.app", tmp_path / "b.app")
    assert runs == [(["/usr/bin/ditto", str(tmp_path / "a.app"), str(tmp_path / "b.app")], {"check": False, "capture_output": True})]
    assert apply._copier(apply.Ops(), "mac_app") is apply._ditto
    assert apply._copier(apply.Ops(), "windows_zip") is apply._copy_tree_or_file


# --- 9. 版(入れ替える側) と plan.json ---


def test_apply_refuses_a_plan_for_another_version(tmp_path):
    target, staging, plan = windows_place(tmp_path)
    ops, launcher, _clock = make_ops()
    before = read_tree(target)
    assert apply.main(plan, ops=ops, version="9.9.9") == 2  # 自分の版が to_version と違う
    assert apply.main(plan, ops=ops, version=OLD) == 2
    assert read_tree(target) == before and launcher.calls == []
    assert not (staging / "applier-ready").exists()


@pytest.mark.parametrize(
    "change",
    [
        {"to_version": "9.8.6"},  # 準備のフォルダーの名前と違う
        {"from_version": NEW},  # 新しくない
        {"from_version": "9.9.9"},
        {"kind": "source"},
        {"pid": 0},
        {"pid": True},
        {"pid": "4242"},
        {"key": None},
        {"staging": "relative/9.8.7"},
        {"target": "/elsewhere/CommandPilot"},
    ],
)
def test_apply_refuses_wrong_plans_without_writing(tmp_path, change):
    target, staging, plan = windows_place(tmp_path)
    data = json.loads(plan.read_text(encoding="utf-8"))
    data.update(change)
    plan.write_text(json.dumps(data), encoding="utf-8")
    ops, launcher, _clock = make_ops()
    before = read_tree(target)
    assert apply.main(plan, ops=ops, version=data["to_version"] if change.get("to_version") else NEW) == 2
    assert read_tree(target) == before and launcher.calls == []


def test_apply_refuses_a_plan_outside_its_staging_folder(tmp_path):
    target, staging, plan = windows_place(tmp_path)
    moved = tmp_path / "elsewhere" / "plan.json"
    moved.parent.mkdir()
    moved.write_bytes(plan.read_bytes())
    ops, launcher, _clock = make_ops()
    assert apply.main(moved, ops=ops, version=NEW) == 2
    for bad in (tmp_path / "missing" / "plan.json", staging / "other.json"):
        assert apply.main(bad, ops=ops, version=NEW) == 2
    plan.write_bytes(b"{not json")
    assert apply.main(plan, ops=ops, version=NEW) == 2
    plan.write_bytes(b" " * (64 * 1024 + 1))
    assert apply.main(plan, ops=ops, version=NEW) == 2
    assert launcher.calls == []


def test_apply_refuses_a_mac_plan_outside_the_cache_folder(tmp_path):
    target, home, staging, plan = mac_apply_place(tmp_path)
    ops, launcher, _clock = make_ops(copy_in=fake_ditto([]))
    assert apply.main(plan, ops=ops, version=NEW, home=tmp_path / "other-home") == 2
    assert launcher.calls == []


# --- 13. 掃除 ---


def aged(path: Path, seconds: float) -> Path:
    when = time.time() - seconds
    os.utime(path, (when, when))
    return path


def test_cleanup_removes_old_staging_and_backups_on_windows(tmp_path):
    target = tmp_path / "CommandPilot"
    root = target / "_update"
    old_stage = root / "0.1.5"
    new_stage = root / "0.2.0"
    old_backup = root / "backup-0.1.0"
    other = root / "notes"
    for folder in (old_stage, new_stage, old_backup, other):
        folder.mkdir(parents=True)
        (folder / "x").write_bytes(b"x")
    log = root / "last-failed.log"
    log.write_bytes(b"log")
    for path in (old_stage, old_backup, other, log):
        aged(path, 11 * 60)
    aged(new_stage, 5 * 60)
    removed = prepare.cleanup_stale(kind="windows_zip", target=target)
    assert sorted(p.name for p in removed) == ["0.1.5", "backup-0.1.0"]
    assert not old_stage.exists() and not old_backup.exists()
    assert new_stage.exists() and other.exists() and log.read_bytes() == b"log"


def test_cleanup_removes_old_staging_and_backups_on_mac(tmp_path):
    target, home = mac_place(tmp_path)
    root = home / "Library" / "Caches" / "CommandPilot" / "update"
    old_stage, new_stage = root / "0.1.5", root / "0.2.0"
    for folder in (old_stage, new_stage):
        folder.mkdir(parents=True)
    old_backup = target.parent / ".CommandPilot-0.1.0-backup.app"
    new_backup = target.parent / ".CommandPilot-0.1.1-backup.app"
    for folder in (old_backup, new_backup):
        (folder / "Contents").mkdir(parents=True)
    log = root / "last-failed.log"
    log.write_bytes(b"log")
    for path in (old_stage, old_backup, log):
        aged(path, 11 * 60)
    aged(target, 60 * 60)
    removed = prepare.cleanup_stale(kind="mac_app", target=target, home=home)
    assert sorted(p.name for p in removed) == [".CommandPilot-0.1.0-backup.app", "0.1.5"]
    assert new_stage.exists() and new_backup.exists() and log.exists() and target.exists()


def test_cleanup_does_nothing_for_source_installs(tmp_path):
    folder = tmp_path / "_update" / "0.1.5"
    folder.mkdir(parents=True)
    aged(folder, 3600)
    assert prepare.cleanup_stale() == []  # テストの中の入れ方は source
    assert prepare.cleanup_stale(kind="source", target=tmp_path) == []
    assert folder.exists()


def test_cleanup_ignores_failures(tmp_path, monkeypatch):
    target = tmp_path / "CommandPilot"
    folder = target / "_update" / "0.1.5"
    folder.mkdir(parents=True)
    aged(folder, 3600)
    monkeypatch.setattr(prepare.shutil, "rmtree", lambda path, ignore_errors=False: None)
    assert prepare.cleanup_stale(kind="windows_zip", target=target) == []


# --- 新しい版の起動(start_applier) ---


def prepared_in(tmp_path, kind="windows_zip"):
    staging = tmp_path / "CommandPilot" / "_update" / NEW
    staging.mkdir(parents=True)
    return prepare.PreparedUpdate(NEW, kind, tmp_path / "CommandPilot", staging, staging / "plan.json")


def test_start_applier_launches_detached_and_waits_for_ready(tmp_path):
    prepared = prepared_in(tmp_path)
    calls = []
    clock = FakeClock()

    def popen(argv, **kwargs):
        calls.append((argv, kwargs))
        return FakeProcess()

    def sleep(seconds):
        clock.sleep(seconds)
        if clock.t >= 1.0:
            (prepared.staging / "applier-ready").write_bytes(b"")

    assert prepare.start_applier(prepared, popen=popen, sleep=sleep, clock=clock.now) is True
    [(argv, kwargs)] = calls
    assert argv == [
        str(prepared.staging / "new" / "CommandPilot" / "CommandPilot.exe"),
        "--apply-update",
        str(prepared.plan_path),
    ]
    assert kwargs["creationflags"] == 0x00000008 | 0x00000200
    assert kwargs["cwd"] == str(prepared.staging) and "shell" not in kwargs
    mac = prepare.PreparedUpdate(NEW, "mac_app", tmp_path / "CommandPilot.app", prepared.staging, prepared.plan_path)
    calls.clear()
    assert prepare.start_applier(mac, popen=popen, sleep=sleep, clock=clock.now) is True
    assert calls[0][0][0] == str(prepared.staging / "new" / "CommandPilot.app" / "Contents" / "MacOS" / "CommandPilot")
    assert calls[0][1]["start_new_session"] is True


def test_start_applier_gives_up_after_30_seconds_or_early_exit(tmp_path):
    prepared = prepared_in(tmp_path)
    killed = []

    class Hanging(FakeProcess):
        def kill(self):
            killed.append(1)

    clock = FakeClock()
    assert prepare.start_applier(prepared, popen=lambda argv, **kw: Hanging(), sleep=clock.sleep, clock=clock.now) is False
    assert 30 <= clock.t < 30.5 and killed == [1]
    clock = FakeClock()
    assert prepare.start_applier(prepared, popen=lambda argv, **kw: FakeProcess(1), sleep=clock.sleep, clock=clock.now) is False

    def refuse(argv, **kw):
        raise OSError("起動できない(架空)")

    assert prepare.start_applier(prepared, popen=refuse, sleep=clock.sleep, clock=clock.now) is False



def test_write_started_ok_checks_the_place(tmp_path):
    target = tmp_path / "CommandPilot"
    staging = target / "_update" / NEW
    staging.mkdir(parents=True)
    assert apply.write_started_ok(staging / "started-ok", kind="windows_zip", target=target) is True
    assert (staging / "started-ok").exists()
    assert apply.write_started_ok(staging / "other", kind="windows_zip", target=target) is False
    elsewhere = tmp_path / "elsewhere" / NEW
    elsewhere.mkdir(parents=True)
    assert apply.write_started_ok(elsewhere / "started-ok", kind="windows_zip", target=target) is False
    assert not (elsewhere / "started-ok").exists()
    assert apply.write_started_ok(staging / "started-ok", kind="source", target=target) is False
    assert apply.write_started_ok(None) is False
    home = tmp_path / "home"
    mac_staging = home / "Library" / "Caches" / "CommandPilot" / "update" / NEW
    mac_staging.mkdir(parents=True)
    assert apply.write_started_ok(mac_staging / "started-ok", kind="mac_app", target=tmp_path / "A.app", home=home) is True


def test_read_failed_log_arg():
    assert apply.read_failed_log_arg("/x/_update/last-failed.log") == "/x/_update/last-failed.log"
    assert apply.read_failed_log_arg("/x/_update/update.log") is None
    assert apply.read_failed_log_arg("/x/last-failed.log\n") is None
    assert apply.read_failed_log_arg(None) is None


def test_windows_apply_never_touches_data_and_settings_even_if_the_new_contents_have_them(tmp_path):
    """展開で断るので普通は入らないが、入れ替える側も settings・data・_update の名前は触らない（ADR-0005 決定2）。"""
    target, staging, plan = windows_place(tmp_path)
    write_tree(staging / "new" / "CommandPilot", {"data/evil.json": b"x", "settings/evil.toml": b"y"})
    ops, _launcher, _clock = make_ops()
    assert apply.main(plan, ops=ops, version=NEW) == 0
    assert (target / "data" / "known_hosts.json").read_bytes() == b"user-data"
    assert not (target / "data" / "evil.json").exists() and not (target / "settings" / "evil.toml").exists()
    assert (target / "settings" / "config.toml").read_bytes() == b"[gui]\nuser = true\n"
