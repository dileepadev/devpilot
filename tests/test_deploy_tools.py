import subprocess
from datetime import datetime, timezone
from urllib.parse import parse_qs, urlsplit

import pytest

from devpilot.config import Integrations
from devpilot.http import HttpClient, Response
from devpilot.tools import Registry, ToolError
from devpilot.tools.deploy import (GitHubCITools, SupabaseTools, VercelTools, detect_github_repo,
                                   register_deploy_tools)

from conftest import FakeTransport

INTEG = Integrations(vercel_token="vtok_123456789", vercel_team_id="team_1", vercel_project="web",
                     supabase_token="sbp_token_123456789", supabase_project_ref="abcd1234",
                     github_token="ghtoken_123456789")


def qs(req):
    return {k: v[0] for k, v in parse_qs(urlsplit(req.url).query).items()}


# ---------------------------------------------------------------- Vercel
def test_vercel_list_deployments_formats_and_scopes_team():
    t = FakeTransport({"/v7/deployments": {"deployments": [{
        "uid": "dpl_1", "state": "ERROR", "target": "production", "created": 1765600000000, "name": "web",
        "url": "web-abc.vercel.app", "meta": {"githubCommitSha": "abcdef123", "githubCommitMessage": "Add chat",
                                              "githubCommitRef": "main"}}]}})
    out = VercelTools(INTEG, HttpClient(t)).list_deployments(state="error")
    assert "dpl_1 | ERROR | production" in out
    assert 'commit abcdef1 "Add chat"' in out and "branch main" in out
    params = qs(t.requests[0])
    assert params["teamId"] == "team_1" and params["projectId"] == "web" and params["state"] == "ERROR"
    assert t.requests[0].headers["Authorization"] == "Bearer vtok_123456789"


def test_vercel_build_logs_errors_only_in_order():
    events = [  # API returns newest first when direction=backward
        {"type": "stderr", "payload": {"text": "Error: Cannot find module 'zod'"}},
        {"type": "stdout", "payload": {"text": "Compiling..."}},
        {"type": "command", "payload": {"text": "npm run build"}},
    ]
    t = FakeTransport({"/v3/deployments/dpl_1/events": events})
    tools = VercelTools(INTEG, HttpClient(t))
    full = tools.build_logs("dpl_1")
    assert full.index("npm run build") < full.index("Compiling") < full.index("Cannot find module")
    errs = tools.build_logs("https://dpl_1", errors_only=True)
    assert "Cannot find module" in errs and "Compiling" not in errs


def test_vercel_runtime_logs_filters_errors():
    lines = "\n".join([
        '{"level":"info","message":"GET / 200","timestampInMs":1765600000000}',
        '{"level":"error","message":"TypeError: x is undefined","requestPath":"/api/chat",'
        '"responseStatusCode":500,"timestampInMs":1765600001000}',
    ])
    t = FakeTransport({"/runtime-logs": lines})
    out = VercelTools(INTEG, HttpClient(t)).runtime_logs("dpl_1")
    assert "TypeError" in out and "/api/chat" in out and "GET / 200" not in out


def test_vercel_auth_error_gives_hint():
    t = FakeTransport({"/v7/deployments": Response(403, {}, '{"error":{"message":"Not authorized"}}')})
    with pytest.raises(ToolError, match="VERCEL_TOKEN"):
        VercelTools(INTEG, HttpClient(t)).list_deployments()


# -------------------------------------------------------------- Supabase
NOW = datetime(2026, 12, 13, 8, 0, tzinfo=timezone.utc)


def test_supabase_logs_query_and_window():
    t = FakeTransport({"/analytics/endpoints/logs?": {"result": [
        {"timestamp": 1765612800000000, "event_message": "ERROR: permission denied for table profiles"}]}})
    out = SupabaseTools(INTEG, HttpClient(t), now=lambda: NOW).logs("postgres_logs", minutes=30)
    assert "permission denied" in out and "2025-12-13 08:00:00 UTC" in out
    p = qs(t.requests[0])
    assert "from logs where source = 'postgres_logs'" in p["sql"]
    assert p["iso_timestamp_start"] == "2026-12-13T07:30:00Z" and p["iso_timestamp_end"] == "2026-12-13T08:00:00Z"
    assert "/v1/projects/abcd1234/" in t.requests[0].url


def test_supabase_log_query_error_is_reported_after_one_request():
    t = FakeTransport({"/analytics/endpoints/logs?": {"result": [], "error": {"message": "Unknown column nope"}}})
    with pytest.raises(ToolError, match="Unknown column nope"):
        SupabaseTools(INTEG, HttpClient(t), now=lambda: NOW).logs("postgres_logs")
    assert len(t.requests) == 1  # one ClickHouse engine now: there is no older dialect to try


