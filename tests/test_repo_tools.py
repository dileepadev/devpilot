import os
import sys
from pathlib import Path

import pytest

from devpilot.approval import Approver
from devpilot.tools import Registry, ToolError
from devpilot.tools.repo import RepoTools, is_secret_file


def tools(repo, ui, mode="auto", answers=None, interactive=False):
    answers = list(answers or [])
    approver = Approver(mode, ui, input_fn=lambda _: answers.pop(0) if answers else "n", interactive=interactive)
    return RepoTools(repo, approver)


def test_list_files_respects_gitignore(repo, ui):
    out = tools(repo, ui).list_files()
    assert "app/mathx.py" in out
    assert ".env.example" in out
    assert "\n.env\n" not in f"\n{out}\n"


def test_read_file_with_line_numbers_and_range(repo, ui):
    out = tools(repo, ui).read_file("app/mathx.py", start_line=2, end_line=2)
    assert "    2  " in out and "return a - b" in out
    assert "def add" not in out


def test_paths_cannot_escape_repo(repo, ui):
    with pytest.raises(ToolError):
        tools(repo, ui).read_file("../outside.txt")
    with pytest.raises(ToolError):
        tools(repo, ui).read_file("/etc/passwd")


def test_secret_files_are_never_read(repo, ui):
    t = tools(repo, ui)
    with pytest.raises(ToolError, match="secrets"):
        t.read_file(".env")
    assert "SECRET_KEY=" in t.read_file(".env.example")
    assert "super-secret-value" not in t.search_code("SECRET_KEY")


@pytest.mark.parametrize("name,secret", [(".env", True), (".env.local", True), ("server.pem", True),
                                         ("id_rsa", True), (".env.example", False), ("app.py", False)])
def test_is_secret_file(tmp_path, name, secret):
    assert is_secret_file(tmp_path / name) is secret


def test_search_code_finds_matches(repo, ui):
    out = tools(repo, ui).search_code(r"def \w+", glob="*.py")
    assert "app/mathx.py:1:def add(a, b):" in out
    assert "app/mathx.py:5:def greet(name):" in out


def test_search_code_python_fallback(repo, ui, monkeypatch):
    monkeypatch.setattr("devpilot.tools.repo.shutil.which", lambda name: None)
    out = tools(repo, ui).search_code("greet")
    assert "app/mathx.py:5" in out


def test_git_read_only_allowed_and_writes_blocked(repo, ui):
    t = tools(repo, ui)
    assert "initial" in t.git("log --oneline -n 1")
    for bad in ("commit -m x", "push", "reset --hard", "branch -D main", "remote add x y"):
        with pytest.raises(ToolError):
            t.git(bad)


@pytest.mark.parametrize("args", [
    "diff --output=../written.txt", "log -p --output written.txt", "diff --outp=written.txt",  # write a file
    "grep --open-files-in-pager=touch -e add", "grep --open=touch -e add", "grep -iOtouch -e add",  # run a program
    "diff --no-index .env .env.example", "grep --no-ind -e SECRET", "grep --untracked -e SECRET",  # read ignored files
    "grep -f .env", "grep --file=.env", "blame --contents .env app/mathx.py",
    "blame --ignore-revs-file=.env app/mathx.py", "blame -S .env app/mathx.py",
    "diff ../outside.txt .env.example", "log -- ../outside.txt",  # read outside the repository
])
def test_git_refuses_options_that_write_run_or_read_outside(repo, ui, args):
    (repo.parent / "outside.txt").write_text("outside\n")
    with pytest.raises(ToolError):
        tools(repo, ui).git(args)


def test_git_never_writes_a_file_or_runs_a_program(repo, ui):
    t = tools(repo, ui)
    for args in (f"diff --output={repo.parent / 'written.txt'}", f"grep --open-files-in-pager='touch {repo / 'ran'}' -e add"):
        with pytest.raises(ToolError):
            t.git(args)
    assert not (repo.parent / "written.txt").exists() and not (repo / "ran").exists()


def test_git_branch_and_tag_only_list(repo, ui):
    t = tools(repo, ui)
    t.git("branch made-by-agent")
    t.git("tag v9")
    branches, tags = t.git("branch -a"), t.git("tag")
    assert "main" in branches and "made-by-agent" not in branches and "v9" not in tags
    assert t.git("branch --show-current").strip().endswith("main")


@pytest.mark.parametrize("args", [
    "log --oneline -n 1", "diff --stat", "grep -n add", "blame -L 1,2 app/mathx.py", "show HEAD:app/mathx.py",
    "log -GTODO --oneline", "diff --output-indicator-new=+ HEAD", "log -- app/mathx.py", "tag -n",
])
def test_git_still_reads(repo, ui, args):
    assert tools(repo, ui).git(args).startswith("exit code 0")


