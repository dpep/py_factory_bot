"""discover(): import the modules that define factories, found by glob."""

import importlib
import os
import re
import subprocess
import sys
import traceback
from pathlib import Path

from ._core import FactoryError

PATTERNS = ("**/factories.py", "**/factories/*.py")


def discover(*patterns: str, root: str | os.PathLike[str] | None = None) -> list[str]:
    """Import every module under root (default: the working directory) matching a glob.

    With no globs, **/factories.py and **/factories/*.py. Skips what git ignores, or outside a
    git repo, virtualenvs. Returns the module names, imported once however often it's called.
    """
    return import_matching(patterns or PATTERNS, Path(root or "."), "discover()")


def import_matching(patterns, root, caller):
    root = Path(root).resolve()
    matchers = [re.compile(_regex(p)) for p in patterns]
    names, seen = [], {}
    for path in _files(root):
        relative = path.relative_to(root).as_posix()
        if not any(m.fullmatch(relative) for m in matchers):
            continue
        base, name = _module_name(path)
        if name in seen:
            raise FactoryError(
                f"{caller}: {relative} and {seen[name]} would both be the module {name!r}."
                " Add an __init__.py to each directory, so each is a package, or narrow the globs."
            )
        seen[name] = relative
        _import(name, base, path, root, caller)
        names.append(name)
    return names


def _regex(pattern):
    """A glob as a regex over a /-separated relative path: ** spans directories, * doesn't."""
    parts = re.split(r"(\*\*/|\*\*|\*|\?)", pattern)
    tokens = {"**/": "(?:.*/)?", "**": ".*", "*": "[^/]*", "?": "[^/]"}
    return "".join(tokens.get(p, re.escape(p)) for p in parts)


def _files(root):
    """The .py files under root: those git doesn't ignore, untracked ones included."""
    try:
        listed = subprocess.run(
            ["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"],
            cwd=root,
            capture_output=True,
            check=True,
        ).stdout
    except (OSError, subprocess.CalledProcessError):  # no git, or not a repo
        return _walk(root)
    paths = (root / p for p in listed.decode().split("\0") if p.endswith(".py"))
    return sorted(p for p in paths if p.is_file())  # --cached lists deleted files too


def _walk(root):
    found = []
    for directory, subdirectories, files in os.walk(root):
        subdirectories[:] = [
            d
            for d in subdirectories
            if d != "__pycache__" and not Path(directory, d, "pyvenv.cfg").exists()
        ]
        found += (Path(directory, f) for f in files if f.endswith(".py"))
    return sorted(found)


def _module_name(path):
    """(the directory on sys.path, the dotted name): the package chain, as pytest's prepend mode."""
    parts = [] if path.name == "__init__.py" else [path.stem]
    base = path.parent
    while (base / "__init__.py").is_file():
        parts.insert(0, base.name)
        base = base.parent
    return base, ".".join(parts)


def _import(name, base, path, root, caller):
    relative = path.relative_to(root).as_posix()
    if name not in sys.modules and str(base) not in sys.path:
        sys.path.insert(0, str(base))
    try:
        module = importlib.import_module(name)
    except Exception as e:
        frame = traceback.extract_tb(e.__traceback__)[-1]
        where = Path(frame.filename)
        if where.is_relative_to(root):
            where = where.relative_to(root).as_posix()
        raise FactoryError(
            f"{caller}: importing {relative} failed: {type(e).__name__}: {e} ({where}:{frame.lineno})"
        ) from e
    found = getattr(module, "__file__", None)
    if found is None or Path(found).resolve() != path:
        raise FactoryError(
            f"{caller}: {relative} would be the module {name!r}, but that is"
            f" {found or 'a namespace package'}. Add an __init__.py to its directory,"
            " so it is a package, or narrow the globs."
        )
