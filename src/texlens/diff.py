"""Build a PDF of the document with its changes since a git commit in red.

`build()` exports two versions of the document from git, a base commit and
HEAD, into a temporary directory, without touching the working tree. The
document may read files from several repositories (for example, a paper kept
in a repository of its own and included in a larger document): the
repository where the base commit is found is taken at that commit, and every
other one at its last commit not newer than it.

In both versions, the text of the body is cleaned the way LaTeX reads it:
comments and hidden environments are removed, and switches such as \\ifdraft
are resolved to the values that the preamble sets, so only text that reaches
the PDF is compared. Each file is split into paragraphs and environments,
which are aligned (also across files, so that moved text is marked only
where it was edited) and compared with latexdiff. The new version is then
compiled with the marked files in place.
"""

from __future__ import annotations

import datetime as dt
import difflib
import fnmatch
import functools
import io
import os
import re
import shutil
import subprocess
import tarfile
import tempfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from .config import CONFIG_NAME
from .source import (BEGIN_DOCUMENT, END_DOCUMENT, NOT_CONDITIONALS,
                     OPAQUE_ENVIRONMENTS, _display, split_comment)


class DiffError(Exception):
    pass


# Commands latexdiff may wrap in \DIFadd{...}, on top of its defaults and the
# macros that the preamble defines.
SAFE_CMDS = ["cref", "Cref", "ref", "eqref", "autoref", "pageref", "nameref",
             "SI", "si", "num", "SIrange", "numrange", "qty", "unit",
             "xspace", "ensuremath", "texttt", "textsf", "textsc",
             "textsuperscript", "textsubscript", "url", "href"]

TEX_PRIMITIVE_IFS = {
    "if", "ifcat", "ifx", "ifnum", "ifdim", "ifodd", "ifvmode", "ifhmode",
    "ifmmode", "ifinner", "ifvoid", "ifhbox", "ifvbox", "ifeof", "iftrue",
    "iffalse", "ifcase", "ifdefined", "ifcsname", "iffontchar", "ifincsname",
}

# Macros named \if... that take their branches as arguments instead of
# ending with \fi: those that texlens knows, and a few from other packages.
NON_CONDITIONALS = {"if" + name for name in NOT_CONDITIONALS} | {
    "ifpatchable", "ifpackageloaded", "ifclassloaded", "iflanguage",
    "ifdraft", "ifoptiondraft", "ifoptionfinal",
}

# Environments in which % is a character, not a comment.
VERBATIM_ENVIRONMENTS = set(OPAQUE_ENVIRONMENTS) | {"alltt"}

MARKUP = r"""
%% ---- texlens diff markup --------------------------------------------------
\RequirePackage{xcolor}
\definecolor{RevisionRed}{rgb}{0.85,0,0}
% Running heads may upper- or lowercase titles, colour names included.
\colorlet{REVISIONRED}{RevisionRed}\colorlet{revisionred}{RevisionRed}
\makeatletter
\DeclareRobustCommand{\DIFredlinks}{%
  \def\@citecolor{RevisionRed}\def\@linkcolor{RevisionRed}\def\@urlcolor{RevisionRed}}
% A wholly new paragraph, float, list, ... is switched to red as a unit (not
% grouped: it may contain definitions or \appendix that must stay global).
% Between paragraphs, the colour switch is a node on the vertical list; placed
% after the last skip it would hide that skip from \addvspace (doubling the
% space) and add a break point, so it goes before the skip, behind a \nobreak.
\newcommand{\DIF@vsafe}[1]{%
  \ifvmode
    \ifdim\lastskip=\z@
      #1\ifnum\lastpenalty=\z@\else\nobreak\fi
    \else
      \skip@\lastskip\vskip-\skip@#1\nobreak\vskip\skip@
    \fi
  \else#1\fi}
% Runs nest: a new file \input from inside a new block has its own run, whose
% end must not turn the rest of the outer run black.
\newcount\DIF@depth
\newcommand{\DIFblockbegin}{%
  \ifnum\DIF@depth=\z@
    \let\DIFsaved@cite\@citecolor\let\DIFsaved@link\@linkcolor\let\DIFsaved@url\@urlcolor
    \DIF@vsafe{\color{RevisionRed}}\DIFredlinks
  \fi
  \global\advance\DIF@depth\@ne}
\newcommand{\DIFblockend}{%
  \global\advance\DIF@depth\m@ne
  \ifnum\DIF@depth=\z@
    \DIF@vsafe{\normalcolor}%
    \let\@citecolor\DIFsaved@cite\let\@linkcolor\DIFsaved@link\let\@urlcolor\DIFsaved@url
  \fi}
\DeclareRobustCommand{\DIFblockred}{\color{RevisionRed}\DIFredlinks}
% \DIFfnred\footnote{...}: a new footnote, with its mark in the text and its
% number at the bottom of the page in red too.
\newif\ifDIF@redfn
\DeclareRobustCommand{\DIFfnred}{\global\DIF@redfntrue}
\AtBeginDocument{%
  \let\DIF@makefnmark\@makefnmark
  \def\@makefnmark{\ifDIF@redfn{\color{RevisionRed}\DIFredlinks\DIF@makefnmark}%
    \else\DIF@makefnmark\fi}%
  \let\DIF@makefntext\@makefntext
  \long\def\@makefntext#1{\DIF@makefntext{#1}\global\DIF@redfnfalse}}
\makeatother
\providecommand{\DIFadd}[1]{{\protect\color{RevisionRed}\protect\DIFredlinks #1}}
%(delcmd)s
\providecommand{\pdfstringdefDisableCommands}[1]{}
\pdfstringdefDisableCommands{%
  \def\DIFadd#1{#1}\def\DIFdel#1{}\def\DIFaddFL#1{#1}\def\DIFdelFL#1{}%
  \def\DIFblockred{}\def\DIFfnred{}%
  \let\DIFaddbegin\relax\let\DIFaddend\relax\let\DIFdelbegin\relax\let\DIFdelend\relax
  \let\DIFaddbeginFL\relax\let\DIFaddendFL\relax\let\DIFdelbeginFL\relax\let\DIFdelendFL\relax}
%% ---------------------------------------------------------------------------
"""
DEL_SHOW = r"""\providecommand{\DIFdel}[1]{{\protect\color{RevisionRed}\sout{#1}}}
% Struck text directly followed by its replacement gets a small gap, so that
% "fast," -> "quick," does not print as one red word.  Not in floats: the
% look-ahead must not precede \multicolumn or \cmidrule in a table cell.
\makeatletter
\DeclareRobustCommand{\DIFdelend}{\@ifnextchar\DIFaddbegin{\ifhmode\hspace{0.25em}\fi}{}}
\makeatother"""
DEL_HIDE = r"\providecommand{\DIFdel}[1]{}"


