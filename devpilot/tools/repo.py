"""Repository tools: browse, search, read, edit, and run commands and tests.

Every path is resolved inside the repository root, secret files are never
read, and anything that changes the disk or runs code goes through the
Approver with a preview first.
"""

from __future__ import annotations

import difflib
import fnmatch
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
from pathlib import Path

from devpilot.approval import Approver, is_dangerous
from devpilot.config import SECRET_ENV_VARS
from devpilot.tools import Registry, Tool, ToolError, redact

IGNORED_DIRS = {
    ".git", "node_modules", ".venv", "venv", "env", "__pycache__", ".mypy_cache", ".pytest_cache",
    ".ruff_cache", "dist", "build", ".next", ".nuxt", ".svelte-kit", ".vercel", ".turbo", "target",
    "coverage", ".idea", ".vscode", ".gradle", ".dart_tool", "Pods", ".tox",
}

SECRET_FILE_PATTERNS = [
    ".env*", "*.pem", "*.key", "*.p12", "*.pfx", "id_rsa*", "id_ed25519*", "*.keystore",
    "credentials.json", "service-account*.json", ".npmrc", ".pypirc", ".netrc",
    ".git-credentials", "*.env", "id_dsa*", "id_ecdsa*", "*.jks", "*.ppk", "*.p8", "*.tfvars", "*.tfstate",
    "*.tfstate.backup", "secrets.json", "secrets.toml", "secrets.yml", "secrets.yaml", "service_account*.json",
    "serviceaccount*.json", "client_secret*.json", "*-adminsdk-*.json", ".htpasswd", ".pgpass", ".dockercfg",
]
SECRET_FILE_ALLOW = {".env.example", ".env.sample", ".env.template", "example.env", "sample.env", "template.env"}

GIT_READ_ONLY = {"status", "diff", "log", "show", "blame", "branch", "ls-files", "rev-parse", "shortlog",
                 "describe", "remote", "tag", "grep"}
# Options that make a read-only git command write a file (--output), run a program
# (--open-files-in-pager, --ext-diff), or read files outside the repository or that git ignores, such as .env.
# The last four would hide which file a line comes from, and so a secret file from _check_git_output.
# --no-list would undo the --list that keeps branch and tag from creating one.
# Git accepts any unique prefix of a long option, so prefixes are refused too.
GIT_UNSAFE_OPTIONS = ("--output", "--open-files-in-pager", "--ext-diff", "--no-index", "--untracked",
                      "--no-exclude-standard", "--contents", "--ignore-revs-file",
                      "--check", "--no-list", "--line-prefix", "--no-name-only", "--no-files-with-matches")
# Short forms: grep -O runs a program, grep -f and blame -S read a file.
GIT_UNSAFE_SHORT = {"grep": "Of", "blame": "S"}
GIT_SHORT_WITH_VALUE = "eABCmL"  # the rest of the argument is the option's value
# The line above each file's changes, also behind the lines that --graph draws. It names the file.
_DIFF_HEADER = re.compile(r"(?:^|\0)[ |\\/*_]*diff --(?:git|cc|combined) ([^\n\0]+)", re.MULTILINE)
_COLOUR = re.compile(r"\x1b\[[0-9;]*[mK]")

MAX_READ_LINES = 400
MAX_FILE_BYTES = 2_000_000


def is_secret_file(path: Path) -> bool:
    name = path.name.lower()  # macOS and Windows open .ENV as .env
    if name in SECRET_FILE_ALLOW:
        return False
    return any(fnmatch.fnmatchcase(name, pat) for pat in SECRET_FILE_PATTERNS)


def python_command() -> str:
    """The command that runs Python for a project's tests.

    `python` when it is on the PATH (an active virtualenv, Windows), otherwise
    `python3`: macOS, Debian and Ubuntu ship only `python3`.
    """
    return "python" if shutil.which("python") or not shutil.which("python3") else "python3"


def _stop(proc: subprocess.Popen) -> None:
    """Kill a command and everything it started, such as a dev server behind npm."""
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (AttributeError, OSError):  # Windows has no process groups; or it has just ended
        proc.kill()


