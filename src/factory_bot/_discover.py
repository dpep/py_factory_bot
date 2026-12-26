"""discover(): import the modules that define factories, found by glob."""

import configparser
import functools
import importlib
import importlib.util
import os
import re
import subprocess
import sys
import tomllib
import traceback
from pathlib import Path

from . import _core, _fake
from ._core import FactoryError

PATTERNS = ("**/factories.py", "**/factories/*.py")


def discover(*patterns: str, root: str | os.PathLike[str]) -> list[str]:
    """Import every module under root matching a glob, under the name an import gives it.

    With no globs, **/factories.py and **/factories/*.py. Skips what git ignores, or outside a
    git repo, virtualenvs. A module already imported keeps its name; any other is named by its
    package path, or else its path from the nearest sys.path entry within root, and one none
    reaches is left out, which a 'No factory named' error then reports. Never changes sys.path.
    Returns the module names.
    """
    names = import_matching(patterns or PATTERNS, root, "discover()", _put_on_sys_path)
    _release()  # nothing left to look for
    return names


def import_defining(name):
    """Outside pytest, on a miss: import the factory modules under the project root whose
    source defines name, read without importing them; if none does, or importing them didn't
    register it, every one, skipping those that fail.

    Read, a module defines the names of its top-level defs under a decorator;
    one that defines a factory in any other way, such as inside a function, is found by
    importing all. The globs are factory_bot_modules from the project's pytest config, if set.
    """
    cwd = Path.cwd().resolve()  # not cached: a notebook's %cd moves it
    root = _project_root(cwd)
    elsewhere = _run_elsewhere(root, cwd)
    if root is None:
        if elsewhere:
            _core._import_hint = elsewhere
        elif not _core._import_hint:  # discover()'s says more
            _core._import_hint = (
                f"no directory at or above {cwd} holds a pytest config file,"
                f" {', '.join(_MARKERS[:-1])} or {_MARKERS[-1]}, so factory_bot can't tell"
                " where your factory modules are: import the module that defines it, or call"
                " `factory_bot.discover(root=...)` first, with your project's directory."
            )
        return
    try:
        _import_defining(name, root)
    except FactoryError as e:
        if not elsewhere:
            raise
        raise FactoryError(f"{e.args[0]} Or {elsewhere}", factory=e.factory) from e
    if elsewhere and name not in _core._registry:
        _core._import_hint = f"{_core._import_hint} Or {elsewhere}"


def _run_elsewhere(root, cwd):
    """How to run the script so the lookup finds its project, when that isn't root."""
    script = _script()
    # A console script, or an installed module run with -m, lives in a virtualenv.
    if not script or script.suffix != ".py" or _installed(script):
        return None
    if (project := _project_root(script.parent)) in (None, root):
        return None
    where = (
        f"the working directory's project, {root}"
        if root
        else f"the working directory, {cwd}, which is in no project"
    )
    return (
        f"run {script.name} from {project}, its project: factory_bot looks for factory"
        f" modules in {where}."
    )


def _installed(path):
    return any(
        path.is_relative_to(Path(p).resolve()) for p in {sys.prefix, sys.base_prefix}
    )


def _import_defining(name, root):
    globs, config = _globs(root)
    if not globs:
        _core._import_hint = (
            f"factory_bot_modules in {config} is empty, which turns off importing factory"
            " modules by name: import the module that defines it."
        )
        return
    paths, listing = _factory_modules(root, globs)
    defining = [p for p in paths if name in _defines(p)]
    if defining:
        # Every one, so a second definition fails as it does under pytest. A file's own path
        # is a glob matching just it.
        _import_lazily(root, [_relative(p, root) for p in defining], listing)
        if name in _core._registry:
            return
    _release()  # listed afresh, for a module created since
    _, listing = _factory_modules(root, globs)
    _import_lazily(root, globs, listing, searched=True)
    _release()  # every module is imported: nothing left to look for
    # Imported, or still importing: the miss came from inside it, above its def.
    if imported := _already_imported(defining):
        files = _and(sorted(_relative(Path(p), root) for p in imported))
        _core._import_hint = (
            f"{files} {'has' if len(imported) == 1 else 'have'} a top-level `def {name}`, but"
            " importing it didn't define that factory: decorate it with @factory, and look the"
            " factory up only below it."
        )


