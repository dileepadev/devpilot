"""devpilot deploy --watch: a fake clock, the fake transport, and each new failure explained once."""

import subprocess

import pytest

from devpilot.cli import main
from devpilot.config import Integrations
from devpilot.http import HttpClient, Response
from devpilot.watch import (FAILED, MIN_INTERVAL, OK, RUNNING, Deployment, Watcher, actions_source,
                            build_sources, netlify_source, vercel_source, watch)

from conftest import FakeModel, FakeTransport, say


class Clock:
    def __init__(self):
        self.slept: list[float] = []

    def __call__(self, seconds: float) -> None:
        self.slept.append(seconds)


def scripted(*pages):
    """A route that returns the next page on each request, then repeats the last one."""
    pages = list(pages)

    def route(req):
        return pages.pop(0) if len(pages) > 1 else pages[0]
    return route


def vercel(*deps):
    return {"deployments": [{"uid": uid, "state": state, "name": "shop", "target": "production",
                             "meta": {"githubCommitRef": "main", "githubCommitSha": "abc1234def"}}
                            for uid, state in deps]}


def runs(*items):
    return {"workflow_runs": [{"id": i, "name": "tests", "status": st, "conclusion": c, "head_branch": "main",
                               "head_sha": "fff0000111"} for i, st, c in items]}


# --------------------------------------------------------------- sources
def test_sources_map_states_and_only_get():
    t = FakeTransport({
        "/v6/deployments": vercel(("dpl_2", "BUILDING"), ("dpl_1", "ERROR")),
        "/sites/s1/deploys": [{"id": "n1", "state": "ready", "context": "production", "branch": "main"}],
        "/actions/runs": runs((9, "in_progress", None), (8, "completed", "timed_out"), (7, "completed", "cancelled")),
    })
    http = HttpClient(t)
    integ = Integrations(vercel_token="v" * 12, vercel_project="shop", netlify_token="n" * 12,
                         github_token="g" * 12)
    v = vercel_source(integ, http)()
    assert [(d.id, d.status) for d in v] == [("dpl_2", RUNNING), ("dpl_1", FAILED)]
    assert "shop production deployment dpl_1 on main @ abc1234" == v[1].label
    assert [d.status for d in netlify_source(integ, http, "s1")()] == [OK]
    assert [d.status for d in actions_source(integ, http, "octo/app")()] == [RUNNING, FAILED, "other"]
    assert all(r.method == "GET" for r in t.requests)
    assert "projectId=shop" in t.requests[0].url and "limit=5" in t.requests[0].url


def test_build_sources_skips_what_it_cannot_find(repo, ui):
    integ = Integrations(netlify_token="n" * 12, github_token="g" * 12)
    assert build_sources(integ, HttpClient(FakeTransport()), repo, ui) == {}
    err = ui.err.getvalue()
    assert "NETLIFY_SITE_ID" in err and "origin" in err
    subprocess.run(["git", "remote", "add", "origin", "https://github.com/octo/app.git"], cwd=repo, check=True)
    assert list(build_sources(integ, HttpClient(FakeTransport()), repo, ui)) == ["GitHub Actions"]


# --------------------------------------------------------------- the watcher
def dep(i, status, source="Vercel"):
    return Deployment(source, i, status, {RUNNING: "BUILDING", OK: "READY", FAILED: "ERROR"}[status], f"deploy {i}")


def test_old_failures_are_the_baseline_and_new_ones_are_reported_once(ui):
    pages = [
        [dep("a", FAILED), dep("b", RUNNING)],      # baseline: a failed before we started
        [dep("b", FAILED), dep("a", FAILED)],       # b was running and now failed
        [dep("c", OK), dep("b", FAILED), dep("a", FAILED)],
        [dep("d", RUNNING), dep("c", OK), dep("b", FAILED)],
        [dep("d", FAILED), dep("c", OK)],
    ]
    w = Watcher({"Vercel": lambda: pages.pop(0)}, ui)
    got = [[d.id for d in w.check()] for _ in range(5)]
    assert got == [[], ["b"], [], [], ["d"]]
    log = ui.err.getvalue()
    assert "deploy c is ready" in log and "deploy d started" in log and "deploy a" not in log


def test_source_errors_are_shown_once_and_watching_goes_on(ui):
    calls = {"n": 0}

    def flaky():
        calls["n"] += 1
        if calls["n"] in (2, 3):
            raise OSError("connection reset")
        return [dep("x", FAILED)] if calls["n"] == 4 else []
    w = Watcher({"Vercel": flaky}, ui)
    results = [[d.id for d in w.check()] for _ in range(4)]
    assert results == [[], [], [], ["x"]]
    err = ui.err.getvalue()
    assert err.count("Could not check Vercel") == 1 and "reachable again" in err


