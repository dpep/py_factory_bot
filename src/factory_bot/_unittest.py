import contextlib
import functools
import unittest

from . import _core, _fake
from ._core import FactoryError
from ._fake import fake


class FactoryBotMixin:
    """For unittest.TestCase and Django's test cases, under any runner: what the pytest plugin does.
    Each test reseeds `fake` from its id and ends any persist_with set in it; setUpClass (and so
    Django's setUpTestData) gets a seed of its own and a persist_with that ends with the class."""

    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__(**kwargs)
        mro = cls.__mro__
        if unittest.TestCase in mro and mro.index(unittest.TestCase) < mro.index(
            FactoryBotMixin
        ):
            ours = [b for b in cls.__bases__ if issubclass(b, FactoryBotMixin)]
            bases = [*ours, *(b for b in cls.__bases__ if b not in ours)]
            raise FactoryError(
                f"{cls.__qualname__} lists {ours[0].__name__} after a TestCase, so its tests"
                f" would go unseeded. List it first: class {cls.__name__}"
                f"({', '.join(b.__name__ for b in bases)}):"
            )
        # Wrapped, so one that skips super() or creates data before it is still covered,
        # including one from another mixin listed before FactoryBotMixin.
        setup = _resolved(cls, "setUpClass")
        if isinstance(setup, classmethod):
            cls.setUpClass = classmethod(_class_scoped(setup.__func__))  # pyright: ignore[reportAttributeAccessIssue]
        call = _resolved(cls, "__call__")
        if call is not None:
            cls.__call__ = _test_scoped(call)

    @classmethod
    def setUpClass(cls):
        with _class_scope(cls):
            super().setUpClass()  # pyright: ignore[reportAttributeAccessIssue]

    # __call__, not run(): Django's wraps run() with per-test setup that may create data.
    def __call__(self, *args, **kwargs):
        with _test_scope(self):
            return super().__call__(*args, **kwargs)  # pyright: ignore[reportAttributeAccessIssue]


def _resolved(cls, name):
    """The definition of `name` that cls runs, unless a FactoryBotMixin class already wraps it."""
    owner = next(c for c in cls.__mro__ if name in c.__dict__)
    if owner is cls or not issubclass(owner, FactoryBotMixin):
        return owner.__dict__[name]


_in_test: set[unittest.TestCase] = set()
_in_class_setup: set[type] = set()


@contextlib.contextmanager
def _test_scope(test):
    """Seed from the test's id, and end any persist_with set in it when it ends."""
    if test in _in_test:  # a wrapped __call__ calling super()
        yield
        return
    fake.seed(test.id())
    owner = object()
    _core._enter_owner(owner)
    _in_test.add(test)
    try:
        yield
    finally:
        _in_test.discard(test)
        _core._end_owner(owner)


def _test_scoped(call):
    @functools.wraps(call)
    def scoped(self, *args, **kwargs):
        with _test_scope(self):
            return call(self, *args, **kwargs)

    return scoped


@contextlib.contextmanager
def _class_scope(cls):
    """Seed from the class's own key, and give its persist_with to the class until its cleanups."""
    if cls in _in_class_setup:  # a wrapped setUpClass calling super()
        yield
        return
    owner = object()
    cls.addClassCleanup(_core._end_owner, owner)  # runs even if setUpClass raises
    _in_class_setup.add(cls)
    try:
        with _fake.scoped(f"{cls.__module__}.{cls.__qualname__}", outlives_test=True):
            # Left entered: a persist_with in tearDownClass is the class's too.
            _core._enter_owner(owner)
            yield
    finally:
        _in_class_setup.discard(cls)


def _class_scoped(setup):
    @functools.wraps(setup)
    def scoped(cls):
        with _class_scope(cls):
            setup(cls)

    return scoped
