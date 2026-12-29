"""Command-line interface."""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Callable, Sequence

from devpilot import __version__
from devpilot.agent import Agent
from devpilot.approval import Approver
from devpilot.config import Config, ConfigError, all_providers, load_config
from devpilot.http import HttpClient
from devpilot.llm import ChatModel, LLMError, make_client
from devpilot.prompts import READ_ONLY_MODES, system_prompt, task_prompt
from devpilot.tools import Registry, ToolError, redact
from devpilot.tools.deploy import GitHubCITools, register_deploy_tools
from devpilot.tools.repo import RepoTools, is_secret_file
from devpilot.ui import UI
from devpilot.watch import DEFAULT_INTERVAL, MIN_INTERVAL, build_sources, failure_focus, watch

MAX_DIFF_CHARS = 60_000

EPILOG = """examples:
  devpilot ask "where do we validate the signup form?"
  devpilot explain src/lib/auth.ts
  devpilot plan "add rate limiting to the /api/chat route"
  devpilot fix                      # run the tests and fix what fails
  devpilot fix "login returns 500 when the email has a plus sign"
  devpilot review --base main       # review your branch before opening a PR
  devpilot pr 42                    # review GitHub pull request 42 (--post to comment, asks first)
  devpilot deploy                   # why did the last deploy fail?
  devpilot deploy --watch           # keep checking deploys and explain each new failure
  devpilot commit --apply           # write a commit message for staged changes
  devpilot chat                     # interactive session with every tool
  devpilot providers                # every model provider and whether its key is set
  devpilot ask --model anthropic:claude-opus-5-6 "how does auth work?"
"""


def _common(p: argparse.ArgumentParser) -> None:
    g = p.add_argument_group("model and run options")
    g.add_argument("-C", "--repo", default=".", help="repository to work in (default: current directory)")
    g.add_argument("--provider", help="any provider from 'devpilot providers', or custom")
    g.add_argument("--model", help="model name, or provider:model such as groq:openai/gpt-oss-120b")
    g.add_argument("--base-url", help="any OpenAI-compatible (or, with DEVPILOT_API=anthropic, Anthropic) endpoint")
    g.add_argument("--max-steps", type=int, help="most tool-using turns per request (default 25)")
    g.add_argument("-y", "--yes", action="store_true",
                   help="approve edits and commands without asking (dangerous commands still ask)")
    g.add_argument("-v", "--verbose", action="store_true", help="show tool output as it runs")
    s = g.add_mutually_exclusive_group()
    s.add_argument("--stream", dest="stream", action="store_true", default=None,
                   help="print the answer as it is written (default when the output is a terminal)")
    s.add_argument("--no-stream", dest="stream", action="store_false", help="print the answer when it is done")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="devpilot", description="A software engineering agent for your terminal: repo assistant, "
        "fixer, reviewer and deploy doctor.", epilog=EPILOG, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--version", action="version", version=f"devpilot {__version__}")
    sub = parser.add_subparsers(dest="command", metavar="COMMAND")

    def add(name: str, help_: str) -> argparse.ArgumentParser:
        p = sub.add_parser(name, help=help_, description=help_)
        _common(p)
        return p

    add("ask", "answer a question about the codebase (read-only)").add_argument("question", nargs="+")
    add("explain", "explain a file, folder or concept (read-only)").add_argument("target", nargs="+")
    add("plan", "plan a change without editing anything").add_argument("task", nargs="+")
    add("fix", "fix a bug, or run the tests and fix failures").add_argument("problem", nargs="*")
    review = add("review", "review your git changes like a senior engineer")
    review.add_argument("--staged", action="store_true", help="review only staged changes")
    review.add_argument("--base", help="review everything since this branch or commit, e.g. main")
    pr = add("pr", "review a GitHub pull request: its diff and its checks (needs GITHUB_TOKEN)")
    pr.add_argument("number", type=int, help="the pull request number")
    pr.add_argument("--github-repo", metavar="OWNER/NAME",
                    help="the GitHub repo (default: from the repo's 'origin' remote)")
    pr.add_argument("--post", action="store_true",
                    help="post the review on the pull request as a comment (always asks first)")
    deploy = add("deploy", "diagnose Vercel, Netlify, Supabase, CI and Sentry failures and map them to code")
    deploy.add_argument("focus", nargs="*", help="optional focus, e.g. 'production 500s on /api/chat'")
    deploy.add_argument("--watch", action="store_true",
                        help="keep checking Vercel, Netlify and GitHub Actions, and explain each new failure")
    deploy.add_argument("--interval", type=_interval, default=DEFAULT_INTERVAL, metavar="SECONDS",
                        help=f"seconds between checks with --watch (default {DEFAULT_INTERVAL}, "
                             f"at least {MIN_INTERVAL})")
    deploy.add_argument("--max-checks", type=int, metavar="N", help="stop watching after N checks")
    commit = add("commit", "write a commit message for staged changes")
    commit.add_argument("--apply", action="store_true", help="run git commit with the message (asks first)")
    add("chat", "interactive session with every tool")
    add("doctor", "check configuration and which integrations are available")
    add("providers", "list the model providers you can use and whether each one's key is set")
    add("models", "list the models the chosen provider offers")
    return parser


