"""The numbers of a compiled paper, from its .aux file: of labels,
citations, headings, and captions. With them, texlens prints references
and citations as the PDF shows them."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from .latex import find_calls, newtheorems, read_group

_COMMAND = re.compile(r"\\(?:(newlabel|bibcite|@input|@writefile)"
                      r"(?![A-Za-z@])|(abx@aux@))")
_NUMBERLINE = re.compile(r"\\[A-Za-z@]*numberline\s*(?=\{)")
_CONTENTSLINE = re.compile(r"\\contentsline\s*(?=\{)")


def package(name: str) -> re.Pattern:
    """Regex for loading the package `name`; its options are a group."""
    return re.compile(r"\\(?:usepackage|RequirePackage)\s*"
                      r"(?:\[(?P<options>[^\]]*)\])?\s*\{[^{}]*\b"
                      + re.escape(name) + r"\b[^{}]*\}")


@dataclass
class Label:
    number: str       # what \ref prints (LaTeX)
    page: str = ""    # what \pageref prints
    title: str = ""   # with hyperref: the title, for \nameref
    anchor: str = ""  # with hyperref: the type of the anchor, e.g. "section"
    kind: str = ""    # with cleveref: the type of the label, e.g. "section"


@dataclass
class Citation:
    label: str         # what \cite prints in brackets (LaTeX)
    year: str = ""     # with natbib
    authors: str = ""  # with natbib: the short list of authors
    all_authors: str = ""


@dataclass
class Entry:
    """An entry of the table of contents, or of a list of figures or
    tables."""
    kind: str           # e.g. "section" or "figure"
    number: str | None  # None if unnumbered
    title: str          # LaTeX, without the number


@dataclass
class Aux:
    path: Path
    labels: dict[str, Label] = field(default_factory=dict)
    citations: dict[str, Citation] = field(default_factory=dict)
    # Entries of the table of contents ("toc"), the lists of figures
    # ("lof") and tables ("lot"), and so on, in order.
    lists: dict[str, list[Entry]] = field(default_factory=dict)
    biblatex: bool = False  # biblatex keeps its citation labels elsewhere


def _groups(text: str, i: int = 0, limit: int = 5) -> list[str]:
    """The contents of the brace groups at position `i` of `text` (at most
    `limit` of them), as in {1}{2}."""
    out = []
    while len(out) < limit and (group := read_group(text, i)) is not None:
        out.append(group[0])
        i = group[1]
    return out


def read_aux(path) -> Aux:
    """Read a .aux file and the .aux files of the chapters that it inputs,
    which \\include writes next to it."""
    aux, kinds = Aux(Path(path)), {}
    _read(aux.path, aux, kinds, set())
    for key, kind in kinds.items():
        if key in aux.labels:
            aux.labels[key].kind = kind
    return aux


def _read(path: Path, aux: Aux, kinds: dict[str, str], seen: set):
    real = path.resolve()
    if real in seen:
        return
    seen.add(real)
    data = path.read_bytes()
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("latin-1")
    for m in _COMMAND.finditer(text):
        if m.group(2):
            aux.biblatex = True
            continue
        name, args = m.group(1), _groups(text, m.end(), 2)
        if name == "@input" and args:
            child = aux.path.parent / args[0].strip()
            if child.is_file():
                _read(child, aux, kinds, seen)
        elif name == "newlabel" and len(args) >= 2:
            key, fields = args[0], _groups(args[1])
            if key.endswith("@cref"):  # cleveref: {[type][...][...]number}
                kind = re.match(r"\s*\[([^\]]*)\]", fields[0] if fields
                                else "")
                if kind:
                    kinds[key[:-5]] = kind.group(1)
            elif fields:  # {number}{page}, and with hyperref {title}{anchor}
                fields += [""] * 4
                anchor = fields[3].split(".")[0].rstrip("*")
                aux.labels[key] = Label(fields[0], fields[1], fields[2],
                                        anchor)
        elif name == "bibcite" and len(args) >= 2:
            fields = _groups(args[1])
            if len(fields) >= 3 and args[1].lstrip().startswith("{"):
                # natbib: {number}{year}{{authors}}{{all authors}}
                fields.append("")
                aux.citations[args[0]] = Citation(*fields[:4])
            else:
                aux.citations[args[0]] = Citation(args[1])
        elif name == "@writefile" and len(args) >= 2:
            line = _CONTENTSLINE.search(args[1])
            fields = _groups(args[1][line.end():]) if line else []
            if len(fields) < 2:
                continue
            title, number = fields[1], None
            found = _NUMBERLINE.search(title)
            group = found and read_group(title, found.end())
            if group:
                number = group[0].strip()
                title = title[:found.start()] + title[group[1]:]
            aux.lists.setdefault(args[0].strip(), []).append(
                Entry(fields[0].strip(), number, title))


def newest_source(aux: Path, files) -> Path | None:
    """The most recently changed of `files`, if it changed after `aux`."""
    newest = max(files, key=lambda f: f.stat().st_mtime, default=None)
    if newest is not None and newest.stat().st_mtime > aux.stat().st_mtime:
        return newest
    return None


# The names that cleveref prints in English: (singular, plural). Types
# that are not listed take the names of their parent type.
CREF_NAMES = {
    "equation": ("equation", "equations"), "figure": ("figure", "figures"),
    "table": ("table", "tables"), "page": ("page", "pages"),
    "part": ("part", "parts"), "chapter": ("chapter", "chapters"),
    "section": ("section", "sections"),
    "appendix": ("appendix", "appendices"), "enumi": ("item", "items"),
    "footnote": ("footnote", "footnotes"),
    "theorem": ("theorem", "theorems"), "lemma": ("lemma", "lemmas"),
    "corollary": ("corollary", "corollaries"),
    "proposition": ("proposition", "propositions"),
    "definition": ("definition", "definitions"),
    "result": ("result", "results"), "example": ("example", "examples"),
    "remark": ("remark", "remarks"), "note": ("note", "notes"),
    "algorithm": ("algorithm", "algorithms"),
    "listing": ("listing", "listings"), "line": ("line", "lines"),
}
# Without cleveref's noabbrev option, \cref abbreviates these.
CREF_ABBREVIATIONS = {"equation": ("eq.", "eqs."), "figure": ("fig.", "figs.")}
CREF_PARENTS = {
    "subsection": "section", "subsubsection": "subsection",
    "subappendix": "appendix", "subsubappendix": "subappendix",
    "subsubsubappendix": "subsubappendix", "enumii": "enumi",
    "enumiii": "enumii", "enumiv": "enumiii", "enumv": "enumiv",
    "subfigure": "figure", "subtable": "table",
}
# What \autoref prints before the number, by the type of the anchor:
# hyperref's English names.
AUTOREF_NAMES = {
    "equation": "Equation", "AMS": "Equation", "footnote": "footnote",
    "Hfootnote": "footnote", "item": "item", "Item": "item",
    "figure": "Figure", "table": "Table", "part": "Part",
    "appendix": "Appendix", "chapter": "chapter", "section": "section",
    "subsection": "subsection", "subsubsection": "subsubsection",
    "paragraph": "paragraph", "subparagraph": "subparagraph",
    "FancyVerbLine": "line", "theorem": "Theorem", "page": "page",
}
# Citation commands of natbib and biblatex, by what they print.
_TEXTUAL = {"citet", "Citet", "textcite", "Textcite", "citealt", "Citealt"}
_AUTHORS = {"citeauthor", "Citeauthor"}
_YEARS = {"citeyear", "citeyearpar"}
_BARE = {"citealp", "Citealp", "citenum"}


def _upper_first(text: str) -> str:
    return text[:1].upper() + text[1:]


def _lower_first(text: str) -> str:
    return text[:1].lower() + text[1:]


def _join(items: list[str]) -> str:
    """a, b and c, as cleveref joins references."""
    if len(items) < 3:
        return " and~".join(items)
    return ", ".join(items[:-1]) + " and~" + items[-1]


class References:
    """What references and citations print, as LaTeX code: from the .aux
    file, the packages that the preamble loads, and the paper's macros.
    Without a .aux file, references print ?? and citations [?], as LaTeX
    does before the first run."""

    def __init__(self, aux: Aux | None, preamble: str, macros: dict):
        self.aux = aux
        self.macros = macros  # name -> Definition, e.g. \sectionautorefname
        self.biblatex = bool(aux and aux.biblatex) or bool(
            package("biblatex").search(preamble))
        cleveref = package("cleveref").search(preamble)
        options = (cleveref and cleveref.group("options")) or ""
        self.capitalise = bool(re.search(r"\bcapitali[sz]e\b", options))
        self.abbreviate = not re.search(r"\bnoabbrev\b", options)
        self.names = {"crefname": {}, "Crefname": {}}  # type -> names
        for call in find_calls(preamble, {"crefname": 3, "Crefname": 3}):
            self.names[call.name][call.args[0].strip()] = tuple(call.args[1:])
        self.theorems = {t.env: t.name for t in newtheorems(preamble)}
        # Keys that the .aux file lacks, in order.
        self.missing_labels: list[str] = []
        self.missing_citations: list[str] = []

    def label(self, key: str) -> Label | None:
        key = key.strip()
        found = self.aux.labels.get(key) if self.aux else None
        if found is None and self.aux and key not in self.missing_labels:
            self.missing_labels.append(key)
        return found

    def ref(self, key: str) -> str:
        found = self.label(key)
        return found.number if found else "??"

    def pageref(self, key: str) -> str:
        found = self.label(key)
        return found.page if found else "??"

    def nameref(self, key: str) -> str:
        found = self.label(key)
        return found.title if found else "??"

    def autoref(self, key: str, capital: bool = False) -> str:
        found = self.label(key)
        if found is None:
            return "??"
        name = self._autoref_name(found.anchor)
        if capital:
            name = _upper_first(name)
        return f"{name}~{found.number}" if name else found.number

    def _autoref_name(self, kind: str) -> str:
        """As hyperref: \\<type>autorefname, else \\<type>name, else no
        name."""
        if not kind:
            return ""
        for macro in (kind + "autorefname", kind + "name"):
            d = self.macros.get(macro)
            if d is not None and d.args == 0:
                return d.body
            if macro == kind + "autorefname" and kind in AUTOREF_NAMES:
                return AUTOREF_NAMES[kind]
        return ""

    def cref_names(self, kind: str, capital: bool = False):
        """(singular, plural) that \\cref (or with `capital`, \\Cref) prints
        for a type of label, or None if cleveref has no names for it."""
        change = _upper_first if capital or self.capitalise else _lower_first
        while kind:
            own = self.names["Crefname" if capital else "crefname"].get(kind)
            if own:
                return own
            other = self.names["crefname" if capital else "Crefname"].get(kind)
            if other:  # cleveref derives one from the other
                return tuple(map(change, other))
            if kind in self.theorems:  # amsthm: the name of the theorem
                name = self.theorems[kind]
                return change(name), change(name) + "s"
            if kind in CREF_NAMES:
                names = CREF_NAMES[kind]
                if not capital and self.abbreviate:
                    names = CREF_ABBREVIATIONS.get(kind, names)
                return tuple(map(change, names))
            kind = CREF_PARENTS.get(kind)
        return None

    @staticmethod
    def _kind(found: Label) -> str:
        return found.kind or found.anchor

    def cref(self, keys: list[str], capital: bool = False,
             pages: bool = False, names: bool = True) -> str:
        """\\cref, \\Cref, \\cpageref, and (without names) \\labelcref: the
        references, grouped by name, as in "sections 2.1 and 2.1.1"."""
        groups: dict = {}  # names (or a type) -> (names, numbers)
        for key in keys:
            found, kind, found_names = self.label(key), "", None
            if found is None:
                number = "??"
            else:
                kind = "page" if pages else self._kind(found)
                number = found.page if pages else found.number
                if kind == "equation":
                    number = f"({number})"
                if names and kind:
                    found_names = self.cref_names(kind, capital)
                    if found_names is None:  # as cleveref prints it
                        number = "??"
            group = groups.setdefault(found_names or kind if found else "??",
                                      (found_names, []))
            group[1].append(number)
        return _join([f"{n[len(numbers) > 1]}~{_join(numbers)}" if n
                      else _join(numbers) for n, numbers in groups.values()])

    def crefrange(self, first: str, last: str, capital: bool = False,
                  pages: bool = False) -> str:
        a, b = self.label(first), self.label(last)
        found_names = a and self.cref_names("page" if pages
                                            else self._kind(a), capital)
        if b is None or not found_names:
            return "??"
        start, end = (a.page, b.page) if pages else (a.number, b.number)
        if not pages and self._kind(a) == "equation":
            start, end = f"({start})", f"({end})"
        return f"{found_names[1]}~{start} to~{end}"

    def namecref(self, key: str, capital: bool = False,
                 plural: bool = False, lower: bool = False) -> str:
        found = self.label(key)
        found_names = found and self.cref_names(self._kind(found), capital)
        if not found_names:
            return "??"
        name = found_names[1 if plural else 0]
        return name.lower() if lower else name

    def citation(self, key: str) -> Citation | None:
        key = key.strip()
        if self.biblatex or self.aux is None:
            return None
        found = self.aux.citations.get(key)
        if found is None and key not in self.missing_citations:
            self.missing_citations.append(key)
        return found

    def cite(self, command: str, keys: list[str], notes: list[str],
             star: bool = False) -> str:
        """What a citation command prints, as the standard styles and
        natbib print numbered citations: [1, 2], or Author [1] for
        \\citet."""
        before, after = (notes + ["", ""])[:2] if len(notes) != 1 \
            else ("", notes[0])
        found = [self.citation(k) for k in keys if k.strip()]
        labels = [c.label if c else "?" for c in found]
        if labels and before:
            labels[0] = f"{before}~{labels[0]}"
        if labels and after:
            labels[-1] = f"{labels[-1]}, {after}"
        capital = _upper_first if command[0].isupper() else str
        if command in _AUTHORS:
            return capital(", ".join(self._authors(c, star) or "?"
                                     for c in found))
        if command in _YEARS:
            text = ", ".join((c.year if c else "") or "?" for c in found)
            return f"({text})" if command == "citeyearpar" else text
        if command in _TEXTUAL:
            parts = []
            for c, label in zip(found, labels):
                authors = capital(self._authors(c, star))
                if not command.lower().endswith("alt"):
                    label = f"[{label}]"
                parts.append(f"{authors}~{label}" if authors else label)
            return ", ".join(parts)
        text = ", ".join(labels)
        return text if command in _BARE else f"[{text}]"

    @staticmethod
    def _authors(found: Citation | None, full: bool) -> str:
        if found is None:
            return ""
        return (full and found.all_authors) or found.authors
