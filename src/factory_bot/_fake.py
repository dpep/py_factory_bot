import ast
import contextlib
import difflib
import functools

from faker import Faker
from faker.config import AVAILABLE_LOCALES
from faker.generator import Generator
from faker.proxy import UniqueProxy  # pyright: ignore[reportAttributeAccessIssue]  # not in the stub

from ._core import FactoryError, _defining_factory

# Generator's own methods (add_provider, ...) set the generator up; format and parse make values.
_HELPERS = frozenset(dir(Generator)) - {"format", "parse"}


class _Fake(Faker):
    """Faker that refuses a provider call made while a factory body runs: it would freeze one value.
    fake["ja_JP"] gives a Faker for another locale, sharing fake's random and fake.unique's values,
    so seeding fake seeds it too. fake.seed(x) seeds that stream; Faker.seed stays Faker's."""

    def __init__(self, locale=None, *, name="fake"):
        super().__init__(locale)
        self._name, self._locale_fakes = name, {}
        self._root, self._generation = self, 0  # _generation counts seeds, for scoped()
        self._unique_proxy = _Unique(self)
        # Its own random from the start: the first seed_instance swaps out Faker's shared one,
        # which would leave other locales behind.
        self.seed_instance()

    def __getitem__(self, locale):
        try:
            return super().__getitem__(locale)
        except KeyError:
            pass
        locale = locale.replace("-", "_")
        if locale not in self._locale_fakes:
            name = f'{self._name}["{locale}"]'
            try:
                other = _Fake(locale, name=name)
            except AttributeError:  # Faker's "Invalid configuration for faker locale"
                like = [f'{self._name}["{each}"]' for each in _locales_like(locale)]
                raise _FakeError(
                    f"{name}: Faker has no locale {locale!r}.{_did_you_mean(like)}"
                ) from None
            other.random = super().random  # pyright: ignore[reportAttributeAccessIssue]
            other._root = self._root
            other._unique_proxy._seen = self._unique_proxy._seen
            other._unique_proxy._sentinel = self._unique_proxy._sentinel
            self._locale_fakes[locale] = other
        return self._locale_fakes[locale]

    def __getattribute__(self, attr):
        # On an instance only: Faker.seed, on the class, still seeds Faker's shared random.
        if attr == "seed":
            attr = "_reseed"
        return super().__getattribute__(attr)

    def _reseed(self, seed=None):
        """Seed the stream this fake and its locales share, and clear fake.unique."""
        root = self._root
        root._generation += 1
        root.seed_instance(seed)
        root.unique.clear()  # its seen-values would otherwise make output depend on history

    def __getattr__(self, attr):
        # Only reached for what Faker proxies to its Generator: provider methods and Generator
        # helpers. Faker's own members (unique, seed_instance, random, ...) are found first.
        try:
            value = super().__getattr__(attr)
        except AttributeError:
            if attr.startswith("_"):  # copy, pickle and friends probe for dunders
                raise
            raise self._no_attribute(attr, self._name) from None
        if callable(value) and attr not in _HELPERS and _defining_factory():
            return _guard(f"{self._name}.{attr}", value)
        return value

    def _no_attribute(self, attr, written):
        """The error for a missing attr, suggesting the near name on the object written: fake.unique."""
        names = {n for n in [*dir(self), *dir(self.factories[0])] if n[0] != "_"}
        like = difflib.get_close_matches(attr, [*names, "seed"], n=1)
        return _FakeError(
            f"{written} has no attribute {attr!r}."
            + _did_you_mean([f"{written}.{each}" for each in like]),
            factory=_defining_factory(),
        )

    # Faker's proxies call back into fake: guard them too, so the error names the call written.
    # Faker's stub doesn't declare them, hence the ignores.
    @property
    def unique(self):
        proxy = super().unique  # pyright: ignore[reportAttributeAccessIssue]
        return _Proxy(proxy, f"{self._name}.unique") if _defining_factory() else proxy

    @property
    def optional(self):
        proxy = super().optional  # pyright: ignore[reportAttributeAccessIssue]
        return _Proxy(proxy, f"{self._name}.optional") if _defining_factory() else proxy

    # fake.random.choice(...) in a body freezes a value just as a provider call does.
    @property
    def random(self):
        value = super().random  # pyright: ignore[reportAttributeAccessIssue]
        return _Proxy(value, f"{self._name}.random") if _defining_factory() else value

    @random.setter
    def random(self, value):
        Faker.random.__set__(self, value)  # pyright: ignore[reportAttributeAccessIssue]