# --------------------------------------------------------------------------
# Git


def _run_git(repo, *args) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(repo), *args],
                          capture_output=True, text=True)


def _git(repo, *args) -> str:
    r = _run_git(repo, *args)
    if r.returncode:
        raise DiffError(f"git {' '.join(args)} failed in {repo}: "
                        f"{r.stderr.strip()}")
    return r.stdout


def _commit(repo, rev: str) -> str | None:
    r = _run_git(repo, "rev-parse", "--verify", "--quiet", f"{rev}^{{commit}}")
    return r.stdout.strip() if r.returncode == 0 else None


def repo_root(directory: Path) -> Path | None:
    """The root of the git repository that contains `directory`, or None."""
    r = _run_git(directory, "rev-parse", "--show-toplevel")
    return Path(r.stdout.strip()).resolve() if r.returncode == 0 else None


def _export(repo: Path, sha: str, dest: Path, paths=()):
    """Write the files of `repo` at commit `sha` (only `paths`, if given)."""
    dest.mkdir(parents=True, exist_ok=True)
    r = subprocess.run(["git", "-C", str(repo), "archive", sha, "--", *paths],
                       capture_output=True)
    if r.returncode:
        raise DiffError(f"git archive failed in {repo}: "
                        f"{r.stderr.decode(errors='replace').strip()}")
    with tarfile.open(fileobj=io.BytesIO(r.stdout)) as archive:
        if hasattr(tarfile, "data_filter"):
            archive.extractall(dest, filter="data")
        else:  # Python versions without extraction filters
            archive.extractall(dest)


# --------------------------------------------------------------------------
# Reading files and cleaning their text


def read_text(path: Path) -> tuple[str, str]:
    """The text of a file and its encoding (UTF-8, or else Latin-1), so that
    a marked file can be written back the way LaTeX expects to read it."""
    data = path.read_bytes()
    try:
        return data.decode("utf-8"), "utf-8"
    except UnicodeDecodeError:
        return data.decode("latin-1"), "latin-1"


_VERBATIM_BEGIN = re.compile(r"\\begin\s*\{(" + "|".join(
    re.escape(e) for e in sorted(VERBATIM_ENVIRONMENTS)) + r")\}")
_VERBATIM_END = {e: re.compile(r"\\end\s*\{" + re.escape(e) + r"\}")
                 for e in VERBATIM_ENVIRONMENTS}


def strip_comments(text: str, mask: bool = False) -> str:
    """Drop TeX comments without changing what TeX typesets.

    A line that is only a comment disappears with its newline (TeX ignores
    it entirely); a trailing comment keeps its '%' so the end-of-line space
    stays suppressed. Verbatim environments, \\verb, \\url and the like keep
    their '%'. With `mask`, the lines inside verbatim environments are
    blanked out, as there an \\input is not an include.
    """
    out, verbatim_end = [], None
    for line in text.splitlines(keepends=True):
        if verbatim_end:
            if verbatim_end.search(line):
                verbatim_end = None
            out.append(("\n" if line.endswith("\n") else "") if mask else line)
            continue
        begin = _VERBATIM_BEGIN.search(line)
        code, comment = split_comment(line[:begin.start()] if begin else line)
        if not comment:
            out.append(line)
            end = begin and _VERBATIM_END[begin.group(1)]
            if end and not end.search(line, begin.end()):
                verbatim_end = end
        elif code.strip():
            out.append(code + "%\n")
    return "".join(out)


def _hidden_environments(names) -> re.Pattern | None:
    """Environments such as `comment`, from a line with \\begin{name} to a
    line with \\end{name}."""
    if not names:
        return None
    alternatives = "|".join(re.escape(n) for n in names)
    return re.compile(r"^[ \t]*\\begin\s*\{(" + alternatives + r")\}.*?"
                      r"^[ \t]*\\end\s*\{\1\}[^\n]*(?:\n|\Z)", re.M | re.S)


def _clean(text: str, hidden=None, mask: bool = False) -> str:
    """`text` without hidden environments and comments (see strip_comments),
    and with "\\if 0", the usual idiom for hiding a block, as \\iffalse."""
    if hidden is not None:
        text = hidden.sub("", text)
    return re.sub(r"\\if\s*0(?=\s)", r"\\iffalse", strip_comments(text, mask))


IF_TOKEN = re.compile(r"\\(newif\s*\\if[A-Za-z@]+|if[A-Za-z@]*|else|fi|or)"
                      r"(?![A-Za-z@])")
_BLANKS = re.compile(r"[ \t]*")


