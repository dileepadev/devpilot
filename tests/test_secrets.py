"""Secrets stay out of the model's context: search, diffs, project notes and redaction.

Token-shaped values are built at run time, so no file in the repository looks like it holds one.
"""

import shutil
import subprocess
import time

import pytest

from devpilot.approval import Approver
from devpilot.cli import main
from devpilot.config import load_config
from devpilot.http import HttpClient
from devpilot.prompts import load_notes
from devpilot.tools import ToolError, redact
from devpilot.tools.deploy import GitHubCITools
from devpilot.tools.repo import RepoTools, is_secret_file

from conftest import FakeModel, FakeTransport, call, say

VALUE = "super-secret-value"  # what the repo fixture keeps in .env


@pytest.fixture(params=["ripgrep", "python"])
def tools(request, repo, ui, monkeypatch):
    """RepoTools with ripgrep, and with the fallback for machines that don't have it."""
    if request.param == "python":
        monkeypatch.setattr("devpilot.tools.repo.shutil.which", lambda name: None)
    elif not shutil.which("rg"):
        pytest.skip("ripgrep is not installed")
    return RepoTools(repo, Approver("deny", ui, interactive=False))


# ---------------------------------------------------------------- search
def test_search_refuses_a_secret_file(tools):
    with pytest.raises(ToolError, match="secrets"):
        tools.search_code("SECRET", path=".env")


@pytest.mark.parametrize("glob", [".env*", "*", ".*", "**/.env"])
def test_search_glob_cannot_bring_a_secret_file_back(tools, glob):
    assert VALUE not in tools.search_code("SECRET", glob=glob)


def test_search_does_not_follow_links(tools, repo):
    (repo.parent / "outside.txt").write_text("needle outside\n")
    (repo / "link.txt").symlink_to(repo.parent / "outside.txt")
    (repo / "settings.txt").symlink_to(repo / ".env")
    assert "needle" not in tools.search_code("needle outside").replace("'needle outside'", "")
    assert VALUE not in tools.search_code("SECRET")


def test_search_in_one_file(tools):
    assert "def greet" in tools.search_code("greet", path="app/mathx.py")


# ----------------------------------------------------------- secret files
@pytest.mark.parametrize("name, secret", [
    (".ENV", True), (".Env.Local", True), (".envrc", True), (".env-prod", True), (".git-credentials", True),
    ("SERVER.PEM", True), (".env.example", False), ("environment.py", False),
])
def test_secret_file_names(tmp_path, name, secret):
    assert is_secret_file(tmp_path / name) is secret


def test_secret_name_that_links_to_another_file(repo, ui):
    (repo / "dev-settings.txt").write_text("X=1\n")
    (repo / ".env.local").symlink_to(repo / "dev-settings.txt")
    with pytest.raises(ToolError, match="secrets"):
        RepoTools(repo, Approver("deny", ui)).read_file(".env.local")


# ----------------------------------------------------------------- diffs
def ask(repo, ui, argv, script, env=None):
    model = FakeModel(script)
    code = main([*argv, "-C", str(repo)], model=model, ui=ui, interactive=False,
                env={"DEVPILOT_PROVIDER": "ollama", **(env or {})})
    return code, model


def test_review_masks_secrets_in_the_diff(repo, ui):
    key, token = "groq-key-" + "9" * 12, "ghp_" + "a1" * 18
    (repo / "app/mathx.py").write_text(f"KEY = '{key}'\nHEADERS = '{token}'\n")
    _, model = ask(repo, ui, ["review"], [say("ok")], env={"GROQ_API_KEY": key})
    prompt = model.calls[0]["messages"][-1]["content"]
    assert key not in prompt and token not in prompt and "[REDACTED]" in prompt


@pytest.mark.parametrize("argv", [["review", "--staged"], ["commit"]])
def test_diffs_leave_secret_files_out_but_name_them(repo, ui, argv):
    (repo / "app/mathx.py").write_text("def add(a, b):\n    return a + b\n")
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    subprocess.run(["git", "add", "-f", ".env"], cwd=repo, check=True)
    code, model = ask(repo, ui, argv, [say("ok")])
    prompt = model.calls[0]["messages"][-1]["content"]
    assert code == 0 and "+    return a + b" in prompt
    assert VALUE not in prompt and "SECRET_KEY" not in prompt and "not shown: .env" in prompt


def test_only_a_secret_file_staged_is_still_reviewed(repo, ui):
    subprocess.run(["git", "add", "-f", ".env"], cwd=repo, check=True)
    code, model = ask(repo, ui, ["review", "--staged"], [say("Don't commit .env.")])
    prompt = model.calls[0]["messages"][-1]["content"]
    assert code == 0 and "not shown: .env" in prompt and VALUE not in prompt


