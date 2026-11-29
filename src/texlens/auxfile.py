"""The numbers of a compiled paper, from its .aux file: of labels,
citations, headings, and captions (and, with biblatex, from the .bbl file
that biber writes). With them, texlens prints references and citations as
the PDF shows them."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from .latex import find_calls, newtheorems, read_group

_COMMAND = re.compile(r"\\(?:(newlabel|bibcite|@input|@writefile)"
                      r"(?![A-Za-z@])|abx@aux@([A-Za-z@]+))")
_NUMBERLINE = re.compile(r"\\[A-Za-z@]*numberline\s*(?=\{)")
_CONTENTSLINE = re.compile(r"\\contentsline\s*(?=\{)")
_BBL = re.compile(r"\\refsection\s*\{([^{}]*)\}"
                  r"|\\datalist\s*\[entry\]\s*\{([^{}]*)\}"
                  r"|\\entry\s*\{([^{}]*)\}")
_FIELD = re.compile(r"\\field\s*\{([^{}]*)\}\s*\{((?:[^{}]|\{[^{}]*\})*)\}")
# cleveref's label: [type][value][parent values]number
_CREF = re.compile(r"\s*\[([^\]]*)\]\s*\[[^\]]*\]\s*\[[^\]]*\](.*)", re.S)
_FAMILY = re.compile(r"\bfamily=\{((?:[^{}]|\{[^{}]*\})*)\}")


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
    cref: str = ""    # with cleveref: the number that \cref prints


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
class BibEntry:
    """An entry of the bibliography, as biber writes it for biblatex."""
    alpha: str = ""  # the label of alphabetic styles, as "ML20b"
    names: list[str] = field(default_factory=list)  # family names (LaTeX)
    year: str = ""


@dataclass
class Bibliography:
    """The .bbl file that biber writes for biblatex: the entries of each
    refsection, in the order of each of its lists (the order of the
    bibliography, which numbers the entries)."""
    lists: dict[tuple[str, str], list[str]] = field(default_factory=dict)
    entries: dict[tuple[str, str], BibEntry] = field(default_factory=dict)


@dataclass
class Aux:
    path: Path
    labels: dict[str, Label] = field(default_factory=dict)
    citations: dict[str, Citation] = field(default_factory=dict)
    # Entries of the table of contents ("toc"), the lists of figures
    # ("lof") and tables ("lot"), and so on, in order.
    lists: dict[str, list[Entry]] = field(default_factory=dict)
    # biblatex keeps its citation labels in the .bbl file. The .aux file
    # gives, by (refsection, key), the list that numbers an entry, and its
    # number with the defernumbers option.
    biblatex: bool = False
    bbl: Bibliography | None = None
    contexts: dict[tuple[str, str], str] = field(default_factory=dict)
    numbers: dict[tuple[str, str], str] = field(default_factory=dict)


def _groups(text: str, i: int = 0, limit: int = 5) -> list[str]:
    """The contents of the brace groups at position `i` of `text` (at most
    `limit` of them), as in {1}{2}."""
    out = []
    while len(out) < limit and (group := read_group(text, i)) is not None:
        out.append(group[0])
        i = group[1]
    return out


def _decode(data: bytes) -> str:
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("latin-1")


def read_aux(path) -> Aux:
    """Read a .aux file and the .aux files of the chapters that it inputs,
    which \\include writes next to it; with biblatex, also the .bbl file
    next to it, if biber wrote one."""
    aux, kinds = Aux(Path(path)), {}
    _read(aux.path, aux, kinds, set())
    for key, (kind, number) in kinds.items():
        if key in aux.labels:
            aux.labels[key].kind, aux.labels[key].cref = kind, number
    bbl = aux.path.with_suffix(".bbl")
    if aux.biblatex and bbl.is_file():
        aux.bbl = read_bbl(bbl)
    return aux


def read_bbl(path) -> Bibliography:
    """The entries of a .bbl file that biber wrote."""
    text = _decode(Path(path).read_bytes())
    bib, refsection, name = Bibliography(), "0", ""
    for m in _BBL.finditer(text):
        if m.group(1) is not None:
            refsection = m.group(1).strip()
        elif m.group(2) is not None:
            name = m.group(2).strip()
            bib.lists.setdefault((refsection, name), [])
        else:
            key = m.group(3).strip()
            bib.lists.setdefault((refsection, name), []).append(key)
            end = text.find("\\endentry", m.end())
            if (refsection, key) not in bib.entries:
                bib.entries[(refsection, key)] = _bib_entry(
                    text[m.end():end if end > 0 else len(text)])
    return bib


def _bib_entry(text: str) -> BibEntry:
    fields = dict(_FIELD.findall(text))
    alpha = fields.get("labelalpha", "")
    if alpha and fields.get("extraalpha", "").isdigit():  # 2 -> "b"
        alpha += _letters(int(fields["extraalpha"]))
    names = []
    found = re.search(r"\\name\s*\{" + re.escape(fields.get(
        "labelnamesource", "author")) + r"\}\s*\{\d*\}\s*\{[^{}]*\}\s*", text)
    group = found and read_group(text, found.end())
    if group:
        names = [n.strip() for n in _FAMILY.findall(group[0])]
    return BibEntry(alpha, names, fields.get("labelyear")
                    or fields.get("year", ""))


def _letters(n: int) -> str:
    """1 -> a, 2 -> b, ..., 27 -> aa, as biblatex's extra letters."""
    out = ""
    while n > 0:
        n, r = divmod(n - 1, 26)
        out = chr(ord("a") + r) + out
    return out