class _FakeError(FactoryError, AttributeError):
    """An AttributeError too, so hasattr(fake, ...) and getattr(fake, x, default) still work."""


def _did_you_mean(candidates):
    return f" Did you mean {' or '.join(candidates)}?" if candidates else ""


def _locales_like(locale):
    """Locales whose language or country is the one written, "jp" -> ja_JP, else near spellings."""
    key = locale.lower()
    by_part = [
        each
        for each in AVAILABLE_LOCALES
        if key in (each.split("_")[0].lower(), each.split("_")[-1].lower())
    ]
    return by_part[:3] or difflib.get_close_matches(locale, AVAILABLE_LOCALES, n=3)


class _Unique(UniqueProxy):
    def __getattr__(self, name):
        try:
            return super().__getattr__(name)
        except _FakeError:
            fake = self._proxy
            raise fake._no_attribute(name, f"{fake._name}.unique") from None

    def clear(self):
        self._seen.clear()  # in place: other locales' fake.unique shares it


class _Proxy:
    def __init__(self, proxy, prefix):
        self._proxy, self._prefix = proxy, prefix

    def __getattr__(self, attr):
        value = getattr(self._proxy, attr)
        if attr == "exclude_types":
            # Returns another UniqueProxy: guard it too, under the call as written.
            prefix = f"{self._prefix}.exclude_types(...)"
            return lambda *args, **kwargs: _Proxy(value(*args, **kwargs), prefix)
        if attr == "clear" or not callable(value):
            return value
        return _guard(f"{self._prefix}.{attr}", value)


def _guard(name, method):
    # wraps sets __wrapped__, so inspect.signature (and dependency injection) sees the provider's.
    @functools.wraps(method)
    def guarded(*args, **kwargs):
        if factory := _defining_factory():
            fix = (
                f"Wrap it in a lambda: lambda: {name}({_arguments(args, kwargs)})"
                if args or kwargs
                else f"Pass the method itself, without parentheses: {name}"
            )
            raise FactoryError(
                f"{name}() was called while the factory was being defined,"
                f" so every build would get the same value. {fix}",
                factory=factory,
            )
        return method(*args, **kwargs)

    return guarded


def _arguments(args, kwargs):
    """The call's arguments as code to paste, or ... when a value's repr isn't a short literal."""
    parts = [repr(a) for a in args] + [f"{k}={v!r}" for k, v in kwargs.items()]
    text = ", ".join(parts)
    try:
        literal = all(ast.literal_eval(repr(v)) == v for v in [*args, *kwargs.values()])
    except Exception:  # noqa: BLE001 - any repr, or an == that raises (a numpy array)
        literal = False
    return text if literal and len(text) <= 60 else "..."


_instance = _Fake()
fake: Faker = _instance


@contextlib.contextmanager
def scoped(key: str, *, outlives_test: bool = False):
    """Draw from a stream seeded by key, then resume the stream it interrupted: unless the
    scope called fake.seed(), which is the stream it chose for the test. A scope that outlives
    the test setting it up keeps its fake.unique values and any fake.seed() to itself, so that
    test's data doesn't depend on whether it was first."""
    # Faker's random, unguarded: a factory body may import a module, which opens a scope.
    stream = Faker.random.__get__(_instance)  # pyright: ignore[reportAttributeAccessIssue]
    state, generation = stream.getstate(), _instance._generation
    seen = fake.unique._seen
    outer = dict(seen)
    if outlives_test:
        seen.clear()
    fake.seed_instance(key)
    try:
        yield
    finally:
        if outlives_test:
            seen.clear()
            seen.update(outer)
        if outlives_test or _instance._generation == generation:
            stream.setstate(state)


def importing(relative):
    """The scope for importing the module at relative, its path from the root (pytest's rootdir,
    or the root a lookup or discover() searched): its import-time fake values, and those of the
    modules it imports first, are the same whoever imports it from that root."""
    return scoped(f"import:{relative}", outlives_test=True)
