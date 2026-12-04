"""シェルが変わるコマンド（ADR-0011 決定3。REQ-35）。"""

from __future__ import annotations

import pytest

from commandpilot.terminal.completion import ShellChangeListError, is_shell_change
from commandpilot.terminal.completion import defaults
from commandpilot.terminal.completion.shell_change import default_entries, normalize_additions

DEFAULT_COMMANDS = (
    "sudo -i", "sudo -s", "sudo su", "su", "ssh", "telnet", "exit", "bash", "sh", "zsh", "exec", "chroot",
    "docker exec -it", "kubectl exec -it", "screen", "tmux", "mysql", "psql", "python", "python3",
)


def test_the_default_list_is_the_twenty_of_the_request():
    assert defaults.SHELL_CHANGE_COMMANDS == DEFAULT_COMMANDS and len(DEFAULT_COMMANDS) == 20


@pytest.mark.parametrize("command", DEFAULT_COMMANDS)
def test_each_default_command_matches(command):
    assert is_shell_change(command)


@pytest.mark.parametrize(
    "command",
    [
        "sudo -i -u app",
        "sudo su - app",
        "su - app",
        "ssh admin@192.0.2.10",
        "ssh -p 2222 admin@192.0.2.10",
        "docker exec -it web bash",
        "kubectl exec -it pod-1 -- sh",
        "/usr/bin/ssh admin@192.0.2.10",
        "/bin/bash -l",
        "exit 1",
        "exec zsh",
        "python3 manage.py shell",
        "mysql -u app -p",
        "screen -S work",
        "  tmux new  ",
    ],
)
def test_commands_that_start_with_a_list_entry_match(command):
    assert is_shell_change(command)


@pytest.mark.parametrize(
    "command",
    [
        "sudo apt update",
        "sudo -u app bash",  # 一覧に無い形（目印を付けて送り、シェルが変わったら後から気づく）
        "sshd -t",
        "ssh-keygen -p",
        "ssh-add",
        "docker exec web ls",
        "docker ps",
        "kubectl get pods",
        "suspend",
        "bashrc-check",
        "shell",
        "echo ssh",
        "ls /usr/bin/ssh",
        "mysqldump db",
        "pythonw x",
        "",
        "   ",
        "ssh 'unclosed",
    ],
)
def test_similar_but_different_commands_do_not_match(command):
    assert not is_shell_change(command)


def test_the_user_can_add_but_not_remove():
    assert not is_shell_change("kubectl debug node/x -it")
    assert is_shell_change("kubectl debug node/x -it", extra=["kubectl debug"])
    assert is_shell_change("ssh host", extra=["kubectl debug"])  # 既定は残る
    assert is_shell_change("exit", extra=["kubectl debug"])
    assert not is_shell_change("kubectl debug", extra=[])  # 足さなければ当たらない


def test_there_is_no_way_to_remove_a_default_entry():
    assert default_entries() == tuple(tuple(c.split()) for c in DEFAULT_COMMANDS)
    # 「消す」口は無い。足す口に既定と同じものを渡しても、既定は変わらない
    assert is_shell_change("exit", extra=["exit"])
    assert default_entries() == tuple(tuple(c.split()) for c in DEFAULT_COMMANDS)


def test_an_added_entry_with_a_path_matches_by_the_file_name():
    assert is_shell_change("/opt/tools/mytool --x", extra=["/usr/local/bin/mytool"])


@pytest.mark.parametrize("bad", ["", "   ", "\t", "echo 'unclosed"])
def test_adding_an_empty_or_unsplittable_entry_is_an_error(bad):
    with pytest.raises(ShellChangeListError):
        normalize_additions([bad])
    with pytest.raises(ShellChangeListError):
        is_shell_change("ssh host", extra=[bad])


def test_adding_a_non_string_is_an_error():
    with pytest.raises(ShellChangeListError):
        normalize_additions([None])  # type: ignore[list-item]


def test_matching_is_by_words_with_shlex():
    assert is_shell_change('ssh "admin@192.0.2.10"')
    assert is_shell_change("docker   exec\t-it web sh")
    assert not is_shell_change("docker exec -i web sh")
