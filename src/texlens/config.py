"""Settings: defaults, texlens.toml, and command-line overrides."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

CONFIG_NAME = "texlens.toml"

DEFAULT_START = [r"\begin{abstract}"]
DEFAULT_STOP = [r"\appendix", r"\bibliographystyle", r"\bibliography",
                r"\printbibliography", r"\begin{thebibliography}",
                r"\end{document}"]


class ConfigError(Exception):
    pass


@dataclass
class Config:
    # Macros. Names have no backslash; "name:N" means N mandatory arguments.
    notes: list[str] = field(default_factory=lambda: ["todo"])
    changes: list[str] = field(default_factory=list)
    ignore: list[str] = field(default_factory=list)
    words: dict[str, int] = field(default_factory=dict)
    rules: dict[str, str] = field(default_factory=dict)
    # Conditionals to evaluate, e.g. "ifdraft"; and environments to drop.
    false_ifs: list[str] = field(default_factory=list)
    true_ifs: list[str] = field(default_factory=list)
    hidden_environments: list[str] = field(
        default_factory=lambda: ["comment"])
    # What the word count covers.
    start: list[str] = field(default_factory=lambda: list(DEFAULT_START))
    stop: list[str] = field(default_factory=lambda: list(DEFAULT_STOP))
    footnotes: bool = True
    captions: bool = False
    math: bool = False
    # texlens diff: files (patterns relative to the main file's directory)
    # that the document leaves out on purpose, and files to take unmarked.
    diff_not_in_document: list[str] = field(default_factory=list)
    diff_unmarked: list[str] = field(default_factory=list)


def macro_name(name: str, with_count: bool = True) -> str:
    """A macro name without the backslash; with `with_count`, it may end
    in :N, for N mandatory arguments."""
    name = str(name).strip().lstrip("\\")
    pattern = r"[A-Za-z@]+(:\d+)?" if with_count else r"[A-Za-z@]+"
    if not re.fullmatch(pattern, name):
        raise ConfigError(f"invalid macro name: {name!r}")
    return name


def macro_spec(spec: str) -> tuple[str, int]:
    """"name" -> (name, 1); "name:2" -> (name, 2)."""
    name, _, count = spec.partition(":")
    return name, int(count) if count else 1


def conditional_name(name: str) -> str:
    name = str(name).strip().lstrip("\\")
    if not re.fullmatch(r"if[A-Za-z@]+", name):
        raise ConfigError(f"invalid conditional: {name!r} (expected e.g. "
                          "\"ifdraft\")")
    return name


def _toml(path: Path) -> dict:
    try:
        import tomllib
    except ModuleNotFoundError:  # Python < 3.11
        try:
            import tomli as tomllib
        except ModuleNotFoundError:
            raise ConfigError(f"reading {path.name} needs Python 3.11+ or "
                              "the tomli package (pip install tomli)")
    try:
        with open(path, "rb") as f:
            return tomllib.load(f)
    except tomllib.TOMLDecodeError as e:
        raise ConfigError(f"{path}: {e}")


def _list(value, where: str) -> list[str]:
    if not (isinstance(value, list) and all(isinstance(v, str)
                                            for v in value)):
        raise ConfigError(f"{where} must be a list of strings")
    return value


def _bool(value, where: str) -> bool:
    if not isinstance(value, bool):
        raise ConfigError(f"{where} must be true or false")
    return value


def _macros(value, where: str) -> list[str]:
    return [macro_name(n) for n in _list(value, where)]


def _conditionals(value, where: str) -> list[str]:
    return [conditional_name(n) for n in _list(value, where)]


def _table(valid, expected: str):
    """A reader of tables that map macro names to values."""
    def read(value, where: str) -> dict:
        if not isinstance(value, dict) or not all(map(valid, value.values())):
            raise ConfigError(f"[{where}] must map names to {expected}")
        return {macro_name(k, with_count=False): v for k, v in value.items()}
    return read


def _word_count(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) \
        and value >= 0


# The keys of each section, in the order they are read: the Config field
# that each one sets, and how its value is read.
_SCHEMA = {
    "macros": {"notes": ("notes", _macros), "changes": ("changes", _macros),
               "ignore": ("ignore", _macros),
               "words": ("words", _table(_word_count, "word counts")),
               "rules": ("rules", _table(lambda v: isinstance(v, str),
                                         "TeXcount rules such as "
                                         "\"[text,ignore]\""))},
    "conditionals": {"false": ("false_ifs", _conditionals),
                     "true": ("true_ifs", _conditionals),
                     "hidden_environments": ("hidden_environments", _list)},
    "count": {"start": ("start", _list), "stop": ("stop", _list),
              "footnotes": ("footnotes", _bool),
              "captions": ("captions", _bool), "math": ("math", _bool)},
    "diff": {"not_in_document": ("diff_not_in_document", _list),
             "unmarked": ("diff_unmarked", _list)},
}


def load_config(path: Path | None) -> Config:
    """Defaults, updated from a texlens.toml file if `path` is given.

    Macro lists add to the defaults (\\todo is always a note); the other
    lists replace them.
    """
    cfg = Config()
    if path is None:
        return cfg
    data = _toml(path)
    for section, values in data.items():
        if section not in _SCHEMA or not isinstance(values, dict):
            raise ConfigError(f"{path.name}: unknown section [{section}]")
        unknown = set(values) - set(_SCHEMA[section])
        if unknown:
            raise ConfigError(f"{path.name}: unknown key(s) in [{section}]: "
                              + ", ".join(sorted(unknown)))
    for section, keys in _SCHEMA.items():
        values = data.get(section, {})
        for key, (name, read) in keys.items():
            if key in values:
                value = read(values[key], f"{section}.{key}")
                if read is _macros:  # macro lists add to the defaults
                    value = _merge(getattr(cfg, name), value)
                setattr(cfg, name, value)
    return cfg


def _merge(base: list[str], extra: list[str]) -> list[str]:
    """`base` plus `extra`; an item of `extra` replaces an item of `base`
    with the same name, as "todo:2" replaces "todo"."""
    out = list(base)
    for item in extra:
        name = macro_spec(item)[0]
        same = [i for i, old in enumerate(out) if macro_spec(old)[0] == name]
        if same:
            out[same[0]] = item
        else:
            out.append(item)
    return out


def validate(cfg: Config) -> Config:
    """Reject settings that contradict each other."""
    categories: dict[str, list[str]] = {}
    for key in ("notes", "changes", "ignore", "rules"):
        for spec in getattr(cfg, key):  # the names of the rules
            categories.setdefault(macro_spec(spec)[0], []).append(key)
    for name, keys in categories.items():
        if len(keys) > 1:
            raise ConfigError(
                f"\\{name} is in both {keys[0]} and {keys[1]}; a macro can be "
                f"in only one of notes, changes, ignore, and rules")
    for name in cfg.false_ifs:
        if name in cfg.true_ifs:
            raise ConfigError(f"\\{name} is declared both false and true")
    return cfg


def find_config(main: Path, explicit: str | None) -> Path | None:
    if explicit:
        path = Path(explicit)
        if not path.is_file():
            raise ConfigError(f"{explicit}: no such file")
        return path
    path = main.parent / CONFIG_NAME
    return path if path.is_file() else None


def apply_overrides(cfg: Config, args) -> Config:
    """Command-line options win over the file."""
    for key, option in (("notes", "note"), ("changes", "change"),
                        ("ignore", "ignore")):
        values = getattr(args, option, None) or []
        setattr(cfg, key, _merge(getattr(cfg, key),
                                 [macro_name(v) for v in values]))
    for item in getattr(args, "word", None) or []:
        name, sep, count = item.partition("=")
        if not sep or not count.isdigit():
            raise ConfigError(f"--word {item}: expected NAME=N")
        cfg.words[macro_name(name, with_count=False)] = int(count)
    for item in getattr(args, "false_if", None) or []:
        cfg.false_ifs = _merge(cfg.false_ifs, [conditional_name(item)])
    for item in getattr(args, "true_if", None) or []:
        cfg.true_ifs = _merge(cfg.true_ifs, [conditional_name(item)])
    for key in ("start", "stop", "footnotes", "captions", "math"):
        value = getattr(args, key, None)
        if value is not None:
            setattr(cfg, key, value)
    return cfg
