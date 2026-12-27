"""Netlify and Sentry tools: read-only, registered only with a token, and keys stay with their service."""

import json
from urllib.parse import parse_qs, urlsplit

import pytest

from devpilot.agent import Agent
from devpilot.config import SECRET_ENV_VARS, Integrations, load_config
from devpilot.http import HttpClient, Response
from devpilot.tools import Registry, ToolError
from devpilot.tools.deploy import NetlifyTools, SentryTools, detect_netlify_site, register_deploy_tools

from conftest import FakeModel, FakeTransport, call, say

NETLIFY = Integrations(netlify_token="nfp_token_123456789", netlify_site_id="site-1")
SENTRY = Integrations(sentry_token="sntrys_token_123456789", sentry_org="acme", sentry_project="web")


def qs(req):
    return {k: v[0] for k, v in parse_qs(urlsplit(req.url).query).items()}


# --------------------------------------------------------------- Netlify
def test_netlify_deploys_lists_failures_with_errors(tmp_path):
    t = FakeTransport({"/sites/site-1/deploys": [
        {"id": "d2", "state": "error", "context": "production", "created_at": "2026-12-13T08:00:00Z",
         "branch": "main", "commit_ref": "abcdef123", "title": "Add checkout", "error_message": "Build script returned non-zero exit code: 2"},
        {"id": "d1", "state": "ready", "context": "deploy-preview", "created_at": "2026-12-12T08:00:00Z",
         "branch": "feat", "commit_ref": "1234567aa"},
    ]})
    tools = NetlifyTools(NETLIFY, HttpClient(t), tmp_path)
    out = tools.deploys(state="error")
    assert "d2 | error | production" in out and "abcdef1" in out and "exit code: 2" in out and "d1" not in out
    req = t.requests[0]
    assert req.headers["Authorization"] == "Bearer nfp_token_123456789" and qs(req)["per_page"] == "10"
    assert req.url.startswith("https://api.netlify.com/api/v1/sites/site-1/deploys")


def test_netlify_deploy_details(tmp_path):
    t = FakeTransport({"/deploys/d2": {"id": "d2", "name": "shop", "state": "error", "context": "production",
                                        "error_message": "Module not found: ./Cart", "framework": "next",
                                        "summary": {"messages": [{"type": "warning", "title": "Plugin",
                                                                  "description": "slow"}]}}})
    out = NetlifyTools(NETLIFY, HttpClient(t), tmp_path).deploy("d2")
    assert "error: Module not found: ./Cart" in out and "warning: Plugin slow" in out and "netlify.toml" in out


def test_netlify_site_from_linked_folder(tmp_path):
    (tmp_path / ".netlify").mkdir()
    (tmp_path / ".netlify" / "state.json").write_text(json.dumps({"siteId": "linked-site"}))
    assert detect_netlify_site(tmp_path) == "linked-site"
    t = FakeTransport({"/deploys": []})
    NetlifyTools(Integrations(netlify_token="x" * 12), HttpClient(t), tmp_path).deploys()
    assert "/sites/linked-site/deploys" in t.requests[0].url


def test_netlify_needs_a_site(tmp_path):
    with pytest.raises(ToolError, match="NETLIFY_SITE_ID"):
        NetlifyTools(Integrations(netlify_token="x" * 12), HttpClient(FakeTransport()), tmp_path).deploys()


def test_netlify_auth_error_hint(tmp_path):
    t = FakeTransport({"/sites": Response(401, {}, json.dumps({"message": "Access Denied"}))})
    with pytest.raises(ToolError, match="NETLIFY_AUTH_TOKEN"):
        NetlifyTools(NETLIFY, HttpClient(t), tmp_path).sites()


# ---------------------------------------------------------------- Sentry
def test_sentry_issues_for_project():
    t = FakeTransport({"/organizations/acme/issues/": [
        {"id": "42", "shortId": "WEB-1A", "level": "error", "title": "TypeError: cart is undefined",
         "culprit": "app/cart.ts in total", "count": "310", "userCount": 88, "lastSeen": "2026-12-13T08:01:00Z",
         "firstSeen": "2026-12-13T06:00:00Z"}]})
    out = SentryTools(SENTRY, HttpClient(t)).issues()
    assert "42 WEB-1A | error | TypeError: cart is undefined | in app/cart.ts in total | 310 events, 88 users" in out
    req = t.requests[0]
    assert req.url.startswith("https://sentry.io/api/0/organizations/acme/issues/")
    assert qs(req) == {"query": "is:unresolved", "statsPeriod": "24h", "sort": "date", "limit": "10", "project": "web"}
    assert req.headers["Authorization"] == "Bearer sntrys_token_123456789"


