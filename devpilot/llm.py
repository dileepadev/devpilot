"""A minimal client for any OpenAI-compatible chat-completions API.

Works with Gemini (OpenAI-compatible endpoint), OpenRouter, OpenAI,
GitHub Models, Ollama, LM Studio, vLLM and anything else that speaks the
same protocol with tool calling.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Any, Protocol

from devpilot.http import HttpClient, HttpError, raise_for_status


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: str  # raw JSON text, as the model sent it

    def parsed_arguments(self) -> dict[str, Any]:
        if not self.arguments or not self.arguments.strip():
            return {}
        value = json.loads(self.arguments)
        if not isinstance(value, dict):
            raise ValueError("tool arguments must be a JSON object")
        return value


@dataclass
class AssistantMessage:
    content: str | None
    tool_calls: list[ToolCall] = field(default_factory=list)
    usage: dict[str, int] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        msg: dict[str, Any] = {"role": "assistant", "content": self.content or ""}
        if self.tool_calls:
            msg["tool_calls"] = [
                {"id": c.id, "type": "function", "function": {"name": c.name, "arguments": c.arguments or "{}"}}
                for c in self.tool_calls
            ]
        return msg


class ChatModel(Protocol):
    model: str

    def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None = None) -> AssistantMessage:
        ...


class LLMError(Exception):
    pass


class OpenAICompatibleClient:
    def __init__(
        self,
        base_url: str,
        model: str,
        api_key: str | None = None,
        *,
        http: HttpClient | None = None,
        temperature: float = 0.2,
        timeout: float = 120.0,
        max_retries: int = 3,
        sleep=time.sleep,
    ):
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.api_key = api_key
        self.http = http or HttpClient()
        self.temperature = temperature
        self.timeout = timeout
        self.max_retries = max_retries
        self._sleep = sleep

    def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None = None) -> AssistantMessage:
        payload: dict[str, Any] = {"model": self.model, "messages": messages, "temperature": self.temperature}
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"
        headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}

        attempt = 0
        while True:
            try:
                resp = self.http.request(
                    "POST", f"{self.base_url}/chat/completions", headers=headers, json_body=payload,
                    timeout=self.timeout,
                )
            except HttpError as e:
                if attempt < self.max_retries:
                    attempt += 1
                    self._sleep(min(2 ** attempt, 20))
                    continue
                hint = " Is Ollama running?" if ":11434" in self.base_url else ""
                raise LLMError(f"Could not reach the model at {self.base_url}.{hint} ({e})") from e

            if resp.status in (429, 500, 502, 503, 504) and attempt < self.max_retries:
                attempt += 1
                retry_after = resp.headers.get("retry-after", "")
                delay = float(retry_after) if retry_after.replace(".", "", 1).isdigit() else 2 ** attempt
                self._sleep(min(delay, 30))
                continue
            try:
                raise_for_status(resp)
            except HttpError as e:
                raise LLMError(f"The model provider returned an error. {e}") from e
            return parse_completion(resp.json())


def parse_completion(data: Any) -> AssistantMessage:
    if not isinstance(data, dict) or not data.get("choices"):
        raise LLMError(f"Unexpected response from the model provider: {str(data)[:300]}")
    message = data["choices"][0].get("message") or {}
    calls = []
    for i, raw in enumerate(message.get("tool_calls") or []):
        fn = raw.get("function") or {}
        args = fn.get("arguments")
        if isinstance(args, dict):  # some local servers send an object, not a string
            args = json.dumps(args)
        calls.append(ToolCall(id=raw.get("id") or f"call_{i}", name=fn.get("name", ""), arguments=args or "{}"))
    content = message.get("content")
    if isinstance(content, list):  # content parts
        content = "".join(p.get("text", "") for p in content if isinstance(p, dict))
    usage = {k: v for k, v in (data.get("usage") or {}).items() if isinstance(v, int)}
    return AssistantMessage(content=content, tool_calls=calls, usage=usage)
