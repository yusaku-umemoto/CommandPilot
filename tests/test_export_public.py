"""REQ-68：公開用のリポジトリへの書き出しの道具（packaging/export_public.py）。一時フォルダの中に偽のリポジトリを作り、偽の語の一覧を渡して確かめる。

- 一覧の物だけが写る・一覧に無い物（``lab/`` など）が写らない・git が管理していないファイルが写らない
- 出力先が空でなければ止まる・リポジトリの中なら止まる・語の一覧が無ければ止まる
- 私的なアドレス・メールアドレス・鍵の塊・API キーの頭・語の一覧の語を見つけると、何も写さずに止まる
- 名指しの例外は、そのファイルのその文字だけを通す

偽の秘密・偽のアドレスは、このファイルの中に1つの文字として書かない（公開用の確かめに、このファイル自身が引っかからないよう、実行時に組み立てる）。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.packaging_support import load, make_repo

ex = load("export_public.py")

CONFIG = """
[tree]
include = ["src/", "tests/", "README.md", "LICENSE", "docs/adr/", "pyproject.toml"]
exclude = ["tests/lab_frame/", "**/__pycache__/", "*.pyc", ".DS_Store"]
never = ["lab/", "CLAUDE.md"]

[scan]
words_file = ".public-export/scan-words.txt"
allowed_words = ["acme-owner", "Acme Owner"]
allowed_emails = ["keepalive@lag.net"]
allowed_email_domains = ["example.com", "example.net", "example.org"]
allowed_email_suffixes = [".test", ".invalid", ".example"]
{exceptions}
"""

BASE = {
    "src/pkg/__init__.py": "VALUE = 1\n",
    "src/pkg/data.txt": "plain text\n",
    "tests/test_a.py": "def test_a():\n    assert True\n",
    "tests/lab_frame/test_lab.py": "def test_lab():\n    assert True\n",
    "tests/__pycache__/x.pyc": b"\x00\x01",
    "README.md": "# Fake\n",
    "LICENSE": "license\n",
    "pyproject.toml": "[project]\nname='fake'\n",
    "docs/adr/0001-x.md": "# ADR\n",
    "docs/requests/REQ-01.md": "# request\n",
    "docs/notes/n.md": "notes\n",
    "lab/run.py": "print('lab')\n",
    "CLAUDE.md": "dev only\n",
    "AGENTS.md": "dev only\n",
    "prototype/README.md": "old\n",
    "other/README.md": "somewhere else\n",
}


def private_ip(*octets: int) -> str:
    return ".".join(str(o) for o in octets)


def fake_key() -> str:
    return "sk-" + "A1b2C3d4" * 4


class World:
    def __init__(self, tmp_path: Path, files: dict[str, str | bytes] | None = None, exceptions: str = "", words: str | None = "zzperson\n") -> None:
        self.repo = tmp_path / "repo"
        self.out = tmp_path / "out"
        make_repo(self.repo, {**BASE, **(files or {})})
        self.config = tmp_path / "public-tree.toml"
        self.config.write_text(CONFIG.format(exceptions=exceptions), encoding="utf-8")
        self.words = tmp_path / "scan-words.txt"
        if words is not None:
            self.words.write_text(words, encoding="utf-8")

    def export(self, **kwargs):
        return ex.export(self.out, root=self.repo, config_file=self.config, words_file=self.words, **kwargs)

    def written(self) -> list[str]:
        return ex.listed_in(self.out) if self.out.exists() else []


@pytest.fixture
def world(tmp_path: Path) -> World:
    return World(tmp_path)


# ---- 写す物 ----


def test_only_the_files_in_the_list_are_copied(world: World):
    done = world.export()
    assert world.written() == sorted(done.files)
    assert world.written() == [
        "LICENSE", "README.md", "docs/adr/0001-x.md", "pyproject.toml", "src/pkg/__init__.py", "src/pkg/data.txt", "tests/test_a.py"]
    assert (world.out / "src/pkg/data.txt").read_text() == "plain text\n"


@pytest.mark.parametrize("name", [
    "lab/run.py", "tests/lab_frame/test_lab.py", "docs/requests/REQ-01.md", "docs/notes/n.md", "CLAUDE.md", "AGENTS.md",
    "prototype/README.md", "other/README.md", "tests/__pycache__/x.pyc"])
def test_things_that_are_not_in_the_list_or_are_excluded_are_not_copied(world: World, name: str):
    world.export()
    assert name not in world.written()
    assert not (world.out / name).exists()


def test_a_file_not_managed_by_git_is_not_copied(tmp_path: Path):
    world = World(tmp_path)
    (world.repo / "src/pkg/untracked.py").write_text("X = 1\n", encoding="utf-8")
    world.export()
    assert "src/pkg/untracked.py" not in world.written()
    again = World(tmp_path / "again")
    (again.repo / "src/pkg/untracked.py").write_text("X = 1\n", encoding="utf-8")
    again.export(include_untracked=True)  # 手元での試しの確かめ用
    assert "src/pkg/untracked.py" in again.written()


def test_the_content_is_read_from_the_working_folder_and_no_git_history_is_copied(world: World):
    (world.repo / "README.md").write_text("# Changed after add\n", encoding="utf-8")
    world.export()
    assert (world.out / "README.md").read_text() == "# Changed after add\n"
    assert not (world.out / ".git").exists()


def test_a_tracked_file_deleted_from_the_working_folder_is_skipped(world: World):
    (world.repo / "src/pkg/data.txt").unlink()
    world.export()
    assert "src/pkg/data.txt" not in world.written()


def test_an_empty_existing_output_folder_is_fine(world: World):
    world.out.mkdir()
    world.export()
    assert "README.md" in world.written()


# ---- 止まる ----


def test_a_non_empty_output_folder_stops_and_nothing_is_changed(world: World):
    world.out.mkdir()
    (world.out / "keep.txt").write_text("mine", encoding="utf-8")
    with pytest.raises(ex.ExportError, match="空ではありません"):
        world.export()
    assert world.written() == ["keep.txt"] and (world.out / "keep.txt").read_text() == "mine"


def test_an_output_folder_inside_the_repo_stops(world: World):
    with pytest.raises(ex.ExportError, match="リポジトリの中"):
        ex.export(world.repo / "out", root=world.repo, config_file=world.config, words_file=world.words)
    assert not (world.repo / "out").exists()


def test_without_the_words_list_it_stops_and_does_not_copy(tmp_path: Path):
    world = World(tmp_path, words=None)
    with pytest.raises(ex.ExportError, match="手元の語の一覧がありません"):
        world.export()
    assert world.written() == []


def test_an_empty_words_list_stops(tmp_path: Path):
    world = World(tmp_path, words="# only a comment\n\n")
    with pytest.raises(ex.ExportError, match="空です"):
        world.export()


def test_the_words_list_default_is_the_path_in_the_list_file(tmp_path: Path):
    world = World(tmp_path)
    (world.repo / ".public-export").mkdir()
    (world.repo / ".public-export/scan-words.txt").write_text("zzperson\n", encoding="utf-8")
    ex.export(world.out, root=world.repo, config_file=world.config)  # words_file を渡さない
    assert "README.md" in world.written()


# ---- 手元の環境の情報 ----


def stops_with(world: World, kind: str, name: str, *, line: int | None = None):
    with pytest.raises(ex.ExportError) as caught:
        world.export()
    message = str(caught.value)
    assert kind in message and name in message and "何も写さずに止めます" in message
    if line is not None:
        assert f"{name}:{line}" in message
    assert world.written() == []  # 何も写していない（出力先も作らない）
    assert not world.out.exists()
    return message


@pytest.mark.parametrize("octets", [(192, 168, 1, 10), (10, 20, 30, 40), (172, 16, 0, 1), (172, 31, 255, 254), (100, 64, 0, 9), (100, 127, 1, 1)])
def test_a_private_ipv4_address_stops_the_export(tmp_path: Path, octets):
    address = private_ip(*octets)
    world = World(tmp_path, {"src/pkg/net.py": f"x = 1\nHOST = '{address}'\n"})
    message = stops_with(world, "private_ipv4", "src/pkg/net.py", line=2)
    assert address in message


@pytest.mark.parametrize("octets", [(192, 0, 2, 5), (198, 51, 100, 7), (203, 0, 113, 9), (127, 0, 0, 1), (172, 32, 0, 1), (172, 15, 0, 1), (100, 128, 0, 1),
                                    (8, 8, 8, 8), (192, 168, 300, 1)])
def test_documentation_and_public_addresses_do_not_stop_the_export(tmp_path: Path, octets):
    world = World(tmp_path, {"src/pkg/net.py": f"HOST = '{private_ip(*octets)}'\n"})
    world.export()
    assert "src/pkg/net.py" in world.written()


def test_a_version_like_number_with_five_parts_is_not_an_address(tmp_path: Path):
    world = World(tmp_path, {"src/pkg/v.py": f"V = '{private_ip(10, 1, 2, 3)}.4'\n"})
    world.export()


def test_an_email_address_stops_the_export(tmp_path: Path):
    address = "someone" + "@" + "corp.local"
    world = World(tmp_path, {"docs/adr/0002-y.md": f"contact {address}\n"})
    stops_with(world, "email", "docs/adr/0002-y.md", line=1)


@pytest.mark.parametrize("domain", ["example.com", "example.org", "mail.test", "x.invalid", "host.example"])
def test_example_email_domains_are_allowed(tmp_path: Path, domain: str):
    world = World(tmp_path, {"src/pkg/mail.py": f"A = '{'user' + '@' + domain}'\n"})
    world.export()


def test_a_real_looking_key_block_stops_the_export(tmp_path: Path):
    block = "-----BEGIN " + "OPENSSH PRIVATE KEY-----\n" + "b3BlbnNzaC1rZXktdjEAAAAABG5vbmUAAAAEbm9uZQAAAAAAAAABAAAAMwAAAAtzc2gtZW\n"
    world = World(tmp_path, {"docs/adr/0003-z.md": block})
    stops_with(world, "key_block", "docs/adr/0003-z.md", line=1)


def test_a_key_header_without_a_long_base64_line_is_not_a_key_block(tmp_path: Path):
    text = "pattern = '-----BEGIN " + "RSA PRIVATE KEY-----'\n\nnext line\n"
    world = World(tmp_path, {"src/pkg/mask.py": text})
    world.export()


@pytest.mark.parametrize("secret", [
    "sk-" + "A1b2C3d4" * 4, "gh" + "p_" + "A1b2C3d4E5" * 4, "github" + "_pat_" + "A1b2C3d4E5" * 3, "AK" + "IA" + "ABCDEFGHIJKLMNOP",
    "xox" + "b-" + "1234567890-abcdef"])
def test_a_well_known_api_key_head_stops_the_export_without_showing_the_key(tmp_path: Path, secret: str):
    world = World(tmp_path, {"src/pkg/keys.py": f"KEY = '{secret}'\n"})
    message = stops_with(world, "api_key", "src/pkg/keys.py", line=1)
    assert secret not in message  # 画面に鍵そのものを出さない（頭の数文字だけ）


def test_a_word_in_the_words_list_stops_the_export_ignoring_case(tmp_path: Path):
    world = World(tmp_path, {"docs/adr/0004-w.md": "written by ZzPerson today\n"}, words="zzperson\nother\n")
    stops_with(world, "word", "docs/adr/0004-w.md", line=1)


def test_a_file_name_with_a_word_stops_the_export(tmp_path: Path):
    world = World(tmp_path, {"docs/adr/zzperson-notes.md": "fine\n"})
    stops_with(world, "filename", "docs/adr/zzperson-notes.md")


def test_allowed_words_are_not_findings_even_when_a_listed_word_is_inside_them(tmp_path: Path):
    world = World(tmp_path, {"README.md": "io.github.acme-owner.app\nCopyright 2026 Acme Owner\n"}, words="acme\nowner\n")
    world.export()  # 許す語の中の acme・owner は見ない
    again = World(tmp_path / "x", {"README.md": "acme-owner and also acme alone\n"}, words="acme\n")
    stops_with(again, "word", "README.md", line=1)


def test_findings_in_files_that_are_not_copied_do_not_stop_the_export(tmp_path: Path):
    address = private_ip(192, 168, 0, 7)
    world = World(tmp_path, {"lab/devices.py": f"HOST = '{address}'\n", "docs/requests/REQ-02.md": "zzperson wrote this\n",
                             "tests/lab_frame/test_x.py": f"A = '{address}'\n"})
    world.export()
    assert "lab/devices.py" not in world.written()


def test_all_findings_are_listed_not_only_the_first(tmp_path: Path):
    world = World(tmp_path, {"src/pkg/a.py": f"A = '{private_ip(10, 0, 0, 5)}'\n", "src/pkg/b.py": "B = 'zzperson'\n"})
    with pytest.raises(ex.ExportError) as caught:
        world.export()
    assert "src/pkg/a.py:1" in str(caught.value) and "src/pkg/b.py:1" in str(caught.value) and "2 件" in str(caught.value)


def test_binary_files_are_not_scanned_for_content_but_their_names_are(tmp_path: Path):
    world = World(tmp_path, {"src/pkg/icon.png": b"\x89PNG\x00zzperson" + bytes(range(256))})
    world.export()
    assert "src/pkg/icon.png" in world.written()


# ---- 名指しの例外 ----


def exception(file: str, kind: str, **fields: str) -> str:
    body = "".join(f'{key} = "{value}"\n' for key, value in fields.items())
    return f'\n[[scan.exception]]\nfile = "{file}"\nkind = "{kind}"\nreason = "試験の理由"\n{body}'


def test_a_named_exception_lets_only_that_file_and_that_text_through(tmp_path: Path):
    address = private_ip(10, 0, 0, 1)
    other = private_ip(10, 0, 0, 2)
    files = {"docs/adr/0007-a.md": f"example: ssh -l admin {address}\nnext {other}\n", "docs/adr/0008-b.md": f"ssh -l admin {address}\n"}
    exceptions = exception("docs/adr/0007-a.md", "private_ipv4", match=address)
    world = World(tmp_path, files, exceptions)
    message = stops_with(world, "private_ipv4", "docs/adr/0007-a.md", line=2)  # 同じファイルの別のアドレスは止まる
    assert "0008-b.md" in message  # 別のファイルの同じ文字も止まる
    only = World(tmp_path / "only", {"docs/adr/0007-a.md": f"example: ssh -l admin {address}\n"}, exceptions)
    done = only.export()
    assert "docs/adr/0007-a.md" in only.written() and done.unused_exceptions == ()


def test_an_exception_by_line_context_and_by_prefix(tmp_path: Path):
    key = fake_key()
    files = {"tests/test_k.py": f"KEY = '{key}'\nOTHER = '{key.replace('sk-', 'sk-zz')}'\n", "docs/adr/0024-lab.md": "path /x/zzperson/CommandPilot-lab-data here\n"}
    exceptions = (exception("tests/test_k.py", "api_key", match_prefix="sk-A1b")
                  + exception("docs/adr/0024-lab.md", "word", line_contains="CommandPilot-lab-data"))
    world = World(tmp_path, files, exceptions)
    message = stops_with(world, "api_key", "tests/test_k.py", line=2)  # 頭が違う鍵は止まる
    assert "0024-lab.md" not in message


def test_an_exception_for_a_different_kind_does_not_let_it_through(tmp_path: Path):
    address = private_ip(10, 0, 0, 1)
    world = World(tmp_path, {"docs/adr/0007-a.md": f"ssh -l admin {address}\n"}, exception("docs/adr/0007-a.md", "email", line_contains="ssh"))
    stops_with(world, "private_ipv4", "docs/adr/0007-a.md", line=1)


def test_unused_exceptions_are_reported(tmp_path: Path):
    world = World(tmp_path, {}, exception("docs/adr/none.md", "word", line_contains="x"))
    done = world.export()
    assert [entry.file for entry in done.unused_exceptions] == ["docs/adr/none.md"]


@pytest.mark.parametrize("fields", [{}, {"line_contains": ""}])
def test_an_exception_without_a_way_to_point_at_the_text_is_refused(tmp_path: Path, fields):
    world = World(tmp_path, {}, exception("docs/adr/a.md", "word", **fields))
    with pytest.raises(ex.ExportError, match="名指しの例外"):
        world.export()


def test_an_exception_with_an_unknown_kind_or_no_reason_is_refused(tmp_path: Path):
    bad = '\n[[scan.exception]]\nfile = "a.md"\nkind = "other"\nreason = "r"\nline_contains = "x"\n'
    with pytest.raises(ex.ExportError, match="名指しの例外"):
        World(tmp_path, {}, bad).export()
    no_reason = '\n[[scan.exception]]\nfile = "a.md"\nkind = "word"\nline_contains = "x"\n'
    with pytest.raises(ex.ExportError, match="名指しの例外"):
        World(tmp_path / "n", {}, no_reason).export()


# ---- 一覧に当たるか ----


@pytest.mark.parametrize("path, pattern, anywhere, expected", [
    ("src/a/b.py", "src/", False, True),
    ("src", "src/", False, False),
    ("prototype/src/a.py", "src/", False, False),
    ("tests/lab_frame/t.py", "tests/lab_frame/", False, True),
    ("tests/lab_frame_other/t.py", "tests/lab_frame/", False, False),
    ("README.md", "README.md", False, True),
    ("prototype/README.md", "README.md", False, False),
    ("prototype/README.md", "README.md", True, True),
    ("a/b/__pycache__/c.pyc", "**/__pycache__/", True, True),
    ("__pycache__/c.pyc", "**/__pycache__/", True, True),  # **/ は「0個以上のフォルダ」
    ("x/y/z.pyc", "*.pyc", True, True),
    ("x/.DS_Store", ".DS_Store", True, True),
    ("pkg.egg-info/PKG-INFO", "**/*.egg-info/", True, True),
    ("src/pkg.egg-info/PKG-INFO", "**/*.egg-info/", True, True),
    ("docs/adr/0001.md", "docs/adr/", False, True),
    ("docs/adr", "docs/adr/", False, False),
    ("docs/notes/a.md", "docs/adr/", False, False),
    ("docs/remaining-work.md", "docs/remaining-work.md", False, True),
])
def test_how_the_patterns_match(path, pattern, anywhere, expected):
    assert ex.matches(path, pattern, anywhere=anywhere) is expected


def test_only_the_named_ssh_extension_address_is_allowed_not_the_whole_domain(tmp_path: Path):
    allowed = World(tmp_path, {"src/pkg/ssh.py": "NAME = 'keepalive@lag.net'\n"})
    allowed.export()
    other = World(tmp_path / "other", {"src/pkg/ssh.py": "NAME = '" + "someone" + "@lag.net'\n"})
    stops_with(other, "email", "src/pkg/ssh.py", line=1)


def test_the_main_function_reports_a_stop_with_exit_code_1(world: World, capsys):
    (world.out).mkdir()
    (world.out / "keep").write_text("x", encoding="utf-8")
    code = ex.main([str(world.out), "--words-file", str(world.words)])
    assert code == 1
    assert "書き出せませんでした" in capsys.readouterr().err
