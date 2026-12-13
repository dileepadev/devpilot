from devpilot.agent import Agent
from devpilot.approval import Approver
from devpilot.tools import Registry
from devpilot.tools.repo import RepoTools

from conftest import FakeModel, call, say


def make_agent(repo, ui, script, mode="auto", max_steps=10, secrets=None):
    registry = Registry()
    RepoTools(repo, Approver(mode, ui, interactive=False)).register(registry)
    model = FakeModel(script)
    return Agent(model, registry, "system", ui=ui, max_steps=max_steps, secrets=secrets), model


def test_answer_without_tools(repo, ui):
    agent, model = make_agent(repo, ui, [say("It adds numbers.")])
    result = agent.run("what does add do?")
    assert result.answer == "It adds numbers."
    assert result.steps == 1
    assert model.calls[0]["messages"][-1]["content"] == "what does add do?"


def test_tool_loop_feeds_results_back(repo, ui):
    agent, model = make_agent(repo, ui, [
        call("search_code", pattern="def add"),
        call("read_file", path="app/mathx.py"),
        say("add() subtracts instead of adding, at app/mathx.py:2."),
    ])
    result = agent.run("why does add fail?")
    assert result.tool_calls == ["search_code", "read_file"]
    tool_msgs = [m for m in model.calls[2]["messages"] if m["role"] == "tool"]
    assert "app/mathx.py:1:def add(a, b):" in tool_msgs[0]["content"]
    assert "return a - b" in tool_msgs[1]["content"]
    assert "app/mathx.py:2" in result.answer


def test_full_fix_flow_edits_file(repo, ui):
    agent, _ = make_agent(repo, ui, [
        call("edit_file", path="app/mathx.py", old_text="return a - b", new_text="return a + b"),
        say("Fixed."),
    ])
    agent.run("fix add")
    assert "return a + b" in (repo / "app" / "mathx.py").read_text()


def test_unknown_tool_and_bad_json_are_reported_to_model(repo, ui):
    from devpilot.llm import AssistantMessage, ToolCall
    bad = AssistantMessage(content=None, tool_calls=[
        ToolCall("1", "does_not_exist", "{}"), ToolCall("2", "read_file", "{not json")])
    agent, model = make_agent(repo, ui, [bad, say("done")])
    agent.run("go")
    tool_msgs = [m["content"] for m in model.calls[1]["messages"] if m["role"] == "tool"]
    assert "no tool named 'does_not_exist'" in tool_msgs[0]
    assert "not valid JSON" in tool_msgs[1]


def test_step_limit_forces_final_answer(repo, ui):
    script = [call("list_files") for _ in range(3)] + [say("Partial answer.")]
    agent, model = make_agent(repo, ui, script, max_steps=3)
    result = agent.run("loop forever")
    assert result.hit_step_limit
    assert result.answer == "Partial answer."
    assert model.calls[-1]["tools"] is None  # final call has tools turned off


def test_secrets_are_redacted_before_reaching_model(repo, ui):
    (repo / "config.txt").write_text("token = abcdefghijklmnopqrstuvwxyz123456\nkey: sk-live1234567890abcdefghij\n")
    agent, model = make_agent(repo, ui, [call("read_file", path="config.txt"), say("ok")],
                              secrets=["abcdefghijklmnopqrstuvwxyz123456"])
    agent.run("read config")
    tool_msg = [m for m in model.calls[1]["messages"] if m["role"] == "tool"][0]["content"]
    assert "abcdefghijklmnopqrstuvwxyz123456" not in tool_msg
    assert "sk-live1234567890abcdefghij" not in tool_msg
    assert "[REDACTED]" in tool_msg


def test_reset_keeps_system_prompt(repo, ui):
    agent, _ = make_agent(repo, ui, [say("a")])
    agent.run("hi")
    agent.reset()
    assert agent.messages == [{"role": "system", "content": "system"}]
