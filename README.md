# devpilot

A software engineering agent for your terminal. It works in your repository and, by default, asks before it changes a file or runs a command.

![devpilot fix in a terminal: it asks to run the failing tests, finds the bug, shows a one-line diff to approve, and runs the tests again, which pass](docs/assets/devpilot-fix.png)

*A real `devpilot fix` run on a small demo project with a 2.5 GB local model, replayed with approvals on and shortened where you see ⋯.*

One CLI that:

- **answers questions about any codebase** by searching and reading the code itself, with `path:line` references
- **fixes bugs**: runs your tests, finds the root cause, edits the code and re-runs the tests to prove it
- **reviews your changes** before you open a PR, and **reviews GitHub pull requests** from their diff and checks
- **plans and explains**: implementation plans and walkthroughs, without touching a file
- **diagnoses deployments**: reads failing Vercel and Netlify deploys, Supabase health and logs, failing GitHub Actions runs and Sentry errors, then maps each error back to the code that caused it, once or in watch mode
- **writes commit messages** for your staged changes

It works with a model from any provider: Gemini (free tier), OpenRouter, OpenAI, Anthropic, Groq, Mistral and more, Azure OpenAI, local Ollama, LM Studio or vLLM, or any OpenAI-compatible endpoint. It needs only Python 3.10 or newer, with no other dependencies.

What it never does without asking you first:

- edit or create a file, run your tests or run any other command, unless you pass `--yes`
- run a command on its dangerous list (`rm -rf`, `git push`, `sudo`, deploys, reading `.env` and similar), even with `--yes`
- post anything to GitHub, even with `--yes`
- change a deployment: every deploy tool only reads, so it never redeploys, rolls back or changes settings

Its tools never read `.env` files or keys, in your files or in git history, and it masks the secrets it recognizes before anything reaches the model.

## Install

```bash
git clone https://github.com/dileepadev/devpilot.git
cd devpilot
pip install -e .            # or: pipx install -e .
devpilot --help
devpilot --version
```

Or install it without a clone: `pipx install git+https://github.com/dileepadev/devpilot.git`.

You need Python 3.10 or newer and `git`. Every command takes `--help`.

## Choose a model

devpilot works with any model provider. Set one key and it picks the first provider it finds, in this order: Gemini, OpenRouter, OpenAI, Anthropic, Groq, Mistral, DeepSeek, Together, Fireworks, xAI, Cerebras. With no key at all it uses a local Ollama.

```bash
export GEMINI_API_KEY=...        # https://aistudio.google.com/apikey
devpilot doctor                  # shows the provider, model, test command and integrations
devpilot providers               # every provider, its key variable and whether the key is set
devpilot models                  # the models the chosen provider offers
```

| Provider | Key | Default model |
| --- | --- | --- |
| Gemini (free tier) | `GEMINI_API_KEY` | `gemini-3.8-flash` |
| OpenRouter | `OPENROUTER_API_KEY` | `openrouter/auto` |
| OpenAI | `OPENAI_API_KEY` | `gpt-6-luna` |
| Anthropic (native Messages API) | `ANTHROPIC_API_KEY` | `claude-opus-5-6` |
| Groq | `GROQ_API_KEY` | `openai/gpt-oss-120b` |
| Mistral | `MISTRAL_API_KEY` | `mistral-large-latest` |
| DeepSeek | `DEEPSEEK_API_KEY` | `deepseek-flash` |
| Together AI | `TOGETHER_API_KEY` | `zai-org/GLM-5.3-Flash` |
| Fireworks AI | `FIREWORKS_API_KEY` | `accounts/fireworks/models/glm-5p3-flash` |
| xAI | `XAI_API_KEY` | `grok-4.7` |
| Cerebras | `CEREBRAS_API_KEY` | `gpt-oss-120b` |
| Hugging Face | `HF_TOKEN` and `--provider huggingface` | `openai/gpt-oss-120b` |
| Azure OpenAI | `AZURE_OPENAI_API_KEY`, `AZURE_OPENAI_ENDPOINT` and `--provider azure` | your deployment, in `AZURE_OPENAI_DEPLOYMENT` |
| Ollama (local) | nothing, just run Ollama | `qwen2.5-coder:7b` |
| LM Studio, vLLM, llama.cpp (local) | `--provider lmstudio`, `vllm` or `llamacpp` | pick with `--model` |
| Anything else | `DEVPILOT_BASE_URL` and `DEVPILOT_API_KEY` | set `DEVPILOT_MODEL` |

Providers retire models often. These defaults were checked against each provider's documentation or model list in December 2026; `devpilot models` shows what your key can use today. Pick a model that supports tool calling.

