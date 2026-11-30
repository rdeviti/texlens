import json
import os
import subprocess
import unittest
from pathlib import Path

from texlens.auxfile import (Aux, BibEntry, Bibliography, Citation, Label,
                             References, read_aux)
from texlens.config import Config
from texlens.latex import definitions
from texlens.plaintext import document, write_text
from texlens.source import load

from .util import ProjectCase, needs_latex, run

# A .aux file as LaTeX writes it with hyperref and cleveref, for a report
# whose first chapter is in a file of its own (\include{intro}).
MAIN_AUX = (
    r"\relax" "\n"
    r"\providecommand\hyper@newdestlabel[2]{}" "\n"
    r"\@input{intro.aux}" "\n"
    r"\@input{gone.aux}" "\n"
    r"\bibcite{moss}{1}" "\n"
    r"\bibcite{leaf}{Leaf(2021)}" "\n"
    r"\@writefile{toc}{\contentsline {chapter}{\numberline {A}Proofs}{9}"
    r"{appendix.A}\protected@file@percent }" "\n"
    r"\newlabel{app:proofs}{{A}{9}{Proofs}{appendix.A}{}}" "\n"
    r"\newlabel{app:proofs@cref}{{[appendix][1][2147483647]A}{[1][9][]9}}"
    "\n")
INTRO_AUX = (
    r"\relax" "\n"
    r"\@writefile{toc}{\contentsline {chapter}{\numberline {1}Introduction}"
    r"{1}{chapter.1}\protected@file@percent }" "\n"
    r"\newlabel{sec:shells}{{1.1}{2}{Snail shells}{section.1.1}{}}" "\n"
    r"\newlabel{sec:shells@cref}{{[section][1][1]1.1}{[1][2][]2}}" "\n"
    r"\@writefile{lof}{\contentsline {figure}{\numberline {1.1}{\ignorespaces"
    r" A shell.}}{3}{figure.1.1}\protected@file@percent }" "\n"
    r"\newlabel{fig:shell}{{1.1}{3}{A shell}{figure.1.1}{}}" "\n"
    r"\newlabel{eq:speed}{{1.2}{2}{Snail shells}{equation.1.1.2}{}}" "\n"
    r"\newlabel{eq:speed@cref}{{[equation][2][1]1.2}{[1][2][]2}}" "\n")


# A .bbl file as biber writes it for biblatex: the entries of each
# refsection, in the order of the bibliography.
BBL = r"""\refsection{0}
  \datalist[entry]{nty/global//global/global}
    \entry{leaf}{book}{}
      \name{author}{1}{}{%
        {{hash=a5c4}{%
           family={Leaf},
           given={Lia}}}%
      }
      \field{labelnamesource}{author}
      \field{year}{2021}
    \endentry
    \entry{moss}{book}{}
      \name{author}{2}{}{%
        {{hash=0422}{%
           family={Moss},
           given={Mira}}}%
        {{hash=4749}{%
           family={Lichen},
           given={Lou}}}%
      }
      \field{labelalpha}{ML20}
      \field{extraalpha}{2}
      \field{labelnamesource}{author}
      \field{year}{2020}
    \endentry
  \enddatalist
\endrefsection
\refsection{1}
  \datalist[entry]{nty/global//global/global}
    \entry{moss}{book}{}
      \field{year}{2020}
    \endentry
  \enddatalist
\endrefsection
"""


def labels(**numbers) -> Aux:
    """An Aux with labels of the given types: key="type number"."""
    aux = Aux(Path("main.aux"))
    for key, value in numbers.items():
        kind, number = value.split()
        aux.labels[key] = Label(number, "5", "Title", kind, kind)
    return aux


