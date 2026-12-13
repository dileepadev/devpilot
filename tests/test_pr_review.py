"""devpilot pr: read a pull request, its diff and its checks; posting the review needs a person's yes."""

import json
import subprocess

import pytest

from devpilot.cli import main
from devpilot.config import Integrations
from devpilot.http import HttpClient, Response
from devpilot.tools import Registry, ToolError
from devpilot.tools.deploy import GitHubCITools

from conftest import FakeModel, FakeTransport, call, say

TOKEN = "ghp_testtoken1234567890abcdefghijklmnop"
GH = Integrations(github_token=TOKEN)

PR = {"number": 7, "title": "Fix the adder", "state": "open", "draft": False, "merged": False,
      "user": {"login": "octocat"}, "head": {"ref": "fix-add", "sha": "abcdef1234567"},
      "base": {"ref": "main"}, "commits": 1, "changed_files": 1, "additions": 1, "deletions": 1,
      "mergeable_state": "clean", "body": "Makes add() add."}
FILES = [{"filename": "app/mathx.py", "status": "modified", "additions": 1, "deletions": 1,
          "patch": "@@ -1,2 +1,2 @@\n def add(a, b):\n-    return a - b\n+    return a + b"},
         {"filename": "logo.png", "status": "added", "additions": 0, "deletions": 0}]
CHECKS = {"check_runs": [
    {"name": "test (3.12)", "status": "completed", "conclusion": "failure", "output": {"title": "1 test failed"}},
    {"name": "lint", "status": "completed", "conclusion": "success", "output": {"title": "ok"}},
    {"name": "build", "status": "in_progress", "conclusion": None}]}
STATUS = {"statuses": [{"context": "vercel", "state": "failure", "description": "Build failed"}]}


def routes(extra=None):
    t = FakeTransport({
        "/pulls/7/files": FILES,
        "/pulls/7/reviews": {"html_url": "https://github.com/octo/app/pull/7#pullrequestreview-1"},
        "/commits/abcdef1234567/check-runs": CHECKS,
        "/commits/abcdef1234567/status": STATUS,
        "/pulls/7": PR,
    })
    for k, v in (extra or {}).items():
        t.add(k, v)
    return t


def test_pull_request_shows_summary_and_checks(tmp_path):
    t = routes()
    out = GitHubCITools(GH, HttpClient(t), tmp_path).pull_request(7, "octo/app")
    assert "PR #7: Fix the adder" in out and "fix-add -> main @ abcdef1" in out and "by octocat" in out
    assert "Makes add() add." in out
    assert "test (3.12): failure (1 test failed)" in out and "lint: success" in out and "(ok)" not in out
    assert "build: in_progress" in out and "vercel: failure (Build failed)" in out
    assert t.requests[0].url == "https://api.github.com/repos/octo/app/pulls/7"
    assert all(r.method == "GET" and r.headers["Authorization"] == f"Bearer {TOKEN}" for r in t.requests)


def test_pull_files_lists_diffs_and_cuts_long_ones(tmp_path):
    long = {"filename": "big.py", "status": "modified", "additions": 300, "deletions": 0,
            "patch": "\n".join(f"+line {i}" for i in range(300))}
    t = routes({"/pulls/7/files": FILES + [long]})
    out = GitHubCITools(GH, HttpClient(t), tmp_path).pull_files(7, "octo/app", max_patch_lines=50)
    assert "3 changed files" in out and "- app/mathx.py (modified, +1 -1)" in out
    assert "+    return a + b" in out and "logo.png\n(no text diff" in out
    assert "+line 49" in out and "+line 50" not in out and "250 more lines" in out


def test_pr_tools_are_read_only_and_registered(tmp_path):
    reg = Registry()
    GitHubCITools(GH, HttpClient(routes()), tmp_path).register(reg)
    assert {"gh_pull_request", "gh_pull_files"} <= set(reg.names())
    assert not any(reg.tools[n].risky for n in ("gh_pull_request", "gh_pull_files"))
    assert "post_review" not in " ".join(reg.names())  # the model can never post


def test_post_review_sends_a_comment_review(tmp_path):
    t = routes()
    url = GitHubCITools(GH, HttpClient(t), tmp_path).post_review(7, "Looks good.", "octo/app")
    req = t.requests[-1]
    assert req.method == "POST" and req.url.endswith("/repos/octo/app/pulls/7/reviews")
    assert json.loads(req.body) == {"body": "Looks good.", "event": "COMMENT"}
    assert url.endswith("pullrequestreview-1")


def test_post_review_error_becomes_tool_error(tmp_path):
    t = routes({"/pulls/7/reviews": Response(422, {}, json.dumps({"message": "Unprocessable"}))})
    with pytest.raises(ToolError, match="422"):
        GitHubCITools(GH, HttpClient(t), tmp_path).post_review(7, "x", "octo/app")


