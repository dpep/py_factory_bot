"""discover(): import the modules that define factories, found by glob."""

import contextlib
import importlib
import importlib.util
import os
import re
import subprocess
import sys
import traceback
from pathlib import Path

from . import _core, _fake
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


def import_matching(
    patterns, root, caller, reach, *, seed=None, settled_only=False, files=None
):
    """Import the matching modules; reach(directory) says how to put a directory on sys.path.

    With a seed, each module draws its import-time fake values from a stream of its own.
    settled_only leaves out each module whose name a later sys.path entry could still change.
    files(root) lists the files under root, as _files does.
    """
    root = Path(root).resolve()
    matchers = [re.compile(_regex(p)) for p in patterns]
    found, left_out = (files or _files)(root)
    by_file = {}  # one file reached through a symlink too is one module
    for path in found:
        if any(m.fullmatch(_relative(path, root)) for m in matchers):
            by_file.setdefault(os.path.realpath(path), path)
    paths = list(by_file.values())
    imported = _already_imported(paths)
    names, skipped, unsettled = [], [], []
    for path in paths:
        relative = _relative(path, root)
        name = imported.get(os.path.realpath(path))
        if name is None and settled_only and (fix := _unsettled(path, root)):
            unsettled.append(f"{relative} ({fix})")
            continue
        if name is None:
            name, directory = _module_name(path, root)
            if name is None:
                reason = f"no sys.path entry reaches it: {reach(directory)}"
                skipped.append(f"{relative} ({reason})")
                continue
            scope = (
                contextlib.nullcontext()
                if seed is None
                else _fake.scoped(f"{seed}:import:{relative}", outlives_test=True)
            )
            with scope:
                why = _import(name, path, root, caller)
            if why:
                skipped.append(f"{relative} ({why})")
                continue
        if name not in names:
            names.append(name)
    hints = []
    if skipped:
        hints.append(f"{caller} skipped {'; '.join(skipped)}.")
    if unsettled:
        hints.append(
            f"{caller} can't import {'; '.join(unsettled)} while collecting, since a factory"
            " module's name isn't settled until collection finishes: import it in conftest.py"
            " under the name your tests use, or look the factory up inside a test or fixture."
        )
    if not paths:
        hints.append(
            f"{caller} found no module matching {' or '.join(patterns)} under {root},"
            f" outside {left_out}: import the module that defines it, or change the globs."
        )
    _core._import_hint = " ".join(hints) or None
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
    """(the .py files under root, what was left out): those git doesn't ignore, untracked ones
    included, or outside a git repo, those outside virtualenvs."""
    try:
        listed = subprocess.run(
            ["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"],
            cwd=root,
            capture_output=True,
            check=True,
        ).stdout
    except (OSError, subprocess.CalledProcessError):  # no git, or not a repo
        return _walk(root), "virtualenvs"
    paths = (root / p for p in listed.decode().split("\0") if p.endswith(".py"))
    # --cached lists deleted files too
    return sorted(p for p in paths if p.is_file()), "what git ignores"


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


def _package(path):
    """(its package path, the directory above its top package), or None outside a package."""
    if not (path.parent / "__init__.py").is_file():
        return None
    parts = [] if path.name == "__init__.py" else [path.stem]
    base = path.parent
    while (base / "__init__.py").is_file():
        parts.insert(0, base.name)
        base = base.parent
    return parts, base


def _unsettled(path, root):
    """If a directory added to sys.path later could change its name: the conftest.py import
    that settles it, or why none can yet.

    A module in a package whose top package imports from this tree now is settled when no
    sys.path entry lies inside the package: a name below the top resolves through the top
    package, never sys.path, and pytest adds only a directory with no __init__.py.
    """
    if package := _package(path):
        parts, base = package
        # Checks sys.modules first, so this counts pytest's importlib mode importing the package.
        spec = importlib.util.find_spec(parts[0])
        found = spec and spec.origin and os.path.realpath(spec.origin)
        if found != os.path.realpath(base / parts[0] / "__init__.py"):
            return f"`import {parts[0]}` doesn't reach it yet"
        top = (base / parts[0]).resolve()
        if not any(e.is_relative_to(top) for e in _entries_above(path)):
            return None
    name = _path_name(path)
    if name is None:
        return "no sys.path entry reaches it yet"
    return f"`import {name}` in conftest.py"


def _module_name(path, root):
    """(its name, None), or (None, a directory to put on sys.path) when no sys.path entry reaches it.

    The name is its package path, else its path from the deepest sys.path entry above it.
    """
    if package := _package(path):
        parts, base = package
        if importlib.util.find_spec(parts[0]) is None:
            return None, base
        return ".".join(parts), None
    if name := _path_name(path):
        return name, None
    top = _relative(path, root).split("/")[0]
    return None, root / top if top != path.name else root


def _path_name(path):
    """Its name from the deepest sys.path entry above it, or None if none is."""
    entries = _entries_above(path)
    if not entries:
        return None
    base = max(entries, key=lambda e: len(e.parts))
    directory = path.parent.resolve()
    return ".".join((*directory.relative_to(base).parts, path.stem))


def _entries_above(path):
    """The sys.path entries its directory is in, resolved."""
    directory = path.parent.resolve()
    # Imports skip an entry that isn't a str; '' is the working directory.
    entries = [Path(e or ".").resolve() for e in sys.path if isinstance(e, str)]
    return [e for e in entries if directory.is_relative_to(e)]


def _import(name, path, root, caller):
    """Import it, checking an import gave this file; why it's left out, if it skipped itself."""
    relative = _relative(path, root)
    try:
        module = importlib.import_module(name)
    except KeyboardInterrupt:
        raise
    except BaseException as e:  # SystemExit too: a script named factories.py
        if _skipped(e):
            return f"it called pytest.skip: {e}"
        raise FactoryError(
            f"{caller}: importing {relative} failed: {type(e).__name__}: {e}"
            f" ({_where(e, root) or relative})."
        ) from e
    if (path.parent / "__init__.py").is_file():
        return None  # perhaps an installed copy of this package, as the tests import it
    found = getattr(module, "__file__", None)
    if found is None or not os.path.samefile(found, path):
        shown = (
            (found and _ours(found, root)) or found or repr(module)
        )  # repr: a built-in
        raise FactoryError(
            f"{caller}: {relative} would be the module {name!r}, but that is {shown}."
            " Rename one, or narrow the globs."
        )
    return None


def _skipped(error):
    """Whether it is pytest's skip, as pytest.importorskip raises: never imports pytest."""
    pytest = sys.modules.get("pytest")
    return pytest is not None and isinstance(error, pytest.skip.Exception)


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
