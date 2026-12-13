---
name: 🤖 Agent Behavior
about: Report a wrong answer, a bad edit, a risky action or a loop by the agent
title: "🤖 Agent: Enter a short description of the problem"
labels: "agent behavior"
assignees: "dileepadev"
---

## 🤖 Agent Behavior Report

<!-- Please remove API keys, tokens, private code and personal data before posting. For a way to bypass the approval gate, read secrets or escape the repository, follow SECURITY.md and do not open a public issue. -->

### 💬 What You Asked

<!-- [REQUIRED] The command you ran, e.g. `devpilot fix "login returns 500"`. -->

### 🤖 What devpilot Did

<!-- [REQUIRED] What the agent answered or did. Paste the tool calls it printed (the `→ tool_name ...` lines) and its final answer. Run with `-v` to see tool output. -->

### ✅ What It Should Have Done

<!-- [REQUIRED] The answer or action you expected. -->

### 🏷️ What Went Wrong

<!-- [REQUIRED] Tick the closest match. -->

- [ ] Wrong or made-up answer (file, function or log line that doesn't exist)
- [ ] Wrong `path:line` reference
- [ ] Bad or unnecessary edit
- [ ] Ran a command it shouldn't have, or asked for approval when it didn't need to
- [ ] Didn't ask for approval when it should have
- [ ] Looped or hit the step limit without an answer
- [ ] Misread a deploy, log or CI failure
- [ ] Not sure

### ✨ Environment

<!-- [REQUIRED] Paste the output of `devpilot doctor` (it shows no secrets). -->

<!-- example:
- 📦 Version: [e.g. 0.1.0 or commit SHA]
- 🤖 Provider and model: [e.g. gemini / gemini-2.5-flash]
- 🧭 Command: [ask / explain / plan / fix / review / deploy / commit / chat]
- 🐍 Python / OS: [e.g. 3.12, Ubuntu 24.04]
-->

### 📝 Additional Information

<!-- [OPTIONAL] Any additional context. Remove if not needed. -->
