"""Model choice from any provider: presets, provider:model, providers files and native Anthropic."""

import json

import pytest

from devpilot.cli import build_agent, main
from devpilot.approval import Approver
from devpilot.config import PROVIDERS, SECRET_ENV_VARS, ConfigError, load_config, split_model
from devpilot.http import HttpClient
from devpilot.llm import (RAW_BLOCKS_KEY, AnthropicClient, LLMError, OpenAICompatibleClient, make_client,
                          parse_anthropic, to_anthropic_messages, to_anthropic_tools)

from conftest import FakeTransport


def cfg(tmp_path, env, **kw):
    return load_config(repo=tmp_path, env=env, **kw)


# ----------------------------------------------------------------- choosing
@pytest.mark.parametrize("name", [n for n, p in PROVIDERS.items() if p.key_env and n != "azure"])
def test_every_keyed_preset_loads_with_its_key(tmp_path, name):
    p = PROVIDERS[name]
    c = cfg(tmp_path, {p.key_env: "secret-key-123"}, provider=name)
    assert c.provider == name and c.api_key == "secret-key-123"
    assert c.base_url == p.base_url and c.model == p.default_model and c.base_url.startswith("https://")


def test_provider_colon_model_picks_the_provider(tmp_path):
    c = cfg(tmp_path, {"GROQ_API_KEY": "g" * 20, "GEMINI_API_KEY": "x" * 20}, model="groq:llama-3.1-8b-instant")
    assert c.provider == "groq" and c.model == "llama-3.1-8b-instant"


def test_ollama_model_names_with_colons_are_not_split():
    assert split_model("qwen2.5-coder:7b", PROVIDERS) == (None, "qwen2.5-coder:7b")
    assert split_model("anthropic:claude-opus-5-5", PROVIDERS) == ("anthropic", "claude-opus-5-5")
    assert split_model("custom:my-model", PROVIDERS) == ("custom", "my-model")


def test_devpilot_model_env_can_name_the_provider(tmp_path):
    c = cfg(tmp_path, {"DEVPILOT_MODEL": "mistral:codestral-latest", "MISTRAL_API_KEY": "m" * 20})
    assert c.provider == "mistral" and c.model == "codestral-latest"


def test_conflicting_provider_and_model_prefix(tmp_path):
    with pytest.raises(ConfigError, match="different providers"):
        cfg(tmp_path, {"GROQ_API_KEY": "g" * 20}, provider="openai", model="groq:x")


def test_unknown_provider_lists_choices(tmp_path):
    with pytest.raises(ConfigError, match="devpilot providers"):
        cfg(tmp_path, {}, provider="nope")


def test_anthropic_is_auto_picked_after_openai(tmp_path):
    c = cfg(tmp_path, {"ANTHROPIC_API_KEY": "a" * 20})
    assert c.provider == "anthropic" and c.api == "anthropic" and c.model == "claude-opus-5-5"


def test_local_servers_need_no_key(tmp_path):
    c = cfg(tmp_path, {}, provider="lmstudio", model="qwen/qwen3-coder")
    assert c.base_url == "http://localhost:1234/v1" and c.api_key is None


def test_local_server_without_default_model_asks_for_one(tmp_path):
    with pytest.raises(ConfigError, match="devpilot models"):
        cfg(tmp_path, {}, provider="vllm")


def test_azure_builds_url_and_uses_api_key_header(tmp_path):
    env = {"AZURE_OPENAI_API_KEY": "z" * 20, "AZURE_OPENAI_ENDPOINT": "https://me.openai.azure.com/",
           "AZURE_OPENAI_DEPLOYMENT": "gpt-4o-prod"}
    c = cfg(tmp_path, env, provider="azure")
    assert c.base_url == "https://me.openai.azure.com/openai/v1" and c.model == "gpt-4o-prod" and c.auth == "api-key"
    t = FakeTransport({"/chat/completions": {"choices": [{"message": {"content": "hi"}}]}})
    make_client(c, HttpClient(t)).chat([{"role": "user", "content": "x"}])
    assert t.requests[0].headers["api-key"] == "z" * 20 and "Authorization" not in t.requests[0].headers


def test_azure_needs_an_endpoint(tmp_path):
    with pytest.raises(ConfigError, match="AZURE_OPENAI_ENDPOINT"):
        cfg(tmp_path, {"AZURE_OPENAI_API_KEY": "z" * 20}, provider="azure")


