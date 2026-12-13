import json

import pytest

from devpilot.config import ConfigError, load_config
from devpilot.http import HttpClient, HttpError, Response
from devpilot.llm import LLMError, OpenAICompatibleClient, parse_completion
from devpilot.tools import redact

from conftest import FakeTransport


def completion(message, usage=None):
    return {"choices": [{"message": message}], "usage": usage or {"total_tokens": 42}}


def test_client_sends_tools_and_parses_tool_calls():
    t = FakeTransport({"/chat/completions": completion({
        "role": "assistant", "content": None,
        "tool_calls": [{"id": "c1", "type": "function",
                        "function": {"name": "read_file", "arguments": '{"path": "a.py"}'}}]})})
    client = OpenAICompatibleClient("https://api.example.com/v1/", "m1", "key-123", http=HttpClient(t))
    tools = [{"type": "function", "function": {"name": "read_file", "parameters": {}}}]
    msg = client.chat([{"role": "user", "content": "hi"}], tools)
    sent = json.loads(t.requests[0].body)
    assert t.requests[0].url == "https://api.example.com/v1/chat/completions"
    assert t.requests[0].headers["Authorization"] == "Bearer key-123"
    assert sent["model"] == "m1" and sent["tools"] == tools and sent["tool_choice"] == "auto"
    assert msg.tool_calls[0].parsed_arguments() == {"path": "a.py"}
    assert msg.usage == {"total_tokens": 42}
    assert msg.to_dict()["tool_calls"][0]["function"]["name"] == "read_file"


def test_no_auth_header_without_key():
    t = FakeTransport({"/chat/completions": completion({"content": "ok"})})
    OpenAICompatibleClient("http://localhost:11434/v1", "llama", None, http=HttpClient(t)).chat([])
    assert "Authorization" not in t.requests[0].headers


def test_retries_on_rate_limit_then_succeeds():
    responses = [Response(429, {"retry-after": "1"}, "slow down"), Response(200, {}, json.dumps(completion({"content": "ok"})))]
    t = FakeTransport({"/chat/completions": lambda req: responses.pop(0)})
    sleeps = []
    client = OpenAICompatibleClient("https://x/v1", "m", "k", http=HttpClient(t), sleep=sleeps.append)
    assert client.chat([]).content == "ok"
    assert sleeps == [1.0]


def test_provider_error_is_readable():
    t = FakeTransport({"/chat/completions": Response(400, {}, '{"error": {"message": "model not found"}}')})
    with pytest.raises(LLMError, match="model not found"):
        OpenAICompatibleClient("https://x/v1", "m", "k", http=HttpClient(t), sleep=lambda s: None).chat([])


def test_network_failure_after_retries():
    def boom(req):
        raise HttpError(0, "could not reach x")
    client = OpenAICompatibleClient("https://x/v1", "m", "k", http=HttpClient(boom), sleep=lambda s: None,
                                    max_retries=1)
    with pytest.raises(LLMError, match="could not reach"):
        client.chat([])


def test_parse_handles_object_arguments_and_content_parts():
    msg = parse_completion(completion({"content": [{"type": "text", "text": "a"}, {"type": "text", "text": "b"}],
                                       "tool_calls": [{"function": {"name": "git", "arguments": {"args": "status"}}}]}))
    assert msg.content == "ab"
    assert msg.tool_calls[0].id == "call_0"
    assert msg.tool_calls[0].parsed_arguments() == {"args": "status"}


def test_parse_rejects_garbage():
    with pytest.raises(LLMError):
        parse_completion({"oops": True})


# ---------------------------------------------------------------- config
def test_auto_picks_first_provider_with_key(tmp_path):
    cfg = load_config(repo=tmp_path, env={"OPENROUTER_API_KEY": "or-key", "GITHUB_TOKEN": "gh"})
    assert cfg.provider == "openrouter" and cfg.api_key == "or-key"
    assert cfg.base_url == "https://openrouter.ai/api/v1"
    assert cfg.integrations.github


def test_falls_back_to_ollama(tmp_path):
    cfg = load_config(repo=tmp_path, env={})
    assert cfg.provider == "ollama" and cfg.api_key is None and "11434" in cfg.base_url


def test_custom_base_url_and_overrides(tmp_path):
    cfg = load_config(repo=tmp_path, model="my-model", env={"DEVPILOT_BASE_URL": "http://box:8000/v1/",
                                                            "DEVPILOT_API_KEY": "k"})
    assert cfg.provider == "custom" and cfg.base_url == "http://box:8000/v1" and cfg.model == "my-model"


def test_missing_key_is_a_clear_error(tmp_path):
    with pytest.raises(ConfigError, match="GEMINI_API_KEY"):
        load_config(repo=tmp_path, provider="gemini", env={})
    with pytest.raises(ConfigError, match="Unknown provider"):
        load_config(repo=tmp_path, provider="nope", env={})


def test_secrets_list(tmp_path):
    cfg = load_config(repo=tmp_path, env={"GEMINI_API_KEY": "gemini-secret-key", "VERCEL_TOKEN": "vercel-secret"})
    assert set(cfg.secrets()) == {"gemini-secret-key", "vercel-secret"}


def test_redact_patterns():
    text = "Authorization: Bearer abcdefghijklmnopqrstu\nghp_abcdefghijklmnopqrstuvwxyz0123\npassword=hunter2hunter2"
    out = redact(text)
    assert "abcdefghijklmnopqrstu" not in out and "ghp_" not in out and "hunter2" not in out