class AuxTest(ProjectCase):
    def test_labels_citations_and_chapters(self):
        main = self.project({"main.aux": MAIN_AUX, "intro.aux": INTRO_AUX})
        aux = read_aux(main.with_suffix(".aux"))
        self.assertEqual(aux.labels["sec:shells"],
                         Label("1.1", "2", "Snail shells", "section",
                               "section", "1.1"))
        self.assertEqual(aux.labels["app:proofs"].kind, "appendix")
        self.assertEqual(aux.citations["leaf"], Citation("Leaf(2021)"))
        # \@input{intro.aux} is read in place: its chapter comes first.
        self.assertEqual([(e.kind, e.number, e.title)
                          for e in aux.lists["toc"]],
                         [("chapter", "1", "Introduction"),
                          ("chapter", "A", "Proofs")])
        self.assertEqual(aux.lists["lof"][0].number, "1.1")
        self.assertFalse(aux.biblatex)

    def test_natbib_plain_labels_and_loops(self):
        main = self.project({"main.aux": (
            "\\@input{main.aux}\n\\newlabel{a}{{3}{4}}\n"
            "\\bibcite{leaf}{{2}{2021}{{Leaf and Lichen}}{{Lia Leaf and Lou "
            "Lichen}}}\n\\abx@aux@cite{0}{moss}\n")})
        aux = read_aux(main.with_suffix(".aux"))
        self.assertEqual(aux.labels["a"], Label("3", "4"))
        self.assertEqual(aux.citations["leaf"],
                         Citation("2", "2021", "{Leaf and Lichen}",
                                  "{Lia Leaf and Lou Lichen}"))
        self.assertTrue(aux.biblatex)
        self.assertIsNone(aux.bbl)  # biber has not run

    def test_label_without_a_caption(self):
        # The caption package's \caption@xref: \ref prints ??, and \cref
        # the number of what was numbered before, here a subsection.
        main = self.project({"main.aux": (
            "\\newlabel{fig:x}{{\\caption@xref {fig:x}{ on input line 7}}"
            "{12}{Moss}{figure.caption.9}{}}\n"
            "\\newlabel{fig:x@cref}{{[subsection][1][2,4]2.4.1}"
            "{[1][12][]12}}\n")})
        self.assertEqual(read_aux(main.with_suffix(".aux")).labels["fig:x"],
                         Label("??", "12", "Moss", "figure", "subsection",
                               "2.4.1"))

    def test_biblatex_bbl(self):
        main = self.project({
            "main.aux": "\\abx@aux@cite{0}{moss}\n"
                        "\\abx@aux@number{10}{moss}{0}{nty/global//global/"
                        "global}{3}\n\\abx@aux@defaultrefcontext{0}{leaf}"
                        "{nty/global//global/global}\n",
            "main.bbl": BBL})
        aux = read_aux(main.with_suffix(".aux"))
        self.assertEqual((aux.numbers, aux.contexts),
                         ({("0", "moss"): "3"},
                          {("0", "leaf"): "nty/global//global/global"}))
        self.assertEqual(aux.bbl.lists, {
            ("0", "nty/global//global/global"): ["leaf", "moss"],
            ("1", "nty/global//global/global"): ["moss"]})
        self.assertEqual(aux.bbl.entries["0", "moss"],
                         BibEntry("ML20b", ["Moss", "Lichen"], "2020"))
        self.assertEqual(aux.bbl.entries["1", "moss"], BibEntry(year="2020"))