def _read(path: Path, aux: Aux, kinds: dict[str, str], seen: set):
    real = path.resolve()
    if real in seen:
        return
    seen.add(real)
    text = _decode(path.read_bytes())
    for m in _COMMAND.finditer(text):
        if m.group(2):  # biblatex: \abx@aux@...
            aux.biblatex = True
            args = [a.strip() for a in _groups(text, m.end(), 5)]
            if m.group(2) == "number" and len(args) == 5:
                aux.numbers[args[2], args[1]] = args[4]
            elif m.group(2) == "defaultrefcontext" and len(args) >= 3:
                aux.contexts[args[0], args[1]] = args[2]
            continue
        name, args = m.group(1), _groups(text, m.end(), 2)
        if name == "@input" and args:
            child = aux.path.parent / args[0].strip()
            if child.is_file():
                _read(child, aux, kinds, seen)
        elif name == "newlabel" and len(args) >= 2:
            key, fields = args[0], _groups(args[1])
            if key.endswith("@cref"):  # cleveref: {[type][...][...]number}
                kind = _CREF.match(fields[0] if fields else "")
                if kind:
                    kinds[key[:-5]] = (kind.group(1), kind.group(2).strip())
            elif fields:  # {number}{page}, and with hyperref {title}{anchor}
                fields += [""] * 4
                anchor = fields[3].split(".")[0].rstrip("*")
                # The caption package writes \caption@xref for a \label
                # with nothing to refer to, and LaTeX prints ??.
                number = "??" if "\\caption@xref" in fields[0] else fields[0]
                aux.labels[key] = Label(number, fields[1], fields[2], anchor)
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
# biblatex styles whose citations are numbers, besides those named
# numeric...; the styles named alphabetic... print labels such as [ML20].
NUMERIC_STYLES = {"ieee", "nature", "science", "phys", "vancouver", "lncs",
                  "trad-plain", "trad-unsrt", "trad-abbrv"}
