"""Plain text from LaTeX: the abstract, to paste into a submission form, or
the whole document, chapter by chapter."""

from __future__ import annotations

import bisect
import datetime
import errno
import os
import re
import unicodedata
from dataclasses import dataclass, field, replace
from pathlib import Path

from .auxfile import References, newest_source, read_aux
from .config import Config, macro_spec
from .latex import (LEVELS, MACRO_NAME, definitions, find_calls, headings,
                    newtheorems, read_group, skip_spaces)
from .source import CodeText, Document, split_comment
from .words import BUILTIN_IGNORE

# Macros dropped with their arguments: name -> mandatory arguments.
DROPPED = {
    "label": 1, "index": 1, "glossary": 1, "vspace": 1, "addvspace": 1,
    "includegraphics": 1, "begin": 1, "end": 1, "color": 1, "pagecolor": 1,
    "phantom": 1, "hphantom": 1, "vphantom": 1, "footnotemark": 0,
    "todo": 1, "nocite": 1, "bibliography": 1, "bibliographystyle": 1,
    "pagebreak": 0, "newpage": 0, "clearpage": 0, "enlargethispage": 1,
    "hyphenation": 1, "setlength": 2, "addtolength": 2, "setcounter": 2,
}
# Dropped too, with a warning, because the text around them may need edits.
CITATIONS = {
    "cite": 1, "citep": 1, "citet": 1, "citealp": 1, "citealt": 1,
    "citeauthor": 1, "citeyear": 1, "citenum": 1, "parencite": 1,
    "textcite": 1, "autocite": 1, "footcite": 1,
}
FOOTNOTES = {"footnote": 1, "footnotetext": 1, "thanks": 1}
REFERENCES = {name: n for name, n in BUILTIN_IGNORE.items()
              if name not in ("ccsdesc", "received", "keywords")}
REFERENCES.update({"ref": 1, "pageref": 1, "vref": 1, "Vref": 1,
                   "vpageref": 1})

# Macros that print nothing.
SILENT = {
    "xspace", "noindent", "indent", "smallskip", "medskip", "bigskip",
    "nobreak", "relax", "ignorespaces", "unskip", "protect", "centering",
    "raggedright", "raggedleft", "item", "maketitle", "else", "fi",
    "normalfont", "rmfamily", "sffamily", "upshape", "mdseries", "tiny",
    "scriptsize", "footnotesize", "small", "normalsize", "large", "Large",
    "LARGE", "huge", "Huge", "selectfont", "leavevmode", "allowbreak",
    "frenchspacing", "nonfrenchspacing", "sloppy", "fussy",
}
# Macros that print a space.
SPACES = {"newline", "linebreak", "quad", "qquad", "enspace", "thinspace",
          "space", "nobreakspace", "hfill", "hspace"}
SYMBOLS = {
    "LaTeX": "LaTeX", "TeX": "TeX", "LaTeXe": "LaTeX2e", "ldots": "...",
    "dots": "...", "textellipsis": "...", "textendash": "–",
    "textemdash": "—", "textquoteleft": "‘", "textquoteright": "’",
    "textquotedblleft": "“", "textquotedblright": "”", "textbackslash": "\\",
    "textasciitilde": "~", "textasciicircum": "^", "textunderscore": "_",
    "textbar": "|", "textless": "<", "textgreater": ">", "textbullet": "•",
    "textperiodcentered": "·", "textdegree": "°", "degree": "°",
    "texttimes": "×", "textpm": "±", "textmu": "µ", "textonehalf": "½",
    "textregistered": "®", "texttrademark": "™", "copyright": "©",
    "textcopyright": "©", "textsection": "§", "S": "§", "P": "¶",
    "euro": "€", "texteuro": "€", "pounds": "£", "textdollar": "$",
    "ss": "ß", "o": "ø", "O": "Ø", "aa": "å", "AA": "Å", "ae": "æ",
    "AE": "Æ", "oe": "œ", "OE": "Œ", "l": "ł", "L": "Ł", "i": "ı", "j": "ȷ",
    "etal": "et al.", "ie": "i.e.,", "eg": "e.g.,",
}
# Formatting that a form may accept: texlens drops it and lists it in a
# warning. Each takes one argument, the text.
EMPHASIS = {"emph", "textit", "textbf", "textsl", "texttt", "textsc",
            "underline", "uline", "textsuperscript", "textsubscript"}
# The same as switches, as in {\em text} or {\bfseries text}.
SWITCHES = {"em", "it", "bf", "sl", "tt", "sc", "itshape", "bfseries",
            "slshape", "ttfamily", "scshape"}
# Macros that print the text of their last argument: name -> arguments.
TEXT = {
    **dict.fromkeys(EMPHASIS, 1),
    "textrm": 1, "textsf": 1, "textup": 1, "textmd": 1, "textnormal": 1,
    "mbox": 1, "hbox": 1, "makebox": 1, "fbox": 1, "framebox": 1, "text": 1,
    "textcolor": 2, "colorbox": 2, "fcolorbox": 3, "href": 2, "parbox": 2,
    "raisebox": 2, "foreignlanguage": 2, "hyperlink": 2, "hypertarget": 2,
    "NoCaseChange": 1,
}
# Conditionals that take the condition and two texts as arguments, as in
# \ifthenelse{condition}{text}{other text}.
ARGUMENT_IFS = {"ifthenelse", "iftoggle", "ifbool", "ifdef", "ifundef",
                "IfFileExists"}
VERBATIM = {"url", "path", "nolinkurl"}
ACCENTS = {
    "'": "\u0301", "`": "\u0300", "^": "\u0302", '"': "\u0308",
    "~": "\u0303", "=": "\u0304", ".": "\u0307", "u": "\u0306",
    "v": "\u030c", "H": "\u030b", "c": "\u0327", "k": "\u0328",
    "r": "\u030a", "d": "\u0323", "b": "\u0331",
}
# Control symbols that print something other than the symbol, as \, does;
# the others, such as \%, print the symbol.
ESCAPES = {",": " ", ";": " ", ":": " ", "!": "", "@": "", "/": "", "-": "",
           ">": " ", "*": ""}
PUNCTUATION = {"---": "—", "--": "–", "``": "“", "''": "”", "`": "‘",
               "'": "’", "~": " "}

# Math: commands that texlens can write as text.
MATH_SYMBOLS = {
    "alpha": "α", "beta": "β", "gamma": "γ", "delta": "δ", "epsilon": "ε",
    "varepsilon": "ε", "zeta": "ζ", "eta": "η", "theta": "θ", "iota": "ι",
    "kappa": "κ", "lambda": "λ", "mu": "μ", "nu": "ν", "xi": "ξ", "pi": "π",
    "rho": "ρ", "sigma": "σ", "tau": "τ", "phi": "φ", "varphi": "φ",
    "chi": "χ", "psi": "ψ", "omega": "ω", "Gamma": "Γ", "Delta": "Δ",
    "Theta": "Θ", "Lambda": "Λ", "Xi": "Ξ", "Pi": "Π", "Sigma": "Σ",
    "Phi": "Φ", "Psi": "Ψ", "Omega": "Ω", "times": "×", "cdot": "·",
    "pm": "±", "mp": "∓", "approx": "≈", "sim": "~", "simeq": "≃",
    "le": "≤", "leq": "≤", "ge": "≥", "geq": "≥", "ne": "≠", "neq": "≠",
    "ll": "≪", "gg": "≫", "to": "→", "rightarrow": "→", "leftarrow": "←",
    "Rightarrow": "⇒", "leftrightarrow": "↔", "infty": "∞", "ldots": "...",
    "cdots": "⋯", "dots": "...", "in": "∈", "subset": "⊂", "cup": "∪",
    "cap": "∩", "forall": "∀", "exists": "∃", "propto": "∝", "circ": "∘",
    "log": "log", "ln": "ln", "exp": "exp", "min": "min", "max": "max",
    "%": "%", "$": "$", "&": "&", "#": "#", "_": "_", "{": "{", "}": "}",
    ",": " ", ";": " ", ":": " ", "!": "", " ": " ", "|": "‖",
}
_MATH_TEXT = re.compile(r"\\(?:mathrm|mathit|mathbf|mathsf|mathtt|mathnormal"
                        r"|text|textrm|textit|textbf|mbox|operatorname)\s*"
                        r"\{([^{}\\$]*)\}")
SUPERSCRIPTS = dict(zip("0123456789+-=()ni", "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁼⁽⁾ⁿⁱ"))
SUBSCRIPTS = dict(zip("0123456789+-=()", "₀₁₂₃₄₅₆₇₈₉₊₋₌₍₎"))

_CONTROL_WORD = re.compile(r"\\([A-Za-z@]+)(\*?)")
_PUNCTUATION = re.compile(r"---?|``?|''?|~")  # the keys of PUNCTUATION
# Characters that convert() copies as they are: not \, braces, $, the start
# of PUNCTUATION, or a newline.
_PLAIN = re.compile(r"[^\\{}$`'~\n-]+")
_UNEVALUATED_IFS = {"if", "ifx", "ifnum", "ifdim", "ifcat", "ifodd",
                    "ifcase", "ifmmode", "ifvmode", "ifhmode", "ifinner",
                    "ifdefined", "ifcsname"}
_PARAGRAPH = "\x00"  # marks \par in converted text