def _import_lazily(root, patterns, listing, *, searched=False):
    import_matching(
        patterns,
        root,
        "factory_bot",
        _put_on_sys_path,
        files=lambda _: listing,
        searched=searched,
    )


def _put_on_sys_path(directory):
    fix = f"put {directory} on sys.path"
    if module := _script_module(directory):
        return f"run `python -m {module}` from {directory}, or {fix}"
    return fix


def _script_module(directory):
    """The running script's module name from directory, if the script lives under it: run so,
    from directory, it has directory on sys.path."""
    # Only a .py file runs with -m: not a console script.
    if not (script := _script()) or script.suffix != ".py":
        return None
    try:
        parts = script.with_suffix("").relative_to(directory).parts
    except ValueError:
        return None
    return ".".join(parts) if all(p.isidentifier() for p in parts) else None


def _script():
    """The file __main__ ran from, resolved, or None: a shell, `python -c`."""
    file = getattr(sys.modules.get("__main__"), "__file__", None)
    return Path(file).resolve() if file and os.path.isfile(file) else None


# What marks a project's top: a git work tree, a packaged project, or a Django project, which
# a deployed container often holds without the other two.
_MARKERS = (".git", "pyproject.toml", "manage.py")


def _project_root(directory):
    """As pytest picks its rootdir: the nearest directory at or above directory holding a
    pytest config file, else the nearest holding a marker, else None."""
    above = (directory, *directory.parents)
    for each in above:
        if _pytest_config(each):
            return each
    for each in above:
        if any((each / marker).exists() for marker in _MARKERS):
            return each
    return None


@functools.cache
def _factory_modules(root, globs):
    """(the files under root matching globs, _files(root))."""
    listing = _files(root)
    return _matching(listing[0], globs, root), listing


def _globs(root):
    """(factory_bot_modules from the pytest config file in root, or the default globs; the
    config file's name)."""
    name, config = _pytest_config(root) or (None, {})
    value = config.get("factory_bot_modules")
    if value is None:
        return PATTERNS, None
    lines = value if isinstance(value, list) else str(value).splitlines()
    return tuple(filter(None, (line.strip() for line in lines))), name


def _pytest_config(directory):
    """(the name of the pytest config file in directory, its pytest section), or None: the
    first with a pytest section, as pytest picks one, read without importing pytest."""
    for name, section in _PYTEST_CONFIGS:
        path = directory / name
        if not path.is_file():
            continue
        try:
            config = section(path)
        except (tomllib.TOMLDecodeError, configparser.Error, UnicodeDecodeError) as e:
            raise FactoryError(
                f"factory_bot can't read {path}, which pytest reads for its config:"
                f" {type(e).__name__}: {e}: fix it, as pytest refuses it too."
            ) from None
        if config is not None:
            return name, config
    return None


def _toml(path):
    return tomllib.loads(path.read_text(encoding="utf-8"))


def _ini(path, section, *, always=False):
    parser = configparser.ConfigParser(interpolation=None, strict=False)
    parser.read(path, encoding="utf-8")
    if parser.has_section(section):
        return dict(parser[section])
    return {} if always else None


def _tool_pytest(path):
    table = _toml(path).get("tool", {}).get("pytest")
    return None if table is None else table.get("ini_options", table)


# pytest's config files in the order it picks one, mirroring _pytest/config/findpaths.py:
# (name, its pytest section, or None when the file holds none and isn't pytest's own).
_PYTEST_CONFIGS = (
    ("pytest.toml", lambda p: _toml(p).get("pytest", {})),
    (".pytest.toml", lambda p: _toml(p).get("pytest", {})),
    ("pytest.ini", lambda p: _ini(p, "pytest", always=True)),
    (".pytest.ini", lambda p: _ini(p, "pytest", always=True)),
    ("pyproject.toml", _tool_pytest),
    ("tox.ini", lambda p: _ini(p, "pytest")),
    ("setup.cfg", lambda p: _ini(p, "tool:pytest")),
)