def test_pull_request_patch_of_a_secret_file_is_not_shown(repo):
    t = FakeTransport({"/pulls/7/files": [
        {"filename": "config/.env.production", "status": "added", "additions": 1, "deletions": 0, "patch": f"+A={VALUE}"},
        {"filename": "app.py", "status": "modified", "additions": 1, "deletions": 0, "patch": "+x = 1"}]})
    cfg = load_config(repo=repo, provider="ollama", env={"GITHUB_TOKEN": "t" * 12})
    out = GitHubCITools(cfg.integrations, HttpClient(t), repo).pull_files(7, "o/r")
    assert VALUE not in out and "config/.env.production" in out and "+x = 1" in out


# ----------------------------------------------------------------- notes
def test_notes_that_link_out_of_the_repository_are_ignored(repo):
    (repo.parent / "outside.txt").write_text("private text\n")
    (repo / ".devpilot.md").symlink_to(repo.parent / "outside.txt")
    (repo / "AGENTS.md").symlink_to(repo / ".env")
    assert load_notes(repo) == ""
    (repo / "docs.md").write_text("Use tabs.")
    (repo / "CLAUDE.md").symlink_to(repo / "docs.md")
    assert "Use tabs." in load_notes(repo)


# ------------------------------------------------------------- redaction
@pytest.mark.parametrize("text, secret", [
    ("DB_PASSWORD=hunter2hunter2", "hunter2hunter2"),
    ("+export STRIPE_SECRET_KEY=abc123def456", "abc123def456"),
    ("-JWT_SECRET='abc123def456'", "abc123def456"),
    ('{"password": "hunter2hunter2"}', "hunter2hunter2"),
    ("{'db_password': 'hunter2hunter2'}", "hunter2hunter2"),
    ('const stripeSecretKey = "abc123def456"', "abc123def456"),
    ("postgres://app:hunter2@db.example.com/app", "hunter2"),
    ("mysql://app:%40hunter2@db/app", "hunter2"),
    ("origin https://x-access-token:abc123@github.com/o/r.git", "abc123"),
])
def test_named_secrets_are_masked(text, secret):
    out = redact(text)
    assert secret not in out and "[REDACTED]" in out


@pytest.mark.parametrize("prefix, body", [
    ("sk-", "a1" * 12), ("csk-", "a1" * 12), ("sk_" + "live_", "a1" * 12), ("whsec_", "a1" * 12), ("ghp_", "a1" * 18),
    ("glpat-", "a1" * 12), ("AIza", "a1" * 18), ("gsk_", "a1" * 20), ("hf_", "aB" * 17), ("fw_", "a1" * 12),
    ("xai-", "a1" * 20), ("sbp_", "a1" * 20), ("sb_secret_", "a1" * 12), ("nfp_", "a1" * 18), ("sntrys_", "a1" * 20),
    ("vcp_", "a1" * 14), ("AKIA", "A1" * 8), ("xoxb-", "1a" * 12), ("npm_", "a1" * 18),
])
def test_token_shapes_are_masked(prefix, body):
    assert redact(f"value {prefix}{body} end") == "value [REDACTED] end"


@pytest.mark.parametrize("line", ["{}", "+{}", "-{}", "   12  {}"])  # a file, a diff, read_file's line numbers
def test_private_keys_are_masked(line):
    begin, end = "-----BEGIN RSA " + "PRIVATE KEY-----", "-----END RSA " + "PRIVATE KEY-----"
    body = ["MIIEowIBAAKCAQEA" + "x7Kq" * 12, "Zt9+/abc" + "Qw3r" * 14]
    out = redact("\n".join(line.format(x) for x in [begin, *body, end, "after = 1"]))
    assert "x7Kq" not in out and "Qw3r" not in out and "after = 1" in out


@pytest.mark.parametrize("text", [
    "token_limit = 100000", "MAX_TOKENS=4096000", "GITHUB_TOKEN=${{ secrets.GITHUB_TOKEN }}", "DB_PASSWORD=$(cat pw)",
    'if "-----BEGIN PRIVATE KEY-----" in text:\n    return True', "http://localhost:3000/a@b",
    "postgres://${USER}:${PASS}@db/app", '{"tokenizer": "cl100k_base"}', "def reset_password(user):",
    '"password": "Password is required"',
])
def test_ordinary_code_is_left_alone(text):
    assert redact(text) == text


def test_redaction_is_fast_on_long_lines():
    start = time.perf_counter()
    for piece in ("a", "a-", "token", "SECRET_", "://a:", "A1+/", "-----BEGIN PRIVATE KEY-----", "1 ", "sk-", "password "):
        redact((piece * 60_000)[:60_000])
    assert time.perf_counter() - start < 5


