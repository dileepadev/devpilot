"""Commands that hang, files with other line endings or encodings, and new files in a review."""

import os
import subprocess
import time

import pytest

from devpilot.approval import Approver
from devpilot.cli import _commit_message, main
from devpilot.tools import ToolError
from devpilot.tools.repo import RepoTools

from conftest import FakeModel, say

posix = pytest.mark.skipif(os.name != "posix", reason="uses a POSIX shell")


@pytest.fixture
def tools(repo, ui):
    return RepoTools(repo, Approver("auto", ui, interactive=False))


def is_running(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


# --------------------------------------------------------------- commands
@posix
def test_timeout_stops_everything_the_command_started(tools, repo):
    start = time.monotonic()
    out = tools.run_command("echo ready; sleep 60 & echo $! > pid; wait", timeout=1)
    assert "Timed out after 1s" in out and "ready" in out and time.monotonic() - start < 10
    pid = int((repo / "pid").read_text())
    for _ in range(50):  # the system may take a moment to clear a killed process
        if not is_running(pid):
            break
        time.sleep(0.1)
    assert not is_running(pid)


@posix
def test_ctrl_c_stops_the_command(tools, repo, monkeypatch):
    real, started = subprocess.Popen.communicate, []

    def interrupted(self, *args, **kwargs):
        started.append(self)
        raise KeyboardInterrupt

    monkeypatch.setattr(subprocess.Popen, "communicate", interrupted)
    with pytest.raises(KeyboardInterrupt):
        tools.run_command("sleep 60")
    monkeypatch.setattr(subprocess.Popen, "communicate", real)
    assert started[0].wait(timeout=10) != 0
    started[0].communicate()


@posix
def test_output_that_is_not_utf8(tools):
    assert tools.run_command(r"printf 'caf\351 ok'") == "exit code 0\ncaf\ufffd ok"


# ------------------------------------------------------------------ edits
def test_edit_keeps_windows_line_endings(tools, repo):
    p = repo / "win.txt"
    p.write_bytes(b"one\r\ntwo\r\nthree\r\n")
    tools.edit_file("win.txt", "one\ntwo", "1\n2\nand a half")
    assert p.read_bytes() == b"1\r\n2\r\nand a half\r\nthree\r\n"
    tools.write_file("win.txt", "new\ntext\n")
    assert p.read_bytes() == b"new\r\ntext\r\n"


def test_edit_leaves_the_other_lines_of_a_mixed_file_alone(tools, repo):
    p = repo / "mixed.txt"
    p.write_bytes(b"one\r\ntwo\nthree\r\n")
    tools.edit_file("mixed.txt", "two", "2")
    assert p.read_bytes() == b"one\r\n2\nthree\r\n"


def test_file_that_is_not_utf8_is_not_changed(tools, repo):
    (repo / "latin.txt").write_bytes(b"caf\xe9\n")
    for change in (lambda: tools.edit_file("latin.txt", "caf", "tea"), lambda: tools.write_file("latin.txt", "tea\n")):
        with pytest.raises(ToolError, match="not UTF-8"):
            change()
    assert (repo / "latin.txt").read_bytes() == b"caf\xe9\n"


def test_list_files_shows_accented_names(tools, repo):
    (repo / "café.py").write_text("x = 1\n")
    assert "café.py" in tools.list_files()


# ----------------------------------------------------------------- review
def ask(repo, ui, argv, script, env=None):
    model = FakeModel(script)
    code = main([*argv, "-C", str(repo)], model=model, ui=ui, interactive=False,
                env={"DEVPILOT_PROVIDER": "ollama", **(env or {})})
    return code, model


def test_review_lists_new_files(repo, ui):
    (repo / "app/extra.py").write_text("y = 2\n")
    code, model = ask(repo, ui, ["review"], [say("ok")])
    prompt = model.calls[0]["messages"][-1]["content"]
    assert code == 0 and "- app/extra.py" in prompt and "read_file" in prompt and "- .env" not in prompt


@pytest.mark.parametrize("argv", [["review", "--staged"], ["review", "--base", "main"]])
def test_new_files_are_not_part_of_a_staged_or_branch_review(repo, ui, argv):
    (repo / "app/extra.py").write_text("y = 2\n")
    code, model = ask(repo, ui, argv, [])
    assert code == 0 and "no changes" in ui.out.getvalue() and not model.calls


def test_review_of_a_file_that_is_not_utf8(repo, ui):
    (repo / "app/mathx.py").write_bytes(b"# caf\xe9\n")
    code, model = ask(repo, ui, ["review"], [say("ok")])
    assert code == 0 and "+# caf\ufffd" in model.calls[0]["messages"][-1]["content"]


# ------------------------------------------------------- commit and config
@pytest.mark.parametrize("answer", [
    "fix: Add\n\nWhy.", "```\nfix: Add\n\nWhy.\n```", "```text\nfix: Add\n\nWhy.\n```\n", "`fix: Add\n\nWhy.`",
])
def test_commit_message_without_a_code_fence(answer):
    assert _commit_message(answer) == "fix: Add\n\nWhy."


def test_wrong_max_steps_is_explained(repo, ui):
    code, _ = ask(repo, ui, ["ask", "x"], [], env={"DEVPILOT_MAX_STEPS": "many"})
    assert code == 2 and "DEVPILOT_MAX_STEPS" in ui.err.getvalue()