def test_edit_file_shows_diff_and_applies_on_yes(repo, ui):
    t = tools(repo, ui, mode="ask", answers=["y"], interactive=True)
    out = t.edit_file("app/mathx.py", "return a - b", "return a + b")
    assert out.startswith("Edited")
    assert "-    return a - b" in ui.err.getvalue()
    assert "+    return a + b" in ui.err.getvalue()
    assert "return a + b" in (repo / "app/mathx.py").read_text()


def test_edit_file_declined_leaves_file(repo, ui):
    t = tools(repo, ui, mode="ask", answers=["n", "use a different approach"], interactive=True)
    out = t.edit_file("app/mathx.py", "return a - b", "return a + b")
    assert "declined" in out and "different approach" in out
    assert "return a - b" in (repo / "app/mathx.py").read_text()


def test_edit_file_requires_unique_match(repo, ui):
    (repo / "dup.txt").write_text("x\nx\n")
    with pytest.raises(ToolError, match="appears 2 times"):
        tools(repo, ui).edit_file("dup.txt", "x", "y")
    assert "Edited" in tools(repo, ui).edit_file("dup.txt", "x", "y", replace_all=True)
    assert (repo / "dup.txt").read_text() == "y\ny\n"


def test_write_file_creates_nested(repo, ui):
    out = tools(repo, ui).write_file("docs/notes.md", "# Notes\n")
    assert "Wrote docs/notes.md" in out
    assert (repo / "docs/notes.md").read_text() == "# Notes\n"


def test_read_only_mode_blocks_changes(repo, ui):
    t = tools(repo, ui, mode="deny")
    assert "read-only" in t.write_file("x.txt", "hi")
    assert not (repo / "x.txt").exists()
    assert "read-only" in t.run_command("echo hi")


def test_non_interactive_ask_refuses(repo, ui):
    out = tools(repo, ui, mode="ask", interactive=False).run_command("echo hi")
    assert "refused" in out


def test_run_command_strips_secrets_from_env(repo, ui, monkeypatch):
    monkeypatch.setenv("VERCEL_TOKEN", "should-not-leak")
    monkeypatch.setenv("HARMLESS", "visible")
    out = tools(repo, ui).run_command("echo token=$VERCEL_TOKEN harmless=$HARMLESS")
    assert "should-not-leak" not in out
    assert "harmless=visible" in out
    assert out.startswith("exit code 0")


def test_dangerous_command_needs_a_person_even_with_yes(repo, ui):
    t = tools(repo, ui, mode="auto", interactive=False)
    out = t.run_command("rm -rf app")
    assert "destructive" in out
    assert (repo / "app").exists()


def test_detects_python_tests_and_runs_them(repo, ui, monkeypatch):
    # Find the Python running this suite (it has pytest) first, as an active virtualenv would.
    monkeypatch.setenv("PATH", f"{Path(sys.executable).parent}{os.pathsep}{os.environ.get('PATH', '')}")
    t = tools(repo, ui)
    assert t.detect_test_command() in ("python -m pytest -q", "python3 -m pytest -q")
    out = t.run_tests()
    assert "exit code 1" in out and "assert -1 == 5" in out


@pytest.mark.parametrize("on_path, expected", [
    ({"python", "python3"}, "python -m pytest -q"),
    ({"python3"}, "python3 -m pytest -q"),  # macOS, Debian and Ubuntu
    (set(), "python -m pytest -q"),
])
def test_python_test_command_uses_the_python_on_path(repo, ui, monkeypatch, on_path, expected):
    monkeypatch.setattr("devpilot.tools.repo.shutil.which", lambda name: f"/usr/bin/{name}" if name in on_path else None)
    assert tools(repo, ui).detect_test_command() == expected


def test_detect_test_command_node(tmp_path, ui):
    (tmp_path / "package.json").write_text('{"scripts": {"test": "vitest run"}}')
    (tmp_path / "pnpm-lock.yaml").write_text("")
    assert RepoTools(tmp_path, Approver("deny", ui)).detect_test_command() == "pnpm test"


def test_project_info(repo, ui):
    info = tools(repo, ui).project_info()
    assert '"python"' in info and "pytest" in info


def test_risky_tools_are_flagged(repo, ui):
    reg = Registry()
    tools(repo, ui).register(reg)
    risky = {n for n, t in reg.tools.items() if t.risky}
    assert risky == {"edit_file", "write_file", "run_tests", "run_command"}
    assert set(reg.without_risky().names()) == set(reg.names()) - risky