def resolve_switches(text: str, values: dict[str, bool]) -> str:
    """Keep only the active branch of \\if<switch>...\\else...\\fi for the
    switches in `values` (names without "if"), and for \\iftrue and \\iffalse.

    Other conditionals (\\ifx, \\ifmmode, \\ifxetex, ...) are left alone but
    tracked, so that their \\else and \\fi are not mistaken for ours. Macros
    named \\if... that take arguments, such as \\iff or \\ifthenelse{...}, are
    not conditionals. Raises ValueError if the conditionals do not balance.
    """
    values = {"true": True, "false": False, **values}
    out, stack, pos, opened = [], [], 0, set()
    # stack items: [value, or None if not ours; in the \else branch; name]

    def emitting():
        return all(v is None or v != in_else for v, in_else, _ in stack)

    def line_has_text():
        for chunk in reversed(out):
            tail = chunk[chunk.rfind("\n") + 1:]
            if tail.strip():
                return True
            if "\n" in chunk:
                return False
        return False

    for m in IF_TOKEN.finditer(text):
        tok, end = m.group(1), m.end()
        if tok.startswith("newif"):
            continue
        if tok.startswith("if"):
            ours = tok[2:] in values
            if (not ours and tok not in TEX_PRIMITIVE_IFS
                    and (tok in NON_CONDITIONALS
                         or text[end:end + 80].lstrip()[:1] in ("{", "["))):
                continue  # a macro with arguments
        else:
            ours = bool(stack) and stack[-1][0] is not None
        # A token that is not ours only changes frames of other conditionals,
        # which never change emitting(): it goes out with the text around it.
        if ours and emitting():
            out.append(text[pos:m.start()])
        if tok.startswith("if"):
            stack.append([values[tok[2:]] if ours else None, False, tok])
            opened.add(tok)
        elif stack:
            if tok == "fi":
                stack.pop()
            else:
                stack[-1][1] = True
        if not ours:
            continue
        # TeX skips the blanks and the end of line after a control word. A
        # switch alone on its line goes with its line; after text on the line,
        # a '%' keeps that line's break (and any blank line after it) intact.
        end = _BLANKS.match(text, end).end()
        if text.startswith("\n", end):
            if emitting() and line_has_text():
                out.append("%")
            else:
                end += 1
        pos = end
    if emitting():
        out.append(text[pos:])
    if stack:
        suspects = sorted(t for t in opened if t[2:] not in values
                          and t not in TEX_PRIMITIVE_IFS)
        hint = (" If " + " or ".join("\\" + t for t in suspects) + " is a "
                "macro rather than a TeX conditional, it is not one texlens "
                "knows; please report it." if suspects else "")
        raise ValueError("conditionals do not balance (\\" + ", \\".join(
            f[2] for f in stack) + " never closed)." + hint)
    return "".join(out)


def normalise(text: str, values: dict[str, bool], hidden=None) -> str:
    """The text as LaTeX reads it: without comments, hidden environments,
    and the hidden branches of the switches in `values`."""
    return resolve_switches(_clean(text, hidden), values)


def switch_values(preamble: str) -> dict[str, bool]:
    """Values of \\newif switches at \\begin{document}, from the preamble
    (with its \\input files expanded in place)."""
    values = {}
    for m in re.finditer(r"\\newif\s*\\if([A-Za-z@]+)"
                         r"|\\let\s*\\if([A-Za-z@]+)\s*=?\s*\\if(true|false)"
                         r"(?![A-Za-z@])"
                         r"|\\([A-Za-z@]+?)(true|false)(?![A-Za-z@])",
                         preamble):
        if m.group(1):
            values.setdefault(m.group(1), False)
        elif m.group(2):
            values[m.group(2)] = m.group(3) == "true"
        elif m.group(4) in values:
            values[m.group(4)] = m.group(5) == "true"
    return values


def _find_code(pattern: re.Pattern, text: str) -> tuple[int, int] | None:
    """Span of the first match of `pattern` outside comments."""
    offset = 0
    for line in text.splitlines(keepends=True):
        m = pattern.search(split_comment(line)[0])
        if m:
            return offset + m.start(), offset + m.end()
        offset += len(line)
    return None


def split_document(text: str) -> tuple[str, str, str, str]:
    """(preamble, \\begin{document}, body, end): the parts of a file around
    its body. The end runs from \\end{document} to the end of the file. A
    file without them, such as a chapter, is all body."""
    b0, b1 = _find_code(BEGIN_DOCUMENT, text) or (0, 0)
    rest = text[b1:]
    end, _ = _find_code(END_DOCUMENT, rest) or (len(rest), 0)
    return text[:b0], text[b0:b1], rest[:end], rest[end:]


# --------------------------------------------------------------------------
# Following the document from its main file

def _arg(name: str) -> str:
    # A path argument, possibly with "\macro{}" in it.
    return r"\{(?P<" + name + r">(?:[^{}]|\{\})*)\}"


INCLUDE = re.compile(
    r"\\(?P<cmd>input|include|subfile)(?![A-Za-z@])\s*" + _arg("path")
    + r"|\\input\s+(?P<bare>[^\s{}\\%]+)"
    + r"|\\(?P<sub>sub)?(?:import|inputfrom|includefrom)\s*" + _arg("dir")
    + r"\s*" + _arg("file"))
# Argument-less macro definitions, e.g. \newcommand{\paperroot}{../paper}.
SIMPLE_MACRO = re.compile(
    r"\\(?:(new|renew|provide)command\*?\s*\{?\\([A-Za-z@]+)\}?"
    r"|[gex]?def\s*\\([A-Za-z@]+))\s*\{([^{}]*)\}")


@functools.cache
def tex_finds(name: str) -> bool:
    """Whether TeX would find `name` in its own tree (e.g. glyphtounicode)."""
    if not shutil.which("kpsewhich"):
        return False
    names = [name] if Path(name).suffix else [name + ".tex", name]
    return bool(subprocess.run(["kpsewhich", *names], capture_output=True,
                               text=True).stdout.strip())


@dataclass
class Walk:
    """What the main file includes, followed as LaTeX would."""
    preamble: str = ""  # with its \input files expanded in place
    # Files included after \begin{document}, every file read, includes not
    # found, includes of a file that is still open (a loop), and the
    # directories of includes such as \input{dir/#1}.
    body: list[Path] = field(default_factory=list)
    files: list[Path] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)
    loops: list[str] = field(default_factory=list)
    macro_dirs: list[Path] = field(default_factory=list)


