import contextlib
import functools

from faker import Faker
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
            other = _Fake(locale, name=f'{self._name}["{locale}"]')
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
        value = super().__getattr__(attr)
        if callable(value) and attr not in _HELPERS and _defining_factory():
            return _guard(f"{self._name}.{attr}", value)
        return value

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


class _Unique(UniqueProxy):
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
            raise FactoryError(
                f"{name}() was called while the factory was being defined,"
                " so every build would get the same value."
                f" Pass the method instead, without parentheses: {name}"
                f" (or lambda: {name}(...) for arguments)",
                factory=factory,
            )
        return method(*args, **kwargs)

    return guarded


_instance = _Fake()
fake: Faker = _instance


@contextlib.contextmanager
def scoped(key: str, *, own_unique: bool = False):
    """Draw from a stream seeded by key, then resume the stream it interrupted: unless the
    scope called fake.seed(), which is the stream it chose. With own_unique, fake.unique's
    values drawn inside are kept apart from those outside."""
    state, generation = fake.random.getstate(), _instance._generation
    seen = fake.unique._seen
    outer = dict(seen)
    if own_unique:
        seen.clear()
    fake.seed_instance(key)
    try:
        yield
    finally:
        if own_unique:
            seen.clear()
            seen.update(outer)
        if _instance._generation == generation:
            fake.random.setstate(state)
