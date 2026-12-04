"""ごみ箱へ移す口（tasks/trash.py。REQ-61）。OS の口は偽物に差し替える（本物のごみ箱は使わない）。

Windows は3つの確かめ（固定のディスク・SHQueryRecycleBinW が成功・FOF_WANTNUKEWARNING を付ける）を重ね、どれかが合わなければ移さない
（DriftPilot REQ-387 と同じ）。どの場合も、完全に消すほうへは切り替えない。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from commandpilot.tasks import trash
from commandpilot.tasks.trash import FAILED, TRASHED, UNAVAILABLE, TrashSystem, trash_file
from tests.pilot_call.records_helpers import FakeMac, FakeWindows


def windows(shell: FakeWindows) -> TrashSystem:
    return TrashSystem("win32", windows=shell, windows_root=lambda path: "C:\\")


@pytest.fixture
def target(tmp_path: Path) -> Path:
    path = tmp_path / "a.jsonl"
    path.write_text("x\n", encoding="utf-8")
    return path


def test_windows_with_all_three_checks_moves_with_the_nuke_warning_flag(target: Path):
    shell = FakeWindows()
    assert trash_file(target, windows(shell)) == TRASHED
    assert [name for name, _ in shell.calls] == ["drive_type", "query", "operation"]
    flags = shell.calls[-1][1]
    assert flags & trash.FOF_WANTNUKEWARNING and flags & trash.FOF_ALLOWUNDO
    assert flags & trash.FOF_NOCONFIRMATION and flags & trash.FOF_SILENT and flags & trash.FOF_NOERRORUI
    assert not target.exists()


@pytest.mark.parametrize("drive", [0, 1, 2, 4, 5, 6])
def test_windows_not_a_fixed_disk_is_unavailable_and_nothing_is_moved(target: Path, drive: int):
    shell = FakeWindows(drive=drive)
    assert trash_file(target, windows(shell)) == UNAVAILABLE
    assert [name for name, _ in shell.calls] == ["drive_type"]  # 移す口は呼ばれない
    assert target.exists()


def test_windows_a_failing_recycle_bin_query_is_unavailable_and_nothing_is_moved(target: Path):
    shell = FakeWindows(query=False)
    assert trash_file(target, windows(shell)) == UNAVAILABLE
    assert [name for name, _ in shell.calls] == ["drive_type", "query"]
    assert target.exists()


def test_windows_an_aborted_operation_is_unavailable(target: Path):
    """完全に消えるとき、FOF_WANTNUKEWARNING のおかげで取りやめになる。完全には消さない。"""
    shell = FakeWindows(aborted=True)
    assert trash_file(target, windows(shell)) == UNAVAILABLE
    assert target.exists()


def test_windows_an_error_code_is_failed(target: Path):
    shell = FakeWindows(code=0x7C)
    assert trash_file(target, windows(shell)) == FAILED
    assert target.exists()


def test_windows_without_a_drive_is_unavailable(target: Path):
    shell = FakeWindows()
    assert trash_file(target, TrashSystem("win32", windows=shell, windows_root=lambda path: None)) == UNAVAILABLE
    assert shell.calls == []


def test_windows_network_share_root_is_not_fixed(target: Path):
    shell = FakeWindows(drive=4)  # DRIVE_REMOTE
    system = TrashSystem("win32", windows=shell, windows_root=lambda path: "\\\\server\\share\\")
    assert trash_file(target, system) == UNAVAILABLE
    assert shell.calls == [("drive_type", "\\\\server\\share\\")]


def test_windows_os_error_from_the_shell_is_failed_not_a_permanent_delete(target: Path):
    class Raising(FakeWindows):
        def file_operation(self, path: str, flags: int) -> tuple[int, bool]:
            raise PermissionError(13, "denied")

    assert trash_file(target, windows(Raising())) == FAILED
    assert target.exists()


def test_mac_moves_to_the_trash(target: Path):
    mac = FakeMac()
    assert trash_file(target, TrashSystem("darwin", mac=mac)) == TRASHED
    assert mac.calls == [str(target)]


def test_mac_a_place_without_a_trash_is_unavailable(target: Path):
    assert trash_file(target, TrashSystem("darwin", mac=FakeMac(ok=False, error_code=trash.NS_FEATURE_UNSUPPORTED_ERROR))) == UNAVAILABLE
    assert target.exists()


def test_mac_without_foundation_is_unavailable(target: Path):
    assert trash_file(target, TrashSystem("darwin", mac=FakeMac(missing=True))) == UNAVAILABLE


def test_mac_a_permission_error_is_failed(target: Path):
    assert trash_file(target, TrashSystem("darwin", mac=FakeMac(ok=False, error_code=513))) == FAILED
    assert trash_file(target, TrashSystem("darwin", mac=FakeMac(ok=False, error_code=None))) == FAILED
    assert target.exists()


def test_other_platforms_are_unavailable_and_never_delete(target: Path):
    assert trash_file(target, TrashSystem("linux")) == UNAVAILABLE
    assert target.exists()


def test_the_trash_module_never_deletes_for_good():
    """完全に消す口（unlink・remove・rmtree）を呼ばない。"""
    import ast
    import inspect

    tree = ast.parse(inspect.getsource(trash))
    called = {node.func.attr for node in ast.walk(tree) if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)}
    called |= {node.func.id for node in ast.walk(tree) if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)}
    assert not called & {"unlink", "remove", "rmtree", "rmdir", "removedirs"}


def test_the_recycle_bin_query_struct_is_24_bytes_on_64_bit_and_20_on_32_bit():
    """SHQUERYRBINFO：1 バイトに詰めるのは 32 ビットのときだけ（shellapi.h。DriftPilot d015583 も 64 ビットは 24 バイト）。
    詰めると 64 ビットで 20 バイトになり、Windows が大きさを確かめれば失敗、確かめなければ入れ物の外を壊す。"""
    import ctypes

    assert ctypes.sizeof(trash.query_info_type(8)) == 24
    assert ctypes.sizeof(trash.query_info_type(4)) == 20
    assert trash.query_info_type(8)._pack_ == 8 and trash.query_info_type(4)._pack_ == 1
    native = ctypes.sizeof(ctypes.c_void_p)
    assert ctypes.sizeof(trash.query_info_type()) == (24 if native == 8 else 20)  # 引数なしは、今のプロセスの大きさに従う


def test_the_recycle_bin_query_struct_cbsize_gets_its_own_size():
    import ctypes

    for pointer_size, expected in ((8, 24), (4, 20)):
        info = trash.query_info_type(pointer_size)()
        info.cbSize = ctypes.sizeof(type(info))
        assert info.cbSize == expected
        assert type(info).i64Size.offset == (8 if pointer_size == 8 else 4)  # 64 ビットは自然な並び（8 バイトの境界）


def test_both_structs_are_packed_by_the_same_rule():
    import ctypes

    for pointer_size in (4, 8):
        assert trash.file_op_type(pointer_size)._pack_ == trash.query_info_type(pointer_size)._pack_
    assert ctypes.sizeof(trash.file_op_type(8)) == 56  # 64 ビット：自然な並び


def test_no_new_dependency_for_the_trash():
    """Windows は ctypes、Mac は Foundation（pyproject.toml にある pyobjc-framework-Cocoa）。足したライブラリは無い。"""
    import ast
    import inspect

    modules = set()
    for node in ast.walk(ast.parse(inspect.getsource(trash))):
        if isinstance(node, ast.Import):
            modules |= {alias.name.split(".")[0] for alias in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module:
            modules.add(node.module.split(".")[0])
    assert modules <= {"__future__", "os", "sys", "collections", "dataclasses", "pathlib", "typing", "ctypes", "Foundation"}