# The whole document (texlens text) keeps its structure, with these marks
# in converted text besides _PARAGRAPH.
_LINE = "\x01"    # a line break, as before a list item
_INDENT = "\x02"  # a level of indentation, at the start of a line
_BLANK = re.compile(r"\n[ \t]*\n\s*")  # a blank line, which ends a paragraph
# Macros that print nothing in the body, besides those in DROPPED.
BODY_DROPPED = {
    "addcontentsline": 3, "addtocontents": 2, "markboth": 2, "markright": 1,
    "thispagestyle": 1, "pagestyle": 1, "pagenumbering": 1,
    "printbibliography": 0, "addbibresource": 1, "graphicspath": 1,
    "hypersetup": 1, "definecolor": 3, "addtocounter": 2, "stepcounter": 1,
    "refstepcounter": 1, "numberwithin": 2, "captionsetup": 1, "setlist": 1,
    "crefname": 3, "Crefname": 3, "theoremstyle": 1, "frontmatter": 0,
    "mainmatter": 0, "backmatter": 0, "appendix": 0, "appendixpage": 0,
    "addappheadtotoc": 0, "tableofcontents": 0, "listoffigures": 0,
    "listoftables": 0, "printindex": 0, "printglossaries": 0,
    "cleardoublepage": 0, "FloatBarrier": 0, "vfill": 0, "null": 0,
    "qed": 0, "qedhere": 0, "makeatletter": 0, "makeatother": 0,
    "ccsdesc": 1, "received": 1, "affiliation": 1, "email": 1, "orcid": 1,
    "authornote": 1, "authornotemark": 0, "linenumbers": 0, "date": 1,
    "nolinenumbers": 0, "phantomsection": 0, "doublespacing": 0,
    "onehalfspacing": 0, "singlespacing": 0, "raggedbottom": 0,
    "flushbottom": 0, "rule": 2, "afterpage": 1, "begingroup": 0,
    "endgroup": 0, "cftsetrmarg": 1, "cftsetpnumwidth": 1,
    "cftsetindents": 3,
}
# Floats, by the name that their captions print, as in "Figure 1: ...",
# and the list in the .aux file that numbers their captions.
FLOATS = {
    **dict.fromkeys(("figure", "figure*", "wrapfigure", "SCfigure",
                     "sidewaysfigure", "teaserfigure", "marginfigure"),
                    "figure"),
    **dict.fromkeys(("table", "table*", "wraptable", "SCtable",
                     "sidewaystable", "margintable", "longtable"), "table"),
    "algorithm": "algorithm", "algorithm*": "algorithm",
}
FLOAT_NAMES = {"figure": ("figurename", "Figure"),
               "table": ("tablename", "Table"),
               "algorithm": ("algorithmname", "Algorithm")}
FLOAT_LISTS = {"figure": "lof", "table": "lot", "algorithm": "loa"}
# Display math, and the environments whose rows (ended by \\) are
# separate formulas.
DISPLAY_MATH = {"equation", "equation*", "displaymath", "align", "align*",
                "alignat", "alignat*", "flalign", "flalign*", "gather",
                "gather*", "multline", "multline*", "eqnarray", "eqnarray*",
                "dmath", "dmath*"}
_ROWS = {"align", "alignat", "flalign", "gather", "eqnarray"}
LISTS = {"itemize": "itemize", "enumerate": "enumerate",
         "description": "description", "compactitem": "itemize",
         "compactenum": "enumerate", "compactdesc": "description",
         "asparaitem": "itemize", "asparaenum": "enumerate",
         "itemize*": "itemize", "enumerate*": "enumerate",
         "description*": "description", "list": "itemize"}
# Environments that are left out with their content (not text), and those
# that are paragraphs of their own.
SKIPPED = {"thebibliography", "tabular", "tabular*", "tabularx", "tabulary",
           "tikzpicture", "picture", "algorithmic", "algorithmic*", "CCSXML"}
BLOCKS = {"center", "flushleft", "flushright", "quote", "quotation",
          "verse", "minipage", "titlepage", "multicols", "multicols*"}
# Mandatory arguments of environments that are not text, as in
# \begin{minipage}{0.5\textwidth}.
ENV_ARGS = {"minipage": 1, "multicols": 1, "multicols*": 1, "list": 2,
            "otherlanguage": 1, "otherlanguage*": 1, "spacing": 1}
# Environments that print a heading.
HEADED = {"abstract": ("abstractname", "Abstract"),
          "acks": ("acksname", "Acknowledgments")}
_MONTHS = ("January", "February", "March", "April", "May", "June", "July",
           "August", "September", "October", "November", "December")


@dataclass
class _Context:
    dropped: dict[str, int]
    changes: set[str]
    macros: dict           # name -> Definition, for expansion
    switches: dict[str, bool]
    warnings: dict[str, str] = field(default_factory=dict)  # key -> message
    formatting: list[str] = field(default_factory=list)
    expansions: int = 10000  # at most this many macro expansions
    # The whole document (texlens text):
    body: bool = False  # keep the structure: headings, lists, captions...
    refs: References | None = None
    lists: list[list] = field(default_factory=list)  # open: [kind, items]
    theorems: dict = field(default_factory=dict)  # env -> Theorem
    counters: dict[str, int] = field(default_factory=dict)  # counted here
    numbers: dict[str, str] = field(default_factory=dict)  # of headings
    captions: dict[str, list] = field(default_factory=dict)  # from the .aux
    floats: dict[str, int] = field(default_factory=dict)  # captions so far
    title: str | None = None  # for \maketitle
    authors: list[str] = field(default_factory=list)
    cited: bool = False
    refsection: int = 0   # biblatex's current refsection
    refsections: int = 0  # how many refsections began so far

    def new_refsection(self):
        self.refsections += 1
        self.refsection = self.refsections

    def warn(self, key: str, message: str):
        self.warnings.setdefault(key, message)

    def formatted(self, source: str):
        """Remember formatting that was dropped, to list it at the end."""
        if source not in self.formatting:
            self.formatting.append(source)


def _token(text: str, i: int):
    """An argument given without braces, as in \\sys 5: the next character
    or control word. Returns (argument, position after it) or None."""
    i = skip_spaces(text, i)
    if i >= len(text) or text[i] in "}%":
        return None
    m = _CONTROL_WORD.match(text, i)
    if m:
        return m.group(0), m.end()
    if text[i] == "\\":
        return text[i:i + 2], i + 2
    return text[i], i + 1


def _arguments(text: str, i: int, count: int, optional: int = 0,
               tokens: bool = False):
    """Read up to `optional` [...] arguments and `count` {...} arguments.
    Returns (optional ones, mandatory ones, position after them); a missing
    mandatory argument ends the reading, unless `tokens` allows an argument
    without braces."""
    options, args = [], []
    while len(options) < optional or optional < 0:
        group = read_group(text, i, "[")
        if group is None:
            break
        options.append(group[0])
        i = group[1]
    for _ in range(count):
        group = read_group(text, i, "{")
        if group is None and tokens:
            group = _token(text, i)
        if group is None:
            break
        args.append(group[0])
        i = group[1]
    return options, args, i


def _short(text: str, limit: int = 30) -> str:
    text = re.sub(r"\s+", " ", text.replace(_PARAGRAPH, " ")).strip()
    return text if len(text) <= limit else text[:limit - 3].rstrip() + "..."


def convert(text: str, ctx: _Context, depth: int = 0) -> str:
    """Plain text of a piece of LaTeX (without comments)."""
    if depth > 50:
        ctx.warn("depth", "macros nest too deeply; the text is incomplete")
        return ""
    out, i = [], 0
    while i < len(text):
        c = text[i]
        if p := _PLAIN.match(text, i):
            out.append(p.group())
            i = p.end()
        elif c == "\\":  # a control word, or a control symbol such as \%
            m = _CONTROL_WORD.match(text, i)
            i = (_macro(text, m, out, ctx, depth) if m
                 else _control_symbol(text, i, out, ctx, depth))
        elif c == "{" and (group := read_group(text, i)):
            out.append(convert(group[0], ctx, depth + 1))
            i = group[1]
        elif c in "{}":  # a brace without its pair
            i += 1
        elif c == "$":
            i = _dollar_math(text, i, out, ctx)
        elif p := _PUNCTUATION.match(text, i):
            out.append(PUNCTUATION[p[0]])
            i = p.end()
        elif ctx.body and (blank := _BLANK.match(text, i)):
            out.append(_PARAGRAPH)
            i = blank.end()
        else:
            out.append(c)
            i += 1
    return "".join(out)


def _control_symbol(text, i, out, ctx, depth) -> int:
    symbol = text[i + 1:i + 2]
    if symbol == "\\":  # a line break, as in \\ or \\*[2pt]
        i += 2
        if text.startswith("*", i):
            i += 1
        group = read_group(text, i, "[")
        out.append(" ")
        return group[1] if group else i
    if symbol in "([":  # \( ... \) or \[ ... \]
        close = "\\)" if symbol == "(" else "\\]"
        end = text.find(close, i + 2)
        if end < 0:
            return i + 2
        if symbol == "[" and ctx.body:
            _display_rows([text[i + 2:end]], False, False, out, ctx)
        else:
            out.append(_math(text[i + 2:end], text[i:end + 2], ctx))
        return end + 2
    if symbol in ACCENTS:
        return _accent(text, i + 2, symbol, out, ctx, depth)
    out.append(ESCAPES.get(symbol, symbol))
    if symbol == "!" and ctx.body and text[i + 2:i + 3] in ("~", " "):
        return i + 3  # a negative space takes back the space after it
    return i + 2


def _accent(text, i, symbol, out, ctx, depth) -> int:
    """\\'e or \\'{e}: the letter with its accent."""
    _, args, i = _arguments(text, skip_spaces(text, i), 1, tokens=True)
    if args:
        letter = convert(args[0], ctx, depth + 1)
        out.append(unicodedata.normalize("NFC", letter + ACCENTS[symbol]))
    return i