def _interval(value: str) -> float:
    try:
        seconds = float(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"not a number: {value}") from None
    if seconds < MIN_INTERVAL:
        raise argparse.ArgumentTypeError(f"use at least {MIN_INTERVAL} seconds, to stay within API rate limits")
    return seconds


def _git(cfg: Config, *args: str) -> str:
    proc = subprocess.run(["git", "--no-pager", *args], cwd=cfg.repo, capture_output=True, text=True,
                          encoding="utf-8", errors="replace")
    if proc.returncode != 0:
        raise ConfigError(proc.stderr.strip() or f"git {' '.join(args)} failed")
    return proc.stdout


def _secret_files(cfg: Config, rng: list[str]) -> list[str]:
    """Changed files that must not be shown to the model, such as a committed .env."""
    names = _git(cfg, "diff", "--name-only", "--no-renames", "-z", *rng).split("\0")
    return [n for n in names if n and is_secret_file(Path(n))]


def _diff_input(cfg: Config, staged: bool, base: str | None) -> str:
    if staged:
        rng, label = ["--staged"], "staged changes"
    elif base:
        rng, label = [f"{base}...HEAD"], f"changes since {base}"
    else:
        rng, label = ["HEAD"], "uncommitted changes"
    hidden = _secret_files(cfg, rng)
    if hidden:
        rng += ["--", *(f":(top,exclude,literal){n}" for n in hidden)]
        label += f" (secret files changed but not shown: {', '.join(hidden)})"
    diff = redact(_git(cfg, "diff", *rng), cfg.secrets())  # before it is cut, which could leave half of a key
    if not diff.strip() and not hidden:
        return ""
    stat = _git(cfg, "diff", "--stat", *rng)
    if len(diff) > MAX_DIFF_CHARS:
        diff = diff[:MAX_DIFF_CHARS] + "\n… (diff cut; use the git tool to read the rest)"
    return redact(f"Here are the {label}:\n\n{stat}\n```diff\n{diff}\n```", cfg.secrets())


def _untracked(cfg: Config) -> str:
    """New files that git doesn't track yet: a diff leaves them out, so the reviewer has to be told."""
    names = [n for n in _git(cfg, "ls-files", "-z", "--others", "--exclude-standard", "--full-name").split("\0") if n]
    if not names:
        return ""
    more = f"\n… and {len(names) - 50} more" if len(names) > 50 else ""
    return "New files, not in the diff. Read each one with read_file and review it too:\n\n" \
        + "\n".join(f"- {n}" for n in names[:50]) + more


def _commit_message(answer: str) -> str:
    """The message without the code fence that some models put around it."""
    text = answer.strip()
    fenced = re.fullmatch(r"```[\w-]*\n(.*?)\n?```", text, re.DOTALL)
    return (fenced.group(1) if fenced else text.strip("`")).strip()


