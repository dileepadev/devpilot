import subprocess

from devpilot.cli import main

from conftest import FakeModel, call, say


def run(repo, ui, argv, script, env=None, answers=None, interactive=False):
    model = FakeModel(script)
    answers = list(answers or [])
    code = main([*argv, "-C", str(repo)], model=model, ui=ui, env=env or {"DEVPILOT_PROVIDER": "ollama"},
                input_fn=lambda _: answers.pop(0) if answers else "/exit", interactive=interactive)
    return code, model


def test_ask_is_read_only(repo, ui):
    code, model = run(repo, ui, ["ask", "what", "is", "add?"], [say("A buggy adder.")])
    assert code == 0
    assert ui.out.getvalue().strip() == "A buggy adder."
    names = model.tool_names()
    assert "read_file" in names and "edit_file" not in names and "run_command" not in names
    assert "read-only run" in model.calls[0]["messages"][0]["content"]


def test_fix_without_problem_runs_test_workflow_and_edits(repo, ui):
    code, model = run(repo, ui, ["fix", "--yes"], [
        call("edit_file", path="app/mathx.py", old_text="a - b", new_text="a + b"),
        say("Fixed add()."),
    ])
    assert code == 0
    assert "Run the test suite" in model.calls[0]["messages"][-1]["content"]
    assert "a + b" in (repo / "app/mathx.py").read_text()


def test_fix_non_interactive_without_yes_refuses_edits(repo, ui):
    run(repo, ui, ["fix", "add is wrong"], [
        call("edit_file", path="app/mathx.py", old_text="a - b", new_text="a + b"), say("Could not edit."),
    ])
    assert "a - b" in (repo / "app/mathx.py").read_text()


def test_review_sends_diff(repo, ui):
    (repo / "app/mathx.py").write_text("def add(a, b):\n    return a + b\n")
    code, model = run(repo, ui, ["review"], [say("Looks good. Verdict: ready to merge.")])
    prompt = model.calls[0]["messages"][-1]["content"]
    assert code == 0 and "-    return a - b" in prompt and "+    return a + b" in prompt
    assert "uncommitted changes" in prompt


def test_review_with_no_changes(repo, ui):
    code, model = run(repo, ui, ["review"], [])
    assert code == 0 and "no changes" in ui.out.getvalue() and not model.calls


def test_commit_apply_creates_commit(repo, ui):
    (repo / "app/mathx.py").write_text("def add(a, b):\n    return a + b\n")
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    code, _ = run(repo, ui, ["commit", "--apply", "--yes"], [say("fix: make add() add\n\nIt subtracted.")])
    assert code == 0
    log = subprocess.run(["git", "log", "-1", "--format=%s"], cwd=repo, capture_output=True, text=True).stdout
    assert log.strip() == "fix: make add() add"


def test_commit_with_nothing_staged(repo, ui):
    code, _ = run(repo, ui, ["commit"], [])
    assert code == 1 and "Nothing is staged" in ui.out.getvalue()


def test_deploy_without_integrations_explains_setup(repo, ui):
    code, model = run(repo, ui, ["deploy"], [])
    assert code == 2 and "VERCEL_TOKEN" in ui.err.getvalue() and not model.calls


def test_deploy_offers_deploy_tools_when_configured(repo, ui):
    env = {"DEVPILOT_PROVIDER": "ollama", "VERCEL_TOKEN": "vtok_1234567890"}
    code, model = run(repo, ui, ["deploy"], [say("All healthy.")], env=env)
    assert code == 0 and "vercel_build_logs" in model.tool_names()
    assert "Vercel" in model.calls[0]["messages"][0]["content"]


def test_chat_session(repo, ui):
    code, model = run(repo, ui, ["chat"], [say("Hi!"), say("Still here.")],
                      answers=["hello", "/tools", "again", "/exit"])
    assert code == 0
    out = ui.out.getvalue()
    assert "Hi!" in out and "Still here." in out and "edit_file" in out
    assert len(model.calls[1]["messages"]) == 4  # system, user, assistant, user: history kept


def test_doctor_reports_setup(repo, ui):
    code, _ = run(repo, ui, ["doctor"], [], env={"GEMINI_API_KEY": "k" * 20})
    out = ui.out.getvalue()
    assert code == 0 and "provider:    gemini" in out and "python -m pytest -q" in out
    assert "k" * 20 not in out


def test_config_error_exit_code(repo, ui):
    code, _ = run(repo, ui, ["ask", "x"], [], env={"DEVPILOT_PROVIDER": "gemini"})
    assert code == 2 and "GEMINI_API_KEY" in ui.err.getvalue()


def test_project_notes_are_loaded(repo, ui):
    (repo / "AGENTS.md").write_text("Always use tabs.")
    _, model = run(repo, ui, ["ask", "style?"], [say("Tabs.")])
    assert "Always use tabs." in model.calls[0]["messages"][0]["content"]