def walk(main: Path, values=None, hidden=None) -> Walk:
    """Follow \\input, \\include, \\subfile, \\import and the like from
    `main`, in typesetting order.

    Paths may use argument-less macros such as \\paperroot. Inside an
    \\import'ed file, paths are relative to the import directory first, as
    with the import package. Branches hidden by \\iffalse, "\\if 0", a switch
    in `values`, or a hidden environment are not followed.
    """
    root = main.parent.resolve()
    macros: dict[str, str] = {}
    result, preamble, in_preamble, reading = Walk(), [], True, []

    def expand(arg: str) -> str:
        # A control word ends at the first non-letter; TeX drops the spaces
        # after it, and "{}" is the usual way to end one explicitly.
        for _ in range(5):
            new = re.sub(r"\\([A-Za-z@]+)(?:\{\}|[ \t]*)",
                         lambda m: macros.get(m.group(1), m.group(0)), arg)
            if new == arg:
                break
            arg = new
        return arg.strip()

    def locate(arg: str, base: Path, tex_only=False) -> Path | None:
        for directory in (base, root):
            path = directory / expand(arg)
            names = [path.parent / (path.name + ".tex")]
            if not tex_only:
                names.append(path)
            for candidate in names:
                if candidate.is_file():
                    return candidate.resolve()
        return None

    def before(chunk: str):
        nonlocal in_preamble
        if in_preamble:
            for kind, name1, name2, value in SIMPLE_MACRO.findall(chunk):
                if kind == "provide":
                    macros.setdefault(name1, value)
                else:
                    macros[name1 or name2] = value
            head, sep, _ = chunk.partition("\\begin{document}")
            preamble.append(head)
            in_preamble = not sep

    def visit(path: Path, base: Path):
        if path not in result.files:
            result.files.append(path)
        reading.append(path)
        text = _clean(read_text(path)[0], hidden, mask=True)
        try:
            text = resolve_switches(text, values or {})
        except ValueError:
            pass  # reported when the file is compared
        pos = 0
        for m in INCLUDE.finditer(text):
            before(text[pos:m.start()])
            pos = m.end()
            if "#" in m.group(0):
                # Inside a macro definition: no fixed file to follow, but the
                # directory is worth a look (see _unreached).
                arg = m.group("path") or m.group("file") or ""
                prefix = arg.split("#")[0]
                result.macro_dirs.append((base / expand(prefix)).resolve()
                                         if "/" in prefix else base)
                continue
            if m.group("dir") is not None:
                new_base = ((base if m.group("sub") else root)
                            / expand(m.group("dir"))).resolve()
                name = m.group("file")
                target = locate(name, new_base)
            else:
                name = m.group("path") if m.group("cmd") else m.group("bare")
                new_base = base
                target = locate(name, base,
                                tex_only=m.group("cmd") == "include")
            if target in reading:
                # LaTeX would never finish, unless the file stops itself
                # with \endinput, as include guards do: follow it once.
                result.loops.append(f"{_display(path, root)}: {m.group(0)}")
            elif target:
                if not in_preamble and target not in result.body:
                    result.body.append(target)
                visit(target, new_base)
            elif not tex_finds(expand(name)):
                result.missing.append(f"{_display(path, root)}: {m.group(0)}")
        before(text[pos:])
        reading.pop()

    visit(main.resolve(), root)
    result.preamble = "".join(preamble)
    return result


# --------------------------------------------------------------------------
# Comparing
#
# latexdiff on a whole, heavily rewritten file matches stray words across
# paragraphs and floats, leaving deleted paragraph breaks inside new captions
# and the like, which does not compile. So files are first split into blocks
# (paragraphs; a top-level environment such as a float, list or proof is one
# block), blocks are aligned, and latexdiff only sees one old block against
# the new block it was paired with. A new block with no counterpart is marked
# as wholly added.

BEGIN_END = re.compile(r"\\(begin|end)\s*\{([^}]+)\}")


def split_blocks(text: str) -> list[str]:
    blocks, cur, depth = [], [], 0
    for line in text.splitlines():
        if not line.strip() and depth == 0:
            if cur:
                blocks.append("\n".join(cur))
                cur = []
            continue
        cur.append(line)
        for kind, env in BEGIN_END.findall(line):
            if env != "document":
                depth = max(0, depth + (1 if kind == "begin" else -1))
    if cur:
        blocks.append("\n".join(cur))
    return blocks


# Syntax latexdiff cannot parse is turned into an opaque command it leaves
# alone (unknown commands are never wrapped in \DIFadd), and turned back
# afterwards.
def protect(text: str) -> str:
    return re.sub(r"\\cmidrule\s*\(([^)]*)\)", r"\\DIFPROTcmidrule{\1}", text)


def unprotect(text: str) -> str:
    return re.sub(r"\\DIFPROTcmidrule\{([^}]*)\}", r"\\cmidrule(\1)", text)


DEL_REGION = re.compile(r"\\DIFdelbegin(FL)?\b.*?\\DIFdelend(FL)?[ \t]*", re.S)


def braces_balanced(text: str) -> bool:
    depth = 0
    for line in text.splitlines():
        line = re.sub(r"(?<!\\)(?:\\\\)*%.*", "", line)
        for c in re.sub(r"\\[{}]", "", line):
            depth += c == "{"
            depth -= c == "}"
            if depth < 0:
                return False
    return depth == 0


def drop_deletions(text: str) -> str:
    """Remove deleted material outright.

    latexdiff keeps the commands around deleted text (\\footnote{\\DIFdel{..}},
    \\subsection{\\DIFdel{..}}) so it can be shown struck through; hiding only
    the \\DIFdel text would still typeset empty footnote marks and headings.
    """
    return DEL_REGION.sub(
        lambda m: "" if braces_balanced(m.group(0)) else m.group(0), text)


CAPTION = re.compile(r"(\\(?:caption|footnote)\*?(?:\[[^\]]*\])?\{)")
FLOAT_START = re.compile(
    r"(\\begin\{(?:figure|table|algorithm)\*?\}(?:\[[^\]]*\])?)")
FOOTNOTE = re.compile(r"\\footnote(?![A-Za-z@])")
_SECTIONING = (r"\\(?:part|chapter|section|subsection|subsubsection"
               r"|paragraph|subparagraph)\*?")
HEADING_SHORT = re.compile(r"(" + _SECTIONING + r"\[)")
HEADING = re.compile(r"(" + _SECTIONING + r"(?:\[[^\]]*\])?\{)")