# --------------------------------------------------------------- CLI
def run_pr(repo, ui, argv, script, transport, answers=None, interactive=False, env=None):
    model = FakeModel(script)
    answers = list(answers or [])
    env = env if env is not None else {"DEVPILOT_PROVIDER": "ollama", "GITHUB_TOKEN": TOKEN}
    code = main(["pr", *argv, "-C", str(repo)], model=model, ui=ui, env=env, http=HttpClient(transport),
                input_fn=lambda _: answers.pop(0) if answers else "n", interactive=interactive)
    return code, model


def with_origin(repo):
    subprocess.run(["git", "remote", "add", "origin", "https://github.com/octo/app.git"], cwd=repo, check=True)
    return repo


def test_pr_command_reviews_read_only(repo, ui):
    t = routes()
    code, model = run_pr(with_origin(repo), ui, ["7"], [say("Verdict: ready to merge.")], t)
    assert code == 0 and "ready to merge" in ui.out.getvalue()
    prompt = model.calls[0]["messages"][-1]["content"]
    assert "PR #7: Fix the adder" in prompt and "+    return a + b" in prompt and "test (3.12): failure" in prompt
    names = model.tool_names()
    assert "gh_pull_files" in names and "ci_failed_jobs" in names
    assert "edit_file" not in names and "run_command" not in names and "write_file" not in names
    assert "read-only run" in model.calls[0]["messages"][0]["content"]
    assert not any(r.method == "POST" for r in t.requests)


def test_pr_command_can_read_more_with_tools(repo, ui):
    t = routes()
    code, model = run_pr(repo, ui, ["7", "--github-repo", "octo/app"],
                         [call("gh_pull_request", number=7, repo="octo/app"), say("Done.")], t)
    assert code == 0
    tool_msg = [m for m in model.calls[1]["messages"] if m["role"] == "tool"][0]
    assert "Fix the adder" in tool_msg["content"]


def test_pr_needs_a_github_token(repo, ui):
    code, model = run_pr(repo, ui, ["7"], [say("x")], routes(), env={"DEVPILOT_PROVIDER": "ollama"})
    assert code == 2 and "GITHUB_TOKEN" in ui.err.getvalue() and not model.calls


def test_pr_reports_github_errors(repo, ui):
    t = routes({"/pulls/7": Response(404, {}, json.dumps({"message": "Not Found"}))})
    code, model = run_pr(repo, ui, ["7", "--github-repo", "octo/app"], [say("x")], t)
    assert code == 1 and "404" in ui.err.getvalue() and not model.calls


def test_pr_secrets_in_the_diff_are_masked_before_the_model(repo, ui):
    leaked = dict(FILES[0], patch="+API_KEY = 'sk-proj-abcdefghijklmnopqrstuvwxyz0123456789'")
    t = routes({"/pulls/7/files": [leaked]})
    code, model = run_pr(repo, ui, ["7", "--github-repo", "octo/app"], [say("ok")], t)
    prompt = model.calls[0]["messages"][-1]["content"]
    assert code == 0 and "sk-proj-abcdefghijklmnop" not in prompt and "[REDACTED]" in prompt


def test_pr_post_asks_and_posts_on_yes(repo, ui):
    t = routes()
    code, _ = run_pr(repo, ui, ["7", "--github-repo", "octo/app", "--post"], [say("Needs a test.")], t,
                     answers=["y"], interactive=True)
    assert code == 0
    post = [r for r in t.requests if r.method == "POST"]
    assert len(post) == 1
    body = json.loads(post[0].body)["body"]
    assert body.startswith("Needs a test.") and "written by devpilot" in body
    assert "DANGEROUS" in ui.err.getvalue() and "post this review" in ui.err.getvalue()
    assert "pullrequestreview-1" in ui.out.getvalue()


def test_pr_post_declined_posts_nothing(repo, ui):
    t = routes()
    code, _ = run_pr(repo, ui, ["7", "--github-repo", "octo/app", "--post"], [say("Needs a test.")], t,
                     answers=["n", ""], interactive=True)
    assert code == 1 and not any(r.method == "POST" for r in t.requests)


def test_pr_post_with_yes_still_asks_and_refuses_without_a_person(repo, ui):
    t = routes()
    code, _ = run_pr(repo, ui, ["7", "--github-repo", "octo/app", "--post", "--yes"], [say("Fine.")], t,
                     interactive=False)
    assert code == 1 and not any(r.method == "POST" for r in t.requests)
    assert "refused" in ui.err.getvalue()


def test_pr_post_masks_secrets_in_the_review(repo, ui):
    t = routes()
    review = f"The token {TOKEN} is hardcoded."
    run_pr(repo, ui, ["7", "--github-repo", "octo/app", "--post"], [say(review)], t, answers=["y"],
           interactive=True)
    body = json.loads([r for r in t.requests if r.method == "POST"][0].body)["body"]
    assert TOKEN not in body and "[REDACTED]" in body
