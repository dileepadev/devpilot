"""Every devpilot command shown in the README parses as written."""

import re
import shlex
from pathlib import Path

import pytest

from devpilot.cli import build_parser

README = Path(__file__).resolve().parent.parent / "README.md"


def readme_commands(inline: bool = False) -> list[str]:
    """Commands in the README's bash blocks, plus the ones named inline in backticks if asked."""
    text = README.read_text(encoding="utf-8")
    cmds = []
    for block in re.findall(r"```bash\n(.*?)```", text, re.S):
        for line in block.splitlines():
            line = line.split(" #")[0].strip()
            for part in line.split("&&"):
                part = part.strip()
                if part.startswith("devpilot "):
                    cmds.append(part)
    if inline:
        cmds += re.findall(r"`(devpilot [^`]+)`", text)
    return cmds


def test_readme_shows_every_command():
    shown = {shlex.split(c)[1] for c in readme_commands(inline=True) if not shlex.split(c)[1].startswith("-")}
    commands = set(build_parser()._subparsers._group_actions[0].choices)
    assert commands <= shown, f"commands missing from the README: {sorted(commands - shown)}"


@pytest.mark.parametrize("command", readme_commands())
def test_readme_command_parses(command):
    argv = shlex.split(command.replace('"..."', '"a question"'))[1:]
    if argv in (["--help"], ["--version"]):
        with pytest.raises(SystemExit) as e:
            build_parser().parse_args(argv)
        assert e.value.code == 0
        return
    args = build_parser().parse_args(argv)
    assert args.command
