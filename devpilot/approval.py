"""The confirmation gate in front of every risky tool.

Anything that changes files or runs code asks first. ``--yes`` approves
routine actions, but commands that match DANGEROUS_PATTERNS still ask a
person, and are refused when nobody is at the terminal.
"""

from __future__ import annotations

import re
import sys
from typing import Callable

from devpilot.ui import UI, printable

# `git`, then any global options such as `-C path`, `-c key=value` or `--no-pager`, then the subcommand.
# A separate option value never starts with `-`, so each option parses one way and matching stays fast.
_VALUE = r"(?:\"[^\"]*\"|'[^']*'|[^\s;&|-][^\s;&|]*)"
_GIT = rf"\bgit(?:\s+(?:-[Cc]\s+{_VALUE}|--(?:git-dir|work-tree|namespace)\s+{_VALUE}|-{{1,2}}[a-zA-Z][\w-]*(?:=[^\s;&|]*)?))*\s+"
_SAME_COMMAND = r"[^;&|]*"  # the rest of one command, up to ; & or |

DANGEROUS_PATTERNS = [
    rf"\brm\b{_SAME_COMMAND}\s(?:-[a-zA-Z]*[rf]|--(?:recursive|force)\b)",  # rm -rf, rm app -r, rm --force
    r"\bsudo\b",
    _GIT + r"push\b",
    _GIT + rf"reset\b{_SAME_COMMAND}\s--hard\b",
    _GIT + rf"clean\b{_SAME_COMMAND}\s(?:-[a-zA-Z]*f|--force\b)",
    _GIT + rf"checkout\b{_SAME_COMMAND}\s(?:--?(?:\s|$)|\.(?:[\s/]|$)|-f\b|--force\b)",
    _GIT + r"(?:restore|filter-branch|filter-repo|update-ref)\b",
    _GIT + r"stash\s+(?:drop|clear)\b",
    _GIT + rf"switch\b{_SAME_COMMAND}\s(?:-f\b|--force\b|--discard-changes\b)",
    _GIT + rf"(?:branch|tag)\b{_SAME_COMMAND}\s(?:-[a-zA-Z]*D|--delete\b)",
    r"\b(curl|wget)\b[^|]*\|\s*(?:(ba|z)?sh|python[\d.]*|node|perl|ruby)\b",
    r"\b(?:ba|z)?sh\b[^;&|]*(?:<\(|\$\(|`)\s*(?:curl|wget)\b",  # bash <(curl ...), sh -c "$(curl ...)"
    rf"\bfind\b{_SAME_COMMAND}\s-(?:delete\b|exec(?:dir)?\s+rm\b)",
    r"\bshred\b",
    r"\btruncate\s+(?:-s|--size)",
    r"\bmkfs\b",
    r"\bdd\s+if=",
    rf"\bchmod\b{_SAME_COMMAND}\s-R\b",
    rf"\bchown\b{_SAME_COMMAND}\s-R\b",
    r">\s*/dev/sd",
    rf"\b(vercel|netlify|supabase)\b{_SAME_COMMAND}?(?:\s--(?:prod|target[=\s]+production)\b|\b(?:deploy|promote|rollback|remove|env|env:\w+|secrets)\b|\bdb\s+(?:reset|push)\b)",
    r"(?:^|[;&|]\s*|\bnpx\s+)vercel\s*(?:$|[;&|])",  # vercel on its own deploys
    r"\b(?:npm|pnpm|yarn|bun)\s+(?:run\s+)?deploy\b",
    rf"\b(?:fly|flyctl|railway|firebase|wrangler|heroku)\b{_SAME_COMMAND}?\s(?:deploy|up|destroy|delete)\b",
    rf"\b(?:terraform|tofu|pulumi)\b{_SAME_COMMAND}?\s(?:apply|destroy|up)\b",
    rf"\b(?:kubectl|helm)\b{_SAME_COMMAND}?\s(?:apply|delete|install|upgrade|uninstall|rollback)\b",
    rf"\baws\b{_SAME_COMMAND}?\s(?:rm|rb|delete-[\w-]+|terminate-[\w-]+)\b",
    r"\bdocker\s+(?:push|system\s+prune|volume\s+(?:rm|prune))\b",
    r"\bgh\s+(?:auth\s+token|workflow\s+run)\b",
    rf"\bgh\b{_SAME_COMMAND}?\s(?:create|merge|comment|review|close|reopen|edit|delete|upload|api|set|remove|archive|unarchive|rename|sync|cancel|rerun|enable|disable|lock|ready)\b",  # posts to GitHub
    rf"\b(npm|pnpm|yarn|cargo|poetry|uv)\b{_SAME_COMMAND}\spublish\b",
    r"\btwine\s+upload\b",
    r"\bdrop\s+(table|database|schema)\b|\bdelete\s+from\b|\btruncate\s+table\b",
    r"\.git/(?:hooks|config)\b",  # a program that git runs later, without asking
    # Reads or changes a secret file: cat .env, source config/.env.local, but not process.env or .env.example
    r"(?<![\w.$-])\.env(?!\.(?:example|sample|template)\b)(?:rc\b|\.[\w-]+)?(?![\w-])",
    r"(?<![\w.$-])(?!(?:process|example|sample|template)\.)[\w-]+\.env(?![\w.(\[-])",  # prod.env, but not process.env
    r"\bid_(?:rsa|dsa|ecdsa|ed25519)|\.pem\b|(?<![\w-])\.(?:netrc|npmrc|pypirc|git-credentials|pgpass|htpasswd)\b",
    r"\w\.(?:key|p12|pfx|p8|ppk|jks|keystore|tfvars|tfstate)\b(?!\()",
    r"\bcredentials\.json\b|\bservice[-_]?account[\w-]*\.json\b|\bclient_secret[\w.-]*\.json\b|\bsecrets\.(?:json|toml|ya?ml)\b",
    r"\.aws/credentials\b|\.ssh/|\.kube/config\b|\.docker/config\.json\b",
]


