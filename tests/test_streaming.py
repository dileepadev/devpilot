"""Streaming: answers print as they arrive, tool calls survive being split, and providers that
don't stream still work."""

import io
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from devpilot.cli import main, want_stream
from devpilot.http import HttpClient, Response
from devpilot.llm import AnthropicClient, LLMError, OpenAICompatibleClient, to_anthropic_messages
from devpilot.ui import UI

from conftest import FakeTransport


def sse(*events, done=True):
    lines = [f"data: {json.dumps(e)}" for e in events]
    if done:
        lines.append("data: [DONE]")
    return "\n\n".join(lines) + "\n"


def chunk(content=None, tool_calls=None, **extra):
    delta = {}
    if content is not None:
        delta["content"] = content
    if tool_calls is not None:
        delta["tool_calls"] = tool_calls
    return {"choices": [{"delta": delta}], **extra}


def streaming_client(t, pieces):
    return OpenAICompatibleClient("https://api.example.com/v1", "m", "k", http=HttpClient(t),
                                  on_text=pieces.append, sleep=lambda _: None)


def test_text_arrives_in_pieces():
    t = FakeTransport({"/chat/completions": sse(chunk("Hel"), chunk("lo"), chunk(" world"),
                                                {"choices": [], "usage": {"total_tokens": 9}})})
    pieces = []
    msg = streaming_client(t, pieces).chat([{"role": "user", "content": "hi"}])
    assert pieces == ["Hel", "lo", " world"]
    assert msg.content == "Hello world" and msg.streamed and msg.usage == {"total_tokens": 9}
    assert json.loads(t.requests[0].body)["stream"] is True
    assert t.requests[0].headers["Accept"] == "text/event-stream"


def test_tool_calls_split_across_chunks():
    body = sse(
        chunk(tool_calls=[{"index": 0, "id": "c1", "type": "function",
                           "function": {"name": "read_file", "arguments": ""}}]),
        chunk(tool_calls=[{"index": 0, "function": {"arguments": '{"pa'}}]),
        chunk(tool_calls=[{"index": 1, "id": "c2", "function": {"name": "search_code", "arguments": '{"q":'}}]),
        chunk(tool_calls=[{"index": 0, "function": {"arguments": 'th": "a.py"}'}}]),
        chunk(tool_calls=[{"index": 1, "function": {"arguments": ' "add"}'}}]),
    )
    pieces = []
    msg = streaming_client(FakeTransport({"/chat/completions": body}), pieces).chat([])
    assert [(c.id, c.name, c.parsed_arguments()) for c in msg.tool_calls] == [
        ("c1", "read_file", {"path": "a.py"}), ("c2", "search_code", {"q": "add"})]
    assert pieces == [] and not msg.streamed


def test_whole_tool_calls_without_index():
    body = sse(chunk(tool_calls=[{"id": "x", "function": {"name": "git", "arguments": {"args": "status"}}}]))
    msg = streaming_client(FakeTransport({"/chat/completions": body}), []).chat([])
    assert msg.tool_calls[0].name == "git" and msg.tool_calls[0].parsed_arguments() == {"args": "status"}


def test_falls_back_when_the_provider_does_not_stream():
    def reply(req):
        if json.loads(req.body).get("stream"):
            return Response(400, {}, json.dumps({"error": {"message": "stream is not supported"}}))
        return {"choices": [{"message": {"content": "whole answer"}}]}

    t = FakeTransport({"/chat/completions": reply})
    client = streaming_client(t, [])
    assert client.chat([]).content == "whole answer"
    assert client.chat([]).content == "whole answer"
    assert [json.loads(r.body).get("stream") for r in t.requests] == [True, None, None]


def test_server_that_ignores_stream_and_sends_json():
    t = FakeTransport({"/chat/completions": {"choices": [{"message": {"content": "plain"}}]}})
    pieces = []
    msg = streaming_client(t, pieces).chat([])
    assert msg.content == "plain" and not msg.streamed


def test_stream_error_event():
    t = FakeTransport({"/chat/completions": sse({"error": {"message": "overloaded"}})})
    with pytest.raises(LLMError, match="overloaded"):
        streaming_client(t, []).chat([])


def test_auth_errors_do_not_fall_back():
    t = FakeTransport({"/chat/completions": Response(401, {}, json.dumps({"error": {"message": "bad key"}}))})
    with pytest.raises(LLMError, match="bad key"):
        streaming_client(t, []).chat([])
    assert len(t.requests) == 1


def test_rate_limit_is_retried_while_streaming():
    answers = [Response(429, {"retry-after": "0"}, "{}"), sse(chunk("ok"))]
    t = FakeTransport({"/chat/completions": lambda req: answers.pop(0)})
    assert streaming_client(t, []).chat([]).content == "ok"


