"""Question flow before Apply: Back, help, review and edit. Nothing here changes the server.

Values live on the caller's answers object; a step only describes how to ask, parse, store and
show one of them. The engine keeps which steps are answered, re-asks dependent steps when an
answer they depend on changes, and re-validates every stored answer after each change.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

from flexvpn_ops.ui import BACK_KEY, HELP_KEY, REDACTED, UI

CLEAR_KEY = "-"
KEYS_HELP = (
    "Enter accepts the value in [brackets]. Type < to go back to the previous question and ? to "
    "show the help again. Optional answers are cleared with -. Ctrl+C cancels. Nothing on this "
    "server changes before you choose Apply on the review screen."
)


class GoBack(Exception):
    """The operator asked for the previous question."""


@dataclass
class Step:
    key: str
    section: str
    label: str
    load: Callable[[], Any]
    store: Callable[[Any], None]
    help: str = ""
    kind: str = "text"  # text | secret | confirm | choice
    parse: Callable[[str], Any] = str
    default: Callable[[], str | None] | None = None
    options: Callable[[], Sequence[tuple[str, str]]] | None = None
    show: Callable[[Any], str] | None = None
    when: Callable[[], bool] = lambda: True
    optional: bool = False
    # Keys whose change makes this answer worth confirming again (Enter keeps it).
    depends: tuple[str, ...] = ()
    before: Callable[[], None] | None = None
    after: Callable[[Any], None] | None = None
    empty: Any = ""


@dataclass
class Wizard:
    ui: UI
    steps: list[Step]
    answered: set[str] = field(default_factory=set)
    # Answers accepted as the proposed default; they follow a changed default automatically.
    auto: set[str] = field(default_factory=set)
    # Answered steps to confirm again because an answer they depend on changed.
    recheck: set[str] = field(default_factory=set)
    _section: str = ""

    # -- state -------------------------------------------------------------------------------
    def step(self, key: str) -> Step:
        return next(item for item in self.steps if item.key == key)

    def visible(self) -> list[Step]:
        return [item for item in self.steps if item.when()]

    def pending(self) -> list[Step]:
        return [item for item in self.visible() if item.key not in self.answered or item.key in self.recheck]

    def sections(self) -> list[str]:
        seen: list[str] = []
        for item in self.visible():
            if item.section not in seen:
                seen.append(item.section)
        return seen

    def mark_answered(self, keys: Sequence[str] | None = None) -> None:
        """Values preset from an answers file count as given (and are re-validated on edits)."""
        for item in self.visible():
            if keys is None or item.key in keys:
                self.answered.add(item.key)

    def forget(self, key: str) -> None:
        self.answered.discard(key)
        self.auto.discard(key)
        self.recheck.discard(key)

    def display(self, item: Step) -> str:
        if item.key not in self.answered:
            return "(needs an answer)"
        if item.key in self.recheck:
            return "(confirm again)"
        value = item.load()
        if item.kind == "secret":
            return "set (hidden)" if value else "not set"
        if item.show:
            return item.show(value)
        if item.kind == "confirm":
            return "yes" if value else "no"
        if item.kind == "choice" and item.options:
            return dict(item.options()).get(value, str(value)).split(":")[0]
        return str(value) if value not in ("", None) else "-"

    def _text(self, item: Step, value: Any) -> str:
        if item.kind == "confirm":
            return "yes" if value else "no"
        return "" if value is None else str(value)

    def _revalidate(self, changed: str) -> None:
        for item in self.visible():
            if item.key == changed or item.key not in self.answered:
                continue
            if changed in item.depends:
                if item.key in self.auto:
                    self.forget(item.key)
                else:
                    self.recheck.add(item.key)
                self.ui.info(f"{item.label}: please confirm it again ({self.step(changed).label} changed).")
                continue
            value = item.load()
            if item.optional and value in (item.empty, "", None):
                continue
            try:
                item.parse(self._text(item, value))
            except ValueError as error:
                self.forget(item.key)
                self.ui.warn(f"{item.label} needs a new answer: {error}")

    # -- asking ------------------------------------------------------------------------------
    def _heading(self, item: Step, number: int, total: int) -> None:
        if item.section != self._section:
            self._section = item.section
            sections = self.sections()
            position = sections.index(item.section) + 1 if item.section in sections else 0
            self.ui.write("")
            self.ui.write(
                self.ui.bold(f"--- {item.section} ---") + self.ui.dim(f"  part {position} of {len(sections)}")
            )
        self.ui.write("")
        self.ui.write("  " + self.ui._paint("36", f"[{number}/{total}]") + " " + self.ui.bold(item.label))

    def _help(self, item: Step) -> None:
        if item.help:
            self.ui.paragraph(item.help, indent=4)

    def ask(self, item: Step, number: int, total: int) -> None:
        """Ask one step until it validates. Raises GoBack on `<`."""
        self._heading(item, number, total)
        self._help(item)
        if item.before:
            item.before()
        has_value = item.key in self.answered or (item.kind == "secret" and bool(item.load()))
        current = item.load()
        if item.kind == "choice" and item.options:
            for index, (_key, description) in enumerate(item.options(), start=1):
                self.ui.paragraph(f"{index}) {description}", indent=4, hanging=3)
        while True:
            value, raw = self._read(item, has_value, current)
            if raw == BACK_KEY:
                raise GoBack
            if raw == HELP_KEY:
                self._help(item)
                self.ui.paragraph(KEYS_HELP, indent=4)
                continue
            if value is not _MISSING:
                break
        if item.kind == "secret" and value:
            self.ui.redact.add(value)
        changed = not (item.key in self.answered and value == current)
        default = item.default() if item.default else None
        item.store(value)
        self.answered.add(item.key)
        self.recheck.discard(item.key)
        if default is not None and raw in ("", default) and item.kind != "secret":
            self.auto.add(item.key)
        else:
            self.auto.discard(item.key)
        self.ui.log(f"{item.label}: {REDACTED if item.kind == 'secret' else self.display(item)}")
        if item.after:
            item.after(value)
        if changed:
            self._revalidate(item.key)

    def _read(self, item: Step, has_value: bool, current: Any) -> tuple[Any, str]:
        """(parsed value or _MISSING, raw input)."""
        if item.kind == "secret":
            hint = "(hidden; Enter keeps the current value)" if has_value else "(hidden)"
            raw = self.ui.read_secret(f"  > {hint}: ")
            if raw in (BACK_KEY, HELP_KEY):
                return _MISSING, raw
            if not raw and has_value:
                return current, raw
            if not raw and item.optional:
                return item.empty, raw
            if not raw:
                self.ui.warn("A value is required.")
                return _MISSING, raw
            try:
                return item.parse(raw), "<secret>"
            except ValueError as error:
                # Validation messages never include the secret itself.
                self.ui.warn(str(error))
                return _MISSING, "<secret>"
        if item.key in self.answered:
            default = self._text(item, current)
        else:
            default = item.default() if item.default else None
        options = list(item.options()) if item.kind == "choice" and item.options else []
        if item.kind == "confirm":
            yes = default == "yes"
            hint = "[Y/n]" if yes else "[y/N]" if default == "no" else "[y/n]"
        elif options:
            keys = [key for key, _ in options]
            shown = str(keys.index(default) + 1) if default in keys else ""
            hint = f"Choose 1-{len(options)}" + (f" [{shown}]" if shown else "")
        else:
            hint = f"[{default}]" if default else ("[optional]" if item.optional else "")
        raw = self.ui.read_line(f"  > {hint}: " if hint else "  > ")
        if raw in (BACK_KEY, HELP_KEY):
            return _MISSING, raw
        if raw == CLEAR_KEY and item.optional:
            return item.empty, raw
        if not raw:
            if default not in (None, ""):
                raw = default if not options else str([key for key, _ in options].index(default) + 1)
            elif item.optional:
                return item.empty, raw
            else:
                self.ui.warn("A value is required.")
                return _MISSING, raw
        if item.kind == "confirm":
            answer = raw.lower()
            if answer in ("y", "yes"):
                return True, "yes"
            if answer in ("n", "no"):
                return False, "no"
            self.ui.warn("Please answer yes or no.")
            return _MISSING, raw
        if options:
            if raw.isdigit() and 1 <= int(raw) <= len(options):
                key = options[int(raw) - 1][0]
                return key, key
            self.ui.warn("Enter one of the listed numbers.")
            return _MISSING, raw
        try:
            value = item.parse(raw)
        except ValueError as error:
            self.ui.warn(str(error))
            return _MISSING, raw
        return value, self._text(item, value)

    # -- flows -------------------------------------------------------------------------------
    def run(self, start: str | None = None) -> None:
        """Question by question from `start`; Enter keeps an earlier answer, `<` goes back."""
        self.ui.paragraph(KEYS_HELP)
        visible = self.visible()
        index = next((i for i, item in enumerate(visible) if item.key == start), 0)
        while True:
            visible = self.visible()
            if index >= len(visible):
                return
            item = visible[index]
            try:
                self.ask(item, index + 1, len(visible))
            except GoBack:
                if index == 0:
                    self.ui.info("This is the first question.")
                else:
                    index -= 1
                continue
            visible = self.visible()
            index = visible.index(item) + 1 if item in visible else index

    def fill(self, start: Step | None = None) -> bool:
        """Ask `start`, then every unanswered step. False when the operator went back (`<`)."""
        queue = [start] if start else []
        while True:
            if not queue:
                pending = self.pending()
                if not pending:
                    return True
                queue = [pending[0]]
            item = queue.pop(0)
            visible = self.visible()
            if item not in visible:
                continue
            try:
                self.ask(item, visible.index(item) + 1, len(visible))
            except GoBack:
                return False

    def render(self, *, numbered: bool) -> list[Step]:
        """Grouped answers; secrets only as set/not set."""
        visible = self.visible()
        for section in self.sections():
            self.ui.write("")
            self.ui.write("  " + self.ui.bold(section))
            rows = [
                (f"{visible.index(item) + 1:>2}. {item.label}" if numbered else item.label, self.display(item))
                for item in visible
                if item.section == section
            ]
            self.ui.pairs(rows, indent=4 if not numbered else 2)
        return visible

    def review(self, *, extra: Callable[[], None] | None = None, can_apply: bool = True) -> str:
        """Numbered review. Returns 'apply', 'quit' or 'edited' (answers changed; recheck)."""
        redraw = True
        while True:
            if redraw:
                self.ui.header("Review: nothing has been changed yet")
                visible = self.render(numbered=True)
                if extra:
                    extra()
                self.ui.write("")
                redraw = False
            prompt = f"  > Number (1-{len(visible)}) to change, A to apply, Q to quit: "
            answer = self.ui.read_line(prompt).lower()
            if answer in ("a", "apply"):
                if self.pending():
                    self.ui.warn("Some answers are still missing.")
                    if self.fill():
                        return "edited"
                    redraw = True
                    continue
                if not can_apply:
                    self.ui.warn("The checks above must pass first: change the answer they name, or quit.")
                    continue
                return "apply"
            if answer in ("q", "quit"):
                return "quit"
            if answer == BACK_KEY:
                self._section = ""
                self.run(start=visible[-1].key)
                return "edited"
            if answer == HELP_KEY:
                self.ui.paragraph(
                    "Type the number of an answer to change it; answers that depend on it are asked "
                    "again when needed. < returns to the last question. A applies the configuration; "
                    "Q leaves without changing anything."
                )
                continue
            if answer.isdigit() and 1 <= int(answer) <= len(visible):
                self._section = ""
                item = visible[int(answer) - 1]
                if item.kind == "secret":
                    self.ui.info("The current value stays hidden. Press Enter to keep it or enter a new one.")
                if self.fill(item):
                    return "edited"
                redraw = True
                continue
            self.ui.warn("Enter one of the listed numbers, A or Q.")


class _Missing:
    pass


_MISSING: Any = _Missing()