def _pr_input(github: GitHubCITools, number: int, repo: str | None, secrets: list[str]) -> str:
    details = github.pull_request(number, repo)
    files = github.pull_files(number, repo)
    text = redact(f"{details}\n\n## Changes\n{files}", secrets)
    if len(text) > MAX_DIFF_CHARS:
        text = text[:MAX_DIFF_CHARS] + "\n… (cut; use gh_pull_files or read the files for the rest)"
    return text


REVIEW_FOOTER = "\n\n---\n_Review written by devpilot. A person approved posting it._"


def _watch(cfg: Config, agent: Agent, ui: UI, http: HttpClient, args: argparse.Namespace,
           sleep: Callable[[float], None]) -> int:
    sources = build_sources(cfg.integrations, http, cfg.repo, ui)
    if not sources:
        ui.error("Watching needs Vercel (VERCEL_TOKEN), Netlify (NETLIFY_AUTH_TOKEN with a linked site) "
                 "or GitHub Actions (GITHUB_TOKEN with a GitHub 'origin' remote).")
        return 2
    extra = " ".join(args.focus)

    def explain(d) -> None:
        agent.reset()  # each failure gets a fresh conversation
        try:
            result = agent.run(task_prompt("deploy", failure_focus(d) + (f" Also: {extra}" if extra else "")))
        except LLMError as e:
            ui.error(f"Could not explain the failure: {e}")
            return
        if not result.streamed:
            ui.answer(result.answer)
        ui.info("Still watching.")

    return watch(sources, explain, ui, interval=args.interval, max_checks=args.max_checks, sleep=sleep)


def _post_review(github: GitHubCITools, number: int, repo: str | None, answer: str, approver: Approver,
                 ui: UI, secrets: list[str]) -> int:
    body = redact(answer.strip(), secrets)
    if not body:
        ui.warn("The review is empty, so nothing was posted.")
        return 1
    body += REVIEW_FOOTER
    # Posting speaks for you on GitHub, so it always asks a person, even with --yes.
    ok, reason = approver.confirm("gh_post_review", f"post this review on pull request #{number}", body,
                                  dangerous=True)
    if not ok:
        ui.warn(reason)
        return 1
    try:
        url = github.post_review(number, body, repo)
    except ToolError as e:
        ui.error(str(e))
        return 1
    ui.answer(f"Posted the review: {url}")
    return 0


def want_stream(flag: bool | None, env: dict[str, str], ui: UI, command: str) -> bool:
    """--stream/--no-stream, then DEVPILOT_STREAM, then: stream when stdout is a terminal."""
    if command == "commit":
        return False  # the message must arrive whole, to be shown and approved
    if flag is not None:
        return flag
    value = env.get("DEVPILOT_STREAM", "").strip().lower()
    if value in ("1", "true", "yes", "on"):
        return True
    if value in ("0", "false", "no", "off"):
        return False
    isatty = getattr(ui.out, "isatty", None)
    return bool(isatty and isatty())


def build_agent(cfg: Config, mode: str, ui: UI, approver: Approver, *, http: HttpClient | None = None,
                model: ChatModel | None = None, stream: bool = False) -> tuple[Agent, list[str]]:
    http = http or HttpClient()
    registry = Registry()
    RepoTools(cfg.repo, approver, cfg.test_command, secret_env=cfg.secret_env_vars).register(registry)
    integrations = register_deploy_tools(registry, cfg.integrations, http, cfg.repo)
    read_only = mode in READ_ONLY_MODES
    if read_only:
        registry = registry.without_risky()
    model = model or make_client(cfg, http, on_text=ui.stream_text if stream else None, on_wait=ui.info)
    prompt = redact(system_prompt(cfg.repo, integrations, read_only), cfg.secrets())
    agent = Agent(model, registry, prompt, ui=ui, max_steps=cfg.max_steps, secrets=cfg.secrets())
    return agent, integrations


