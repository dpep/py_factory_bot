"""Reseed `fake` (and reset `fake.unique`) before each test, and reseed it for each fixture from the
fixture's own scope; tell persist_with which test or fixture is running, so its hook ends with
it; optionally reset sequences; list the factories with --factories. Disable with -p no:factory_bot."""

import functools
import json
import os
import sys
from pathlib import Path

import pytest

from factory_bot import FactoryError, _core, _discover, _fake, fake, reset_sequences

DEFAULT_SEED = 0
# The files under the rootdir, listed once for every pass that imports factory modules.
_FILES = pytest.StashKey()


def pytest_addoption(parser):
    parser.addini(
        "factory_bot_reset_sequences",
        type="bool",
        default=False,
        help="factory_bot: restart every sequence at 1 before each test.",
    )
    parser.addini(
        "factory_bot_modules",
        type="linelist",
        default=list(_discover.PATTERNS),
        help="factory_bot: globs, relative to rootdir, of the modules to import before any test."
        " Empty turns it off.",
    )
    parser.getgroup("factory_bot").addoption(
        "--factories",
        action="store_true",
        help="factory_bot: list every factory the tests import, with its file:line and traits, then exit.",
    )


def pytest_cmdline_main(config):
    if config.option.factories:
        # pytest-xdist's controller doesn't collect, so it would miss factories in test modules.
        config.option.dist, config.option.tx = "no", []


# tryfirst: before another plugin's imports the project's modules, as pytest-django's
# django.setup() does.
@pytest.hookimpl(tryfirst=True)
def pytest_load_initial_conftests(early_config):
    # Before conftest.py files load, since they may import modules that make fake values, or
    # look a factory up: under pytest, a miss never imports factory modules as a script's does.
    _core._root = str(early_config.rootpath)
    finder = _SeededImports(early_config.rootpath)
    sys.meta_path.insert(0, finder)
    early_config.add_cleanup(lambda: sys.meta_path.remove(finder))


class _SeededImports:
    """A module of the project's (under root, outside site-packages) draws the fake values it
    makes while imported from a stream seeded by its path, so they're the same whoever imports
    it first: discovery, conftest.py, a test module, in any xdist worker. Not by the run's seed,
    which pytest-randomly settles only after conftest.py files are imported."""

    def __init__(self, root):
        self._root = Path(os.path.realpath(root))

    def find_spec(self, name, path, target=None):
        for finder in sys.meta_path[sys.meta_path.index(self) + 1 :]:
            find = getattr(finder, "find_spec", None)
            if find and (spec := find(name, path, target)):
                break
        else:
            return None
        if (
            spec.has_location
            and hasattr(spec.loader, "exec_module")
            and (relative := _discover._ours(spec.origin, self._root))
        ):
            spec.loader = _SeededLoader(spec, relative)
        return spec


class _SeededLoader:
    def __init__(self, spec, relative):
        self._spec, self._loader, self._relative = spec, spec.loader, relative

    def __getattr__(self, attr):
        return getattr(self._loader, attr)

    def exec_module(self, module):
        __tracebackhide__ = True
        # The module keeps the real loader, as an import without the finder leaves it.
        self._spec.loader = module.__loader__ = self._loader
        with _fake.importing(self._relative):
            self._loader.exec_module(module)


# trylast: after pytest-randomly's pytest_configure has resolved --randomly-seed.
@pytest.hookimpl(trylast=True)
def pytest_configure(config):
    # Fake values made while collecting, e.g. in parametrize, are part of test ids.
    fake.seed(f"{_seed(config)}:collection")
    _core._root = str(config.rootpath)
    if config.getini("factory_bot_modules"):
        config.stash[_FILES] = functools.cache(_discover._files)
        _core._on_miss = _while_collecting(config)


def _while_collecting(config):
    """On a lookup that misses while collecting, import the factory modules whose names are
    settled by now: collecting a test module can settle one without changing sys.path."""

    def on_miss():
        __tracebackhide__ = True
        # A miss inside a factory module then fails as it would after collection.
        _core._on_miss = None
        try:
            _import_factory_modules(config, settled_only=True)
        finally:
            _core._on_miss = on_miss

    return on_miss


# A test module's collection-time values (class bodies, parametrize) are the same in any subset.
@pytest.hookimpl(hookwrapper=True)
def pytest_make_collect_report(collector):
    key = f"{_seed(collector.config)}:collect:{collector.nodeid}"
    with _fake.scoped(key, outlives_test=True):
        yield


def pytest_collection_finish(session):
    # After the test modules are imported, so a factory module they import keeps that name, and
    # sys.path holds what the import mode added; in every xdist worker.
    _core._on_miss = None
    if session.config.getini("factory_bot_modules"):
        _import_factory_modules(session.config)


