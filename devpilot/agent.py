"""The agent loop: ask the model, run the tools it calls, repeat."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from devpilot.llm import ChatModel, LLMError, ToolCall
from devpilot.tools import Registry, redact
from devpilot.ui import UI


@dataclass
class RunResult:
    answer: str
    steps: int
    tool_calls: list[str] = field(default_factory=list)
    hit_step_limit: bool = False
    usage: dict[str, int] = field(default_factory=dict)
    streamed: bool = False  # the answer was already printed as it arrived


def _summarize_args(args: dict[str, Any]) -> str:
    parts = []
    for k, v in args.items():
        s = str(v).replace("\n", "⏎")
        parts.append(f"{k}={s[:60] + '…' if len(s) > 60 else s}")
    return ", ".join(parts)


class Agent:
    def __init__(self, model: ChatModel, registry: Registry, system_prompt: str, *, ui: UI | None = None,
                 max_steps: int = 25, secrets: list[str] | None = None):
        self.model = model
        self.registry = registry
        self.ui = ui or UI()
        self.max_steps = max_steps
        self.secrets = secrets or []
        self.messages: list[dict[str, Any]] = [{"role": "system", "content": system_prompt}]

    def reset(self) -> None:
        self.messages = self.messages[:1]

    def run(self, user_input: str) -> RunResult:
        try:
            return self._run(user_input)
        except (KeyboardInterrupt, LLMError) as e:
            self.ui.end_stream()
            self._answer_open_calls()
            if isinstance(e, LLMError):  # a provider can repeat the key it was sent
                raise LLMError(redact(str(e), self.secrets)) from e
            raise

    def _answer_open_calls(self) -> None:
        """After Ctrl+C, give each tool call that has no result one: providers reject a conversation without it."""
        for i in range(len(self.messages) - 1, -1, -1):
            if self.messages[i]["role"] == "assistant":
                answered = {m.get("tool_call_id") for m in self.messages[i + 1:]}
                for c in self.messages[i].get("tool_calls") or []:
                    if c["id"] not in answered:
                        self.messages.append({"role": "tool", "tool_call_id": c["id"], "name": c["function"]["name"],
                                              "content": "The user interrupted this tool call, so it may not have finished."})
                return

    def _run(self, user_input: str) -> RunResult:
        self.messages.append({"role": "user", "content": user_input})
        calls_made: list[str] = []
        usage: dict[str, int] = {}
        schemas = self.registry.schemas() or None

        for step in range(1, self.max_steps + 1):
            reply = self.model.chat(self.messages, schemas)
            if reply.streamed:
                self.ui.end_stream()
            for k, v in reply.usage.items():
                usage[k] = usage.get(k, 0) + v
            self.messages.append(reply.to_dict())
            if not reply.tool_calls:
                return RunResult((reply.content or "").strip(), step, calls_made, usage=usage,
                                 streamed=reply.streamed)
            if reply.content and reply.content.strip() and not reply.streamed:
                self.ui.info(reply.content.strip())
            for call in reply.tool_calls:
                calls_made.append(call.name)
                result = self._execute(call)
                self.messages.append({"role": "tool", "tool_call_id": call.id, "name": call.name,
                                      "content": result})

        # Out of steps: ask for a final answer with no more tool use.
        self.messages.append({"role": "user", "content": (
            "You have reached the step limit. Stop calling tools and give your best final answer now, "
            "including what you could not finish.")})
        reply = self.model.chat(self.messages, None)
        if reply.streamed:
            self.ui.end_stream()
        self.messages.append(reply.to_dict())
        return RunResult((reply.content or "").strip(), self.max_steps, calls_made, hit_step_limit=True,
                         usage=usage, streamed=reply.streamed)

    def _execute(self, call: ToolCall) -> str:
        try:
            args = call.parsed_arguments()
        except (ValueError, json.JSONDecodeError) as e:
            self.ui.tool_call(call.name, "(bad arguments)")
            return f"Error: the arguments were not valid JSON ({e}). Send a JSON object."
        self.ui.tool_call(call.name, _summarize_args(args))
        result = self.registry.run(call.name, args, self.secrets)
        self.ui.tool_result(result)
        return result
