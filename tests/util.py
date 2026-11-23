import contextlib
import io
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from texlens.cli import main
from texlens.words import TeXcountError, texcount_command

TESTS = Path(__file__).resolve().parent


def run(*argv):
    """Run the command line; returns the exit code, output, and errors."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = main(list(argv))
    return code, out.getvalue(), err.getvalue()

# Commits made by the tests do not depend on the user's git settings.
GIT_ENV = {
    "GIT_AUTHOR_NAME": "Test", "GIT_AUTHOR_EMAIL": "test@example.com",
    "GIT_COMMITTER_NAME": "Test", "GIT_COMMITTER_EMAIL": "test@example.com",
    "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1",
}


class ProjectCase(unittest.TestCase):
    """Test case that can write small LaTeX projects to a temporary dir."""

    def tempdir(self) -> Path:
        directory = Path(tempfile.mkdtemp(prefix="texlens-test-"))
        self.addCleanup(shutil.rmtree, directory, ignore_errors=True)
        return directory

    @staticmethod
    def write(directory: Path, files: dict):
        """Write files into `directory`; None deletes a file."""
        for name, content in files.items():
            path = directory / name
            if content is None:
                path.unlink()
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(content, encoding="utf-8")

    def project(self, files: dict) -> Path:
        directory = self.tempdir()
        self.write(directory, files)
        return directory / "main.tex"


class RepoCase(ProjectCase):
    """Test case that can also make git repositories side by side in a
    temporary directory, and commit files to them."""

    def repos(self, *names: str) -> dict[str, Path]:
        top = self.tempdir().resolve()
        for name in names:
            self.git(top, "init", "-q", name)
        return {name: top / name for name in names}

    def git(self, repo: Path, *args, date: str | None = None) -> str:
        env = {**os.environ, **GIT_ENV}
        if date:
            env["GIT_AUTHOR_DATE"] = env["GIT_COMMITTER_DATE"] = date
        return subprocess.run(["git", "-C", str(repo), *args], env=env,
                              check=True, capture_output=True,
                              text=True).stdout.strip()

    def commit(self, repo: Path, files: dict, date: str) -> str:
        """Write (or, for None, delete) files, commit them, and return the
        commit hash. `date` is an ISO date, e.g. "2026-03-01 10:00"."""
        self.write(repo, files)
        self.git(repo, "add", "-A")
        self.git(repo, "commit", "-q", "-m", "edit", date=date + " +0000")
        return self.git(repo, "rev-parse", "HEAD")


def latex_available() -> bool:
    return all(shutil.which(tool)
               for tool in ("git", "latexmk", "latexdiff", "pdflatex"))


# Set TEXLENS_REQUIRE_LATEX=1 to make these tests fail, instead of being
# skipped, when LaTeX tools are missing (as in continuous integration).
needs_latex = unittest.skipUnless(
    latex_available() or os.environ.get("TEXLENS_REQUIRE_LATEX"),
    "git, latexmk, latexdiff or pdflatex not found")

needs_git = unittest.skipUnless(shutil.which("git"), "git not found")


def texcount_available() -> bool:
    try:
        texcount_command()
        return True
    except TeXcountError:
        return False


# Set TEXLENS_REQUIRE_TEXCOUNT=1 to make these tests fail, instead of being
# skipped, when TeXcount is missing (as in continuous integration).
needs_texcount = unittest.skipUnless(
    texcount_available() or os.environ.get("TEXLENS_REQUIRE_TEXCOUNT"),
    "TeXcount not found (set TEXLENS_TEXCOUNT)")


def toml_available() -> bool:
    try:
        import tomllib  # noqa: F401
        return True
    except ModuleNotFoundError:
        try:
            import tomli  # noqa: F401
            return True
        except ModuleNotFoundError:
            return False


needs_toml = unittest.skipUnless(toml_available(),
                                 "needs Python 3.11+ or tomli")
