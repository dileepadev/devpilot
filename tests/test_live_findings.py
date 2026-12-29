"""Problems found by running devpilot against real services (#18), with the real answers cut down."""

import json

import pytest
from conftest import FakeTransport

from devpilot.approval import Approver
from devpilot.config import Integrations
from devpilot.http import HttpClient, HttpError, Response, raise_for_status
from devpilot.llm import AnthropicClient, LLMError, OpenAICompatibleClient, _model_ids
from devpilot.tools import ToolError
from devpilot.tools.deploy import GitHubCITools, VercelTools
from devpilot.tools.repo import RepoTools

MESSAGE = "chore(deps-dev): Bump typescript from 5.9.3 to 7.1.2 in /web\n\nBumps [typescript](https://example.com).\n"


def test_a_vercel_deployment_with_a_long_commit_message_stays_on_one_line():
    http = HttpClient(FakeTransport({"/v7/deployments": {"deployments": [
        {"uid": "dpl_1", "name": "web", "state": "ERROR", "url": "web.vercel.app",
         "meta": {"githubCommitMessage": MESSAGE, "githubCommitSha": "16c1d46fd8", "githubCommitRef": "deps"}}]}}))
    out = VercelTools(Integrations(vercel_token="t" * 20), http).list_deployments()
    assert out.count("\n") == 0 and "Bump typescript" in out and out.endswith("branch deps")


def test_a_run_with_a_long_commit_message_stays_on_one_line(repo):
    http = HttpClient(FakeTransport({"/actions/runs": {"workflow_runs": [
        {"id": 1, "name": "CI", "head_commit": {"message": MESSAGE}}, {"id": 2, "name": "CI", "head_commit": None}]}}))
    out = GitHubCITools(Integrations(github_token="g" * 20), http, repo).recent_runs("a/b")
    assert out.count("\n") == 1


def test_an_empty_list_names_the_filter_that_may_be_why(repo):
    # A small model looked only at main, saw "No workflow runs found." and reported that everything was healthy.
    github = GitHubCITools(Integrations(github_token="g" * 20), HttpClient(FakeTransport({"/actions/runs": {}})), repo)
    assert github.recent_runs("a/b", branch="main", status="failure") == (
        "No workflow runs found with branch main, status failure. There can be others: try again without that filter.")
    assert github.recent_runs("a/b") == "No workflow runs found."


def test_gemini_wraps_its_errors_in_a_list():
    body = json.dumps([{"error": {"code": 400, "message": "Please pass a valid API key", "status": "INVALID_ARGUMENT"}}])
    with pytest.raises(HttpError, match="^HTTP 400: Please pass a valid API key$"):
        raise_for_status(Response(400, {}, body))


CODE = 'def total(items, discount=0):\n    """After a discount."""\n\n    return sum(items) - discount\n\n\nclass A:\n    x = 1\n\n\nclass B:\n    x = 1\n'


def edit(repo, ui, old, new):
    (repo / "cart.py").write_text(CODE)
    RepoTools(repo, Approver("auto", ui)).edit_file("cart.py", old, new)
    return (repo / "cart.py").read_text()


def test_line_numbers_cannot_be_taken_for_indentation(repo, ui):
    (repo / "cart.py").write_text(CODE)
    assert "1|def total" in RepoTools(repo, Approver("deny", ui)).read_file("cart.py")


@pytest.mark.parametrize("pad", ["    ", "  ", "\t"])
def test_an_edit_with_extra_indentation_on_every_line_applies(repo, ui, pad):
    # What a small model sent, again and again, in a real `devpilot fix`.
    old = f'{pad}def total(items, discount=0):\n{pad}    """After a discount."""\n\n{pad}    return sum(items) - discount'
    new = old.replace("- discount", "* (100 - discount) / 100")
    assert edit(repo, ui, old, new) == CODE.replace("- discount\n", "* (100 - discount) / 100\n")


def test_an_edit_with_missing_indentation_applies(repo, ui):
    out = edit(repo, ui, "return sum(items) - discount", "return sum(items)")
    assert "    return sum(items)\n" in out
    out = edit(repo, ui, '"""After a discount."""\n\nreturn sum(items) - discount', '"""New."""\nreturn 1')
    assert '\n    """New."""\n    return 1\n' in out


@pytest.mark.parametrize("old, new", [
    ("        x = 1", "        x = 2"),  # fits in two places
    ('  def total(items, discount=0):\n      """After a discount."""\n\n    return sum(items) - discount', "  pass"),  # uneven
    ("  def total(items, discount=0):", "pass"),  # the new text doesn't have the extra spaces
    ("def  total(items, discount=0):", "pass"),  # differs inside the line
])
def test_an_edit_that_is_unclear_is_still_refused(repo, ui, old, new):
    with pytest.raises(ToolError):
        edit(repo, ui, old, new)
    assert (repo / "cart.py").read_text() == CODE


def limited(message, client=OpenAICompatibleClient, headers=None, on_text=None):
    """A client whose first answer is a rate limit, with what it waited for and what it said."""
    ok = {"choices": [{"message": {"content": "ok"}}], "content": [{"type": "text", "text": "ok"}]}
    answers = [Response(429, headers or {}, json.dumps([{"error": {"code": 429, "message": message}}])),
               Response(200, {}, json.dumps(ok))]
    sent, waits, said = [], [], []
    c = client("https://llm.example.com/v1", "m", "k" * 20, sleep=waits.append, on_text=on_text,
               http=HttpClient(lambda r: (sent.append(r), answers[min(len(sent), 2) - 1])[1]))
    c.on_wait = said.append
    return c, sent, waits, said


@pytest.mark.parametrize("client", [OpenAICompatibleClient, AnthropicClient])
@pytest.mark.parametrize("message, seconds", [
    ("Limit per minute exceeded. Please retry in 52.391029341s.", 53.4), ("Please try again in 1m2s.", 63),
    ("Please try again in 120ms.", 1.12), ("Please try again in 1m 2.5s.", 63.5),
    ("Try again in 20 seconds.", 21), ("Try again in 1min", 61),
])
def test_waits_as_long_as_the_message_asks(client, message, seconds):
    c, sent, waits, said = limited(message, client)
    assert c.chat([{"role": "user", "content": "hi"}]).content == "ok"
    assert waits == [pytest.approx(seconds, abs=0.1)] and len(sent) == 2
    assert bool(said) == (seconds >= 5) and all("Trying again in" in s for s in said)


@pytest.mark.parametrize("on_text", [None, lambda _: None])
@pytest.mark.parametrize("message, headers", [
    ("Limit per day exceeded. Please retry in 22h23m33.28s.", {}), ("Slow down.", {"retry-after": "3600"}),
    ("Try again in 6 minutes.", {}),
])
def test_a_daily_limit_stops_at_once_with_the_message(message, headers, on_text):
    c, sent, waits, _ = limited(message, headers=headers, on_text=on_text)
    with pytest.raises(LLMError, match=message[:12]):
        c.chat([{"role": "user", "content": "hi"}])
    assert len(sent) == 1 and not waits


def test_gemini_model_names_match_the_ones_you_choose():
    assert _model_ids({"data": [{"id": "models/gemini-3.8-flash"}, {"id": "openai/gpt-oss-120b"}]}) == [
        "gemini-3.8-flash", "openai/gpt-oss-120b"]
