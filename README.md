<p align="center">
  <img src="https://raw.githubusercontent.com/rdeviti/texlens/main/assets/banner.svg" alt="texlens: a lens on your TeX, without the clutter" width="100%">
</p>

texlens reads the source of a LaTeX paper to set aside the clutter:
hidden text that never reaches the PDF (`%` comments, `\iffalse ... \fi`
blocks, `comment` environments), notes to coauthors, and markup such as the
labels in `\cref{...}`. Like LaTeX, it follows `\input` and similar commands,
but it does not run LaTeX itself (except to build the PDF of `texlens diff`).

Then, texlens can:

- **count words** (`texlens words`) in the abstract and the main text, for
  submission forms that ask for a word count;
- **list notes to coauthors** (`texlens notes`), such as the text of each
  `\todo{...}`, with its file, line, and section;
- **list revised passages** (`texlens changes`), such as the text of each
  `\rev{...}`, section by section, for example to write or check a list of
  changes for a revision;
- **print the abstract as plain text** (`texlens abstract`), with your macros
  expanded and without notes, citations, or formatting, ready to paste into a
  submission form;
- **list your macros** (`texlens macros`) and whether they are counted or not;
- **build a PDF of the changes** since a git commit (`texlens diff`), with
  the new text in red, for example to show reviewers what a revision
  changed.

> **Your paper stays on your computer.** texlens runs locally, makes no
> network connections, and it collects no data. It reads the files of your
> paper without changing them. With `texlens words`, it uses TeXcount, which
> also runs locally; it generates a temporary copy of the counted text and
> deletes it right after (`--keep FILE` saves a copy if you choose to do so).
> `texlens diff` works on temporary copies that it takes from git, and
> deletes them after writing the PDF (`--keep` keeps them).

## Why

