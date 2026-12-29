"""Deploy doctor tools: Vercel, Netlify, Supabase, GitHub Actions and Sentry.

All of these are read-only. Tokens come from environment variables and are
only sent to the service they belong to.
"""

from __future__ import annotations

import json
import re
import subprocess
import urllib.parse
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from devpilot.config import Integrations
from devpilot.http import HttpClient, HttpError, iter_ndjson, raise_for_status
from devpilot.tools import Registry, Tool, ToolError, redact
from devpilot.tools.repo import is_secret_file

VERCEL_API = "https://api.vercel.com"
SUPABASE_API = "https://api.supabase.com"
GITHUB_API = "https://api.github.com"
NETLIFY_API = "https://api.netlify.com/api/v1"

SUPABASE_SOURCES = [
    "edge_logs", "postgres_logs", "postgrest_logs", "auth_logs", "auth_audit_logs", "storage_logs",
    "realtime_logs", "function_edge_logs", "function_logs", "supavisor_logs", "pgbouncer_logs",
]

ERROR_WORDS = re.compile(r"\b(error|err!|failed|failure|fatal|panic|exception|traceback|cannot|unable|"
                         r"not found|denied|timeout|timed out|exit code [1-9]|ELIFECYCLE)\b", re.IGNORECASE)


def _ts(ms: int | float | None) -> str:
    if not ms:
        return ""
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


def _short(text: Any, n: int = 300) -> str:
    s = str(text or "").strip()
    return s if len(s) <= n else redact(s)[:n] + "…"  # masked before it is cut, which could leave half of a key


def _subject(message: Any, n: int = 80) -> str:
    """The first line of a commit message, so that each deployment or run stays on one line."""
    return _short(str(message or "").strip().partition("\n")[0], n)


def _nothing(what: str, **filters: Any) -> str:
    """An empty result that names its filters, so that it is not taken for "nothing is wrong"."""
    used = ", ".join(f"{k} {v}" for k, v in filters.items() if v)
    return f"No {what} found" + (f" with {used}. There can be others: try again without that filter." if used else ".")


def _segment(value: Any) -> str:
    """One part of a URL path. The model names ids, and '../' or '?' in one could reach another endpoint."""
    text = str(value).strip()
    if text in ("", ".", ".."):
        raise ToolError(f"{text!r} is not a valid id or name.")
    return urllib.parse.quote(text, safe="")


