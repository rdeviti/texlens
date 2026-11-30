"""Small LaTeX parsing helpers: macro arguments and definitions, headings,
plain text."""

from __future__ import annotations

import bisect
import re
from dataclasses import dataclass

from .source import CodeText, group_end

_BRACE = re.compile(r"\\.|[{}]", re.S)
# A control word, \name (the name is group 1), or \\. The \\ comes first, so
# that \\name is read as TeX reads it: a line break, then text.
MACRO_NAME = re.compile(r"\\\\|\\([A-Za-z@]+)")


def match_braces(text: str) -> dict[int, int]:
    """Map the position of each { in `text` to the position after its }."""
    pairs, stack = {}, []
    for m in _BRACE.finditer(text):
        c = m.group(0)
        if c == "{":
            stack.append(m.start())
        elif c == "}" and stack:
            pairs[stack.pop()] = m.end()
    return pairs


def skip_spaces(text: str, i: int) -> int:
    """The first position from `i` on that is not a space or a newline."""
    while i < len(text) and text[i] in " \t\n":
        i += 1
    return i


def read_group(text: str, pos: int, open_: str = "{",
               braces: dict[int, int] | None = None):
    """If a group starts at `pos` (after spaces), return its content and the
    position after it; otherwise None. As for LaTeX's optional arguments, a
    [...] group ends at the first ] outside braces. `braces`, from
    match_braces(text), saves scanning the text again."""
    i = skip_spaces(text, pos)
    if i >= len(text) or text[i] != open_:
        return None
    if open_ == "{":
        end = braces.get(i, -1) if braces is not None else group_end(text, i)
        return (text[i + 1:end - 1], end) if end > 0 else None
    j, limit = i + 1, min(len(text), i + 10000)
    while j < limit:
        c = text[j]
        if c == "\\":
            j += 2
        elif c == "]":
            return text[i + 1:j], j + 1
        elif c == "{":
            j = braces.get(j, -1) if braces is not None else group_end(text, j)
            if j < 0:
                return None
        else:
            j += 1
    return None


@dataclass
class Call:
    name: str
    args: list[str]
    start: int


def find_calls(text: str, specs: dict[str, int], source: str | None = None
               ) -> list[Call]:
    """Calls of the macros in `specs` (name -> number of mandatory arguments),
    skipping optional [...] arguments. Calls nested in another call are not
    reported separately.

    The arguments are copied from `source` if given: a text with the same
    positions as `text`, such as the code before verbatim was masked."""
    if not specs:
        return []
    source = text if source is None else source
    braces = match_braces(text)
    names = sorted(specs, key=len, reverse=True)
    pattern = re.compile(r"\\\\|\\(" + "|".join(map(re.escape, names))
                         + r")(?![A-Za-z@])")
    calls, end = [], 0
    for m in pattern.finditer(text):
        name, i, args = m.group(1), m.end(), []
        if name is None or m.start() < end:  # \\, as in \\todo, or nested
            continue
        while option := read_group(text, i, "[", braces):  # optional ones
            i = option[1]
        for _ in range(specs[name]):
            group = read_group(text, i, "{", braces)
            if group is None:
                break
            i = group[1]
            args.append(source[i - 1 - len(group[0]):i - 1])
        if len(args) == specs[name]:
            calls.append(Call(name, args, m.start()))
            end = i
    return calls


@dataclass
class Definition:
    name: str
    args: int          # mandatory arguments
    optional: int      # optional arguments
    body: str | None   # None if it could not be read
    pos: int
    default: str = ""  # the default of the optional argument (\newcommand)
    delimited: bool = False  # \def with parameters such as #1. or #1#2.


_DEFINE = re.compile(r"""
    \\\\
  | \\(?:(?:re)?newcommand|providecommand|DeclareRobustCommand
       |(?:re|provide)?newrobustcmd
       |(?P<doc>(?:New|Renew|Provide|Declare)(?:Expandable)?DocumentCommand)
       |(?P<def>[gex]?def))
    \*?\s*(?:\{\s*\\(?P<n1>[A-Za-z@]+)\s*\}|\\(?P<n2>[A-Za-z@]+))
""", re.X)
_ARGUMENT_COUNT = re.compile(r"\s*\[\s*(\d)\s*\]")


