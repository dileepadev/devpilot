# Branch Naming Guidelines

When creating a new branch, please follow this naming convention to maintain consistency and clarity in communication regarding the nature of changes.

## Format

```md
<type>/<issue-number>-<short-slug>
```

- `<type>`: one of the types below (the same types as the [Commit Message Guidelines](COMMIT_MESSAGE_GUIDELINES.md)).
- `<issue-number>`: the GitHub issue the branch works on. Every task in devpilot starts from an issue.
- `<short-slug>`: two to four lowercase words separated by hyphens.

## Protected Branches

These branches are protected and can only be updated through pull requests. As a contributor, do **not** commit directly to these branches.

| Branch Name | Description                                                                                        |
| ----------- | -------------------------------------------------------------------------------------------------  |
| `main`      | The stable branch. CI must pass before merging. Releases are tagged from `main`.                   |

## Contributing Branches

These branches are open for contributions from all contributors. Follow these naming conventions when creating a new branch:

| Branch Name           | Description                                                                                         |
| --------------------- | --------------------------------------------------------------------------------------------------- |
| `feat/<n>-x`          | New features, tools, integrations or CLI commands.                                                  |
| `fix/<n>-x`           | Bug fixes. Replace `x` with a description of the issue being addressed.                             |
| `docs/<n>-x`          | Documentation updates.                                                                              |
| `style/<n>-x`         | Code style changes (formatting, spacing, etc.).                                                     |
| `refactor/<n>-x`      | Code refactoring that doesn’t change behavior.                                                      |
| `perf/<n>-x`          | Speed, token use or memory improvements.                                                            |
| `test/<n>-x`          | Adding or modifying tests.                                                                          |
| `ci/<n>-x`            | GitHub Actions workflows.                                                                           |
| `chore/<n>-x`         | Routine tasks or maintenance (e.g., tooling, release preparation).                                  |

Branches created by Dependabot (`dependabot/...`) keep their generated names.

## Examples

Here are a few examples of valid branch names:

- `chore/3-community-standards` - Add the community files and templates.
- `chore/4-scaffold-package` - Scaffold the Python package, tests and CI.
- `feat/8-repo-tools` - Add the repository tools.
- `feat/12-vercel-tools` - Add the Vercel deployment tools.
- `feat/22-deploy-watch` - Add a watch mode for new deployments.
- `fix/40-path-escape` - Stop file tools from following links outside the repository.