# Where biblatex's refsection option starts a new refsection.
_REFSECTION_LEVELS = ["part", "chapter", "section", "subsection",
                      "subsubsection"]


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
    file (and biblatex's .bbl file), the packages that the preamble loads,
    and the paper's macros. A reference that the .aux file lacks prints ??,
    as in LaTeX; a citation without a number prints nothing."""

    def __init__(self, aux: Aux | None, preamble: str, macros: dict):
        self.aux = aux
        self.macros = macros  # name -> Definition, e.g. \sectionautorefname
        biblatex = package("biblatex").search(preamble)
        self.biblatex = bool(aux and aux.biblatex) or bool(biblatex)
        options = (biblatex and biblatex.group("options")) or ""
        style = (re.search(r"\bcitestyle\s*=\s*([\w-]+)", options)
                 or re.search(r"\bstyle\s*=\s*([\w-]+)", options))
        self.style = style.group(1) if style else "numeric"
        self.alphabetic = "alpha" in self.style
        # Whether biblatex's citations have labels that texlens can print.
        self.labelled = self.alphabetic or (
            "numeric" in self.style or self.style in NUMERIC_STYLES
            or self.style.startswith("chem-"))
        level = re.search(r"\brefsection\s*=\s*(\w+)(\+?)", options)
        self.refsection = level.groups() if level else ("none", "")
        cleveref = package("cleveref").search(preamble)
        options = (cleveref and cleveref.group("options")) or ""
        self.capitalise = bool(re.search(r"\bcapitali[sz]e\b", options))
        self.abbreviate = not re.search(r"\bnoabbrev\b", options)
        self.names = {"crefname": {}, "Crefname": {}}  # type -> names
        for call in find_calls(preamble, {"crefname": 3, "Crefname": 3}):
            self.names[call.name][call.args[0].strip()] = tuple(call.args[1:])
        self.theorems = {t.env: t.name for t in newtheorems(preamble)}
        # How numbered citations look: natbib's options, or the cite
        # package, which sorts and compresses them, as in [2, 5-7].
        natbib = package("natbib").search(preamble)
        options = {o.strip() for o in
                   ((natbib and natbib.group("options")) or "").split(",")}
        cite = bool(package("cite").search(preamble))
        self.sort = cite or bool(options & {"sort", "sort&compress"})
        self.compress = cite or bool(options & {"compress", "sort&compress"})
        self.separator = "; " if options & {"semicolon", "colon"} else ", "
        self.brackets = ("(", ")") if "round" in options else ("[", "]")
        # Keys that the .aux file lacks, and labels that LaTeX could not
        # number (they print ??), in order.
        self.missing_labels: list[str] = []
        self.missing_citations: list[str] = []
        self.unnumbered: list[str] = []

    @staticmethod
    def _key(key: str) -> str:
        key = key.strip()
        if key[:1] == "{" and key[-1:] == "}":  # as in \cref{{sec:x}}
            key = key[1:-1].strip()
        return key

    def label(self, key: str) -> Label | None:
        key = self._key(key)
        found = self.aux.labels.get(key) if self.aux else None
        if found is None and self.aux and key not in self.missing_labels:
            self.missing_labels.append(key)
        return found

    def _number(self, key: str, found: Label, cref: bool = False) -> str:
        """The number of a label, as \\ref (or with `cref`, as \\cref)
        prints it."""
        number = (found.cref or found.number) if cref else found.number
        key = self._key(key)
        if number == "??" and key not in self.unnumbered:
            self.unnumbered.append(key)
        return number

    def ref(self, key: str) -> str:
        found = self.label(key)
        return self._number(key, found) if found else "??"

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
        name, number = self._autoref_name(found.anchor), self._number(key,
                                                                      found)
        if capital:
            name = _upper_first(name)
        return f"{name}~{number}" if name else number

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
                number = (found.page if pages
                          else self._number(key, found, cref=True))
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
        start, end = (a.page, b.page) if pages else (
            self._number(first, a, cref=True), self._number(last, b,
                                                            cref=True))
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

    def starts_refsection(self, level: str) -> bool:
        """Whether a heading of `level` (such as "chapter") starts a new
        refsection, as with biblatex's option refsection=chapter."""
        name, higher = self.refsection
        if name not in _REFSECTION_LEVELS or level not in _REFSECTION_LEVELS:
            return False
        if higher:  # refsection=chapter+: at every \part and \chapter
            return (_REFSECTION_LEVELS.index(level)
                    <= _REFSECTION_LEVELS.index(name))
        return level == name

    def citation(self, key: str, refsection: str = "0") -> Citation | None:
        """The label of a cited entry: from \\bibcite in the .aux file, or,
        with biblatex, from the .bbl file. None if there is none."""
        key = self._key(key)
        if self.aux is None:
            return None
        if not self.biblatex:
            found = self.aux.citations.get(key)
        elif self.aux.bbl is None or not self.labelled:
            return None  # texlens warns once about these
        else:
            found = self._bbl_citation(key, refsection)
        if found is None and key not in self.missing_citations:
            self.missing_citations.append(key)
        return found

    def _bbl_citation(self, key: str, refsection: str) -> Citation | None:
        bbl, aux = self.aux.bbl, self.aux
        entry = bbl.entries.get((refsection, key))
        if entry is None:
            return None
        if self.alphabetic:
            label = entry.alpha
        elif (refsection, key) in aux.numbers:  # defernumbers
            label = aux.numbers[refsection, key]
        else:  # the position in the bibliography, as biblatex numbers it
            keys = bbl.lists.get((refsection, aux.contexts.get(
                (refsection, key), ""))) or next(
                (v for (rs, _), v in bbl.lists.items()
                 if rs == refsection and key in v), [])
            label = str(keys.index(key) + 1) if key in keys else ""
        return Citation(label, entry.year, _name_list(entry.names)) \
            if label else None

    def cite(self, command: str, keys: list[str], notes: list[str],
             star: bool = False, refsection: str = "0") -> str:
        """What a citation command prints, as the standard styles, natbib,
        and biblatex's numeric styles print it: [1, 2], or Author [1] for
        \\citet. Entries without a label are left out, and so is a citation
        with none."""
        before, after = (notes + ["", ""])[:2] if len(notes) != 1 \
            else ("", notes[0])
        found = [c for c in (self.citation(k, refsection) for k in keys
                             if k.strip()) if c is not None]
        if not found:
            return ""
        labels = [c.label for c in found]
        numbered = not self.biblatex and all(x.strip().isdigit()
                                             for x in labels)
        if command not in _TEXTUAL and numbered and self.sort:
            labels.sort(key=int)
        if command not in _TEXTUAL and numbered and self.compress:
            labels = _compress(labels)
        if before:
            labels[0] = f"{before}~{labels[0]}"
        if after:
            labels[-1] = f"{labels[-1]}, {after}"
        capital = _upper_first if command[0].isupper() else str
        separator = ("; " if self.alphabetic else ", ") if self.biblatex \
            else self.separator
        opening, closing = ("[", "]") if self.biblatex else self.brackets
        if command in _AUTHORS:
            return capital(", ".join(filter(None, (self._authors(c, star)
                                                   for c in found))))
        if command in _YEARS:
            text = ", ".join(filter(None, (c.year for c in found)))
            return f"({text})" if command == "citeyearpar" and text else text
        if command in _TEXTUAL:
            parts = []
            for c, label in zip(found, labels):
                authors = capital(self._authors(c, star))
                if not command.lower().endswith("alt"):
                    label = f"{opening}{label}{closing}"
                parts.append(f"{authors}~{label}" if authors else label)
            return separator.join(parts)
        text = separator.join(labels)
        return text if command in _BARE else f"{opening}{text}{closing}"

    @staticmethod
    def _authors(found: Citation, full: bool) -> str:
        return (full and found.all_authors) or found.authors


def _compress(labels: list[str]) -> list[str]:
    """Runs of three or more consecutive numbers as ranges, as natbib and
    the cite package print them: 1, 2, 3, 5 -> 1–3, 5."""
    out, run = [], []
    for n in [int(x) for x in labels] + [None]:
        if run and n is not None and n in (run[-1], run[-1] + 1):
            if n != run[-1]:
                run.append(n)
            continue
        if len(run) >= 3:
            out.append(f"{run[0]}--{run[-1]}")
        else:
            out += [str(x) for x in run]
        run = [n]
    return out


def _name_list(names: list[str]) -> str:
    """Family names as biblatex lists them in citations: "A", "A and B",
    "A, B, and C", or "A et al." for more than three."""
    if len(names) > 3:
        return f"{names[0]} et~al."
    if len(names) == 3:
        return f"{names[0]}, {names[1]}, and {names[2]}"
    return " and ".join(names)
