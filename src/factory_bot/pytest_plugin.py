"""Reseed `fake` (and reset `fake.unique`) before each test, and reseed it for each fixture from the
fixture's own scope; tell persist_with which test or fixture is running, so its hook ends with
it; optionally reset sequences. Disable with -p no:factory_bot."""

import os
import sys
from contextvars import ContextVar

import pytest

from factory_bot import _core, _fake, fake, reset_sequences

DEFAULT_SEED = 0


def pytest_addoption(parser):
    parser.addini(
        "factory_bot_reset_sequences",
        type="bool",
        default=False,
        help="factory_bot: restart every sequence at 1 before each test.",
    )


# trylast: after pytest-randomly's pytest_configure has resolved --randomly-seed.
@pytest.hookimpl(trylast=True)
def pytest_configure(config):
    # Fake values made while collecting, e.g. in parametrize, are part of test ids.
    fake.seed(f"{_seed(config)}:collection")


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
    _setup.set(_Setup(item))


# trylast: after pytest has set up the test's fixtures. pytest skips names without the prefix.
@pytest.hookimpl(trylast=True, specname="pytest_runtest_setup")
def pytest_runtest_setup_refuse_unread_params(item):
    setup = _setup.get()
    _setup.set(None)
    if setup and (unread := setup.unread()):
        pytest.fail(unread, pytrace=False)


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
    setup = _setup.get()
    if setup:
        setup.entering(fixturedef)
    builds = []
    token = _core._fixture_builds.set(builds)
    with _fake.scoped(key, outlives_test=fixturedef.scope != "function"):
        _core._enter_owner(owner)
        outcome = yield
        _core._leave_owner(owner)
    _core._fixture_builds.reset(token)
    if setup:
        setup.stack.pop()
    if outcome.excinfo is None:
        # Runs before the fixture's teardown, so a persist_with there is the fixture's too.
        request.addfinalizer(lambda: _core._enter_owner(owner))
        if setup and _defined_in(fixturedef, "pytest_factoryboy"):
            value = outcome.get_result()
            for definition, built in builds:
                if built is value:
                    setup.bridged[fixturedef.argname] = definition.name


class _Setup:
    """One test's fixture setup, watched for a parametrized `<fixture>__<attr>` that reaches
    nothing: pytest-factoryboy's fixture for an as_factory_boy() class reads no such value."""

    def __init__(self, item):
        self.item = item
        self.params = getattr(getattr(item, "callspec", None), "params", {})
        self.stack = []  # fixtures setting up, innermost last
        self.read = set()  # params that some fixture takes, requests, or is
        self.taken = set()  # params the test itself asked for first
        self.bridged = {}  # pytest-factoryboy fixture -> the factory its object came from

    def entering(self, fixturedef):
        name = fixturedef.argname
        user_code = not (
            _defined_in(fixturedef, "pytest_factoryboy")
            or _defined_in(fixturedef, "_pytest")
        )
        self.read.update(p for p in self.params if p in fixturedef.argnames)
        if user_code and "request" in fixturedef.argnames:
            # It may request a param the test already asked for, from pytest's cache.
            self.read |= self.taken
        if name in self.params:
            if self.stack or user_code:  # requested by a fixture, or indirect
                self.read.add(name)
            else:
                self.taken.add(name)
        self.stack.append(fixturedef)

    def unread(self):
        for name, value in self.params.items():
            fixture, _, attr = name.partition("__")
            factory = self.bridged.get(fixture)
            if not factory or not attr or "__" in attr or name in self.read:
                continue
            return (
                f"@pytest.mark.parametrize({name!r}, ...) in {self.item.name} sets nothing:"
                f" the {fixture} fixture builds with as_factory_boy({factory!r}), which never"
                f" reads {name}, so {fixture} gets its default {attr}. Pass the value where the"
                f" object is built: create({factory!r}, {attr}={value!r}), or"
                f" association({factory!r}, {attr}={value!r}) in another factory's call."
                f" Or hand-write the fixture: @pytest.fixture def {fixture}({name}):"
                f" return create({factory!r}, {attr}={name})."
                " See docs/migrating-from-factory-boy.md#register-with-as_factory_boy"
            )
        return None


_setup: ContextVar[_Setup | None] = ContextVar("factory_bot_setup", default=None)


def _defined_in(fixturedef, package):
    """Is the fixture's function written in this package? Read from its code object, since
    pytest-factoryboy wraps a partial, whose __module__ is functools."""
    module = sys.modules.get(package)
    code = getattr(fixturedef.func, "__code__", None)
    path = getattr(module, "__file__", None)
    if not (code and path):
        return False
    return code.co_filename.startswith(os.path.dirname(path) + os.sep)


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
