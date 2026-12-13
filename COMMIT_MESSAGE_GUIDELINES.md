# Commit Message Guidelines

A good commit message should be descriptive and provide context about the changes made. This helps improve code review, debugging, and long-term maintainability. devpilot uses [Conventional Commits](https://www.conventionalcommits.org) with the conventions below.

Table of Contents:

- [Commit Message Guidelines](#commit-message-guidelines)
  - [Commit Message Format](#commit-message-format)
    - [`<type>`](#type)
    - [`<scope>`](#scope)
    - [`<short message>`](#short-message)
    - [`<optional issue references>`](#optional-issue-references)
    - [`<optional PR reference>`](#optional-pr-reference)
    - [`<optional longer description>`](#optional-longer-description)
  - [Issue and PR References](#issue-and-pr-references)
    - [Best Practices](#best-practices)
    - [Examples for Issue and PR References](#examples-for-issue-and-pr-references)
    - [Summary Table for Issue and PR Linking (with Scope)](#summary-table-for-issue-and-pr-linking-with-scope)
  - [Squash Merges](#squash-merges)
  - [✅ Summary Examples with All Fields](#-summary-examples-with-all-fields)

## Commit Message Format

Use the following format for commit messages:

```md
<type>(<scope>): <short message> (<optional issue references>) (<optional PR reference>)

<optional longer description>
```

### `<type>`

The `<type>` field indicates the nature of the changes made in the commit. Use one of the following values:

| Type     | Description                                                                          |
|----------|--------------------------------------------------------------------------------------|
| feat     | A new feature, tool, integration or CLI command.                                     |
| fix      | A bug fix or correction of an issue.                                                 |
| docs     | Documentation updates (e.g., README, guidelines, code comments).                     |
| style    | Code style changes (e.g., formatting, indentation, no logic).                        |
| refactor | Code refactoring without changing external behavior.                                 |
| perf     | Performance improvements (speed, token use, memory).                                 |
| test     | Adding or modifying tests.                                                           |
| ci       | GitHub Actions workflows.                                                            |
| chore    | Routine tasks, maintenance, dependencies, tooling or release commits.                |

### `<scope>`

The `<scope>` is optional, but recommended. It names the part of devpilot the commit affects. Scopes follow the repository layout:

| Scope      | Description                                                          |
| ---------- | -------------------------------------------------------------------- |
| repo       | Project-wide configuration, community files and templates            |
| deps       | Dependency updates (`pyproject.toml`)                                |
| config     | `devpilot/config.py`: providers, environment variables, settings     |
| llm        | `devpilot/llm.py` and `devpilot/http.py`: the model client and HTTP  |
| agent      | `devpilot/agent.py` and `devpilot/prompts.py`: the tool loop, modes  |
| tools      | `devpilot/tools/`: the tool registry and redaction                   |
| repo-tools | `devpilot/tools/repo.py`: files, search, git, edits, tests, commands |
| deploy     | `devpilot/tools/deploy.py`: Vercel, Supabase and GitHub Actions      |
| approval   | `devpilot/approval.py`: the approval gate and dangerous commands     |
| cli        | `devpilot/cli.py` and `devpilot/ui.py`: commands and terminal output |
| tests      | `tests/` and the fakes in `tests/conftest.py`                        |
| security   | Sandbox, redaction, scans, security controls                         |
| release    | Version bumps and release commits                                    |

### `<short message>`

A concise summary of what the commit does.

Writing Tips:

- Use the imperative mood (e.g., “Add” not “Added”)
- Capitalize the first letter
- Don’t end with a period
- Keep under 50 characters if possible
- Be specific (e.g., “Add Supabase health check” > “Update deploy tools”)
- Avoid "I", "this commit", or "fix" as vague verbs

### `<optional issue references>`

Optionally link the commit to relevant issues using GitHub keywords such as `fixes`, `closes`, `resolves`, or `refs`. Multiple issues can be referenced by separating them with commas. Every task in devpilot has a GitHub issue, so most commits should carry at least a `refs #<issue>`.

### `<optional PR reference>`

Optionally link the commit to a pull request using the format `(#<number>)`. This should be placed at the end of the commit message.

### `<optional longer description>`

An optional detailed description of the changes made in the commit. This can include the reasoning behind the changes, implementation details, or any other relevant information. Separate this section from the header with a blank line.

For changes that affect safety (the approval gate, the sandbox, redaction or a new risky tool), say what the agent can now do and which tests cover it.

## Issue and PR References

Use GitHub keywords to link commits to issues, and standard notation for PRs.

### Best Practices

- **Pull Requests**: Use `(#<number>)` at the very end of the header. This is automatically recognized by GitHub.
  - ✅ `(#5)`
  - 🚫 `(pr #5)` or `refs #5` for the PR itself.
- **Issues**: Use standard GitHub keywords (`fixes`, `refs`, `closes`, `resolves`) in parentheses before the PR number.
  - 🚫 Don't write a bare `(#18)` for an issue: that is the PR reference slot.

### Examples for Issue and PR References

**Straightforward PR reference:**

```md
chore(deps): Bump pytest to 9.x (#41)
```

**Issue + PR:**

```md
feat(deploy): Add a watch mode for new deployments (fixes #22) (#52)
```

**Multiple Issues + PR:**

```md
feat(deploy): Add Netlify and Railway tools (refs #23, #22) (#60)
```

### Summary Table for Issue and PR Linking (with Scope)

| Purpose                | Example Commit Message                                                  | Result                              |
| ---------------------- | ----------------------------------------------------------------------- | ----------------------------------- |
| Close single issue     | `feat(deploy): Add a watch mode for new deployments (fixes #22) (#52)`  | Closes #22, links PR #52            |
| Reference single issue | `docs(repo): Explain provider presets in the README (refs #17) (#44)`   | Links issue #17, PR #44             |
| Reference PR Only      | `chore(deps): Bump pytest to 9.x (#41)`                                 | Links PR #41                        |
| Close multiple issues  | `feat(deploy): Add Vercel and Supabase tools (fixes #12, #13) (#40)`    | Closes #12, #13, links PR #40       |
| Mixed References       | `fix(approval): Catch git push --force (fixes #70, refs #9) (#71)`      | Closes #70, refs #9, links PR #71   |
| Multiple PRs (rare)    | `chore(repo): Sync templates (#5, #6)`                                  | Links PR #5 and #6                  |

## Squash Merges

Pull requests are squash-merged into `main`. GitHub uses the PR title as the commit header and appends `(#<PR number>)` automatically, so write the PR title as `<type>(<scope>): <short message> (<issue references>)` and the final commit matches this guide. See [PULL_REQUEST_GUIDELINES.md](PULL_REQUEST_GUIDELINES.md).

## ✅ Summary Examples with All Fields

```md
feat(deploy): Add a watch mode for new deployments (fixes #22) (#52)

Polls the latest deployment every 10 seconds and explains the failure
as soon as a build fails. Read-only; covered by fake-transport tests.
```

```md
fix(approval): Catch git push --force in chained commands (fixes #70) (#71)
```

```md
test(tests): Add an end-to-end test with a fake model server (refs #4) (#38)
```

```md
chore(release): Release v0.1.0 (refs #5) (#45)
```
