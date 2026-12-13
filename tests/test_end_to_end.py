"""End to end over real HTTP: the CLI talks to a local fake OpenAI-compatible server.

The server runs on 127.0.0.1 inside the test, so this still needs no network
access and no API key.
"""

import io
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from devpilot.cli import main
from devpilot.ui import UI


def test_cli_against_local_openai_compatible_server(repo):
    seen = []
    replies = [
        {"role": "assistant", "content": None, "tool_calls": [
            {"id": "c1", "type": "function", "function": {"name": "read_file", "arguments": '{"path": "app/mathx.py"}'}}]},
        {"role": "assistant", "content": "add() returns a - b at app/mathx.py:2, so it subtracts."},
    ]

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            seen.append((self.path, self.headers.get("Authorization"), body))
            out = json.dumps({"choices": [{"message": replies.pop(0)}], "usage": {"total_tokens": 10}}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        ui = UI(out=io.StringIO(), err=io.StringIO(), color=False)
        url = f"http://127.0.0.1:{server.server_address[1]}/v1"
        code = main(["ask", "why", "does", "add", "fail?", "-C", str(repo), "--base-url", url, "--model", "local"],
                    ui=ui, env={"DEVPILOT_API_KEY": "test-key"}, interactive=False)
    finally:
        server.shutdown()

    assert code == 0
    assert "subtracts" in ui.out.getvalue()
    assert seen[0][0] == "/v1/chat/completions" and seen[0][1] == "Bearer test-key"
    tool_result = [m for m in seen[1][2]["messages"] if m["role"] == "tool"][0]["content"]
    assert "return a - b" in tool_result