def _dollar_math(text, i, out, ctx) -> int:
    delimiter = "$$" if text.startswith("$$", i) else "$"
    start = i + len(delimiter)
    end = text.find(delimiter, start)
    if end < 0:
        out.append("$")
        return i + 1
    if delimiter == "$$" and ctx.body:
        _display_rows([text[start:end]], False, False, out, ctx)
    else:
        out.append(_math(text[start:end], text[i:end + len(delimiter)], ctx))
    return end + len(delimiter)


def _scripts(m) -> str:
    table = SUPERSCRIPTS if m.group(1) == "^" else SUBSCRIPTS
    content = m.group(2) if m.group(2) is not None else m.group(3)
    content = content.replace(" ", "")
    if content and all(ch in table for ch in content):
        return "".join(table[ch] for ch in content)
    return m.group(0)


def _math(content: str, source: str, ctx: _Context) -> str:
    """Math as text, as in O(n²) for $O(n^2)$, if texlens can write it;
    else the LaTeX source, with a warning."""
    if ctx.body:
        return _body_math(content, source, ctx)
    text = re.sub(r"\^\s*(?:\\circ|\{\s*\\circ\s*\})", "°", content)
    text = _MATH_TEXT.sub(r"\1", text)
    text = re.sub(r"(?<!\\)([_^])\s*(?:\{([^{}]*)\}|([^\s{}\\]))", _scripts,
                  text)
    unknown = re.search(r"(?<!\\)[_^]", text)
    text = re.sub(r"(?<!\\)[{}]", "", text)  # braces that only group
    text = re.sub(r"\\([A-Za-z]+|.)",
                  lambda m: MATH_SYMBOLS.get(m.group(1), m.group(0)), text)
    if unknown or "\\" in text:
        ctx.warn("math", "math that texlens cannot write as text is kept as "
                 f"LaTeX, as in {source}")
        return source
    # Italic letters and exponents are formatting; symbols such as $\times$
    # are not.
    letters = re.sub(r"\\[A-Za-z]+", "", _MATH_TEXT.sub("", content))
    if re.search(r"[A-Za-z]", letters) or re.search(r"[_^](?!\s*\{?\s*"
                                                     r"\\circ)", content):
        ctx.formatted(source)
    return text


# Math in the body (texlens text) is written as text more often than in the
# abstract: the paper's macros are expanded, and these symbols, letters,
# accents, simple fractions and roots, and scripts that Unicode lacks (as
# n_shell) are written too. Math that stays LaTeX has its macros expanded.
BODY_MATH_SYMBOLS = {
    **MATH_SYMBOLS,
    "ell": "ℓ", "perp": "⊥", "bot": "⊥", "top": "⊤", "oplus": "⊕",
    "otimes": "⊗", "odot": "⊙", "lceil": "⌈", "rceil": "⌉", "lfloor": "⌊",
    "rfloor": "⌋", "langle": "⟨", "rangle": "⟩", "llbracket": "⟦",
    "rrbracket": "⟧", "mid": "|", "vert": "|", "Vert": "‖", "lvert": "|",
    "rvert": "|", "lVert": "‖", "rVert": "‖", "neg": "¬",
    "lnot": "¬", "wedge": "∧", "land": "∧", "vee": "∨", "lor": "∨",
    "subseteq": "⊆", "supset": "⊃", "supseteq": "⊇", "notin": "∉",
    "ni": "∋", "setminus": "∖", "emptyset": "∅", "varnothing": "∅",
    "equiv": "≡", "cong": "≅", "gets": "←", "mapsto": "↦",
    "Leftarrow": "⇐", "Leftrightarrow": "⇔", "iff": "⟺", "implies": "⟹",
    "longrightarrow": "⟶", "uparrow": "↑", "downarrow": "↓",
    "prime": "′", "partial": "∂", "nabla": "∇", "sum": "∑", "prod": "∏",
    "int": "∫", "star": "⋆", "ast": "∗", "bullet": "•", "dagger": "†",
    "vdots": "⋮", "ddots": "⋱", "colon": ":", "div": "÷", "upsilon": "υ",
    "varrho": "ϱ", "vartheta": "ϑ", "varsigma": "ς", "Upsilon": "Υ",
    "aleph": "ℵ", "hbar": "ℏ", "nexists": "∄", "Pr": "Pr", "det": "det",
    "lim": "lim", "sup": "sup", "inf": "inf", "arg": "arg", "deg": "deg",
    "dim": "dim", "gcd": "gcd", "mod": "mod", "bmod": "mod", "sin": "sin",
    "cos": "cos", "tan": "tan", "lg": "lg", "quad": " ", "qquad": " ",
}
_SCRIPT_LETTERS = dict(zip("ABCDEFGHIJKLMNOPQRSTUVWXYZ",
                           "𝒜ℬ𝒞𝒟ℰℱ𝒢ℋℐ𝒥𝒦ℒℳ𝒩𝒪𝒫𝒬ℛ𝒮𝒯𝒰𝒱𝒲𝒳𝒴𝒵"))
_DOUBLE_STRUCK = dict(zip("ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789",
                          "𝔸𝔹ℂ𝔻𝔼𝔽𝔾ℍ𝕀𝕁𝕂𝕃𝕄ℕ𝕆ℙℚℝ𝕊𝕋𝕌𝕍𝕎𝕏𝕐ℤ𝟘𝟙𝟚𝟛𝟜𝟝𝟞𝟟𝟠𝟡"))
_MATH_FONTS = {"mathcal": _SCRIPT_LETTERS, "mathscr": _SCRIPT_LETTERS,
               "mathbb": _DOUBLE_STRUCK, "mathds": _DOUBLE_STRUCK,
               "mathbbm": _DOUBLE_STRUCK}
_MATH_ACCENTS = {"hat": "\u0302", "widehat": "\u0302", "bar": "\u0304",
                 "overline": "\u0305", "tilde": "\u0303",
                 "widetilde": "\u0303", "vec": "\u20d7", "dot": "\u0307",
                 "ddot": "\u0308"}
_MATH_LETTER = r"\s*(?:\{\s*([A-Za-z0-9])\s*\}|([A-Za-z0-9]))"
_MATH_FONT = re.compile(r"\\(" + "|".join(_MATH_FONTS) + r")(?![A-Za-z])"
                        + _MATH_LETTER)
_MATH_ACCENT = re.compile(r"\\(" + "|".join(_MATH_ACCENTS)
                          + r")(?![A-Za-z])" + _MATH_LETTER)
# Commands whose argument is text, or math in another style: its content
# (which may have escaped braces, and groups of its own, as in \{0,1\}).
_MATH_GROUP = r"\{((?:\\.|[^{}\\]|\{(?:\\.|[^{}\\])*\})*)\}"
_MATH_WORDS = re.compile(
    r"\\(?:text|textrm|textit|textbf|texttt|textsf|textsc|textup|textmd"
    r"|textnormal|emph|mathrm|mathit|mathbf|mathsf|mathtt|mathnormal"
    r"|boldsymbol|bm|mbox|hbox|operatorname\*?|ensuremath)\s*" + _MATH_GROUP)
_BINOMIAL = re.compile(r"\\[dt]?binom\s*\{([^{}\\]*)\}\s*\{([^{}\\]*)\}")
# What math prints nothing for: sizes of delimiters, styles, font switches
# (as in {\bf x}), spacing, and line breaks.
_MATH_SIZES = re.compile(
    r"\\(?:left|right|middle|[Bb]igg?[lrm]?)(?![A-Za-z])\s*\.?"
    r"|\\(?:displaystyle|textstyle|scriptstyle|scriptscriptstyle|limits"
    r"|nolimits|xspace|allowbreak|nobreak|relax|protect|tiny|scriptsize"
    r"|footnotesize|small|normalsize|large|Large|bf|it|rm|sf|tt|sc|cal"
    r"|mit|em|boldmath|unboldmath)(?![A-Za-z])"
    r"|\\(?:hskip|kern|mkern|mskip)\s*-?[\d.]+\s*[a-z]{2}"
    r"(?:\s*plus\s*-?[\d.]+\s*[a-z]{2})?(?:\s*minus\s*-?[\d.]+\s*[a-z]{2})?")
_BODY_SCRIPT = re.compile(r"(?<!\\)([_^])\s*(?:\{([^{}]*)\}|([^\s{}\\]))")
_FRACTION = re.compile(r"\\[dt]?frac\s*\{([^{}\\]*)\}\s*\{([^{}\\]*)\}")
_ROOT = re.compile(r"\\sqrt\s*(?:\{([^{}\\]*)\}|([A-Za-z0-9]))")
_COMPOUND = re.compile(r"[\s+\-−·×/,=<>≤≥]")  # operands that need ( )
_SUB, _SUP = "\x03", "\x04"  # _ and ^ that texlens wrote, as in n_shell
# A relation or operator with a space on one side only, as in ε= 0.1 for
# $\epsilon = 0.1$, where a space after \epsilon only ends its name. TeX
# spaces both sides; a minus with a space before it only is a sign (x = -1).
_RELATIONS = "=<>≤≥≠≈≡≅≃∈∉∋⊂⊆⊃⊇→←⇒⇐⇔↦⟹⟺∝"
_LOPSIDED = re.compile(rf"(?<=[^\s(\[{{:<>=!])(:=|[{_RELATIONS}+\-−·×±∓∪∩⊕⊗])(?= )"
                       rf"|(?<= )(:=|[{_RELATIONS}])(?=[^\s,;.)\]}}])")


