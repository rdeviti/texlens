import shutil
import unittest

from texlens import diff
from texlens.config import Config

from .util import ProjectCase, RepoCase, needs_git, needs_latex, run

VALUES = {"long": True}
DOCUMENT = ("\\documentclass{article}\n\\begin{document}\nMoss.\n"
            "\\end{document}\n")


def quiet(*_):
    pass


class CleaningTest(unittest.TestCase):
    def test_comments_are_dropped(self):
        text = "% only a comment\nSnails. % slow\nShells.\n"
        self.assertEqual(diff.strip_comments(text), "Snails. %\nShells.\n")

    def test_percent_signs_that_are_not_comments(self):
        text = ("50\\% of snails, see \\url{https://example.com/a%20b}.\n"
                "\\begin{verbatim}\nx = 10 % 3\n\\end{verbatim}\n"
                "\\verb|%| stays.\n")
        self.assertEqual(diff.strip_comments(text), text)
        self.assertEqual(diff.strip_comments(text, mask=True),
                         text.replace("x = 10 % 3\n\\end{verbatim}", "\n"))

    def test_hidden_environments_and_if_0(self):
        hidden = diff._hidden_environments(["comment"])
        text = ("Moss.\n\n\\begin{comment}\nHidden moss.\n\\end{comment}\n\n"
                "\\if 0\nHidden rain.\n\\fi\nRain.\n")
        self.assertEqual(diff.normalise(text, {}, hidden),
                         "Moss.\n\n\nRain.\n")

    def test_switches_take_their_values(self):
        text = "A\n\\iflong\nLong.\n\\else\nShort.\n\\fi\n\nB\n"
        self.assertEqual(diff.resolve_switches(text, VALUES),
                         "A\nLong.\n\nB\n")
        self.assertEqual(diff.resolve_switches(text, {"long": False}),
                         "A\nShort.\n\nB\n")

    def test_inline_switch_keeps_the_paragraph_break(self):
        for text in ("Moss.\\iflong{} More moss.\\fi\n\nRain.\n",
                     "Moss.\\iflong\\else{} Less moss.\\fi\n\nRain.\n"):
            self.assertIn("%\n\nRain.", diff.resolve_switches(text, VALUES))

    def test_other_conditionals_are_kept_and_tracked(self):
        self.assertEqual(diff.resolve_switches(
            "\\ifdefined\\snail A\\else B\\fi\n", VALUES),
            "\\ifdefined\\snail A\\else B\\fi\n")
        self.assertEqual(diff.resolve_switches(
            "\\iflong\n\\ifx\\a\\b X\\else Y\\fi\n\\else\nZ\n\\fi\n", VALUES),
            "\\ifx\\a\\b X\\else Y\\fi\n")
        self.assertEqual(diff.resolve_switches(
            "\\iflong\n\\ifxetex A\\else B\\fi\n\\else\nC\n\\fi\n", VALUES),
            "\\ifxetex A\\else B\\fi\n")

    def test_macros_named_if_are_not_conditionals(self):
        for text in ("$a \\iff b$ \\iflong yes\\fi\n",
                     "\\ifthenelse{\\equal{a}{b}}{x}{y} \\iflong yes\\fi\n",
                     "\\ifsnail{x}{y} \\iflong yes\\fi\n"):
            self.assertEqual(diff.resolve_switches(text, VALUES),
                             text.replace("\\iflong ", "")
                             .replace("\\fi\n", "%\n"))

    def test_unbalanced_conditionals(self):
        with self.assertRaisesRegex(ValueError, r"\\ifsnail never closed"):
            diff.resolve_switches("\\ifsnail open\n", VALUES)

    def test_switch_values_from_the_preamble(self):
        preamble = ("\\newif\\iflong\\longtrue\\newif\\ifdraft\n"
                    "\\let\\ifquick\\iftrue\n")
        self.assertEqual(diff.switch_values(preamble),
                         {"long": True, "draft": False, "quick": True})

    def test_split_document(self):
        text = ("\\documentclass{article}\n% \\begin{document} not here\n"
                "\\begin{document}\nBody.\n\\end{document}\nAfter.\n")
        preamble, opening, body, end = diff.split_document(text)
        self.assertTrue(preamble.endswith("not here\n"))
        self.assertEqual((opening, body, end),
                         ("\\begin{document}", "\nBody.\n",
                          "\\end{document}\nAfter.\n"))
        self.assertEqual(diff.split_document("Only body.\n"),
                         ("", "", "Only body.\n", ""))


def document(preamble, body):
    return (preamble + "\n\\begin{document}\n" + body
            + "\n\\end{document}\n")