# ----------------------------------------------------------------- Anthropic
def anthropic_stream():
    events = [
        {"type": "message_start", "message": {"usage": {"input_tokens": 12}}},
        {"type": "content_block_start", "index": 0, "content_block": {"type": "thinking", "thinking": ""}},
        {"type": "content_block_delta", "index": 0, "delta": {"type": "thinking_delta", "thinking": "Let me look"}},
        {"type": "content_block_delta", "index": 0, "delta": {"type": "signature_delta", "signature": "sig-1"}},
        {"type": "content_block_stop", "index": 0},
        {"type": "content_block_start", "index": 1, "content_block": {"type": "text", "text": ""}},
        {"type": "content_block_delta", "index": 1, "delta": {"type": "text_delta", "text": "Reading "}},
        {"type": "content_block_delta", "index": 1, "delta": {"type": "text_delta", "text": "the file."}},
        {"type": "content_block_start", "index": 2,
         "content_block": {"type": "tool_use", "id": "tu1", "name": "read_file", "input": {}}},
        {"type": "content_block_delta", "index": 2, "delta": {"type": "input_json_delta", "partial_json": '{"path"'}},
        {"type": "content_block_delta", "index": 2, "delta": {"type": "input_json_delta", "partial_json": ': "a.py"}'}},
        {"type": "message_delta", "delta": {"stop_reason": "tool_use"}, "usage": {"output_tokens": 30}},
        {"type": "message_stop"},
    ]
    return "\n".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n" for e in events)


def test_anthropic_stream_rebuilds_blocks():
    t = FakeTransport({"/messages": anthropic_stream()})
    pieces = []
    client = AnthropicClient("https://api.anthropic.com/v1", "claude-opus-5-5", "k", http=HttpClient(t),
                             on_text=pieces.append)
    msg = client.chat([{"role": "user", "content": "go"}], [{"type": "function", "function": {"name": "read_file"}}])
    assert pieces == ["Reading ", "the file."] and msg.streamed
    assert msg.tool_calls[0].parsed_arguments() == {"path": "a.py"}
    assert msg.usage["total_tokens"] == 42
    assert msg.raw_blocks[0] == {"type": "thinking", "thinking": "Let me look", "signature": "sig-1"}
    _, out = to_anthropic_messages([{"role": "user", "content": "go"}, msg.to_dict()])
    assert out[1]["content"][2] == {"type": "tool_use", "id": "tu1", "name": "read_file", "input": {"path": "a.py"}}


def test_anthropic_stream_error():
    body = 'event: error\ndata: {"type": "error", "error": {"type": "overloaded_error", "message": "Overloaded"}}\n'
    client = AnthropicClient("https://x/v1", "m", "k", http=HttpClient(FakeTransport({"/messages": body})),
                             on_text=lambda _: None)
    with pytest.raises(LLMError, match="Overloaded"):
        client.chat([{"role": "user", "content": "x"}])


# ----------------------------------------------------------------------- CLI
def test_streamed_answer_is_printed_once(repo):
    t = FakeTransport({"/chat/completions": sse(chunk("It "), chunk("subtracts."))})
    ui = UI(out=io.StringIO(), err=io.StringIO(), color=False)
    code = main(["ask", "what", "-C", str(repo), "--stream"], ui=ui, http=HttpClient(t),
                env={"DEVPILOT_PROVIDER": "ollama"}, interactive=False)
    assert code == 0 and ui.out.getvalue() == "It subtracts.\n"


def test_no_stream_flag_waits_for_the_whole_answer(repo):
    t = FakeTransport({"/chat/completions": {"choices": [{"message": {"content": "done"}}]}})
    ui = UI(out=io.StringIO(), err=io.StringIO(), color=False)
    main(["ask", "x", "-C", str(repo), "--no-stream"], ui=ui, http=HttpClient(t), env={"DEVPILOT_PROVIDER": "ollama"})
    assert "stream" not in json.loads(t.requests[0].body) and ui.out.getvalue() == "done\n"


@pytest.mark.parametrize("flag, env, command, tty, expected", [
    (True, {}, "ask", False, True),
    (False, {}, "ask", True, False),
    (None, {"DEVPILOT_STREAM": "1"}, "ask", False, True),
    (None, {"DEVPILOT_STREAM": "off"}, "ask", True, False),
    (None, {}, "ask", True, True),
    (None, {}, "ask", False, False),
    (True, {}, "commit", True, False),
])
def test_when_to_stream(flag, env, command, tty, expected):
    out = io.StringIO()
    out.isatty = lambda: tty
    assert want_stream(flag, env, UI(out=out, err=io.StringIO(), color=False), command) is expected


def test_stream_over_real_http():
    """The urllib path reads server-sent events line by line from a local server."""
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            self.rfile.read(int(self.headers["Content-Length"]))
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            for piece in ("one ", "two"):
                self.wfile.write(f"data: {json.dumps(chunk(piece))}\n\n".encode())
                self.wfile.flush()
            self.wfile.write(b"data: [DONE]\n\n")

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        pieces = []
        client = OpenAICompatibleClient(f"http://127.0.0.1:{server.server_address[1]}/v1", "m", None,
                                        on_text=pieces.append)
        msg = client.chat([{"role": "user", "content": "hi"}])
    finally:
        server.shutdown()
    assert pieces == ["one ", "two"] and msg.content == "one two"