# {real path: ((mtime, size), the names it defines)}, so each version of a file is read once.
# Only set and got by key, never iterated: threads sharing it can't corrupt it.
_scanned: dict[str, tuple[tuple[int, int], frozenset[str]]] = {}


def _release():
    _factory_modules.cache_clear()
    _scanned.clear()


def _defines(path):
    real = os.path.realpath(path)
    try:
        stat = os.stat(real)
    except FileNotFoundError:  # deleted since it was listed
        return frozenset()
    version = (stat.st_mtime_ns, stat.st_size)
    cached = _scanned.get(real)
    if cached is None or cached[0] != version:
        cached = _scanned[real] = (version, _names_defined(path))
    return cached[1]


# A def at the start of a line under a decorator, with only lines that continue it between them:
# its indented arguments, a closing parenthesis, comments, more decorators. A regex reads a
# module many times faster than ast.parse.
_TOP_LEVEL_DEF = re.compile(
    rb"^@[^\n]*\n(?:[ \t)#@][^\n]*\n)*def[ \t]+(\w+)", re.MULTILINE
)


def _names_defined(path):
    """The names of its decorated top-level defs."""
    return frozenset(m.decode() for m in _TOP_LEVEL_DEF.findall(path.read_bytes()))


def import_matching(
    patterns,
    root,
    caller,
    reach,
    *,
    settled_only=False,
    files=None,
    searched=False,
):
    """Import the matching modules; reach(directory) says how to put a directory on sys.path.

    Each module draws its import-time fake values from a stream seeded by its path.
    settled_only leaves out each module whose name a later sys.path entry could still change.
    files(root) lists the files under root, as _files does. searched: a miss's hint says
    what was searched, and a module that fails to import is skipped, saying why.
    """
    root = Path(root).resolve()
    found, left_out = (files or _files)(root)
    paths = _matching(found, patterns, root)
    imported = _already_imported(paths)
    names, skipped, unsettled = [], {}, {}  # {why, or its fix: the files}
    imports = []  # for conftest.py, one line for all
    for path in paths:
        # Defines nothing, as a package's __init__.py often.
        if not path.read_bytes().strip():
            continue
        relative = _relative(path, root)
        name = imported.get(os.path.realpath(path))
        if name is None and settled_only:
            fix, module = _unsettled(path, root, reach)
            if module:
                imports.append(module)
                fix = _CONFTEST
            if fix:
                unsettled.setdefault(fix, []).append(relative)
                continue
        if name is None:
            name, directory = _module_name(path, root)
            if name is None:
                why = f"no sys.path entry reaches it: {reach(directory)}"
                skipped.setdefault(why, []).append(relative)
                continue
            try:
                with _fake.importing(relative):
                    why = _import(name, path, root, caller, reach, found)
            except FactoryError as e:
                if not searched:
                    raise
                # Each message starts with the caller and names the file once: "it" here.
                why = str(e).removeprefix(f"{caller}: ").replace(relative, "it", 1)
                why = why.removesuffix(".")
            if why:
                skipped.setdefault(why, []).append(relative)
                continue
        if name not in names:
            names.append(name)
    hints = []
    if searched:
        where = f"{caller} searched {' and '.join(patterns)} under {root}, outside {left_out}"
        if skipped:
            hints.append(f"{where}, and skipped {_each(skipped)}.")
        else:
            hints.append(f"{where}: import the module that defines it.")
    elif skipped:
        hints.append(f"{caller} skipped {_each(skipped)}.")
    if unsettled:
        conftest = f"add `import {', '.join(imports)}` to conftest.py"
        unsettled = {conftest if k is _CONFTEST else k: v for k, v in unsettled.items()}
        if len(unsettled) == 1:
            [(fix, files)] = unsettled.items()
            what = _and(files)
        else:
            what, fix = _each(unsettled), "do as each says"
        hints.append(
            f"{caller} can't import {what} while collecting, since a factory module's name"
            f" isn't settled until collection finishes: {fix}, or look the factory up inside"
            " a test or fixture."
        )
    if not paths and not searched:
        hints.append(
            f"{caller} found no module matching {' or '.join(patterns)} under {root},"
            f" outside {left_out}: import the module that defines it, or change the globs."
        )
    _core._import_hint = " ".join(hints)
    return names