def _expand_math(text: str, ctx: _Context, depth: int = 0) -> str:
    """Math with the paper's macros replaced by their definitions."""
    if depth > 20 or "\\" not in text:
        return text
    out, i = [], 0
    while (m := MACRO_NAME.search(text, i)) is not None:
        d = ctx.macros.get(m.group(1) or "")
        if d is None or d.delimited:
            out.append(text[i:m.end()])
            i = m.end()
            continue
        options, args, k = _arguments(text, m.end(), d.args, d.optional,
                                      tokens=True)
        if not d.args and text.startswith("{}", k):
            k += 2
        params = (options + [d.default] * d.optional)[:d.optional] + args

        def parameter(p):
            n = int(p.group(2))
            value = params[n - 1] if n <= len(params) else ""
            return f"{p[1]} {value}" if p[1] else value
        body = _expand_math(re.sub(r"(\\[A-Za-z@]+)?#(\d)", parameter,
                                   d.body), ctx, depth + 1)
        before = text[i:m.start()]
        # Keep control words apart, as \cdot\rw is not \cdotr_w.
        if (re.search(r"\\[A-Za-z@]+$", "".join(out[-1:]) + before)
                and body[:1].isalpha()):
            body = " " + body
        if re.search(r"\\[A-Za-z@]+$", body) and text[k:k + 1].isalpha():
            body += " "
        out.append(before + body)
        i = k
    out.append(text[i:])
    return "".join(out)


# Scripts that mark a symbol rather than index it or raise it to a power,
# as in x*, f′, Aᵀ, ℝ⁺, and ℝ₊: written so in every formula.
_MARKS = {"^": {"*": "*", "∗": "∗", "⋆": "⋆", "′": "′", "′′": "′′",
                "⊤": "ᵀ", "+": "⁺", "-": "⁻"},
          "_": {"+": "₊", "-": "₋"}}


def _body_script(m, unicode: bool = True) -> str:
    """A subscript or superscript as text: in Unicode if it can be (x²),
    else as _ or ^ and the script (n_shell, 2^k, x_(n-1), e^(-rt))."""
    sign, content = m.group(1), (m.group(2) if m.group(2) is not None
                                 else m.group(3))
    plain = content.replace(" ", "")
    if plain in _MARKS[sign]:
        return _MARKS[sign][plain]
    table = SUPERSCRIPTS if sign == "^" else SUBSCRIPTS
    if unicode and plain and all(ch in table for ch in plain):
        return "".join(table[ch] for ch in plain)
    if not plain or re.search(r"[{}\\$]", plain):
        return m.group(0)  # not written as text yet
    mark = _SUB if sign == "_" else _SUP
    word = re.fullmatch(r"[A-Za-z0-9]+" if sign == "_" else r"[0-9]+", plain)
    if len(plain) == 1 or word:
        return mark + plain  # as n_shell, r_w, 2^k, or 10^12
    return f"{mark}({' '.join(content.split())})"  # x_(n-1), max_(g ∈ 𝒢)


def _ascii_script(m) -> str:
    """A script with _ or ^ even where Unicode has it, as in x_1, ..., x_k:
    a formula writes all its scripts in one way."""
    return _body_script(m, unicode=False)


def _operand(text: str) -> str:
    """A numerator, denominator, or root, in parentheses if it needs
    them."""
    text = text.strip()
    return f"({text})" if _COMPOUND.search(text) else text


_OPENING = {"lVert", "lvert", "lceil", "lfloor", "langle", "llbracket"}


def _math_symbol(m) -> str:
    """A math command as its symbol, if texlens knows it. A space after a
    command name only ends the name, as TeX reads it: it stays only if the
    author put one before the command too (x ≤ y, but a·b and ‖u‖), and
    words such as ln stay apart from letters (4 ln t)."""
    symbol = BODY_MATH_SYMBOLS.get(m.group(1))
    if symbol is None:
        return m.group(0)
    before = m.string[m.start() - 1:m.start()]
    after = m.string[m.end():m.end() + 1]
    if len(symbol) > 1 and symbol.isalpha():  # an operator such as log
        return ((" " if before.isalnum() else "") + symbol
                + (" " if m.group(2) or after.isalnum() else ""))
    if m.group(1) in _OPENING or not before.isspace():
        return symbol
    return symbol + m.group(2)


def _apart(m, value: str) -> str:
    """What replaces a command in math, kept apart from a control word
    right before it: \\cdot\\mathrm{x} gives \\cdot x, not \\cdotx."""
    if value[:1].isascii() and value[:1].isalpha() and re.search(
            r"\\[A-Za-z@]+$", m.string[:m.start()]):
        return " " + value
    return value


def _math_text(text: str, script) -> str:
    """Math with the commands and the scripts that texlens knows written
    as text, from the innermost groups out."""
    for _ in range(20):
        new = re.sub(r"\\([A-Za-z]+)(\s*)", _math_symbol, text)
        new = _MATH_WORDS.sub(lambda m: _apart(m, m.group(1)), new)
        new = _MATH_FONT.sub(lambda m: _MATH_FONTS[m.group(1)].get(
            m.group(2) or m.group(3), m.group(2) or m.group(3)), new)
        new = _MATH_ACCENT.sub(lambda m: _apart(m, (m.group(2) or m.group(3))
                                                + _MATH_ACCENTS[m.group(1)]),
                               new)
        new = _BODY_SCRIPT.sub(script, new)
        new = _FRACTION.sub(lambda m: f"{_operand(m.group(1))}/"
                            f"{_operand(m.group(2))}", new)
        new = _ROOT.sub(lambda m: "√" + _operand(m.group(1) or m.group(2)),
                        new)
        new = _BINOMIAL.sub(lambda m: f"({m.group(1).strip()} choose "
                            f"{m.group(2).strip()})", new)
        if new == text:
            break
        text = new
    return text


def _body_math(content: str, source: str, ctx: _Context) -> str:
    """Math in the body as text, if texlens can write it; else its LaTeX,
    with the paper's macros expanded, and a warning."""
    expanded = _expand_math(content, ctx)
    text = re.sub(r"\^\s*(?:\\circ|\{\s*\\circ\s*\})", "°", expanded)
    text = re.sub(r"(?<!\\)~", " ", text)  # a tie; \sim stays ~
    text = re.sub(r"(?<!\\)\$", "", text)  # math in a \mbox in math
    text = _MATH_SIZES.sub("", text)
    # TeX ignores spaces in math: none before a closing delimiter (⟨u⟩).
    text = re.sub(r"\s+(\\(?:rVert|rvert|rceil|rfloor|rangle|rrbracket)"
                  r"(?![A-Za-z]))", r"\1", text)
    written = _math_text(text, _body_script)
    if _SUB in written or _SUP in written:  # x₁ and y₂, but x_1, ..., x_k
        written = _math_text(text, _ascii_script)
    text = written
    unknown = re.search(r"(?<!\\)[_^]", text)
    text = re.sub(r"(?<!\\)[{}]", "", text)  # braces that only group
    text = re.sub(r"\\([A-Za-z]+|.)", lambda m: BODY_MATH_SYMBOLS.get(
        m.group(1), m.group(0)), text)
    if unknown or "\\" in text:
        kept = (f"${expanded}$" if source.startswith("\\ensuremath")
                else source.replace(content, expanded, 1))
        ctx.warn("math", "math that texlens cannot write as text is kept as "
                 f"LaTeX, as in {kept}")
        return kept
    text = _LOPSIDED.sub(lambda m: f" {m.group(1)}" if m.group(1)
                         else f"{m.group(2)} ", text)
    return text.replace(_SUB, "_").replace(_SUP, "^")


def _conditional(text, m, out, ctx, depth) -> int:
    """A conditional that texlens did not evaluate, such as one in a macro
    definition: keep the text before its \\else."""
    name, i = m.group(1), m.end()
    if name in ARGUMENT_IFS:
        _, args, k = _arguments(text, i, 3)
        ctx.warn(name, f"\\{name}: texlens cannot evaluate this conditional; "
                 "kept the text of its first branch")
        if len(args) == 3:
            out.append(convert(args[1], ctx, depth + 1))
        return k
    level, branch_end = 1, None
    for word in MACRO_NAME.finditer(text, i):
        w = word.group(1) or ""  # "" for \\, so that \\fi is not \fi
        if w.startswith("if") and w not in ctx.macros \
                and w not in ARGUMENT_IFS:
            level += 1
        elif w == "else" and level == 1 and branch_end is None:
            branch_end = word.start()
        elif w == "fi":
            level -= 1
            if level == 0:
                k = word.end()
                break
    else:  # no \fi: not a conditional, or one that ends elsewhere
        ctx.warn(name, f"\\{name}: unknown macro or a conditional without "
                 "\\fi; left out")
        return i
    end = branch_end if branch_end is not None else k - 3
    if name in ctx.switches:  # as in \newif\ifdraft \drafttrue
        if ctx.switches[name]:
            out.append(convert(text[i:end], ctx, depth + 1))
        elif branch_end is not None:
            out.append(convert(text[branch_end + 5:k - 3], ctx, depth + 1))
        return k
    if name in _UNEVALUATED_IFS:
        ctx.warn(name, f"\\{name}: texlens cannot evaluate this conditional; "
                 "its text is left out")
        return k
    ctx.warn(name, f"\\{name}: texlens cannot evaluate this conditional "
             "here; kept the text before its \\else")
    out.append(convert(text[i:end], ctx, depth + 1))
    return k


