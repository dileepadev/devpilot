"""Broken connections, redirects, picky models and Ctrl+C: clear errors, no leaked keys, a usable conversation."""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from devpilot.agent import Agent
from devpilot.cli import main
from devpilot.http import HttpClient, HttpError, Request, Response, _same_service, urllib_transport
from devpilot.llm import AnthropicClient, LLMError, OpenAICompatibleClient
from devpilot.tools import Registry, Tool

from conftest import FakeModel, FakeTransport, call, say

KEYS = {"Authorization": "Bearer tok", "x-api-key": "tok", "api-key": "tok"}


@pytest.fixture
def serve():
    """Start local servers. Each gets a function that answers one request."""
    servers = []

    def start(answer):
        class Handler(BaseHTTPRequestHandler):
            def handle_any(self):
                self.rfile.read(int(self.headers.get("Content-Length") or 0))
                self.close_connection = True
                answer(self)

            do_GET = do_POST = handle_any

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        servers.append(server)
        return server.server_address[1]

    yield start
    for server in servers:
        server.shutdown()
        server.server_close()


def reply(handler, status=200, body=b"{}", **headers):
    handler.send_response(status)
    for k, v in headers.items():
        handler.send_header(k.replace("_", "-"), v)
    handler.end_headers()
    handler.wfile.write(body)


# ------------------------------------------------------------- connections
def drop(handler):
    """Close the connection without an answer."""


def cut_off(handler):
    reply(handler, body=b'data: {"choices": [{"delta": {"content": "Hel"}}]}\n\n', Content_Length="5000")


@pytest.mark.parametrize("answer", [drop, cut_off])
def test_broken_connections_are_http_errors(serve, answer):
    url = f"http://127.0.0.1:{serve(answer)}/"
    with pytest.raises(HttpError, match="127.0.0.1"):
        urllib_transport(Request("GET", url))
    if answer is drop:
        with pytest.raises(HttpError):
            HttpClient().post_stream(url, json_body={})
        with pytest.raises(HttpError):
            HttpClient().stream_lines(url)


def test_dropped_connection_is_retried_then_explained(serve, repo, ui):
    seen = []
    port = serve(lambda h: seen.append(h.path))
    client = OpenAICompatibleClient(f"http://127.0.0.1:{port}/v1", "m", sleep=lambda _: None)
    with pytest.raises(LLMError, match="Could not reach the model"):
        client.chat([])
    assert len(seen) == 4  # once, and three retries


def test_answer_that_breaks_part_way(ui):
    def lines():
        yield 'data: {"choices": [{"delta": {"content": "Hel"}}]}'
        raise HttpError(0, "the stream was cut off")

    pieces = []
    client = OpenAICompatibleClient("https://x/v1", "m", on_text=pieces.append, sleep=lambda _: None)
    client.http.post_stream = lambda *a, **k: type("R", (), {"status": 200, "headers": {}, "lines": lines()})()
    with pytest.raises(LLMError, match="stopped part way"):
        client.chat([])
    assert pieces == ["Hel"]


@pytest.mark.parametrize("argv, message", [(["ask", "x"], "did not answer with JSON"), (["models"], "Could not list models")])
def test_endpoint_that_is_not_a_model_api(repo, ui, argv, message):
    t = FakeTransport({"example.com": "<html>Sign in to the network</html>"})
    code = main([*argv, "-C", str(repo)], ui=ui, http=HttpClient(t), interactive=False,
                env={"DEVPILOT_BASE_URL": "https://example.com/v1", "DEVPILOT_MODEL": "m"})
    assert code == 1 and message in ui.err.getvalue()


# --------------------------------------------------------------- redirects
def test_keys_do_not_follow_a_redirect_to_another_host(serve):
    seen = []

    def target(handler):
        seen.append({k.lower() for k in handler.headers.keys()} & {k.lower() for k in KEYS})
        reply(handler)

    port = serve(target)
    other_host = serve(lambda h: reply(h, 302, Location=f"http://localhost:{port}/"))
    client = HttpClient()
    url = f"http://127.0.0.1:{other_host}/"
    client.get_json(url, headers=KEYS)
    client.stream_lines(url, headers=KEYS)
    client.post_stream(url, headers=KEYS, json_body={}).read_text()
    assert seen == [set(), set(), set()]