def _read_text(p: Path) -> tuple[str, str]:
    """A file's text for editing, and its line ending, so that writing it back keeps the line ending.

    A file that uses \\r\\n throughout is read with \\n, which is what the model sees and sends. A file that
    mixes them is left as it is.
    """
    try:
        text = p.read_bytes().decode("utf-8")
    except UnicodeDecodeError:
        raise ToolError(f"{p.name} is not UTF-8 text, so devpilot does not change it.") from None
    crlf = text.count("\r\n")
    if crlf and crlf == text.count("\n"):
        return text.replace("\r\n", "\n"), "\r\n"
    return text, "\n"


def _write_text(p: Path, text: str, newline: str) -> None:
    if newline == "\r\n":
        text = text.replace("\r\n", "\n").replace("\n", "\r\n")
    p.write_bytes(text.encode("utf-8"))


def _match_indentation(text: str, old: str, new: str) -> tuple[str, str] | None:
    """old and new with the file's indentation, when only that is wrong and by the same amount on every line.

    Models often add or drop leading spaces when they copy code. Returns None unless exactly one place fits.
    """
    lines, wanted, changed = text.split("\n"), old.strip("\n").split("\n"), new.strip("\n").split("\n")
    indent = lambda line: line[:len(line) - len(line.lstrip())]  # noqa: E731
    found = []
    for i in range(len(lines) - len(wanted) + 1):
        window = lines[i:i + len(wanted)]
        if any(a.strip() != b.strip() for a, b in zip(window, wanted)):
            continue
        pairs = {(indent(a), indent(b)) for a, b in zip(window, wanted) if a.strip()}
        extra = {b[:len(b) - len(a)] if b.endswith(a) else None for a, b in pairs}
        lost = {a[:len(a) - len(b)] if a.endswith(b) else None for a, b in pairs}
        if len(extra) == 1 and None not in extra:
            cut = extra.pop()
            if all(line.startswith(cut) for line in changed if line.strip()):
                found.append((window, [line[len(cut):] if line.strip() else line for line in changed]))
        elif len(lost) == 1 and None not in lost:
            add = lost.pop()
            found.append((window, [add + line if line.strip() else line for line in changed]))
    return ("\n".join(found[0][0]), "\n".join(found[0][1])) if len(found) == 1 else None