def _expand(text, m, out, ctx, depth) -> int:
    """A macro that the paper defines: its body, with the arguments."""
    name, i = m.group(1), m.end()
    d = ctx.macros[name]
    if d.delimited:
        out.append(m.group(0))
        ctx.warn(name, f"\\{name}: its parameters are delimited, as in "
                 "\\def\\x#1.{...}; kept as it is")
        return i
    ctx.expansions -= 1
    if ctx.expansions < 0:
        ctx.warn("expansions", "too many macro expansions (a macro that "
                 "calls itself?); the text is incomplete")
        return len(text)
    options, args, i = _arguments(text, i, d.args, d.optional, tokens=True)
    if not d.args and text.startswith("{}", i):
        i += 2  # as in \sys{}
    params = (options + [d.default] * d.optional)[:d.optional] + args

    def parameter(p):
        n = int(p.group(2))
        value = params[n - 1] if n <= len(params) else ""
        # Keep \else#1 apart, as TeX does, instead of making it \elsetext.
        return f"{p[1]} {value}" if p[1] else value
    body = re.sub(r"(\\[A-Za-z@]+)?#(\d)", parameter, d.body)
    out.append(convert(body, ctx, depth + 1))
    return i


def _macro(text, m, out, ctx, depth) -> int:
    name, i = m.group(1), m.end()
    if name in SWITCHES and name not in ctx.macros:
        # {\em text}: the switch lasts until the end of the group.
        rest = convert(text[i:], ctx, depth + 1)
        out.append(rest)
        ctx.formatted(f"{{\\{name} {_short(rest)}}}")
        return len(text)
    if ctx.body:  # references and citations print what LaTeX prints
        pass
    elif name in REFERENCES:
        ctx.warn(name, f"\\{name}: dropped, but LaTeX prints a reference "
                 "there; edit the text around it")
    elif name in CITATIONS:
        ctx.warn(name, f"\\{name}: dropped the citation; check the text "
                 "around it")
    elif name in FOOTNOTES:
        ctx.warn(name, f"\\{name}: dropped, with its text")
    if name in ctx.dropped:
        return _arguments(text, i, ctx.dropped[name], optional=-1)[2]
    if name in ctx.changes:
        _, args, i = _arguments(text, i, 1, optional=-1)
        out.append(convert(args[0], ctx, depth + 1) if args else "")
        return i
    if ctx.body and name in _STRUCTURE:  # before the paper's own versions
        return _STRUCTURE[name](text, m, out, ctx, depth)
    if name in ctx.macros:
        return _expand(text, m, out, ctx, depth)
    if ctx.body and name in _BODY:
        return _BODY[name](text, m, out, ctx, depth)
    if name.startswith("if") or name in ARGUMENT_IFS:
        return _conditional(text, m, out, ctx, depth)
    if name in SYMBOLS:
        out.append(SYMBOLS[name])
        return i + 2 if text.startswith("{}", i) else i
    if name == "par":
        out.append(_PARAGRAPH)
        return i
    if name in SILENT:
        return i
    if name in SPACES:
        out.append(" ")
        return _arguments(text, i, 1 if name == "hspace" else 0)[2]
    if name in ACCENTS:  # \c{c}, \v{c}, ...
        return _accent(text, i, name, out, ctx, depth)
    if name in VERBATIM:
        _, args, i = _arguments(text, i, 1)
        out.append(args[0] if args else "")
        return i
    if name in ("verb", "lstinline") and i < len(text) \
            and text[i] not in "{[":
        end = text.find(text[i], i + 1)
        if end > 0:
            out.append(text[i + 1:end])
            return end + 1
    if name == "enquote":
        _, args, i = _arguments(text, i, 1)
        out.append("“" + convert(args[0], ctx, depth + 1) + "”"
                   if args else "")
        return i
    if name == "ensuremath":
        _, args, i = _arguments(text, i, 1)
        if args:
            out.append(_math(args[0], text[m.start():i], ctx))
        return i
    if name in TEXT:
        _, args, i = _arguments(text, i, TEXT[name], optional=-1)
        content = convert(args[-1], ctx, depth + 1) if args else ""
        out.append(content)
        if name in EMPHASIS and content.strip():
            ctx.formatted(f"\\{name}{{{_short(content)}}}")
        return i
    if ctx.body and (switch := re.fullmatch(r"(.+)(?:true|false)", name)) \
            and "if" + switch.group(1) in ctx.switches:
        return i  # as in \drafttrue, which texlens has evaluated
    j = skip_spaces(text, i)
    if j < len(text) and text[j] in "{[":
        _, args, k = _arguments(text, j, 1, optional=-1)
        if args and args[-1].strip():
            out.append(convert(args[-1], ctx, depth + 1))
            ctx.warn(name, f"\\{name}: unknown macro, kept the text of its "
                     "argument")
            return k
        i = k
    out.append("\\" + name)
    ctx.warn(name, f"\\{name}: unknown macro, kept as it is")
    return i


def _tidy(text: str, body: bool = False) -> str:
    text = re.sub(r"\s+", " ", text).strip()
    # Spaces left by a dropped \cite, but not the one before an ellipsis
    # (nor, in the body, the one before the ? of a missing reference).
    text = re.sub(r" +(?!\.\.\.|:=)([.,;:!)\]])" if body
                  else r" +(?!\.\.\.)([.,;:!?)\]])", r"\1", text)
    return re.sub(r"([(\[]) +", r"\1", text)


def _flat(text: str) -> str:
    """Converted text on one line, as for a caption or a footnote."""
    return _tidy(re.sub(f"[{_PARAGRAPH}{_LINE}{_INDENT}]", " ", text), True)


def _layout(text: str) -> str:
    """Converted text with its marks of paragraphs, lines, and indentation
    as plain text: blank lines between paragraphs."""
    paragraphs = []
    for block in text.split(_PARAGRAPH):
        lines = []
        for line in block.split(_LINE):
            level = len(line) - len(line.lstrip(_INDENT))
            line = _tidy(line.replace(_INDENT, ""), True)
            if line:
                lines.append("  " * level + line)
        if lines:
            paragraphs.append("\n".join(lines))
    return "\n\n".join(paragraphs)


def _text(source: str, ctx: _Context, depth: int) -> str:
    """The converted text of an argument, on one line."""
    return _flat(convert(source, ctx, depth + 1))


def _name(ctx: _Context, macro: str, default: str) -> str:
    """What a name macro such as \\figurename prints: the paper's own
    version, if it defines one, else the default."""
    d = ctx.macros.get(macro)
    if d is not None and not d.args:
        return _text(d.body, ctx, 0) or default
    return default


def _alph(n: int) -> str:
    s = ""
    while n > 0:
        n, r = divmod(n - 1, 26)
        s = chr(ord("a") + r) + s
    return s


def _roman(n: int) -> str:
    out = ""
    for value, digits in ((1000, "m"), (900, "cm"), (500, "d"), (400, "cd"),
                          (100, "c"), (90, "xc"), (50, "l"), (40, "xl"),
                          (10, "x"), (9, "ix"), (5, "v"), (4, "iv"),
                          (1, "i")):
        while n >= value:
            out, n = out + digits, n - value
    return out


def _split_top(text: str, pattern: str) -> list[str]:
    """`text` split at the matches of `pattern` outside braces and
    environments, as rows at \\\\."""
    token = re.compile("(" + pattern + r")|\\(begin|end)\s*\{[^{}]*\}"
                       r"|\\.|[{}]", re.S)
    parts, start, level = [], 0, 0
    for m in token.finditer(text):
        if m.group(1) is not None:
            if level == 0:
                parts.append(text[start:m.start()])
                start = m.end()
        elif m.group(0) == "{" or m.group(2) == "begin":
            level += 1
        elif m.group(0) == "}" or m.group(2) == "end":
            level -= 1
    return parts + [text[start:]]


def _env_end(text: str, i: int, env: str):
    """(start, end) of the \\end{env} that closes an environment whose
    content starts at `i`, or None."""
    level = 1
    pattern = re.compile(r"\\\\|\\(begin|end)\s*\{" + re.escape(env) + r"\}")
    for m in pattern.finditer(text, i):
        if m.group(1):
            level += 1 if m.group(1) == "begin" else -1
            if level == 0:
                return m.start(), m.end()
    return None


def _begin(text, m, out, ctx, depth) -> int:
    _, args, i = _arguments(text, m.end(), 1)
    env = args[0].strip() if args else ""
    if env in FLOATS:
        return _float(text, i, env, out, ctx, depth)
    if env in DISPLAY_MATH or env in SKIPPED or env == "math":
        span = _env_end(text, i, env)
        if span is None:
            return i
        if env == "math":
            out.append(_math(text[i:span[0]], text[m.start():span[1]], ctx))
        elif env in DISPLAY_MATH:
            _display(text[i:span[0]], env, out, ctx)
        return span[1]
    if env in LISTS:
        ctx.lists.append([LISTS[env], 0])
        return _arguments(text, i, ENV_ARGS.get(env, 0), optional=-1)[2]
    if env in ctx.theorems or env == "proof":
        options, _, i = _arguments(text, i, 0, optional=1)
        out.append(_PARAGRAPH + _theorem(env, options, text, i, ctx, depth))
        return i
    if env == "refsection":  # biblatex: citations numbered on their own
        ctx.new_refsection()
        return _arguments(text, i, 0, optional=-1)[2]
    if env in HEADED:
        out.append(_PARAGRAPH + _name(ctx, *HEADED[env]) + _PARAGRAPH)
    elif env in BLOCKS:
        out.append(_PARAGRAPH)
    if env in ENV_ARGS:
        i = _arguments(text, i, ENV_ARGS[env], optional=-1)[2]
    return i


def _end(text, m, out, ctx, depth) -> int:
    _, args, i = _arguments(text, m.end(), 1)
    env = args[0].strip() if args else ""
    if env in LISTS and ctx.lists:
        ctx.lists.pop()
        out.append(_LINE)
    elif env == "refsection":  # back to the first refsection, as biblatex
        ctx.refsection = 0
    elif (env in BLOCKS or env in HEADED or env in ctx.theorems
          or env == "proof"):
        out.append(_PARAGRAPH)
    return i