def test_sentry_org_wide_and_self_hosted():
    integ = Integrations(sentry_token="t" * 12, sentry_org="acme", sentry_url="https://sentry.example.com/")
    t = FakeTransport({"/organizations/acme/issues/": []})
    out = SentryTools(integ, HttpClient(t)).issues(period="7d")
    assert t.requests[0].url.startswith("https://sentry.example.com/api/0/organizations/acme/issues/")
    assert "last 7d" in out and "project" not in qs(t.requests[0])


@pytest.mark.parametrize("period", ["1h", "7d", "30d"])
def test_sentry_project_works_with_every_period(period):
    """The older /projects/ endpoint answers 400 to anything but 24h and 14d."""
    t = FakeTransport({"/projects/": Response(400, {}, '{"detail": "Invalid stats_period"}'),
                       "/organizations/acme/issues/": []})
    SentryTools(SENTRY, HttpClient(t)).issues(period=period)
    assert qs(t.requests[0])["statsPeriod"] == period and qs(t.requests[0])["project"] == "web"


def test_sentry_rejects_bad_period():
    with pytest.raises(ToolError, match="period"):
        SentryTools(SENTRY, HttpClient(FakeTransport())).issues(period="1y")


def test_sentry_latest_event_shows_in_app_frames():
    event = {"title": "TypeError: cart is undefined", "eventID": "ev1", "dateCreated": "2026-12-13T08:01:00Z",
             "tags": [{"key": "release", "value": "web@1.4.2"}, {"key": "environment", "value": "production"}],
             "entries": [{"type": "exception", "data": {"values": [{
                 "type": "TypeError", "value": "Cannot read properties of undefined (reading 'items')",
                 "stacktrace": {"frames": [
                     {"filename": "node_modules/react-dom/index.js", "function": "render", "lineNo": 10, "inApp": False},
                     {"filename": "app/cart.ts", "function": "total", "lineNo": 14, "inApp": True,
                      "context": [[13, "export function total(cart) {"], [14, "  return cart.items.length"]]},
                 ]}}]}}]}
    t = FakeTransport({"/organizations/acme/issues/42/events/latest/": event})
    out = SentryTools(SENTRY, HttpClient(t)).latest_event("42")
    assert "release: web@1.4.2" in out and "TypeError: Cannot read properties" in out
    assert "at total (app/cart.ts:14)" in out and "return cart.items.length" in out
    assert "react-dom" not in out  # library frames are hidden when in-app frames exist


# --------------------------------------------------------------- wiring
def test_registered_only_when_configured(tmp_path):
    reg = Registry()
    assert register_deploy_tools(reg, Integrations(netlify_token="x" * 12), HttpClient(FakeTransport()),
                                 tmp_path) == ["Netlify"]
    assert all(n.startswith("netlify_") for n in reg.names())
    reg = Registry()
    assert register_deploy_tools(reg, Integrations(sentry_token="x" * 12), HttpClient(FakeTransport()),
                                 tmp_path) == []  # Sentry also needs the org
    assert register_deploy_tools(reg, SENTRY, HttpClient(FakeTransport()), tmp_path) == ["Sentry"]
    assert all(not t.risky for t in reg.tools.values())


def test_config_reads_tokens_and_keeps_them_secret(tmp_path):
    env = {"NETLIFY_AUTH_TOKEN": "nfp_" + "a" * 20, "NETLIFY_SITE_ID": "s1", "SENTRY_AUTH_TOKEN": "sntrys_" + "b" * 20,
           "SENTRY_ORG": "acme", "SENTRY_PROJECT": "web", "SENTRY_URL": "https://sentry.example.com/"}
    cfg = load_config(repo=tmp_path, env=env, provider="ollama")
    i = cfg.integrations
    assert i.netlify and i.sentry and i.sentry_url == "https://sentry.example.com"
    assert env["NETLIFY_AUTH_TOKEN"] in cfg.secrets() and env["SENTRY_AUTH_TOKEN"] in cfg.secrets()
    assert {"NETLIFY_AUTH_TOKEN", "SENTRY_AUTH_TOKEN"} <= set(SECRET_ENV_VARS)


def test_tokens_are_redacted_from_tool_output(tmp_path, ui):
    token = "nfp_" + "z" * 24
    t = FakeTransport({"/deploys/d9": {"id": "d9", "state": "error", "error_message": f"bad token {token}"}})
    reg = Registry()
    register_deploy_tools(reg, Integrations(netlify_token=token, netlify_site_id="s"), HttpClient(t), tmp_path)
    model = FakeModel([call("netlify_deploy", deploy_id="d9"), say("done")])
    Agent(model, reg, "sys", ui=ui, secrets=[token]).run("why?")
    tool_msg = [m for m in model.calls[1]["messages"] if m["role"] == "tool"][0]["content"]
    assert token not in tool_msg and "bad token" in tool_msg