**Free tiers are small.** Each question takes several requests, one for every step. In December 2026, Gemini's free tier allowed 5 requests a minute and 20 a day for the default model; devpilot waits for a limit per minute, and stops with the provider's message at a limit per day. Other models have their own limits, so try `--model gemini:gemini-3.5-flash-lite`. On OpenRouter, `openrouter/auto` needs credits; without them, use `--model openrouter:openrouter/free`.

**Keys in a `.env` file** are not read by devpilot. Load them into your shell first: `set -a; . ./.env; set +a`.

**Local models need a big enough context.** On a computer with little graphics memory, Ollama gives a model only 4,096 tokens by default, which one large file can fill. Start it with more, for example `OLLAMA_CONTEXT_LENGTH=16384 ollama serve`, or set the same variable for the Ollama service.

### Pick a provider and model

- **One run:** `--model groq:openai/gpt-oss-120b` names the provider and the model together. `--provider` and `--model` also work on their own.
- **Every run:** set `DEVPILOT_MODEL=anthropic:claude-opus-5-6`, or `DEVPILOT_PROVIDER` and `DEVPILOT_MODEL`.
- **Any other endpoint:** set `DEVPILOT_BASE_URL` (and `DEVPILOT_API_KEY` if it needs one). It speaks the OpenAI chat-completions protocol by default; set `DEVPILOT_API=anthropic` for an endpoint that speaks Anthropic's Messages API, and `DEVPILOT_AUTH=api-key` for one that wants an `api-key` header.
- `DEVPILOT_API_KEY` overrides the provider's own key variable when both are set.

### Add your own providers

Save named endpoints in `~/.config/devpilot/providers.json` (or the path in `DEVPILOT_PROVIDERS_FILE`):

```json
{
  "providers": {
    "work-gateway": {
      "base_url": "https://llm.example.com/v1",
      "key_env": "WORK_LLM_KEY",
      "model": "coder-large",
      "note": "company gateway"
    }
  }
}
```

Then run `devpilot ask --model work-gateway:coder-xl "..."`. Each entry takes `base_url` and, optionally, `key_env`, `model`, `api` (`openai` or `anthropic`), `auth` (`bearer` or `api-key`) and `note`. The file names the environment variable that holds the key and never the key itself: devpilot refuses an entry with a key in it. It is read only from your own config folder, never from the repository you are working in, so a cloned repo can't send your key somewhere else. Built-in names can't be replaced.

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

devpilot pr 42                                # review GitHub pull request 42: its diff and its checks
devpilot pr 42 --post                         # then post the review on the PR (always asks first)

devpilot deploy                               # what's broken right now, and why?
devpilot deploy "production 500s on /api/chat since this morning"
devpilot deploy --watch                       # keep checking, and explain each new failure