def test_supabase_finds_postgres_errors_by_severity():
    """Postgres logs "relation x does not exist" without the word error."""
    assert "log_attributes['parsed.error_severity'] in ('ERROR'" in SupabaseTools.build_sql("postgres_logs", True, None, 10)
    assert "parsed.error_severity" not in SupabaseTools.build_sql("postgres_logs", False, None, 10)
    assert "parsed.error_severity" not in SupabaseTools.build_sql("auth_logs", True, None, 10)


@pytest.mark.parametrize("wrap", [lambda p: {"projects": p, "pagination": {}}, lambda p: p])
def test_vercel_lists_projects_in_both_documented_shapes(wrap):
    t = FakeTransport({"/v10/projects": wrap([{"name": "shop", "id": "prj_1", "framework": "nextjs"}])})
    assert "shop (id prj_1, framework nextjs)" in VercelTools(INTEG, HttpClient(t)).list_projects()


def test_supabase_sql_builder_escapes_and_validates():
    sql = SupabaseTools.build_sql("edge_logs", True, "it's", 500)
    assert "it\\'s" in sql and "limit 200" in sql and "response.status_code" in sql
    with pytest.raises(ToolError):
        SupabaseTools.build_sql("drop_table", False, None, 10)


def test_supabase_logs_sql_is_select_only():
    tools = SupabaseTools(INTEG, HttpClient(FakeTransport()), now=lambda: NOW)
    with pytest.raises(ToolError):
        tools.logs_sql("delete from logs")


def test_supabase_health():
    t = FakeTransport({
        "/health": [{"name": "db", "status": "ACTIVE_HEALTHY", "healthy": True},
                    {"name": "auth", "status": "UNHEALTHY", "healthy": False, "error": "timeout"}],
        "/v1/projects/abcd1234": {"name": "shop", "status": "ACTIVE_HEALTHY", "region": "ap-south-1"},
    })
    out = SupabaseTools(INTEG, HttpClient(t)).health()
    assert "shop" in out and "db: ACTIVE_HEALTHY" in out and "auth: UNHEALTHY (timeout)" in out
    assert qs(t.requests[0]) and t.requests[0].url.count("services=") == 6


# ---------------------------------------------------------------- GitHub
def test_github_failed_jobs_reads_log_without_forwarding_token(tmp_path):
    t = FakeTransport({
        "/runs/42/jobs": {"jobs": [
            {"id": 7, "name": "test", "conclusion": "failure",
             "steps": [{"name": "Run pytest", "conclusion": "failure"}]},
            {"id": 8, "name": "lint", "conclusion": "success", "steps": []}]},
        "/jobs/7/logs": Response(302, {"location": "https://logs.example.com/job7.txt"}, ""),
        "logs.example.com": "2026-12-13T07:00:00.000Z setup\n2026-12-13T07:00:01.000Z E   AssertionError: 1 != 2\n"
                            "2026-12-13T07:00:02.000Z ##[error]Process completed with exit code 1.",
    })
    out = GitHubCITools(INTEG, HttpClient(t), tmp_path).failed_jobs(42, repo="me/app")
    assert "Job 'test' failure" in out and "Run pytest" in out and "AssertionError" in out
    assert "lint" not in out
    log_req = [r for r in t.requests if urlsplit(r.url).hostname == "logs.example.com"][0]
    assert "Authorization" not in log_req.headers
    assert [r for r in t.requests if "/jobs/7/logs" in r.url][0].follow_redirects is False


def test_detect_github_repo(repo):
    subprocess.run(["git", "remote", "add", "origin", "git@github.com:octo/hello-world.git"], cwd=repo, check=True)
    assert detect_github_repo(repo) == "octo/hello-world"


@pytest.mark.parametrize("url, expected", [
    ("git@github.com:vercel/next.js.git", "vercel/next.js"), ("https://github.com/octo/octo.github.io", "octo/octo.github.io"),
    ("https://github.com/octo/app/", "octo/app"), ("ssh://git@github.com/octo/app.git", "octo/app"),
    ("https://gitlab.com/octo/app.git", None),
])
def test_detect_github_repo_from_any_remote_url(repo, url, expected):
    subprocess.run(["git", "remote", "add", "origin", url], cwd=repo, check=True)
    assert detect_github_repo(repo) == expected


def test_register_only_configured_integrations(tmp_path):
    reg = Registry()
    names = register_deploy_tools(reg, Integrations(vercel_token="x" * 10), HttpClient(FakeTransport()), tmp_path)
    assert names == ["Vercel"]
    assert all(n.startswith("vercel_") for n in reg.names())
    reg2 = Registry()
    assert register_deploy_tools(reg2, Integrations(supabase_token="x" * 10), HttpClient(FakeTransport()),
                                 tmp_path) == []  # Supabase also needs the project ref