def _item(text, m, out, ctx, depth) -> int:
    """A list item, on a line of its own: "- " in itemize, "1. " in
    enumerate (then "(a) ", "i. ", "A. "), or its own label."""
    options, _, i = _arguments(text, m.end(), 0, optional=1)
    kind = ctx.lists[-1][0] if ctx.lists else "itemize"
    if options:
        label = _text(options[0], ctx, depth)
        if kind == "description" and label and label[-1] not in ".:;!?":
            label += ":"
    elif kind == "enumerate":
        ctx.lists[-1][1] += 1
        n = ctx.lists[-1][1]
        level = sum(1 for k, _ in ctx.lists if k == "enumerate")
        label = {2: f"({_alph(n)})", 3: f"{_roman(n)}.",
                 4: f"{_alph(n).upper()}."}.get(level, f"{n}.")
    else:
        label = "" if kind == "description" else "-"
    indent = _INDENT * max(len(ctx.lists) - 1, 0)
    out.append(_LINE + indent + (label + " " if label else ""))
    return i


def _display(content: str, env: str, out, ctx):
    """Display math, as in \\begin{align}: each formula on a line."""
    if env.startswith("alignat"):  # its argument is the number of columns
        content = content[_arguments(content, 0, 1)[2]:]
    base = env.rstrip("*")
    rows = ([content] if base not in _ROWS
            else _split_top(content, r"\\\\\*?(?:\s*\[[^\]]*\])?"))
    numbered = not env.endswith("*") and base != "displaymath"
    _display_rows(rows, numbered, base in _ROWS, out, ctx)


def _display_rows(rows: list[str], numbered: bool, aligned: bool, out,
                  ctx):
    """Formulas on lines of their own, as text if texlens can write them,
    and with the numbers that the .aux file gives their labels."""
    for row in rows:
        labels = re.findall(r"\\label\s*\{([^{}]*)\}", row)
        tag = re.search(r"\\tag(\*?)\s*\{([^{}]*)\}", row)
        number = (numbered and labels and ctx.refs.aux is not None
                  and not re.search(r"\\(?:nonumber|notag)(?![A-Za-z@])",
                                    row))
        row = re.sub(r"\\label\s*\{[^{}]*\}|\\tag\*?\s*\{[^{}]*\}"
                     r"|\\(?:nonumber|notag)(?![A-Za-z@])", " ", row)
        if aligned:
            row = re.sub(r"(?<!\\)&", " ", row)
        row = " ".join(row.split())
        if not row:
            continue
        line = _math(row, f"\\[{row}\\]", ctx)
        if tag:
            line += " " + _text(tag.group(2) if tag.group(1)
                                else f"({tag.group(2)})", ctx, 0)
        elif number:
            line += " " + _text(f"({ctx.refs.ref(labels[0])})", ctx, 0)
        out.append(_LINE + line + _LINE)


_CAPTION = re.compile(r"\\\\|\\(caption|subcaption|subfloat|subfigure|"
                      r"subtable)(?![A-Za-z@])(\*?)"
                      r"|\\(begin|end)\s*\{(?:subfigure|subtable)\}")


def _float(text, i, env, out, ctx, depth) -> int:
    """A figure or a table: only its captions, as in "Figure 1: ..."
    (with the subfigures' captions after it, as in "(a) ...")."""
    span = _env_end(text, i, env)
    if span is None:
        return i
    kind, content = FLOATS[env], text[i:span[0]]
    captions, subcaptions, inner = [], [], 0
    for m in _CAPTION.finditer(content):
        name = m.group(1)
        if m.group(3):  # \begin or \end{subfigure}
            inner += 1 if m.group(3) == "begin" else -1
        elif name in ("caption", "subcaption"):
            _, args, _ = _arguments(content, m.end(), 1,
                                    optional=int(name == "caption"))
            caption = _text(args[0], ctx, depth) if args else ""
            if inner or name == "subcaption":
                subcaptions.append(caption)
            elif m.group(2):  # \caption*, without a number
                captions.append(caption)
            elif args:
                captions.append(f"{_float_name(kind, ctx)} "
                                f"{_float_number(kind, ctx)}: {caption}")
        elif name:  # \subfloat[caption]{...}, as \subfigure[caption]{...}
            options, _, _ = _arguments(content, m.end(), 0, optional=2)
            subcaptions.append(_text(options[-1], ctx, depth)
                               if options else "")
    subcaptions = [f"({_alph(n)}) {c}" for n, c in enumerate(subcaptions, 1)
                   if c]
    for caption in captions + subcaptions:
        out.append(_PARAGRAPH + caption + _PARAGRAPH)
    return span[1]


def _float_name(kind: str, ctx) -> str:
    macro, default = FLOAT_NAMES.get(kind, (kind + "name",
                                            kind.capitalize()))
    return _name(ctx, macro, default)


def _float_number(kind: str, ctx) -> str:
    """The number of the next caption of a kind of float: the one in the
    .aux file, else counted here (by chapter if there are chapters)."""
    n = ctx.floats[kind] = ctx.floats.get(kind, 0) + 1
    own = ctx.counters[kind] = ctx.counters.get(kind, 0) + 1
    numbers = ctx.captions.get(kind, [])
    if n <= len(numbers) and numbers[n - 1]:
        return _text(numbers[n - 1], ctx, 0)
    chapter = ctx.numbers.get("chapter")
    return f"{_text(chapter, ctx, 0)}.{own}" if chapter else str(own)


def _captionof(text, m, out, ctx, depth) -> int:
    """\\captionof{figure}{...}, a caption outside a float."""
    _, kind, i = _arguments(text, m.end(), 1)
    _, args, i = _arguments(text, i, 1, optional=1)
    if kind and args:
        kind = FLOATS.get(kind[0].strip(), kind[0].strip())
        head = ("" if m.group(2) else
                f"{_float_name(kind, ctx)} {_float_number(kind, ctx)}: ")
        out.append(_PARAGRAPH + head + _text(args[0], ctx, depth)
                   + _PARAGRAPH)
    return i


def _caption(text, m, out, ctx, depth) -> int:
    """A caption outside the floats that texlens knows: its text."""
    _, args, i = _arguments(text, m.end(), 1, optional=1)
    if args:
        out.append(_PARAGRAPH + _text(args[0], ctx, depth) + _PARAGRAPH)
    return i


def _theorem(env, options, text, i, ctx, depth) -> str:
    """The head of a theorem-like environment, as "Lemma 2 (Note). ", or of
    a proof."""
    note = _text(options[0], ctx, depth) if options else ""
    if env == "proof":
        return (note or _name(ctx, "proofname", "Proof")) + ". "
    t = ctx.theorems[env]
    head = _text(t.name, ctx, depth)
    if t.numbered:
        head += " " + _theorem_number(t, text, i, ctx)
    return head + (f" ({note})" if note else "") + ". "


_FIRST_LABEL = re.compile(r"\s*\\label\s*\{([^{}]*)\}")


def _theorem_number(t, text, i, ctx) -> str:
    """The number of a theorem: that of its label in the .aux file, if the
    label comes first, else counted here."""
    owner = ctx.theorems.get(t.counter, t)  # the theorem whose counter
    n = ctx.counters[t.counter] = ctx.counters.get(t.counter, 0) + 1
    within = ctx.numbers.get(owner.within) if owner.within else None
    label = _FIRST_LABEL.match(text, i)
    found = label and ctx.refs.label(label.group(1))
    if found:
        return _text(found.number, ctx, 0)
    return f"{_text(within, ctx, 0)}.{n}" if within else str(n)


def _footnote(text, m, out, ctx, depth) -> int:
    """A footnote, inline: (Footnote: ...)."""
    _, args, i = _arguments(text, m.end(), 1, optional=-1)
    note = _text(args[0], ctx, depth) if args else ""
    if note:
        out.append(f" (Footnote: {note})")
    return i


def _heading(text, m, out, ctx, depth) -> int:
    """A heading that headings() does not list, such as \\paragraph or
    \\part, or one that a macro prints: its title, on a line of its own."""
    _, args, i = _arguments(text, m.end(), 1, optional=1)
    if not args:
        return i
    if ctx.refs.starts_refsection(m.group(1)):
        ctx.new_refsection()
    title = _text(args[0], ctx, depth)
    if m.group(1) == "part" and not m.group(2):
        n = ctx.counters["part"] = ctx.counters.get("part", 0) + 1
        title = f"Part {_roman(n).upper()}: {title}"
    out.append(_PARAGRAPH + title + _PARAGRAPH)
    return i


def _title(text, m, out, ctx, depth) -> int:
    """\\title or \\author: kept for \\maketitle."""
    _, args, i = _arguments(text, m.end(), 1, optional=-1)
    if args and m.group(1) == "title":
        ctx.title = args[0]
    elif args:
        ctx.authors.append(args[0])
    return i


def _maketitle(text, m, out, ctx, depth) -> int:
    """The title, then the authors, one per line."""
    authors = []
    for source in ctx.authors:
        for author in _split_top(source, r"\\(?:and|AND)(?![A-Za-z@])"):
            lines = _split_top(author, r"\\\\\*?(?:\s*\[[^\]]*\])?")
            authors.append(", ".join(filter(None, (_text(line, ctx, depth)
                                                   for line in lines))))
    title = _text(ctx.title, ctx, depth) if ctx.title else ""
    out.append(_PARAGRAPH + title + _PARAGRAPH + _LINE.join(authors)
               + _PARAGRAPH)
    return m.end()


def _keywords(text, m, out, ctx, depth) -> int:
    _, args, i = _arguments(text, m.end(), 1, optional=-1)
    if args:
        out.append(_PARAGRAPH + "Keywords: " + _text(args[0], ctx, depth)
                   + _PARAGRAPH)
    return i


