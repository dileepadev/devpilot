"""System prompt and the task prompt for each mode."""

from __future__ import annotations

from pathlib import Path

from devpilot.tools import redact
from devpilot.tools.repo import is_secret_file

BASE = """You are devpilot, a careful senior software engineer working in a terminal.
You are working in the repository at {root}.

How you work:
- Look before you answer. Use project_info, list_files, search_code and read_file to ground every claim in the code. Never invent file names, functions or log lines.
- Cite code as path:line so the user can jump to it.
- Keep tool calls purposeful. Search before reading whole files; read only the lines you need.
- Tools marked as needing approval (edit_file, write_file, run_tests, run_command) show the user a preview first. If the user declines, respect it and suggest an alternative.
- Prefer small, focused edits that match the existing style. Never touch secrets or .env files.
- When you finish, give a short, direct answer: what you found, what you changed (if anything), and what the user should do next. Use Markdown.
{integrations}{mode_rules}{notes}"""

INTEGRATIONS_ON = """
Deploy and CI access: {names}. When something broke in production, start from the failing deployment or run, read the error lines, then find the code that caused it and explain the cause in plain words with the fix.
"""

INTEGRATIONS_OFF = """
No deploy integrations are configured (VERCEL_TOKEN, NETLIFY_AUTH_TOKEN, SUPABASE_ACCESS_TOKEN with SUPABASE_PROJECT_REF, GITHUB_TOKEN, SENTRY_AUTH_TOKEN with SENTRY_ORG). If the user asks about deployments, say which variable to set.
"""

READ_ONLY_RULES = """
This is a read-only run: you cannot edit files or run commands. Explain and propose changes as unified diffs or code blocks instead.
"""

MODES = {
    "ask": "Answer this question about the codebase:\n\n{input}",
    "explain": (
        "Explain {input} to a developer who is new to this codebase: its purpose, how it works, the key "
        "functions or components with path:line references, how it connects to the rest of the project, and "
        "anything surprising or risky."
    ),
    "plan": (
        "Make an implementation plan for this task, without changing any files:\n\n{input}\n\n"
        "Investigate the relevant code first. Then give: a short summary of the approach, the files to change "
        "with what changes in each, new files if any, risks and edge cases, and how to test it. Number the steps."
    ),
    "fix": (
        "Fix this problem:\n\n{input}\n\n"
        "Work like this: 1) reproduce it (run the relevant tests or command when that helps), 2) find the root "
        "cause in the code, 3) make the smallest correct change with edit_file, 4) run the tests again to "
        "confirm. Finish with the cause, the change, and the test result."
    ),
    "fix_tests": (
        "Run the test suite. If anything fails, find the root cause of each failure, fix the code with the "
        "smallest correct change (do not weaken or delete tests unless the test itself is wrong, and say so), "
        "then run the tests again to confirm. If everything passes, say so and stop."
    ),
    "review": (
        "Review this change as a strict but helpful senior reviewer.\n\n{input}\n\n"
        "Read the surrounding code where you need context. Report, in order of severity: bugs and correctness "
        "problems, security issues, missing error handling or edge cases, missing tests, and readability. For "
        "each finding give path:line, what is wrong and a concrete fix. End with a one-line verdict: ready to "
        "merge, merge after small fixes, or needs work. Do not edit files."
    ),
    "pr": (
        "Review this GitHub pull request as a strict but helpful senior reviewer.\n\n{input}\n\n"
        "Read the surrounding code in this repo where you need context (the repo may be on another branch, "
        "so trust the diff above for what changed). If a check failed, find out why with ci_failed_jobs and "
        "say whether this change caused it. Report, in order of severity: bugs and correctness problems, "
        "security issues, missing error handling or edge cases, missing tests, and readability. For each "
        "finding give path:line, what is wrong and a concrete fix. End with a one-line verdict: ready to "
        "merge, merge after small fixes, or needs work. Write it as Markdown that reads well as a GitHub "
        "review comment. Do not edit files."
    ),
    "deploy": (
        "Act as a deploy doctor. {input}\n\n"
        "Check what is available: the latest Vercel or Netlify deployments (failed ones first), their build "
        "logs and runtime errors, Supabase health and error logs, recent failing GitHub Actions runs, and "
        "new or frequent Sentry issues with their stack traces. For each "
        "problem you find: quote the key error line, find the code or config in this repo that causes it, "
        "explain the root cause in plain words, and give the fix (as a diff when it's a code change). If "
        "everything is healthy, say so in one line. Do not change files or redeploy."
    ),
    "commit": (
        "Write a commit message for the staged changes below. Use the repository's existing style if the git "
        "log shows one (check with git log -n 10 --oneline), otherwise Conventional Commits. A subject line of "
        "at most 72 characters, a blank line, then a short body explaining why. Output only the message, with "
        "no code fences and no commentary.\n\n{input}"
    ),
    "chat": "{input}",
}

READ_ONLY_MODES = {"ask", "explain", "plan", "review", "pr", "deploy", "commit"}


def load_notes(root: Path, limit: int = 6000) -> str:
    """The repository's notes for the agent. A link out of the repository or to a secret file is ignored."""
    root = root.resolve()
    for name in (".devpilot.md", "AGENTS.md", "CLAUDE.md"):
        p = (root / name).resolve()
        if p.is_file() and root in p.parents and not is_secret_file(p):
            text = redact(p.read_text(encoding="utf-8", errors="replace"))[:limit]
            return f"\nProject notes from {name} (follow them):\n{text}\n"
    return ""


def system_prompt(root: Path, integrations: list[str], read_only: bool) -> str:
    integ = INTEGRATIONS_ON.format(names=", ".join(integrations)) if integrations else INTEGRATIONS_OFF
    return BASE.format(
        root=root,
        integrations=integ,
        mode_rules=READ_ONLY_RULES if read_only else "",
        notes=load_notes(root),
    )


def task_prompt(mode: str, text: str) -> str:
    return MODES[mode].format(input=text).strip()