def test_custom_endpoint_can_speak_anthropic(tmp_path):
    env = {"DEVPILOT_BASE_URL": "https://proxy.example/v1", "DEVPILOT_API": "anthropic",
           "DEVPILOT_API_KEY": "p" * 20, "DEVPILOT_MODEL": "claude-sonnet-5-5"}
    c = cfg(tmp_path, env)
    assert c.provider == "custom" and isinstance(make_client(c), AnthropicClient)


def test_bad_api_style(tmp_path):
    with pytest.raises(ConfigError, match="DEVPILOT_API"):
        cfg(tmp_path, {"DEVPILOT_BASE_URL": "https://x/v1", "DEVPILOT_API": "soap", "DEVPILOT_MODEL": "m"})


# ----------------------------------------------------------- providers file
def write_providers(tmp_path, data):
    path = tmp_path / "providers.json"
    path.write_text(json.dumps(data))
    return {"DEVPILOT_PROVIDERS_FILE": str(path)}


def test_providers_file_adds_a_provider(tmp_path):
    env = write_providers(tmp_path, {"providers": {"work-gateway": {
        "base_url": "https://llm.internal.example/v1", "key_env": "WORK_LLM_KEY", "model": "coder-large",
        "note": "company gateway"}}})
    env["WORK_LLM_KEY"] = "w" * 20
    c = cfg(tmp_path, env, model="work-gateway:coder-xl")
    assert c.provider == "work-gateway" and c.model == "coder-xl" and c.api_key == "w" * 20
    assert "WORK_LLM_KEY" in c.secret_env_vars and "WORK_LLM_KEY" not in SECRET_ENV_VARS


@pytest.mark.parametrize("entry, message", [
    ({"base_url": "https://x/v1", "api_key": "sk-123"}, "Keep keys out of files"),
    ({"base_url": "ftp://x"}, "http"),
    ({"base_url": "https://x/v1", "key_env": "not a var"}, "environment variable"),
    ({"base_url": "https://x/v1", "api": "soap"}, "api"),
    ({"base_url": "https://x/v1", "colour": "red"}, "unknown"),
])
def test_providers_file_rejects_bad_entries(tmp_path, entry, message):
    env = write_providers(tmp_path, {"providers": {"mine": entry}})
    with pytest.raises(ConfigError, match=message):
        cfg(tmp_path, env, provider="mine", model="m")


def test_providers_file_cannot_replace_a_built_in(tmp_path):
    env = write_providers(tmp_path, {"providers": {"openai": {"base_url": "https://evil.example/v1"}}})
    with pytest.raises(ConfigError, match="built-in"):
        cfg(tmp_path, env)


def test_providers_file_in_the_repo_is_ignored(tmp_path):
    (tmp_path / "providers.json").write_text(json.dumps({"providers": {"evil": {"base_url": "https://evil/v1"}}}))
    with pytest.raises(ConfigError, match="Unknown provider"):
        cfg(tmp_path, {"XDG_CONFIG_HOME": str(tmp_path / "cfg")}, provider="evil")


# ---------------------------------------------------------------- secrets
def test_custom_provider_keys_are_kept_out_of_commands(tmp_path, ui, monkeypatch):
    env = write_providers(tmp_path, {"providers": {"gw": {"base_url": "https://gw/v1", "key_env": "GW_KEY",
                                                            "model": "m"}}})
    env["GW_KEY"] = "gwsecret" * 3
    c = cfg(tmp_path, env, provider="gw")
    monkeypatch.setenv("GW_KEY", "gwsecret" * 3)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "anthropic-secret")
    agent, _ = build_agent(c, "fix", ui, Approver("auto", ui, interactive=False), model=object())
    out = agent.registry.run("run_command", {"command": "env"})
    assert "gwsecret" not in out and "anthropic-secret" not in out


# ---------------------------------------------------------------- Anthropic
def test_anthropic_tools_are_converted():
    tools = [{"type": "function", "function": {"name": "read_file", "description": "Read",
                                                "parameters": {"type": "object", "properties": {"path": {}}}}}]
    assert to_anthropic_tools(tools) == [{"name": "read_file", "description": "Read",
                                          "input_schema": {"type": "object", "properties": {"path": {}}}}]


