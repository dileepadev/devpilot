# Changelog

All notable changes to this project are documented in this file.

Changes are organized into the following categories:

- **Added:** New features or functionality introduced to the project.
- **Changed:** Modifications to existing functionality that do not add new features.
- **Fixed:** Bug fixes that resolve issues or correct unintended behavior.
- **Removed:** Features or components that have been removed from the project.

See [VERSIONING.md](VERSIONING.md) for the release process.

## [Unreleased]

- Changes for the next release are available in development branches.

## [v0.1.0] - 2026-12-31

The first release. "Fixed" and "Changed" are measured against earlier versions on `main`.

### Added - v0.1.0

- The agent for your repository: `devpilot ask`, `explain`, `plan`, `fix`, `review`, `commit` and `chat` read and search the code, answer with `path:line` references, run the tests and edit files (fixes #8, #10, #15)
- The approval gate: every edit and command asks first, `--yes` approves routine ones, and dangerous commands ask a person every time; file tools stay inside the repository and never open secret files, and secrets are masked in tool output (refs #9)
- `devpilot deploy` finds out why a deployment is failing, with read-only tools for Vercel, Supabase and GitHub Actions (fixes #12, #13, #14)
- `devpilot doctor` shows the provider, model, test command and integrations in use (fixes #10)
- The README opens with an image of `devpilot fix`, from the failing test to the approved edit and the passing tests (refs #16)
- Model choice from any provider: 17 built-in providers, `provider:model` names, a native Anthropic Messages API client, Azure OpenAI, local servers, any custom endpoint, and your own named endpoints in a providers file (fixes #28)
- Answers stream as the model writes them, for OpenAI-compatible and Anthropic providers, with tool calls rebuilt from their pieces and a fallback for providers that don't stream; `--stream`, `--no-stream` and `DEVPILOT_STREAM` (fixes #19)
- Read-only Netlify tools (sites, deploys, a deploy's error) and Sentry tools (issues, an issue's latest exception and stack frames), each registered only when its token is set (fixes #23)
- `devpilot pr [number]` reviews a GitHub pull request from its diff and check results, read-only; `--post` posts the review as a comment only after a person approves it, even with `--yes` (fixes #21)
- `devpilot deploy --watch` checks Vercel, Netlify and GitHub Actions at a safe interval and explains each new failure, then keeps watching; `--interval` and `--max-checks` (fixes #22)
- `devpilot providers` lists every provider and whether its key is set; `devpilot models` lists the models a provider offers (fixes #28)
- Community standards (refs #3):
  - [.github/ISSUE_TEMPLATE/](./.github/ISSUE_TEMPLATE) - Issue templates, including agent behavior reports, tasks and plans; blank issues are turned off
  - [.github/PULL_REQUEST_TEMPLATE.md](./.github/PULL_REQUEST_TEMPLATE.md) - Pull request template with a **Safety impact** section
  - [BRANCH_NAMING_GUIDELINES.md](./BRANCH_NAMING_GUIDELINES.md), [COMMIT_MESSAGE_GUIDELINES.md](./COMMIT_MESSAGE_GUIDELINES.md), [PULL_REQUEST_GUIDELINES.md](./PULL_REQUEST_GUIDELINES.md)
  - [CODE_OF_CONDUCT.md](./CODE_OF_CONDUCT.md), [CONTRIBUTING.md](./CONTRIBUTING.md), [SECURITY.md](./SECURITY.md)
  - [CHANGELOG.md](./CHANGELOG.md), [VERSIONING.md](./VERSIONING.md), [TODO.md](./TODO.md), [LICENSE](./LICENSE)
  - Agent instructions: [AGENTS.md](AGENTS.md) and [CLAUDE.md](CLAUDE.md)
  - Markdown lint configuration: [.markdownlint.jsonc](./.markdownlint.jsonc)
  - CodeQL code scanning for Python and GitHub Actions, and Dependabot for pip and GitHub Actions

### Changed - v0.1.0

- `VERSIONING.md`: the core agent, the deploy doctor and the polish phase ship together in `v0.1.0`; `v1.0.0` comes when the commands are declared stable (refs #11, #16)
- Default models are ones that providers still offer: Gemini, OpenAI, Anthropic, Groq, DeepSeek, Together, Fireworks, xAI and Cerebras had retired or replaced theirs; the GitHub Models provider is gone, because GitHub shut the service down in July 2026 (refs #18)
- Tests and CodeQL run on pushes to `dev` as well as `main`, and Dependabot opens its updates against `dev` (refs #27)
- CI runs markdownlint on every Markdown file with the repo config (refs #17)
- The README covers every command with an example, what devpilot never does without asking, approval modes, all providers and every deploy integration with its token, and a test checks that each command in it parses (fixes #17)

### Fixed - v0.1.0

- A wait time written with spaces, such as "try again in 1m 2s", or in words, such as "20 seconds", is read in full (refs #18)
- Rate limits: devpilot waits as long as the provider asks, also when only the message says so, as with Gemini; says that it is waiting; and stops at once at a limit per day instead of spending more requests; `devpilot models` marks the Gemini model in use (refs #18)
- `fix` no longer gets stuck on an edit it has right: `read_file` separates line numbers from the code with `|`, and `edit_file` accepts text whose only mistake is the same extra or missing indentation on every line (refs #18)
- Found by running the deploy tools on real accounts: a deployment or run with a long commit message stays on one line, and an error from Gemini shows its message instead of raw JSON; an empty list of deployments or runs names the filter that may be why; the README says that `--yes` skips the question for routine actions (refs #18)
- Security review before v0.1.0 (refs #9): the `git` tool can no longer change remotes or create branches (`remote -v add`, `--no-list`); file tools stay out of `.git`; approval prompts and answers show control characters instead of obeying them; ids in the deploy tools can't reach another API endpoint; output is masked before it is cut; and more secret files and dangerous commands are recognized
- Supabase logs work again: they come from the Management API's `logs` endpoint, because Supabase removed `logs.all` in September 2026, and Postgres errors are found by their severity as well as their words; Vercel projects and deployments use the versions Vercel documents today (refs #18)
- Tool calls work with models that need their own fields sent back (Gemini's thought signatures, DeepSeek's `reasoning_content`, OpenRouter's `reasoning_details`) and with OpenAI models that take tools only without reasoning; a local model gets 15 minutes for an answer instead of 2; and `search_code` says when the `glob` may be why nothing matched (refs #18)
- The `git` tool no longer shows a secret file from history, whether by `commit:path`, a commit's changes, `log -p`, `grep`, `blame` or a file's hash, and says how to leave the file out; and commands that name `.env`, a private key or a credentials file always ask a person, even with `--yes` (refs #9)
- The read-only `git` tool refuses options that write a file, run a program or read outside the repository or a secret file, and `git branch` and `git tag` only list; the dangerous-command list also catches `rm --recursive --force`, git global options such as `git -C . push`, `vercel --prod`, `netlify deploy`, `gh` commands that post to GitHub and more package publishers (refs #9)
- Secrets stay out of the model's context in more places: `search_code` never searches a secret file, whatever path, glob or link it is given; `review` and `commit` mask secrets in the diff, and leave secret files out of it; notes files that link out of the repository are ignored; and redaction also masks prefixed names (`DB_PASSWORD=`), quoted JSON values, passwords in URLs, private keys, more token shapes and every provider key that is set (refs #9)
- A connection that is dropped or cut off, or an endpoint that doesn't answer with JSON, gives a clear error (after retries, where the request can be repeated) instead of a traceback; keys are never sent on to another host when a server redirects; models that reject `temperature` work; Anthropic models keep their tools in the final request at the step limit; and `chat` carries on after Ctrl+C during a tool call (refs #16)
- A command that times out is stopped together with everything it started, and its output so far is kept; edits keep a file's `\r\n` line endings; output, diffs and file names that aren't plain ASCII or UTF-8 no longer break a tool or `review`; `review` also covers new files that git doesn't track yet; `commit --apply` drops a code fence around the message; and a wrong `DEVPILOT_MAX_STEPS` is explained (refs #16)
- GitHub repositories with a dot in the name, such as `next.js`, are found from the `origin` remote; Sentry issues for one project work with every period, not only `24h` and `14d`; and `deploy --watch` no longer explains old failures of a service that could not be reached at the first check (refs #11)
- The `tests` workflow checks out SHA-256 repositories: `actions/checkout@v7.0.1` and `actions/setup-python@v7` (fixes #27)
- Python tests run with `python3` where there is no `python` command, as on macOS, Debian and Ubuntu, instead of failing with `python: not found` (fixes #37)

<!-- Release entry template:

## [vX.Y.Z] - YYYY-MM-DD

### Added - vX.Y.Z

- ...

### Changed - vX.Y.Z

- ...

### Fixed - vX.Y.Z

- ...
-->

<!-- e.g., -->
<!-- Unreleased -->
<!-- v2.0.0 -->
<!-- v0.1.0 -->
<!-- v0.0.1 -->

[Unreleased]: https://github.com/dileepadev/devpilot/branches
[v0.1.0]: https://github.com/dileepadev/devpilot/releases/tag/v0.1.0