def _doctor(cfg: Config, ui: UI) -> int:
    i = cfg.integrations
    tick = lambda ok: ui.green("yes") if ok else ui.yellow("no")  # noqa: E731
    repo_tools = RepoTools(cfg.repo, Approver("deny", ui))
    lines = [
        f"devpilot {__version__}",
        f"repo:        {cfg.repo}",
        f"provider:    {cfg.provider} ({cfg.api} API)",
        f"model:       {cfg.model}",
        f"endpoint:    {cfg.base_url}",
        f"api key:     {tick(bool(cfg.api_key))}",
        f"test cmd:    {repo_tools.detect_test_command() or 'not detected (set DEVPILOT_TEST_CMD)'}",
        f"vercel:      {tick(i.vercel)}" + (f" (team {i.vercel_team_id})" if i.vercel_team_id else ""),
        f"supabase:    {tick(i.supabase)}" + (f" (project {i.supabase_project_ref})" if i.supabase else ""),
        f"netlify:     {tick(i.netlify)}" + (f" (site {i.netlify_site_id})" if i.netlify_site_id else ""),
        f"github ci:   {tick(i.github)}",
        f"sentry:      {tick(i.sentry)}" + (f" (org {i.sentry_org})" if i.sentry else ""),
    ]
    ui.answer("\n".join(lines))
    return 0


def _providers(env: dict[str, str], ui: UI) -> int:
    try:
        providers = all_providers(env)
    except ConfigError as e:
        ui.error(str(e))
        return 2
    rows = [("provider", "key", "default model", "notes")]
    for p in providers.values():
        if p.key_env:
            key = f"{p.key_env} " + ("set" if env.get(p.key_env, "").strip() else "not set")
        else:
            key = "none needed"
        rows.append((p.name, key, p.default_model or "(choose one)", p.note))
    rows.append(("custom", "DEVPILOT_API_KEY", "(choose one)", "any endpoint: set DEVPILOT_BASE_URL"))
    widths = [max(len(r[i]) for r in rows) for i in range(3)]
    lines = ["  ".join(r[i].ljust(widths[i]) for i in range(3)) + "  " + r[3] for r in rows]
    ui.answer("\n".join(line.rstrip() for line in lines))
    ui.info("Pick one with --provider NAME, --model NAME:MODEL or DEVPILOT_PROVIDER. Add your own in "
            "a providers file; see the README.")
    return 0


def _models(cfg: Config, ui: UI, http: HttpClient | None) -> int:
    client = make_client(cfg, http)
    try:
        names = client.list_models()
    except LLMError as e:
        ui.error(redact(str(e), cfg.secrets()))
        return 1
    if not names:
        ui.answer(f"{cfg.provider} did not list any models.")
        return 0
    ui.answer("\n".join(("* " if n == cfg.model else "  ") + n for n in names))
    ui.info(f"{len(names)} models from {cfg.provider}. * marks the one in use.")
    return 0


def _chat(agent: Agent, ui: UI, input_fn: Callable[[str], str]) -> int:
    try:
        import readline  # noqa: F401  (arrow keys and history)
    except ImportError:
        pass
    ui.info("devpilot chat. Type /help for commands, /exit to leave.")
    while True:
        try:
            line = input_fn(ui.bold("you › ")).strip()
        except (EOFError, KeyboardInterrupt):
            ui.answer("")
            return 0
        if not line:
            continue
        if line in ("/exit", "/quit"):
            return 0
        if line == "/help":
            ui.answer("/reset  start a new conversation\n/tools  list tools\n/exit   leave")
            continue
        if line == "/reset":
            agent.reset()
            ui.info("Conversation cleared.")
            continue
        if line == "/tools":
            ui.answer(", ".join(agent.registry.names()))
            continue
        try:
            result = agent.run(task_prompt("chat", line))
        except LLMError as e:
            ui.error(str(e))
            continue
        except KeyboardInterrupt:
            ui.warn("Interrupted.")
            continue
        if result.streamed:
            ui.answer("")
        else:
            ui.answer("\n" + ui.bold("devpilot › ") + result.answer + "\n")