class ReferencesTest(unittest.TestCase):
    def refs(self, aux=None, preamble=""):
        macros = {d.name: d for d in definitions(preamble)}
        return References(aux, preamble, macros)

    def test_ref_eqref_pageref_and_nameref(self):
        refs = self.refs(labels(a="section 2.1"))
        self.assertEqual((refs.ref("a"), refs.pageref("a"), refs.nameref("a"),
                          refs.ref("b")), ("2.1", "5", "Title", "??"))
        self.assertEqual(refs.missing_labels, ["b"])

    def test_autoref(self):
        aux = labels(s="section 2", f="figure 3", c="conjecture 4")
        self.assertEqual([self.refs(aux).autoref(k) for k in "sfc"],
                         ["section~2", "Figure~3", "4"])
        refs = self.refs(aux, "\\renewcommand{\\sectionautorefname}"
                              "{Section}\n")
        self.assertEqual(refs.autoref("s"), "Section~2")

    def test_cref_names(self):
        aux = labels(s="section 2", e="equation 1", f="figure 3",
                     a="subappendix A.1")
        cases = [("", ["section~2", "eq.~(1)", "fig.~3", "appendix~A.1"],
                  ["Section~2", "Equation~(1)", "Figure~3", "Appendix~A.1"]),
                 ("[capitalise]", ["Section~2", "Eq.~(1)", "Fig.~3",
                                   "Appendix~A.1"], None),
                 ("[noabbrev]", ["section~2", "equation~(1)", "figure~3",
                                 "appendix~A.1"], None)]
        for options, lower, upper in cases:
            with self.subTest(options=options):
                refs = self.refs(aux, f"\\usepackage{options}{{cleveref}}")
                self.assertEqual([refs.cref([k]) for k in "sefa"], lower)
                if upper:
                    self.assertEqual([refs.cref([k], capital=True)
                                      for k in "sefa"], upper)

    def test_crefname_and_theorems_in_the_preamble(self):
        aux = labels(s="section 2", t="subsection 2.1", c="conjecture 4",
                     x="widget 5")
        refs = self.refs(aux, "\\crefname{section}{sec.}{secs.}\n"
                              "\\newtheorem{conjecture}{Conjecture}\n")
        self.assertEqual([refs.cref([k]) for k in "stcx"],
                         ["sec.~2", "sec.~2.1", "conjecture~4", "??"])
        self.assertEqual(refs.cref(["s"], capital=True), "Sec.~2")

    def test_cref_groups_references_with_the_same_name(self):
        refs = self.refs(labels(a="section 1", b="subsection 1.1",
                                c="section 3", f="figure 2"))
        self.assertEqual(refs.cref(["a", "b", "c", "f", "x"]),
                         "sections~1, 1.1 and~3, fig.~2 and~??")
        self.assertEqual(refs.cref(["a", "f"], names=False), "1 and~2")
        self.assertEqual(refs.crefrange("a", "c"), "sections~1 to~3")
        self.assertEqual(refs.cref(["a", "c"], pages=True), "pages~5 and~5")
        self.assertEqual(refs.namecref("f", capital=True), "Figure")

    def test_citations(self):
        aux = Aux(Path("main.aux"), citations={
            "moss": Citation("1"),
            "leaf": Citation("2", "2021", "Leaf and Lichen",
                             "Lia Leaf and Lou Lichen")})
        refs = self.refs(aux)
        cases = [("cite", ["moss", "leaf"], [], "[1, 2]"),
                 ("cite", ["moss"], ["p.~3"], "[1, p.~3]"),
                 ("citep", ["leaf"], ["see", ""], "[see~2]"),
                 ("citet", ["leaf"], [], "Leaf and Lichen~[2]"),
                 ("Citet", ["leaf"], [], "Leaf and Lichen~[2]"),
                 ("citealp", ["moss", "leaf"], [], "1, 2"),
                 ("citeauthor", ["leaf"], [], "Leaf and Lichen"),
                 ("citeyearpar", ["leaf"], [], "(2021)"),
                 # Entries without a number are left out, and a citation
                 # without any too.
                 ("cite", ["nope", "moss"], ["p.~3"], "[1, p.~3]"),
                 ("cite", ["nope"], [], "")]
        for command, keys, notes, expected in cases:
            with self.subTest(command=command, keys=keys):
                self.assertEqual(refs.cite(command, keys, notes), expected)
        self.assertEqual(refs.cite("citeauthor", ["leaf"], [], star=True),
                         "Lia Leaf and Lou Lichen")
        self.assertEqual(refs.missing_citations, ["nope"])

    def test_citation_styles(self):
        # natbib's sort, compress, semicolon, and round options, and the
        # cite package, which sorts and compresses: [2, 3, 4, 5] -> [2-5].
        aux = Aux(Path("main.aux"), citations={
            k: Citation(n) for k, n in zip("abcdef", "523491")})
        cases = [("", ["[5, 2, 3, 4]", "[1, 2]"]),
                 ("[numbers,sort,semicolon]", ["[2; 3; 4; 5]", "[1; 2]"]),
                 ("[sort&compress]", ["[2--5]", "[1, 2]"]),
                 ("[round,compress]", ["(5, 2--4)", "(1, 2)"])]
        for options, expected in cases:
            with self.subTest(options=options):
                refs = self.refs(aux, f"\\usepackage{options}{{natbib}}"
                                 if options else "")
                self.assertEqual([refs.cite("cite", list("abcd"), []),
                                  refs.cite("cite", ["f", "b"], [])],
                                 expected)
        refs = self.refs(aux, "\\usepackage{cite}\n")
        self.assertEqual(refs.cite("cite", list("dcba"), ["p.~3"]),
                         "[2--5, p.~3]")

    def test_labels_that_latex_could_not_number(self):
        aux = labels(s="section 2")
        aux.labels["f"] = Label("??", "3", "", "figure", "subsection",
                                "2.4.1")
        refs = self.refs(aux, "\\usepackage{cleveref}")
        # \cref{{s}}: LaTeX drops the extra braces around a key.
        self.assertEqual([refs.ref("f"), refs.cref(["f"]), refs.ref("{s}"),
                          refs.cref([" {s} "])],
                         ["??", "section~2.4.1", "2", "section~2"])
        self.assertEqual((refs.unnumbered, refs.missing_labels), (["f"], []))

    def test_without_aux(self):
        refs = self.refs()
        self.assertEqual((refs.ref("a"), refs.cref(["a"]), refs.autoref("a"),
                          refs.cite("cite", ["a", "b"], [])),
                         ("??", "??", "??", ""))
        self.assertEqual((refs.missing_labels, refs.missing_citations),
                         ([], []))

    def test_biblatex_numbers_from_the_bbl(self):
        aux = Aux(Path("main.aux"), biblatex=True, bbl=Bibliography(
            lists={("0", "nty/global//global/global"): ["many", "moss"],
                   ("1", "nty/global//global/global"): ["moss"]},
            entries={("0", "many"): BibEntry("Ant+19", ["Ant", "Bee", "Cat",
                                                        "Dog"], "2019"),
                     ("0", "moss"): BibEntry("ML20", ["Moss", "Lichen"],
                                             "2020"),
                     ("1", "moss"): BibEntry("ML20", ["Moss", "Lichen"],
                                             "2020")}))
        refs = self.refs(aux, "\\usepackage{biblatex}\n")
        self.assertEqual([refs.cite("cite", ["moss", "many"], []),
                          refs.cite("textcite", ["many"], []),
                          refs.cite("cite", ["moss"], [], refsection="1"),
                          refs.cite("cite", ["many"], [], refsection="1")],
                         ["[2, 1]", "Ant et~al.~[1]", "[1]", ""])
        aux.numbers["0", "moss"] = "7"  # with defernumbers
        self.assertEqual(refs.cite("cite", ["moss"], []), "[7]")
        del aux.numbers["0", "moss"]
        refs = self.refs(aux, "\\usepackage[style=alphabetic]{biblatex}\n")
        self.assertEqual(refs.cite("parencite", ["moss", "many"], []),
                         "[ML20; Ant+19]")
        for options in ("style=authoryear", "backend=biber"):
            with self.subTest(options=options):
                refs = self.refs(aux, f"\\usepackage[{options}]{{biblatex}}")
                expected = "" if "authoryear" in options else "[2]"
                self.assertEqual(refs.cite("cite", ["moss"], []), expected)
                self.assertEqual(refs.missing_citations, [])