# ---------------------------------------------------------------- Vercel
class VercelTools:
    def __init__(self, integrations: Integrations, http: HttpClient):
        self.token = integrations.vercel_token
        self.team_id = integrations.vercel_team_id
        self.default_project = integrations.vercel_project
        self.http = http

    def _get(self, path: str, params: dict | None = None) -> Any:
        params = dict(params or {})
        if self.team_id:
            params["teamId"] = self.team_id
        try:
            return self.http.get_json(f"{VERCEL_API}{path}", params=params,
                                      headers={"Authorization": f"Bearer {self.token}"})
        except HttpError as e:
            hint = " Check that VERCEL_TOKEN is valid and VERCEL_TEAM_ID is set for team projects." \
                if e.status in (401, 403) else ""
            raise ToolError(f"Vercel API error {e.status}: {e}{hint}") from e

    def list_projects(self, limit: int = 20) -> str:
        data = self._get("/v10/projects", {"limit": min(int(limit), 100)})
        projects = data if isinstance(data, list) else data.get("projects", [])  # the API documents both shapes
        rows = [f"- {p.get('name')} (id {p.get('id')}, framework {p.get('framework') or 'n/a'})" for p in projects]
        return "\n".join(rows) or "No projects found."

    def list_deployments(self, project: str | None = None, state: str | None = None, target: str | None = None,
                         limit: int = 10) -> str:
        project = project or self.default_project
        params: dict[str, Any] = {"limit": max(1, min(int(limit), 50))}
        if project:
            params["projectId"] = project
        if state:
            params["state"] = state.upper()
        if target:
            params["target"] = target
        data = self._get("/v7/deployments", params)
        rows = []
        for d in data.get("deployments", []):
            meta = d.get("meta") or {}
            commit = meta.get("githubCommitMessage") or meta.get("gitlabCommitMessage") or ""
            sha = (meta.get("githubCommitSha") or "")[:7]
            rows.append(
                f"- {d.get('uid')} | {d.get('state') or d.get('readyState')} | {d.get('target') or 'preview'} | "
                f"{_ts(d.get('created') or d.get('createdAt'))} | {d.get('name')} | https://{d.get('url')}"
                + (f" | commit {sha} \"{_subject(commit)}\"" if commit or sha else "")
                + (f" | branch {meta.get('githubCommitRef')}" if meta.get("githubCommitRef") else "")
            )
        return "\n".join(rows) or _nothing("deployments", project=project, state=state, target=target)

    def get_deployment(self, id_or_url: str) -> str:
        d = self._get(f"/v13/deployments/{_segment(id_or_url.replace('https://', '').strip('/'))}")
        meta = d.get("meta") or {}
        fields = {
            "id": d.get("id"), "name": d.get("name"), "url": d.get("url"), "state": d.get("readyState"),
            "target": d.get("target"), "created": _ts(d.get("createdAt")), "ready": _ts(d.get("ready")),
            "errorCode": d.get("errorCode"), "errorMessage": d.get("errorMessage"),
            "errorStep": d.get("errorStep"), "framework": (d.get("projectSettings") or {}).get("framework"),
            "commit": meta.get("githubCommitSha"), "commitMessage": meta.get("githubCommitMessage"),
            "branch": meta.get("githubCommitRef"), "regions": d.get("regions"),
        }
        return "\n".join(f"{k}: {v}" for k, v in fields.items() if v not in (None, "", []))

    def build_logs(self, id_or_url: str, limit: int = 200, errors_only: bool = False) -> str:
        ident = _segment(id_or_url.replace("https://", "").strip("/"))
        events = self._get(f"/v3/deployments/{ident}/events",
                           {"builds": 1, "direction": "backward", "limit": max(1, min(int(limit), 2000)),
                            "follow": 0})
        if isinstance(events, dict):
            events = events.get("events", [])
        lines = []
        for ev in reversed(events or []):
            payload = ev.get("payload") or {}
            text = payload.get("text") or ev.get("text") or ""
            kind = ev.get("type", "")
            if not text and kind not in ("exit", "deployment-state"):
                continue
            if errors_only and kind != "stderr" and not ERROR_WORDS.search(text):
                continue
            lines.append(f"[{kind}] {text}".rstrip())
        if not lines:
            return "No build log lines found" + (" that look like errors." if errors_only else ".")
        return "\n".join(lines[-int(limit):])

    def runtime_logs(self, deployment_id: str, project: str | None = None, limit: int = 100,
                     errors_only: bool = True) -> str:
        project = project or self.default_project
        if not project:
            raise ToolError("runtime_logs needs the project id or name (or set VERCEL_PROJECT).")
        params = {"teamId": self.team_id} if self.team_id else None
        try:
            lines = self.http.stream_lines(
                f"{VERCEL_API}/v1/projects/{_segment(project)}/deployments/{_segment(deployment_id)}/runtime-logs",
                params=params, headers={"Authorization": f"Bearer {self.token}"},
                max_lines=max(1, min(int(limit), 500)) * (4 if errors_only else 1), timeout=12,
            )
        except HttpError as e:
            raise ToolError(f"Vercel API error {e.status}: {e}") from e
        out = []
        for entry in iter_ndjson("\n".join(lines)):
            level = entry.get("level") or entry.get("type") or ""
            msg = entry.get("message") or entry.get("text") or ""
            status = entry.get("responseStatusCode") or entry.get("statusCode") or ""
            is_err = level in ("error", "fatal") or (str(status).isdigit() and int(status) >= 500) \
                or ERROR_WORDS.search(msg)
            if errors_only and not is_err:
                continue
            when = _ts(entry.get("timestampInMs") or entry.get("timestamp"))
            path = entry.get("requestPath") or entry.get("path") or ""
            out.append(f"{when} {level} {status} {path} {_short(msg, 500)}".strip())
        if not out:
            return "No runtime log lines found in the recent stream" + (" that look like errors." if errors_only else ".")
        return "\n".join(out[: int(limit)])

    def register(self, registry: Registry) -> None:
        S, I, B = {"type": "string"}, {"type": "integer"}, {"type": "boolean"}

        def obj(props, req=None):
            return {"type": "object", "properties": props, "required": req or []}

        registry.add(Tool("vercel_list_projects", "List Vercel projects for the token's account or team.",
                          obj({"limit": I}), self.list_projects, group="deploy"))
        registry.add(Tool("vercel_list_deployments",
                          "List recent Vercel deployments, newest first. Filter by project, state (ERROR, READY, BUILDING, CANCELED) or target (production, preview).",
                          obj({"project": S, "state": S, "target": S, "limit": I}), self.list_deployments,
                          group="deploy"))
        registry.add(Tool("vercel_get_deployment", "Get one deployment's status, error code, error message and commit.",
                          obj({"id_or_url": S}, ["id_or_url"]), self.get_deployment, group="deploy"))
        registry.add(Tool("vercel_build_logs", "Read a deployment's build log. Set errors_only to see only failing lines.",
                          obj({"id_or_url": S, "limit": I, "errors_only": B}, ["id_or_url"]), self.build_logs,
                          group="deploy"))
        registry.add(Tool("vercel_runtime_logs", "Read recent runtime (function) logs for a deployment. Defaults to errors only.",
                          obj({"deployment_id": S, "project": S, "limit": I, "errors_only": B}, ["deployment_id"]),
                          self.runtime_logs, group="deploy"))


