# Security Policy

The [devpilot](https://github.com/dileepadev/devpilot) project team takes security issues very seriously. We appreciate your efforts to responsibly disclose any security vulnerabilities you find.

## Supported Versions

devpilot is in early development. Security fixes are made on `main` and included in the next release. Only the latest release receives fixes.

## Reporting a Vulnerability

If you discover a security vulnerability, please send an email to **<contact@dileepa.dev>**. Please do not create a public issue for the vulnerability.

Your email should include the following information:

- A description of the vulnerability
- Steps to reproduce the vulnerability (for prompt-injection issues, the exact file, log line or input that triggered it, and the devpilot command you ran)
- Possible impact of the vulnerability
- Any suggested mitigation or remediation steps

We will respond to your email as soon as possible and work with you to address any security issues.

## Scope

devpilot is a command-line agent that reads a repository, can edit files and run commands after the user approves them, reads Vercel, Netlify, Supabase, GitHub and Sentry data with the user's own tokens, and can post a pull request review after the user approves it.

**In scope:**

- Prompt injection, from repository files, commit messages, deployment logs, database logs or CI output, that leads to a file change or command running without the user's approval
- Ways around the approval gate, including posting to GitHub without approval, commands that the dangerous-command list should catch but doesn't, and risky tools reaching a read-only mode
- File tools reading or writing outside the repository root, or reading secret files such as `.env` or private keys
- API keys or tokens leaking into the model's context, the terminal output, child processes or logs despite redaction
- Exposed secrets, CI/CD or supply-chain weaknesses (dependencies, GitHub Actions)

**Out of scope (please use a public issue instead):**

- Wrong answers, bad edits or loops with no security impact: use the **Agent Behavior** issue template
- Commands that the user approved and that did what the approval prompt showed
- Problems that need an attacker who already controls the user's machine or environment variables

Please don't include real API keys, tokens or personal data in your reports.

## Bug Bounty Program

At this time, we do not offer a bug bounty program. If we decide to introduce one in the future, details will be shared here.

## Maintainer Responsibilities

Maintainers are responsible for the security of the project. This includes:

- Responding to security reports in a timely manner
- Investigating reported vulnerabilities
- Developing and releasing patches for confirmed vulnerabilities
- Adding a regression test when a report involves the approval gate, the sandbox or redaction
- Communicating with the reporting party as the issue is addressed
- Regularly reviewing and auditing the security of the project

## Disclosures

- We will acknowledge receipt of your report within one business day as soon as possible.
- We will confirm the vulnerability and determine its impact.
- We will release a fix as soon as possible, depending on the complexity of the issue.
- We will communicate the vulnerability and any patches or workarounds to our users.

Thank you for your help in making the [devpilot](https://github.com/dileepadev/devpilot) project a more secure place.