def test_keys_follow_a_redirect_on_the_same_service(serve):
    seen = []

    def answer(handler):
        if handler.path == "/old":
            return reply(handler, 302, Location="/new")
        seen.append(handler.headers.get("Authorization"))
        reply(handler)

    HttpClient().get_json(f"http://127.0.0.1:{serve(answer)}/old", headers=KEYS)
    assert seen == ["Bearer tok"]


@pytest.mark.parametrize("old, new, same", [
    ("https://a.com/x", "https://a.com/y", True), ("https://a.com/x", "https://a.com:443/y", True),
    ("http://a.com/x", "https://a.com/x", True), ("https://a.com/x", "http://a.com/x", False),
    ("https://a.com/x", "https://b.com/x", False), ("https://a.com/x", "https://a.com.evil.com/x", False),
    ("https://a.com/x", "https://a.com:8443/x", False),
])
def test_same_service(old, new, same):
    assert _same_service(old, new) is same


# ------------------------------------------------------------ picky models
@pytest.mark.parametrize("stream", [True, False])
def test_model_that_rejects_temperature(stream):
    def answer(req):
        if "temperature" in json.loads(req.body):
            return Response(400, {}, json.dumps({"error": {
                "message": "Unsupported value: 'temperature' does not support 0.2 with this model."}}))
        if json.loads(req.body).get("stream"):
            return 'data: {"choices": [{"delta": {"content": "hi"}}]}\n\ndata: [DONE]\n'
        return {"choices": [{"message": {"content": "hi"}}]}

    t = FakeTransport({"/chat/completions": answer})
    client = OpenAICompatibleClient("https://x/v1", "m", http=HttpClient(t),
                                    on_text=(lambda _: None) if stream else None)
    assert client.chat([]).content == "hi"
    sent = len(t.requests)
    assert client.chat([]).content == "hi" and len(t.requests) == sent + 1  # remembered: no failed request again
    assert bool(json.loads(t.requests[-1].body).get("stream")) is stream


def test_other_bad_requests_are_not_repeated():
    t = FakeTransport({"/chat/completions": Response(400, {}, json.dumps({"error": {"message": "unknown model"}}))})
    with pytest.raises(LLMError, match="unknown model"):
        OpenAICompatibleClient("https://x/v1", "m", http=HttpClient(t)).chat([])
    assert len(t.requests) == 1


def test_anthropic_keeps_its_tools_when_the_step_limit_turns_them_off(ui):
    answers = [
        {"content": [{"type": "tool_use", "id": "t1", "name": "look", "input": {}}], "stop_reason": "tool_use"},
        {"content": [{"type": "text", "text": "Partial answer."}], "stop_reason": "end_turn"},
    ]
    t = FakeTransport({"/messages": lambda req: answers.pop(0)})
    registry = Registry()
    registry.add(Tool("look", "Look", {"type": "object", "properties": {}}, lambda: "seen"))
    agent = Agent(AnthropicClient("https://x/v1", "m", http=HttpClient(t)), registry, "sys", ui=ui, max_steps=1)
    assert agent.run("go").answer == "Partial answer."
    first, last = (json.loads(r.body) for r in t.requests)
    assert last["tools"] == first["tools"] and last["tool_choice"] == {"type": "none"} and "tool_choice" not in first


# ------------------------------------------------------------------ Ctrl+C
def test_conversation_is_still_valid_after_ctrl_c(ui):
    def interrupt():
        raise KeyboardInterrupt

    registry = Registry()
    registry.add(Tool("ok", "", {}, lambda: "fine"))
    registry.add(Tool("slow", "", {}, interrupt))
    both = call("ok")
    both.tool_calls += call("slow").tool_calls + call("ok").tool_calls
    both.tool_calls[2].id = "id_never_ran"
    model = FakeModel([both, say("Carrying on.")])
    agent = Agent(model, registry, "sys", ui=ui)
    with pytest.raises(KeyboardInterrupt):
        agent.run("go")
    assert agent.run("continue").answer == "Carrying on."
    results = {m["tool_call_id"]: m["content"] for m in model.calls[1]["messages"] if m["role"] == "tool"}
    assert set(results) == {"id_ok", "id_slow", "id_never_ran"}
    assert results["id_ok"] == "fine" and "interrupted" in results["id_slow"]
