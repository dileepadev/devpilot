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

    def run(self, name: str, arguments: dict[str, Any], secrets: list[str] | None = None) -> str:
        """A tool's result, masked and then cut to size: cutting first could leave half of a key, which no longer matches."""
        return truncate(redact(self._call(name, arguments), secrets))

    def _call(self, name: str, arguments: dict[str, Any]) -> str:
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
        return result if isinstance(result, str) else json.dumps(result, indent=2, default=str)


def truncate(text: str, limit: int = MAX_OUTPUT_CHARS) -> str:
    if len(text) <= limit:
        return text
    head = text[: limit * 2 // 3]
    tail = text[-limit // 3:]
    return f"{head}\n\n… [{len(text) - limit} characters cut] …\n\n{tail}"


# Names that hold a secret, with any prefix: password, DB_PASSWORD, stripe_secret_key, apiKey, access_token.
_SECRET_NAME = r"(?:password|passwd|secret|(?:secret|access|private|api)[_-]?key|token)"

# (pattern, replacement). Each pattern starts at a fixed prefix or at the start of a word, so matching
# stays fast on long lines.
_SECRET_PATTERNS: list[tuple[re.Pattern[str], str]] = [(re.compile(p), r) for p, r in [
    # Private keys: the base64 lines after the header, also behind line numbers, diff signs or "\n" escapes
    (r"(-----BEGIN [A-Z ]*PRIVATE KEY-----)(?:(?:\s|\\[rn]|[+|\-]|\b\d+\b)*[A-Za-z0-9+/=]{16,})+", r"\1[REDACTED]"),
    # Tokens with a known shape
    (r"\b(?:sk|pk|rk|csk)-[A-Za-z0-9_\-]{16,}", "[REDACTED]"),                       # OpenAI, Anthropic, Cerebras
    (r"\b(?:sk|rk)_(?:live|test)_[A-Za-z0-9]{10,}|\bwhsec_[A-Za-z0-9+/=]{16,}", "[REDACTED]"),  # Stripe
    (r"\bgh[pousr]_[A-Za-z0-9]{20,}|\bgithub_pat_[A-Za-z0-9_]{20,}|\bglpat-[\w\-]{20,}", "[REDACTED]"),
    (r"\bAIza[0-9A-Za-z_\-]{30,}", "[REDACTED]"),                                    # Google
    (r"\bgsk_[A-Za-z0-9]{20,}|\bhf_[A-Za-z0-9]{20,}|\bfw_[A-Za-z0-9]{20,}|\bxai-[A-Za-z0-9]{20,}", "[REDACTED]"),
    (r"\bsbp_[A-Za-z0-9]{20,}|\bsb_secret_[\w\-]{16,}", "[REDACTED]"),               # Supabase
    (r"\bnfp_[A-Za-z0-9]{20,}|\bsntry[su]_[\w+/=\-]{20,}|\bvc[aikpr]_[A-Za-z0-9]{20,}", "[REDACTED]"),
    (r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b|\bxox[a-z]-[A-Za-z0-9\-]{10,}|\bnpm_[A-Za-z0-9]{36}", "[REDACTED]"),
    (r"\beyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}", "[REDACTED]"),  # JWTs
    (r"(?i)(bearer\s+)[A-Za-z0-9._\-]{16,}", r"\1[REDACTED]"),
    (r"(?i)(authorization['\"]?\s*[:=]\s*['\"]?(?:basic|token)\s+)[^\s'\"]{8,}", r"\1[REDACTED]"),
    # The password in a URL: postgres://user:password@host
    (r"(://[^\s:/@'\"]*:)(?!\$[{(]|[<{])[^\s@/'\"]+(?=@)", r"\1[REDACTED]"),
    # password = value, token: value
    (r"(?i)\b(password|passwd|secret|api[_-]?key|token)(\s*[=:]\s*)(['\"]?)[^\s'\"]{6,}", r"\1\2\3[REDACTED]"),
    # "db_password": "value", stripeSecretKey = 'value': any prefix, when the value is a quoted literal
    (rf"(?i)((?<![\w-])[\w-]*{_SECRET_NAME}['\"]?\s*[=:]\s*)(['\"])[^\s'\"]{{6,}}(?=['\"])", r"\1\2[REDACTED]"),
    # DB_PASSWORD=value, as in .env files and shell scripts, but not DB_PASSWORD=${OTHER} or $(command)
    (r"((?<!\w)[A-Z0-9_]*(?:PASSWORD|PASSWD|SECRET|(?:SECRET|ACCESS|PRIVATE|API)_?KEY|TOKEN)=['\"]?)(?!\$[{(])[^\s'\"]{6,}",
     r"\1[REDACTED]"),
]]


def redact(text: str, known_secrets: list[str] | None = None) -> str:
    """Mask secrets before text is sent to the model."""
    for secret in known_secrets or []:
        text = text.replace(secret, "[REDACTED]")
    for pattern, replacement in _SECRET_PATTERNS:
        text = pattern.sub(replacement, text)
    return text