class TextCase(ProjectCase):
    def text(self, body, preamble="", aux=None, files=None, cfg=None,
             documentclass="article"):
        """The DocumentText of a project; `aux` is the main .aux file."""
        main = self.project({"main.tex": (
            f"\\documentclass{{{documentclass}}}\n{preamble}"
            f"\\begin{{document}}\n{body}\n\\end{{document}}\n"),
            **({"main.aux": aux} if aux is not None else {}),
            **(files or {})})
        if aux is not None:  # compiled after the last change
            os.utime(main.with_suffix(".aux"), (2e9, 2e9))
        cfg = cfg or Config()
        return document(load(main, cfg.false_ifs, cfg.true_ifs,
                             cfg.hidden_environments), cfg)

    def single(self, body, **kwargs) -> str:
        """The text of a document without chapters."""
        result = self.text(body, **kwargs)
        self.assertEqual(len(result.chapters), 1)
        return result.chapters[0].text


# The .aux file of a mock article with hyperref.
ARTICLE_AUX = (
    r"\relax" "\n"
    r"\bibcite{moss}{1}" "\n"
    r"\@writefile{toc}{\contentsline {section}{\numberline {1}Shells}{1}"
    r"{section.1}\protected@file@percent }" "\n"
    r"\newlabel{sec:shells}{{1}{1}{Shells}{section.1}{}}" "\n"
    r"\@writefile{toc}{\contentsline {subsection}{\numberline {1.1}Spirals}"
    r"{1}{subsection.1.1}\protected@file@percent }" "\n"
    r"\newlabel{eq:speed}{{1}{1}{Spirals}{equation.1.1}{}}" "\n"
    r"\@writefile{lof}{\contentsline {figure}{\numberline {1}{\ignorespaces"
    r" A shell.}}{1}{figure.1}\protected@file@percent }" "\n"
    r"\newlabel{fig:shell}{{1}{1}{A shell}{figure.1}{}}" "\n")
ARTICLE = r"""\section{Shells}
\label{sec:shells}
Snails carry shells~\cite{moss}, as in \autoref{sec:shells} and
Figure~\ref{fig:shell}.
\subsection{Spirals}
\begin{equation}
v_i = \frac{d_i}{t_i} \label{eq:speed}
\end{equation}
\begin{figure}[t]
\centering
\caption{A shell.}
\label{fig:shell}
\end{figure}
Snails eat:
\begin{itemize}
\item moss\footnote{Mostly green moss.},
\item leaves.
\end{itemize}
See \eqref{eq:speed}."""