class RepoTools:
    def __init__(self, root: Path, approver: Approver, test_command: str | None = None,
                 command_timeout: int = 180, secret_env: list[str] | None = None):
        self.root = Path(root).resolve()
        self.secret_env = set(SECRET_ENV_VARS) | set(secret_env or [])
        self.approver = approver
        self.test_command = test_command
        self.command_timeout = command_timeout

    # ---- helpers -------------------------------------------------------
    def resolve(self, path: str) -> Path:
        p = (self.root / (path or ".")).resolve()
        if p != self.root and self.root not in p.parents:
            raise ToolError(f"'{path}' is outside the repository; only files under {self.root} are allowed.")
        # Git runs programs named in .git/config and .git/hooks, and the config can hold a token.
        if ".git" in (part.lower() for part in p.relative_to(self.root).parts):
            raise ToolError(f"'{path}' is part of git's own files, which devpilot does not read or change. Use the git tool.")
        return p

    def rel(self, p: Path) -> str:
        return str(p.relative_to(self.root)) if p != self.root else "."

    def _safe_env(self) -> dict[str, str]:
        env = {k: v for k, v in os.environ.items() if k not in self.secret_env}
        env.setdefault("CI", "1")  # keeps test runners and package managers non-interactive
        return env

    def _run(self, args: list[str] | str, shell: bool = False, timeout: int | None = None) -> str:
        limit = timeout or self.command_timeout
        try:
            # Its own session, so a timeout or Ctrl+C can stop everything it started, not only the shell.
            proc = subprocess.Popen(
                args, cwd=self.root, shell=shell, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace", env=self._safe_env(),
                start_new_session=True,
            )
        except FileNotFoundError as e:
            raise ToolError(f"command not found: {e.filename}") from e
        status = "exit code {}"
        try:
            out, err = proc.communicate(timeout=limit)
        except subprocess.TimeoutExpired:
            _stop(proc)
            status = f"Timed out after {limit}s, so the command was stopped."
            try:
                out, err = proc.communicate(timeout=5)  # what it printed before that
            except subprocess.TimeoutExpired:  # something it started is still holding the output open
                out, err = "", ""
        except BaseException:
            _stop(proc)
            raise
        output = out + (("\n[stderr]\n" + err) if err.strip() else "")
        return f"{status.format(proc.returncode)}\n{output.strip()}"

    def _is_git_repo(self) -> bool:
        return (self.root / ".git").exists()

    # ---- read-only tools -----------------------------------------------
    def list_files(self, path: str = ".", max_depth: int = 4, pattern: str | None = None) -> str:
        base = self.resolve(path)
        if not base.exists():
            raise ToolError(f"{path} does not exist")
        files: list[str] = []
        if self._is_git_repo() and shutil.which("git"):
            proc = subprocess.run(
                ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard", "--", self.rel(base)],
                cwd=self.root, capture_output=True,
            )
            if proc.returncode == 0:  # -z: git would quote names such as café.py otherwise
                files = [os.fsdecode(f) for f in proc.stdout.split(b"\0") if f]
        if not files:
            for dirpath, dirnames, filenames in os.walk(base):
                dirnames[:] = sorted(d for d in dirnames if d not in IGNORED_DIRS)
                depth = len(Path(dirpath).relative_to(base).parts)
                if depth >= max_depth:
                    dirnames[:] = []
                for f in sorted(filenames):
                    files.append(self.rel(Path(dirpath) / f))
        if pattern:
            files = [f for f in files if fnmatch.fnmatch(f, pattern) or fnmatch.fnmatch(Path(f).name, pattern)]
        files = [f for f in files if len(Path(f).parts) <= max_depth + len(Path(self.rel(base)).parts)]
        total = len(files)
        shown = files[:400]
        suffix = f"\n… and {total - 400} more" if total > 400 else ""
        return f"{total} files\n" + "\n".join(shown) + suffix if shown else "No files found."

    def read_file(self, path: str, start_line: int = 1, end_line: int | None = None) -> str:
        p = self.resolve(path)
        if is_secret_file(Path(path)) or is_secret_file(p):
            raise ToolError(f"{path} looks like a secrets file, so devpilot does not read it.")
        if not p.is_file():
            raise ToolError(f"{path} is not a file")
        if p.stat().st_size > MAX_FILE_BYTES:
            raise ToolError(f"{path} is too large to read ({p.stat().st_size} bytes)")
        raw = p.read_bytes()
        if b"\0" in raw[:4096]:
            return f"{path} is a binary file ({len(raw)} bytes)."
        lines = raw.decode("utf-8", errors="replace").splitlines()
        start = max(1, int(start_line))
        end = min(len(lines), int(end_line) if end_line else start + MAX_READ_LINES - 1)
        end = min(end, start + MAX_READ_LINES - 1)
        body = "\n".join(f"{i}|{lines[i - 1]}" for i in range(start, end + 1))
        more = f"\n… file has {len(lines)} lines; read more with start_line={end + 1}" if end < len(lines) else ""
        return f"{self.rel(p)} (lines {start}-{end} of {len(lines)})\n{body}{more}"

    def search_code(self, pattern: str, path: str = ".", glob: str | None = None, max_results: int = 60,
                    ignore_case: bool = False) -> str:
        base = self.resolve(path)
        if is_secret_file(Path(path)) or is_secret_file(base):
            raise ToolError(f"{path} looks like a secrets file, so devpilot does not search it.")
        max_results = max(1, min(int(max_results), 300))
        if shutil.which("rg"):
            args = ["rg", "--no-config", "--line-number", "--no-heading", "--color=never", "--max-columns=300",
                    "--max-count=20"]
            if ignore_case:
                args.append("-i")
            if glob:
                args += ["--glob", glob]
            for pat in SECRET_FILE_PATTERNS:  # after the caller's glob: ripgrep follows the last one that matches
                args += ["--iglob", f"!{pat}"]
            args += ["-e", pattern, "--", self.rel(base)]
            proc = subprocess.run(args, cwd=self.root, capture_output=True, text=True, encoding="utf-8",
                                  errors="replace")
            if proc.returncode == 2 and not proc.stdout:  # with results, 2 only means a file could not be read
                raise ToolError(proc.stderr.strip() or "search failed")
            hits = proc.stdout.splitlines()
        else:
            try:
                rx = re.compile(pattern, re.IGNORECASE if ignore_case else 0)
            except re.error as e:
                raise ToolError(f"invalid regex: {e}") from e
            hits = []
            walk = [(str(base.parent), [], [base.name])] if base.is_file() else os.walk(base)
            for dirpath, dirnames, filenames in walk:
                dirnames[:] = sorted(d for d in dirnames if d not in IGNORED_DIRS)
                for f in sorted(filenames):
                    fp = Path(dirpath) / f
                    # Like ripgrep, don't follow links: they can lead to a secret file or out of the repository.
                    if fp.is_symlink() or is_secret_file(fp) or (glob and not fnmatch.fnmatch(f, glob)):
                        continue
                    try:
                        text = fp.read_text(encoding="utf-8")
                    except (UnicodeDecodeError, OSError):
                        continue
                    for n, line in enumerate(text.splitlines(), 1):
                        if rx.search(line):
                            hits.append(f"{self.rel(fp)}:{n}:{redact(line)[:300]}")
                if len(hits) > max_results * 3:
                    break
        if not hits:
            hint = f" in files matching {glob!r}. Try without glob, or with one such as '*.py'." if glob else "."
            return f"No matches for {pattern!r}{hint}"
        extra = f"\n… {len(hits) - max_results} more matches; narrow the search" if len(hits) > max_results else ""
        return "\n".join(hits[:max_results]) + extra

    def git(self, args: str) -> str:
        parts = shlex.split(args)
        if not parts:
            raise ToolError("give git arguments, for example 'status' or 'log -n 5 --oneline'")
        if parts[0] not in GIT_READ_ONLY:
            raise ToolError(f"git {parts[0]} is not allowed here. Read-only subcommands: {', '.join(sorted(GIT_READ_ONLY))}. "
                            "Use run_command for anything else (it asks the user first).")
        # After any options: 'remote -v add' adds a remote too
        if parts[0] == "remote" and next((a for a in parts[1:] if not a.startswith("-")), "show") not in {"show", "get-url"}:
            raise ToolError("only 'git remote -v', 'show' and 'get-url' are allowed")
        if parts[0] in {"branch", "tag"} and any(a.startswith("-d") or a.startswith("-D") or a in {"-m", "-M", "--delete"} for a in parts[1:]):
            raise ToolError(f"changing {parts[0]}es is not allowed here")
        self._check_git_args(parts[0], parts[1:])
        self._check_git_objects(parts[0], parts[1:])
        if parts[0] in {"branch", "tag"} and parts[1:] != ["--show-current"]:
            parts.insert(1, "--list")  # names are patterns to list, never a new branch or tag
        if parts[0] in {"diff", "log", "show"}:
            parts.insert(1, "--no-ext-diff")  # a diff program from the user's git config prints no headers to check
        # core.quotepath: names such as café.key as they are, not as escapes
        out = self._run(["git", "--no-pager", "-c", "core.quotepath=false", *parts], timeout=60)
        self._check_git_output(out)
        return out

    def _check_git_args(self, sub: str, args: list[str]) -> None:
        """Refuse git options that write, run a program or read outside the repository, and such paths."""
        paths_only = False
        for arg in args:
            if paths_only or arg == "--" or not arg.startswith("-"):
                paths_only = paths_only or arg == "--"
                if arg != "--":
                    self._check_git_path(arg)
                    if sub == "blame" and is_secret_file(Path(arg)):  # also one that only an old commit has
                        raise ToolError(f"{arg} looks like a secrets file, so devpilot does not read it.")
                continue
            name, _, value = arg.partition("=")
            if name.startswith("--"):
                if any(opt.startswith(name) for opt in GIT_UNSAFE_OPTIONS):
                    raise ToolError(f"git {sub} {name} is not allowed here: it can write files, run programs or read "
                                    "outside the repository. Use read_file or search_code, or run_command (it asks the user first).")
                if value:
                    self._check_git_path(value)
                continue
            for ch in arg[1:]:
                if ch in GIT_UNSAFE_SHORT.get(sub, ""):
                    raise ToolError(f"git {sub} -{ch} is not allowed here: it runs a program or reads a file.")
                if ch in GIT_SHORT_WITH_VALUE:
                    break

    def _check_git_path(self, value: str) -> None:
        """Refuse an existing path that is outside the repository or a secret file: git would read it."""
        if not os.path.lexists(self.root / value):
            return  # a revision, a pattern or a missing file
        p = (self.root / value).resolve()
        if p != self.root and self.root not in p.parents:
            raise ToolError(f"'{value}' is outside the repository; only files under {self.root} are allowed.")
        if is_secret_file(p):
            raise ToolError(f"{value} looks like a secrets file, so devpilot does not read it.")

    def _git_quiet(self, *args: str) -> str:
        proc = subprocess.run(["git", *args], cwd=self.root, stdin=subprocess.DEVNULL, capture_output=True,
                              env=self._safe_env(), timeout=60)
        return os.fsdecode(proc.stdout)

    def _check_git_objects(self, sub: str, args: list[str]) -> None:
        """Refuse a secret file named as commit:path, by its hash, or found by git grep in any commit."""
        if sub in {"branch", "tag"} and any("%(raw" in a for a in args):  # a tag can point to a file's content
            raise ToolError(f"git {sub} with %(raw) is not allowed here; use %(contents).")
        if sub == "grep":  # -l lists the files that match, whatever else is asked for
            found = re.split(r"[\0\n]", self._git_quiet("grep", "-l", "-z", *args))
            self._refuse_secret_names([n.rpartition(":")[2] for n in found])
            args = [a for a in args if a in found]  # not the pattern, which can look like a hash
        for before, arg in zip(["", *args], args[:args.index("--")] if "--" in args else args):
            if arg.startswith(("-", ":(", ":!", ":^")) or before == "-n":  # an option, a path to leave out, a number
                continue
            for name in {arg, *re.split(r"\.{2,3}", arg)}:  # a..b names two
                if ":" in name:
                    if is_secret_file(Path(name.rpartition(":")[2])):
                        raise ToolError(f"{name} looks like a secrets file, so devpilot does not read it, "
                                        "in any commit.")
                elif name and self._git_quiet("cat-file", "-t", name + "^{}").strip() == "blob":
                    raise ToolError(f"{name} is a file's content without its name. Name it as commit:path instead.")

    def _check_git_output(self, out: str) -> None:
        """Refuse output with the changes of a secret file, such as a commit that added .env."""
        names: list[str] = []
        for header in _DIFF_HEADER.findall(_COLOUR.sub("", out)):
            text = header.replace('"', "").strip()
            half = len(text) // 2  # "a/my file b/my file": a name with spaces is half of the line
            names += [re.sub(r"^[a-z]/", "", n) for n in (*text.split(), text[:half], text[half + 1:])]
        self._refuse_secret_names(names)

    def _refuse_secret_names(self, names: list[str]) -> None:
        secret = sorted({n for n in names if n and is_secret_file(Path(n))})
        if secret:
            leave_out = " ".join(shlex.quote(f":(top,exclude){n}") for n in secret[:10])
            raise ToolError(f"That would show the content of secrets files ({', '.join(secret[:10])}), which devpilot "
                            f"does not read, in any commit. Leave them out: add -- . {leave_out}")

    def project_info(self) -> str:
        """Detect languages, package managers, scripts and test commands."""
        info: dict[str, object] = {"root": str(self.root)}
        markers = {
            "package.json": "node", "pyproject.toml": "python", "requirements.txt": "python",
            "go.mod": "go", "Cargo.toml": "rust", "pom.xml": "java (maven)", "build.gradle": "java (gradle)",
            "pubspec.yaml": "dart/flutter", "Gemfile": "ruby", "composer.json": "php", "*.csproj": "dotnet",
            "vercel.json": "vercel", "supabase/config.toml": "supabase", "Dockerfile": "docker",
            ".github/workflows": "github actions",
        }
        found = []
        for marker, kind in markers.items():
            if "*" in marker:
                if list(self.root.glob(marker)):
                    found.append(kind)
            elif (self.root / marker).exists():
                found.append(kind)
        info["detected"] = sorted(set(found))
        pkg = self.root / "package.json"
        if pkg.is_file():
            try:
                data = json.loads(pkg.read_text(encoding="utf-8"))
                info["npm_scripts"] = data.get("scripts", {})
                deps = {**data.get("dependencies", {}), **data.get("devDependencies", {})}
                info["key_dependencies"] = sorted(deps)[:40]
            except ValueError:
                pass
        info["test_command"] = self.detect_test_command() or "not detected"
        for notes in (".devpilot.md", "AGENTS.md", "CLAUDE.md", "CONTRIBUTING.md"):
            if (self.root / notes).is_file():
                info.setdefault("notes_files", []).append(notes)  # type: ignore[union-attr]
        return json.dumps(info, indent=2)

    def detect_test_command(self) -> str | None:
        if self.test_command:
            return self.test_command
        r = self.root
        pkg = r / "package.json"
        if pkg.is_file():
            try:
                scripts = json.loads(pkg.read_text(encoding="utf-8")).get("scripts", {})
            except ValueError:
                scripts = {}
            test = scripts.get("test", "")
            if test and "no test specified" not in test:
                runner = "pnpm" if (r / "pnpm-lock.yaml").exists() else "yarn" if (r / "yarn.lock").exists() else "npm"
                return f"{runner} test" if runner != "npm" else "npm test --silent"
        if (r / "pyproject.toml").exists() or (r / "pytest.ini").exists() or (r / "tests").is_dir() \
                or (r / "setup.cfg").exists():
            return f"{python_command()} -m pytest -q"
        if (r / "go.mod").exists():
            return "go test ./..."
        if (r / "Cargo.toml").exists():
            return "cargo test"
        if (r / "pubspec.yaml").exists():
            return "flutter test"
        if (r / "pom.xml").exists():
            return "mvn -q test"
        if (r / "build.gradle").exists() or (r / "build.gradle.kts").exists():
            return "./gradlew test"
        makefile = r / "Makefile"
        if makefile.is_file() and re.search(r"^test:", makefile.read_text(errors="ignore"), re.M):
            return "make test"
        return None

    # ---- tools that change things (always confirmed) ---------------------
    def _preview_diff(self, rel: str, before: str, after: str) -> str:
        diff = difflib.unified_diff(before.splitlines(), after.splitlines(), f"a/{rel}", f"b/{rel}", lineterm="")
        text = "\n".join(diff)
        if len(text) < 8000:
            return text
        return text[:8000] + f"\n… ({text[8000:].count(chr(10)) + 1} more lines of this diff are not shown)"

    def edit_file(self, path: str, old_text: str, new_text: str, replace_all: bool = False) -> str:
        p = self.resolve(path)
        if is_secret_file(Path(path)) or is_secret_file(p):
            raise ToolError(f"{path} looks like a secrets file, so devpilot does not edit it.")
        if not p.is_file():
            raise ToolError(f"{path} does not exist. Use write_file to create a new file.")
        before, newline = _read_text(p)
        if newline == "\r\n":
            old_text, new_text = old_text.replace("\r\n", "\n"), new_text.replace("\r\n", "\n")
        if old_text.strip() and old_text not in before:
            old_text, new_text = _match_indentation(before, old_text, new_text) or (old_text, new_text)
        count = before.count(old_text)
        if not old_text or count == 0:
            raise ToolError("old_text was not found. Read the file again and copy the exact text, including spaces, "
                            "without the line numbers and the | after them.")
        if count > 1 and not replace_all:
            raise ToolError(f"old_text appears {count} times. Add surrounding lines so it is unique, or set replace_all.")
        after = before.replace(old_text, new_text) if replace_all else before.replace(old_text, new_text, 1)
        rel = self.rel(p)
        ok, reason = self.approver.confirm("edit_file", f"edit {rel}", self._preview_diff(rel, before, after))
        if not ok:
            return reason
        _write_text(p, after, newline)
        return f"Edited {rel} ({count if replace_all else 1} replacement)."

    def write_file(self, path: str, content: str) -> str:
        p = self.resolve(path)
        if is_secret_file(Path(path)) or is_secret_file(p):
            raise ToolError(f"{path} looks like a secrets file, so devpilot does not write it.")
        before, newline = _read_text(p) if p.is_file() else ("", "\n")
        rel = self.rel(p)
        verb = "overwrite" if p.exists() else "create"
        ok, reason = self.approver.confirm("write_file", f"{verb} {rel}", self._preview_diff(rel, before, content))
        if not ok:
            return reason
        p.parent.mkdir(parents=True, exist_ok=True)
        _write_text(p, content, newline)
        return f"Wrote {rel} ({len(content.splitlines())} lines)."

    def run_command(self, command: str, timeout: int | None = None) -> str:
        dangerous = is_dangerous(command)
        ok, reason = self.approver.confirm("run_command", f"run: {command}", dangerous=dangerous)
        if not ok:
            return reason
        return self._run(command, shell=True, timeout=min(int(timeout or self.command_timeout), 900))

    def run_tests(self, target: str | None = None) -> str:
        cmd = self.detect_test_command()
        if not cmd:
            raise ToolError("No test command found. Set DEVPILOT_TEST_CMD, or use run_command.")
        if target and target.startswith("-"):
            raise ToolError("target must be a test file or test id, not an option. Use run_command for options.")
        if target:
            cmd = f"{cmd} {shlex.quote(target)}"
        ok, reason = self.approver.confirm("run_tests", f"run the tests: {cmd}")
        if not ok:
            return reason
        return self._run(cmd, shell=True, timeout=max(self.command_timeout, 600))

    # ---- registration --------------------------------------------------
    def register(self, registry: Registry) -> None:
        S = {"type": "string"}
        I = {"type": "integer"}
        B = {"type": "boolean"}

        def obj(props: dict, required: list[str] | None = None) -> dict:
            return {"type": "object", "properties": props, "required": required or []}

        registry.add(Tool("project_info", "Detect the project's languages, frameworks, npm scripts, test command and notes files. Call this first in an unfamiliar repo.",
                          obj({}), self.project_info))
        registry.add(Tool("list_files", "List files in the repository (respects .gitignore).",
                          obj({"path": {**S, "description": "Directory relative to the repo root. Default '.'"},
                               "max_depth": {**I, "description": "How deep to go. Default 4."},
                               "pattern": {**S, "description": "Optional glob such as '*.ts' or 'src/**/*.py'."}}),
                          self.list_files))
        registry.add(Tool("read_file", f"Read a text file, up to {MAX_READ_LINES} lines per call. Each line starts with its number and |, which are not part of the file.",
                          obj({"path": S, "start_line": I, "end_line": I}, ["path"]), self.read_file))
        registry.add(Tool("search_code", "Search file contents with a regular expression (ripgrep). Returns path:line:text.",
                          obj({"pattern": S, "path": S, "glob": {**S, "description": "Limit to files like '*.py'"},
                               "max_results": I, "ignore_case": B}, ["pattern"]), self.search_code))
        registry.add(Tool("git", "Run a read-only git command, e.g. 'status', 'diff HEAD~1', 'log -n 10 --oneline', 'blame -L 10,40 src/app.ts'.",
                          obj({"args": S}, ["args"]), self.git))
        registry.add(Tool("edit_file", "Replace exact text in an existing file. The user sees the diff and must approve it.",
                          obj({"path": S, "old_text": {**S, "description": "Exact text to replace, unique in the file"},
                               "new_text": S, "replace_all": B}, ["path", "old_text", "new_text"]),
                          self.edit_file, risky=True))
        registry.add(Tool("write_file", "Create a file or replace its whole content. The user must approve it.",
                          obj({"path": S, "content": S}, ["path", "content"]), self.write_file, risky=True))
        registry.add(Tool("run_tests", "Run the project's test suite (auto-detected), optionally for one file or test. The user must approve it.",
                          obj({"target": {**S, "description": "Optional test file or test id"}}), self.run_tests,
                          risky=True))
        registry.add(Tool("run_command", "Run a shell command in the repo root, e.g. a build or linter. The user must approve it. Secrets are removed from its environment.",
                          obj({"command": S, "timeout": I}, ["command"]), self.run_command, risky=True))
