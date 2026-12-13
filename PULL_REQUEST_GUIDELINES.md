# Pull Request Guidelines

Pull requests are squash-merged into `main`, so the PR title becomes the commit header. Write it using the [Commit Message Guidelines](COMMIT_MESSAGE_GUIDELINES.md) convention. GitHub appends the PR number when it squash-merges.

## PR Title Format

The pull request title should follow the format:

```md
<type>(<scope>): <message> (<issue references>)
```

- `<type>`: Type of the change. Use one of the following:

  - `feat`: A new feature, tool, integration or CLI command.
  - `fix`: A bug fix or correction of an issue.
  - `docs`: Documentation updates (e.g., README, guidelines, comments).
  - `style`: Code style changes (e.g., formatting, indentation).
  - `refactor`: Code refactoring or restructuring without changing functionality.
  - `perf`: Speed, token use or memory improvements.
  - `test`: Adding or modifying tests.
  - `ci`: GitHub Actions workflows.
  - `chore`: Routine tasks, maintenance, or tooling changes.

- `<scope>`: The part of devpilot the change affects (e.g., `llm`, `agent`, `repo-tools`, `deploy`, `approval`, `cli`). The full list is in the [Commit Message Guidelines](COMMIT_MESSAGE_GUIDELINES.md#scope).

- `<message>`: A short, clear, and concise description of the changes, in the imperative mood with a capital first letter.

- `<issue references>`: The issue the PR works on, using a GitHub keyword (`fixes #22`, `refs #22`).

## Examples

- `feat(deploy): Add a watch mode for new deployments (fixes #22)`
- `feat(repo-tools): Add a tool to list open pull requests (fixes #21)`
- `fix(approval): Catch git push --force in chained commands (fixes #70)`
- `docs(repo): Explain provider presets in the README (refs #17)`

## Rules

- **One issue per PR** where possible. Put `Closes #<issue>` in the PR body.
- **Small PRs.** Split large changes into reviewable steps. Open a draft PR early if you want feedback.
- **Fill in the Safety impact section** of the [pull request template](.github/PULL_REQUEST_TEMPLATE.md). Any change to tools, the approval gate, the sandbox, redaction, prompts or integrations needs it.
- **CI must pass** on every supported Python version.
- **New tools and integrations** need tests that use the fake model or fake transport, and must never reach the network in tests.
- **Never weaken the approval gate** or the dangerous-command list to make a feature work.
- **Coding agents are welcome**, but you must be able to explain every line you submit.

Please adhere to this naming convention to maintain consistency and clarity.