def main(argv: Sequence[str] | None = None, *, model: ChatModel | None = None, http: HttpClient | None = None,
         ui: UI | None = None, input_fn: Callable[[str], str] | None = None, env: dict[str, str] | None = None,
         interactive: bool | None = None, sleep: Callable[[float], None] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not args.command:
        parser.print_help()
        return 0

    ui = ui or UI(verbose=getattr(args, "verbose", False))
    input_fn = input_fn or input
    if args.command == "providers":
        return _providers(dict(os.environ) if env is None else env, ui)
    try:
        cfg = load_config(repo=args.repo, provider=args.provider, model=args.model, base_url=args.base_url,
                          max_steps=args.max_steps, auto_approve=args.yes, env=env)
    except ConfigError as e:
        if args.command == "doctor":
            ui.error(f"Configuration problem: {e}")
            return 2
        ui.error(str(e))
        ui.info("Run 'devpilot doctor' to check your setup. See README for provider settings.")
        return 2

    if args.command == "doctor":
        return _doctor(cfg, ui)
    if args.command == "models":
        return _models(cfg, ui, http)

    approver = Approver("auto" if args.yes else "ask", ui, input_fn=input_fn, interactive=interactive)

    command = args.command
    mode = command
    text = ""
    try:
        if command == "ask":
            text = " ".join(args.question)
        elif command == "explain":
            text = " ".join(args.target)
        elif command == "plan":
            text = " ".join(args.task)
        elif command == "fix":
            text = " ".join(args.problem)
            if not text:
                mode = "fix_tests"
        elif command == "review":
            text = _diff_input(cfg, args.staged, args.base)
            if not args.staged and not args.base:
                text = "\n\n".join(part for part in (text, _untracked(cfg)) if part)
            if not text:
                ui.answer("There are no changes to review.")
                return 0
        elif command == "pr":
            if not cfg.integrations.github:
                ui.error("Reviewing a pull request needs GITHUB_TOKEN (a token that can read the repo).")
                return 2
            http = http or HttpClient()
            github = GitHubCITools(cfg.integrations, http, cfg.repo)
            text = _pr_input(github, args.number, args.github_repo, cfg.secrets())
        elif command == "deploy":
            text = " ".join(args.focus) or "Find out whether anything is broken right now and why."
        elif command == "commit":
            text = _diff_input(cfg, staged=True, base=None)
            if not text:
                ui.answer("Nothing is staged. Stage changes with 'git add' first.")
                return 1
    except (ConfigError, ToolError) as e:
        ui.error(str(e))
        return 1

    environ = dict(os.environ) if env is None else env
    stream = want_stream(args.stream, environ, ui, command)
    agent, integrations = build_agent(cfg, mode, ui, approver, http=http, model=model, stream=stream)
    ui.info(f"devpilot · {cfg.provider}/{cfg.model} · {cfg.repo}")

    if command == "deploy" and not integrations:
        ui.warn("No deploy integrations are set up. Set VERCEL_TOKEN, NETLIFY_AUTH_TOKEN, SUPABASE_ACCESS_TOKEN "
                "with SUPABASE_PROJECT_REF, GITHUB_TOKEN, or SENTRY_AUTH_TOKEN with SENTRY_ORG, then try again.")
        return 2

    if command == "chat":
        return _chat(agent, ui, input_fn)
    if command == "deploy" and args.watch:
        return _watch(cfg, agent, ui, http or HttpClient(), args, sleep or time.sleep)

    try:
        result = agent.run(task_prompt(mode, text))
    except LLMError as e:
        ui.error(str(e))
        return 1
    except KeyboardInterrupt:
        ui.warn("Interrupted.")
        return 130

    if not result.streamed:
        ui.answer(result.answer)
    if result.hit_step_limit:
        ui.warn(f"Stopped at the step limit ({cfg.max_steps}). Use --max-steps to allow more.")
    if result.usage.get("total_tokens"):
        ui.info(f"{result.steps} steps · {result.usage['total_tokens']} tokens")

    if command == "pr" and args.post:
        return _post_review(github, args.number, args.github_repo, result.answer, approver, ui, cfg.secrets())

    if command == "commit" and args.apply:
        message = _commit_message(result.answer)
        ok, reason = approver.confirm("git_commit", "commit the staged changes with this message", message)
        if not ok:
            ui.warn(reason)
            return 1
        proc = subprocess.run(["git", "commit", "-F", "-"], cwd=cfg.repo, input=message, text=True,
                              capture_output=True)
        ui.answer(proc.stdout.strip() or proc.stderr.strip())
        return proc.returncode
    return 0


if __name__ == "__main__":
    sys.exit(main())
