# devpilot: agent instructions

Before starting a task, read the [README](README.md) and the GitHub issue you are working on. The work order is in the GitHub issues: phases under #1, `priority: must` first.

## Rules

- Python 3.10 or newer. The package has **no runtime dependencies**; use the standard library. Only `pytest` is a dev dependency. Don't add a dependency that the issue doesn't ask for.
- Run `pytest` before every commit. Tests never touch the network or a real model: use the fake model and fake transport in `tests/conftest.py`.
- Never hardcode or commit API keys or tokens. Keys come from environment variables only (see `.env.example`), and `.env` stays out of git.
- Every tool that changes files or runs commands goes through the approval gate (`devpilot/approval.py`). Never add a way around it.
- Read-only modes (`ask`, `explain`, `plan`, `review`, `pr`, `deploy`, `commit`) must never get risky tools.
- File tools stay inside the repository root and never read secret files. Tool output is redacted before it reaches the model or the terminal.
- New dangerous command patterns go in `DANGEROUS_PATTERNS`, with a test.
- Keep it simple: one OpenAI-compatible client for every provider that speaks that protocol, plus the native Anthropic client in `devpilot/llm.py`; small typed functions, no global mutable state. Add a provider as a preset in `devpilot/config.py`, not as a new client.
- Every Markdown file must pass [markdownlint](https://github.com/DavidAnson/markdownlint) with no warnings, using the repo config `.markdownlint.jsonc` (default rules, with MD013 line length off). Fix the content instead of disabling rules. Write placeholders as `[placeholder]` or in backticks, never as bare `<placeholder>` (MD033).
- The only exception is a one-line file that can't be fixed, such as `CLAUDE.md` (just `@AGENTS.md`): it may use `<!-- markdownlint-disable-next-line <rule> -->` for that one rule. Never disable a rule for a whole file or folder, and don't turn off more rules in `.markdownlint.jsonc`.

## Workflow for every task

1. A GitHub issue with acceptance criteria, written from its matching template in `.github/ISSUE_TEMPLATE/`, with the template's title prefix.
2. Propose a plan first; wait for approval.
3. Implement on a branch.
4. The human reviews the diff and runs the tests, then fixes or rejects.
5. Small PRs only, using Conventional Commits. Follow `BRANCH_NAMING_GUIDELINES.md`, `COMMIT_MESSAGE_GUIDELINES.md` and `PULL_REQUEST_GUIDELINES.md`, fill in the **Safety impact** section of the PR template, and verify its checklist (see [Pull request checklist](#pull-request-checklist)).

## Pull request checklist

The agent verifies and ticks every item in the PR template's checklist except the last. Check each item against the actual change, as a reviewer would; never tick from habit:

- Tick an item only after checking it: read the diff, run the command, or read the guideline the item names.
- If an item doesn't apply, tick it and give the reason, e.g. `(n/a: no new tool)`.
- If an item fails, or you can't tell, leave it unticked and explain why under **Additional Comments**.

The last item ("If a coding agent helped, I can explain every line") is the maintainer's; never tick it. A ticked checklist doesn't replace the human review in step 4 or the tasks in [Never delegated to an agent](#never-delegated-to-an-agent).

## Commits and pushes

Never commit or push without the maintainer's explicit approval. Before every commit, stage the files, then show:

1. the full commit message;
2. the files being committed (`git diff --staged --stat`);
3. the lines being committed (`git diff --staged`). If the diff is too long to read in chat, show the per-file line counts and say how to view the full diff;
4. whether it will be pushed, and to which remote and branch.

Then wait. Approval covers only that commit and push; ask again for the next one.

## Never delegated to an agent

- security review of the approval gate, sandbox and redaction;
- testing with real API keys and real Vercel, Supabase or GitHub accounts;
- the final README claims;
- releases and tags.

Never commit code that can't be explained line by line.