[TeXcount](https://app.uio.no/ifi/texcount/), the standard LaTeX word counter
(Overleaf's word count runs it too), counts the source as written. It does
not evaluate conditionals, so it counts hidden text, such as the text in
`\iffalse ... \fi`, in `\if 0 ... \fi`, or under a `\newif` switch set to
false. It also counts notes to coauthors, such as `\todo{...}`, and the
labels in `\cref{...}` and other cleveref commands. Finally, it misses the
words that your own macros print, such as a system name put in
`\newcommand{\sys}{MyTool}`. A paper under revision tends to accumulate
hidden text and notes, so this difference can be large!

texlens generates a copy of your source without the hidden text and
passes it to TeXcount, together with rules for notes, references,
and your own macros.

## Install

texlens needs Python 3.10 or later. Install it with
[pipx](https://pipx.pypa.io/), which makes the `texlens` command available
everywhere:

```sh
pipx install texlens
```

If you do not have pipx: `brew install pipx` on macOS
or `sudo apt install pipx` on Debian and Ubuntu, then `pipx ensurepath`, and
open a new terminal. Plain pip works too: `pip install texlens`. To install
the development version instead, clone this repository and run
`pipx install .` in its directory.

Our command `texlens words` needs TeXcount, which comes with most TeX distributions:

- **macOS:** TeXcount comes with [MacTeX](https://www.tug.org/mactex/). If you
  have BasicTeX instead, add it with `sudo tlmgr install texcount`.
- **Linux:** on Debian and Ubuntu, run
  `sudo apt install texlive-extra-utils`. With a TeX Live installed from
  [tug.org](https://www.tug.org/texlive/), run `tlmgr install texcount`.
- **Windows:** TeXcount comes with TeX Live and MiKTeX.

Our command `texlens diff` needs git, a LaTeX distribution, and its tools
latexdiff and latexmk. They come with MacTeX, with a full TeX Live, and with
MiKTeX; on Debian and Ubuntu, run `sudo apt install latexdiff latexmk`.

To check that texlens is installed, run `texlens --version`.

## Quick start

In the directory of your paper, run:

```sh
texlens words
```

texlens finds your main file: `main.tex`, or else the only `.tex` file with
`\documentclass`. To choose it yourself, pass it as `texlens words paper.tex`
or `texlens words ~/papers/draft`.

In the same way, run `texlens notes` to list the notes to coauthors,
`texlens changes` for the revised passages, `texlens abstract` for the
abstract, and `texlens macros` for your macros. If your paper is in git,
`texlens diff HEAD~3` builds a PDF with the changes of the last three commits
in red.
Since most papers define custom macros (e.g., `\fixme{...}` for notes),
you can describe them with options or in a
[`texlens.toml`](#configuration) file. See the example below.

## How it works

1. texlens reads the main file and the files that it includes, and drops the
   hidden text (see [Which text texlens skips](#which-text-texlens-skips)).
   It keeps track of the file and line that each remaining line comes from.
2. For `words`, it runs TeXcount on the counted range, preceded by the
   packages that your preamble loads (TeXcount has rules for some of them,
   such as `\textcolor` in xcolor), your own `%TC:` instructions, and
   TeXcount rules for your macros. Where your instructions conflict with the
   settings of texlens, the settings win.
3. For `notes` and `changes`, it finds the calls of your macros, and numbers
   the sections as LaTeX does by default.
4. For `abstract`, it converts the text of the `abstract` environment (or of
   `\abstract{...}`) to plain text: it expands the macros that your preamble
   defines, keeps the text of formatting commands and changes, and drops
   notes, citations, and labels.
5. For `diff`, it takes two versions of the paper from git, compares the
   text that reaches the PDF paragraph by paragraph with latexdiff, and
   compiles the new version with the changes in red.

## Example

This repository includes a small paper,
[`tests/paper`](https://github.com/rdeviti/texlens/tree/main/tests/paper).
In the example, we define:

```latex
\newcommand{\sys}{Foo}                              % the name of the system
\newcommand{\fixme}[1]{\textcolor{green}{Fix: #1}}  % notes to coauthors
\newcommand{\rev}[1]{\textcolor{blue}{#1}}          % revised text
```

The commands below run in its directory.

### Tell texlens about your macros: `texlens macros`

Start with `texlens macros`. It lists the macros that the paper defines with
`\newcommand`, `\def`, `\NewDocumentCommand`, or similar commands, how
many arguments each takes (`1+1` means one mandatory and one optional
argument), how often the main text uses it, and if `texlens words` counts
it or not.

```console
$ texlens macros
macro          args   uses  treatment
\rev              1      3  arguments counted as text
\sys              0      2  no words counted
\fixme            1      1  arguments counted as text
\finalversion     0      0  no words counted

Configure macros in texlens.toml next to main.tex, or with --note/--change/--ignore/--word.
```

If you do not customize the settings of a macro, then the arguments are counted as text
by default, while a macro without arguments adds no words. In
this example, the notes in `\fixme` are counted, while the word printed by `\sys`
is not. To change this default behaviour, specify a setting:

| Setting | Treatment |
|---|---|
| `--note NAME` | note: not counted |
| `--change NAME` | change: counted |
| `--ignore NAME` | arguments not counted |
| `--word NAME=N` | counts as N words |
| `[macros.rules]` | TeXcount rule ... |

`\todo` is a note, and reference macros such as `\cref` are ignored, without
any setting. [Command-line options](#command-line-options) explains each
setting. With the settings in the example above, the table becomes:

```console
$ texlens macros --note fixme --change rev --word sys=1
macro          args   uses  treatment
\rev              1      3  change: counted
\sys              0      2  counts as 1 word
\fixme            1      1  note: not counted
\finalversion     0      0  no words counted

Configure macros in texlens.toml next to main.tex, or with --note/--change/--ignore/--word.
```

Instead of passing these options every time, write them once in a
`texlens.toml` file next to the main file:

```toml
[macros]
notes = ["fixme"]
changes = ["rev"]

[macros.words]
sys = 1
```

### Count words: `texlens words`

```console
$ texlens words --note fixme --change rev --word sys=1
Counted from \begin{abstract} to \bibliographystyle.
  Words in text:            28
  Words in headings:         3
  Words in captions:         1  (not counted)
  Formulas:                  1  (not counted)
  Word count:               31
```

The word count adds up the lines not marked "(not counted)". Without the three
settings, it would be 32: the three words of the note would be counted, and
the two `\sys` would not. [What `texlens words` counts](#what-texlens-words-counts)
explains the defaults and how to change them.

### List notes to coauthors: `texlens notes`

`texlens notes` prints the text of every note in the paper: the argument of
each `\todo{...}`, and of each macro with the `--note` setting.

```console
$ texlens notes --note fixme
main.tex:22  [1 Intro]  \fixme
    should not count
sections/method.tex:6  [2 Method]  \todo
    a note
2 notes (\fixme: 1, \todo: 1)
```

Each note shows its file, line, section, and macro, followed by its text.
Notes in hidden text are not listed, since they never reach the PDF. Before
you submit, `texlens notes` should print `0 notes`!

Long notes are cut to one line; `--full` prints them in full, and `--summary`
prints only the number of notes per section.

### List revised passages: `texlens changes`

`texlens changes` prints the text marked by the macros with the `--change`
setting, such as `\rev{...}`:

```console
$ texlens changes --change rev
main.tex:23  [1 Intro]  \rev
    four five
sections/method.tex:2  [2 Method]  \rev
    thirteen fourteen
2 changes (\rev: 2)
```

A `\rev` inside another `\rev` is part of the outer passage: in this paper,
`\rev{thirteen \rev{fourteen}}` is one passage.

With `--summary`, texlens prints only the number of passages in each section,
and an estimate of their words. This helps to write or check a list of
changes:

```console
$ texlens changes --change rev --summary
2 changes (\rev: 2)
  1 Intro: 1 change, about 2 words
  2 Method: 1 change, about 2 words
```

As for `notes`, `--full` prints long passages in full.

### Copy the abstract: `texlens abstract`

Submission forms often ask for the abstract as plain text. `texlens abstract`
prints it as the PDF shows it, without LaTeX markup:

```console
$ texlens abstract
warning: formatting removed; add it back if the form accepts it: \emph{tiny}
Alpha beta gamma. We present Foo, a tiny paper—for “testing”.

(10 words, 61 characters)
```

The source of this abstract is:

```latex
Alpha beta gamma. We present \sys{}, a \emph{tiny} paper---for ``testing''.
```

texlens expands the macros that the paper defines, here `\sys`, and keeps
the text of formatting commands such as `\emph` and `\textcolor`, of changes
such as `\rev{...}`, and of URLs. It drops notes, citations, labels, and
footnotes, and turns LaTeX characters into the characters they print: `---`
into —, ``` ``...'' ``` into “...”, `\'e` into é, and `~` into a space.
Simple math becomes text too, as `$O(n^2)$` becomes O(n²). texlens keeps
the paragraphs, separated by blank lines.

texlens also warns:

- about the formatting that it removes, such as `\emph`, `\textbf`, and
  math, so that you can add it back if the form accepts LaTeX or HTML;
- about text to check: a citation or a reference such as `\cref`, which it
  drops (rewrite the text around it), or a footnote;
- about what it cannot convert: math such as `$\frac{a}{b}$`, which it keeps
  as LaTeX, a conditional that it cannot evaluate, and macros that it does
  not know.

The counts of words and characters go to the error output, as the warnings
do, so `texlens abstract | pbcopy` on macOS copies only the abstract.

### Show what changed: `texlens diff`

For a revision, reviewers and coauthors often want to see what changed since
the version they read. If your paper is in git, `texlens diff BASE` builds
the PDF of the paper as committed (`HEAD`), with every change since the
commit `BASE` in red:

```console
$ texlens diff submitted
repository paper
  1a2b3c4 2026-03-01 Submitted version
  -> 9f8e7d6 2026-05-20 Address the reviews
  marked main.tex
  marked sections/method.tex
2 files with changes
compiling ...
wrote main_revision_1a2b3c4d_0103.pdf
```

`BASE` can be any commit: a hash, a tag such as `submitted` above, or
`HEAD~3`. The PDF is named after the main file, the base commit, and its
date (day and month); choose another name with `-o FILE`.

In red are the words that were added or changed, new citations and
references (`[4]`, `Figure 2`), new footnotes, including their marks, and
new paragraphs, figures, tables, and headings, including their entries in
the table of contents. Deleted text is left out, so the PDF has the same text
as the paper at `HEAD`; with `--show-deletions`, it is printed in red and
struck through instead. Text that moved, within a file or to another one, is
marked only where it was also edited, and so is a paragraph split in two or
two paragraphs merged into one.

texlens compares only the text that reaches the PDF: it leaves out comments,
hidden text, and the branches of `\newif` switches that the preamble turns
off (see [Which text texlens skips](#which-text-texlens-skips)). It compares
each file paragraph by paragraph, so that latexdiff does not match words
across paragraphs or figures, and then compiles the paper with latexmk, with
pdfLaTeX unless a `latexmkrc` next to the main file sets `$pdf_mode`.

A few things to know:

- **Committed files only.** texlens takes both versions from git into a
  temporary directory: your working tree is not touched, and changes that
  are not committed are left out.
- **Several repositories.** A paper may include files from another git
  repository, as in `\input{\shared/method}` with
  `\newcommand{\shared}{../shared-text}`. texlens finds every repository
  that the paper reads from. `BASE` may be a commit of any of them; each
  other repository is taken at its last commit not newer than `BASE`.
- **Not marked.** Changes in the preamble and in macro definitions (they
  show only through their effect), in figures, and in the bibliography (a
  new citation shows as a red number), as well as the text of deleted files,
  which has no place in the new version. Under `[diff] unmarked` in
  [`texlens.toml`](#the-settings-file), list files to take as they are, such
  as TikZ drawings kept in `.tex` files.
- **When something may be unmarked,** texlens warns and exits with status 1
  (the PDF is still written): when LaTeX reports errors, when an included
  file cannot be found, and when a `.tex` file next to the included ones
  changed although no version includes it. The last one catches files that
  your paper loads in a way texlens cannot follow, such as a macro that takes
  the file name. If the paper leaves such a file out on purpose, list it
  under `[diff] not_in_document`. texlens also warns about a file that
  includes itself, directly or through other files: it follows such a loop
  only once. LaTeX would never finish reading it, unless the file stops
  itself with `\endinput`, as include guards do.

## Configuration

### The settings file

texlens reads the settings in `texlens.toml`, next to your main file. All
keys are optional. This example shows every key:

```toml
[macros]
notes = ["fixme"]       # notes to coauthors: not counted, listed by `notes`
changes = ["rev"]       # revised text: counted, listed by `changes`
ignore = ["myref"]      # arguments are not words; "name:2" for two arguments

[macros.words]          # macros without arguments that print words
sys = 1

[macros.rules]          # any TeXcount rule, e.g. for the changes package
replaced = "[text,ignore]"
deleted = "[ignore]"

[conditionals]
false = ["iffinal"]     # conditionals to treat as false
true = []               # conditionals to treat as true
hidden_environments = ["comment"]

[count]
start = ['\begin{abstract}']
stop = ['\appendix', '\bibliographystyle', '\bibliography',
        '\printbibliography', '\begin{thebibliography}', '\end{document}']
footnotes = true        # count footnotes
captions = false        # count figure and table captions
math = false            # count each formula as one word

[diff]
not_in_document = ["response.tex"]  # files the paper leaves out on purpose
unmarked = ["figures/*.tex"]        # files to take as they are, unmarked
```

Write macro names without the backslash. Write LaTeX markers in single quotes
(TOML literal strings), so that their backslashes are kept as they are. The
values shown for `hidden_environments` and `[count]` are the defaults. The
macro lists add to the defaults (`\todo` is always a note); the other lists
replace them. A macro can be in only one of `notes`, `changes`, `ignore`, and
`rules`. The files under `[diff]` are paths relative to the main file's
directory, as texlens prints them; `*` matches any characters.

### Command-line options

Most settings also have a command-line option. For macros and conditionals,
the options add to the settings file; for the rest, they replace its values.
Options that take a name can be repeated, as in
`--note fixme --note ask`. `texlens <command> --help` lists the options of
each command.

| Option | In `texlens.toml` | Meaning |
|---|---|---|
| `--note NAME` | `[macros] notes` | `\NAME{...}` is a note to coauthors: its text is not counted, and `notes` lists it. `\todo` is always treated this way. |
| `--change NAME` | `[macros] changes` | `\NAME{...}` marks revised text: its text is counted, and `changes` lists it. |
| `--ignore NAME` | `[macros] ignore` | The argument of `\NAME` is not counted, as for a label or a key. Write `NAME:N` for a macro with N arguments. Reference macros such as `\cref`, `\autoref`, and `\eqref` are always ignored. |
| `--word NAME=N` | `[macros.words]` | `\NAME`, a macro without arguments, prints N words: for example, `--word sys=1` for `\newcommand{\sys}{MyTool}`. |
| — | `[macros.rules]` | A TeXcount rule, for macros that the options above do not cover: for example, `deleted = "[ignore]"` for the `\deleted{...}` macro of the changes package. See [TeXcount's documentation](https://ctan.org/pkg/texcount) for the syntax. |
| `--false-if NAME` | `[conditionals] false` | Treat the conditional `\NAME` as false: keep only its `\else` branch. Include the `if`, as in `--false-if iffinal` for `\iffinal`. |
| `--true-if NAME` | `[conditionals] true` | Treat the conditional `\NAME` as true: keep only the text before its `\else`. |
| — | `[conditionals] hidden_environments` | Environments whose content never reaches the PDF (default: `comment`). |
| `--start MARKER` | `[count] start` | Only for `words`: where counting starts, for example `--start '\section{Introduction}'` to skip the abstract. |
| `--stop MARKER` | `[count] stop` | Only for `words`: where counting stops, for example `--stop '\end{document}'` to also count the appendices. |
| `--captions` | `[count] captions = true` | Only for `words`: also count figure and table captions, and margin notes. |
| `--math` | `[count] math = true` | Only for `words`: count each formula as one word. |
| `--no-footnotes` | `[count] footnotes = false` | Only for `words`: do not count footnotes. |
| `--texcount CMD` | — | Only for `words`: run TeXcount with CMD, as in `--texcount "perl /path/to/texcount.pl"`. By default, texlens uses the `TEXLENS_TEXCOUNT` environment variable, or `texcount`. |
| `--keep FILE` | — | Only for `words`: save the text that texlens gives TeXcount, to check what is counted. |
| `--full`, `--summary` | — | Only for `notes` and `changes`: print the texts in full, or only the totals per section. |
| `--show-deletions` | — | Only for `diff`: print deleted text in red and struck through, instead of leaving it out. |
| `-o FILE`, `--output FILE` | — | Only for `diff`: the PDF to write, instead of `MAIN_revision_BASE_DDMM.pdf` in the current directory. |
| `--keep` | — | Only for `diff`: keep the temporary directory with both versions and the marked files, and print its path. |
| — | `[diff] not_in_document` | Only for `diff`: files that the paper leaves out on purpose, so that their changes do not cause a warning. |
| — | `[diff] unmarked` | Only for `diff`: included files to take as they are, without marking their changes. |
| `--config FILE` | — | Read the settings from FILE instead of the `texlens.toml` next to the main file. |
| `--json` | — | Print the result as JSON: an object with the result under the name of the command (as in `"notes": [...]`) and the list of `"warnings"`. |

### Which text texlens skips

As LaTeX does, texlens skips:

- `%` comments;
- the text inside `\iffalse ... \fi` and `\if 0 ... \fi`, keeping the `\else`
  branch, if any (`\iftrue` does the opposite, and `\unless` reverses
  either);
- the text under a switch defined with `\newif` and set to false: after
  `\newif\ifdraft` and `\draftfalse`, the text inside `\ifdraft ... \fi`
  (switches defined with `\let\ifdraft\iffalse` work too);
- the conditionals that you declare with `--false-if` and `--true-if`;
- the content of `comment` environments, of the environments hidden with the
  comment package's `\excludecomment`, and of those in `hidden_environments`;
- the files that `\includeonly` leaves out.

To find all the text, texlens follows `\input`, `\include`, `\subfile`,
`\import`, and `\subimport`. Of an included file that is a document of its
own (with the standalone or subfiles packages), it keeps only the text
between `\begin{document}` and `\end{document}`. It leaves verbatim text,
such as `\verb` and the content of `verbatim`, `lstlisting`, `minted`, and
`filecontents` environments, as it is. texlens warns when a conditional or a
`comment` environment is still open at the end of a file, and handles it as
LaTeX does.

### What `texlens words` counts

- **Range.** texlens counts from the first start marker (by default,
  `\begin{abstract}`, or `\begin{document}` if there is no abstract) to the
  first stop marker after it (by default, the first of the markers listed
  under `stop` in [the settings file](#the-settings-file)). Thus, the title,
  the authors, the references, and the appendices are not counted. Neither
  are keywords and ACM's classification concepts (`\ccsdesc`) and dates
  (`\received`), even when they come after the abstract; ACM's teaser figure
  counts as a figure. The first line of the output shows the markers that
  texlens used. texlens warns when a marker comes right after `\\`, as in
  `x\\appendix`, which LaTeX reads as a line break and the word "appendix".
- **Counted.** The words in the text, including footnotes, and in headings.
  As in TeXcount, the title of the abstract counts as a heading word, and a
  URL counts as one word if the preamble loads hyperref or url.
- **Not counted, unless you ask.** Figure and table captions and margin
  notes (`--captions`), and formulas (`--math`, which counts each formula as
  one word).
- **Never counted.** The content of tables (`tabular`), as in TeXcount; code,
  both inline (`\verb`, `\lstinline`) and in listings; and the ACM
  classification codes (`CCSXML`), which LaTeX does not print.
- **`%TC:ignore`.** As in TeXcount, the text between `%TC:ignore` and
  `%TC:endignore` is not counted. texlens warns when such a region hides more
  than about 20 words outside figures and tables, which usually means that
  `%TC:endignore` is missing or in the wrong place.

For everything else, TeXcount's own rules apply.

## Limitations

- **Other conditionals.** Some conditionals depend on information that
  texlens does not have: for example, `\ifpdf` depends on the TeX engine, and
  `\ifx\a\b` compares two macros. texlens keeps the text of both branches,
  unless you declare the conditional, as with `--true-if ifpdf` if you
  compile with pdfLaTeX. etoolbox toggles and booleans, such as
  `\iftoggle{draft}{...}{...}`, always keep both texts: they take the texts as
  arguments instead of ending with `\fi`, so they cannot be declared.
- **Switches set by macros.** texlens follows a `\newif` switch through the
  `\...true` and `\...false` commands written in your files, outside macro
  definitions. If one of your macros sets the switch, as in
  `\newcommand{\finalversion}{\draftfalse}`, texlens cannot know whether or
  when that macro runs, so it ignores the change. The same holds for switches
  set in a class, in a package, or on the command line. In these cases,
  declare the switch with `--true-if` or `--false-if`.
- **Section numbers.** In the output of `notes` and `changes`, texlens
  numbers the sections by counting `\section`, `\subsection`, and so on, as
  the standard classes do. If your class or preamble numbers them differently
  (for example, IEEEtran uses Roman numerals, and `\setcounter{section}{...}`
  changes the count), these numbers can differ from those in the PDF. File
  names and line numbers are always exact.

## Testing

The tests use Python's built-in `unittest` module. From the repository, run:

```sh
python -m unittest discover -s tests -t .
```

The tests cover:

- **reading a project:** following `\input`, `\include` (with
  `\includeonly`), `\subfile`, `\import`, and `\subimport`; missing,
  self-including, and deeply nested files; line endings and encodings;
  comments and escaped `%` signs; all the conditionals above, nested,
  declared, unclosed, or inside macro definitions, and macros that only look
  like conditionals; hidden and verbatim environments; and finding the main
  file;
- **listings:** finding macro calls with optional, multiple, and nested
  arguments, outside verbatim text; reading macro definitions; numbering
  sections, including starred sections, appendices, and the abstract;
  skipping notes in hidden text; and the table of macros;
- **settings:** the defaults, `texlens.toml` files (including invalid or
  contradictory ones), and command-line options;
- **word counts:** the counted range, the settings and rules given to
  TeXcount, `%TC:ignore` regions, and, with TeXcount, the counts of the test
  paper and of a paper without hidden text, which must equal TeXcount's own;
- **the abstract:** finding it (also in included files and in the
  preamble); expanding macros, with optional arguments, conditionals, and
  macros that never stop; notes, changes, citations, and references;
  formatting and its warning; accents, special characters, and math; lines
  joined by comments and paragraphs; broken LaTeX; and a realistic abstract;
- **the command line:** the output of each command, `--summary` and
  `--json`, warnings, and errors such as a missing main file or a missing
  TeXcount;
- **diff:** cleaning the text as LaTeX reads it (comments, verbatim text and
  URLs, hidden environments, switches inline and nested, other conditionals,
  and macros that only look like conditionals); following includes whose
  paths use macros, skipping hidden branches; aligning split, merged, moved,
  and new paragraphs; choosing the commits of two repositories; and, with
  LaTeX, building the PDF of a paper spread over two repositories, with the
  warnings for files that no version includes.

The tests that run TeXcount are skipped if it is not installed; set
`TEXLENS_REQUIRE_TEXCOUNT=1` to make them fail instead. Likewise, the tests
that build a PDF are skipped without git, latexmk, latexdiff, and pdfLaTeX;
set `TEXLENS_REQUIRE_LATEX=1` to make them fail instead. To use a specific
copy of TeXcount, set `TEXLENS_TEXCOUNT`, as described under
[Command-line options](#command-line-options). On Python 3.10, the tests that
read `texlens.toml` files need the tomli package, which `pip install .`
installs.

All tests pass with TeXcount 3.1.1 on Linux (Ubuntu 24.04), with Python 3.10
to 3.13, and on macOS 26, with Python 3.11. texlens has not been tested on
Windows yet.

## Contributing

Bug reports and pull requests are welcome, including new features that you
would find useful. A pull request should add tests for what it changes and
pass the whole test suite (see [Testing](#testing)), which GitHub also runs
on every pull request.

## License

Copyright 2026 Roberta De Viti.

texlens is released under the
[Apache License 2.0](https://github.com/rdeviti/texlens/blob/main/LICENSE). You may use,
modify, and redistribute it, also in proprietary software. If you
redistribute it, modified or not, include the
[LICENSE](https://github.com/rdeviti/texlens/blob/main/LICENSE) and
[NOTICE](https://github.com/rdeviti/texlens/blob/main/NOTICE) files, keep the copyright notices, and mark the files that
you change. Contributors also grant you a license to any of their patents
that texlens would otherwise infringe.

texlens runs [TeXcount](https://app.uio.no/ifi/texcount/), by Einar Andreas
Rødland, which is distributed separately under the LaTeX Project Public
License. texlens is not affiliated with TeXcount.
