"""Watch mode for the deploy doctor: poll the latest deployments and explain each new failure.

Only GET requests are made. The first check sets a baseline, so failures that
happened before you started watching are not explained again; after that, each
deployment or run that ends in failure is explained once.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from devpilot.config import Integrations
from devpilot.http import HttpClient, HttpError
from devpilot.tools import ToolError
from devpilot.tools.deploy import (GITHUB_API, NETLIFY_API, VERCEL_API, _segment, detect_github_repo,
                                   detect_netlify_site)
from devpilot.ui import UI

MIN_INTERVAL = 30  # seconds; keeps well inside every provider's rate limits
DEFAULT_INTERVAL = 60
RECENT = 5  # how many of the newest deployments each check looks at

RUNNING, OK, FAILED, OTHER = "running", "ok", "failed", "other"


@dataclass(frozen=True)
class Deployment:
    source: str  # "Vercel", "Netlify" or "GitHub Actions"
    id: str
    status: str  # RUNNING, OK, FAILED or OTHER
    raw_state: str
    label: str  # one line for people: what it is, where, which commit

    @property
    def key(self) -> str:
        return f"{self.source}:{self.id}"


Fetch = Callable[[], list[Deployment]]


# --------------------------------------------------------------- sources
def _vercel_status(state: str) -> str:
    s = state.upper()
    if s in ("BUILDING", "QUEUED", "INITIALIZING"):
        return RUNNING
    return {"READY": OK, "ERROR": FAILED}.get(s, OTHER)


def _netlify_status(state: str) -> str:
    s = state.lower()
    if s in ("new", "pending_review", "accepted", "enqueued", "building", "uploading", "uploaded",
             "preparing", "prepared", "processing", "retrying"):
        return RUNNING
    return {"ready": OK, "error": FAILED}.get(s, OTHER)


def _actions_status(status: str, conclusion: str | None) -> str:
    if status != "completed":
        return RUNNING
    if conclusion in ("failure", "timed_out", "startup_failure"):
        return FAILED
    return OK if conclusion == "success" else OTHER


def vercel_source(integ: Integrations, http: HttpClient) -> Fetch:
    def fetch() -> list[Deployment]:
        params: dict[str, Any] = {"limit": RECENT, "projectId": integ.vercel_project, "teamId": integ.vercel_team_id}
        data = http.get_json(f"{VERCEL_API}/v7/deployments", params=params,
                             headers={"Authorization": f"Bearer {integ.vercel_token}"})
        out = []
        for d in data.get("deployments", []):
            state = str(d.get("state") or d.get("readyState") or "")
            meta = d.get("meta") or {}
            label = (f"{d.get('name')} {d.get('target') or 'preview'} deployment {d.get('uid')}"
                     + (f" on {meta['githubCommitRef']}" if meta.get("githubCommitRef") else "")
                     + (f" @ {meta['githubCommitSha'][:7]}" if meta.get("githubCommitSha") else ""))
            out.append(Deployment("Vercel", str(d.get("uid")), _vercel_status(state), state, label))
        return out
    return fetch


def netlify_source(integ: Integrations, http: HttpClient, site: str) -> Fetch:
    def fetch() -> list[Deployment]:
        data = http.get_json(f"{NETLIFY_API}/sites/{_segment(site)}/deploys", params={"per_page": RECENT},
                             headers={"Authorization": f"Bearer {integ.netlify_token}"})
        out = []
        for d in data or []:
            state = str(d.get("state") or "")
            label = (f"{d.get('name') or site} {d.get('context') or ''} deploy {d.get('id')}".replace("  ", " ")
                     + (f" on {d['branch']}" if d.get("branch") else "")
                     + (f" @ {d['commit_ref'][:7]}" if d.get("commit_ref") else ""))
            out.append(Deployment("Netlify", str(d.get("id")), _netlify_status(state), state, label))
        return out
    return fetch


def actions_source(integ: Integrations, http: HttpClient, repo: str) -> Fetch:
    def fetch() -> list[Deployment]:
        data = http.get_json(f"{GITHUB_API}/repos/{repo}/actions/runs", params={"per_page": RECENT},
                             headers={"Authorization": f"Bearer {integ.github_token}",
                                      "Accept": "application/vnd.github+json",
                                      "X-GitHub-Api-Version": "2022-11-28"})
        out = []
        for r in data.get("workflow_runs", []):
            status, conclusion = str(r.get("status") or ""), r.get("conclusion")
            label = (f"{r.get('name')} run {r.get('id')} on {r.get('head_branch')}"
                     f" @ {(r.get('head_sha') or '')[:7]}")
            out.append(Deployment("GitHub Actions", str(r.get("id")), _actions_status(status, conclusion),
                                  conclusion or status, label))
        return out
    return fetch


def build_sources(integ: Integrations, http: HttpClient, root: Path, ui: UI) -> dict[str, Fetch]:
    """Every source that can be watched with the credentials that are set."""
    sources: dict[str, Fetch] = {}
    if integ.vercel:
        sources["Vercel"] = vercel_source(integ, http)
    if integ.netlify:
        site = integ.netlify_site_id or detect_netlify_site(root)
        if site:
            sources["Netlify"] = netlify_source(integ, http, site)
        else:
            ui.warn("Not watching Netlify: set NETLIFY_SITE_ID or run 'netlify link' in the repo.")
    if integ.github:
        repo = detect_github_repo(root)
        if repo:
            sources["GitHub Actions"] = actions_source(integ, http, repo)
        else:
            ui.warn("Not watching GitHub Actions: the repo has no GitHub 'origin' remote.")
    return sources


# --------------------------------------------------------------- the loop
class Watcher:
    def __init__(self, sources: dict[str, Fetch], ui: UI):
        self.sources = sources
        self.ui = ui
        self.done: set[str] = set()  # deployments already reported (or finished before we started)
        self.running: set[str] = set()
        self.errors: dict[str, str] = {}  # last error per source, so it is shown once
        self.known: set[str] = set()  # sources that have answered once, so their old failures are not news

    def check(self) -> list[Deployment]:
        """One check of every source. Returns the deployments that have newly failed."""
        failed: list[Deployment] = []
        for name, fetch in self.sources.items():
            try:
                items = fetch()
            except (HttpError, ToolError, OSError, ValueError) as e:
                msg = f"Could not check {name}: {e}"
                if self.errors.get(name) != msg:
                    self.ui.warn(msg + " (will keep trying)")
                    self.errors[name] = msg
                continue
            if name in self.errors:
                self.ui.info(f"{name} is reachable again.")
                del self.errors[name]
            for d in reversed(items):  # oldest first, so reports come in order
                failed += self._see(d, first=name not in self.known)
            self.known.add(name)
        return failed

    def _see(self, d: Deployment, first: bool) -> list[Deployment]:
        if d.key in self.done:
            return []
        if d.status == RUNNING:
            if d.key not in self.running:
                self.running.add(d.key)
                if not first:
                    self.ui.info(f"{d.source}: {d.label} started ({d.raw_state}).")
            return []
        self.done.add(d.key)
        self.running.discard(d.key)
        if first:
            return []  # finished before we started watching
        if d.status == FAILED:
            self.ui.warn(f"{d.source}: {d.label} failed ({d.raw_state}).")
            return [d]
        word = "is ready" if d.status == OK else f"ended as {d.raw_state}"
        self.ui.info(f"{d.source}: {d.label} {word}.")
        return []


def watch(sources: dict[str, Fetch], explain: Callable[[Deployment], None], ui: UI, *,
          interval: float = DEFAULT_INTERVAL, max_checks: int | None = None,
          sleep: Callable[[float], None] = time.sleep) -> int:
    """Check every ``interval`` seconds and explain each new failure. Ctrl+C stops."""
    interval = max(float(interval), MIN_INTERVAL)
    watcher = Watcher(sources, ui)
    ui.info(f"Watching {', '.join(sources)} every {interval:g}s. Press Ctrl+C to stop.")
    checks = 0
    try:
        while True:
            for d in watcher.check():
                explain(d)
            checks += 1
            if max_checks is not None and checks >= max_checks:
                break
            sleep(interval)
    except KeyboardInterrupt:
        ui.info("Stopped watching.")
        return 0
    return 0


def failure_focus(d: Deployment) -> str:
    """What the deploy doctor is asked about one failure."""
    return (f"This {d.source} deployment just failed: {d.label} (state {d.raw_state}, id {d.id}). "
            "Look at this one first: read its error and logs, find the cause in this repo, and give the fix. "
            "Keep it short; mention other problems only if they are new.")