def mark_new_block(block: str) -> str:
    """Typeset a block with no old counterpart entirely in red.

    Floats, captions and footnotes reset the colour, so they are switched
    again inside; heading titles too, so that their entries in the contents
    are red.
    """
    block = FLOAT_START.sub(r"\1\\DIFblockred{}", block)
    block = CAPTION.sub(r"\1\\DIFblockred{}", block)
    block = FOOTNOTE.sub(r"\\DIFfnred\\footnote", block)
    block = HEADING_SHORT.sub(r"\1\\DIFblockred{}", block)
    block = HEADING.sub(r"\1\\DIFblockred{}", block)
    # The '%' keeps a space out of the end of a paragraph, but nothing may
    # follow \end{Verbatim} (fancyvrb, minted) on its line; after any
    # \end{...} the end of line is harmless anyway.
    if re.search(r"\\end\s*\{[^}]*\}\s*$", block):
        return "\\DIFblockbegin{}" + block + "\n\\DIFblockend{}"
    return "\\DIFblockbegin{}" + block + "%\n\\DIFblockend{}"


ADD_REGION = re.compile(r"\\DIFaddbegin(FL)?\b.*?\\DIFaddend(FL)?", re.S)
THEOREMS = (r"proof|theorem|lemma|corollary|proposition|definition"
            r"|assumption|remark|claim|example")
ENV_TITLE = re.compile(r"(\\begin\{(?:" + THEOREMS + r")\*?\}\[)([^\[\]]*)\]")

# latexdiff boxes citations (and, with --append-mboxsafecmd, references) so
# that ulem can underline or strike them; a break point follows the box.
# Added text is coloured without ulem here, so the box would only change the
# line breaking: unbox it.
ULEM_BOX = re.compile(r"\\mbox\{%DIFAUXCMD\n(.*?)\}\\hskip0pt%DIFAUXCMD\n?",
                      re.S)


def fix_added_regions(text: str) -> str:
    """Colour what latexdiff leaves black in added material: the title of a
    new \\begin{proof}[Title], and the mark and number of a new footnote.
    Keep the line breaking of the unmarked text."""
    def fix(m):
        region = ULEM_BOX.sub(r"\1", m.group(0))
        region = ENV_TITLE.sub(r"\1\\DIFadd{\2}]", region)
        return FOOTNOTE.sub(r"\\DIFfnred\\footnote", region)
    return ADD_REGION.sub(fix, text)


def block_key(block: str) -> str:
    return " ".join(block.split())


def words(block: str) -> list[str]:
    return re.findall(r"\\?[A-Za-z0-9]+|[^\sA-Za-z0-9]", block)


def similarity(a: str, b: str) -> float:
    return difflib.SequenceMatcher(None, words(a), words(b),
                                   autojunk=False).ratio()


def coverage(part: str, other: str) -> float:
    """Share of the words of `part` found, in order, in `other`."""
    wp = re.findall(r"[A-Za-z]{2,}", part)
    wo = re.findall(r"[A-Za-z]{2,}", other)
    if not wp:
        return 0.0
    sm = difflib.SequenceMatcher(None, wp, wo, autojunk=False)
    return sum(b.size for b in sm.get_matching_blocks()) / len(wp)


PAIR_THRESHOLD = 0.3  # word similarity for "the same paragraph, edited"
MOVE_THRESHOLD = 0.5  # stricter, for a paragraph that also moved
GROW_COVERAGE = 0.6   # share of a split-off half found in the other side


def _best_match(block: str, candidates, threshold: float):
    """The key of the candidate (key, words) whose words are the most similar
    to those of `block`, if more similar than `threshold`; the first one
    among equals."""
    sm = difflib.SequenceMatcher(None, autojunk=False)
    sm.set_seq2(words(block))
    best, best_key = threshold, None
    for key, candidate in candidates:
        sm.set_seq1(candidate)
        # The quick ratios are upper bounds of the ratio.
        if (sm.real_quick_ratio() > best and sm.quick_ratio() > best
                and (r := sm.ratio()) > best):
            best, best_key = r, key
    return best_key


def pair(olds: list[str], news: list[str]) -> dict[int, int]:
    """Order-preserving pairing of edited blocks inside a replaced run."""
    old_words = [words(b) for b in olds]
    pairs, start = {}, 0
    for j, nb in enumerate(news):
        candidates = ((i, old_words[i]) for i in range(start, len(olds)))
        i = _best_match(nb, candidates, PAIR_THRESHOLD)
        if i is not None:
            pairs[j], start = i, i + 1
    return pairs


def grow(olds: list[str], news: list[str], pairs: dict[int, int]):
    """Extend paired blocks over adjacent unpaired paragraphs.

    A paragraph split in two pairs its first half; the second half joins the
    group if it is mostly text of the old paragraph and brings the group
    closer to it (and likewise for two paragraphs merged into one), so only
    real edits get marked. Environments (floats, lists, ...) are never
    grouped.
    """
    groups = [[[i], [j]] for j, i in sorted(pairs.items())]
    sides, used = (olds, news), (set(pairs.values()), set(pairs))

    def plain(block):
        return "\\begin{" not in block

    def joined(side, idx):
        return "\n\n".join(sides[side][k] for k in idx)

    grown = True
    while grown:
        grown = False
        for g in groups:
            if not all(plain(sides[s][k]) for s in (0, 1) for k in g[s]):
                continue
            score = similarity(joined(0, g[0]), joined(1, g[1]))
            for side, k in ((0, g[0][0] - 1), (0, g[0][-1] + 1),
                            (1, g[1][0] - 1), (1, g[1][-1] + 1)):
                blocks = sides[side]
                if (not 0 <= k < len(blocks) or k in used[side]
                        or not plain(blocks[k])):
                    continue
                if coverage(blocks[k], joined(1 - side, g[1 - side])) \
                        < GROW_COVERAGE:
                    continue  # a new paragraph sharing a few words
                trial = list(g)
                trial[side] = sorted(g[side] + [k])
                s = similarity(joined(0, trial[0]), joined(1, trial[1]))
                if s > score:
                    g[:] = trial
                    used[side].add(k)
                    score, grown = s, True
    return groups