def test_source_that_is_down_at_the_start_gets_its_own_baseline(ui):
    pages = [OSError("no network"), [dep("old", FAILED)], [dep("new", FAILED), dep("old", FAILED)]]

    def late():
        page = pages.pop(0)
        if isinstance(page, Exception):
            raise page
        return page
    w = Watcher({"Netlify": lambda: [], "Vercel": late}, ui)
    assert [[d.id for d in w.check()] for _ in range(3)] == [[], [], ["new"]]


def test_watch_sleeps_a_safe_interval_and_stops(ui):
    clock = Clock()
    explained = []
    pages = [[dep("a", RUNNING)], [dep("a", FAILED)], [dep("a", FAILED)]]
    code = watch({"Vercel": lambda: pages.pop(0)}, explained.append, ui, interval=5, max_checks=3, sleep=clock)
    assert code == 0 and [d.id for d in explained] == ["a"]
    assert clock.slept == [MIN_INTERVAL, MIN_INTERVAL]  # 5 seconds is raised to the minimum


def test_ctrl_c_stops_cleanly(ui):
    def interrupt(_):
        raise KeyboardInterrupt
    assert watch({"Vercel": lambda: []}, lambda d: None, ui, sleep=interrupt) == 0
    assert "Stopped watching" in ui.err.getvalue()


# --------------------------------------------------------------- CLI
def test_deploy_watch_explains_a_new_failure_with_read_only_tools(repo, ui):
    t = FakeTransport({
        "/v6/deployments": scripted(vercel(("dpl_1", "READY")), vercel(("dpl_2", "BUILDING"), ("dpl_1", "READY")),
                                    vercel(("dpl_2", "ERROR"), ("dpl_1", "READY"))),
        "/v13/deployments/dpl_2": {"uid": "dpl_2", "state": "ERROR", "errorMessage": "Module not found"},
    })
    model = FakeModel([say("The build fails because ./Cart is missing. Fix: add the file.")])
    clock = Clock()
    env = {"DEVPILOT_PROVIDER": "ollama", "VERCEL_TOKEN": "vercel_token_123456", "VERCEL_PROJECT": "shop"}
    code = main(["deploy", "--watch", "--max-checks", "4", "-C", str(repo)], model=model, ui=ui, env=env,
                http=HttpClient(t), sleep=clock, interactive=False)
    assert code == 0
    assert len(model.calls) == 1  # one failure, one explanation
    prompt = model.calls[0]["messages"][-1]["content"]
    assert "dpl_2" in prompt and "just failed" in prompt
    names = model.tool_names()
    assert "vercel_deployments" in names or any(n.startswith("vercel_") for n in names)
    assert "edit_file" not in names and "run_command" not in names
    assert "./Cart is missing" in ui.out.getvalue()
    assert clock.slept == [60.0, 60.0, 60.0]
    assert all(r.method == "GET" for r in t.requests)


def test_deploy_watch_needs_a_watchable_source(repo, ui):
    env = {"DEVPILOT_PROVIDER": "ollama", "SUPABASE_ACCESS_TOKEN": "sbp_" + "x" * 20, "SUPABASE_PROJECT_REF": "abc"}
    code = main(["deploy", "--watch", "--max-checks", "1", "-C", str(repo)], model=FakeModel([]), ui=ui, env=env,
                http=HttpClient(FakeTransport()), sleep=Clock(), interactive=False)
    assert code == 2 and "Watching needs" in ui.err.getvalue()


def test_interval_below_the_minimum_is_refused(repo, ui, capsys):
    with pytest.raises(SystemExit):
        main(["deploy", "--watch", "--interval", "5", "-C", str(repo)], model=FakeModel([]), ui=ui,
             env={"DEVPILOT_PROVIDER": "ollama"})
    assert "at least 30 seconds" in capsys.readouterr().err


def test_deploy_watch_keeps_going_when_explaining_fails(repo, ui):
    t = FakeTransport({"/v6/deployments": scripted(vercel(("dpl_1", "BUILDING")), vercel(("dpl_1", "ERROR")))})

    class Broken(FakeModel):
        def chat(self, messages, tools=None):
            from devpilot.llm import LLMError
            raise LLMError("model is down")
    env = {"DEVPILOT_PROVIDER": "ollama", "VERCEL_TOKEN": "vercel_token_123456"}
    code = main(["deploy", "--watch", "--max-checks", "3", "-C", str(repo)], model=Broken([]), ui=ui, env=env,
                http=HttpClient(t), sleep=Clock(), interactive=False)
    assert code == 0 and "Could not explain the failure: model is down" in ui.err.getvalue()


def test_vercel_rate_limit_is_a_warning_not_a_crash(repo, ui):
    t = FakeTransport({"/v6/deployments": Response(429, {}, '{"error": {"message": "rate limited"}}')})
    env = {"DEVPILOT_PROVIDER": "ollama", "VERCEL_TOKEN": "vercel_token_123456"}
    code = main(["deploy", "--watch", "--max-checks", "2", "-C", str(repo)], model=FakeModel([]), ui=ui, env=env,
                http=HttpClient(t), sleep=Clock(), interactive=False)
    assert code == 0 and ui.err.getvalue().count("Could not check Vercel") == 1
