"""バグ調査の直し：公開用の書き出し（packaging/export_public.py）の確かめの穴。

- メールは、許す語で塗りつぶす前の行に当てる（許す名前入りのメールが見えなくならない）
- 私的な IPv6・リンクローカルの IPv4・前に文字が付いた私的な IPv4・ホームのパスを見つける
- third_party_src の除く物は、コミットの名前に依らない（* で書く）。今の木の書き出しの組は変わらない

偽のアドレス・パスは、このファイルの中に1つの文字として書かない（公開の確かめに、このファイル自身が引っかからないよう、実行時に組み立てる）。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.packaging_support import load
from tests.test_export_public import World

ex = load("export_public.py")


def join(sep: str, *parts: object) -> str:
    return sep.join(str(p) for p in parts)


def findings(tmp_path: Path, text: str) -> list[str]:
    world = World(tmp_path, {"src/pkg/data.txt": text})
    with pytest.raises(ex.ExportError) as caught:
        world.export()
    return str(caught.value).splitlines()


@pytest.mark.parametrize("text", [
    "contact acme-owner" + "@gmail.com",
    "Acme Owner <acme-owner" + "@outlook.jp>",
    "ACME-OWNER" + "@Example.Co.JP",
])
def test_an_email_containing_an_allowed_word_is_still_found(tmp_path: Path, text: str):
    assert any(ex.KIND_EMAIL in line for line in findings(tmp_path, text))


def test_an_allowed_word_alone_and_an_example_email_are_still_fine(tmp_path: Path):
    world = World(tmp_path, {"src/pkg/data.txt": "Copyright Acme Owner\nuser@example.com\n"})
    world.export()


@pytest.mark.parametrize("address", [
    join(":", "fe80", "", "1"),
    join(":", "fd12", "3456", "", "9"),
    join(":", "fc00", "", "5"),
    join(".", 169, 254, 1, 2),
    "ver" + join(".", 10, 0, 0, 5),
    "x" + join(".", 192, 168, 1, 1),
])
def test_more_private_addresses_are_found(tmp_path: Path, address: str):
    lines = findings(tmp_path, f"host {address} here\n")
    assert any("private_ipv" in line for line in lines)


@pytest.mark.parametrize("text", [
    "documentation " + join(":", "2001", "db8", "", "1"),
    "loopback " + join(":", "", "1"),
    "time 12:30:45",
    "version " + join(".", 1, 10, 0, 0, 5),
    "public " + join(".", 203, 0, 113, 5),
])
def test_public_and_non_address_look_alikes_pass(tmp_path: Path, text: str):
    World(tmp_path, {"src/pkg/data.txt": text + "\n"}).export()


@pytest.mark.parametrize("path", [
    "/" + "Users" + "/alice/work",
    "C:" + "\\" + "Users" + "\\" + "alice" + "\\" + "x",
    "C:" + "\\\\" + "Users" + "\\\\" + "alice" + "\\\\" + "x",
    "D:/" + "Users" + "/alice/x",
])
def test_a_home_path_with_a_user_name_is_found(tmp_path: Path, path: str):
    assert any(ex.KIND_USER_PATH in line for line in findings(tmp_path, f"path = {path}\n"))


def test_a_placeholder_home_path_passes(tmp_path: Path):
    World(tmp_path, {"src/pkg/data.txt": "/" + "Users" + "/<name>/x\n"}).export()


def test_a_named_exception_allows_a_home_path_sample(tmp_path: Path):
    exception = ('[[scan.exception]]\nfile = "src/pkg/data.txt"\nkind = "user_path"\nmatch_prefix = "/' + "Users" + '/ali"\nreason = "sample"\n')
    World(tmp_path, {"src/pkg/data.txt": "/" + "Users" + "/alice/x\n"}, exceptions=exception).export()


def test_the_real_public_tree_is_clean_and_every_exception_is_used():
    config = ex.load_config()
    root = ex.rc.REPO_ROOT
    files = ex.selected(ex.tracked_files(root, include_untracked=True), config)
    result = ex.scan_files(root, files, config, ("zzzzneverword",))
    assert [f for f in result.findings if f.kind != ex.KIND_WORD] == []
    assert result.used_exceptions == set(range(len(config.exceptions)))


def test_third_party_excludes_do_not_depend_on_a_commit_name():
    config = ex.load_config()
    assert not any(ex.re.search(r"-[0-9a-f]{7}/", pattern) for pattern in config.exclude if pattern.startswith(("third_party_src/convoypilot", "third_party_src/unisonpilot")))
    paths = ["third_party_src/convoypilot-abc1234/src/x.py", "third_party_src/convoypilot-abc1234/tests/t.py",
             "third_party_src/convoypilot-abc1234/README.md", "third_party_src/convoypilot-abc1234/LICENSE",
             "third_party_src/unisonpilot-fff0000/src/x.py", "third_party_src/unisonpilot-fff0000/README.md",
             "third_party_src/unisonpilot-fff0000/NOTICE"]
    assert ex.selected(paths, config) == ["third_party_src/convoypilot-abc1234/LICENSE", "third_party_src/unisonpilot-fff0000/NOTICE"]