class WalkTest(ProjectCase):
    def walked(self, main_text, values=None, files=None):
        main_file = self.project({"main.tex": main_text, **(files or {})})
        found = diff.walk(main_file, values,
                          diff._hidden_environments(["comment"]))
        return found, main_file.parent.resolve()

    def test_paths_with_macros(self):
        cases = [
            (r"\newcommand{\srcdir}{parts/}", r"\input{\srcdir moss}"),
            (r"\newcommand{\srcdir}{parts/}", r"\input{\srcdir{}moss}"),
            (r"\newcommand{\srcdir}{parts}", r"\input{\srcdir/moss}"),
            (r"\newcommand\srcdir{parts}", r"\input{\srcdir/moss}"),
            (r"\def\srcdir{parts}", r"\input{\srcdir/moss}"),
            (r"\providecommand{\srcdir}{parts}", r"\input{\srcdir/moss}"),
            # A shorter macro name defined first must not eat the longer one.
            (r"\newcommand{\src}{x}\newcommand{\srcdir}{parts}",
             r"\input{\srcdir/moss}"),
        ]
        for define, include in cases:
            found, top = self.walked(document(define, include),
                                     files={"parts/moss.tex": "Moss.\n"})
            self.assertEqual(found.body, [top / "parts" / "moss.tex"],
                             include)

    def test_preamble_and_body(self):
        found, top = self.walked(
            document("\\input{setup}", "\\include{rain}"),
            files={"setup.tex": "\\newif\\iflong\\longtrue\n",
                   "rain.tex": "Rain.\n"})
        self.assertIn("\\longtrue", found.preamble)
        self.assertEqual(found.body, [top / "rain.tex"])
        self.assertEqual(found.files, [top / "main.tex", top / "setup.tex",
                                       top / "rain.tex"])

    def test_hidden_text_is_not_followed(self):
        found, _ = self.walked(document("", (
            "\\iflong\\input{a}\\else\\input{gone}\\fi\n"
            "\\iffalse\n\\input{gone}\n\\fi\n"
            "\\begin{comment}\n\\input{gone}\n\\end{comment}\n"
            "\\begin{verbatim}\n\\input{gone}\n\\end{verbatim}")),
            VALUES, files={"a.tex": "A.\n"})
        self.assertEqual([f.name for f in found.body], ["a.tex"])
        self.assertEqual(found.missing, [])

    def test_includes_with_a_parameter_note_their_directory(self):
        found, top = self.walked(
            document("\\newcommand{\\chap}[1]{\\input{parts/#1}}",
                     "\\chap{moss}"),
            files={"parts/moss.tex": "Moss.\n"})
        self.assertEqual((found.body, found.missing), ([], []))
        self.assertEqual(found.macro_dirs, [top / "parts"])

    def test_missing_includes(self):
        found, _ = self.walked(document("", "\\input{nowhere}"))
        self.assertEqual(found.missing, ["main.tex: \\input{nowhere}"])

    def test_include_loops_are_followed_once(self):
        found, top = self.walked(document("", "\\input{a}"), files={
            "a.tex": "A.\n\\input{b}\n",
            "b.tex": "B.\n\\input{a}\n\\input{main}\n"})
        self.assertEqual(found.body, [top / "a.tex", top / "b.tex"])
        self.assertEqual(found.loops, ["b.tex: \\input{a}",
                                       "b.tex: \\input{main}"])

    @unittest.skipUnless(shutil.which("kpsewhich"), "kpsewhich not found")
    def test_files_tex_finds_are_not_missing(self):
        found, _ = self.walked(document("\\input{glyphtounicode}", ""))
        self.assertEqual(found.missing, [])