# -------------------------------------------------------------- Supabase
class SupabaseTools:
    def __init__(self, integrations: Integrations, http: HttpClient, now=None):
        self.token = integrations.supabase_token
        self.ref = integrations.supabase_project_ref
        self.http = http
        self._now = now or (lambda: datetime.now(timezone.utc))

    def _get(self, path: str, params: Any = None) -> Any:
        try:
            return self.http.get_json(f"{SUPABASE_API}{path}", params=params,
                                      headers={"Authorization": f"Bearer {self.token}"})
        except HttpError as e:
            hint = " Check SUPABASE_ACCESS_TOKEN and SUPABASE_PROJECT_REF." if e.status in (401, 403, 404) else ""
            raise ToolError(f"Supabase API error {e.status}: {e}{hint}") from e

    def health(self) -> str:
        services = ["auth", "db", "pooler", "realtime", "rest", "storage"]
        data = self._get(f"/v1/projects/{self.ref}/health", [("services", s) for s in services])
        rows = []
        for svc in data or []:
            info = svc.get("info") or {}
            extra = f" ({_short(svc.get('error'), 200)})" if svc.get("error") else ""
            rows.append(f"- {svc.get('name')}: {svc.get('status')}"
                        f"{' ' + str(info.get('version')) if info.get('version') else ''}{extra}")
        project = self._get(f"/v1/projects/{self.ref}")
        head = f"Project {project.get('name')} ({self.ref}) status: {project.get('status')}, region {project.get('region')}"
        return head + "\n" + ("\n".join(rows) or "No service health returned.")

    def _query(self, sql: str, minutes: int) -> list[dict]:
        end = self._now()
        start = end - timedelta(minutes=max(1, min(int(minutes), 1440)))
        data = self._get(f"/v1/projects/{self.ref}/analytics/endpoints/logs", {
            "sql": sql, "iso_timestamp_start": start.isoformat().replace("+00:00", "Z"),
            "iso_timestamp_end": end.isoformat().replace("+00:00", "Z"),
        })
        if isinstance(data, dict) and data.get("error"):
            err = data["error"]
            raise ToolError(f"log query failed: {err.get('message') if isinstance(err, dict) else err}")
        return (data or {}).get("result") or []

    @staticmethod
    def build_sql(source: str, errors_only: bool, search: str | None, limit: int) -> str:
        if source not in SUPABASE_SOURCES:
            raise ToolError(f"unknown source '{source}'. Use one of: {', '.join(SUPABASE_SOURCES)}")
        limit = max(1, min(int(limit), 200))
        conds: list[str] = []
        esc = (search or "").replace("\\", "\\\\").replace("'", "\\'")
        conds.append(f"source = '{source}'")
        if errors_only:
            if source in ("edge_logs", "function_edge_logs"):
                conds.append("toInt32OrZero(log_attributes['response.status_code']) >= 400")
            else:
                words = "match(event_message, '(?i)error|fatal|panic|exception|failed|denied')"
                if source == "postgres_logs":  # "relation x does not exist" is an error only by its severity
                    words = f"({words} or log_attributes['parsed.error_severity'] in ('ERROR', 'FATAL', 'PANIC'))"
                conds.append(words)
        if esc:
            conds.append(f"positionCaseInsensitive(event_message, '{esc}') > 0")
        extra = ", log_attributes['response.status_code'] as status, log_attributes['request.path'] as path" \
            if source in ("edge_logs", "function_edge_logs") else ""
        return (f"select timestamp, event_message{extra} from logs where {' and '.join(conds)} "
                f"order by timestamp desc limit {limit}")

    def logs(self, source: str = "postgres_logs", errors_only: bool = True, minutes: int = 60,
             search: str | None = None, limit: int = 50) -> str:
        rows = self._query(self.build_sql(source, errors_only, search, limit), minutes)
        if not rows:
            return f"No {'error ' if errors_only else ''}lines in {source} in the last {minutes} minutes."
        out = []
        for r in rows:
            ts = r.get("timestamp")
            if isinstance(ts, (int, float)) and ts > 1e14:  # microseconds
                ts = datetime.fromtimestamp(ts / 1e6, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
            extra = " ".join(f"{k}={r[k]}" for k in ("status", "path") if r.get(k))
            out.append(f"{ts} {extra} {_short(r.get('event_message'), 600)}".replace("  ", " ").strip())
        return "\n".join(out)

    def logs_sql(self, sql: str, minutes: int = 60) -> str:
        if not re.match(r"^\s*(select|with)\b", sql, re.IGNORECASE):
            raise ToolError("only SELECT queries are allowed")
        rows = self._query(sql, minutes)
        return "\n".join(str(r) for r in rows[:200]) or "No rows."

    def register(self, registry: Registry) -> None:
        S, I, B = {"type": "string"}, {"type": "integer"}, {"type": "boolean"}

        def obj(props, req=None):
            return {"type": "object", "properties": props, "required": req or []}

        registry.add(Tool("supabase_health", "Check the Supabase project's status and the health of auth, db, pooler, realtime, rest and storage.",
                          obj({}), self.health, group="deploy"))
        registry.add(Tool("supabase_logs",
                          "Read recent Supabase logs for one source. Sources: " + ", ".join(SUPABASE_SOURCES)
                          + ". edge_logs = API gateway requests, postgres_logs = database errors and RLS, auth_logs = sign-in, function_logs = Edge Function console output.",
                          obj({"source": {**S, "enum": SUPABASE_SOURCES}, "errors_only": B,
                               "minutes": {**I, "description": "Look-back window, max 1440"},
                               "search": {**S, "description": "Optional text to look for"}, "limit": I}),
                          self.logs, group="deploy"))
        registry.add(Tool("supabase_logs_sql", "Run a custom read-only SQL query against Supabase logs (ClickHouse: table 'logs' with columns id, timestamp, source, severity_text, event_message and the map log_attributes). Name the columns: select * and count(*) are refused.",
                          obj({"sql": S, "minutes": I}, ["sql"]), self.logs_sql, group="deploy"))


# ------------------------------------------------------- GitHub Actions
def detect_github_repo(root: Path) -> str | None:
    try:
        url = subprocess.run(["git", "remote", "get-url", "origin"], cwd=root, capture_output=True, text=True,
                             timeout=10).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return None
    m = re.search(r"github\.com[:/]([^/]+)/([^/]+?)(?:\.git)?/?$", url)  # names can have dots: next.js
    return f"{m.group(1)}/{m.group(2)}" if m else None


class GitHubCITools:
    def __init__(self, integrations: Integrations, http: HttpClient, root: Path):
        self.token = integrations.github_token
        self.http = http
        self.root = root

    def _repo(self, repo: str | None) -> str:
        repo = repo or detect_github_repo(self.root)
        if not repo or "/" not in repo:
            raise ToolError("Could not find the GitHub repo from 'git remote'. Pass repo as owner/name.")
        if not re.fullmatch(r"[\w.-]+/[\w.-]+", repo) or {".", ".."} & set(repo.split("/")):
            raise ToolError(f"{repo!r} is not a GitHub repo name. Pass repo as owner/name.")
        return repo

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}", "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28"}

    def _get(self, path: str, params: dict | None = None) -> Any:
        try:
            return self.http.get_json(f"{GITHUB_API}{path}", params=params, headers=self._headers())
        except HttpError as e:
            raise ToolError(f"GitHub API error {e.status}: {e}") from e

    def recent_runs(self, repo: str | None = None, branch: str | None = None, status: str | None = None,
                    limit: int = 10) -> str:
        r = self._repo(repo)
        data = self._get(f"/repos/{r}/actions/runs",
                         {"per_page": max(1, min(int(limit), 50)), "branch": branch, "status": status})
        rows = [
            f"- run {x.get('id')} | {x.get('name')} | {x.get('status')}/{x.get('conclusion')} | "
            f"{x.get('head_branch')} @ {(x.get('head_sha') or '')[:7]} | {x.get('created_at')} | "
            f"{_subject((x.get('head_commit') or {}).get('message'))}"
            for x in data.get("workflow_runs", [])
        ]
        return "\n".join(rows) or _nothing("workflow runs", branch=branch, status=status)

    def failed_jobs(self, run_id: int, repo: str | None = None, log_lines: int = 80) -> str:
        r = self._repo(repo)
        jobs = self._get(f"/repos/{r}/actions/runs/{int(run_id)}/jobs", {"per_page": 100}).get("jobs", [])
        failed = [j for j in jobs if j.get("conclusion") in ("failure", "timed_out", "cancelled")]
        if not failed:
            return f"No failed jobs in run {run_id}. Jobs: " + ", ".join(
                f"{j.get('name')}={j.get('conclusion')}" for j in jobs)
        parts = []
        for job in failed[:3]:
            steps = [s.get("name") for s in job.get("steps", []) if s.get("conclusion") == "failure"]
            parts.append(f"## Job '{job.get('name')}' {job.get('conclusion')} (failed steps: {', '.join(steps) or 'n/a'})")
            parts.append(self._job_log_tail(r, job.get("id"), log_lines))
        return "\n".join(parts)

    def _job_log_tail(self, repo: str, job_id: Any, n: int) -> str:
        # The logs endpoint redirects to signed storage; don't send our token there.
        resp = self.http.request("GET", f"{GITHUB_API}/repos/{repo}/actions/jobs/{job_id}/logs",
                                 headers=self._headers(), follow_redirects=False)
        if resp.status in (301, 302, 303, 307, 308) and resp.headers.get("location"):
            resp = self.http.request("GET", resp.headers["location"], headers={"Accept": "text/plain"})
        try:
            raise_for_status(resp)
        except HttpError as e:
            return f"(could not read the job log: {e})"
        lines = [re.sub(r"^\d{4}-\d\d-\d\dT[\d:.]+Z\s", "", ln) for ln in resp.text.splitlines()]
        err_idx = [i for i, ln in enumerate(lines) if "##[error]" in ln or ERROR_WORDS.search(ln)]
        if err_idx:
            start = max(0, err_idx[0] - 20)
            window = lines[start:start + int(n)]
        else:
            window = lines[-int(n):]
        return "\n".join(window)

    # ---------------------------------------------------- pull requests
    def pull_request(self, number: int, repo: str | None = None) -> str:
        """A pull request's summary, its description and the results of its checks."""
        r = self._repo(repo)
        pr = self._get(f"/repos/{r}/pulls/{int(number)}")
        head = pr.get("head") or {}
        base = pr.get("base") or {}
        state = "merged" if pr.get("merged") else pr.get("state")
        lines = [
            f"# PR #{pr.get('number')}: {pr.get('title')}",
            f"{r} | {state}{' (draft)' if pr.get('draft') else ''} | by {(pr.get('user') or {}).get('login')} | "
            f"{head.get('ref')} -> {base.get('ref')} @ {(head.get('sha') or '')[:7]}",
            f"{pr.get('commits')} commits, {pr.get('changed_files')} files, "
            f"+{pr.get('additions')} -{pr.get('deletions')} | mergeable: {pr.get('mergeable_state') or 'unknown'}",
            "",
            "## Description",
            _short(pr.get("body") or "(no description)", 3000),
            "",
            "## Checks",
            self._checks(r, head.get("sha")),
        ]
        return "\n".join(lines)

    def _checks(self, repo: str, sha: str | None) -> str:
        if not sha:
            return "(no head commit)"
        rows = []
        runs = self._get(f"/repos/{repo}/commits/{sha}/check-runs", {"per_page": 100}).get("check_runs", [])
        for c in runs:
            result = c.get("conclusion") or c.get("status")
            line = f"- {c.get('name')}: {result}"
            summary = (c.get("output") or {}).get("title")
            if result not in ("success", "skipped", "neutral") and summary:
                line += f" ({_short(summary, 120)})"
            rows.append(line)
        status = self._get(f"/repos/{repo}/commits/{sha}/status")
        rows += [f"- {x.get('context')}: {x.get('state')}"
                 + (f" ({_short(x['description'], 120)})" if x.get("description") and x.get("state") != "success" else "")
                 for x in status.get("statuses", [])]
        return "\n".join(rows) or "No checks reported for the head commit."

    def pull_files(self, number: int, repo: str | None = None, max_patch_lines: int = 200) -> str:
        """The files a pull request changes, each with its diff (cut to max_patch_lines)."""
        r = self._repo(repo)
        files: list[dict] = []
        for page in range(1, 4):  # GitHub returns at most 3000 files; 300 is plenty for a review
            batch = self._get(f"/repos/{r}/pulls/{int(number)}/files", {"per_page": 100, "page": page})
            files += batch
            if len(batch) < 100:
                break
        if not files:
            return "The pull request changes no files."
        limit = max(10, min(int(max_patch_lines), 1000))
        parts = [f"{len(files)} changed files:"]
        parts += [f"- {f.get('filename')} ({f.get('status')}, +{f.get('additions')} -{f.get('deletions')})" for f in files]
        for f in files:
            patch = f.get("patch")
            if is_secret_file(Path(f.get("filename") or "")):
                parts.append(f"\n## {f.get('filename')}\n(not shown: it looks like a secrets file)")
                continue
            if not patch:
                parts.append(f"\n## {f.get('filename')}\n(no text diff: binary, renamed only, or too large)")
                continue
            plines = patch.splitlines()
            more = f"\n… ({len(plines) - limit} more lines; read the file for the rest)" if len(plines) > limit else ""
            parts.append(f"\n## {f.get('filename')}\n```diff\n" + "\n".join(plines[:limit]) + f"\n```{more}")
        return "\n".join(parts)

    def post_review(self, number: int, body: str, repo: str | None = None) -> str:
        """Post a review comment on a pull request.

        This is not a model tool: only the CLI calls it, after the Approver says yes.
        """
        r = self._repo(repo)
        resp = self.http.request("POST", f"{GITHUB_API}/repos/{r}/pulls/{int(number)}/reviews",
                                 headers=self._headers(), json_body={"body": body, "event": "COMMENT"})
        try:
            raise_for_status(resp)
        except HttpError as e:
            raise ToolError(f"GitHub API error {e.status}: {e}") from e
        return (resp.json() or {}).get("html_url") or f"https://github.com/{r}/pull/{int(number)}"

    def register(self, registry: Registry) -> None:
        S, I = {"type": "string"}, {"type": "integer"}

        def obj(props, req=None):
            return {"type": "object", "properties": props, "required": req or []}

        registry.add(Tool("ci_recent_runs", "List recent GitHub Actions runs for this repo (or owner/name). Filter by branch or status (e.g. failure).",
                          obj({"repo": S, "branch": S, "status": S, "limit": I}), self.recent_runs, group="deploy"))
        registry.add(Tool("ci_failed_jobs", "Show the failed jobs and failing steps of a GitHub Actions run, with the relevant part of each job's log.",
                          obj({"run_id": I, "repo": S, "log_lines": I}, ["run_id"]), self.failed_jobs, group="deploy"))
        registry.add(Tool("gh_pull_request", "Read a GitHub pull request: title, author, branches, size, description and check results.",
                          obj({"number": I, "repo": S}, ["number"]), self.pull_request, group="deploy"))
        registry.add(Tool("gh_pull_files", "List the files a GitHub pull request changes, each with its diff.",
                          obj({"number": I, "repo": S, "max_patch_lines": I}, ["number"]), self.pull_files, group="deploy"))