git add -A && devpilot commit --apply         # writes the message, asks, then commits
devpilot chat                                 # interactive, with every tool
```

Use `-C path/to/repo` to work on another folder, `-v` to watch tool output, and `--max-steps` to give the agent more room on big tasks.

Answers print as the model writes them when the output is a terminal. Use `--no-stream` (or `DEVPILOT_STREAM=0`) to wait for the whole answer, and `--stream` (or `DEVPILOT_STREAM=1`) to stream into a pipe. Providers that don't stream fall back to a normal request on their own. `devpilot commit` never streams, because you approve the whole message.

## Deploy doctor setup

Each integration turns on when its variables are set. Tokens are read from the environment, sent only to their own service and never written anywhere.

| Integration | Variables | Where to get them |
| --- | --- | --- |
| Vercel | `VERCEL_TOKEN`, optional `VERCEL_TEAM_ID`, `VERCEL_PROJECT` | Vercel account settings, Tokens; scope it to the team that owns the project |
| Supabase | `SUPABASE_ACCESS_TOKEN`, `SUPABASE_PROJECT_REF` | Supabase account, Access Tokens; the ref is in the project URL. These tokens reach your whole account, so keep them on your own machine |
| Netlify | `NETLIFY_AUTH_TOKEN`, optional `NETLIFY_SITE_ID` | Netlify user settings, Applications, Personal access tokens; the site id is in Site configuration, or comes from `.netlify/state.json` after `netlify link` |
| GitHub Actions and pull requests | `GITHUB_TOKEN` (or `GH_TOKEN`) | a fine-grained token with read access to the repo's Actions, pull requests and commit statuses (and write access to pull requests for `devpilot pr --post`), or `gh auth token` |
| Sentry | `SENTRY_AUTH_TOKEN`, `SENTRY_ORG`, optional `SENTRY_PROJECT`, `SENTRY_URL` for self-hosted | Sentry, Settings, Auth Tokens, with the `event:read`, `project:read` and `org:read` scopes |

With `--watch`, devpilot checks the newest Vercel deployments, Netlify deploys and GitHub Actions runs every 60 seconds (`--interval`, at least 30), and explains each one that fails after you start watching, then keeps watching. It only reads, and Ctrl+C stops it. `--max-checks N` stops after N checks, for scripts.

What the agent can read:

- **Vercel:** projects, recent deployments by state or target, a deployment's error code and message, build logs, and runtime (function) logs
- **Supabase:** project and service health, and recent logs per source (`edge_logs`, `postgres_logs`, `auth_logs`, `function_logs` and more), errors only by default, plus custom read-only log SQL
- **Netlify:** sites, recent deploys by state, and a deploy's error message, commit and build summary
- **GitHub Actions:** recent runs, and for a failed run the failing jobs, steps and the part of the log around the first error
- **GitHub pull requests:** a pull request's description, branches and size, its changed files with their diffs, and its check runs and commit statuses. `devpilot pr` only reads; with `--post` it shows you the review and posts it as a comment only after you type `y`, even with `--yes`
- **Sentry:** issues for a project or the whole organization (unresolved, last 24 hours by default), and an issue's latest event with the exception, the in-app stack frames with `file:line`, and the release

All deploy tools are read-only. devpilot never redeploys, rolls back or changes settings.

## Safety

- **Approval modes.** By default devpilot asks before each risky action. `--yes` approves routine ones, and in read-only modes every risky action is refused. When nobody is at the terminal (a script or CI), anything that needs a person is refused instead of waiting.
- **Read-only modes.** `ask`, `explain`, `plan`, `review`, `pr`, `deploy` and `commit` get no edit or shell tools at all.
- **Approval before anything changes.** `edit_file`, `write_file`, `run_tests` and `run_command` show a preview (a coloured diff for edits) and wait for `y`, `n` or `a` (always for this tool). Control characters in a command or a diff are spelled out, so it can't disguise itself. If you say no, you can tell the agent what to do instead.
- **`--yes` has limits.** It approves routine edits and commands, but dangerous commands (`rm -rf`, `git push`, `git reset --hard`, `sudo`, `curl | sh`, deploys, `terraform destroy`, `drop table`, commands that name `.env` or a private key, and similar) still ask a person, and are refused when nobody is at the terminal. The list catches mistakes; it can't stop a model that hides what a command does, so use `--yes` only with repositories you trust.
- **Sandboxed paths.** Every path must stay inside the repository, and outside its `.git` folder.
- **Secrets stay out.** `.env` files (except `.env.example`), keys, certificates and other files that usually hold secrets are never read, searched or edited by devpilot's tools, and the `git` tool doesn't show them from an old commit either. A command you approve runs as you, so it can read them. API keys are removed from the environment of commands the agent runs, and secret-looking strings (tokens, JWTs, `password=` lines and your configured keys) are masked before tool output reaches the model.
- **Posting to GitHub needs you.** `devpilot pr --post` shows the review and posts it only after you type `y`, even with `--yes`. The model has no tool that posts.
- **Git is read-only** through the `git` tool. Anything else goes through `run_command` and its approval.

## Project notes

Put a `.devpilot.md` (or `AGENTS.md` / `CLAUDE.md`) in a repo to give the agent house rules, such as "use pnpm", "tests live in `__tests__`" or "never touch `migrations/`". It's added to the system prompt on every run. Set `DEVPILOT_TEST_CMD` if the test command isn't detected.

## How it works

```text
devpilot/
  cli.py          commands and the chat loop
  agent.py        the tool loop: model -> tool calls -> results -> model, with a step limit
  config.py       providers, keys and settings from the environment
  llm.py          OpenAI-compatible and Anthropic clients with retries and streaming
  approval.py     confirmation gate and the dangerous-command list
  prompts.py      system prompt and the prompt for each mode
  tools/repo.py   project_info, list_files, read_file, search_code, git, edit_file, write_file, run_tests, run_command
  tools/deploy.py Vercel, Netlify, Supabase, GitHub Actions and Sentry tools
  watch.py        deploy --watch: polls deployments and explains each new failure
  http.py         small urllib wrapper that tests replace with a fake
```

The agent sends the model the conversation and the tool schemas, runs whatever tools it asks for, feeds the results back, and repeats until the model answers without a tool call or reaches the step limit (25 by default). At the limit it asks the model for its best final answer.

## Development

```bash
pip install -e ".[dev]"
pytest
```

The tests need no network access and no API keys. A scripted fake model drives the agent, a fake transport stands in for Vercel, Netlify, Supabase, GitHub and Sentry, and one end-to-end test runs the real CLI against a local fake OpenAI-compatible server on `127.0.0.1`. Another test checks that every `devpilot` command in this README parses as written.

## Ideas for next steps

- More integrations: Railway, Fly.io, Azure App Service