def plan(old_text: str, new_text: str) -> list[list]:
    """Align the blocks of one file.

    Returns jobs [kind, old block, new block] in output order, kind being
    same / diff (edited block) / new (no counterpart here) / del.
    """
    old, new = split_blocks(old_text), split_blocks(new_text)
    sm = difflib.SequenceMatcher(None, [block_key(b) for b in old],
                                 [block_key(b) for b in new], autojunk=False)
    jobs = []
    for op, i1, i2, j1, j2 in sm.get_opcodes():
        if op == "equal":
            jobs += [["same", None, b] for b in new[j1:j2]]
            continue
        olds, news = old[i1:i2], new[j1:j2]
        groups = {min(g[1]): g for g in grow(olds, news, pair(olds, news))}
        next_old, skip = 0, set()
        for j, nb in enumerate(news):
            if j in skip:
                continue
            if j in groups:
                gi, gj = groups[j]
                jobs += [["del", ob, None] for ob in olds[next_old:gi[0]]]
                jobs.append(["diff", "\n\n".join(olds[i] for i in gi),
                             "\n\n".join(news[k] for k in gj)])
                next_old, skip = gi[-1] + 1, skip | set(gj)
            else:
                jobs.append(["new", None, nb])
        jobs += [["del", ob, None] for ob in olds[next_old:]]
    return jobs


def resolve_moves(plans: list[list], removed_blocks: list[str]):
    """Match blocks that are new in their file against blocks removed
    anywhere.

    Text moved between or within files (a section split out into its own
    file, a paragraph moved) is then marked only where it was also edited.
    """
    pool = [j for jobs in plans for j in jobs if j[0] == "del"]
    pool += [["del", ob, None] for ob in removed_blocks]
    by_key: dict[str, list] = {}
    for p in pool:
        by_key.setdefault(block_key(p[1]), []).append(p)
    fresh = [j for jobs in plans for j in jobs if j[0] == "new"]
    for j in fresh:
        for p in by_key.get(block_key(j[2]), []):
            if p[0] == "del":
                p[0], j[0] = "moved", "same"
                break
    pool_words = [(p, words(p[1])) for p in pool if p[0] == "del"]
    for j in fresh:
        if j[0] == "new":
            p = _best_match(j[2], ((p, w) for p, w in pool_words
                                   if p[0] == "del"), MOVE_THRESHOLD)
            if p is not None:
                p[0] = "moved"
                j[0], j[1] = "diff", p[1]


def _run_latexdiff(options: list[str], old: str, new: str, tmp: Path):
    """Run latexdiff on two texts, written to a new directory in `tmp`."""
    tmp.mkdir(parents=True, exist_ok=True)
    d = Path(tempfile.mkdtemp(dir=tmp))
    (d / "a.tex").write_text(old + "\n", encoding="utf-8")
    (d / "b.tex").write_text(new + "\n", encoding="utf-8")
    return subprocess.run(["latexdiff", *options, str(d / "a.tex"),
                           str(d / "b.tex")], capture_output=True, text=True,
                          encoding="utf-8", errors="replace")


class BlockDiff:
    """Marks the blocks of a plan with latexdiff."""

    def __init__(self, options: list[str], tmp: Path, show_deletions: bool):
        self.options, self.tmp, self.show_deletions = (options, tmp,
                                                       show_deletions)

    def latexdiff(self, old: str, new: str) -> str:
        r = _run_latexdiff(self.options, protect(old), protect(new), self.tmp)
        if r.returncode:
            raise DiffError(f"latexdiff failed on this text:\n{new}\n"
                            f"{r.stderr.strip()}")
        out = fix_added_regions(r.stdout.rstrip("\n"))
        if not self.show_deletions:
            out = drop_deletions(out)
        return unprotect(out)

    def render(self, jobs: list[list], pool) -> list:
        """Submit the marking of one file's blocks to `pool`; returns the
        futures of its pieces, in order."""
        merged = []  # consecutive new blocks are coloured as one run
        for kind, ob, nb in jobs:
            if kind == "moved" or kind == "del" and not self.show_deletions:
                continue
            if kind == "new" and merged and merged[-1][0] == "new":
                merged[-1][2] += "\n\n" + nb
            else:
                merged.append([kind, ob, nb])
        return [pool.submit(self._mark, *job) for job in merged]

    def _mark(self, kind: str, old: str | None, new: str | None) -> str:
        if kind == "same":
            return new
        if kind == "new":
            return mark_new_block(new)
        return self.latexdiff(old, new or "")  # edited, or deleted


def preamble_macros(preamble: str) -> set[str]:
    return set(re.findall(r"\\(?:re)?newcommand\*?\s*\{?\\([A-Za-z]+)",
                          preamble))


def latexdiff_options(preamble: str, show_deletions: bool) -> list[str]:
    safe = sorted(set(SAFE_CMDS) | preamble_macros(preamble))
    options = ["--type=UNDERLINE", "--graphics-markup=none", "--allow-spaces",
               "--encoding=utf8", "--append-safecmd=" + ",".join(safe),
               "--append-textcmd=Comment",
               # Drawings are replaced whole, never marked inside.
               r"--config=PICTUREENV=(?:picture|DIFnomarkup|tikzpicture"
               r"|pgfpicture)[\w\d*@]*"]
    if show_deletions:
        # Boxed inside struck-through deletions, which ulem cannot break.
        options.append("--append-mboxsafecmd=" + ",".join(
            c for c in safe if not c.startswith("text")))
    return options


def latexdiff_preamble(options: list[str], tmp: Path) -> str:
    """The definitions latexdiff adds to a preamble, for these options."""
    document = ("\\documentclass{article}\n\\begin{document}\n%s\n"
                "\\end{document}")
    r = _run_latexdiff(options, document % "old", document % "new", tmp)
    m = re.search(r"%DIF PREAMBLE EXTENSION ADDED BY LATEXDIFF.*?"
                  r"%DIF END PREAMBLE EXTENSION[^\n]*\n", r.stdout, re.S)
    if r.returncode or m is None:
        raise DiffError(f"latexdiff failed: {r.stderr.strip()}")
    return m.group(0)


# --------------------------------------------------------------------------
# Putting it together