class TextTest(TextCase):
    def test_article(self):
        # The five gaps of the abstract's converter, on a whole section.
        result = self.text(ARTICLE, aux=ARTICLE_AUX)
        self.assertEqual([(c.name, c.title) for c in result.chapters],
                         [("main.txt", "")])
        self.assertEqual(result.chapters[0].text, (
            "1 Shells\n\n"
            "Snails carry shells [1], as in section 1 and Figure 1.\n\n"
            "1.1 Spirals\n\n"
            "v_i = d_i/t_i (1)\n\n"
            "Figure 1: A shell.\n\n"
            "Snails eat:\n"
            "- moss (Footnote: Mostly green moss.),\n"
            "- leaves.\n"
            "See (1)."))
        self.assertEqual(result.warnings, [])

    def test_lists(self):
        text = self.single(
            "\\begin{enumerate}\n\\item One\n\\begin{itemize}\n\\item a\n"
            "\\begin{enumerate}\\item deep\\end{enumerate}\n"
            "\\item[+] b\n\\end{itemize}\n\\item Two\n\\end{enumerate}\n"
            "\\begin{description}\\item[Moss] green.\\item[Slug:] slimy."
            "\\end{description}")
        self.assertEqual(text, "1. One\n  - a\n    (a) deep\n  + b\n2. Two\n"
                               "Moss: green.\nSlug: slimy.")

    def test_display_math(self):
        text = self.single(
            "Then\n\\begin{align}\nE &= mc^2 \\label{a}\\\\\nx &= y "
            "\\nonumber\\\\\nz &= 2 \\tag{T}\n\\end{align}\nand "
            "\\[ a^2 \\] or $$b_1$$\n\\begin{equation*}O(n)\\end{equation*}",
            aux="\\newlabel{a}{{4}{1}}\n")
        self.assertEqual(text, "Then\nE = mc² (4)\nx = y\nz = 2 (T)\nand\n"
                               "a²\nor\nb₁\nO(n)")

    def test_math_with_the_papers_macros(self):
        # The paper's macros are expanded in math, which is written as text
        # where texlens can (scripts without Unicode as _ and ^), and kept
        # as LaTeX, with the macros expanded, where it cannot.
        preamble = ("\\newcommand{\\nshell}{n_{\\mathrm{shell}}}\n"
                    "\\newcommand{\\rw}{r_{w}}\n"
                    "\\newcommand{\\G}{\\ensuremath{\\mathcal{G}}}\n"
                    "\\newcommand{\\avg}[1]{\\langle #1 \\rangle}\n"
                    "\\newcommand{\\Lmax}{\\ensuremath{L_{\\max}}\\xspace}\n")
        result = self.text(
            "$\\nshell{=}16$, $t\\cdot\\rw\\cdot h$, $\\nshell\\cdot\\Lmax$, "
            "\\G{} and $\\avg{u}$; $\\texttt{rain}{=}12$, "
            "$\\mathbb{N}^k$, $\\frac{d_i}{t_i}$, $\\frac{a+b}{2}$, "
            "$\\sqrt{A}$, $\\sqrt{4\\ln t}$, $x_{n-1}$, $e^{-rt}$, $h^*$, "
            "$\\lVert u\\rVert^2$, $\\binom{n}{2}$, "
            "$\\lceil \\log_2(m+1)\\rceil$, $x \\leq y$, $\\alpha x$.\n"
            "\\[\\begin{array}{c} \\G \\\\ x\\end{array}\\]",
            preamble=preamble)
        self.assertEqual(result.chapters[0].text, (
            "n_shell=16, t·r_w·h, n_shell·L_max, 𝒢 and ⟨u⟩; rain=12, ℕ^k, "
            "d_i/t_i, (a+b)/2, √A, √(4 ln t), x_(n-1), e^(-rt), h*, ‖u‖², "
            "(n choose 2), ⌈log₂(m+1)⌉, x ≤ y, αx.\n"
            "\\[\\begin{array}{c} \\ensuremath{\\mathcal{G}} \\\\ x"
            "\\end{array}\\]"))
        self.assertIn("kept as LaTeX, as in \\[\\begin{array}{c} "
                      "\\ensuremath{\\mathcal{G}}", result.warnings[1])

    def test_one_notation_for_the_scripts_of_a_formula(self):
        # Scripts are in Unicode where Unicode has them all; else every
        # script of that formula is written with _ and ^.
        # Marks, as in x*, Aᵀ, and ℝ⁺, stay marks.
        text = self.single(
            "$r_1(t)$, $g_1, \\dots, g_k$, $h_2$, $M^\\top$, "
            "$\\sum_{j=1}^n w_j^2 + M^\\top$, $10^{12} + n_{\\mathrm{s}}$, "
            "$x_1^*$, $20^\\circ + y_j$, $x_\\text{wet}^-$-moss "
            "and $\\max_{g \\in \\mathcal{G}}$.")
        self.assertEqual(text, "r₁(t), g_1, ..., g_k, h₂, Mᵀ, "
                               "∑_(j=1)^n w_j^2 + Mᵀ, 10^12 + n_s, x₁*, "
                               "20° + y_j, x_wet⁻-moss and max_(g ∈ 𝒢).")

    def test_tilde_in_math(self):
        # A tie in math is a space, but \sim prints ~.
        text = self.single("About $\\sim$2 snails, $s \\sim \\mathcal{S}$, "
                           "${\\sim}3\\times$ and $a~b$.")
        self.assertEqual(text, "About ~2 snails, s ~ 𝒮, ~3× and a b.")

    def test_spaces_around_relations_in_math(self):
        # A space after a command only ends its name, but TeX spaces
        # relations on both sides: one space gives two.
        text = self.single("$\\epsilon = 0.1$, $\\eta \\geq 7$, $w= 12$, "
                           "$\\theta + \\phi$, $x =1$, $x = -1$, $a\\cdot b$, "
                           "$2\\times 10^6$, $x_{i=1}$, $\\Omega = (a, b)$, "
                           "$g := f(x)$, $g:= f(x)$.")
        self.assertEqual(text, "ε = 0.1, η ≥ 7, w = 12, θ + φ, x = 1, "
                               "x = -1, a·b, 2×10⁶, x_(i=1), Ω = (a, b), "
                               "g := f(x), g := f(x).")

    def test_commands_that_print_nothing_or_one_argument(self):
        text = self.single(
            "\\rule{\\linewidth}{0.4pt}Moss\\afterpage{\\clearpage} "
            "\\begingroup grows\\endgroup\\cftsetrmarg{2em}.\n\n"
            "\\section{Snails at \\texorpdfstring{$n$}{n} metres}\n"
            "See \\S\\!~2.")
        self.assertEqual(text, "Moss grows.\n\n1 Snails at n metres\n\n"
                               "See §2.")

    def test_floats_keep_only_their_captions(self):
        text = self.single(
            "\\begin{figure*}[t]\\centering\\includegraphics{x}\n"
            "\\begin{subfigure}{0.4\\linewidth}\\caption{Left.}"
            "\\end{subfigure}\n\\caption[Short]{Two \\emph{shells}.}\n"
            "\\end{figure*}\n"
            "\\begin{table}\\caption{Moss.}\\begin{tabular}{ll}a & b\\\\"
            "\\end{tabular}\\end{table}\n"
            "\\begin{table}\\caption*{No number.}\\end{table}")
        self.assertEqual(text, "Figure 1: Two shells.\n\n(a) Left.\n\n"
                               "Table 1: Moss.\n\nNo number.")

    def test_theorems_and_proofs(self):
        text = self.single(
            "\\section{A}\\begin{theorem}[Shells]\\label{t}Snails have "
            "shells.\\end{theorem}\n\\begin{lemma}Slow.\\end{lemma}\n"
            "\\begin{proof}Look.\\end{proof}\n\\begin{remark}Slugs."
            "\\end{remark}\n\\section{B}\\begin{lemma}Fast.\\end{lemma}",
            preamble="\\newtheorem{theorem}{Theorem}[section]\n"
                     "\\newtheorem{lemma}[theorem]{Lemma}\n"
                     "\\newtheorem*{remark}{Remark}\n",
            aux="\\newlabel{t}{{1.7}{1}}\n")
        self.assertEqual(text, "1 A\n\nTheorem 1.7 (Shells). Snails have "
                               "shells.\n\nLemma 1.2. Slow.\n\nProof. Look."
                               "\n\nRemark. Slugs.\n\n2 B\n\nLemma 2.1. "
                               "Fast.")

    def test_title_page_and_paragraph_headings(self):
        text = self.single(
            "\\maketitle\n\\begin{abstract}\nShort.\n\\end{abstract}\n"
            "\\paragraph{Moss.} Green.\n\\section*{Thanks}\nTo slugs.\n"
            "\\bibliography{refs}\n"
            "\\begin{thebibliography}{9}\\bibitem{a} A.\\end{thebibliography}",
            preamble="\\title{Snails\\thanks{Funded.}}\n"
                     "\\author{A. Gardener \\\\ Moss Lab \\and B. Snail}\n")
        self.assertEqual(text, "Snails (Footnote: Funded.)\n\n"
                               "A. Gardener, Moss Lab\nB. Snail\n\n"
                               "Abstract\n\nShort.\n\nMoss.\n\nGreen.\n\n"
                               "Thanks\n\nTo slugs.")

    def test_macros_notes_and_definitions(self):
        text = self.single(
            "\\newcommand{\\late}[1][x]{late #1}\\def\\dd#1{d#1}"
            "\\newif\\ifsnail\\snailtrue\n\\sys{} is \\late. \\todo{check} "
            "\\rev{New} text\\fixme{no}.",
            preamble="\\newcommand{\\sys}{\\textsc{Moss}}\n",
            cfg=Config(notes=["todo", "fixme"], changes=["rev"]))
        self.assertEqual(text, "Moss is late x. New text.")

    def test_references_print_what_latex_prints(self):
        text = self.single(
            "\\cref{s,t} and \\Cref{e}, \\labelcref{e}, \\nameref{s}, "
            "page~\\pageref{s}, \\citet{leaf}, \\cite[p.~2]{moss}, and "
            "\\ref{gone}.",
            preamble="\\usepackage{cleveref}\n",
            aux="\\newlabel{s}{{2}{7}{Shells}{section.2}{}}\n"
                "\\newlabel{s@cref}{{[section][2][]2}{[1][7][]7}}\n"
                "\\newlabel{t}{{2.1}{7}{Spirals}{subsection.2.1}{}}\n"
                "\\newlabel{t@cref}{{[subsection][1][2]2.1}{[1][7][]7}}\n"
                "\\newlabel{e}{{3}{7}{Spirals}{equation.2.3}{}}\n"
                "\\newlabel{e@cref}{{[equation][3][]3}{[1][7][]7}}\n"
                "\\bibcite{moss}{1}\n"
                "\\bibcite{leaf}{{2}{2021}{{Leaf}}{{}}}\n")
        self.assertEqual(text, "sections 2 and 2.1 and Equation (3), (3), "
                               "Shells, page 7, Leaf [2], [1, p. 2], and ??.")