def _import_factory_modules(config, *, settled_only=False):
    __tracebackhide__ = True
    root = config.rootpath
    toml = config.inipath is not None and config.inipath.suffix == ".toml"
    where = config.inipath.name if config.inipath else "the pytest config"

    def reach(directory):
        path = directory.relative_to(root).as_posix()
        return f"add pythonpath = {json.dumps([path]) if toml else path} to {where}"

    try:
        _discover.import_matching(
            config.getini("factory_bot_modules"),
            root,
            "factory_bot_modules",
            reach,
            settled_only=settled_only,
            files=config.stash[_FILES],
        )
    except FactoryError as e:
        message = (
            f"{str(e).removesuffix('.')}. To leave it out, set factory_bot_modules in the pytest"
            " config to narrower globs, or to nothing to turn discovery off."
        )
        # While collecting, it fails the lookup, inside the test module that made it.
        raise (FactoryError if settled_only else pytest.UsageError)(message) from None


def pytest_unconfigure(config):
    _core._import_hint = _core._on_miss = _core._root = None


def pytest_report_header(config):
    source = " (--randomly-seed)" if _randomly_seed(config) is not None else ""
    reset = "on" if config.getini("factory_bot_reset_sequences") else "off"
    return f"factory_bot: seed={_seed(config)}{source}, reset_sequences={reset}"


# tryfirst: before fixtures run, so its function fixtures share the test's fresh fake.unique.
@pytest.hookimpl(tryfirst=True)
def pytest_runtest_setup(item):
    fake.seed(f"{_seed(item.config)}:{item.nodeid}")
    if item.config.getini("factory_bot_reset_sequences"):
        reset_sequences()


# hookwrapper, not wrapper: pluggy < 1.2 rejects wrapper= at import, breaking every run.
@pytest.hookimpl(hookwrapper=True)
def pytest_fixture_setup(fixturedef, request):
    # request.node is the fixture's scope node (test, module, session), not its definition:
    # seeding from the definition would give a function fixture the same data in every test.
    owner = object()
    # Registered before setup, so it runs after the fixture's own teardown (finalizers are LIFO).
    request.addfinalizer(lambda: _core._end_owner(owner))
    # baseid tells apart a fixture from the same-named one it overrides.
    key = f"{_seed(request.config)}:{request.node.nodeid}::{fixturedef.baseid}::{fixturedef.argname}"
    if hasattr(request, "param"):
        key += f"[{_param_id(request)}]"
    with _fake.scoped(key, outlives_test=fixturedef.scope != "function"):
        _core._enter_owner(owner)
        outcome = yield
        _core._leave_owner(owner)
    if outcome.excinfo is None:
        # Runs before the fixture's teardown, so a persist_with there is the fixture's too.
        request.addfinalizer(lambda: _core._enter_owner(owner))


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_call(item):
    owner = object()
    _core._enter_owner(owner)
    yield
    _core._end_owner(owner)


def _param_id(request):
    # A higher-scope fixture's node is the same for every param, and an indirect param's
    # index is 0 in each test, so name it by value, as pytest's ids do; a repr may hold an
    # address, though, so other objects fall back to the (undocumented) index.
    if isinstance(request.param, (str, int, float, type(None))):
        return repr(request.param)
    return getattr(request, "param_index", 0)


def _seed(config):
    randomly = _randomly_seed(config)
    return DEFAULT_SEED if randomly is None else randomly


def _randomly_seed(config):
    # pytest-randomly resolves its option to an int in pytest_configure; absent or a
    # placeholder string ("default", "last") when it is not installed or not active.
    value = getattr(config.option, "randomly_seed", None)
    return value if isinstance(value, int) else None


@pytest.hookimpl(tryfirst=True)
def pytest_runtestloop(session):
    if not session.config.option.factories:
        return None
    write = session.config.get_terminal_writer().line
    verbose = session.config.option.verbose > 0
    for d in sorted(_core._registry.values(), key=lambda d: d.name):
        parent = f" (parent: {d.parent_name})" if d.parent_name else ""
        for line in _listing(d, f"{d.name}{parent}", "", verbose):
            write(line)
    return True


def pytest_sessionfinish(session, exitstatus):
    if (
        session.config.option.factories
        and exitstatus == pytest.ExitCode.NO_TESTS_COLLECTED
    ):
        session.exitstatus = pytest.ExitCode.OK  # listing factories needs no tests


def _listing(definition, label, indent, verbose):
    """A factory or trait; under -v, its own attributes, traits and callbacks indented under it."""
    yield f"{indent}{label}  {_core._location(definition.body)}"
    if not verbose:
        return
    if definition.attributes:
        names = ", ".join(map(_attribute, definition.attributes.items()))
        yield f"{indent}    {names}"
    for name, t in definition.traits.items():
        yield from _listing(t, f"trait {name}", indent + "    ", verbose)
    for kind, callbacks in definition.callbacks.items():
        for fn in callbacks:
            name = getattr(fn, "__name__", type(fn).__name__)  # a partial has none
            yield f"{indent}    {kind} {name}  {_core._location(fn) or ''}".rstrip()


def _attribute(item):
    name, value = item
    if isinstance(value, _core._Transient):
        return f"{name} (transient)"
    if isinstance(value, _core._Association):
        target = value.factory  # a factory_bot name, or a factory_boy class
        shown = target if isinstance(target, str) else target.__name__
        return f"{name} ({value.call} to {shown})"
    return name