def definitions(text: str) -> list[Definition]:
    """The macros that `text` defines with \\newcommand, \\def,
    \\NewDocumentCommand, and similar commands, in order."""
    braces = match_braces(text)
    out = []
    for m in _DEFINE.finditer(text):
        name = m.group("n1") or m.group("n2")
        if name is None:  # \\
            continue
        i, args, optional, default, delimited = m.end(), 0, 0, "", False
        if m.group("doc"):
            spec = read_group(text, i, "{", braces)
            if spec is None:
                continue
            args, optional = _xparse_arguments(spec[0])
            i = spec[1]
        elif m.group("def"):
            j = text.find("{", i, i + 200)  # after the parameter text
            if j < 0:
                continue
            delimiters, args = re.subn(r"#\d", "", text[i:j])
            delimited, i = delimiters.strip() != "", j
        else:
            count = _ARGUMENT_COUNT.match(text, i)
            if count:
                args, i = int(count.group(1)), count.end()
                group = read_group(text, i, "[", braces)
                if group is not None and args:
                    args, optional, i = args - 1, 1, group[1]
                    default = group[0]
        body = read_group(text, i, "{", braces)
        out.append(Definition(name, args, optional,
                              body[0] if body else None, m.start(),
                              default, delimited))
    return out


@dataclass
class Theorem:
    env: str      # the environment, as in \begin{lemma}
    name: str     # what LaTeX prints before the number, such as "Lemma"
    counter: str  # the counter that numbers it: its own, or a shared one
    within: str   # the counter that resets it, such as "section", or ""
    numbered: bool


_NEWTHEOREM = re.compile(r"\\\\|\\newtheorem(?![A-Za-z@])\s*(\*?)")


def newtheorems(text: str) -> list[Theorem]:
    """The theorem-like environments that `text` defines with
    \\newtheorem{env}[counter]{Name}[within] (or \\newtheorem*)."""
    braces = match_braces(text)
    out = []
    for m in _NEWTHEOREM.finditer(text):
        env = None if m.group(0) == "\\\\" else read_group(text, m.end(), "{",
                                                           braces)
        if env is None:
            continue
        i, counter, within = env[1], "", ""
        if shared := read_group(text, i, "[", braces):
            counter, i = shared[0].strip(), shared[1]
        name = read_group(text, i, "{", braces)
        if name is None:
            continue
        if not counter and (reset := read_group(text, name[1], "[", braces)):
            within = reset[0].strip()
        out.append(Theorem(env[0].strip(), name[0].strip(),
                           counter or env[0].strip(), within,
                           not m.group(1)))
    return out


def _xparse_arguments(spec: str) -> tuple[int, int]:
    """(mandatory, optional) arguments of an xparse argument specification,
    such as "O{default} m"."""
    previous = None
    while previous != spec:  # drop {...}: default values and processors
        previous, spec = spec, re.sub(r"\{[^{}]*\}", "", spec)
    spec = re.sub(r"\\[A-Za-z@]+|\\.", "", spec)
    return (len(re.findall(r"[mrRvblu]", spec)),
            len(re.findall(r"[oOdDstgGeE]", spec)))


def simple_macros(text: str) -> dict[str, str]:
    """Macros without arguments whose definition is plain text, such as
    \\newcommand{\\sys}{Foo}: name -> text."""
    out = {}
    for d in definitions(text):
        if (d.args == d.optional == 0 and d.body is not None
                and not re.search(r"[\\{}#]", d.body)):
            out.setdefault(d.name, d.body.strip())
    return out


_CMD_BEFORE_GROUP = re.compile(r"(\\\\)|\\[A-Za-z@]+\*?\s*(?=\{)")  # or \\
_CLEANUP = re.compile(r"\\\\|\\([{}%&$#_])|\\,|~|[{}]")
# What the matches of _CLEANUP become: \% gives %, and { or } nothing.
_CLEANED = {"\\\\": "\\\\", "\\,": " ", "~": " "}