@dataclass
class _File:
    """A file split by split_document(). Only the body is compared, cleaned;
    the other parts never reach latexdiff."""
    preamble: str
    opening: str
    body: str      # cleaned, for comparing
    end: str
    raw_body: str  # as written, for a file without changes
    encoding: str

    def text(self, body: str, markup: str = "") -> str:
        opening = self.opening + "\n" if self.opening else ""
        return self.preamble + markup + opening + body + self.end


@dataclass
class _Version:
    tree: Path
    main: Path
    walk: Walk
    files: dict[str, _File] = field(default_factory=dict)  # the main one first

    @property
    def included(self) -> list[str]:
        """The files included in the body, relative to `tree`."""
        return list(self.files)[1:]


@dataclass
class Result:
    warnings: list[str]
    build_dir: Path | None = None


def _matches(path: str, patterns) -> bool:
    return any(fnmatch.fnmatchcase(path, p) for p in patterns)


def _scan(main: Path, cfg):
    """Follow the document twice: first for the preamble, which sets the
    switches, then with the switches, to skip the hidden branches. Returns
    that walk, the switches, and the hidden environments' pattern."""
    hidden = _hidden_environments(cfg.hidden_environments)
    values = switch_values(walk(main, hidden=hidden).preamble)
    values.update({name[2:]: False for name in cfg.false_ifs})
    values.update({name[2:]: True for name in cfg.true_ifs})
    return walk(main, values, hidden), values, hidden


def _check_tools():
    for tool in ("git", "latexdiff", "latexmk"):
        if not shutil.which(tool):
            source = "" if tool == "git" else (", which comes with TeX Live "
                                               "and MiKTeX")
            raise DiffError(f"{tool} not found; texlens diff needs "
                            f"{tool}{source}")


def _repositories(main: Path, files: list[Path], outside: set[Path]):
    """The repositories that the document reads from, the main file's first,
    each with the files read from it. Files in no repository go to
    `outside`."""
    root_of = functools.cache(repo_root)
    main_root = root_of(main.parent)
    if main_root is None:
        raise DiffError(f"{main.name} is not in a git repository")
    roots: dict[Path, list[Path]] = {main_root: []}
    for f in files:
        root = root_of(f.parent)
        if root is None:
            outside.add(f)
        else:
            roots.setdefault(root, []).append(f)
    return roots


def _choose_commits(roots, base: str, log):
    """The old and new commit of each repository: the base commit in the
    repository that has it, and in every other one, its last commit not
    newer than the base."""
    hits = {r: sha for r in roots if (sha := _commit(r, base))}
    if not hits:
        raise DiffError(f"{base}: no such commit in "
                        + ", ".join(r.name for r in roots))
    if len(hits) > 1:
        raise DiffError(f"{base} names a commit in several repositories ("
                        + ", ".join(r.name for r in hits) + "); give the "
                        "commit hash instead")
    base_root, base_sha = next(iter(hits.items()))
    when = int(_git(base_root, "log", "-1", "--format=%ct", base_sha))
    old, new = {}, {}
    for r in roots:
        new[r] = _commit(r, "HEAD")
        if new[r] is None:
            raise DiffError(f"{r} has no commits")
        old[r] = base_sha if r == base_root else _git(
            r, "rev-list", "-1", f"--before={when}", "HEAD").strip()
        if not old[r]:
            raise DiffError(f"{r.name} has no commit as old as {base}")
    for r in roots:
        old_line, new_line = (
            _git(r, "log", "-1", "--format=%h %ad %s", "--date=short",
                 sha).strip() for sha in (old[r], new[r]))
        log(f"repository {r.name}\n  {old_line}\n  -> {new_line}")
    return base_sha, when, old, new


def _paths_to_export(root: Path, files: list[Path], sha: str) -> list[str]:
    """For a repository other than the main file's: the top-level entries
    that hold the files the document reads (e.g. paper/ of a larger
    repository), if they exist at `sha`."""
    tops = sorted({f.relative_to(root).parts[0] for f in files})
    return [t for t in tops
            if _run_git(root, "cat-file", "-e", f"{sha}:{t}").returncode == 0]


def _read_version(tree: Path, main_rel: Path, cfg, label: str,
                  outside: set[Path]) -> _Version:
    main = tree / main_rel
    if not main.is_file():
        raise DiffError(f"{main_rel.name} does not exist in the {label} "
                        f"version")
    main = main.resolve()
    scanned, values, hidden = _scan(main, cfg)
    version = _Version(tree, main, scanned)
    for f in [main] + scanned.body:
        if not f.is_relative_to(tree):
            outside.add(f)
            continue
        rel = f.relative_to(tree).as_posix()
        shown = _display(f, main.parent)
        if f != main and (f.suffix != ".tex"
                          or _matches(shown, cfg.diff_unmarked)):
            continue
        text, encoding = read_text(f)
        preamble, opening, body, end = split_document(text)
        try:
            cleaned = normalise(body, values, hidden)
        except ValueError as e:
            raise DiffError(f"{label} version of {shown}: {e}")
        version.files[rel] = _File(preamble, opening, cleaned, end, body,
                                   encoding)
    return version


def _unreached(old: _Version, new: _Version, cfg) -> list[str]:
    """Changed .tex files next to the included ones that neither version
    includes: they may be loaded in a way texlens cannot follow, such as a
    macro that takes the file name, and then their changes are missing."""
    read = {f.relative_to(v.tree).as_posix() for v in (old, new)
            for f in v.walk.files if f.is_relative_to(v.tree)}
    dirs = {Path(rel).parent for rel in old.included + new.included}
    dirs |= {d.relative_to(v.tree) for v in (old, new)
             for d in v.walk.macro_dirs if d.is_relative_to(v.tree)}
    found = []
    for d in sorted(dirs):
        names = {p.name for v in (old, new)
                 for p in (v.tree / d).glob("*.tex")}
        for name in sorted(names):
            o, n = old.tree / d / name, new.tree / d / name
            shown = _display(n, new.main.parent)
            if ((d / name).as_posix() in read or not n.is_file()
                    or _matches(shown, cfg.diff_unmarked)
                    or _matches(shown, cfg.diff_not_in_document)):
                continue
            if (not o.is_file() or strip_comments(read_text(o)[0])
                    != strip_comments(read_text(n)[0])):
                found.append(shown)
    return found