def _definition(text, m, out, ctx, depth) -> int:
    """A definition in the body, as \\newcommand{\\x}{...}: it prints
    nothing (texlens reads definitions beforehand)."""
    name, i = m.group(1), m.end()
    if name in ("let", "newif") or name.endswith("def"):
        token = _token(text, i)
        if token is None:
            return i
        i = token[1]
        if name == "let":  # \let\a\b or \let\a=\b
            j = skip_spaces(text, i)
            second = _token(text, j + 1 if text.startswith("=", j) else j)
            return second[1] if second else i
        if name.endswith("def"):  # \def\x#1#2{...}
            j = text.find("{", i)
            group = read_group(text, j) if j >= 0 else None
            return group[1] if group else i
        return i
    if name.endswith("DocumentCommand"):
        return _arguments(text, i, 3, tokens=True)[2]
    if name.endswith("DocumentEnvironment"):
        return _arguments(text, i, 4)[2]
    if name in ("newenvironment", "renewenvironment"):
        i = _arguments(text, i, 1)[2]
        return _arguments(text, i, 2, optional=-1)[2]
    if name in ("newtheorem", "newcounter"):  # {env}[counter]{Name}[within]
        i = _arguments(text, i, 1)[2]
        if name == "newtheorem":
            i = _arguments(text, i, 1, optional=1)[2]
        return _arguments(text, i, 0, optional=1)[2]
    if name in ("DeclareMathOperator", "newlength"):
        return _arguments(text, i, 1 + (name == "DeclareMathOperator"),
                          tokens=True)[2]
    # \newcommand and the like: the name, [arguments][default], the body.
    i = _arguments(text, i, 1, tokens=True)[2]
    return _arguments(text, i, 1, optional=-1)[2]


def _today(text, m, out, ctx, depth) -> int:
    day = datetime.date.today()
    out.append(f"{_MONTHS[day.month - 1]} {day.day}, {day.year}")
    return m.end() + 2 if text.startswith("{}", m.end()) else m.end()


def _reference(text, m, out, ctx, depth) -> int:
    """What a reference prints, with the numbers from the .aux file."""
    name, refs = m.group(1), ctx.refs
    count = 2 if name.endswith("range") else 1
    _, args, i = _arguments(text, m.end(), count, optional=-1)
    if len(args) < count:
        return i
    key, keys = args[0], [k for k in args[0].split(",") if k.strip()]
    if not keys:
        return i
    capital = name[0] == "C" or "Cref" in name
    if name in ("ref", "vref", "Vref", "subref"):
        latex = refs.ref(key)
    elif name == "eqref":
        latex = f"({refs.ref(key)})"
    elif name in ("pageref", "vpageref"):
        latex = ("on page~" if name == "vpageref" else "") + refs.pageref(key)
    elif name in ("nameref", "Nameref"):
        latex = refs.nameref(key)
    elif name in ("autoref", "Autoref"):
        latex = refs.autoref(key, name == "Autoref")
    elif name.endswith("range"):
        latex = refs.crefrange(key, args[1], capital, "page" in name)
    elif "name" in name:  # \namecref, \nameCref, \lcnamecref, ...s
        latex = refs.namecref(key, capital, name.endswith("s"),
                              name.startswith("lc"))
    else:  # \cref, \Cref, \cpageref, \labelcref, ...
        latex = refs.cref(keys, capital, "page" in name,
                          not name.startswith("label"))
    out.append(convert(latex, ctx, depth + 1))
    return i


def _citation(text, m, out, ctx, depth) -> int:
    """What a citation prints, with the labels from the .aux file: nothing
    if none of its entries has one."""
    options, args, i = _arguments(text, m.end(), 1, optional=2)
    if args:
        ctx.cited = True
        latex = ctx.refs.cite(m.group(1), args[0].split(","), options,
                              bool(m.group(2)), str(ctx.refsection))
        out.append(convert(latex, ctx, depth + 1))
    return i


def _newrefsection(text, m, out, ctx, depth) -> int:
    ctx.new_refsection()
    return _arguments(text, m.end(), 0, optional=-1)[2]


def _texorpdfstring(text, m, out, ctx, depth) -> int:
    """hyperref's \\texorpdfstring{TeX}{PDF}: the document prints TeX."""
    _, args, i = _arguments(text, m.end(), 2)
    if args:
        out.append(convert(args[0], ctx, depth + 1))
    return i


# Macros of the body that texlens handles before the paper's own
# definitions of the same names, and those that it handles after them.
_STRUCTURE = {
    "begin": _begin, "end": _end, "item": _item, "caption": _caption,
    "captionof": _captionof, "footnote": _footnote, "footnotetext": _footnote,
    "thanks": _footnote, "maketitle": _maketitle, "title": _title,
    "author": _title, "keywords": _keywords, "newrefsection": _newrefsection,
    **dict.fromkeys(("chapter", "section", "subsection", "subsubsection",
                     "paragraph", "subparagraph", "part"), _heading),
    **dict.fromkeys(("newcommand", "renewcommand", "providecommand",
                     "DeclareRobustCommand", "newrobustcmd",
                     "renewrobustcmd", "def", "gdef", "edef", "xdef", "let",
                     "newif", "newenvironment", "renewenvironment",
                     "NewDocumentCommand", "RenewDocumentCommand",
                     "ProvideDocumentCommand", "DeclareDocumentCommand",
                     "NewDocumentEnvironment", "RenewDocumentEnvironment",
                     "newtheorem", "DeclareMathOperator", "newcounter",
                     "newlength"), _definition),
}
_BODY = {
    "today": _today, "texorpdfstring": _texorpdfstring,
    **dict.fromkeys(("ref", "eqref", "pageref", "vref", "Vref", "vpageref",
                     "subref", "nameref", "Nameref", "autoref", "Autoref",
                     "cref", "Cref", "cpageref", "Cpageref", "labelcref",
                     "labelcpageref", "crefrange", "Crefrange",
                     "cpagerefrange", "Cpagerefrange", "namecref",
                     "nameCref", "lcnamecref", "namecrefs", "nameCrefs",
                     "lcnamecrefs"), _reference),
    **dict.fromkeys(set(CITATIONS) | {
        "citeyearpar", "Citet", "Citep", "Citealt", "Citealp", "Citeauthor",
        "Textcite", "Parencite", "Autocite", "supercite"}, _citation),
}


_ABSTRACT_ENV = re.compile(r"\\begin\s*\{abstract\}(.*?)\\end\s*\{abstract\}",
                           re.S)
_ABSTRACT_MACRO = re.compile(r"\\abstract\s*(?=\{)")


class NoAbstractError(Exception):
    pass


def _lines(code: CodeText, start: int, end: int) -> str:
    """The code between two positions, joined as TeX joins lines: a line
    that ends in a % comment runs into the next one, and only empty lines
    (not lines with just a comment) separate paragraphs."""
    out = []
    first = max(bisect.bisect_right(code.starts, start) - 1, 0)
    last = bisect.bisect_right(code.starts, end)
    for k in range(first, min(last, len(code.lines))):
        line, lo = code.lines[k], code.starts[k]
        hi = code.starts[k + 1] - 1 if k + 1 < len(code.starts) \
            else len(code.text)
        if hi < start or lo > end:
            continue
        segment = code.text[max(lo, start):min(hi, end)]
        commented = not line.opaque and split_comment(line.text)[1] != ""
        if commented and not segment.strip():
            continue  # a line with just a comment
        out.append(segment + ("" if commented else "\n"))
    return "".join(out)


def _find(code: CodeText):
    """The span of the abstract's text in `code`, or None."""
    masked = code.masked
    m = _ABSTRACT_ENV.search(masked)
    if m:
        return m.span(1)
    m = _ABSTRACT_MACRO.search(masked)
    group = read_group(masked, m.end()) if m else None
    return (m.end() + 1, group[1] - 1) if group else None


def _context(doc: Document, cfg: Config, sources: str,
             body: bool = False) -> _Context:
    """A context to convert the text of `doc`, with the macros that
    `sources` defines. In the body, references and citations print their
    numbers; in the abstract, they are dropped with a warning."""
    if body:
        dropped = {name: n for name, n in DROPPED.items()
                   if name not in ("begin", "end")}
        dropped.update(BODY_DROPPED)
    else:
        dropped = {**DROPPED, **CITATIONS, **FOOTNOTES, **REFERENCES}
    dropped.update(map(macro_spec, cfg.notes + cfg.ignore))
    return _Context(dropped=dropped,
                    changes={macro_spec(s)[0] for s in cfg.changes},
                    macros={d.name: d for d in definitions(sources)
                            if d.body is not None},
                    switches=doc.switches, body=body)


@dataclass
class Abstract:
    text: str
    file: str
    line: int
    warnings: list[str]

    def words(self) -> int:
        return len(self.text.split())


def abstract(doc: Document, cfg: Config) -> Abstract:
    """The abstract of the paper as plain text: hidden text and notes are
    left out, the paper's macros are expanded, and formatting is dropped.
    Paragraphs are separated by blank lines."""
    code, preamble = doc.body(), doc.preamble()
    span = _find(code)
    if span is None:  # some classes, such as MDPI's, take it in the preamble
        code = preamble
        span = _find(code)
    if span is None:
        raise NoAbstractError("no abstract found: texlens looks for "
                              "\\begin{abstract} ... \\end{abstract} "
                              "or \\abstract{...}")
    start, end = span
    sources = preamble.masked
    if code is not preamble:
        sources += "\n" + code.masked[:start]  # definitions before it
    ctx = _context(doc, cfg, sources)
    paragraphs = []
    for block in re.split(r"\n[ \t]*\n", _lines(code, start, end)):
        paragraphs += convert(block, ctx).split(_PARAGRAPH)
    text = "\n\n".join(p for p in map(_tidy, paragraphs) if p)
    warnings = list(ctx.warnings.values())
    if ctx.formatting:
        warnings.append("formatting removed; add it back if the form "
                        "accepts it: " + ", ".join(ctx.formatting))
    file, line = code.where(start)
    return Abstract(text, file, line, warnings)


