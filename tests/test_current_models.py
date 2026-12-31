"""What today's models ask for: their own fields sent back, no reasoning next to tools, and time to answer.

Each fake server refuses a request the way the real one is documented to.
"""

import json
import re
from pathlib import Path

import pytest

from devpilot.agent import Agent
from devpilot.approval import Approver
from devpilot.config import AUTO_ORDER, PROVIDERS, load_config
from devpilot.http import HttpClient, Response
from devpilot.llm import OpenAICompatibleClient, make_client
from devpilot.tools import Registry
from devpilot.tools.repo import RepoTools

from conftest import FakeTransport

README = Path(__file__).resolve().parent.parent / "README.md"


def bad_request(message: str) -> Response:
    return Response(400, {}, json.dumps({"error": {"message": message}}))


def reply(message: dict, stream: bool) -> object:
    """One answer, whole or cut into chunks as a stream sends it."""
    if not stream:
        return {"choices": [{"message": message}]}
    chunks = []
    for key in ("reasoning_content", "content"):
        text = message.get(key) or ""
        chunks += [{key: piece} for piece in (text[:4], text[4:]) if piece]
    chunks += [{"reasoning_details": [part]} for part in message.get("reasoning_details", [])]
    chunks += [{"tool_calls": [{"index": i, **c}]} for i, c in enumerate(message.get("tool_calls", []))]
    return "".join(f"data: {json.dumps({'choices': [{'delta': c}]})}\n\n" for c in chunks) + "data: [DONE]\n"


def tool_call(id_: str, **extra) -> dict:
    return {"id": id_, "type": "function", "function": {"name": "read_file", "arguments": '{"path": "app/mathx.py"}'}, **extra}


def run_agent(server, repo, ui, stream: bool) -> tuple[Agent, FakeTransport, str]:
    t = FakeTransport({"/chat/completions": server})
    client = OpenAICompatibleClient("https://x/v1", "m", http=HttpClient(t), sleep=lambda _: None,
                                    on_text=(lambda _: None) if stream else None)
    registry = Registry()
    RepoTools(repo, Approver("deny", ui, interactive=False)).register(registry)
    agent = Agent(client, registry, "system", ui=ui)
    return agent, t, agent.run("what does add do?").answer


@pytest.mark.parametrize("stream", [True, False])
def test_reasoning_is_sent_back_during_tool_calls(repo, ui, stream):
    """DeepSeek answers 400 when an earlier message has lost its reasoning_content."""
    def server(req):
        body = json.loads(req.body)
        earlier = [m for m in body["messages"] if m["role"] == "assistant"]
        if any(m.get("reasoning_content") != "I should read it." for m in earlier):
            return bad_request("The reasoning_content in the thinking mode must be passed back to the API.")
        if len(earlier) == 1:
            return reply({"content": "It subtracts.", "reasoning_content": "I should read it."}, body.get("stream", False))
        return reply({"content": "", "reasoning_content": "I should read it.", "tool_calls": [tool_call("a")]},
                     body.get("stream", False))

    agent, t, answer = run_agent(server, repo, ui, stream)
    assert answer == "It subtracts."
    assert "I should read it." not in ui.out.getvalue() + ui.err.getvalue()  # reasoning is never shown
    assert "reasoning_effort" not in json.loads(t.requests[-1].body)


@pytest.mark.parametrize("stream", [True, False])
def test_thought_signature_is_sent_back_with_its_call(repo, ui, stream):
    """Gemini answers 400 when a tool call has lost its signature. Only the first of two parallel calls has one."""
    signature = {"google": {"thought_signature": "c2lnbmF0dXJl"}}

    def server(req):
        body = json.loads(req.body)
        calls = [c for m in body["messages"] for c in m.get("tool_calls", [])]
        if not calls:
            return reply({"tool_calls": [tool_call("a", extra_content=signature), tool_call("b")]}, body.get("stream", False))
        if calls[0].get("extra_content") != signature or "extra_content" in calls[1]:
            return bad_request("Function call is missing a thought_signature in functionCall parts.")
        return reply({"content": "It subtracts."}, body.get("stream", False))

    assert run_agent(server, repo, ui, stream)[2] == "It subtracts."