def is_dangerous(command: str) -> bool:
    return any(re.search(p, command, re.IGNORECASE) for p in DANGEROUS_PATTERNS)


class Approver:
    """Decides whether a risky action may run.

    mode:
      "ask"  - prompt at the terminal (y / n / a = always for this tool)
      "auto" - approve routine actions; dangerous ones still prompt
      "deny" - refuse every risky action (read-only runs)
    """

    def __init__(self, mode: str = "ask", ui: UI | None = None,
                 input_fn: Callable[[str], str] | None = None, interactive: bool | None = None):
        if mode not in {"ask", "auto", "deny"}:
            raise ValueError(f"unknown approval mode: {mode}")
        self.mode = mode
        self.ui = ui or UI()
        self.input_fn = input_fn or input
        self.interactive = sys.stdin.isatty() if interactive is None else interactive
        self.always: set[str] = set()

    def confirm(self, tool: str, action: str, preview: str = "", dangerous: bool = False) -> tuple[bool, str]:
        """Return (approved, reason)."""
        if self.mode == "deny":
            return False, "This run is read-only, so the action was not performed."
        if not dangerous and (self.mode == "auto" or tool in self.always):
            return True, ""
        if not self.interactive:
            why = "it looks destructive or reads secrets" if dangerous else "nobody is at the terminal to approve it"
            return False, f"The action was refused because {why}. Rerun interactively to approve it."

        err = self.ui.err
        action, preview = printable(action), printable(preview)  # what is shown must be what runs
        print("", file=err)
        label = self.ui.red("DANGEROUS ") if dangerous else ""
        print(self.ui.bold(f"{label}devpilot wants to {action}"), file=err)
        if preview:
            print(self.ui.diff(preview), file=err)
        choices = "[y]es / [n]o" if dangerous else "[y]es / [n]o / [a]lways for this tool"
        while True:
            try:
                answer = self.input_fn(f"Allow? {choices}: ").strip().lower()
            except EOFError:
                answer = "n"
            if answer in {"y", "yes"}:
                return True, ""
            if answer in {"a", "always"} and not dangerous:
                self.always.add(tool)
                return True, ""
            if answer in {"n", "no", ""}:
                note = ""
                try:
                    note = self.input_fn("Anything to tell the agent instead? (enter to skip): ").strip()
                except EOFError:
                    pass
                msg = "The user declined this action."
                return False, f"{msg} They said: {note}" if note else msg