@dataclass
class Chapter:
    name: str   # the name of its file, such as "1-introduction.txt"
    title: str  # such as "1 Introduction"
    text: str

    def words(self) -> int:
        return len(self.text.split())


@dataclass
class DocumentText:
    chapters: list[Chapter]
    warnings: list[str]


_PART = re.compile(r"\\\\|\\part(?![A-Za-z@])\*?")
_LEVEL_NAMES = {level: name for name, level in LEVELS.items()}


def _shown(path: Path, root: Path) -> str:
    try:
        return Path(os.path.relpath(path, root)).as_posix()
    except ValueError:  # on another drive (Windows)
        return str(path)


def _slug(text: str) -> str:
    """A file name for a title, as "garden-snails" for "Garden Snails"."""
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore")
    slug = "-".join(re.findall(r"[a-z0-9]+", text.decode().lower()))
    if len(slug) > 60:
        cut = slug[:61]
        slug = cut.rsplit("-", 1)[0] if "-" in cut else slug[:60]
    return slug


def _number_headings(heads, entries, ctx):
    """Give the headings the numbers of the table of contents in the .aux
    file, matched in order by level and title, as for a \\chapter in the
    front matter, which has no number."""
    scratch = replace(ctx, warnings={}, formatting=[], lists=[],
                      counters={}, refs=References(None, "", {}))

    def key(title: str) -> str:
        return re.sub(r"\W+", "", _text(title, scratch, 0).lower())
    keys = [key(e.title) for e in entries]
    j = 0
    for h in heads:
        if not h.number:  # starred
            continue
        titles = {key(h.title), key(h.short)} - {""}
        for k in range(j, len(entries)):
            if entries[k].kind == _LEVEL_NAMES[h.level] and keys[k] in titles:
                h.number, j = entries[k].number or "", k + 1
                break


def _part_start(code: CodeText, lo: int, hi: int) -> int:
    """Where the text of the chapter at `hi` starts: at a \\part right
    before it, if any, else at the chapter itself."""
    start = hi
    for m in _PART.finditer(code.masked, lo, hi):
        if m.group(0) == "\\\\":
            continue
        _, args, end = _arguments(code.masked, m.end(), 1, optional=1)
        between = re.sub(r"\\label\s*\{[^{}]*\}|\\(?:clear|cleardouble|new)"
                         r"page(?![A-Za-z@])|\\(?:appendix|phantomsection)"
                         r"(?![A-Za-z@])", "", code.masked[end:hi])
        if args and not between.strip():
            start = m.start()
    return start


def _convert_part(code: CodeText, start: int, end: int, heads, ctx) -> str:
    """The text between two positions, with the headings in it."""
    out, pos = [], start
    ctx.lists = []  # lists do not run from one chapter into the next
    for h in heads:
        ctx.expansions = 10000  # a budget for each section
        out.append(convert(_lines(code, pos, h.pos), ctx))
        out.append(_PARAGRAPH + _heading_line(h, ctx) + _PARAGRAPH)
        pos = h.end
    ctx.expansions = 10000
    out.append(convert(_lines(code, pos, end), ctx))
    return _layout("".join(out))


def _heading_line(h, ctx) -> str:
    """A heading, as "2.1 Setup"; it also starts the numbering of what
    LaTeX numbers within it, such as figures within chapters."""
    name = _LEVEL_NAMES[h.level]
    if ctx.refs.starts_refsection(name):  # as biblatex's refsection=chapter
        ctx.new_refsection()
    title = _text(h.title, ctx, 0)
    if not h.number:
        return title
    ctx.numbers[name] = h.number
    for t in ctx.theorems.values():
        if LEVELS.get(t.within, -1) >= h.level:
            ctx.counters[t.counter] = 0
    if h.level == 0:
        for kind in FLOAT_NAMES:
            ctx.counters[kind] = 0
    return f"{_text(h.number, ctx, 0)} {title}".strip()


# What prints a list that LaTeX makes: a chapter that holds nothing else,
# as \chapter*{Contents}\tableofcontents, gets no file.
_GENERATED = re.compile(
    r"\\(?:tableofcontents|listof(?:[a-z]+)?|lstlistoflistings|printindex"
    r"|printglossar(?:y|ies)|printacronyms|printnomenclature|bibliography"
    r"|printbibliography)(?![A-Za-z])")


def document(doc: Document, cfg: Config, aux=None) -> DocumentText:
    """The document as plain text: one Chapter for each chapter, plus one
    for the text before the first chapter, or a single one if the document
    has no chapters. As in `abstract`, hidden text, notes, and formatting
    are left out; so are figures and tables (but not their captions),
    the bibliography, and chapters that hold only the table of contents or
    another list that LaTeX makes.

    References and citations print the numbers of the .aux file: `aux`,
    or the .aux file next to the main file."""
    code, preamble = doc.body(), doc.preamble()
    warnings = []
    path = Path(aux) if aux is not None else doc.main.with_suffix(".aux")
    shown = str(aux) if aux is not None else path.name
    found = None
    if path.is_file():
        found = read_aux(path)
        newer = newest_source(path, doc.files)
        if newer is not None:  # doc.files are resolved paths
            warnings.append(f"{shown} is older than "
                            f"{_shown(newer, doc.main.resolve().parent)}: "
                            f"compile the paper again to update the numbers")
    elif aux is not None:
        raise FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT),
                                str(aux))
    else:
        warnings.append(f"{shown} not found: compile the paper (or point "
                        f"--aux to its .aux file) to get the numbers of "
                        f"references and citations; until then, references "
                        f"print ?? and citations are left out")
    sources = preamble.masked + "\n" + code.masked
    ctx = _context(doc, cfg, sources, body=True)
    ctx.refs = References(found, preamble.masked, ctx.macros)
    ctx.theorems = {t.env: t for t in newtheorems(sources)}
    for call in find_calls(preamble.masked, {"title": 1, "author": 1},
                           source=preamble.text):
        if call.name == "title":
            ctx.title = call.args[0]
        else:
            ctx.authors.append(call.args[0])
    if found is not None:
        for kind, name in FLOAT_LISTS.items():
            ctx.captions[kind] = [e.number for e in found.lists.get(name, [])
                                  if e.kind == kind]
    heads = [h for h in headings(code) if h.level is not None]
    if found is not None and found.lists.get("toc"):
        _number_headings(heads, found.lists["toc"], ctx)

    chapters = [h for h in heads if h.level == 0]
    starts = [_part_start(code, chapters[k - 1].end if k else 0, h.pos)
              for k, h in enumerate(chapters)]
    bounds = list(zip([0] + starts, starts + [len(code.text)],
                      [None] + chapters))
    out, names = [], set()
    for start, end, chapter in bounds:
        inside = [h for h in heads if start <= h.pos < end]
        text = _convert_part(code, start, end, inside, ctx)
        if (chapter is not None and "\n\n" not in text.strip()
                and _GENERATED.search(code.masked, start, end)):
            continue  # only a table of contents, a list, or a bibliography
        if chapter is None:
            if chapters and not text:
                continue
            title = "Front matter" if chapters else ""
            name = "0-front-matter" if chapters else doc.main.stem
        else:  # named after the title in the table of contents
            number = _text(chapter.number, ctx, 0)
            slug = _slug(_text(chapter.short or chapter.title, ctx, 0))
            name = "-".join(filter(None, (re.sub(r"[^A-Za-z0-9.]+", "-",
                                                 number).strip("-"), slug)))
            name = name or "chapter"
            title = f"{number} {_text(chapter.title, ctx, 0)}".strip()
        unique, n = name, 1
        while unique in names:
            n += 1
            unique = f"{name}-{n}"
        names.add(unique)
        out.append(Chapter(unique + ".txt", title, text))
    warnings += list(ctx.warnings.values())
    refs = ctx.refs
    bbl = path.with_suffix(".bbl").name
    if refs.biblatex and ctx.cited and found is not None:
        if found.bbl is None:
            warnings.append(f"{bbl} not found: run biber (as latexmk does) "
                            f"to get the numbers of citations; texlens "
                            f"leaves citations out")
        elif not refs.labelled:
            warnings.append(f"the biblatex style {refs.style} does not "
                            f"number citations: texlens leaves them out")
    for keys, message in (
            (refs.missing_labels, f"labels not in {shown}, printed as ??"),
            (refs.unnumbered, "labels that LaTeX could not number (as a "
             "\\label in a float without a \\caption), printed as ??"),
            (refs.missing_citations, f"citations not in "
             f"{bbl if refs.biblatex else shown}, left out (check the text "
             f"around them)")):
        if keys:
            listed = ", ".join(keys[:10]) + (", ..." if len(keys) > 10
                                             else "")
            warnings.append(f"{message}: {listed}")
    return DocumentText(out, warnings)


def write_text(result: DocumentText, directory, doc: Document) -> list[Path]:
    """Write each chapter to a .txt file in `directory`. Refuses to
    overwrite a file of the paper."""
    directory = Path(directory)
    paths = [directory / c.name for c in result.chapters]
    for path in paths:
        if path.resolve() in doc.files:
            raise FileExistsError(f"{path} is a file of the paper; write "
                                  f"the text to another directory")
    directory.mkdir(parents=True, exist_ok=True)
    for path, chapter in zip(paths, result.chapters):
        path.write_text(chapter.text + "\n", encoding="utf-8")
    return paths