@pytest.mark.parametrize("stream", [True, False])
def test_reasoning_details_keep_their_order_and_parts(repo, ui, stream):
    """OpenRouter wants its list back as it was: a stream sends one item in several parts."""
    whole = [{"type": "reasoning.text", "index": 0, "text": "Read it.", "signature": "sig"},
             {"type": "reasoning.encrypted", "index": 1, "data": "AAAA"}]
    parts = [{"type": "reasoning.text", "index": 0, "text": "Read ", "signature": None},
             {"type": "reasoning.text", "index": 0, "text": "it.", "signature": "sig"}, whole[1]]
    seen = []

    def server(req):
        body = json.loads(req.body)
        earlier = [m for m in body["messages"] if m["role"] == "assistant"]
        if earlier:
            seen.append(earlier[0]["reasoning_details"])
            return reply({"content": "ok"}, body.get("stream", False))
        return reply({"reasoning_details": parts if stream else whole, "tool_calls": [tool_call("a")]}, body.get("stream", False))

    run_agent(server, repo, ui, stream)
    assert seen == [whole]


@pytest.mark.parametrize("stream", [True, False])
def test_model_that_takes_tools_only_without_reasoning(repo, ui, stream):
    """gpt-6-luna on chat completions; it can refuse the temperature as well."""
    def server(req):
        body = json.loads(req.body)
        if "temperature" in body:
            return bad_request("Unsupported parameter: 'temperature' is not supported with this model.")
        if body.get("tools") and body.get("reasoning_effort") != "none":
            return bad_request("Function tools with reasoning_effort are not supported in /v1/chat/completions.")
        return reply({"content": "ok"}, body.get("stream", False))

    agent, t, answer = run_agent(server, repo, ui, stream)
    assert answer == "ok"
    sent = len(t.requests)
    assert agent.run("again").answer == "ok" and len(t.requests) == sent + 1  # remembered
    assert bool(json.loads(t.requests[-1].body).get("stream")) is stream


def test_a_setting_that_stays_rejected_is_an_error_not_a_loop(repo, ui):
    with pytest.raises(Exception, match="reasoning_effort"):
        run_agent(lambda req: bad_request("reasoning_effort: this value is not supported"), repo, ui, False)


def test_replies_without_these_fields_add_nothing(repo, ui):
    def server(req):
        done = any(m["role"] == "tool" for m in json.loads(req.body)["messages"])
        return reply({"content": "ok", "annotations": [], "refusal": None} if done else {"tool_calls": [tool_call("a")]}, False)

    _, t, _ = run_agent(server, repo, ui, False)
    sent = next(m for m in json.loads(t.requests[-1].body)["messages"] if m["role"] == "assistant")
    assert set(sent) == {"role", "content", "tool_calls"} and set(sent["tool_calls"][0]) == {"id", "type", "function"}


@pytest.mark.parametrize("env,minutes", [({}, 15), ({"DEVPILOT_BASE_URL": "http://127.0.0.1:9/v1", "DEVPILOT_MODEL": "m"}, 15),
                                         ({"GROQ_API_KEY": "g" * 20}, 2)])
def test_a_local_model_gets_more_time(repo, env, minutes):
    assert make_client(load_config(repo=str(repo), env=env)).timeout == minutes * 60


def test_search_says_when_the_glob_may_be_the_reason(repo, ui):
    tools = RepoTools(repo, Approver("deny", ui, interactive=False))
    assert "Try without glob" in tools.search_code("greet", path="app", glob="/*.py")
    assert "glob" not in tools.search_code("nothing-has-this-text")


# ------------------------------------------------------------ the README's table
def test_readme_lists_every_provider_with_its_key_and_default_model():
    table = "\n".join(line for line in README.read_text(encoding="utf-8").splitlines() if line.startswith("| "))
    for p in PROVIDERS.values():
        if p.key_env:
            assert f"`{p.key_env}`" in table, p.name
        if p.default_model and p.name != "llamacpp":  # llama.cpp serves one model and ignores the name
            assert f"`{p.default_model}`" in table, p.name


def test_readme_names_the_order_in_which_providers_are_picked():
    text = README.read_text(encoding="utf-8")
    order = re.search(r"in this order: ([^.]+)\.", text).group(1).lower().split(", ")
    assert order == AUTO_ORDER
