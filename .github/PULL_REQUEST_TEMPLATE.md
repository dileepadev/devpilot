# Pull Request

<!--
about: Template for Pull Requests
title: "[type]([scope]): [message] ([issue references])"
# Example: "feat(deploy): Add a watch mode for new deployments (fixes #22)"
-->

## 📜 Description

<!-- [REQUIRED] Briefly describe the changes in this PR and the reasoning behind them. -->

## ❗ Related Issues

<!-- [REQUIRED] List related issue(s) or PR(s), e.g., "Closes #22" or "Related to #23". One issue per PR where possible. -->

Closes #

## ⚙️ Type of Change

<!-- [REQUIRED] Check the type of change your PR introduces -->

- [ ] 🌱 New Feature / Tool / Integration (`feat`)
- [ ] 🐞 Bug Fix (`fix`)
- [ ] 📝 Documentation (`docs`)
- [ ] ♻️ Refactor / Style / Performance (`refactor`, `style`, `perf`)
- [ ] 🧪 Tests (`test`)
- [ ] ⚙️ CI / Infrastructure (`ci`)
- [ ] 🧹 Chore / Dependencies / Release (`chore`)
- [ ] 💡 Other (please explain in Description)

## 🛡️ Safety Impact

<!-- [REQUIRED] Pick one. -->

- [ ] **No safety impact.** Reason: <!-- e.g., docs only; a read-only tool; terminal colors -->
- [ ] **Touches safety.** Explained below.

<!--
Fill in for changes to tools, the approval gate, dangerous-command patterns, the path sandbox, secret redaction, prompts or integrations.

- What can the agent now do that it couldn't before?
- Is it read-only, or behind approval? Which modes get it?
- Which secrets does it use, and how are they kept out of output and child processes?
- Which tests prove it?
-->

## 🖥️ Example Run

<!-- [OPTIONAL] For changes to prompts, tools or output, paste a short devpilot run (with secrets removed). Remove if not applicable. -->

## ✅ Checklist

<!-- [REQUIRED] Tick all that apply -->

<!-- Use "x" to check. -->
<!-- example: - [x] I've followed the [CONTRIBUTING.md](https://github.com/dileepadev/devpilot/blob/main/CONTRIBUTING.md). -->

- [ ] I've followed the [CONTRIBUTING.md](https://github.com/dileepadev/devpilot/blob/main/CONTRIBUTING.md).
- [ ] I've followed the [Commit Message Guidelines](https://github.com/dileepadev/devpilot/blob/main/COMMIT_MESSAGE_GUIDELINES.md).
- [ ] I've followed the [Branch Naming Guidelines](https://github.com/dileepadev/devpilot/blob/main/BRANCH_NAMING_GUIDELINES.md).
- [ ] I agree to follow the [Pull Request Guidelines](https://github.com/dileepadev/devpilot/blob/main/PULL_REQUEST_GUIDELINES.md).
- [ ] I agree to follow the [Code of Conduct](https://github.com/dileepadev/devpilot/blob/main/CODE_OF_CONDUCT.md).
- [ ] `pytest` passes locally, with no network access.
- [ ] New tools and integrations have tests that use the fake model or fake transport.
- [ ] Tools that change files or run commands go through the approval gate, and read-only modes get no risky tools.
- [ ] No API keys, tokens or provider secrets are hardcoded; they come from environment variables.
- [ ] No new runtime dependency, or the linked issue asks for it.
- [ ] Documentation and [CHANGELOG.md](https://github.com/dileepadev/devpilot/blob/main/CHANGELOG.md) have been updated where necessary.
- [ ] No personal data, real tokens or real logs in code, fixtures or prompts.
- [ ] If a coding agent helped, I can explain every line.

## 💬 Additional Comments

<!-- [OPTIONAL] Any additional context, edge cases, considerations, or explanations for reviewers. Remove if not needed.  -->