def test_every_key_that_is_set_is_masked(repo, ui):
    """Not only the key in use: another provider's key can turn up in a log or a config file too."""
    env = {"GEMINI_API_KEY": "gemini-" + "1" * 12, "GROQ_API_KEY": "other-" + "2" * 12, "GITHUB_TOKEN": "first-" + "3" * 12,
           "GH_TOKEN": "second-" + "4" * 12, "DEVPILOT_PROVIDER": "gemini"}
    (repo / "app/log.txt").write_text(" | ".join(env.values()))
    _, model = ask(repo, ui, ["ask", "x"], [call("read_file", path="app/log.txt"), say("ok")], env=env)
    seen = model.calls[1]["messages"][-1]["content"]
    assert not [k for k, v in env.items() if k != "DEVPILOT_PROVIDER" and v in seen]


# ---------------------------------------------------------------- git history
OLD = "correct horse battery"  # no known shape, so redaction alone would not mask it


@pytest.fixture
def history(repo, ui):
    """A repository that committed secret files and removed them later. Returns its git tool and the .env's hash."""
    def git(*args):
        return subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, text=True).stdout.strip()

    (repo / ".env").write_text(f"PLAIN={OLD}\n")
    (repo / "my server.pem").write_text(f"{OLD}\n")
    (repo / "caf\u00e9.key").write_text(f"{OLD}\n")
    (repo / "app" / "new.py").write_text("horses = 1\n")
    git("add", "-f", ".")
    git("commit", "-q", "-m", "with secrets")
    git("tag", "leak")
    blob = git("rev-parse", "leak:.env")
    git("tag", "blobtag", blob)
    git("rm", "-q", "--cached", ".env", "my server.pem", "caf\u00e9.key")
    for name in (".env", "my server.pem", "caf\u00e9.key"):
        (repo / name).unlink()
    git("commit", "-q", "-m", "without secrets")
    return RepoTools(repo, Approver("deny", ui, interactive=False)), blob


@pytest.mark.parametrize("args", [
    "show leak:.env", "show leak:./.env", "show 'leak:my server.pem'", "rev-parse leak:.env",
    "diff leak:.env HEAD:app/new.py", "diff HEAD:app/new.py..leak:.env",
    "show leak", "show HEAD", "show leak --color=always", "show leak --no-prefix --word-diff", "show leak -- .env",
    "log -p", "log -p --graph --all", "log -p -z", "log -L1,1:.env leak", "diff leak HEAD", "diff leak~1 leak -U0",
    "grep horse leak", "grep -h horse leak", "grep -c horse leak", "grep horse BLOB", "grep horse leak -- .env",
    "blame leak -- .env", "blame leak .env",
    "show BLOB", "show SHORT", "diff BLOB leak:app/new.py", "diff BLOB..leak:app/new.py", "show blobtag",
    "tag --format=%(raw)",
    "log -p --line-prefix=x", "diff --check leak~1 leak", "log -p --ext-diff", "grep --no-name-only -h horse leak",
])
def test_git_never_shows_a_committed_secret(history, args):
    tools, blob = history
    with pytest.raises(ToolError) as e:
        tools.git(args.replace("BLOB", blob).replace("SHORT", blob[:8]))
    assert "horse battery" not in str(e.value)


def test_git_says_how_to_leave_secret_files_out(history):
    tools, _ = history
    with pytest.raises(ToolError, match="Leave them out: add") as e:
        tools.git("show leak")
    out = tools.git("show leak " + str(e.value).split("add ")[-1])
    assert "horses = 1" in out and OLD not in out


@pytest.mark.parametrize("args", [
    "show leak~1", "show leak:app/new.py", "log --oneline --all", "log --stat", "log -n 1000", "diff --stat leak~1 leak",
    "diff leak~1 leak -- app/new.py", "log -p -- app/new.py", "grep horse leak -- app", "grep horses", "show leak~1:.env.example",
    "log --oneline -- .env", "blame app/new.py", "status",
])
def test_git_history_without_secrets_still_reads(history, args):
    tools, _ = history
    out = tools.git(args)
    assert out.startswith("exit code 0") and OLD not in out


def test_git_ignores_a_diff_program_from_the_config(history, repo):
    tools, _ = history
    subprocess.run(["git", "config", "diff.external", "cat"], cwd=repo, check=True)  # prints files without a header
    with pytest.raises(ToolError, match="secrets"):
        tools.git("diff leak~1 leak")


def test_a_number_is_not_taken_for_a_hash(history, monkeypatch):
    tools, _ = history
    monkeypatch.setattr(tools, "_git_quiet", lambda *a: "blob")  # as in a big repository, where "1000" can match one
    assert tools.git("log -n 1000 --oneline").startswith("exit code 0")