# --------------------------------------------------------------- Netlify
def detect_netlify_site(root: Path) -> str | None:
    """The site id that 'netlify link' saves in .netlify/state.json."""
    try:
        data = json.loads((root / ".netlify" / "state.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    site = data.get("siteId") if isinstance(data, dict) else None
    return site if isinstance(site, str) and site else None


class NetlifyTools:
    def __init__(self, integrations: Integrations, http: HttpClient, root: Path):
        self.token = integrations.netlify_token
        self.site_id = integrations.netlify_site_id or detect_netlify_site(root)
        self.http = http

    def _get(self, path: str, params: dict | None = None) -> Any:
        try:
            return self.http.get_json(f"{NETLIFY_API}{path}", params=params,
                                      headers={"Authorization": f"Bearer {self.token}"})
        except HttpError as e:
            hint = " Check that NETLIFY_AUTH_TOKEN is valid." if e.status in (401, 403) else ""
            raise ToolError(f"Netlify API error {e.status}: {e}{hint}") from e

    def _site(self, site: str | None) -> str:
        site = site or self.site_id
        if not site:
            raise ToolError("No Netlify site chosen. Pass site (an id or name from netlify_sites), "
                            "or set NETLIFY_SITE_ID.")
        return site

    def sites(self, limit: int = 20) -> str:
        data = self._get("/sites", {"filter": "all", "per_page": max(1, min(int(limit), 100))})
        rows = [f"- {x.get('name')} (id {x.get('id')}) {x.get('ssl_url') or x.get('url') or ''}".rstrip()
                for x in data or []]
        return "\n".join(rows) or "No Netlify sites found."

    def deploys(self, site: str | None = None, state: str | None = None, limit: int = 10) -> str:
        data = self._get(f"/sites/{_segment(self._site(site))}/deploys", {"per_page": max(1, min(int(limit), 50))})
        rows = []
        for d in data or []:
            if state and d.get("state") != state:
                continue
            rows.append(
                f"- {d.get('id')} | {d.get('state')} | {d.get('context') or ''} | {d.get('created_at')} | "
                f"branch {d.get('branch') or 'n/a'} @ {(d.get('commit_ref') or '')[:7]}"
                + (f" | \"{_subject(d.get('title'))}\"" if d.get("title") else "")
                + (f" | error: {_short(d.get('error_message'), 200)}" if d.get("error_message") else "")
            )
        return "\n".join(rows) or _nothing("Netlify deploys", state=state)

    def deploy(self, deploy_id: str) -> str:
        d = self._get(f"/deploys/{_segment(deploy_id)}")
        summary = d.get("summary") or {}
        messages = [f"  - {m.get('type')}: {m.get('title')} {_short(m.get('description'), 200)}"
                    for m in summary.get("messages") or [] if isinstance(m, dict)]
        fields = {
            "id": d.get("id"), "site": d.get("name"), "state": d.get("state"), "context": d.get("context"),
            "branch": d.get("branch"), "commit": d.get("commit_ref"), "title": d.get("title"),
            "created": d.get("created_at"), "published": d.get("published_at"),
            "build seconds": d.get("deploy_time"), "url": d.get("deploy_ssl_url") or d.get("deploy_url"),
            "error": d.get("error_message"), "framework": d.get("framework"),
        }
        out = "\n".join(f"{k}: {v}" for k, v in fields.items() if v not in (None, "", []))
        if messages:
            out += "\nmessages:\n" + "\n".join(messages)
        if d.get("state") == "error":
            out += ("\nThe full build log is in the Netlify UI; read the error above, then the build command "
                    "and config (netlify.toml, package.json) in this repo.")
        return out

    def register(self, registry: Registry) -> None:
        S, I = {"type": "string"}, {"type": "integer"}

        def obj(props, req=None):
            return {"type": "object", "properties": props, "required": req or []}

        registry.add(Tool("netlify_sites", "List the Netlify sites this token can see.",
                          obj({"limit": I}), self.sites, group="deploy"))
        registry.add(Tool("netlify_deploys", "List recent Netlify deploys for a site (default: NETLIFY_SITE_ID or "
                          "the linked site). state can be error, ready, building, etc.",
                          obj({"site": S, "state": S, "limit": I}), self.deploys, group="deploy"))
        registry.add(Tool("netlify_deploy", "Show one Netlify deploy: state, error message, commit and build "
                          "summary.", obj({"deploy_id": S}, ["deploy_id"]), self.deploy, group="deploy"))


# ---------------------------------------------------------------- Sentry
class SentryTools:
    def __init__(self, integrations: Integrations, http: HttpClient):
        self.token = integrations.sentry_token
        self.org = integrations.sentry_org
        self.project = integrations.sentry_project
        self.api = f"{integrations.sentry_url.rstrip('/')}/api/0"
        self.http = http

    def _get(self, path: str, params: dict | None = None) -> Any:
        try:
            return self.http.get_json(f"{self.api}{path}", params=params,
                                      headers={"Authorization": f"Bearer {self.token}"})
        except HttpError as e:
            hint = " Check SENTRY_AUTH_TOKEN (scopes event:read, project:read) and SENTRY_ORG." \
                if e.status in (401, 403) else ""
            raise ToolError(f"Sentry API error {e.status}: {e}{hint}") from e

    def issues(self, project: str | None = None, query: str = "is:unresolved", period: str = "24h",
               sort: str = "date", limit: int = 10) -> str:
        if period not in ("1h", "24h", "7d", "14d", "30d", "90d"):
            raise ToolError("period must be one of 1h, 24h, 7d, 14d, 30d or 90d")
        if sort not in ("date", "new", "freq", "user"):
            raise ToolError("sort must be date, new, freq or user")
        project = project or self.project
        params = {"query": query, "statsPeriod": period, "sort": sort, "limit": max(1, min(int(limit), 50))}
        if project:
            params["project"] = project
        # Not /projects/{org}/{project}/issues/: it is deprecated and accepts only 24h and 14d.
        data = self._get(f"/organizations/{self.org}/issues/", params)
        rows = [
            f"- {x.get('id')} {x.get('shortId') or ''} | {x.get('level')} | {_short(x.get('title'), 120)} | "
            f"in {x.get('culprit') or 'n/a'} | {x.get('count')} events, {x.get('userCount')} users | "
            f"last {x.get('lastSeen')} | first {x.get('firstSeen')}"
            for x in data or []
        ]
        return "\n".join(rows) or f"No Sentry issues match '{query}' in the last {period}."

    def latest_event(self, issue_id: str, frames: int = 12) -> str:
        e = self._get(f"/organizations/{self.org}/issues/{_segment(issue_id)}/events/latest/")
        out = [f"issue {issue_id}: {_short(e.get('title'), 200)}",
               f"event {e.get('eventID') or e.get('id')} at {e.get('dateCreated')}"]
        tags = {t.get("key"): t.get("value") for t in e.get("tags") or [] if isinstance(t, dict)}
        for key in ("release", "environment", "transaction", "url", "browser", "runtime"):
            if tags.get(key):
                out.append(f"{key}: {tags[key]}")
        for entry in e.get("entries") or []:
            if entry.get("type") != "exception":
                continue
            for exc in (entry.get("data") or {}).get("values") or []:
                out.append(f"\n{exc.get('type')}: {_short(exc.get('value'), 400)}")
                stack = ((exc.get("stacktrace") or {}).get("frames") or [])
                in_app = [f for f in stack if f.get("inApp")] or stack
                for f in in_app[-int(frames):][::-1]:  # innermost first
                    where = f.get("filename") or f.get("absPath") or f.get("module") or "?"
                    out.append(f"  at {f.get('function') or '?'} ({where}:{f.get('lineNo')})"
                               + ("" if f.get("inApp") else " [library]"))
                    line = next((c[1] for c in f.get("context") or [] if c and c[0] == f.get("lineNo")), None)
                    if line:
                        out.append(f"      {line.strip()}")
        if len(out) == 2:
            out.append(_short(e.get("message") or (e.get("metadata") or {}).get("value"), 600))
        return "\n".join(out)

    def register(self, registry: Registry) -> None:
        S, I = {"type": "string"}, {"type": "integer"}

        def obj(props, req=None):
            return {"type": "object", "properties": props, "required": req or []}

        registry.add(Tool("sentry_issues", "List Sentry issues (errors in production) for the project "
                          "(default SENTRY_PROJECT, else the whole org). query uses Sentry search, e.g. "
                          "'is:unresolved level:error'.",
                          obj({"project": S, "query": S, "period": {**S, "enum": ["1h", "24h", "7d", "14d", "30d", "90d"]},
                               "sort": {**S, "enum": ["date", "new", "freq", "user"]}, "limit": I}),
                          self.issues, group="deploy"))
        registry.add(Tool("sentry_latest_event", "Show the latest event of a Sentry issue: the exception, "
                          "the in-app stack frames with file:line, and tags such as release.",
                          obj({"issue_id": S, "frames": I}, ["issue_id"]), self.latest_event, group="deploy"))


def register_deploy_tools(registry: Registry, integrations: Integrations, http: HttpClient, root: Path) -> list[str]:
    """Register whichever integrations have credentials. Returns their names."""
    enabled = []
    if integrations.vercel:
        VercelTools(integrations, http).register(registry)
        enabled.append("Vercel")
    if integrations.supabase:
        SupabaseTools(integrations, http).register(registry)
        enabled.append("Supabase")
    if integrations.netlify:
        NetlifyTools(integrations, http, root).register(registry)
        enabled.append("Netlify")
    if integrations.github:
        GitHubCITools(integrations, http, root).register(registry)
        enabled.append("GitHub Actions")
    if integrations.sentry:
        SentryTools(integrations, http).register(registry)
        enabled.append("Sentry")
    return enabled