def _compile(main: Path) -> tuple[Path | None, list[str], str]:
    """Run latexmk on `main`; returns the PDF (or None), the LaTeX errors,
    and the end of latexmk's output."""
    command = ["latexmk", "-interaction=nonstopmode", "-f", "-outdir=."]
    rc = [main.parent / name for name in ("latexmkrc", ".latexmkrc")]
    if not any(p.is_file() and "pdf_mode" in p.read_text(errors="replace")
               for p in rc):
        command.append("-pdf")  # unless the project chooses its engine
    r = subprocess.run(command + [main.name], cwd=main.parent,
                       capture_output=True, text=True, errors="replace")
    log = main.with_suffix(".log")
    errors = []
    if log.is_file():
        errors = [line for line in log.read_text(errors="replace").splitlines()
                  if line.startswith("!")]
    pdf = main.with_suffix(".pdf")
    return (pdf if pdf.is_file() else None), errors, r.stdout[-3000:]


def build(main: Path, base: str, cfg, *, show_deletions: bool = False,
          keep: bool = False, output: Path | None = None,
          log=print) -> Result:
    """Build the PDF of `main` at HEAD with its changes since `base` in red."""
    _check_tools()
    main = Path(main).resolve()
    warnings: list[str] = []
    outside: set[Path] = set()
    scanned = _scan(main, cfg)[0]
    roots = _repositories(main, scanned.files, outside)
    base_sha, when, old, new = _choose_commits(roots, base, log)
    stamp = dt.datetime.fromtimestamp(when).strftime("%d%m")
    output = Path(output or f"{main.stem}_revision_{base_sha[:8]}_{stamp}.pdf")
    if output.suffix.lower() != ".pdf" or output.resolve() in scanned.files:
        raise DiffError(f"{output}: the output must be a new .pdf file")

    top = Path(os.path.commonpath([str(r) for r in roots]))
    main_root = next(iter(roots))
    main_rel = main.relative_to(top)
    work = Path(tempfile.mkdtemp(prefix="texlens-diff-")).resolve()
    try:
        versions = []
        for label, commits in (("old", old), ("new", new)):
            for r, files in roots.items():
                paths = [] if r == main_root else _paths_to_export(
                    r, files, commits[r])
                if r == main_root or paths:
                    _export(r, commits[r], work / label / r.relative_to(top),
                            paths)
            versions.append(_read_version(work / label, main_rel, cfg, label,
                                          outside))
        old_v, new_v = versions
        for f in sorted(outside):
            warnings.append(f"{_display(f, main.parent)} is outside the git "
                            f"repositories, so its changes are not marked")
        for kind, message in (
                ("missing", "included file not found ({}), its changes are "
                            "not marked: {}"),
                ("loops", "include loop ({}), texlens follows it only once: "
                          "{}")):
            found: dict[str, list[str]] = {}
            for label, v in (("old", old_v), ("new", new_v)):
                for item in getattr(v.walk, kind):
                    found.setdefault(item, []).append(label)
            for item, labels in found.items():
                warnings.append(message.format(
                    " and ".join(labels) + " version", item))
        for shown in _unreached(old_v, new_v, cfg):
            warnings.append(
                f"{shown} changed, but neither version includes it, so its "
                f"changes are not marked. If the document loads it in a way "
                f"texlens cannot follow (e.g. through a macro), they are "
                f"missing; if it is not part of the document, add it to "
                f"[diff] not_in_document in {CONFIG_NAME}")

        main_key = main_rel.as_posix()
        main_file = new_v.files[main_key]
        if not main_file.opening:
            raise DiffError(f"no \\begin{{document}} in {main.name}")
        plans = {}
        for rel, f in new_v.files.items():
            old_body = old_v.files[rel].body if rel in old_v.files else ""
            if old_body != f.body:
                plans[rel] = plan(old_body, f.body)
        resolve_moves(list(plans.values()), [
            block for rel in set(old_v.included) - set(new_v.included)
            for block in split_blocks(old_v.files[rel].body)])

        options = latexdiff_options(new_v.walk.preamble, show_deletions)
        differ = BlockDiff(options, work / "fragments", show_deletions)
        bodies = {}
        # One pool for all latexdiff runs, so that files do not wait for each
        # other.
        with ThreadPoolExecutor(max_workers=os.cpu_count() or 4) as pool:
            pieces = {rel: differ.render(jobs, pool)
                      for rel, jobs in plans.items()}
            extension = pool.submit(latexdiff_preamble, options, work)
            for rel, futures in pieces.items():
                bodies[rel] = "\n\n".join(p.result() for p in futures) + "\n"
                if rel != main_key:
                    f = new_v.files[rel]
                    (new_v.tree / rel).write_bytes(
                        f.text(bodies[rel]).encode(f.encoding))
                log("  marked "
                    + _display(new_v.tree / rel, new_v.main.parent))
            log(f"{len(plans)} file{'' if len(plans) == 1 else 's'} with "
                f"changes")
            extension = extension.result()

        # The markup goes just before \begin{document}.
        markup = (MARKUP.replace("%(delcmd)s",
                                 DEL_SHOW if show_deletions else DEL_HIDE)
                  + extension)
        new_v.main.write_bytes(main_file.text(
            bodies.get(main_key, main_file.raw_body), markup)
            .encode(main_file.encoding))

        log("compiling ...")
        pdf, errors, tail = _compile(new_v.main)
        if pdf is None:
            raise DiffError("compilation failed:\n" + tail + "\n"
                            + "\n".join(errors[:20]))
        shutil.copyfile(pdf, output)
        log(f"wrote {output}")
        if errors:
            warnings.append(f"LaTeX reported {len(errors)} error"
                            f"{'' if len(errors) == 1 else 's'}, so parts of "
                            f"the PDF may be wrong (see --keep); first: "
                            + "; ".join(errors[:5]))
        return Result(warnings, work if keep else None)
    finally:
        if keep:
            log(f"build directory kept: {work}")
        else:
            shutil.rmtree(work, ignore_errors=True)
