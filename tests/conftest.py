"""Shared fakes: a scripted model and an offline HTTP transport.

Nothing in the test suite needs a network connection or an API key.
"""

from __future__ import annotations

import io
import json
import subprocess
from pathlib import Path
from typing import Any, Callable

import pytest

from devpilot.http import Request, Response
from devpilot.llm import AssistantMessage, ToolCall
from devpilot.ui import UI


class FakeModel:
    """Replays a script of replies and records what it was sent."""

    model = "fake-model"

    def __init__(self, script: list[AssistantMessage | Callable[[list[dict]], AssistantMessage]]):
        self.script = list(script)
        self.calls: list[dict[str, Any]] = []

    def chat(self, messages, tools=None):
        self.calls.append({"messages": json.loads(json.dumps(messages)), "tools": tools})
        if not self.script:
            return AssistantMessage(content="(script finished)")
        nxt = self.script.pop(0)
        return nxt(messages) if callable(nxt) else nxt

    def tool_names(self, call_index: int = 0) -> list[str]:
        return [t["function"]["name"] for t in self.calls[call_index]["tools"] or []]


def call(name: str, **args) -> AssistantMessage:
    return AssistantMessage(content=None, tool_calls=[ToolCall(id=f"id_{name}", name=name, arguments=json.dumps(args))])


def say(text: str) -> AssistantMessage:
    return AssistantMessage(content=text)


class FakeTransport:
    """Routes requests by substring match on the URL."""

    def __init__(self, routes: dict[str, Any] | None = None):
        self.routes: list[tuple[str, Any]] = list((routes or {}).items())
        self.requests: list[Request] = []

    def add(self, match: str, response: Any) -> None:
        self.routes.insert(0, (match, response))

    def __call__(self, req: Request) -> Response:
        self.requests.append(req)
        for match, resp in self.routes:
            if match in req.url:
                if callable(resp):
                    resp = resp(req)
                if isinstance(resp, Response):
                    return resp
                text = resp if isinstance(resp, str) else json.dumps(resp)
                return Response(200, {}, text)
        return Response(404, {}, json.dumps({"error": {"message": f"no fake route for {req.url}"}}))


@pytest.fixture
def ui():
    return UI(out=io.StringIO(), err=io.StringIO(), color=False)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A small git repository with a bug and a failing test."""
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "__init__.py").write_text("")
    (tmp_path / "app" / "mathx.py").write_text(
        "def add(a, b):\n    return a - b\n\n\ndef greet(name):\n    return f'Hello, {name}!'\n"
    )
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_mathx.py").write_text(
        "from app.mathx import add\n\n\ndef test_add():\n    assert add(2, 3) == 5\n"
    )
    (tmp_path / ".env").write_text("SECRET_KEY=super-secret-value-123\n")
    (tmp_path / ".env.example").write_text("SECRET_KEY=\n")
    (tmp_path / ".gitignore").write_text(".env\n__pycache__/\n")
    (tmp_path / "pyproject.toml").write_text("[project]\nname='demo'\nversion='0'\n")
    git = lambda *a: subprocess.run(["git", *a], cwd=tmp_path, check=True, capture_output=True)  # noqa: E731
    git("init", "-q", "-b", "main")
    git("config", "user.email", "test@example.com")
    git("config", "user.name", "Test")
    git("add", ".")
    git("commit", "-q", "-m", "initial")
    return tmp_path


@pytest.fixture
def base_env(repo: Path) -> dict[str, str]:
    return {"DEVPILOT_PROVIDER": "ollama"}