class ChapterTest(TextCase):
    def test_chapters_appendix_and_front_matter(self):
        result = self.text(
            "\\title{Garden Snails}\\maketitle\n"
            "\\include{intro}\n\\chapter*{Interlude}\nRain.\n\\appendix\n"
            "\\chapter{Proofs}\n\\label{app:proofs}\nSee \\cref{sec:shells}."
            "\n\\bibliographystyle{plain}\n\\bibliography{refs}",
            preamble="\\usepackage{cleveref}\n", documentclass="report",
            aux=MAIN_AUX, files={
                "intro.aux": INTRO_AUX,
                "intro.tex": "\\chapter{Introduction}\n\\section{Snail "
                             "shells}\\label{sec:shells}\nSee "
                             "\\cref{app:proofs}.\n"})
        self.assertEqual([(c.name, c.title, c.text) for c in result.chapters],
                         [("0-front-matter.txt", "Front matter",
                           "Garden Snails"),
                          ("1-introduction.txt", "1 Introduction",
                           "1 Introduction\n\n1.1 Snail shells\n\n"
                           "See appendix A."),
                          ("interlude.txt", "Interlude", "Interlude\n\nRain."),
                          ("A-proofs.txt", "A Proofs",
                           "A Proofs\n\nSee section 1.1.")])
        self.assertEqual(result.warnings, [])

    def test_numbers_from_the_table_of_contents(self):
        # In a book's front matter, \chapter has no number.
        result = self.text(
            "\\frontmatter\n\\chapter{Preface}\nHi.\n\\mainmatter\n"
            "\\part{Basics}\n\\chapter[Snails]{Snails in \\emph{gardens}}\n"
            "\\section{Moss}\n\\backmatter\n\\chapter{Afterword}\nBye.",
            documentclass="book", aux=(
                "\\@writefile{toc}{\\contentsline {chapter}{Preface}{v}}\n"
                "\\@writefile{toc}{\\contentsline {part}{\\numberline {I}"
                "Basics}{1}}\n"
                "\\@writefile{toc}{\\contentsline {chapter}{\\numberline {1}"
                "Snails}{3}}\n"
                "\\@writefile{toc}{\\contentsline {section}{\\numberline "
                "{1.1}Moss}{3}}\n"
                "\\@writefile{toc}{\\contentsline {chapter}{Afterword}{5}}\n"))
        self.assertEqual([(c.name, c.text) for c in result.chapters],
                         [("preface.txt", "Preface\n\nHi."),
                          ("1-snails.txt", "Part I: Basics\n\n1 Snails in "
                           "gardens\n\n1.1 Moss"),
                          ("afterword.txt", "Afterword\n\nBye.")])

    def test_without_aux_headings_and_captions_are_counted(self):
        result = self.text(
            "\\chapter{Ünïcode ünd Snails!}\n\\begin{figure}\\caption{A.}"
            "\\end{figure}\n\\chapter*{Notes}\n\\chapter*{Notes}\n"
            "\\chapter{Two}\n\\begin{figure}\\caption{B.}\\end{figure}\n"
            "\\section{S}\n\\ref{x} \\cite{y}",
            documentclass="report")
        self.assertEqual([c.name for c in result.chapters],
                         ["1-unicode-und-snails.txt", "notes.txt",
                          "notes-2.txt", "2-two.txt"])
        # The citation has no number, so it is left out.
        self.assertEqual(result.chapters[3].text,
                         "2 Two\n\nFigure 2.1: B.\n\n2.1 S\n\n??")
        self.assertEqual(result.warnings, [
            "main.aux not found: compile the paper (or point --aux to its "
            ".aux file) to get the numbers of references and citations; "
            "until then, references print ?? and citations are left out"])

    def test_chapters_that_hold_only_a_list_get_no_file(self):
        # A chapter with only the table of contents, a list of figures, or
        # the bibliography gets no file; an empty one, as notes to be
        # written, keeps its file.
        result = self.text(
            "\\chapter*{Contents}\\tableofcontents\n"
            "\\chapter*{Figures}\n% none yet\n\\listoffigures\\clearpage\n"
            "\\chapter*{Notes}\n\\chapter{Snails}\nMoss.\n"
            "\\chapter*{Contents of the shell}\nA spiral.\n\n"
            "\\tableofcontents\n\\chapter*{References}\n"
            "\\bibliography{refs}\n\\chapter*{Algorithms}\\listofalgorithms\n"
            "\\chapter*{Symbols}\\printnomenclature[2cm]\n"
            "\\chapter*{Snail kinds}\\listof{snail}{Snail kinds}\n",
            documentclass="report")
        self.assertEqual([c.name for c in result.chapters],
                         ["notes.txt", "1-snails.txt",
                          "contents-of-the-shell.txt"])

    def test_stale_and_missing_aux(self):
        main = self.project({"main.tex": "\\begin{document}\n\\ref{a} "
                                         "\\cite{b}\n\\end{document}\n",
                             "main.aux": "\\newlabel{c}{{1}{1}}\n"})
        os.utime(main.with_suffix(".aux"), (1e9, 1e9))
        result = document(load(main), Config())
        self.assertEqual(result.chapters[0].text, "??")
        self.assertEqual(result.warnings, [
            "main.aux is older than main.tex: compile the paper again to "
            "update the numbers",
            "labels not in main.aux, printed as ??: a",
            "citations not in main.aux, left out (check the text around "
            "them): b"])
        with self.assertRaises(FileNotFoundError):
            document(load(main), Config(), aux=main.parent / "build/main.aux")

    def test_biblatex_numbers_from_the_bbl(self):
        aux = "\\abx@aux@cite{0}{moss}\n"
        result = self.text(
            "\\cite{moss,leaf} and \\textcite{moss}.\n\\begin{refsection}\n"
            "\\cite{moss}.\n\\end{refsection}\nAgain \\cite{leaf}.",
            preamble="\\usepackage{biblatex}\n", aux=aux,
            files={"main.bbl": BBL})
        self.assertEqual(result.chapters[0].text,
                         "[2, 1] and Moss and Lichen [2]. [1]. Again [1].")
        self.assertEqual(result.warnings, [])
        # refsection=chapter: each chapter numbers its citations anew.
        result = self.text("\\cite{moss}\n\\chapter{A}\n\\cite{moss}",
                           preamble="\\usepackage[refsection=chapter]"
                                    "{biblatex}\n", aux=aux,
                           files={"main.bbl": BBL}, documentclass="report")
        self.assertEqual([c.text for c in result.chapters],
                         ["[2]", "1 A\n\n[1]"])

    def test_biblatex_without_numbers(self):
        cases = [("", {}, "main.bbl not found: run biber (as latexmk does) "
                          "to get the numbers of citations; texlens leaves "
                          "citations out"),
                 ("[style=authoryear]", {"main.bbl": BBL},
                  "the biblatex style authoryear does not number citations: "
                  "texlens leaves them out")]
        for options, files, warning in cases:
            with self.subTest(options=options):
                result = self.text("Moss~\\cite{moss}.",
                                   preamble=f"\\usepackage{options}"
                                            "{biblatex}\n",
                                   aux="\\abx@aux@cite{0}{moss}\n",
                                   files=files)
                self.assertEqual(result.chapters[0].text, "Moss.")
                self.assertEqual(result.warnings, [warning])


