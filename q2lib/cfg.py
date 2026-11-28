"""Quake 2 config parsing and evaluation.

Follows the engine's tokenizer closely enough for server configs:
`//` starts a comment outside quotes, `;` separates commands outside quotes,
quoted strings are single tokens.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

SET_COMMANDS = {"set", "seta", "sets", "setu", "setl"}


@dataclass
class Command:
    args: list[str]
    raw: str  # the original command text (comment stripped)
    quoted: list[bool] = field(default_factory=list)
    comment: str = ""
    line: int = 0

    @property
    def name(self) -> str:
        return self.args[0].lower() if self.args else ""


def _split(line: str) -> tuple[list[str], str]:
    """Split one line into command strings and the trailing // comment."""
    parts, current, quoted, i = [], [], False, 0
    while i < len(line):
        c = line[i]
        if c == '"':
            quoted = not quoted
        elif not quoted and line.startswith("//", i):
            parts.append("".join(current))
            return [p for p in parts if p.strip()], line[i + 2:].strip()
        elif not quoted and c == ";":
            parts.append("".join(current))
            current = []
            i += 1
            continue
        current.append(c)
        i += 1
    parts.append("".join(current))
    return [p for p in parts if p.strip()], ""


def _tokens(text: str) -> tuple[list[str], list[bool]]:
    tokens, quoted, i = [], [], 0
    while i < len(text):
        if text[i].isspace():
            i += 1
        elif text[i] == '"':
            end = text.find('"', i + 1)
            end = len(text) if end < 0 else end
            tokens.append(text[i + 1:end])
            quoted.append(True)
            i = end + 1
        else:
            start = i
            while i < len(text) and not text[i].isspace() and text[i] != '"':
                i += 1
            tokens.append(text[start:i])
            quoted.append(False)
    return tokens, quoted


def parse(text: str) -> list[Command]:
    commands = []
    for number, line in enumerate(text.splitlines(), 1):
        pieces, comment = _split(line)
        for index, piece in enumerate(pieces):
            args, quoted = _tokens(piece)
            if args:
                last = index == len(pieces) - 1
                commands.append(Command(args, piece.strip(), quoted, comment if last else "", number))
    return commands


@dataclass
class CvarSet:
    name: str
    value: str
    flag: str  # set / sets / setu / ...
    raw: bool  # value was unquoted and contains a macro such as ${net_port}
    origin: str
    comment: str = ""


@dataclass
class Evaluation:
    cvars: dict[str, CvarSet] = field(default_factory=dict)
    events: list[tuple[str, object]] = field(default_factory=list)  # ("cvar", CvarSet) | ("cmd", (origin, Command))
    missing: list[str] = field(default_factory=list)


def evaluate(
    entry: str,
    read: Callable[[str], str | None],
    inline: Callable[[str], bool] = lambda _: True,
    _seen: tuple[str, ...] = (),
    _result: Evaluation | None = None,
) -> Evaluation:
    """Run `exec entry` the way the server would, recording the effective cvars.

    `read(name)` returns a config's text (or None if missing). `inline(name)`
    decides whether an `exec` is followed (True) or kept as a command (False).
    """
    result = _result or Evaluation()
    text = read(entry)
    if text is None:
        result.missing.append(entry)
        return result
    if entry in _seen:
        raise ValueError(f"exec loop: {' -> '.join(_seen + (entry,))}")
    for command in parse(text):
        if command.name in SET_COMMANDS and len(command.args) >= 3:
            name = command.args[1]
            value = command.args[2]
            raw = not command.quoted[2] and "$" in value
            cvar = CvarSet(name, value, command.name, raw, entry, command.comment)
            result.cvars[name] = cvar
            result.events.append(("cvar", cvar))
        elif command.name == "exec" and len(command.args) >= 2 and inline(command.args[1]):
            evaluate(command.args[1], read, inline, _seen + (entry,), result)
        else:
            result.events.append(("cmd", (entry, command)))
    return result


def quote(value: str) -> str:
    if '"' in value:
        raise ValueError(f"cvar value cannot contain a double quote: {value!r}")
    return f'"{value}"'
