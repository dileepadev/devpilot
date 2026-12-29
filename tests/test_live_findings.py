"""Problems found by running devpilot against real services (#18), with the real answers cut down."""

import json

import pytest
from conftest import FakeTransport

from devpilot.config import Integrations
from devpilot.http import HttpClient, HttpError, Response, raise_for_status
from devpilot.tools.deploy import GitHubCITools, VercelTools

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