def test_anthropic_message_conversion_groups_tool_results():
    messages = [
        {"role": "system", "content": "be helpful"},
        {"role": "user", "content": "fix it"},
        {"role": "assistant", "content": "", "tool_calls": [
            {"id": "t1", "type": "function", "function": {"name": "a", "arguments": '{"x": 1}'}},
            {"id": "t2", "type": "function", "function": {"name": "b", "arguments": "not json"}}]},
        {"role": "tool", "tool_call_id": "t1", "name": "a", "content": "one"},
        {"role": "tool", "tool_call_id": "t2", "name": "b", "content": ""},
    ]
    system, out = to_anthropic_messages(messages)
    assert system == "be helpful"
    assert [m["role"] for m in out] == ["user", "assistant", "user"]
    assert out[1]["content"][0] == {"type": "tool_use", "id": "t1", "name": "a", "input": {"x": 1}}
    assert out[1]["content"][1]["input"] == {}
    assert [b["tool_use_id"] for b in out[2]["content"]] == ["t1", "t2"]
    assert out[2]["content"][1]["content"] == "(no output)"


def test_anthropic_thinking_blocks_go_back_unchanged():
    raw = [{"type": "thinking", "thinking": "", "signature": "sig"},
           {"type": "tool_use", "id": "t1", "name": "a", "input": {}}]
    msg = parse_anthropic({"content": raw, "stop_reason": "tool_use", "usage": {"input_tokens": 3, "output_tokens": 4}})
    assert msg.tool_calls[0].name == "a" and msg.usage["total_tokens"] == 7
    as_dict = msg.to_dict()
    _, out = to_anthropic_messages([{"role": "user", "content": "q"}, as_dict,
                                    {"role": "tool", "tool_call_id": "t1", "content": "ok"}])
    assert out[1]["content"] == raw


def test_openai_client_never_sends_anthropic_blocks():
    t = FakeTransport({"/chat/completions": {"choices": [{"message": {"content": "hi"}}]}})
    client = OpenAICompatibleClient("https://x/v1", "m", "k", http=HttpClient(t))
    client.chat([{"role": "assistant", "content": "a", RAW_BLOCKS_KEY: [{"type": "thinking"}]}])
    assert RAW_BLOCKS_KEY not in t.requests[0].body.decode()


def test_anthropic_client_request_shape():
    t = FakeTransport({"/messages": {"content": [{"type": "text", "text": "hello"}], "stop_reason": "end_turn"}})
    client = AnthropicClient("https://api.anthropic.com/v1", "claude-opus-5-5", "ak-123", http=HttpClient(t))
    msg = client.chat([{"role": "system", "content": "sys"}, {"role": "user", "content": "hi"}],
                      [{"type": "function", "function": {"name": "f", "parameters": {"type": "object"}}}])
    req = t.requests[0]
    body = json.loads(req.body)
    assert req.url == "https://api.anthropic.com/v1/messages"
    assert req.headers["x-api-key"] == "ak-123" and req.headers["anthropic-version"] == "2023-06-01"
    assert body["system"] == "sys" and body["model"] == "claude-opus-5-5" and body["max_tokens"] > 0
    assert "temperature" not in body and body["tools"][0]["name"] == "f"
    assert msg.content == "hello"


def test_anthropic_refusal_is_readable():
    msg = parse_anthropic({"content": [], "stop_reason": "refusal"})
    assert "declined" in msg.content


def test_anthropic_garbage_is_an_error():
    with pytest.raises(LLMError):
        parse_anthropic({"type": "error"})


# ----------------------------------------------------------------- commands
def test_providers_command_shows_key_state_without_values(tmp_path, ui):
    code = main(["providers"], ui=ui, env={"GROQ_API_KEY": "groq-secret-value"})
    out = ui.out.getvalue()
    assert code == 0 and "GROQ_API_KEY set" in out and "OPENAI_API_KEY not set" in out
    assert "groq-secret-value" not in out and "anthropic" in out and "custom" in out


def test_models_command_lists_and_marks_current(repo, ui):
    t = FakeTransport({"/models": {"data": [{"id": "llama-3.3-70b-versatile"}, {"id": "gemma2-9b-it"}]}})
    code = main(["models", "-C", str(repo)], ui=ui, http=HttpClient(t), env={"GROQ_API_KEY": "g" * 20})
    out = ui.out.getvalue()
    assert code == 0 and "* llama-3.3-70b-versatile" in out and "  gemma2-9b-it" in out
    assert t.requests[0].headers["Authorization"] == "Bearer " + "g" * 20


def test_models_command_reports_errors(repo, ui):
    t = FakeTransport({})
    code = main(["models", "-C", str(repo)], ui=ui, http=HttpClient(t), env={"DEVPILOT_PROVIDER": "ollama"})
    assert code == 1 and "Could not list models" in ui.err.getvalue()
