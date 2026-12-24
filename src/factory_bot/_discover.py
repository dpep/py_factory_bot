"""discover(): import the modules that define factories, found by glob."""

import importlib
import importlib.util
import os
import re
import subprocess
import sys
import traceback
from pathlib import Path

from . import _core
from ._core import FactoryError

PATTERNS = ("**/factories.py", "**/factories/*.py")


def discover(*patterns: str, root: str | os.PathLike[str]) -> list[str]:
    """Import every module under root matching a glob, under the name an import gives it.

    With no globs, **/factories.py and **/factories/*.py. Skips what git ignores, or outside a
    git repo, virtualenvs. A module already imported keeps its name; any other is named by its
    package path, or else its path from the nearest sys.path entry, and one no sys.path entry
    reaches is left out, which a 'No factory named' error then reports. Never changes sys.path.
    Returns the module names.
    """
    return import_matching(
        patterns or PATTERNS, root, "discover()", lambda d: f"put {d} on sys.path"
    )


def import_matching(patterns, root, caller, reach):
    """Import the matching modules; reach(directory) says how to put a directory on sys.path."""
    root = Path(root).resolve()
    matchers = [re.compile(_regex(p)) for p in patterns]
    paths = [
        p
        for p in _files(root)
        if any(m.fullmatch(_relative(p, root)) for m in matchers)
    ]
    imported = _already_imported(paths)
    names, skipped = [], []
    for path in paths:
        name = imported.get(os.path.realpath(path))
        if name is None:
            name, directory = _module_name(path, root)
            if name is None:
                reason = f"no sys.path entry reaches it: {reach(directory)}"
                skipped.append(f"{_relative(path, root)} ({reason})")
                continue
            _import(name, path, root, caller)
        if name not in names:
            names.append(name)
    _core._import_hint = f"{caller} skipped {'; '.join(skipped)}." if skipped else None
    return names


def _already_imported(paths):
    """{real path: module name} for each path a module in sys.modules was loaded from."""
    wanted = {os.path.realpath(p) for p in paths}
    basenames = {p.name for p in paths}
    found = {}
    for name, module in list(sys.modules.items()):
        file = getattr(module, "__file__", None)
        if (
            not file or os.path.basename(file) not in basenames
        ):  # realpath only the candidates
            continue
        if (real := os.path.realpath(file)) in wanted:
            found.setdefault(real, name)
    return found


def _relative(path, root):
    return path.relative_to(root).as_posix()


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


def _module_name(path, root):
    """(its name, None), or (None, a directory to put on sys.path) when no sys.path entry reaches it.

    The name is its package path, else its path from the deepest sys.path entry above it.
    """
    if (path.parent / "__init__.py").is_file():
        parts = [] if path.name == "__init__.py" else [path.stem]
        base = path.parent
        while (base / "__init__.py").is_file():
            parts.insert(0, base.name)
            base = base.parent
        if importlib.util.find_spec(parts[0]) is None:
            return None, base
        return ".".join(parts), None
    directory = path.parent.resolve()
    # Imports skip an entry that isn't a str; '' is the working directory.
    entries = [Path(e or ".").resolve() for e in sys.path if isinstance(e, str)]
    entries = [e for e in entries if directory.is_relative_to(e)]
    if not entries:
        top = _relative(path, root).split("/")[0]
        return None, root / top if top != path.name else root
    base = max(entries, key=lambda e: len(e.parts))
    return ".".join((*directory.relative_to(base).parts, path.stem)), None


def _import(name, path, root, caller):
    relative = _relative(path, root)
    try:
        module = importlib.import_module(name)
    except Exception as e:
        raise FactoryError(
            f"{caller}: importing {relative} failed: {type(e).__name__}: {e}"
            f" ({_where(e, root) or relative})."
        ) from e
    if (path.parent / "__init__.py").is_file():
        return  # perhaps an installed copy of this package, as the tests import it
    found = getattr(module, "__file__", None)
    if found is None or not os.path.samefile(found, path):
        shown = (
            (found and _ours(found, root)) or found or repr(module)
        )  # repr: a built-in
        raise FactoryError(
            f"{caller}: {relative} would be the module {name!r}, but that is {shown}."
            " Rename one, or narrow the globs."
        )


def _where(error, root):
    """Where an import failed in the project's own code: its frames, innermost first."""
    places: list[tuple[str | None, int | None]] = [
        (f.filename, f.lineno) for f in traceback.extract_tb(error.__traceback__)
    ]
    if isinstance(error, SyntaxError):
        places.append((error.filename, error.lineno))
    ours = [f"{shown}:{line}" for file, line in places if (shown := _ours(file, root))]
    return ", from ".join(reversed(ours))


def _ours(filename, root):
    """filename relative to root, if it is the project's code: not stdlib, not site-packages."""
    if not filename or not os.path.isabs(filename):  # <frozen importlib._bootstrap>
        return None
    directory = Path(os.path.realpath(os.path.dirname(filename)))
    if not directory.is_relative_to(root) or "site-packages" in directory.parts:
        return None
    return (directory / os.path.basename(filename)).relative_to(root).as_posix()