class AlignTest(unittest.TestCase):
    PARAGRAPH = ("Garden snails come out after rain, when the ground is "
                 "soft. They feed on young leaves and leave silver trails "
                 "behind.")

    def kinds(self, old, new):
        return [kind for kind, _, _ in diff.plan(old, new)]

    def test_split_and_merged_paragraphs_are_one_group(self):
        split = self.PARAGRAPH.replace("soft. They", "soft.\n\nThey")
        self.assertEqual(self.kinds(self.PARAGRAPH, split), ["diff"])
        self.assertEqual(self.kinds(split, self.PARAGRAPH), ["diff"])

    def test_a_new_paragraph_is_not_absorbed(self):
        old = ("We count snails in two gardens. We report the number of "
               "snails for each of the gardens.")
        new = ("We count snails in two shady gardens.\n\nWe also weigh the "
               "shells for each of the snails, since weight tells the age.")
        self.assertEqual(self.kinds(old, new), ["diff", "new"])

    def test_moved_paragraphs(self):
        a, b = "Moss grows on the north wall.", "Rain fills the pond."
        plans = [diff.plan(f"{a}\n\n{b}\n", f"{b}\n"), diff.plan("", f"{a}\n")]
        diff.resolve_moves(plans, [])
        self.assertEqual([[kind for kind, _, _ in jobs] for jobs in plans],
                         [["moved", "same"], ["same"]])

    def test_new_blocks(self):
        block = diff.mark_new_block("\\section{Ponds}\nText.\\footnote{Note.}")
        self.assertIn("\\section{\\DIFblockred{}Ponds}", block)
        self.assertIn("\\DIFfnred\\footnote{\\DIFblockred{}Note.}", block)
        self.assertTrue(block.endswith("%\n\\DIFblockend{}"))
        block = diff.mark_new_block("\\begin{Verbatim}\nx\n\\end{Verbatim}")
        self.assertTrue(block.endswith("\\end{Verbatim}\n\\DIFblockend{}"))


SETUP = "\\newif\\iflong\n"
MAIN = r"""\documentclass{article}
\usepackage{hyperref}
\newcommand{\notesroot}{../fieldnotes/notes}
\input{\notesroot/src/setup}
\longtrue
\begin{document}
\title{Notes on Garden Snails}
\maketitle
Snails leave silver trails on the garden path.%s

\input{sections/shells}
\input{\notesroot/src/rain}
\end{document}
"""
SHELLS = r"""\section{Shells}

Most garden snails carry a %s shell with darker bands.

The shell grows in a spiral as the snail gets older.

Empty shells are common under the hedge in spring.

In France, many people eat snails, baked with garlic and parsley butter.
"""
RAIN = r"""\section{Rain}

\iflong
After rain, snails come out in %s numbers.
\else
Snails like rain.
\fi
"""


class Mock(RepoCase):
    """A report in one repository that includes notes from a second one."""

    def setUp(self):
        r = self.repos("report", "fieldnotes")
        self.report, self.notes = r["report"], r["fieldnotes"]
        self.main_file = self.report / "main.tex"
        self.notes_old = self.commit(self.notes, {
            "notes/src/setup.tex": SETUP, "notes/src/rain.tex": RAIN % "large",
            "tools/count.py": "print(1)\n"}, "2026-03-01 09:00")
        self.base = self.commit(self.report, {
            "main.tex": MAIN % "", "sections/shells.tex": SHELLS % "brown"},
            "2026-03-01 10:00")
        self.notes_new = self.commit(self.notes, {
            "notes/src/rain.tex": RAIN % "VERY large"}, "2026-03-05 09:00")
        shells = (SHELLS % "BROWN OR YELLOW").replace(
            "The shell grows in a spiral as the snail gets older.\n\n"
            "Empty shells are common under the hedge in spring.\n",
            "Empty shells are common under the hedge in spring.\n\n"
            "The shell grows in a spiral as the snail gets older.\n\n"
            "A NEW PARAGRAPH ABOUT REPAIRS.\\footnote{A NEW NOTE.}\n")
        self.head = self.commit(self.report, {
            "main.tex": MAIN % " THEY ALSO CLIMB WALLS.",
            "sections/shells.tex": shells}, "2026-03-05 10:00")


@needs_git
class CommitsTest(Mock):
    def choose(self, base):
        roots = {self.report: [], self.notes: []}
        return diff._choose_commits(roots, base, quiet)

    def test_base_in_the_main_repository(self):
        _, _, old, new = self.choose(self.base[:8])
        self.assertEqual(old, {self.report: self.base,
                               self.notes: self.notes_old})
        self.assertEqual(new, {self.report: self.head,
                               self.notes: self.notes_new})

    def test_base_in_the_other_repository(self):
        _, _, old, _ = self.choose(self.notes_new)
        self.assertEqual(old, {self.report: self.base,
                               self.notes: self.notes_new})

    def test_bad_bases(self):
        with self.assertRaisesRegex(diff.DiffError, "no such commit"):
            self.choose("0123abcd")
        with self.assertRaisesRegex(diff.DiffError, "several repositories"):
            self.choose("HEAD~1")
        with self.assertRaisesRegex(diff.DiffError, "no commit as old"):
            self.choose(self.notes_old)  # the report has no commit that old


