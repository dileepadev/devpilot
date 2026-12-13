# Contributing to devpilot

Thank you for your interest in contributing to [devpilot](https://github.com/dileepadev/devpilot)! We welcome contributions, including bug fixes, new tools and integrations, documentation improvements, and reports of the agent doing the wrong thing.

devpilot runs commands and edits files in people's repositories, so safety comes first: every change that touches tools, the approval gate or secrets gets extra care. Read the [README](README.md) and [AGENTS.md](AGENTS.md) before starting a larger change.

## Getting Started

1. **Find or open an issue**  
   Every task starts from a GitHub issue with acceptance criteria. Check the [development plan (#1)](https://github.com/dileepadev/devpilot/issues/1) for open tasks, or open a new issue using one of the [issue templates](.github/ISSUE_TEMPLATE). Comment on the issue before starting larger work.

2. **Fork the repository**  
   Fork this repository to your GitHub account. This creates a copy of the repository in your account, allowing you to make changes without affecting the original repository.  
   To fork the repository, click the **Fork** button in the top right corner of this page or click [here to fork the repository](https://github.com/dileepadev/devpilot/fork).

3. **Clone your fork and set up**  
   Clone your forked repository and install it in a virtual environment (Python 3.10 or newer):

   ```bash
   git clone https://github.com/[your-username]/devpilot.git
   cd devpilot
   python -m venv .venv && source .venv/bin/activate
   pip install -e ".[dev]"
   cp .env.example .env   # add your own API keys; never commit .env
   ```

4. **Create a new branch**  
   Create a new branch for your changes. Follow the [branch naming guidelines](BRANCH_NAMING_GUIDELINES.md).

   ```bash
   git checkout -b feat/22-deploy-watch
   ```

5. **Make changes, test and commit**  
   Run the tests before every commit, then commit with a descriptive message. Follow the [commit message guidelines](COMMIT_MESSAGE_GUIDELINES.md).

   ```bash
   pytest
   git commit -m "feat(deploy): Add a watch mode for new deployments (refs #22)"
   ```

6. **Try it on a real repository**  
   For changes to prompts, tools or the agent loop, run devpilot against a small repository of your own and check what it does, not only what the tests say:

   ```bash
   devpilot doctor
   devpilot ask "where is the entry point?" -C ../some-repo
   ```

7. **Push your changes**  
   Push your changes to your forked repository.

   ```bash
   git push origin feat/22-deploy-watch
   ```

8. **Submit a pull request**  
   To submit a pull request:
   - Go to your forked repository.
   - Click the **Compare & pull request** button next to your branch.
   - Add a title and description for your pull request. Follow the [pull request guidelines](PULL_REQUEST_GUIDELINES.md).
   - Fill in the [pull request template](.github/PULL_REQUEST_TEMPLATE.md), including the **Safety impact** section, then click **Create pull request**.

## Guidelines

- **Code style:** typed Python 3.10 or newer, small functions, no global mutable state.
- **Dependencies:** devpilot has no runtime dependencies. Use the standard library, and only add a dependency when an issue asks for it.
- **Secrets:** API keys and tokens come from environment variables only. Never hardcode them, and never commit `.env`.
- **Safety:** every tool that changes files or runs commands goes through the approval gate. File tools stay inside the repository and never read secret files, and tool output is redacted. A new dangerous command pattern needs a test.
- **Tests:** tests run offline, with the fake model and fake HTTP transport in `tests/conftest.py`. Every new tool and integration needs tests.
- **Privacy:** don't put personal data, real tokens or real logs in issues, test fixtures or prompts.
- **Coding agents:** you may use them, but you must be able to explain every line you submit. Agents follow [AGENTS.md](AGENTS.md).
- Update documentation and [CHANGELOG.md](CHANGELOG.md) where necessary, and keep your pull request focused on one issue.
- Refer to the following templates and guidelines before submitting your changes:
  - [devpilot/](./) - Root directory of the repository
    - [.github/](./.github) - GitHub-specific files (workflows, templates, etc.)
      - [ISSUE_TEMPLATE/](./.github/ISSUE_TEMPLATE) - Contains all issue templates
        - [agent_behavior.md](./.github/ISSUE_TEMPLATE/agent_behavior.md) - Template for reporting a wrong answer, a bad edit or a risky action by the agent
        - [bug_report.md](./.github/ISSUE_TEMPLATE/bug_report.md) - Template for reporting bugs
        - [documentation_update.md](./.github/ISSUE_TEMPLATE/documentation_update.md) - Template for documentation updates
        - [feature_request.md](./.github/ISSUE_TEMPLATE/feature_request.md) - Template for suggesting new features
        - [feedback.md](./.github/ISSUE_TEMPLATE/feedback.md) - Template for general feedback
        - [other.md](./.github/ISSUE_TEMPLATE/other.md) - Template for other types of issues
        - [plan.md](./.github/ISSUE_TEMPLATE/plan.md) - Template for the development plan and its phases (maintainer only)
        - [task.md](./.github/ISSUE_TEMPLATE/task.md) - Template for planned maintenance, testing, infrastructure or security work
      - [PULL_REQUEST_TEMPLATE.md](./.github/PULL_REQUEST_TEMPLATE.md) - Template for pull request submissions
    - [AGENTS.md](./AGENTS.md) - Rules and workflow for coding agents
    - [BRANCH_NAMING_GUIDELINES.md](./BRANCH_NAMING_GUIDELINES.md) - Branch naming rules
    - [CHANGELOG.md](./CHANGELOG.md) - Record of project changes
    - [CODE_OF_CONDUCT.md](./CODE_OF_CONDUCT.md) - Contributor behavior guidelines
    - [COMMIT_MESSAGE_GUIDELINES.md](./COMMIT_MESSAGE_GUIDELINES.md) - Rules for writing commit messages
    - [CONTRIBUTING.md](./CONTRIBUTING.md) - How to contribute to the project
    - [LICENSE](./LICENSE) - Project license
    - [PULL_REQUEST_GUIDELINES.md](./PULL_REQUEST_GUIDELINES.md) - Pull request submission guidelines
    - [README.md](./README.md) - Project overview
    - [SECURITY.md](./SECURITY.md) - Security policy and reporting
    - [TODO.md](./TODO.md) - Where planned work is tracked
    - [VERSIONING.md](./VERSIONING.md) - Versioning strategy for the project

## Code of Conduct

This project adheres to the **Contributor Covenant Code of Conduct**. By participating, you agree to abide by its terms.  
Read the full Contributor Covenant Code of Conduct in the [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md) file.

## Contact

If you have any questions or suggestions regarding devpilot, feel free to open an issue or submit a pull request in this repository.

You can also reach me via email at: **<contact@dileepa.dev>**
