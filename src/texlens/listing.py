"""Notes to coauthors, revision markup, and the paper's own macros."""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass

from .config import Config, macro_spec
from .latex import (definitions, find_calls, headings, plain, section_at,
                    simple_macros, word_estimate)
from .source import Document
from .words import BUILTIN_IGNORE


@dataclass
class Entry:
    macro: str
    file: str
    line: int
    section: str
    text: str
    words: int


def entries(doc: Document, specs: list[str]) -> list[Entry]:
    """Calls of the given macros (such as cfg.notes or cfg.changes) in the
    compiled body, outermost only."""
    code = doc.body()
    simple = simple_macros(doc.preamble().masked)
    heads = headings(code, simple)
    calls = find_calls(code.masked, dict(map(macro_spec, specs)),
                       source=code.text)
    return [Entry(c.name, *code.where(c.start), section_at(heads, c.start),
                  " | ".join(plain(a, simple) for a in c.args),
                  sum(map(word_estimate, c.args))) for c in calls]


@dataclass
class Macro:
    name: str
    args: int
    optional: int
    uses: int
    file: str
    line: int
    treatment: str


_CONTROL_WORD = re.compile(r"\\\\|\\([A-Za-z@]+)")


def macros(doc: Document, cfg: Config) -> list[Macro]:
    """Macros defined in the project, how often the body uses them, and how
    the word count treats them."""
    everything = doc.code((0, 0), (len(doc.lines), 0))
    # \\ counts too, under "", which is not the name of any macro.
    uses = Counter(_CONTROL_WORD.findall(doc.body().masked))
    found: dict[str, Macro] = {}
    for d in definitions(everything.masked):
        if d.name not in found:
            found[d.name] = Macro(d.name, d.args, d.optional, uses[d.name],
                                  *everything.where(d.pos),
                                  treatment(d.name, d.args, cfg))
    return sorted(found.values(), key=lambda mac: (-mac.uses, mac.name))


def treatment(name: str, args: int, cfg: Config) -> str:
    """How the word count treats \\name, a macro with `args` mandatory
    arguments."""
    words = cfg.words.get(name)
    counted = (f"counts as {words} word{'s' if words != 1 else ''}"
               if words is not None else "")
    if name in cfg.rules:
        rule = f"TeXcount rule {cfg.rules[name]}"
    elif name in dict(map(macro_spec, cfg.notes)):
        rule = "note: not counted"
    elif name in dict(map(macro_spec, cfg.changes)):
        rule = "change: counted"
    elif name in dict(map(macro_spec, cfg.ignore)) or name in BUILTIN_IGNORE:
        rule = "arguments not counted"
    elif counted:
        return counted + (", plus its arguments" if args else "")
    else:
        return "arguments counted as text" if args else "no words counted"
    return f"{counted}; {rule}" if counted else rule