class WriteTest(TextCase):
    def test_files_and_command_line(self):
        main = self.project({
            "main.tex": "\\documentclass{report}\n\\begin{document}\n"
                        "\\chapter{Moss}\nGreen moss.\n\\end{document}\n"})
        out = main.parent / "txt"
        code, stdout, err = run("text", str(main), "--output-dir", str(out))
        self.assertEqual((code, stdout), (0, ""))
        self.assertIn(f"{out / '1-moss.txt'}: 4 words", err)
        self.assertIn("warning: main.aux not found", err)
        self.assertEqual((out / "1-moss.txt").read_text(encoding="utf-8"),
                         "1 Moss\n\nGreen moss.\n")
        code, stdout, _ = run("text", str(main), "--output-dir", str(out),
                              "--json")
        self.assertEqual(json.loads(stdout)["text"],
                         [{"file": str(out / "1-moss.txt"),
                           "title": "1 Moss", "words": 4}])
        code, _, err = run("text", str(main), "--aux", str(out / "x.aux"))
        self.assertEqual(code, 2)
        self.assertIn("x.aux: No such file or directory", err)

    def test_files_of_the_paper_are_never_overwritten(self):
        # main.txt, which the paper inputs, is also the name of its text.
        main = self.project({
            "main.tex": "\\begin{document}\n\\input{main.txt}\n"
                        "\\end{document}\n",
            "main.txt": "Moss.\n"})
        doc = load(main)
        with self.assertRaises(FileExistsError):
            write_text(document(doc, Config()), main.parent, doc)
        code, _, err = run("text", str(main), "--output-dir",
                           str(main.parent))
        self.assertEqual(code, 2)
        self.assertIn("is a file of the paper", err)
        self.assertEqual((main.parent / "main.txt").read_text(), "Moss.\n")


