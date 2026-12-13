# devpilot

A software engineering agent for your terminal. One CLI that:

- **answers questions about any codebase** by searching and reading the code itself, with `path:line` references
- **fixes bugs**: runs your tests, finds the root cause, edits the code and re-runs the tests to prove it
- **reviews your changes** before you open a PR, like a strict senior engineer
- **plans and explains**: implementation plans and walkthroughs, without touching a file
- **diagnoses deployments**: reads failing Vercel builds and runtime errors, Supabase health and logs, and failing GitHub Actions runs, then maps each error back to the code that caused it
- **writes commit messages** for your staged changes

It works with any OpenAI-compatible model: Gemini (free tier), OpenRouter, OpenAI, GitHub Models, Ollama, LM Studio or vLLM. It has no runtime dependencies beyond Python 3.10+.

## Install

```bash
git clone https://github.com/dileepadev/devpilot.git
cd devpilot
pip install -e .            # or: pipx install -e .
devpilot --help
```

## Choose a model

Set one key. devpilot picks the first provider it finds, in this order: Gemini, OpenRouter, OpenAI. With no key at all it uses a local Ollama.

| Provider | Set | Default model |
| --- | --- | --- |
| Gemini (free tier) | `GEMINI_API_KEY` | `gemini-2.5-flash` |
| OpenRouter | `OPENROUTER_API_KEY` | `openrouter/auto` |
| OpenAI | `OPENAI_API_KEY` | `gpt-4.1-mini` |
| GitHub Models | `GITHUB_TOKEN` and `--provider github` | `openai/gpt-4.1-mini` |
| Ollama (local) | nothing, just run Ollama | `qwen2.5-coder:7b` |
| Anything else | `DEVPILOT_BASE_URL` and `DEVPILOT_API_KEY` | set `DEVPILOT_MODEL` |

Override per run with `--provider`, `--model` and `--base-url`, or with `DEVPILOT_PROVIDER` and `DEVPILOT_MODEL`. Pick a model that supports tool calling.

```bash
export GEMINI_API_KEY=...        # https://aistudio.google.com/apikey
devpilot doctor                  # shows the provider, model, test command and integrations
```

## Use it

```bash
devpilot ask "where do we check the user's plan before calling the model?"
devpilot explain src/app/api/chat/route.ts
devpilot plan "add rate limiting to /api/chat"

devpilot fix                                  # run the tests and fix what fails
devpilot fix "signup returns 500 when the email has a plus sign"

devpilot review                               # uncommitted changes
devpilot review --base main                   # your whole branch
devpilot review --staged

devpilot deploy                               # what's broken right now, and why?
devpilot deploy "production 500s on /api/chat since this morning"

git add -A && devpilot commit --apply         # writes the message, asks, then commits
devpilot chat                                 # interactive, with every tool
```

Use `-C path/to/repo` to work on another folder, `-v` to watch tool output, and `--max-steps` to give the agent more room on big tasks.

## Deploy doctor setup

Each integration turns on when its variables are set. Tokens are read from the environment, sent only to their own service and never written anywhere.

| Integration | Variables | Where to get them |
| --- | --- | --- |
| Vercel | `VERCEL_TOKEN`, optional `VERCEL_TEAM_ID`, `VERCEL_PROJECT` | Vercel account settings, Tokens |
| Supabase | `SUPABASE_ACCESS_TOKEN`, `SUPABASE_PROJECT_REF` | Supabase account, Access Tokens; the ref is in the project URL |
| GitHub Actions | `GITHUB_TOKEN` (or `GH_TOKEN`) | a fine-grained token with Actions read access, or `gh auth token` |

What the agent can read:

- **Vercel:** projects, recent deployments by state or target, a deployment's error code and message, build logs, and runtime (function) logs
- **Supabase:** project and service health, and recent logs per source (`edge_logs`, `postgres_logs`, `auth_logs`, `function_logs` and more), errors only by default, plus custom read-only log SQL
- **GitHub Actions:** recent runs, and for a failed run the failing jobs, steps and the part of the log around the first error

All deploy tools are read-only. devpilot never redeploys, rolls back or changes settings.

## Safety

- **Read-only modes.** `ask`, `explain`, `plan`, `review`, `deploy` and `commit` get no edit or shell tools at all.
- **Approval before anything changes.** `edit_file`, `write_file`, `run_tests` and `run_command` show a preview (a coloured diff for edits) and wait for `y`, `n` or `a` (always for this tool). If you say no, you can tell the agent what to do instead.
- **`--yes` has limits.** It approves routine edits and commands, but destructive commands (`rm -rf`, `git push`, `git reset --hard`, `sudo`, `curl | sh`, deploys, `drop table` and similar) still ask a person, and are refused when nobody is at the terminal.
- **Sandboxed paths.** Every path must stay inside the repository.
- **Secrets stay out.** `.env*` files (except `.env.example`), keys and certificates are never read, searched or edited. API keys are removed from the environment of commands the agent runs, and secret-looking strings (tokens, JWTs, `password=` lines and your configured keys) are masked before tool output reaches the model.
- **Git is read-only** through the `git` tool. Anything else goes through `run_command` and its approval.

## Project notes

Put a `.devpilot.md` (or `AGENTS.md` / `CLAUDE.md`) in a repo to give the agent house rules, such as "use pnpm", "tests live in `__tests__`" or "never touch `migrations/`". It's added to the system prompt on every run. Set `DEVPILOT_TEST_CMD` if the test command isn't detected.

## How it works

```text
devpilot/
  cli.py          commands and the chat loop
  agent.py        the tool loop: model -> tool calls -> results -> model, with a step limit
  llm.py          OpenAI-compatible chat-completions client with retries
  approval.py     confirmation gate and the dangerous-command list
  prompts.py      system prompt and the prompt for each mode
  tools/repo.py   project_info, list_files, read_file, search_code, git, edit_file, write_file, run_tests, run_command
  tools/deploy.py Vercel, Supabase and GitHub Actions tools
  http.py         small urllib wrapper that tests replace with a fake
```

The agent sends the model the conversation and the tool schemas, runs whatever tools it asks for, feeds the results back, and repeats until the model answers without a tool call or reaches the step limit (25 by default). At the limit it asks the model for its best final answer.

## Development

```bash
pip install -e ".[dev]"
pytest
```

The tests need no network access and no API keys. A scripted fake model drives the agent, a fake transport stands in for Vercel, Supabase and GitHub, and one end-to-end test runs the real CLI against a local fake OpenAI-compatible server on `127.0.0.1`.

## Ideas for next steps

- Streaming output token by token
- `devpilot pr`: open a pull request with the review and commit message
- Watch mode for `deploy` that alerts when a new deployment fails
- More integrations: Netlify, Railway, Sentry, Azure App Service
