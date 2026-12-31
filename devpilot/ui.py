"""Terminal output helpers: colour when it's a TTY, plain text otherwise."""

from __future__ import annotations

import os
import re
import sys
from typing import TextIO

# Characters that move the cursor, erase text or reorder it. They could make an approval prompt show something
# other than what runs, or reach the clipboard or window title.
_CONTROL = r"[\x00-\x08\x0b-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]"
_OWN_COLOURS = r"(?!\x1b\[(?:0|1|2|31|32|33|36)m)"


def printable(text: str, keep_colours: bool = False) -> str:
    """Text with its control characters spelled out, such as \\x1b, so the terminal shows them instead of obeying them."""
    pattern = (_OWN_COLOURS if keep_colours else "") + _CONTROL
    return re.sub(pattern, lambda m: m.group().encode("unicode_escape").decode(), text.replace("\r\n", "\n"))


class UI:
    def __init__(self, out: TextIO | None = None, err: TextIO | None = None, color: bool | None = None,
                 verbose: bool = False):
        self.out = out or sys.stdout
        self.err = err or sys.stderr
        if color is None:
            color = self.err.isatty() and not os.environ.get("NO_COLOR")
        self.color = color
        self.verbose = verbose
        self._mid_stream = False

    def _c(self, code: str, text: str) -> str:
        return f"\033[{code}m{text}\033[0m" if self.color else text

    def dim(self, text: str) -> str:
        return self._c("2", text)

    def bold(self, text: str) -> str:
        return self._c("1", text)

    def red(self, text: str) -> str:
        return self._c("31", text)

    def green(self, text: str) -> str:
        return self._c("32", text)

    def yellow(self, text: str) -> str:
        return self._c("33", text)

    def cyan(self, text: str) -> str:
        return self._c("36", text)

    # Progress and notices go to stderr so stdout stays clean for answers.
    def info(self, text: str) -> None:
        print(self.dim(printable(text)), file=self.err, flush=True)

    def warn(self, text: str) -> None:
        print(self.yellow(printable(text)), file=self.err, flush=True)

    def error(self, text: str) -> None:
        print(self.red(printable(text)), file=self.err, flush=True)

    def tool_call(self, name: str, summary: str) -> None:
        name, summary = printable(name), printable(summary)
        print(self.cyan(f"  → {name}") + self.dim(f" {summary}" if summary else ""), file=self.err, flush=True)

    def tool_result(self, text: str) -> None:
        if self.verbose:
            text = printable(text)
            preview = text if len(text) < 600 else text[:600] + " …"
            print(self.dim("    " + preview.replace("\n", "\n    ")), file=self.err, flush=True)

    def answer(self, text: str) -> None:
        self.end_stream()
        print(printable(text, keep_colours=True), file=self.out, flush=True)

    def stream_text(self, text: str) -> None:
        """Print part of an answer as it arrives, with no newline."""
        self.out.write(printable(text))
        self.out.flush()
        self._mid_stream = True

    def end_stream(self) -> None:
        """Finish a streamed answer with a newline, if one was being printed."""
        if self._mid_stream:
            self.out.write("\n")
            self.out.flush()
            self._mid_stream = False

    def diff(self, text: str) -> str:
        if not self.color:
            return text
        lines = []
        for line in text.splitlines():
            if line.startswith("+") and not line.startswith("+++"):
                lines.append(self.green(line))
            elif line.startswith("-") and not line.startswith("---"):
                lines.append(self.red(line))
            elif line.startswith("@@"):
                lines.append(self.cyan(line))
            else:
                lines.append(line)
        return "\n".join(lines)
