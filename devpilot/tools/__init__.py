"""Tool registry: what the agent can call, with JSON schemas for the model."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Callable

MAX_OUTPUT_CHARS = 12_000


class ToolError(Exception):
    """An expected failure the model should see and recover from."""


@dataclass
class Tool:
    name: str
    description: str
    parameters: dict[str, Any]
    func: Callable[..., str]
    risky: bool = False  # risky tools go through the Approver themselves
    group: str = "repo"

    def schema(self) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {"name": self.name, "description": self.description, "parameters": self.parameters},
        }


@dataclass
class Registry:
    tools: dict[str, Tool] = field(default_factory=dict)

    def add(self, tool: Tool) -> None:
        self.tools[tool.name] = tool

    def names(self) -> list[str]:
        return sorted(self.tools)

    def schemas(self) -> list[dict[str, Any]]:
        return [t.schema() for t in self.tools.values()]

    def without_risky(self) -> "Registry":
        return Registry({n: t for n, t in self.tools.items() if not t.risky})

    def run(self, name: str, arguments: dict[str, Any]) -> str:
        tool = self.tools.get(name)
        if tool is None:
            return f"Error: there is no tool named '{name}'. Available tools: {', '.join(self.names())}."
        try:
            result = tool.func(**arguments)
        except TypeError as e:
            return f"Error: bad arguments for {name}: {e}"
        except ToolError as e:
            return f"Error: {e}"
        except Exception as e:  # noqa: BLE001 - the model should see any failure
            return f"Error: {name} failed with {type(e).__name__}: {e}"
        return truncate(result if isinstance(result, str) else json.dumps(result, indent=2, default=str))


def truncate(text: str, limit: int = MAX_OUTPUT_CHARS) -> str:
    if len(text) <= limit:
        return text
    head = text[: limit * 2 // 3]
    tail = text[-limit // 3:]
    return f"{head}\n\n… [{len(text) - limit} characters cut] …\n\n{tail}"


_SECRET_PATTERNS = [
    re.compile(r"\b(?:sk|pk|rk)-[A-Za-z0-9_\-]{16,}"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}"),
    re.compile(r"\bAIza[0-9A-Za-z_\-]{30,}"),
    re.compile(r"\bsbp_[A-Za-z0-9]{20,}"),
    re.compile(r"\beyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}"),  # JWTs
    re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._\-]{16,}"),
    re.compile(r"(?i)\b(password|passwd|secret|api[_-]?key|token)(\s*[=:]\s*)(['\"]?)[^\s'\"]{6,}"),
]


def redact(text: str, known_secrets: list[str] | None = None) -> str:
    """Mask secrets before text is sent to the model."""
    for secret in known_secrets or []:
        text = text.replace(secret, "[REDACTED]")
    for pat in _SECRET_PATTERNS:
        if pat.groups >= 3:
            text = pat.sub(lambda m: f"{m.group(1)}{m.group(2)}{m.group(3)}[REDACTED]", text)
        elif pat.groups == 1:
            text = pat.sub(lambda m: f"{m.group(1)}[REDACTED]", text)
        else:
            text = pat.sub("[REDACTED]", text)
    return text
