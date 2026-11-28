"""Command-line interface."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import textwrap
from collections import Counter
from dataclasses import asdict

from . import __version__
from .config import (CONFIG_NAME, ConfigError, apply_overrides, find_config,
                     load_config, validate)
from .diff import DiffError, build
from .listing import entries, macros
from .plaintext import NoAbstractError, abstract, document, write_text
from .source import find_main, load
from .words import TeXcountError, count_words


def _main_and_config(parser: argparse.ArgumentParser):
    parser.add_argument("main", nargs="?", help="main .tex file or its "
                        "directory (default: main.tex, or the only .tex file "
                        "with \\documentclass in the current directory)")
    parser.add_argument("--config", metavar="FILE",
                        help=f"settings file (default: {CONFIG_NAME} next to "
                        "the main file)")


def _conditionals(group):
    group.add_argument("--false-if", action="append", metavar="NAME",
                       help="a conditional to treat as false, e.g. iffinal")
    group.add_argument("--true-if", action="append", metavar="NAME",
                       help="a conditional to treat as true")


def _common(parser: argparse.ArgumentParser):
    _main_and_config(parser)
    group = parser.add_argument_group("macros (add to the settings file)")
    group.add_argument("--note", action="append", metavar="NAME",
                       help="a macro for notes to coauthors, without the "
                       "backslash, e.g. fixme for \\fixme (\\todo is one by "
                       "default); repeatable")
    group.add_argument("--change", action="append", metavar="NAME",
                       help="a macro marking revised text, e.g. rev for "
                       "\\rev; repeatable")
    group.add_argument("--ignore", action="append", metavar="NAME",
                       help="a macro whose arguments are not words; use "
                       "NAME:N for N arguments; repeatable")
    group.add_argument("--word", action="append", metavar="NAME=N",
                       help="a macro that prints N words, e.g. sys=1; "
                       "repeatable")
    _conditionals(group)
    parser.add_argument("--json", action="store_true",
                        help="print machine-readable JSON")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="texlens",
        description="A lens on your TeX, without the clutter: count the "
        "words of your paper, list its notes to coauthors and revised "
        "passages, print its abstract or write the whole paper as plain "
        "text, and build a PDF of its changes since a commit. Text that never "
        "reaches the PDF (\\iffalse, \\if 0, false \\newif switches, comment "
        "environments) is left out.")
    parser.add_argument("--version", action="version",
                        version=f"texlens {__version__}")
    sub = parser.add_subparsers(dest="command", metavar="command")
    sub.required = True

    words = sub.add_parser("words", help="count the words of the abstract "
                           "and main text (needs TeXcount)",
                           description="Count the words of the abstract and "
                           "main text, excluding references, appendices, "
                           "captions, and formulas. TeXcount does the "
                           "counting, on the text without its hidden parts.")
    _common(words)
    words.add_argument("--start", action="append", metavar="MARKER",
                       help="where counting starts, e.g. '\\maketitle' "
                       "(default: '\\begin{abstract}'); repeatable")
    words.add_argument("--stop", action="append", metavar="MARKER",
                       help="where counting stops (default: the first of "
                       "\\appendix, \\bibliography, ...); repeatable")
    words.add_argument("--captions", action="store_true", default=None,
                       help="also count figure and table captions")
    words.add_argument("--math", action="store_true", default=None,
                       help="count each formula as one word")
    words.add_argument("--no-footnotes", dest="footnotes",
                       action="store_false", default=None,
                       help="do not count footnotes")
    words.add_argument("--texcount", metavar="CMD",
                       help="TeXcount command (default: $TEXLENS_TEXCOUNT "
                       "or texcount)")
    words.add_argument("--keep", metavar="FILE",
                       help="save the flattened text given to TeXcount")

    for name, text in (("notes", "list notes to coauthors (note macros) "
                        "outside hidden text"),
                       ("changes", "list revised passages (change macros) "
                        "outside hidden text")):
        p = sub.add_parser(name, help=text, description=text.capitalize()
                           + ".")
        _common(p)
        p.add_argument("--full", action="store_true",
                       help="show complete texts instead of one line each")
        p.add_argument("--summary", action="store_true",
                       help="only show totals per section")

    p = sub.add_parser("macros", help="list the paper's macros and how the "
                       "word count treats them",
                       description="List the macros defined in the project, "
                       "how often the main text uses them, and how the word "
                       "count treats them.")
    _common(p)

    p = sub.add_parser("abstract", help="print the abstract as plain text, "
                       "for submission forms",
                       description="Print the abstract as plain text, ready "
                       "to paste into a submission form: without hidden "
                       "text, notes, or formatting, and with the paper's "
                       "simple macros, such as \\sys, replaced by what they "
                       "print.")
    _common(p)

    p = sub.add_parser("text", help="write the paper as plain text, one .txt "
                       "file per chapter",
                       description="Write the paper as plain text: one .txt "
                       "file per chapter, plus one for the text before the "
                       "first chapter, or a single file if the paper has no "
                       "chapters. As for abstract, hidden text, notes, and "
                       "formatting are left out; so are figures and tables "
                       "(but not their captions) and the bibliography. "
                       "References and citations print the numbers of the "
                       "PDF, from the .aux file of the compiled paper.")
    _common(p)
    p.add_argument("--output-dir", metavar="DIR",
                   help="where to write the files (default: MAIN_text in the "
                   "current directory)")
    p.add_argument("--aux", metavar="FILE",
                   help="the .aux file of the compiled paper (default: "
                   "MAIN.aux next to the main file), e.g. build/main.aux if "
                   "latexmk writes to build")

    p = sub.add_parser("diff", help="build a PDF with the changes since a "
                       "commit in red (needs latexdiff and latexmk)",
                       description="Build a PDF of the paper as committed "
                       "(HEAD), with every change since the BASE commit in "
                       "red: added text, new citations and references, new "
                       "footnotes. Deleted text is left out, unless "
                       "--show-deletions. Only committed files are used, and "
                       "the working tree is not touched. Exits with 1 when "
                       "something may be unmarked (see the warnings).")
    p.add_argument("base", help="the commit to compare with, e.g. a hash, a "
                   "tag, or HEAD~3")
    _main_and_config(p)
    _conditionals(p)
    p.add_argument("--show-deletions", action="store_true",
                   help="print deleted text in red, struck through")
    p.add_argument("-o", "--output", metavar="FILE",
                   help="the PDF to write (default: "
                   "MAIN_revision_BASE_DDMM.pdf in the current directory)")
    p.add_argument("--keep", action="store_true",
                   help="keep the build directory and print its path")
    return parser


def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):  # print any text the paper has
            stream.reconfigure(errors="replace")
    args = build_parser().parse_args(argv)
    try:
        return _run(args)
    except BrokenPipeError:  # e.g. texlens comments | head
        try:
            os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        except (OSError, ValueError):
            pass
        return 1
    except (ConfigError, TeXcountError, NoAbstractError, DiffError) as e:
        print(f"texlens: {e}", file=sys.stderr)
        return 2
    except OSError as e:
        message = (f"{e.filename}: {e.strerror}" if e.filename and e.strerror
                   else str(e))
        print(f"texlens: {message}", file=sys.stderr)
        return 2


def _run(args) -> int:
    main_file = find_main(args.main)
    cfg = load_config(find_config(main_file, args.config))
    cfg = validate(apply_overrides(cfg, args))
    if args.command == "diff":
        return _diff(main_file, cfg, args)
    doc = load(main_file, cfg.false_ifs, cfg.true_ifs,
               cfg.hidden_environments)
    run = {"words": _words, "notes": _entries, "changes": _entries,
           "abstract": _abstract, "text": _text, "macros": _macros}
    return run[args.command](doc, cfg, args)


def _abstract(doc, cfg, args) -> int:
    result = abstract(doc, cfg)
    if _report(args, result.text, doc.warnings + result.warnings):
        return 0
    print(result.text)
    # On the standard error, so that `texlens abstract | pbcopy` copies
    # only the abstract.
    print(f"\n({_count(result.words(), 'word')}, "
          f"{_count(len(result.text), 'character')})", file=sys.stderr)
    return 0


def _text(doc, cfg, args) -> int:
    result = document(doc, cfg, args.aux)
    paths = write_text(result, args.output_dir or f"{doc.main.stem}_text",
                       doc)
    files = [{"file": str(path), "title": chapter.title,
              "words": chapter.words()}
             for path, chapter in zip(paths, result.chapters)]
    if _report(args, files, doc.warnings + result.warnings):
        return 0
    for f in files:  # on the standard error, as for abstract
        print(f"{f['file']}: {_count(f['words'], 'word')}", file=sys.stderr)
    return 0


def _warn(warnings):
    for w in warnings:
        print(f"warning: {w}", file=sys.stderr)


def _diff(main_file, cfg, args) -> int:
    result = build(main_file, args.base, cfg,
                   show_deletions=args.show_deletions, keep=args.keep,
                   output=args.output)
    _warn(result.warnings)
    return 1 if result.warnings else 0


def _report(args, result, warnings) -> bool:
    """Print the warnings, and with --json the result; whether it did."""
    _warn(warnings)
    if args.json:
        print(json.dumps({args.command: result, "warnings": warnings},
                         indent=2, default=asdict))  # e.g. Entry or Macro
    return args.json


def _words(doc, cfg, args) -> int:
    result = count_words(doc, cfg, args.texcount, args.keep)
    counts = asdict(result)
    del counts["warnings"]
    if _report(args, counts, result.warnings):
        return 0
    print(f"Counted from {result.start} to {result.stop}.")
    rows = [("Words in text", result.text, True),
            ("Words in headings", result.headers, True),
            ("Words in captions", result.captions, cfg.captions),
            ("Formulas", result.inline_math + result.display_math, cfg.math),
            ("Word count", result.total, True)]
    for label, value, counted in rows:
        note = "" if counted else "  (not counted)"
        print(f"  {label + ':':<20}{value:>8}{note}")
    return 0


def _entries(doc, cfg, args) -> int:
    kind = args.command
    noun = kind[:-1]  # note or change
    specs = getattr(cfg, kind)  # cfg.notes or cfg.changes
    if not specs:
        raise ConfigError(f"no {noun} macros configured; use --{noun} NAME "
                          f"or [macros] {kind} in {CONFIG_NAME}")
    found = entries(doc, specs)
    if _report(args, found, doc.warnings):
        return 0
    if not args.summary:  # the list, then the totals
        width = shutil.get_terminal_size((100, 20)).columns
        for e in found:
            print(f"{e.file}:{e.line}  [{e.section}]  \\{e.macro}")
            if args.full:
                print(textwrap.indent(textwrap.fill(e.text, width - 4),
                                      "    "))
            else:
                print("    " + textwrap.shorten(e.text, width - 4,
                                                placeholder=" ..."))
    per_macro = Counter(e.macro for e in found)
    macros_text = ", ".join(f"\\{m}: {n}" for m, n in per_macro.items())
    print(_count(len(found), noun) + (f" ({macros_text})" if found else ""))
    if args.summary:  # the totals, then each section's
        sections = {}
        for e in found:
            n, w = sections.get(e.section, (0, 0))
            sections[e.section] = (n + 1, w + e.words)
        for section, (n, w) in sections.items():
            print(f"  {section}: {_count(n, noun)}, about "
                  f"{_count(w, 'word')}")
    return 0


def _count(n: int, noun: str) -> str:
    return f"{n} {noun}{'' if n == 1 else 's'}"


def _macros(doc, cfg, args) -> int:
    found = macros(doc, cfg)
    if _report(args, found, doc.warnings):
        return 0
    if not found:
        print("No macros defined in the project.")
        return 0
    name_width = min(max(len(m.name) for m in found), 24) + 2
    print(f"{'macro':<{name_width}}{'args':>5}{'uses':>7}  treatment")
    for m in found:
        args_text = f"{m.args}" + (f"+{m.optional}" if m.optional else "")
        print(f"\\{m.name:<{name_width - 1}}{args_text:>5}{m.uses:>7}  "
              f"{m.treatment}")
    print(f"\nConfigure macros in {CONFIG_NAME} next to "
          f"{doc.main.name}, or with --note/--change/--ignore/--word.")
    return 0