def _matching(found, patterns, root):
    """The files among found that match a glob, each once."""
    matcher = re.compile("|".join(f"(?:{_regex(p)})" for p in patterns))
    by_file = {}  # one file reached through a symlink too is one module
    for path in found:
        if matcher.fullmatch(_relative(path, root)):
            by_file.setdefault(os.path.realpath(path), path)
    return list(by_file.values())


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


_CONFTEST = object()  # an unsettled module's fix: import it in conftest.py


def _unsettled(path, root, reach):
    """If a directory added to sys.path later could change its name: (what settles it, None),
    or (None, the name to import in conftest.py); else (None, None).

    A module in a package whose top package imports from this tree now is settled when no
    sys.path entry lies inside the package: a name below the top resolves through the top
    package, never sys.path, and pytest adds only a directory with no __init__.py.
    """
    if package := _package(path):
        parts, base = package
        # Checks sys.modules first, so this counts pytest's importlib mode importing the package.
        spec = importlib.util.find_spec(parts[0])
        if spec is None:
            return reach(base), None
        top = (base / parts[0]).resolve()
        # Another package with its name is an installed copy, or an error _import raises now.
        if _top_package(parts[0]) != top or not any(
            e.is_relative_to(top) for e in _entries_above(path, root)
        ):
            return None, None
    name = _path_name(path, root)
    if name is None:
        return reach(_module_name(path, root)[1]), None
    # Directories between its sys.path entry and it, namespace packages until made packages.
    namespaces = list(path.parents)[: name.count(".")]
    if missing := [d for d in namespaces if not (d / "__init__.py").is_file()]:
        paths = [f"{_relative(d, root)}/__init__.py" for d in sorted(missing)]
        return f"create {_and(paths)}", None
    return None, name


def _module_name(path, root):
    """(its name, None), or (None, a directory to put on sys.path) when no sys.path entry reaches it.

    The name is its package path, else its path from the deepest sys.path entry above it.
    """
    if package := _package(path):
        parts, base = package
        if importlib.util.find_spec(parts[0]) is None:
            return None, base
        return ".".join(parts), None
    if name := _path_name(path, root):
        return name, None
    top = _relative(path, root).split("/")[0]
    return None, root / top if top != path.name else root


def _path_name(path, root):
    """Its name from the deepest sys.path entry above it within root, or None if none is."""
    entries = _entries_above(path, root)
    if not entries:
        return None
    base = max(entries, key=lambda e: len(e.parts))
    parts = path.parent.resolve().relative_to(base).parts
    if path.name != "__init__.py":
        parts = (*parts, path.stem)
    return ".".join(parts) or None


def _entries_above(path, root):
    """The sys.path entries at or inside root its directory is in, resolved: one above root,
    such as the working directory of a script run from elsewhere, names nothing under it."""
    directory = path.parent.resolve()
    # Imports skip an entry that isn't a str; '' is the working directory.
    entries = [Path(e or ".").resolve() for e in sys.path if isinstance(e, str)]
    return [
        e for e in entries if directory.is_relative_to(e) and e.is_relative_to(root)
    ]


