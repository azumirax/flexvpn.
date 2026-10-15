"""Terminal interaction. Every operator-facing string of the server tools is English."""

from __future__ import annotations

import getpass
import os
import shutil
import sys
import textwrap
import time
from collections.abc import Callable, Iterable, Sequence
from pathlib import Path
from typing import TextIO


class Abort(Exception):
    """The operator cancelled, or a required answer is unavailable."""


class NeedsInput(Abort):
    """A prompt was reached in non-interactive mode."""


# Wizard keys. Bot tokens, domains, numbers and paths can never equal them.
BACK_KEY = "<"
HELP_KEY = "?"


REDACTED = "[REDACTED]"


class Redactor:
    def __init__(self) -> None:
        self._secrets: set[str] = set()

    def add(self, value: str | None) -> None:
        # Very short values would redact ordinary words; real secrets are long.
        if value and len(value) >= 8:
            self._secrets.add(value)

    def __call__(self, text: str) -> str:
        for secret in sorted(self._secrets, key=len, reverse=True):
            text = text.replace(secret, REDACTED)
        return text


class UI:
    def __init__(
        self,
        *,
        interactive: bool | None = None,
        color: bool | None = None,
        stream: TextIO | None = None,
    ) -> None:
        self.out = stream or sys.stdout
        self.interactive = sys.stdin.isatty() if interactive is None else interactive
        if color is None:
            color = self.out.isatty() and "NO_COLOR" not in os.environ and os.environ.get("TERM", "") != "dumb"
        self.color = color
        self.redact = Redactor()
        self._log: TextIO | None = None

    # -- logging ---------------------------------------------------------------------------
    def open_log(self, path: Path) -> None:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW, 0o600)
        os.fchmod(descriptor, 0o600)
        self._log = os.fdopen(descriptor, "a", encoding="utf-8")
        self.log(f"--- session started {time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())}")

    def log(self, text: str) -> None:
        if self._log:
            stamp = time.strftime("%H:%M:%S", time.gmtime())
            for line in self.redact(text).splitlines() or [""]:
                self._log.write(f"{stamp} {line}\n")
            self._log.flush()

    def close_log(self) -> None:
        if self._log:
            self._log.close()
            self._log = None

    # -- output ----------------------------------------------------------------------------
    @property
    def width(self) -> int:
        """Usable line width: the terminal's (SSH and narrow windows included), at most 78."""
        columns = shutil.get_terminal_size((80, 24)).columns
        return max(40, min(columns - 2, 78))

    def _paint(self, code: str, text: str) -> str:
        return f"\033[{code}m{text}\033[0m" if self.color else text

    def bold(self, text: str) -> str:
        return self._paint("1", text)

    def dim(self, text: str) -> str:
        return self._paint("2", text)

    def paragraph(self, text: str, indent: int = 2, hanging: int = 0) -> None:
        """Wrapped to the terminal width; `hanging` indents continuation lines further."""
        if not text:
            self.write("")
            return
        lines = textwrap.wrap(
            text,
            self.width - indent,
            subsequent_indent=" " * hanging,
            break_on_hyphens=False,
            break_long_words=False,
        )
        for line in lines or [""]:
            self.write(" " * indent + line)

    def pairs(self, rows: Iterable[tuple[str, str]], indent: int = 2) -> None:
        """Label/value rows: aligned columns when they fit, `label: value` lines otherwise."""
        rows = list(rows)
        if not rows:
            return
        width = max(len(label) for label, _ in rows)
        if indent + width + 2 + max(len(value) for _, value in rows) <= self.width:
            for label, value in rows:
                self.write(" " * indent + f"{label.ljust(width)}  {value}".rstrip())
            return
        for label, value in rows:
            self.paragraph(f"{label}: {value}", indent=indent, hanging=2)

    def write(self, text: str = "") -> None:
        text = self.redact(text)
        self.out.write(text + "\n")
        self.out.flush()
        self.log(text)

    def header(self, title: str) -> None:
        line = "=" * min(max(len(title), 40), self.width)
        self.write("")
        self.write(self._paint("1;36", line))
        for part in textwrap.wrap(title, self.width) or [""]:
            self.write(self._paint("1;36", part))
        self.write(self._paint("1;36", line))

    def section(self, title: str) -> None:
        self.write("")
        self.write(self._paint("1", f"--- {title} ---"))

    def info(self, text: str) -> None:
        self.write(f"  {text}")

    def ok(self, text: str) -> None:
        self.write(f"{self._paint('32', '[ OK ]')} {text}")

    def warn(self, text: str) -> None:
        self.write(f"{self._paint('33', '[WARN]')} {text}")

    def fail(self, text: str) -> None:
        self.write(f"{self._paint('31', '[FAIL]')} {text}")

    def step(self, number: int, total: int, text: str) -> None:
        self.write(self._paint("1;34", f"[{number}/{total}] {text}"))

    def status_line(self, status: str, title: str, detail: str = "") -> None:
        colors = {"PASS": "32", "WARN": "33", "FAIL": "31", "INFO": "36", "SKIP": "90"}
        label = self._paint(colors.get(status, "0"), f"{status:<4}")
        self.write(f"  {label}  {title}" + (f": {detail}" if detail else ""))

    def table(self, rows: Iterable[Sequence[str]], indent: int = 2) -> None:
        rows = [tuple(str(cell) for cell in row) for row in rows]
        if not rows:
            return
        widths = [max(len(row[i]) for row in rows) for i in range(len(rows[0]))]
        for row in rows:
            cells = [cell.ljust(widths[i]) for i, cell in enumerate(row)]
            self.write(" " * indent + "  ".join(cells).rstrip())

    # -- input -----------------------------------------------------------------------------
    def _read(self, prompt: str) -> str:
        if not self.interactive:
            raise NeedsInput(f"Input required in non-interactive mode: {prompt.strip()}")
        try:
            return input(prompt)
        except EOFError:
            raise Abort("Input closed.") from None

    def read_line(self, prompt: str) -> str:
        """One raw answer, stripped. Validation and logging are the caller's."""
        return self._read(prompt).strip()

    def read_secret(self, prompt: str) -> str:
        """Hidden input; never echoed, written to the transcript or logged."""
        if not self.interactive:
            raise NeedsInput(f"Input required in non-interactive mode: {prompt.strip()}")
        try:
            return getpass.getpass(prompt).strip()
        except EOFError:
            raise Abort("Input closed.") from None

    def ask(
        self,
        question: str,
        *,
        default: str | None = None,
        validate: Callable[[str], str] | None = None,
        allow_empty: bool = False,
    ) -> str:
        """Ask until the answer validates. `validate` returns the normalized value or raises."""
        suffix = f" [{default}]" if default else ""
        while True:
            answer = self._read(f"{question}{suffix}: ").strip()
            if not answer and default is not None:
                answer = default
            if not answer and allow_empty:
                return ""
            if not answer:
                self.warn("A value is required.")
                continue
            try:
                value = validate(answer) if validate else answer
            except ValueError as error:
                self.warn(str(error))
                continue
            self.log(f"{question}: {value}")
            return value

    def ask_secret(
        self,
        question: str,
        *,
        validate: Callable[[str], str] | None = None,
        allow_empty: bool = False,
    ) -> str:
        while True:
            if not self.interactive:
                raise NeedsInput(f"Input required in non-interactive mode: {question}")
            try:
                answer = getpass.getpass(f"{question} (input hidden): ").strip()
            except EOFError:
                raise Abort("Input closed.") from None
            if not answer and allow_empty:
                return ""
            if not answer:
                self.warn("A value is required.")
                continue
            try:
                value = validate(answer) if validate else answer
            except ValueError as error:
                # Validation messages never include the secret itself.
                self.warn(str(error))
                continue
            self.redact.add(value)
            self.log(f"{question}: {REDACTED}")
            return value

    def confirm(self, question: str, *, default: bool = False) -> bool:
        hint = "Y/n" if default else "y/N"
        while True:
            answer = self._read(f"{question} [{hint}]: ").strip().lower()
            if not answer:
                result = default
            elif answer in ("y", "yes"):
                result = True
            elif answer in ("n", "no"):
                result = False
            else:
                self.warn("Please answer yes or no.")
                continue
            self.log(f"{question} -> {'yes' if result else 'no'}")
            return result

    def choose(self, question: str, options: Sequence[tuple[str, str]], default: str) -> str:
        """Numbered choice; options are (key, description)."""
        self.write(question)
        for index, (key, description) in enumerate(options, start=1):
            marker = " (default)" if key == default else ""
            self.write(f"  {index}. {description}{marker}")
        keys = [key for key, _ in options]
        default_index = str(keys.index(default) + 1)
        while True:
            answer = self._read(f"Choose 1-{len(options)} [{default_index}]: ").strip()
            answer = answer or default_index
            if answer.isdigit() and 1 <= int(answer) <= len(options):
                choice = keys[int(answer) - 1]
                self.log(f"{question} -> {choice}")
                return choice
            self.warn("Enter one of the listed numbers.")

    def type_to_confirm(self, expected: str, explanation: str) -> bool:
        """Typed confirmation for destructive actions. Anything else aborts."""
        self.write(explanation)
        answer = self._read(f"Type '{expected}' to continue, or press Enter to abort: ").strip()
        accepted = answer == expected
        self.log(f"typed confirmation for '{expected}': {'accepted' if accepted else 'aborted'}")
        return accepted

    def pause(self) -> None:
        if self.interactive:
            try:
                input("Press Enter to continue...")
            except EOFError:
                pass