@needs_latex
class BuildTest(Mock):
    def build(self, base, cfg=None, **options):
        output = self.report.parent / "out.pdf"
        result = diff.build(self.main_file, base, cfg or Config(), keep=True,
                            output=output, log=quiet, **options)
        self.addCleanup(shutil.rmtree, result.build_dir, ignore_errors=True)
        self.assertTrue(output.is_file())
        return result

    def marked(self, result, *path):
        return result.build_dir.joinpath("new", *path).read_text()

    def test_changes_are_marked_in_both_repositories(self):
        result = self.build(self.base[:8])
        self.assertEqual(result.warnings, [])
        main_text = self.marked(result, "report", "main.tex")
        self.assertIn("texlens diff markup", main_text)
        self.assertIn("\\DIFadd{THEY ALSO CLIMB WALLS.", main_text)
        shells = self.marked(result, "report", "sections", "shells.tex")
        self.assertIn("\\DIFadd{BROWN OR YELLOW }", shells)
        self.assertIn("\nThe shell grows in a spiral", shells)  # moved: black
        self.assertIn("\\DIFblockbegin{}A NEW PARAGRAPH ABOUT REPAIRS."
                      "\\DIFfnred\\footnote{\\DIFblockred{}A NEW NOTE.}",
                      shells)
        rain = self.marked(result, "fieldnotes", "notes", "src", "rain.tex")
        self.assertIn("\\DIFadd{VERY }", rain)
        self.assertNotIn("Snails like rain", rain)  # the hidden branch
        # The working trees are untouched.
        self.assertEqual(self.git(self.report, "status", "--porcelain"), "")

    def test_no_changes(self):
        result = self.build(self.head, show_deletions=True)
        self.assertEqual(result.warnings, [])
        self.assertNotIn("\\DIFadd", self.marked(result, "report", "sections",
                                                 "shells.tex"))

    def test_unreached_files_are_reported(self):
        self.commit(self.report, {
            "main.tex": (MAIN % "").replace(
                "\\begin{document}", "\\newcommand{\\loadpart}[1]"
                "{\\input{sections/#1}}\n\\begin{document}"),
            "sections/extra.tex": "Extra text.\n"}, "2026-03-06 10:00")
        code, out, err = run("diff", self.base[:8], str(self.main_file),
                             "-o", str(self.report.parent / "out.pdf"))
        self.assertEqual(code, 1, err)
        self.assertIn("warning: sections/extra.tex changed, but neither "
                      "version includes it", err)
        self.assertIn("wrote", out)
        cfg = Config(diff_not_in_document=["sections/extra.tex"])
        self.assertEqual(self.build(self.base[:8], cfg).warnings, [])

    def test_unmarked_files(self):
        cfg = Config(diff_unmarked=["sections/*"])
        result = self.build(self.base[:8], cfg)
        self.assertNotIn("\\DIF", self.marked(result, "report", "sections",
                                              "shells.tex"))


@needs_latex
class DiffCliTest(RepoCase):
    def test_not_in_a_repository(self):
        main_file = self.project({"main.tex": DOCUMENT})
        if diff.repo_root(main_file.parent) is not None:
            self.skipTest("the temporary directory is in a git repository")
        code, _, err = run("diff", "HEAD", str(main_file))
        self.assertEqual(code, 2)
        self.assertIn("texlens: main.tex is not in a git repository", err)

    def repo(self, files):
        main_file = self.project(files)
        self.git(main_file.parent, "init", "-q")
        self.commit(main_file.parent, {}, "2026-03-01 10:00")
        return main_file

    def test_the_output_must_be_a_new_pdf(self):
        main_file = self.repo({"main.tex": DOCUMENT})
        code, _, err = run("diff", "HEAD", str(main_file), "-o",
                           str(main_file))
        self.assertEqual(code, 2)
        self.assertIn("the output must be a new .pdf file", err)

    def test_include_loop_with_a_guard(self):
        # LaTeX reads snail.tex twice, and stops it with \endinput the
        # second time; texlens cannot tell, so it warns, but the PDF builds.
        main_file = self.repo({
            "main.tex": DOCUMENT.replace("Moss.", "\\input{snail}"),
            "snail.tex": "\\ifdefined\\seen\\endinput\\fi\n\\def\\seen{}\n"
                         "Slow.\n\\input{snail}\n"})
        code, out, err = run("diff", "HEAD", str(main_file), "-o",
                             str(main_file.parent / "out.pdf"))
        self.assertEqual(code, 1, err)
        self.assertIn("warning: include loop (old and new version), texlens "
                      "follows it only once: snail.tex: \\input{snail}", err)
        self.assertIn("wrote", out)


if __name__ == "__main__":
    unittest.main()