def _import(name, path, root, caller, reach, files):
    """Import it, checking an import gave this file; why it's left out, if it skipped itself.

    files: the files under root, for a package under it that a failed import named."""
    relative = _relative(path, root)
    installed = False
    if package := _package(path):
        # Checked first: a package of this name elsewhere fails the import, or gives its own module.
        parts, base = package
        mine = Path(os.path.realpath(base / parts[0]))
        top = _top_package(parts[0])
        if top is not None and top != mine and top.is_relative_to(root):
            raise _one_name(caller, relative, name, parts[0], mine, top, root, reach)
        # As the tests import it, as in a src layout under tox. A namespace package (top None)
        # is never an installed copy: the import below checks which file it gives.
        installed = top is not None and top != mine
    try:
        module = importlib.import_module(name)
    except KeyboardInterrupt:
        raise
    except BaseException as e:  # SystemExit too: a script named factories.py
        if _skipped(e):
            return f"it called pytest.skip: {e}"
        if not package and (taken := _taken(e, name, path)):
            top, mine, other = taken
            raise _one_name(
                caller, relative, name, top, mine, other, root, reach
            ) from e
        fix = ""
        if unreached := _unreached_package(e, files):
            fix = (
                f" No sys.path entry reaches {_relative(unreached, root)}:"
                f" {reach(unreached.parent)}."
            )
        raise FactoryError(
            f"{caller}: importing {relative} failed: {type(e).__name__}: {e}"
            f" ({_where(e, root) or relative}).{fix}"
        ) from e
    if installed:
        return None
    found = getattr(module, "__file__", None)
    if found is None or not os.path.samefile(found, path):
        other = Path(os.path.realpath(found)) if found else None  # None: a built-in
        if other is not None and other.name == "__init__.py":
            other = other.parent
        raise _one_name(caller, relative, name, name, path, other, root, reach)
    return None


def _taken(error, name, path):
    """For a module outside a package whose import found no module of its name, when its top
    name imports from another package directory, as another app's tests/ does: (the top name,
    its directory in path, the other), else None."""
    missing = isinstance(error, ModuleNotFoundError) and error.name
    if not missing or "." not in name or not f"{name}.".startswith(f"{missing}."):
        return None
    top = name.partition(".")[0]
    mine = Path(os.path.realpath(path.parents[name.count(".") - 1]))
    other = _top_package(top)
    return (top, mine, other) if other is not None and other != mine else None


def _unreached_package(error, files):
    """The top-level package directory among files that a ModuleNotFoundError names, when no
    sys.path entry reaches one by that name."""
    if not isinstance(error, ModuleNotFoundError) or not error.name:
        return None
    top = error.name.partition(".")[0]
    # sys.modules first: find_spec raises for a module made by hand, its __spec__ None.
    if top in sys.modules or importlib.util.find_spec(top) is not None:
        return None
    for file in files:
        package = file.parent
        if (
            file.name == "__init__.py"
            and package.name == top
            and not (package.parent / "__init__.py").is_file()
        ):
            return package
    return None


def _top_package(name):
    """The real directory `import name` finds a package in, or None."""
    spec = importlib.util.find_spec(name)
    origin = spec and spec.origin
    return Path(os.path.realpath(origin)).parent if origin else None


def _one_name(caller, relative, name, label, mine, other, root, reach):
    """The error for a file whose module would be name, when label, the top of name that
    mine is, is another file or package directory: other, or None for a built-in."""
    shown = (other and _ours(str(other), root)) or other or "a built-in module"
    if other and other.is_dir():
        shown = f"{shown}/"
    message = (
        f"{caller}: {relative} would be the module {name!r}, but {label!r} is {shown}."
    )
    depth = len(label.split("."))
    parting = other and _parting(
        mine.parents[depth - 1], other.parents[depth - 1], root
    )
    if not parting:
        return FactoryError(f"{message} Rename one, or narrow the globs.")
    directories, bases = parting
    fix = _and([f"{_relative(d, root)}/__init__.py" for d in sorted(directories)])
    entries = {Path(e or ".").resolve() for e in sys.path if isinstance(e, str)}
    if reaches := [reach(b) for b in sorted(bases) if b not in entries]:
        fix += f", and {_and(reaches)}"
    return FactoryError(f"{message} Give each its own package path: create {fix}.")


def _parting(mine, other, root):
    """For two directories whose contents import under one name: (the directories inside root
    to make packages so the names differ, the directories then above them), or None."""
    directories = []
    while mine != other and root in mine.parents and root in other.parents:
        directories += [d for d in (mine, other) if not (d / "__init__.py").is_file()]
        if mine.name != other.name:
            return directories, {mine.parent, other.parent}
        mine, other = mine.parent, other.parent
    return None


def _and(items):
    return " and ".join(filter(None, [", ".join(items[:-1]), items[-1]]))


def _each(files_by_note):
    """'a.py and b.py (note); c.py (other note)'."""
    return "; ".join(f"{_and(files)} ({note})" for note, files in files_by_note.items())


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