@needs_latex
class CompiledTest(ProjectCase):
    """A mock report compiled with latexmk, for a real .aux file."""

    def test_numbers_match_the_pdf(self):
        main = self.project({
            "main.tex": (
                "\\documentclass{report}\n\\usepackage{amsmath}\n"
                "\\usepackage[numbers]{natbib}\n\\usepackage{hyperref}\n"
                "\\begin{document}\n\\include{shells}\n\\appendix\n"
                "\\include{data}\n"
                "\\begin{thebibliography}{9}\n"
                "\\bibitem[Moss(2020)]{moss} M. Moss. Moss. 2020.\n"
                "\\end{thebibliography}\n\\end{document}\n"),
            "shells.tex": (
                "\\chapter{Shells}\n\\section{Spirals}\\label{sec:spirals}\n"
                "Snails~\\citep{moss} turn, as \\citet{moss} found in "
                "\\autoref{app:data}.\n"
                "\\begin{equation}\nv = d \\label{eq:v}\n\\end{equation}\n"
                "\\begin{figure}[t]\\caption{A shell.}\\label{fig:s}"
                "\\end{figure}\nSee \\eqref{eq:v} and \\autoref{fig:s}.\n"),
            "data.tex": "\\chapter{Data}\\label{app:data}\nSee "
                        "\\autoref{sec:spirals}.\n"})
        build = subprocess.run(["latexmk", "-pdf", "-interaction=nonstopmode",
                                main.name], cwd=main.parent,
                               capture_output=True, text=True)
        self.assertTrue(main.with_suffix(".pdf").is_file(), build.stdout)
        result = document(load(main), Config())
        self.assertEqual([(c.name, c.text) for c in result.chapters], [
            ("1-shells.txt",
             "1 Shells\n\n1.1 Spirals\n\nSnails [1] turn, as Moss [1] found "
             "in Appendix A.\nv = d (1.1)\n\nFigure 1.1: A shell.\n\n"
             "See (1.1) and Figure 1.1."),
            ("A-data.txt", "A Data\n\nSee section 1.1.")])
        self.assertEqual(result.warnings, [])


if __name__ == "__main__":
    unittest.main()
