"""Reseed `fake` (and reset `fake.unique`) before each test, and reseed it for each fixture from the
fixture's own scope; tell persist_with which test or fixture is running, so its hook ends with
it; optionally reset sequences. Disable with -p no:factory_bot."""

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
    builds = []
    token = _core._fixture_builds.set(builds)
    with _fake.scoped(key, outlives_test=fixturedef.scope != "function"):
        _core._enter_owner(owner)
        outcome = yield
        _core._leave_owner(owner)
    _core._fixture_builds.reset(token)
    if outcome.excinfo is None:
        # Runs before the fixture's teardown, so a persist_with there is the fixture's too.
        request.addfinalizer(lambda: _core._enter_owner(owner))
        value = outcome.get_result()
        for definition, built in builds:
            if built is value and (
                unread := _unread_param(request, fixturedef, definition.name)
            ):
                outcome.force_exception(pytest.fail.Exception(unread, pytrace=False))


def _unread_param(request, fixturedef, factory):
    """A parametrized `<fixture>__<attr>` that an as_factory_boy() fixture doesn't take reaches
    nothing: pytest-factoryboy's object fixture reads only the value fixtures it depends on."""
    fixture = fixturedef.argname
    params = getattr(getattr(request.node, "callspec", None), "params", {})
    for name, value in params.items():
        head, _, attr = name.partition("__")
        if head != fixture or not attr or "__" in attr or name in fixturedef.argnames:
            continue
        return (
            f"@pytest.mark.parametrize({name!r}, ...) in {request.node.name} sets nothing:"
            f" the {fixture} fixture builds with as_factory_boy({factory!r}), which never"
            f" reads {name}, so {fixture} gets its default {attr}. Pass the value where the"
            f" object is built: create({factory!r}, {attr}={value!r}), or"
            f" association({factory!r}, {attr}={value!r}) in another factory's call."
            f" Or hand-write the fixture: @pytest.fixture def {fixture}({name}):"
            f" return create({factory!r}, {attr}={name})."
            " See docs/migrating-from-factory-boy.md#register-with-as_factory_boy"
        )
    return None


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