def plain(text: str, simple: dict[str, str] | None = None) -> str:
    """Readable one-line version of LaTeX text (light cleanup only): macros
    in `simple` are expanded, and other macros before a {...} group are
    dropped, keeping the group's text."""
    if simple:  # \\ has no name, so it stays
        text = MACRO_NAME.sub(lambda m: simple.get(m[1], m[0]), text)
    text = _CMD_BEFORE_GROUP.sub(r"\1", text).replace("}{", "} {")
    text = _CLEANUP.sub(lambda m: m[1] or _CLEANED.get(m[0], ""), text)
    return " ".join(text.split())


LEVELS = {"chapter": 0, "section": 1, "subsection": 2, "subsubsection": 3}
_HEADING = re.compile(r"\\\\|\\(chapter|section|subsection|subsubsection)"
                      r"(?![A-Za-z@])(\*?)|\\appendix(?![A-Za-z@])|"
                      r"\\(begin|end)\s*\{abstract\}")


@dataclass
class Heading:
    pos: int
    label: str  # the number and the title, such as "2.1 Method"
    level: int | None = None  # as in LEVELS; None for the abstract's ends
    number: str = ""  # such as "2.1" or "A"; "" for starred headings
    title: str = ""  # the title as written
    short: str = ""  # the short title, as in \section[short]{title}
    end: int = 0  # the position after the title


def headings(code: CodeText, simple: dict[str, str] | None = None
             ) -> list[Heading]:
    """Headings in order, numbered as LaTeX would (appendices get letters).
    Abstract boundaries are included as pseudo-headings."""
    text = code.masked
    braces = match_braces(text)

    def written(group) -> str:  # the content of a group, not masked
        return code.text[group[1] - 1 - len(group[0]):group[1] - 1]
    # A \chapter after an even number of backslashes (\\chapter is text).
    top = 0 if re.search(r"(?<!\\)(?:\\\\)*\\chapter(?![A-Za-z@])\*?\s*[\[{]",
                         text) else 1
    counters, appendix, out = [0] * len(LEVELS), False, []
    for m in _HEADING.finditer(text):
        if m.group(0) == "\\\\":  # a line break, as in \\section
            continue
        if m.group(0).startswith(r"\appendix"):
            appendix, counters = True, [0] * len(LEVELS)
            continue
        if m.group(3):  # \begin/\end{abstract}
            out.append(Heading(m.start(), "Abstract" if m.group(3) == "begin"
                               else "Front matter"))
            continue
        level, i = LEVELS[m.group(1)], m.end()
        if short := read_group(text, i, "[", braces):
            i = short[1]
        group = read_group(text, i, "{", braces)
        if group is None or level < top:
            continue
        title, number = written(group), ""
        label = plain(title, simple)
        if not m.group(2):
            counters[level] += 1
            counters[level + 1:] = [0] * (len(LEVELS) - 1 - level)
            parts = [str(n) for n in counters[top:level + 1]]
            if appendix:
                parts[0] = _letter(counters[top])
            number = ".".join(parts)
            label = f"{number} {label}".strip()
        out.append(Heading(m.start(), label, level, number, title,
                           written(short) if short else "", group[1]))
    return out


def letters(n: int) -> str:
    """1 -> a, 2 -> b, ..., 27 -> aa, as LaTeX's \\alph and biblatex's
    extra letters count."""
    s = ""
    while n > 0:
        n, r = divmod(n - 1, 26)
        s = chr(ord("a") + r) + s
    return s


def _letter(n: int) -> str:
    return letters(n).upper() or "0"


def section_at(heads: list[Heading], pos: int) -> str:
    i = bisect.bisect_right(heads, pos, key=lambda h: h.pos)
    return heads[i - 1].label if i else "Front matter"


def word_estimate(text: str) -> int:
    """Rough number of words in LaTeX text (for summaries, not the count)."""
    text = re.sub(r"\\\\|\\[A-Za-z@]+", " ", text)  # line breaks and macros
    text = re.sub(r"\$[^$]*\$", " ", text)
    return len(re.findall(r"[A-Za-z0-9]+(?:['’-][A-Za-z0-9]+)*", text))
