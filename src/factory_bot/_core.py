import collections
import contextlib
import copy
import difflib
import functools
import inspect
import itertools
import logging
import os
import re
import sys
import types
import weakref
from collections.abc import Callable
from contextvars import ContextVar
from dataclasses import dataclass
from time import perf_counter
from typing import (
    TYPE_CHECKING,
    Any,
    Generic,
    Literal,
    Protocol,
    TypeGuard,
    TypeVar,
    overload,
)

from faker.providers import BaseProvider

if TYPE_CHECKING:  # factory_bot imports factory_boy only when as_factory_boy() runs
    from factory.base import Factory as FactoryBoyFactory

if sys.version_info >= (3, 14):
    import annotationlib

_registry: dict[str, "_Definition"] = {}
# Set by discovery: why a factory module may be missing, as the fix 'No factory named' suggests.
_import_hint: str | None = None
# Set by the pytest plugin while collecting: imports what factory modules it can, before a
# lookup by name gives up.
_on_miss: Callable[[], None] | None = None
# Set by the pytest plugin to its rootdir: messages show paths relative to it, else to the cwd.
# None, outside pytest: a lookup by name that misses imports the module that defines it.
_root: str | None = None
_sequences: weakref.WeakSet["_Sequence"] = weakref.WeakSet()
# What is running right now, innermost last: factory and trait bodies (definition time), and
# builds. Immutable tuples, so a thread or task that copied the context never sees another's pushes.
_stack: ContextVar[tuple["_Definition", ...]] = ContextVar(
    "factory_bot_stack", default=()
)
# While a build makes an association that deep keys reach: their path as written, `head__`.
_merging: ContextVar[str] = ContextVar("factory_bot_merging", default="")
_building: ContextVar[tuple["_Evaluator", ...]] = ContextVar(
    "factory_bot_building", default=()
)
# Inside an as_factory_boy class's create, the call that builds instead: create then
# constructs an object with nothing to save it, as factory_boy's Factory does.
_lenient_create: ContextVar[str | None] = ContextVar(
    "factory_bot_lenient_create", default=None
)
_logger = logging.getLogger("factory_bot")


def _defining_factory() -> str | None:
    """The innermost factory whose body is running right now, if any."""
    return next((d.name for d in reversed(_stack.get()) if d.kind == "factory"), None)


class FactoryError(Exception):
    """factory_bot's error. `factory` names the factory it happened in, and prefixes the message."""

    __module__ = "factory_bot"  # as tracebacks name it

    def __init__(self, message: str = "", *, factory: str | None = None):
        super().__init__(message)
        self.factory = factory

    def __str__(self) -> str:
        message = super().__str__()
        return f"Factory {self.factory!r}: {message}" if self.factory else message


class FactoryWarning(UserWarning):
    """A factory that works but likely isn't what you meant, such as a value frozen at definition."""


class LintError(FactoryError):
    """What lint() raises: its message lists every failing call, and `failures` holds them as data."""

    @dataclass(frozen=True)
    class Failure:
        """One failing call. `location` is the file:line of the attribute or callback that failed."""

        call: str
        factory: str
        traits: tuple[str, ...]
        error: Exception
        location: str | None

    def __init__(self, message: str, failures: "list[LintError.Failure]"):
        super().__init__(message)
        self.failures = failures


# factory_boy's and factory_bot's (Ruby) names, as the method or module name someone reaches for.
_STRATEGY_METHODS = {
    "build": "build",
    "create": "create",
    "attributes_for": "attributes_for",
    "build_list": "build_list",
    "create_list": "create_list",
    "build_batch": "build_list",
    "create_batch": "create_list",
}
_MOVED = {
    "create_batch": "create_list(factory, n, ...)",
    "build_batch": "build_list(factory, n, ...)",
    "seed": "fake.seed(x)",
    "reset_sequence": "reset_sequences()",
}


def _missing_module_name(name: str) -> AttributeError:
    """What `factory_bot.<name>` raises for a name it doesn't have."""
    message = f"module 'factory_bot' has no attribute {name!r}"
    if fix := _MOVED.get(name):
        return AttributeError(f"{message}. Use {fix}")
    return AttributeError(message)


T = TypeVar("T")
T_co = TypeVar("T_co", covariant=True)


class Factory(Generic[T_co]):
    """What @factory returns: pass it wherever a factory's name goes, and get its model's type back."""

    __slots__ = ("name",)

    def __init__(self, name: str) -> None:
        self.name = name

    def __repr__(self) -> str:
        return f"<Factory {self.name!r}>"

    if not TYPE_CHECKING:  # a method stays a type error

        def __getattr__(self, name):
            function = _STRATEGY_METHODS.get(name)
            if function is None:
                raise AttributeError(f"'Factory' object has no attribute {name!r}")
            count = ", n" if function.endswith("_list") else ""
            raise AttributeError(
                f"Call {function}({self.name}{count}), not {self.name}.{name}(): factory_bot's functions take the factory."
            )


class _FactoryBoy(Protocol[T_co]):
    """A factory_boy factory class, typed by its model when it's written Factory[Author]."""

    @classmethod
    def build(cls, **kwargs: Any) -> T_co: ...
    @classmethod
    def create(cls, **kwargs: Any) -> T_co: ...


@overload
def build(factory: str, /, *traits: str, **overrides: Any) -> Any: ...
@overload
def build(factory: Factory[T], /, *traits: str, **overrides: Any) -> T: ...
@overload
def build(factory: type[_FactoryBoy[T]], /, *traits: str, **overrides: Any) -> T: ...
def build(factory: Any, /, *traits: str, **overrides: Any) -> Any:
    return _run("build", factory, traits, overrides)


@overload
def create(factory: str, /, *traits: str, **overrides: Any) -> Any: ...
@overload
def create(factory: Factory[T], /, *traits: str, **overrides: Any) -> T: ...
@overload
def create(factory: type[_FactoryBoy[T]], /, *traits: str, **overrides: Any) -> T: ...
def create(factory: Any, /, *traits: str, **overrides: Any) -> Any:
    return _run("create", factory, traits, overrides)


def attributes_for(
    factory: str | Factory[Any], /, *traits: str, **overrides: Any
) -> dict[str, Any]:
    return _run("attributes_for", factory, traits, overrides)


@overload
def build_list(
    factory: str, count: int, /, *traits: str, **overrides: Any
) -> list[Any]: ...
@overload
def build_list(
    factory: Factory[T], count: int, /, *traits: str, **overrides: Any
) -> list[T]: ...
@overload
def build_list(
    factory: type[_FactoryBoy[T]], count: int, /, *traits: str, **overrides: Any
) -> list[T]: ...
def build_list(factory: Any, count: int, /, *traits: str, **overrides: Any) -> Any:
    _check_count("build_list", factory, count)
    return [build(factory, *traits, **overrides) for _ in range(count)]


@overload
def create_list(
    factory: str, count: int, /, *traits: str, **overrides: Any
) -> list[Any]: ...
@overload
def create_list(
    factory: Factory[T], count: int, /, *traits: str, **overrides: Any
) -> list[T]: ...
@overload
def create_list(
    factory: type[_FactoryBoy[T]], count: int, /, *traits: str, **overrides: Any
) -> list[T]: ...
def create_list(factory: Any, count: int, /, *traits: str, **overrides: Any) -> Any:
    _check_count("create_list", factory, count)
    return [create(factory, *traits, **overrides) for _ in range(count)]


def _check_count(function, factory, count):
    if isinstance(count, str):  # factory_boy's and Ruby's order: traits, then the count
        shown = (
            factory.name if isinstance(factory, Factory) else _shown(_target(factory))
        )
        if count.isdigit():
            raise FactoryError(
                f"{function}() takes the count as a number: {function}({shown}, {count}), not {count!r}"
            )
        raise FactoryError(
            f'{function}() takes the count before any traits: {function}({shown}, 3, "{count}"),'
            f" not {count!r}"
        )


def lint(
    *factories: str | Factory[Any],
    strategy: Literal["build", "create"] = "create",
) -> list[str]:
    """Create every factory (or those given) once, then once with each trait; return the calls made.

    A factory whose object nothing can save (no save(), not a SQLAlchemy model, and no
    persist_with other than a SQLAlchemy session) is checked with build instead. On any failure, raise one LintError listing every failing call, and with no
    factories registered, raise FactoryError rather than check nothing. Its builds are real
    ones: they save rows and use up sequence numbers and fake.unique values, so run it inside a
    test, whose transaction cleans up. strategy="build" checks without a database.
    """
    if strategy not in ("build", "create"):
        raise FactoryError(
            f"lint() takes strategy='build' or 'create', not {strategy!r}"
        )
    if not factories and not _registry and _cleared.names:
        raise FactoryError(
            f"lint() found no factories to check: clear_factories() ({_cleared.site})"
            " removed them. Define factories at module level, so every test sees them."
        )
    if not factories and not _registry:
        raise FactoryError(
            "lint() found no factories to check: none are registered."
            " Import the module that defines them, or name it factories.py so the pytest plugin finds it."
        )
    definitions = [_lookup(_name_of(fac, call="lint")) for fac in factories] or list(
        _registry.values()
    )

    def label(strategy, name, case):
        return f"{strategy}({', '.join(map(repr, (name, *case)))})"

    def strategy_for(d):
        # A model class nothing saves is built by every real call, so build it once here.
        model = _model_if_resolved(d)
        if isinstance(model, type) and _nothing_saves(model, _savers()):
            return "build"
        return strategy

    def cases(d):
        try:
            return [(), *((t,) for t in d.visible_traits())]
        except FactoryError:  # a missing parent: its call reports it
            return [()]

    calls = {
        label(strategy_for(d), d.name, case): (strategy_for(d), d.name, case)
        for d in definitions
        for case in cases(d)
    }
    failures, checked = [], []
    for call, (run, name, case) in calls.items():
        try:
            _lint_run(run, name, case)
        except Exception as e:  # noqa: BLE001  # reporting every failure is the point
            error = e
            # A factory nothing can save is used with build, so that's the call to check.
            if run == "create" and getattr(e, _UNSAVEABLE, False):
                try:
                    if _builds_unsaveable(name, case):
                        checked.append(label("build", name, case))
                        continue
                except Exception as build_error:  # noqa: BLE001
                    # A build that fails to save something fails as the create did.
                    if not getattr(build_error, _UNSAVEABLE, False):
                        call, error = label("build", name, case), build_error
            error.add_note(f"factory_bot.lint: {call}")
            location = getattr(error, _LOCATION, None)
            failures.append(LintError.Failure(call, name, case, error, location))
        else:
            checked.append(call)
    if failures:
        lines = "".join(f"\n  {x.call}: {_lint_line(x.error)}" for x in failures)
        # Only a create needs a database, factory_bot's own errors aren't a missing one,
        # and an open test transaction is one.
        if (
            not checked
            and all(
                x.call.startswith("create(") and not isinstance(x.error, FactoryError)
                for x in failures
            )
            and not _test_transactions()
        ):
            lines += '\nEvery call failed. With no database, lint(strategy="build") checks without one.'
        raise LintError(
            f"lint: {len(failures)} of {len(calls)} builds failed:{lines}", failures
        ) from ExceptionGroup("lint failures", [x.error for x in failures])
    return checked


def _lint_line(error):
    """The error, and the factory it happened in: a failure reached through another factory
    is the inner one's to fix."""
    notes = getattr(error, "__notes__", [])
    where = next((f" ({n})" for n in notes if n.startswith("while ")), "")
    hint = getattr(error, _HINT, None)
    return f"{type(error).__name__}: {error}{where}" + (f" {hint}" if hint else "")


def _lint_run(strategy, name, case):
    # A build saves too, through association.create or the model's own function.
    with _savepoint():
        return _run(strategy, name, case, {})


def _builds_unsaveable(name, case):
    """Whether nothing could save what build makes. Raises what the build raises."""
    return _nothing_saves(_lint_run("build", name, case), _savers())


# Markers are typed `object`: opaque, good only for handing back to factory_bot.
# The first overload keeps `lambda n:` inferred as `n: int`.
@overload
def sequence(fn: Callable[[int], Any], /) -> object: ...
@overload
def sequence(fn: Callable[..., Any], /) -> object: ...
def sequence(fn: Callable[..., Any], /) -> object:
    """A value built from a counter that starts at 1, e.g. sequence(lambda n: f"user{n}").

    The counter comes first; other parameters are attributes, injected by name.
    """
    if not _takes_leading_argument(fn):
        raise FactoryError(
            f'sequence() takes a function of the counter, e.g. sequence(lambda n: f"user{{n}}"), not {fn!r}'
        )
    return _Sequence(fn)


class _AssociationFunction:
    """Another factory's object, built or created along with this one: association(post).

    Called while a build is running (from a lazy attribute or callback), it builds now.
    association.create(post) always creates it, even when this one is only built.
    """

    def __call__(
        self,
        factory: str | Factory[Any] | type[_FactoryBoy[Any]],
        /,
        *traits: str,
        **overrides: Any,
    ) -> Any:
        return _associate(factory, traits, overrides, create=False)

    def create(
        self,
        factory: str | Factory[Any] | type[_FactoryBoy[Any]],
        /,
        *traits: str,
        **overrides: Any,
    ) -> Any:
        """Another factory's object, created even when this one is only built."""
        return _associate(factory, traits, overrides, create=True)

    def __repr__(self):
        return "<function association>"


association = _AssociationFunction()


def _associate(factory, traits, overrides, create):
    target = _target(factory)
    building = _building.get()
    if isinstance(target, str):  # factory_boy evaluates its own declarations
        in_body = not building and _defining_factory() is not None
        for name, value in overrides.items():
            _refuse_factory_boy_declaration(name, value, target, called=in_body)
    marker = _Association(target, traits, overrides, create=create)
    if building:
        return building[-1].associate(marker)
    return marker


def transient(value: object) -> object:
    """An attribute other attributes can depend on that never reaches the model."""
    return _Transient(value)


@overload
def as_factory_boy(factory: str, /) -> type[Any]: ...
@overload
def as_factory_boy(factory: Factory[T], /) -> "type[FactoryBoyFactory[T]]": ...
def as_factory_boy(factory: str | Factory[Any], /) -> type[Any]:
    """A factory_boy factory class that builds and creates through this factory, for factory_boy parents.

    Named after the factory (PostFactory for post), with its model as Meta.model, and the same
    class on every call. Keywords arrive the way factory_boy writes them: admin=True turns on
    a trait, author__name= overrides an association.
    """
    definition = _lookup(_name_of(factory))
    try:
        from . import _factory_boy
    except ImportError as e:
        raise FactoryError(
            "as_factory_boy() needs factory_boy: pip install factory_boy"
        ) from e
    return _factory_boy.factory_class(definition)


def clear_factories() -> None:
    if _registry:  # an autouse fixture clears again: keep what the first clear removed
        _cleared.names = set(_registry)
        _cleared.site = _caller_site()
    _registry.clear()


@dataclass
class _Registrations:
    count: int = 0  # ever made, so a registry that changed reads differently


_registrations = _Registrations()


@dataclass
class _Cleared:
    """What the last clear_factories() removed, and where it was called, for 'No factory named'."""

    names: set[str]
    site: str = ""


_cleared = _Cleared(set())


def reset_sequences() -> None:
    for seq in _sequences:
        seq.reset()


class _Definition:
    """A factory or a trait: what its body declared, recorded once at definition time."""

    def __init__(self, name, model, body, kind="factory", parent=None):
        self.name, self.model, self.body, self.kind = name, model, body, kind
        self.parent_name = parent
        self.attributes = {}
        self.traits: dict[str, _Definition] = {}
        self.callbacks = {"after_build": [], "after_create": []}
        self.sites: dict[str, str] = {}  # attribute -> file:line of its f.name = ...
        self.import_run = None  # set by _register
        # By _refuse_objects_as_ids: True, or the registration count when it couldn't tell.
        self.ids_checked: bool | int | None = None

    @property
    def parent(self):
        """The parent factory, looked up by name when used: its module may load after this one's."""
        if self.parent_name is None:
            return None
        try:
            return _lookup(self.parent_name)
        except FactoryError as e:
            raise FactoryError(
                f"@factory(parent={self.parent_name!r}) def {self.name}: {e}"
            ) from None

    def lineage(self):
        """The parents, outermost first, then this factory."""
        chain: list[_Definition] = [self]
        while (parent := chain[0].parent) is not None:
            if parent in chain:
                loop = " -> ".join(d.name for d in [*reversed(chain), parent])
                raise FactoryError(
                    f"its parents loop: {loop}. Give one of them a model instead of a parent.",
                    factory=self.name,
                )
            chain.insert(0, parent)
        return chain

    def resolved_model(self):
        """The model this factory builds: its own, else the nearest parent's."""
        if self.model is not None:
            return self.model
        return next(d.model for d in reversed(self.lineage()) if d.model is not None)

    @functools.cached_property
    def takes_any_keyword(self):
        # A signature costs more to read than a build; a factory's model never changes.
        return _takes_any_keyword(self.resolved_model())

    def visible_traits(self):
        """Every trait this factory can apply, its own winning over a parent's of the same name."""
        return {name: t for d in self.lineage() for name, t in d.traits.items()}

    def keys(self):
        """The keys an override may name: every attribute of the lineage and its traits, and each association's `<name>_id`."""
        layers = [*self.lineage(), *self.visible_traits().values()]
        attributes = [item for d in layers for item in d.attributes.items()]
        return {n for n, _ in attributes} | {
            f"{n}_id" for n, v in attributes if isinstance(_unwrap(v), _Association)
        }

    def _find_traits(self, names):
        traits = self.visible_traits()
        for name in names:
            if name not in traits:
                raise FactoryError(
                    f"Factory {self.name!r} has no trait {name!r}.{_suggest(name, traits)}"
                    f" Traits: {', '.join(traits) or '(none)'}"
                )
        return [traits[name] for name in dict.fromkeys(names)]  # each applies once

    def resolve(self, trait_names, overrides, declarations=None, strategy="build"):
        """The lineage, then the named traits, then the declarations, then the overrides: later layers win.

        Declarations are an association's overrides written in a body: evaluated like the
        factory's own attributes, where overrides are used as given. Deep keys, `head__key=`,
        are set aside for the association `head` makes.
        """
        lineage = self.lineage()
        layers = [*lineage, *self._find_traits(trait_names)]
        declarations = declarations or {}
        attributes = {n: v for layer in layers for n, v in layer.attributes.items()}
        deep = self._deep(
            lineage, attributes, overrides, declarations, trait_names, strategy
        )
        deep_keys = _deep_keys(deep)
        overrides = {k: v for k, v in overrides.items() if k not in deep_keys}
        declarations = {k: v for k, v in declarations.items() if k not in deep_keys}
        values = [*(layer.attributes for layer in layers), declarations, overrides]
        layered = {n: v for layer in values[:-1] for n, v in layer.items()}
        definitions = {**layered, **{n: _Given(v) for n, v in overrides.items()}}
        passed = {**declarations, **overrides}
        return _Plan(
            factory=self.name,
            definitions=definitions,
            transients={
                n
                for layer in values
                for n, v in layer.items()
                if isinstance(v, _Transient)
            },
            declared={n for layer in layers for n in layer.attributes},
            passed=set(passed),
            sites={n: site for layer in layers for n, site in layer.sites.items()},
            bodies={n: layer.body for layer in layers for n in layer.sites},
            associations={
                n
                for n, v in definitions.items()
                if isinstance(v, _Association) and n not in overrides and n not in deep
            },
            deep=deep,
            replaced={
                key[:-3]: key
                for key in passed
                if key.endswith("_id")
                and key[:-3] not in passed
                and isinstance(_unwrap(definitions.get(key[:-3])), _Association)
            },
            model=self.resolved_model(),
            callbacks={
                kind: [cb for layer in layers for cb in layer.callbacks[kind]]
                for kind in self.callbacks
            },
            modules={layer.body.__module__ for layer in layers},
        )

    def _deep(
        self, lineage, attributes, overrides, declarations, trait_names, strategy
    ):
        """Deep keys by the attribute they reach: head -> (overrides, declarations), each without `head__`.

        A key the factory declares whole, or whose head it doesn't declare, isn't deep: it goes
        to the model as any other key would.
        """
        everywhere = {
            n: v
            for layer in [*lineage, *self.visible_traits().values()]
            for n, v in layer.attributes.items()
        }
        deep: dict[str, tuple[dict[str, Any], dict[str, Any]]] = {}
        for slot, layer in ((0, overrides), (1, declarations)):
            for key, value in layer.items():
                head, _, rest = key.partition("__")
                if rest and key not in everywhere and head in everywhere:
                    deep.setdefault(head, ({}, {}))[slot][rest] = value
        passed = {**declarations, **overrides}
        for head, (given, declared) in deep.items():
            key = f"{head}__{next(iter({**declared, **given}))}"
            value = _unwrap(attributes.get(head, everywhere[head]))
            if not _takes_deep_keys(value):
                why = (
                    "is a sequence, and a deep key reaches only an association the factory"
                    " declares, or the one a lambda returns"
                    if isinstance(value, _Sequence)
                    else "isn't an association, so a deep key has nothing to reach into"
                )
                raise FactoryError(
                    f"{key}=: {head!r} {why}. Pass the whole value: {head}=...",
                    factory=self.name,
                )
            if head not in attributes:
                owner = next(
                    t for t in self.visible_traits().values() if head in t.attributes
                )
                keys = ", ".join(
                    f"{head}__{k}={_pasteable(v)}"
                    for k, v in {**declared, **given}.items()
                )
                traits = "".join(f'"{t}", ' for t in [*trait_names, owner.name])
                raise FactoryError(
                    f"{key}=: {head!r} is declared only in trait {owner.name!r}."
                    f" Apply it: {strategy}({self.name}, {traits}{keys})",
                    factory=self.name,
                )
            for other in (head, f"{head}_id"):
                if other in passed:
                    raise FactoryError(
                        f"{key}= reaches into {head!r}, but {other}= is given too, and replaces it."
                        f" Pass one: set the value on what's passed as {head}=,"
                        f" or drop {other}= to keep the declared association.",
                        factory=self.name,
                    )
        return deep


@dataclass
class _Plan:
    """One build's declarations, every layer applied: which value wins for each name, and its kind."""

    factory: str
    # In declaration order. Overrides are wrapped in _Given.
    definitions: dict[str, Any]
    # Transient in any layer stays transient, whatever a later layer assigns.
    transients: set[str]
    # What the factory and its traits declare, overrides aside.
    declared: set[str]
    # Overrides and an association's declarations: values the factory's own layers don't decide.
    passed: set[str]
    # Where the winning layer assigned each declared attribute: file:line, and its body.
    sites: dict[str, str]
    bodies: dict[str, Callable[..., Any]]
    # Associations declared and not passed: attributes_for leaves them out.
    associations: set[str]
    # Associations not made because an override gave their `<name>_id`: name -> that key.
    replaced: dict[str, str]
    # Deep keys by the association they reach: name -> (overrides, declarations).
    deep: dict[str, tuple[dict[str, Any], dict[str, Any]]]
    model: Callable[..., Any]
    # By kind, in layer order.
    callbacks: dict[str, list[Callable[..., Any]]]
    # Where the factory's and its traits' bodies live: the code its users wrote.
    modules: set[str]


def _register(definition):
    definition.import_run = _import_run(definition.body)
    if existing := _registry.get(definition.name):
        first, again = existing.body, definition.body
        run = existing.import_run  # specs are equal by value: compare identity
        reloaded = run is not None and run is not definition.import_run
        # One module name can hold two files: pytest loads each rootless conftest.py as "conftest".
        same_file = first.__code__.co_filename == again.__code__.co_filename
        if reloaded and same_file and first.__module__ == again.__module__:
            _store(definition)
            return
        same_line = _where(first) == _where(again)
        if same_line and first.__module__ != again.__module__:
            fix = (
                f": the same file was imported twice, as {first.__module__!r}"
                f" and as {again.__module__!r}. Import it under one name."
            )
        elif same_file:
            fix = ". To redefine it, e.g. in a REPL, call clear_factories() first."
        else:
            fix = ". Give one another name, or define it once and import it where it's used."
        again_at = "" if same_line else f", and again{_where(again)}"
        raise FactoryError(
            f"Factory {definition.name!r} is already defined{_where(first)}{again_at}{fix}"
        )
    _store(definition)


def _store(definition):
    _registry[definition.name] = definition
    _registrations.count += 1


def _import_run(body):
    """The run of its module's top-level code that defined body, if it was one: None inside a function."""
    if "<locals>" in body.__qualname__:
        return None
    # importlib.reload() gives the module a fresh __spec__ before running it again.
    return getattr(sys.modules.get(body.__module__), "__spec__", None)


class _Marker:
    """A declaration evaluated at build time, rather than a value used as given."""


class _Sequence(_Marker):
    def __init__(self, fn):
        self.fn = fn
        try:
            self.counter_name = next(iter(_signature(fn).parameters))
        except (ValueError, StopIteration):  # sequence() checked it takes the counter
            self.counter_name = None
        self.reset()
        _sequences.add(self)

    def reset(self):
        self.counter = itertools.count(1)

    def __repr__(self):
        return f"<sequence{_where(self.fn)}>"


class _Association(_Marker):
    def __init__(self, factory, traits, overrides, declarations=None, create=False):
        # A factory_bot factory's name, or a factory_boy class.
        self.factory, self.traits, self.overrides = factory, traits, overrides
        self.create = (
            create  # association.create: created whatever the parent's strategy
        )
        # A given association's overrides from a body, evaluated as declarations.
        self.declarations = declarations

    def __repr__(self):
        return f"<{self.call} {_shown(self.factory)}>"

    @property
    def call(self):
        """How it was declared, for code an error suggests."""
        return "association.create" if self.create else "association"

    def __getattr__(self, attr):
        building = _building.get()
        if attr.startswith("__") or not (building and building[-1].deferring):
            raise AttributeError(f"{self!r} has no attribute {attr!r}")
        raise AttributeError(
            f"{self!r} has no {attr!r}: deep keys reach this attribute, so association() inside"
            " its lambda returns the association to merge into, not the object."
            " An attribute that reads the new object can't take deep keys: pass the whole value."
        )


class _Transient(_Marker):
    def __init__(self, value):
        self.value = value

    def __repr__(self):
        return f"<transient {self.value!r}>"


class _Given:
    """A value passed at build time: never copied, and never called unless it is a marker or a Faker method."""

    def __init__(self, value):
        self.value = value


class _Evaluator:
    """Resolves one build's attributes, each at most once, in dependency order."""

    def __init__(self, strategy, plan, via=None, log=None):
        self.strategy = strategy
        self.plan = plan
        self.via = via  # (label, key) of the association that started this build
        # The top-level build's debug lines, in build order, or None when DEBUG is off.
        self.log = log
        self.numbers = {}  # sequence numbers drawn, by attribute, while logging
        self.values = {}
        self.resolving = []
        self.noted = None  # the exception this build last annotated
        # Declared, and each a lambda returned this build: only running a lambda shows it.
        self.associations = set(plan.associations)
        # While a lambda runs: what its association() calls return.
        self.made = None
        # While a lambda that deep keys reach runs: association() returns the call, unbuilt.
        self.deferring = False
        self.unsaved = False  # created through as_factory_boy with nothing to save it

    def attributes(self):
        names = self.plan.definitions.keys()  # declaration order
        values = {name: self.get(name) for name in names if self.exposes(name)}
        return {name: v for name, v in values.items() if self.exposes(name)}

    def exposes(self, name):
        if name in self.plan.transients or name in self.plan.replaced:
            return False
        return not (self.strategy == "attributes_for" and name in self.associations)

    def get(self, name):
        if name in self.values:
            return self.values[name]
        if name in self.resolving:
            if self.resolving[-1] == name:
                raise self.error(
                    f"{name!r} takes itself as a parameter."
                    " To adjust a value once it's worked out, use @after_build."
                )
            cycle = " -> ".join([*self.resolving[self.resolving.index(name) :], name])
            raise self.error(f"circular dependency: {cycle}")
        self.resolving.append(name)
        try:
            definition = self.plan.definitions[name]
            if name in self.plan.deep:
                value = self.merge(name, definition)
            else:
                made = []
                value = self.evaluate(name, definition, made=made)
                if any(value is m for m in made):
                    self.associations.add(name)
            if marker := _marker_in(value):
                raise FactoryError(_never_evaluated(name, marker, value))
            self.values[name] = value
        except Exception as e:
            source = _source(self.plan.definitions[name])
            _locate(e, source)
            self.note(e, f", attribute {name!r}{_where(source)}")
            raise
        finally:
            self.resolving.pop()
        return self.values[name]

    def evaluate(self, name, value, given=False, made=None):
        """made: a list that collects what association() calls in a lambda return."""
        if isinstance(value, _Given):
            if _is_faker_method(value.value):
                return self.call(name, value.value)
            if not isinstance(value.value, _Marker):
                return value.value
            value, given = value.value, True
        if isinstance(value, _Transient):
            return self.evaluate(name, value.value, given, made)
        if isinstance(value, _Sequence):
            first = value.counter_name
            if first != name and first in self.plan.definitions:
                raise self.error(
                    f"{name!r} is a sequence, whose first parameter is the counter,"
                    f" so {first!r} gets the number, not the attribute."
                    f" Put the counter first: sequence(lambda n, {first}: ...){_where(value.fn)}"
                )
            number = next(value.counter)
            if self.log is not None:
                self.numbers[name] = number
            return self.call(name, value.fn, number)
        if isinstance(value, _Association):
            return self.associate(value, name, given)
        if _is_lazy(value):
            return self.call(name, value, made=made)
        return value if given else _fresh(value)

    def merge(self, name, value):
        """The association name declares, or its lambda returns, made with its deep keys merged in."""
        given, declared = self.plan.deep[name]
        keys = ", ".join(f"{name}__{k}=" for k in {**declared, **given})
        where = _where(_source(value))
        while isinstance(value, _Transient):
            value = value.value
        if isinstance(value, _Association):
            assoc, given_assoc = value, False
        else:  # a lambda: resolve() refused anything else
            made = []
            result = self.call(name, value, made=made, defer=True)
            if not (len(made) == 1 and made[0] is result):
                if len(made) > 1:
                    what = f"made {len(made)}: give each other one its own attribute, and take it as a parameter"
                elif made:
                    what = f"returned a {type(result).__name__}"
                else:
                    what = "made none"
                raise self.error(
                    f"{keys} reaches into {name!r}, so its lambda must return the one association()"
                    f" it makes, and this build it {what}. Or pass the whole value: {name}=...{where}"
                )
            assoc, given_assoc = result, True
        passes = {**(assoc.declarations or {}), **assoc.overrides}
        for key in {**declared, **given}:
            head, _, rest = key.partition("__")
            for other in (head, f"{head}_id"):
                if rest and other in passes:
                    raise self.error(
                        f"{name}__{key}= reaches into {other}=, which {name!r} passes its"
                        f" association itself{where}, so a deep key can't reach it."
                        f" Change the value where it comes from, or pass the whole value: {name}=..."
                    )
        if isinstance(assoc.factory, str) and _registered(assoc.factory):
            target = _registry[assoc.factory]
            traits, attributes = target.visible_traits(), target.keys()
            deep = {**declared, **given}
            heads = {k: k.partition("__")[0] for k in deep}
            named = [k for k, h in heads.items() if h in traits and h not in attributes]
            if named:
                # Replacing the association drops what its declaration passes: repeat it.
                keywords = {
                    **passes,
                    **{k: v for k, v in deep.items() if k not in named},
                }
                args = ", ".join(
                    [
                        repr(assoc.factory),
                        *(
                            repr(t)
                            for t in dict.fromkeys(
                                [*assoc.traits, *(heads[k] for k in named)]
                            )
                        ),
                        *(f"{k}={_pasteable(v)}" for k, v in keywords.items()),
                    ]
                )
                keeping = (
                    f", keeping what its declaration{where} passes" if passes else ""
                )
                raise self.error(
                    f"{name}__{named[0]}=: {heads[named[0]]!r} is a trait of {assoc.factory!r}, and a deep key"
                    f" sets an attribute. To apply the trait, pass the whole association{keeping}:"
                    f" {name}={assoc.call}({args})"
                )
        outermost = not _merging.get()  # nested merges leave the note to it
        token = _merging.set(f"{_merging.get()}{name}__")
        try:
            return self.make(assoc, name, given_assoc, (given, declared))
        except Exception as e:
            if outermost:
                e.add_note(f"from {keys} given to {self.plan.factory!r}")
            raise
        finally:
            _merging.reset(token)

    def error(self, message):
        """A FactoryError raised by this build: its message says where, so it needs no note here."""
        self.noted = FactoryError(message)
        return self.noted

    def note(self, e, detail="", verb="building"):
        # A dependency's failure is noted where it happened, not again by each dependent.
        if e is not self.noted:
            e.add_note(f"while {verb} factory {self.plan.factory!r}{detail}")
            self.noted = e

    def call(self, name, fn, *leading, kind="attribute", made=None, defer=False):
        """kind: "callback" when fn is one, taking the instance first.

        made: a list that collects what fn's association() calls return.
        defer: those calls return the association, unbuilt, instead of building it.
        """
        if _is_async(fn):
            raise self.error(
                f"{name!r} is an async def, so calling it gives a coroutine, not a value."
                f" Use a plain def, or await it outside the build and pass the result.{_where(fn)}"
            )
        if _code_is(fn, inspect.isgeneratorfunction):
            raise self.error(
                f"{name!r} is a generator function, so calling it gives a generator, not a value."
                f" Return a list instead, or wrap it in a lambda to store the generator.{_where(fn)}"
            )
        positional, keyword, defaulted = _dependencies(fn, len(leading))
        # A library's defaults, like a Faker method's, are its own business.
        if (
            defaulted
            and getattr(inspect.unwrap(fn), "__module__", None) not in self.plan.modules
        ):
            defaulted = ()
        for dep in defaulted:
            if dep in self.plan.definitions:
                raise self.error(
                    f"{name!r} gives parameter {dep!r} a default, so it's never filled from the attribute."
                    f" Drop the default: lambda {dep}: ...{_where(fn)}"
                )
        for dep in [*positional, *keyword]:
            if dep in self.plan.replaced:
                raise self.error(
                    f"{name!r} depends on {dep!r}, which isn't made because {self.plan.replaced[dep]}= was given."
                    f" Pass {dep}= as well, or drop {self.plan.replaced[dep]}=."
                )
            if dep not in self.plan.definitions:
                raise self.error(
                    f"{name!r} depends on {dep!r}, which is not defined."
                    f"{self.missing_hint(dep, kind)}{_where(fn)}"
                )
        args = [self.get(dep) for dep in positional]
        kwargs = {dep: self.get(dep) for dep in keyword}
        outer = self.made, self.deferring
        self.made, self.deferring = made, defer
        try:
            result = fn(*leading, *args, **kwargs)
        finally:
            self.made, self.deferring = outer
        if inspect.iscoroutine(result):
            result.close()  # else Python warns it was never awaited
            raise self.error(
                f"{name!r} returned a coroutine, not a value."
                f" Await it outside the build and pass the result.{_where(fn)}"
            )
        return result

    def declared_for_factory_boy(self, name, cls, key, value):
        """A body's association override, evaluated before factory_boy's class gets it."""
        if _is_lazy(value) and any(_dependencies(value, 0)[:2]):
            raise self.error(
                f"{name!r} is an association to factory_boy's {cls.__name__}, so {key}= can't take"
                f" parameters: factory_bot has no {cls.__name__} attributes to fill them from."
                f" Use factory.LazyAttribute(lambda o: ...), or move {cls.__name__} to factory_bot.{_where(value)}"
            )
        return self.evaluate(name, value)

    def missing_hint(self, dep, kind):
        """What to write instead of a parameter that names no attribute."""
        traits = _registry[self.plan.factory].visible_traits()
        if owner := next((t for t in traits.values() if dep in t.attributes), None):
            return f" {dep!r} is declared only in trait {owner.name!r}: apply it, or declare it on the factory."
        if hint := _suggest(dep, self.plan.definitions):
            return hint
        if dep in _FACTORY_BOY_PARAMETERS and kind == "callback":
            return (
                " A callback takes the instance first, then attributes by name;"
                " factory_boy's create and extracted aren't passed."
            )
        if dep in _FACTORY_BOY_PARAMETERS:
            return (
                " Parameters are attribute names, not the object:"
                f" lambda {dep}: {dep}.title becomes lambda title: title."
            )
        return ""

    def associate(self, assoc, name=None, given=True):
        name = name or (self.resolving[-1] if self.resolving else None)
        obj = assoc if self.deferring else self.make(assoc, name, given, None)
        if self.made is not None:
            self.made.append(obj)
        return obj

    def make(self, assoc, name, given, deep):
        # attributes_for omits associations, but a dependent attribute may still need the object.
        strategy = "create" if self.strategy == "create" or assoc.create else "build"
        # Written in a body, overrides are declarations: evaluated like this factory's attributes.
        overrides, declarations = (
            (assoc.overrides, assoc.declarations or {})
            if given
            else ({}, assoc.overrides)
        )
        written = {}
        if deep is not None:  # a deep key beats what the factory declared, given or not
            more_given, more_declared = deep
            written = {k: _merging.get() + k for k in {**more_declared, **more_given}}
            declarations = {
                **{k: v for k, v in declarations.items() if k not in more_given},
                **more_declared,
            }
            overrides = {
                **{k: v for k, v in overrides.items() if k not in more_declared},
                **more_given,
            }
        if not isinstance(assoc.factory, str):
            evaluated = {
                key: self.declared_for_factory_boy(name, assoc.factory, key, value)
                for key, value in declarations.items()
            }
            return _run_factory_boy(
                strategy, assoc.factory, assoc.traits, {**evaluated, **overrides}
            )
        if not _registered(assoc.factory):
            what = f"{name!r} is an association" if name else "an association"
            hint = _unknown_factory_hint(assoc.factory, exclude=self.plan.factory)
            raise self.error(
                f"{what} to {assoc.factory!r}, but no factory named {assoc.factory!r}"
                f" is registered{hint}"
            )
        # The same association with the same keywords, inside itself, never ends. The key
        # holds the values' ids, deep keys merged in: a per-build copy would never repeat.
        key = (
            assoc.factory,
            assoc.traits,
            [(k, id(v)) for k, v in {**declarations, **overrides}.items()],
        )
        label = f"{self.plan.factory}.{name}" if name else self.plan.factory
        building = _building.get()
        for i, outer in enumerate(building):
            if outer.via and outer.via[1] == key:
                chain = [e.via[0] for e in building[i:] if e.via]
                raise self.error(
                    f"circular association: {' -> '.join([*chain, label])}"
                )
        return _run(
            strategy,
            assoc.factory,
            assoc.traits,
            overrides,
            (label, key),
            declarations,
            written,
        )


# What factory_boy's LazyAttribute and post_generation functions take.
_FACTORY_BOY_PARAMETERS = {"o", "obj", "self", "instance", "create", "extracted"}


def _run(
    strategy, factory, traits, overrides, via=None, declarations=None, written=None
):
    """written: the keys deep keys gave, as the caller wrote them."""
    target = _target(factory)
    if _defining_factory() is not None:
        shown = _shown(target)
        raise FactoryError(
            f"{strategy}({shown}) ran while a factory was being defined, so it would run once, at import."
            f" Use association({shown}), which builds or creates to match the parent,"
            + (
                f" association.create({shown}) to create it even when the parent is built,"
                if strategy == "create"
                else ""
            )
            + f" or make it lazy: lambda: {strategy}({shown})"
        )
    if not isinstance(target, str):
        return _run_factory_boy(strategy, target, traits, overrides)
    # Outside the frame below: an unknown factory, trait or key is the caller's mistake.
    definition = _lookup(target)
    _refuse_objects_as_ids(definition)
    for name, value in overrides.items():
        _refuse_factory_boy_declaration(name, value, target, called=False)
    plan = definition.resolve(traits, overrides, declarations, strategy)
    passed = {**(declarations or {}), **overrides}
    deep_keys = _deep_keys(plan.deep)
    to_model = {k: v for k, v in passed.items() if k not in deep_keys}
    is_dict = isinstance(plan.model, type) and issubclass(plan.model, dict)
    _reject_trait_keywords(strategy, definition, overrides, is_dict)
    if is_dict:
        _reject_undeclared(strategy, definition, to_model, written or {})
    elif strategy == "attributes_for" or definition.takes_any_keyword:
        _reject_near_misses(strategy, definition, to_model)
    building = _building.get()
    if building:
        log = building[-1].log
    else:
        log = [] if _logger.isEnabledFor(logging.DEBUG) else None
    if log is not None:
        start, slot = perf_counter(), len(log)
        log.append("")  # the parent's line goes above its associations'
    else:
        start = slot = 0
    evaluator = _Evaluator(strategy, plan, via, log)
    token = _building.set((*building, evaluator))
    try:
        obj = _construct(strategy, plan, evaluator)
    except BaseException as e:
        if log is not None:
            del log[slot:]  # a failed build logs nothing, nor do the builds under it
        if isinstance(e, FactoryError):
            e.factory = e.factory or plan.factory  # the innermost frame wins
        raise
    finally:
        _building.reset(token)
    if log is not None:
        line = _describe(evaluator, traits, passed, perf_counter() - start)
        log[slot] = "  " * len(building) + line
        if not building:
            for entry in log:
                _logger.debug(entry)
    return obj


def _describe(evaluator, traits, passed, seconds):
    """One build as a debug line. Override names only: values can be large or secret."""
    parts = [evaluator.strategy, evaluator.plan.factory]
    if traits:
        parts.append(repr(list(traits)))
    if passed:
        parts.append(f"overrides=[{', '.join(passed)}]")
    if evaluator.numbers:
        numbers = ", ".join(f"{n}={i}" for n, i in evaluator.numbers.items())
        parts.append(f"sequences=[{numbers}]")
    parts.append(_elapsed(seconds))
    if evaluator.strategy == "create":
        parts.append("not saved" if evaluator.unsaved else f"saved by {_saved_by()}")
    return " ".join(parts)


def _elapsed(seconds):
    # One timed build is good to about a microsecond, so no finer than that.
    us = round(seconds * 1_000_000)
    return f"{us}µs" if us < 1000 else f"{round(us / 1000, 1)}ms"


def _run_factory_boy(strategy, cls, traits, overrides):
    """factory_boy makes the object its own way, so its SubFactories, get_or_create and
    post_generation follow the strategy, and persist_with doesn't apply."""
    if strategy == "attributes_for":
        raise FactoryError(
            f"attributes_for() takes a factory_bot factory, not factory_boy's {cls.__name__}."
            f" Use factory.build(dict, FACTORY_CLASS={cls.__name__}) until it moves to factory_bot."
        )
    trait_type = sys.modules["factory"].Trait
    known = [n for n, p in cls._meta.parameters.items() if isinstance(p, trait_type)]
    for name in traits:
        if name not in known:
            raise FactoryError(
                f"{cls.__name__} has no trait {name!r}.{_suggest(name, known)}"
                f" Traits: {', '.join(known) or '(none)'}"
            )
    given = {n: _for_factory_boy(strategy, v) for n, v in overrides.items()}
    # A trait is a Params flag: build(F, "admin") is F.build(admin=True).
    return getattr(cls, strategy)(**{**dict.fromkeys(traits, True), **given})


def _for_factory_boy(strategy, value):
    """An override as factory_bot reads one: a Faker method is called, an association made."""
    if _is_faker_method(value):
        return value()
    if isinstance(value, _Association):
        return _run(strategy, value.factory, value.traits, value.overrides)
    if isinstance(value, _Marker):
        raise FactoryError(
            f"{value!r} only works in a factory_bot factory: factory_boy would store the marker itself."
        )
    return value


def _reject_trait_keywords(strategy, definition, overrides, is_dict):
    # factory_boy's Trait took `admin=True`; here the model would get it, or a dict refuse it.
    traits = definition.visible_traits()
    keys = definition.keys()
    for name, value in overrides.items():
        if name not in traits or name in keys:
            continue
        if not is_dict and (
            definition.takes_any_keyword or name in _fields(definition.resolved_model())
        ):
            continue
        fix = (
            f'{strategy}({definition.name}, "{name}")'
            if value
            else f"{strategy}({definition.name})"
        )
        raise FactoryError(
            f"{name!r} is a trait, so pass it by name, not as a keyword: {fix}",
            factory=definition.name,
        )


def _reject_undeclared(strategy, definition, passed, written):
    # A dict model takes any key, so nothing downstream would catch a typo.
    model = definition.resolved_model()
    keys = definition.keys() | getattr(model, "__required_keys__", set())
    keys |= getattr(model, "__optional_keys__", set())  # a TypedDict's own
    for name in passed:
        if name in written and name not in keys:
            path = written[name].removesuffix(name)
            close = difflib.get_close_matches(name, list(keys), n=1)
            fix = (
                f" Did you mean {path}{close[0]}=?"
                if close
                else " A deep key sets an attribute the factory declares; to add another key,"
                f" pass the whole value: {path.removesuffix('__')}=..."
            )
            raise FactoryError(
                f"{written[name]}=: {definition.name!r} declares no {name!r}.{fix}",
                factory=definition.name,
            )
        if name not in keys:
            # Nothing can create an object nothing saves, so its callers build it.
            if strategy == "create" and isinstance(model, type):
                strategy = "build" if _nothing_saves(model, _savers()) else strategy
            raise FactoryError(
                f"{name!r} is not an attribute of this factory.{_suggest(name, keys)}"
                f' To add a key it doesn\'t declare: {{**{strategy}({definition.name}), "{name}": ...}}',
                factory=definition.name,
            )


def _reject_near_misses(strategy, definition, passed):
    # Where nothing downstream checks keywords, a name one typo from a declared one is a typo,
    # unless the model itself takes it.
    keys = definition.keys()
    for name in passed:
        if name in keys:
            continue
        near = [k for k in keys if _one_typo_apart(name, k)]
        if near and name not in _fields(definition.resolved_model()):
            fix = f" To pass it anyway, declare it in the factory: f.{name} = ..."
            if strategy == "attributes_for":
                fix += f', or add it to the result: {{**attributes_for({definition.name}), "{name}": ...}}'
            raise FactoryError(
                f"{name!r} is not an attribute of this factory.{_suggest(name, near, cutoff=0)}{fix}",
                factory=definition.name,
            )


def _one_typo_apart(a, b):
    """One letter added, dropped or changed, or two neighbours swapped, in names of 3+ letters
    (x and y are two names): author_id isn't one typo from author."""
    if abs(len(a) - len(b)) > 1 or min(len(a), len(b)) < 3:
        return False
    if len(a) > len(b):
        a, b = b, a
    i = next((i for i, (x, y) in enumerate(zip(a, b, strict=False)) if x != y), len(a))
    if len(a) < len(b):
        return a[i:] == b[i + 1 :]
    swapped = a[:i] + a[i + 1 : i + 2] + a[i : i + 1] + a[i + 2 :]
    return a[i + 1 :] == b[i + 1 :] or swapped == b


def _takes_any_keyword(model):
    """Whether model's signature is **kwargs alone, so it can't reject a misspelt keyword."""
    if hasattr(
        model, "__mapper__"
    ):  # SQLAlchemy's constructor rejects unknown keywords
        return False
    try:
        params = list(_signature(model).parameters.values())
    except (TypeError, ValueError):
        return False
    return [p.kind for p in params] == [inspect.Parameter.VAR_KEYWORD]


def _construct(strategy, plan, evaluator):
    attributes = evaluator.attributes()
    if strategy == "attributes_for":
        return attributes
    try:
        obj = plan.model(**attributes)
    except Exception as e:
        evaluator.note(e)
        if isinstance(e, TypeError):
            _note_unknown_keywords(e, evaluator, attributes)
        raise
    _run_callbacks(evaluator, plan.callbacks["after_build"], obj)
    if strategy == "create":
        try:
            _persist(evaluator, obj)
        except Exception as e:
            evaluator.note(e, _saving_with(e), verb="saving")
            if hint := _unique_hint(e, plan, obj):
                e.add_note(hint)
                setattr(e, _HINT, hint)
            raise
        _run_callbacks(evaluator, plan.callbacks["after_create"], obj)
    return obj


def _run_callbacks(evaluator, callbacks, obj):
    for callback in callbacks:
        name = getattr(callback, "__name__", repr(callback))
        try:
            evaluator.call(name, callback, obj, kind="callback")
        except Exception as e:
            _locate(e, callback)
            evaluator.note(e, f", callback {name!r}{_where(callback)}")
            raise


def _note_unknown_keywords(e, evaluator, attributes):
    # Models word it differently (dataclass, Django, SQLAlchemy), but all quote the name.
    plan = evaluator.plan
    if m2m := re.search(r"many-to-many set is prohibited\. Use (\w+)\.set\(\)", str(e)):
        e.add_note(
            f"{m2m[1]!r} is a many-to-many field: declare it transient(()) and set it in"
            " @after_create (guide: Django many-to-many)."
        )
        return
    rejected = [n for n in re.findall(r"'(\w+)'", str(e)) if n in attributes]
    fields = _fields(plan.model)
    for name in dict.fromkeys(rejected):
        if name in fields:  # a suggestion in the model's own message
            continue
        if name in plan.declared:
            site = _declared_at(plan.factory, name)
            model = getattr(plan.model, "__name__", "the model")
            e.add_note(
                f"{name!r} is declared by f.{name} = ...{f' ({site})' if site else ''},"
                f" and {model} doesn't take it.{_suggest(name, fields)}"
            )
        elif "__" in name.strip("_"):  # a deep key whose head isn't declared
            heads = [
                n
                for n, v in plan.definitions.items()
                if n in plan.declared and _takes_deep_keys(_unwrap(v))
            ]
            e.add_note(
                f"{name}= isn't a deep key: {plan.factory!r} declares no {name.partition('__')[0]!r}."
                f" Deep keys start at an association it declares: {', '.join(heads) or '(none)'}"
            )
        elif name == "count" and isinstance(count := attributes[name], int):
            function = "create_list" if evaluator.strategy == "create" else "build_list"
            e.add_note(f"To make {count}, use {function}({plan.factory}, {count}).")
        elif "Did you mean" in str(e):  # Python 3.13+ suggests a field itself
            continue
        elif hint := _suggest(name, [*plan.declared, *fields]):
            e.add_note(
                f"{name!r} is not an attribute of factory {plan.factory!r}.{hint}"
            )


def _declared_at(factory, name):
    """Where a body assigned f.name, the most specific layer first."""
    definition = _registry[factory]
    layers = [*definition.lineage(), *definition.visible_traits().values()]
    return next((d.sites[name] for d in reversed(layers) if name in d.sites), None)


def _fields(model):
    """The keywords a model takes, as far as its signature, Django or SQLAlchemy say."""
    if meta := getattr(model, "_meta", None):  # Django
        return [field.name for field in meta.get_fields()]
    if mapper := getattr(model, "__mapper__", None):  # SQLAlchemy
        return list(mapper.attrs.keys())
    try:
        params = _signature(model).parameters.values()
    except (TypeError, ValueError):
        return []
    named = (inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.KEYWORD_ONLY)
    return [p.name for p in params if p.kind in named]


class _Session(Protocol):
    """A SQLAlchemy Session or scoped_session, duck-typed so factory_bot never imports SQLAlchemy."""

    def add(self, instance: Any, /) -> object: ...
    def flush(self) -> object: ...


S = TypeVar("S", bound=_Session)
Fn = TypeVar("Fn", bound=Callable[..., Any])


# A session before a function: scoped_session is callable too.
@overload
def persist_with(hook: None, /) -> None: ...
@overload
def persist_with(hook: S, /) -> S: ...
@overload
def persist_with(hook: Fn, /) -> Fn: ...
def persist_with(hook, /):
    """Save every created object with hook(obj), or session.add(obj) + flush(), instead of obj.save().

    The session is never committed, so the test's transaction still decides. persist_with(None)
    restores obj.save().
    """
    if _defining_factory() is not None:
        raise FactoryError(
            "persist_with() sets the save hook, so call it outside any factory body, e.g. in a fixture."
        )
    maker = getattr(hook, "class_", None)
    shown = "session" if _is_session(hook) else getattr(hook, "__name__", None)
    shown = shown or f"<{type(hook).__name__} object>"
    site = f"persist_with({shown}) ({_caller_site()})"
    if _is_session(hook):
        if _is_async(hook.flush):
            raise FactoryError(
                f"persist_with() can't await an AsyncSession's flush(): {_ASYNC_FIX}"
            )
        saver = functools.partial(_add_and_flush, hook)
        _set_persist_hook(saver, site)
    elif _is_session(maker):  # callable, so it would pass as a hook
        fix = (
            _ASYNC_FIX
            if _is_async(getattr(maker, "flush", None))
            else "pass the test's session, e.g. persist_with(session)."
        )
        raise FactoryError(f"persist_with() takes a session, not a sessionmaker: {fix}")
    elif isinstance(hook, type):
        raise FactoryError(
            f"persist_with() takes a function that saves obj, not the class {hook.__name__}:"
            f" calling it would make a {hook.__name__} and save nothing. Write persist_with(lambda obj: ...)"
        )
    elif _is_async(hook):
        raise FactoryError(
            f"persist_with() can't await {getattr(hook, '__name__', repr(hook))}, an async def. Save with a plain def, or for an AsyncSession, {_ASYNC_FIX}"
        )
    elif hook is None or callable(hook):
        _set_persist_hook(hook, site)
    else:
        raise FactoryError(
            "persist_with() takes a function, a SQLAlchemy session, or None to restore obj.save();"
            f" got {hook!r}."
        )
    return hook


# Its sync session alone fails outside run_sync: the async driver needs SQLAlchemy's greenlet.
_ASYNC_FIX = (
    "pass the sync session behind the test's AsyncSession, persist_with(session.sync_session),"
    " and call create() inside await session.run_sync(...)."
)


# Each persist_with call belongs to its owner, the test or fixture the pytest plugin says is
# running, else the permanent base owner. The most recent call of a live owner decides, and
# save() inside it falls through to the owners before it. An owner's later call replaces its
# earlier one, so a setUp loop with no plugin holds one hook, not every one it ever set.
_BASE = object()
_owners: list[object] = []  # innermost last
_Saver = Callable[[Any], object] | None
_hooks: dict[object, _Saver] = {}  # by owner, most recent last


_sites: dict[
    object, str | None
] = {}  # by owner: the persist_with call that set its hook


def _set_persist_hook(fn, site=None):
    owner = _owners[-1] if _owners else _BASE
    _hooks.pop(owner, None)
    _hooks[owner] = fn
    _sites[owner] = site


def _savers():
    return tuple(_hooks.values())


def _saving_with(e):
    """For a save's note: the persist_with call whose hook raised e, if any."""
    raised = getattr(e, "_factory_bot_saver", None)
    site = next((_sites[o] for o, h in _hooks.items() if h is raised and h), None)
    return f" with {site}" if site else ""


def _saved_by():
    """For a create's debug line: the persist_with call that saved it, else obj.save()."""
    owner = next(reversed(_hooks), None)
    return _sites[owner] if owner is not None and _hooks[owner] else "obj.save()"


def _enter_owner(owner):
    _owners.append(owner)


def _leave_owner(owner):
    if owner in _owners:
        _owners.remove(owner)


def _end_owner(owner):
    _leave_owner(owner)
    _hooks.pop(owner, None)
    _sites.pop(owner, None)


def _is_session(obj):
    # A callable instance, like a Mock(), is a session only if its class defines add and flush,
    # as scoped_session's does: else it's a saving function that happens to have them.
    where = type(obj) if callable(obj) and not isinstance(obj, type) else obj
    return hasattr(where, "add") and hasattr(where, "flush")


@contextlib.contextmanager
def _savepoint():
    """A savepoint in each open test transaction, so one database error doesn't abort the rest."""
    with contextlib.ExitStack() as stack:
        for begin in _test_transactions():
            stack.enter_context(begin())
        yield


def _test_transactions():
    """A savepoint opener for each open Django or SQLAlchemy test transaction.

    Found through sys.modules: factory_bot never imports an ORM.
    """
    openers = []
    db = sys.modules.get("django.db")
    if db is not None and sys.modules["django.conf"].settings.configured:
        for connection in db.connections.all():
            if connection.in_atomic_block:
                openers.append(
                    functools.partial(db.transaction.atomic, using=connection.alias)
                )
    for saver in _savers():
        if (session := _session_of(saver)) is None:
            continue
        if callable(session):  # a scoped_session: ask the Session behind it
            session: Any = session()
        if _in_test_transaction(session):
            openers.append(session.begin_nested)
    return openers


def _in_test_transaction(session):
    # Not a session that would begin a transaction of its own: on SQLite the savepoint would
    # be the outermost, and releasing it would commit. One that begins as a savepoint of its
    # bind's open transaction, as the documented fixture's does, keeps ours inside its own.
    bind = session.bind
    return session.in_transaction() or (
        getattr(session, "join_transaction_mode", None) == "create_savepoint"
        and isinstance(bind, sys.modules["sqlalchemy.engine"].Connection)
        and bind.in_transaction()
    )


def _session_of(saver) -> Any:
    """The SQLAlchemy Session or scoped_session a persist_with(session) saves to, else None.

    Any other session-shaped object, such as a test double, is a saver that decides for itself.
    """
    orm = sys.modules.get("sqlalchemy.orm")  # never import SQLAlchemy
    if not (isinstance(saver, functools.partial) and saver.func is _add_and_flush):
        return None
    session = saver.args[0]
    # type(), not isinstance(): a Mock(spec=Session) passes isinstance.
    real = orm is not None and issubclass(
        type(session), (orm.Session, orm.scoped_session)
    )
    return session if real else None


def _add_and_flush(session, obj):
    session.add(obj)
    session.flush()


# The savers below the persist_with function running now, or None outside one: all of them.
_below: ContextVar[tuple[_Saver, ...] | None] = ContextVar(
    "factory_bot_below", default=None
)


def save(obj: object, /) -> None:
    """Save obj the way create() would. Inside a persist_with function, save it with the
    persist_with of the next test or fixture out, else obj.save()."""
    below = _below.get()
    if below is not None and _at_bottom(below) and not hasattr(obj, "save"):
        raise FactoryError(
            f"can't save this {type(obj).__name__}: it has no save(). Inside a persist_with function,"
            " save() hands obj to the persist_with of the next test or fixture out, and there is none."
            " A later persist_with in the same test or fixture replaces the earlier one,"
            " so save it in this function directly, e.g. session.add(obj)."
        )
    _save(obj, _savers() if below is None else below)


def _save(obj, savers):
    if _at_bottom(savers):
        if not hasattr(obj, "save"):
            raise FactoryError(_no_save("save", obj) + ".")
        if _is_new_django_row(obj):
            # As objects.create() does: a taken pk raises.
            try:
                obj.save(force_insert=True)
            except TypeError as e:
                # Raised by the call itself, before save() ran: it takes no force_insert.
                if getattr(e.__traceback__, "tb_next", None) is None:
                    e.add_note(
                        "create saves a new Django row with save(force_insert=True), as objects.create() does:"
                        f" make {type(obj).__name__}.save() accept **kwargs and pass them to super().save(**kwargs)"
                    )
                raise
        else:
            obj.save()
        return
    token = _below.set(savers[:-1])
    try:
        savers[-1](obj)
    except Exception as e:
        if not hasattr(
            e, "_factory_bot_saver"
        ):  # the innermost hook is the one that raised
            e._factory_bot_saver = savers[-1]  # pyright: ignore[reportAttributeAccessIssue]
        raise
    finally:
        _below.reset(token)


def _is_new_django_row(obj):
    models = sys.modules.get("django.db.models")  # never import Django
    return models is not None and isinstance(obj, models.Model) and obj._state.adding


def _at_bottom(savers):
    return not savers or savers[-1] is None  # persist_with(None) ends the chain too


def _persist(evaluator, obj):
    savers = _savers()
    unsaveable = _nothing_saves(obj, savers)
    if unsaveable and _lenient_create.get():
        evaluator.unsaved = True
        return
    # A SQLAlchemy model with no persist_with is a missing fixture, not a value object.
    if unsaveable or (_at_bottom(savers) and not hasattr(obj, "save")):
        error = evaluator.error(_cant_create(evaluator, obj, savers))
        setattr(error, _UNSAVEABLE, True)
        raise error
    _save(obj, savers)


def _cant_create(evaluator, obj, savers):
    called = _called(evaluator)
    if lenient := _lenient_create.get():
        build = lenient
    elif called.strategy == "create":
        build = f"build({called.plan.factory})"
    else:  # an association.create under a build: building the caller creates it too
        build = None
    if not _at_bottom(savers):
        fix = (
            f" To make one without saving, call {build}."
            if build
            else " To build it with its parent, declare it with association(), not association.create()."
        )
        return f"can't create this {type(obj).__name__}: {_saved_by()} saves only SQLAlchemy models.{fix}"
    return (
        _no_save("create", obj, build=build)
        + " (in a test with a database, the fixture that calls it didn't run,"
        " or ran after this fixture: make it autouse)."
    )


_UNSAVEABLE = "_factory_bot_unsaveable"  # on the error create() raises for it
_HINT = "_factory_bot_unique_hint"  # on a save's error: the note lint's report repeats


def _unique_hint(e, plan, obj):
    """For a save the database refused on a one-column unique constraint, when the factory
    gives that column the same value every build: the note that says to make it a sequence."""
    violation = _unique_violation(e)
    if violation is None:
        return None
    table, column, value = violation
    for name, owner, length in _unique_columns(obj, table, column):
        declared = plan.definitions.get(name)
        if (
            name in plan.declared
            and name not in plan.passed
            and type(declared) in (str, int)
            and getattr(obj, name, None) == declared
            and (value == str(declared) if value is not None else _bound(e, declared))
            # The sequence adds a digit: past a column's declared length it fails on its own.
            and (length is None or len(str(declared)) < length)
        ):
            site = f" ({plan.sites[name]})" if name in plan.sites else ""
            scope = getattr(plan.bodies.get(name), "__globals__", {})
            imported = scope.get("sequence") is sequence
            return (
                f"Factory {plan.factory!r}: attribute {name!r}{site} is the same for every"
                f" {plan.factory}, and another row already has it, so the unique constraint on"
                f" {owner}.{column} refuses it. Make it unique per object"
                f"{'' if imported else ', with `from factory_bot import sequence`'}:"
                f" f.{name} = {_sequence_like(declared)}"
            )
    return None


# The driver's words for a unique violation on each database, as the ORMs pass them on.
_SQLITE_UNIQUE = re.compile(r"UNIQUE constraint failed: ([\w.]+(?:, [\w.]+)*)")
_POSTGRES_UNIQUE = re.compile(
    r"duplicate key value violates unique constraint [\s\S]*?Key \((.+)\)=\((.*)\) already exists"
)
_MYSQL_UNIQUE = re.compile(r"Duplicate entry '(.*)' for key '([^']+)'")


def _unique_violation(e):
    """(table or None, column, duplicated value or None) for a unique violation, else None.

    A composite constraint's columns come back joined, so they match no column. Django raises
    the driver's error from its own; SQLAlchemy keeps it as .orig.
    """
    chain = [x for x in (getattr(e, "orig", None), e.__cause__, e) if x is not None]
    for error in chain:
        text = str(error)
        if m := _SQLITE_UNIQUE.search(text):
            table, dot, column = m[1].partition(".")
            return (table, column, None) if dot else None
        if m := _POSTGRES_UNIQUE.search(text):
            # psycopg names the table apart from the message.
            tables = [
                getattr(getattr(x, "diag", None), "table_name", None) for x in chain
            ]
            table = next((t for t in tables if isinstance(t, str)), None)
            return table, m[1].strip('"'), m[2]
        if m := _MYSQL_UNIQUE.search(text):
            # The key is an index; MySQL names a one-column UNIQUE's index after its column.
            table, _, key = m[2].rpartition(".")
            return table or None, key, m[1]
    return None


def _bound(e, value):
    """Whether the refused statement could have inserted value, when the database didn't say
    which value it was: SQLAlchemy keeps the statement's parameters, which may be another
    pending row's; Django inserts only the object it saves."""
    params = getattr(e, "params", None)
    return params is None or value in _flattened(params)


def _flattened(params):
    if isinstance(params, dict):
        params = list(params.values())
    if isinstance(params, (list, tuple)):
        return [v for p in params for v in _flattened(p)]
    return [params]


def _unique_columns(obj, table, column):
    """(attribute, table, max length or None) for each plain column of obj's model named
    column, in table when given: not a primary or foreign key, whose fix a sequence isn't."""
    models = sys.modules.get("django.db.models")  # never import Django
    if models is not None and isinstance(obj, models.Model):
        return [
            (field.attname, field.model._meta.db_table, field.max_length)
            for field in obj._meta.concrete_fields
            if field.column == column
            and table in (None, field.model._meta.db_table)
            and not field.primary_key
            and not field.is_relation
        ]
    mapper = getattr(type(obj), "__mapper__", None)
    if mapper is None:
        return []
    return [
        (prop.key, col.table.name, getattr(col.type, "length", None))
        for prop in mapper.column_attrs
        for col in prop.columns
        if col.name == column
        and table in (None, col.table.name)
        and not col.primary_key
        and not col.foreign_keys
    ]


def _sequence_like(value):
    """A sequence keeping value's text, as code to paste: the counter goes before an email's @."""
    if type(value) is int:
        return f"sequence(lambda n: {value} + n)"
    text = value.replace("{", "{{").replace("}", "}}")
    head, at, tail = text.partition("@") if text.count("@") == 1 else (text, "", "")
    text = f"{head}{{n}}{at}{tail}"
    code = repr(text)
    if code.startswith("'") and '"' not in text:
        code = f'"{code[1:-1]}"'
    return f"sequence(lambda n: f{code})"


def _nothing_saves(obj, savers):
    """No save(), not a SQLAlchemy model, and no persist_with but a SQLAlchemy session: nothing saves obj."""
    if hasattr(obj, "save") or hasattr(obj, "__mapper__"):
        return False
    return _at_bottom(savers) or _session_of(savers[-1]) is not None


def _called(evaluator):
    """The build the caller started: the one this one is an association of, at any depth."""
    stack = _building.get()
    i = stack.index(evaluator) if evaluator in stack else 0
    while i > 0 and stack[i].via:
        i -= 1
    return stack[i] if stack else evaluator


def _no_save(verb, obj, build=None):
    fix = "a save() method, or call persist_with() with a function or a SQLAlchemy session"
    lead = (
        f"To make one without saving, call {build}. To save it, give it"
        if build
        else "Give it"
    )
    return f"can't {verb} this {type(obj).__name__}: it has no save(). {lead} {fix}"


# By subclass, not duck type: a MutableMapping like os.environ must not be cloned.
_CONTAINERS = (dict, list, tuple, set, frozenset, collections.deque)


def _fresh(value, memo=None):
    """Copy through containers so builds never share them, keeping each one's type.

    Other objects are used as-is: sessions, models and clients must not be cloned.
    """
    if not isinstance(value, (*_CONTAINERS, bytearray)):
        return value
    memo = (
        {} if memo is None else memo
    )  # id -> copy: keeps shared and cyclic references
    if id(value) in memo:
        return memo[id(value)]
    if isinstance(value, tuple):
        items = [_fresh(v, memo) for v in value]
        if id(value) in memo:  # a cycle through a mutable item copied it already
            return memo[id(value)]
        if all(new is old for new, old in zip(items, value, strict=True)):
            copied = value
        elif make := getattr(value, "_make", None):  # a namedtuple takes fields
            copied = make(items)
        else:
            copied = type(value)(items)
        memo[id(value)] = copied
        return copied
    # copy.copy keeps a subclass's type and state: default_factory, order, maxlen.
    if isinstance(value, dict):
        copied = memo[id(value)] = copy.copy(value)
        for k, v in value.items():
            copied[k] = _fresh(v, memo)
        return copied
    if isinstance(value, (list, collections.deque)):
        copied = memo[id(value)] = copy.copy(value)
        copied.clear()
        copied.extend(_fresh(v, memo) for v in value)
        return copied
    # A set holds only hashables, a bytearray only ints: nothing inside to copy.
    memo[id(value)] = copy.copy(value)
    return memo[id(value)]


def _marker_in(value, seen=None):
    """The first marker in value or the containers in it, without copying anything."""
    if isinstance(value, _Marker):
        return value
    if not isinstance(value, _CONTAINERS):
        return None
    seen = set() if seen is None else seen
    if id(value) in seen:
        return None
    seen.add(id(value))
    items = (
        itertools.chain.from_iterable(value.items())
        if isinstance(value, dict)
        else value
    )
    return next((m for item in items if (m := _marker_in(item, seen))), None)


def _never_evaluated(name, marker, value):
    if marker is value:
        kind = type(marker).__name__.lstrip("_").lower()
        return (
            f"{marker!r} was returned by a function, which never evaluates it:"
            f" assign it as the attribute's whole value instead, f.{name} = {kind}(...)."
        )
    if isinstance(marker, _Association):
        fix = (
            "build the container in a function, where association() builds right away:"
            f" lambda: [{marker.call}({_shown(marker.factory)})]"
        )
    else:
        fix = (
            "declare it as an attribute of its own, transient() if the model shouldn't get it,"
            " and take that attribute as a parameter"
        )
    return f"{marker!r} is inside a container, which never evaluates it: {fix}."


def _refuse_object_as_id(name, value, *, importing=False):
    """f.author_id = association(user) stores the User, not its id. Only a factory known now to
    make instances with an id is refused: one whose model is a function, or an id type such as
    UUID, might make the id. importing: a lookup may import the target and its parents.

    Returns whether it could tell: False while the target's model is unknown."""
    head = name.removesuffix("_id")
    if head in ("", name) or not isinstance(value, _Association):
        return True
    if not isinstance(value.factory, str):  # a factory_boy class
        return True
    known = _registered(value.factory) if importing else value.factory in _registry
    model = (
        _model_if_resolved(_registry[value.factory], importing=importing)
        if known
        else None
    )
    if model is None:
        return False
    if not isinstance(model, type) or (key := _id_key(model)) is None:
        return True
    args = ", ".join(
        [
            value.factory,
            *map(repr, value.traits),
            *(f"{k}={_pasteable(v)}" for k, v in value.overrides.items()),
        ]
    )
    call = f"{value.call}({args})"
    raise FactoryError(
        f"f.{name} = {call} stores the {model.__name__} itself, not its id."
        f" For the id: f.{head} = transient({call}) and f.{name} = lambda {head}: {head}.{key}."
        f" For the {model.__name__}: f.{head} = {call}."
    )


def _id_key(model):
    """The attribute holding an instance's id: id, else pk; None for a model with neither."""
    for key in ("id", "pk"):
        if hasattr(model, key):
            return key
    with contextlib.suppress(TypeError, ValueError):  # a dataclass's id with no default
        if "id" in _signature(model).parameters:
            return "id"
    return None


def _refuse_objects_as_ids(definition):
    """The _id check again at a factory's first build, for a target defined after it (or the
    factory itself), so the outcome doesn't depend on import order."""
    if definition.ids_checked is True or definition.ids_checked == _registrations.count:
        return
    told = True
    for layer in [*definition.lineage(), *definition.visible_traits().values()]:
        for name, value in layer.attributes.items():
            try:
                told &= _refuse_object_as_id(name, value, importing=True)
            except FactoryError as e:
                raise FactoryError(
                    f"{e} ({layer.sites[name]})", factory=definition.name
                ) from None
    # Untold: again only once more factories are registered, as a lookup that missed misses again.
    definition.ids_checked = True if told else _registrations.count


def _pasteable(value):
    """value as code to paste: its repr when that's a short literal, else a placeholder."""
    text = repr(value)
    if type(value) in (str, int, float, bool, type(None)) and len(text) <= 40:
        return text
    return "<value>"


def _is_lazy(value):
    """Functions are called per build; every other object, callable or not, is stored."""
    # partial is named: it counts as a routine only from 3.14, where it gained __get__.
    # callable: isroutine also counts descriptors, like a cached_property, that can't be called.
    return callable(value) and (
        inspect.isroutine(value) or isinstance(value, functools.partial)
    )


def _takes_deep_keys(value):
    """An association, or a lambda that may return one: a Faker method never does."""
    return isinstance(value, _Association) or (
        _is_lazy(value) and not _is_faker_method(value)
    )


def _is_faker_method(value):
    """A provider method however reached: fake.name, fake["ja_JP"].name, fake.unique.name, another Faker's."""
    # Every level: fake.unique wraps the bound method, and Faker wraps some (fake.email) in turn.
    return callable(value) and any(
        isinstance(getattr(fn, "__self__", None), BaseProvider)
        for fn in _wrapped_chain(value)
    )


def _wrapped_chain(fn):
    """fn and every function it wraps: a functools.wraps decorator's, or a staticmethod's."""
    seen = set()
    while (
        fn is not None and id(fn) not in seen
    ):  # a cycle ends it, as in inspect.unwrap
        seen.add(id(fn))
        yield fn
        fn = getattr(fn, "__wrapped__", None)


def _code_is(fn, *checks):
    """Whether any of inspect's code checks holds; a Mock(spec=func) fakes the __code__ they read."""
    try:
        return any(check(fn) for check in checks)
    except Exception:  # noqa: BLE001
        return False


def _is_async(fn):
    return _code_is(fn, inspect.iscoroutinefunction, inspect.isasyncgenfunction)


def _deep_keys(deep):
    """The deep keys as passed, `name__key`, so no check reads them as the model's."""
    return {f"{h}__{k}" for h, (g, d) in deep.items() for k in {**g, **d}}


def _unwrap(value):
    return value.value if isinstance(value, _Transient) else value


def _source(value):
    """The function behind a definition, to point at its line."""
    if isinstance(value, (_Given, _Transient)):
        return _source(value.value)
    return value.fn if isinstance(value, _Sequence) else value


# Reading a signature costs more than the rest of a build, and a callable's never changes.
_dependency_cache: weakref.WeakKeyDictionary[Any, dict[int, Any]] = (
    weakref.WeakKeyDictionary()
)


def _dependencies(fn, skip):
    """Names of fn's parameters: (required positional-only, the other required, those with a default).

    The defaulted ones are read only for a def or lambda.
    """
    try:
        by_skip = _dependency_cache.setdefault(fn, {})
    except TypeError:  # unhashable, or no weak reference (most builtins)
        return _read_dependencies(fn, skip)
    if skip not in by_skip:
        by_skip[skip] = _read_dependencies(fn, skip)
    return by_skip[skip]


def _signature(fn):
    """fn's parameters, its annotations unevaluated: from 3.14 they may name a TYPE_CHECKING import."""
    if sys.version_info >= (3, 14):
        return inspect.signature(fn, annotation_format=annotationlib.Format.FORWARDREF)
    return inspect.signature(fn)


def _read_dependencies(fn, skip):
    # Only required params: fake.paragraph(nb_sentences=3) must not be injected.
    try:
        params = list(_signature(fn).parameters.values())[skip:]
    except (TypeError, ValueError):  # some builtins (dict, str) have no signature
        return (), (), ()
    required = [p for p in params if p.default is p.empty]
    keyword = (inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.KEYWORD_ONLY)
    return (
        tuple(p.name for p in required if p.kind is inspect.Parameter.POSITIONAL_ONLY),
        tuple(p.name for p in required if p.kind in keyword),
        tuple(p.name for p in params if p.default is not p.empty)
        if inspect.isfunction(fn)
        else (),
    )


def _is_factory_boy(obj: object) -> TypeGuard[type]:
    """A factory_boy factory class. Until factory_boy is imported, nothing can be one."""
    base = getattr(sys.modules.get("factory.base"), "BaseFactory", None)
    return base is not None and isinstance(obj, type) and issubclass(obj, base)


def _is_factory_boy_declaration(obj: object) -> bool:
    """A factory_boy declaration (Faker, SubFactory, post_generation...) or Trait."""
    module = sys.modules.get("factory.declarations")
    bases = tuple(
        base
        for base in (getattr(module, n, None) for n in ("BaseDeclaration", "Parameter"))
        if base is not None
    )
    return bool(bases) and isinstance(obj, bases)


def _refuse_factory_boy_declaration(
    name, value, factory, *, in_body=False, called=True
):
    """Raise if value is a factory_boy declaration, naming the factory_bot way to write it.

    in_body: given as `f.name = value`, else as `name=value`. called: a function given there
    is called per build, as in a body, rather than used as given, as in an override.
    """
    if not _is_factory_boy_declaration(value):
        return
    kind = type(value).__name__
    args = repr(value.provider) if kind == "Faker" else "..."
    if type(value).__module__ == "factory.fuzzy":
        kind = f"fuzzy.{kind}"
    given = f"f.{name} = " if in_body else f"{name}="
    stored = "store as the value" if in_body else "pass to the model as is"
    fix, body_only = _factory_boy_fix(name, value, factory, in_body)
    if body_only and not called:
        fix, _ = _factory_boy_fix(name, value, factory, in_body=True)
        advice = (
            f"Declare it in the factory instead, {fix}: an override is used as given."
        )
    else:
        advice = f"{'Write' if in_body else 'Pass'} {fix}"
    raise FactoryError(
        f"{given}factory.{kind}({args}) is a factory_boy declaration,"
        f" which factory_bot would {stored}. {advice}",
        factory=factory,
    )


def _factory_boy_fix(name, value, factory, in_body):
    """The factory_bot form of a factory_boy declaration, and whether it needs a body to call it."""
    lhs = f"f.{name} = " if in_body else f"{name}="
    kinds = [c.__name__ for c in type(value).__mro__]  # most specific first
    if "Faker" in kinds:
        kwargs = dict(getattr(value, "_defaults", {}))
        locale = kwargs.pop("locale", None)
        method = f"fake{f'[{locale!r}]' if locale else ''}.{value.provider}"
        if kwargs:
            args = ", ".join(f"{k}={v!r}" for k, v in kwargs.items())
            return f"{lhs}lambda: {method}({args})", True
        return f"{lhs}{method}", False
    if "Iterator" in kinds:
        return f"{lhs}sequence(lambda n: items[(n - 1) % len(items)])", False
    if "Sequence" in kinds:
        return f"{lhs}sequence(lambda n: ...)", False
    if "LazyAttribute" in kinds:
        return (
            f"{lhs}lambda title: ..., taking each attribute it reads by name (o.title becomes title)",
            True,
        )
    if "LazyFunction" in kinds:
        return f"{lhs}{_lazy_function_fix(value.function)}", True
    if kinds[0] in ("Dict", "List"):
        items = value._defaults
        if any(_is_factory_boy_declaration(v) for v in items.values()):
            return f"a plain {kinds[0].lower()}", False
        literal = items if kinds[0] == "Dict" else list(items.values())
        return f"{lhs}{literal!r}", False
    if "SelfAttribute" in kinds:
        path = value.attribute_name
        head = path.partition(".")[0]
        if value.depth > 1:  # "..title" reads the parent's title
            return (
                f"lambda {head}: association({factory}, {name}={path}) in the parent factory",
                True,
            )
        return f"{lhs}lambda {head}: {path}", True
    if "Maybe" in kinds:
        decider = getattr(value.decider, "attribute_name", "flag")
        yes, no = (
            "..." if _is_factory_boy_declaration(v) else repr(v)
            for v in (value.yes, value.no)
        )
        head = decider.partition(".")[0]
        return f"{lhs}lambda {head}: {yes} if {decider} else {no}", True
    if "FuzzyChoice" in kinds:
        choices = value.choices_generator
        shown = repr(choices) if isinstance(choices, list | tuple) else "choices"
        return f"{lhs}lambda: fake.random_element({shown})", True
    if "SubFactory" in kinds:
        wrapped = value.factory_wrapper
        target = wrapped.factory.__name__ if wrapped.factory else wrapped.name
        return (
            f"{lhs}association({target}), or association() of its factory_bot factory",
            False,
        )
    if "PostGenerationDeclaration" in kinds:
        return f"@after_create def {name}({factory}): ...", True
    if "Trait" in kinds:
        return f"@trait def {name}(): ...", True
    return "the factory_bot form from docs/migrating-from-factory-boy.md", False


# A class would be stored, not called: LazyFunction(list) becomes the literal it makes.
_EMPTY = {list: "[]", dict: "{}", set: "set()", tuple: "()"}


def _lazy_function_fix(fn):
    if isinstance(fn, type):
        return _EMPTY.get(fn) or f"lambda: {fn.__name__}()"
    name = getattr(fn, "__name__", "<lambda>")
    if name == "<lambda>":
        return "lambda: ..."
    # A def local to a function is in scope by name; a module's is reached by its qualname.
    return name if "<locals>" in fn.__qualname__ else fn.__qualname__


def _target(factory):
    """What a build runs: a factory_bot factory's name, or a factory_boy class."""
    return factory if _is_factory_boy(factory) else _name_of(factory)


def _shown(target):
    """A target as a call would name it: 'user', or UserFactory."""
    return repr(target) if isinstance(target, str) else target.__name__


def _model_if_resolved(definition, *, importing=False):
    """Its model, or None while a parent isn't registered: that error is its own build's to
    raise. Imports a factory module only when importing, so a scan of the registry can't change
    it; an import that fails raises."""
    seen = []  # parents that loop
    while (
        definition.parent_name and definition.model is None and definition not in seen
    ):
        seen.append(definition)
        name = definition.parent_name
        if not (_registered(name) if importing else name in _registry):
            return None
        definition = _registry[name]
    return definition.model


def _name_of(factory, *, call="build"):
    if isinstance(factory, Factory):
        return factory.name
    if isinstance(factory, str):
        return factory
    if _is_factory_boy(factory):
        raise FactoryError(
            f"factory_boy's {factory.__name__} works with association(), build(), create(),"
            " build_list() and create_list(); here, pass a factory_bot factory."
        )
    if isinstance(factory, type):
        made_by = [
            d.name for d in _registry.values() if _model_if_resolved(d) is factory
        ]
        if not made_by:
            fix = "pass its factory"
        elif call == "lint":  # lint takes them all at once
            fix = f"lint({', '.join(made_by)})"
        else:
            fix = f"pass its factory, e.g. {call}({made_by[0]})"
        raise FactoryError(f"{factory.__name__} is a model, not a factory: {fix}.")
    raise FactoryError(
        f"Expected a factory or a factory's name, not {factory!r}."
        " If a fixture or variable shadows the factory, use its name or its module: factories.user"
    )


def _takes_leading_argument(fn):
    """Whether fn takes a first positional argument, ahead of the dependencies injected by name:
    a callback's instance, a sequence's counter."""
    if not callable(fn):
        return False
    try:
        params = _signature(fn).parameters.values()
    except ValueError:  # no inspectable signature; trust it
        return True
    first = next(iter(params), None)
    return first is not None and first.kind in (
        first.POSITIONAL_ONLY,
        first.POSITIONAL_OR_KEYWORD,
        first.VAR_POSITIONAL,
    )


def _registered(name, *, defining=False):
    """Whether a factory has this name. defining: the lookup a definition needs, of a factory
    defined or imported before it, which never imports more."""
    if name not in _registry and not defining:
        if _on_miss is not None:
            _on_miss()
        elif _root is None:  # no plugin
            from ._discover import import_defining  # it imports this module

            import_defining(name)
    return name in _registry


def _lookup(name, *, defining=False):
    if not _registered(name, defining=defining):
        raise FactoryError(f"No factory named {name!r}{_unknown_factory_hint(name)}")
    return _registry[name]


def _unknown_factory_hint(name, exclude=None):
    """Why no factory has this name, and what to do: completes 'No factory named ...'.

    exclude: a name never to suggest, like the factory asking.
    """
    if name in _cleared.names:
        return (
            f": clear_factories() ({_cleared.site}) removed it."
            " Define factories at module level, so every test sees them."
        )
    candidates = [n for n in _registry if n != exclude]
    if hint := _suggest(name, candidates):
        return f".{hint} {_import_hint}" if _import_hint else f".{hint}"
    fix = _import_hint or "import the module that defines it."
    if not _registry:
        return f", and none are registered: {fix}"
    return f": {fix} Factories: {', '.join(_registry)}"


def _suggest(name, options, cutoff=0.6):
    close = difflib.get_close_matches(name, list(options), n=1, cutoff=cutoff)
    return f" Did you mean {close[0]!r}?" if close else ""


def _caller_site(depth=1):
    """file:line of the code that called the function calling this, depth frames further out."""
    frame = sys._getframe(depth + 1)
    return f"{_path(frame.f_code.co_filename)}:{frame.f_lineno}"


@functools.lru_cache(maxsize=256)
def _realpath(path):
    """Cached: every attribute's site is a path, and a factory module has many."""
    return os.path.realpath(path)


def _path(filename):
    """A file as messages show it: relative to the project root when inside it."""
    root = os.path.join(_root or os.getcwd(), "")
    if not filename.startswith(root):
        # Either side may be reached through a symlink, as /tmp is /private/tmp on macOS.
        real, real_root = _realpath(filename), os.path.join(_realpath(root), "")
        if real.startswith(real_root):
            return real.removeprefix(real_root)
    return filename.removeprefix(root)


def _where(fn):
    location = _location(fn)
    return f" ({location})" if location else ""


def _location(fn):
    code = getattr(fn, "__code__", None)
    if not isinstance(code, types.CodeType):  # a Mock(spec=func) has a fake one
        return None
    return f"{_path(code.co_filename)}:{code.co_firstlineno}"


# Exceptions can't be weakly referenced, so the failing function's line rides on the exception.
_LOCATION = "_factory_bot_location"


def _locate(e, fn):
    """Remember where e happened, for lint: the innermost attribute or callback that failed."""
    if not hasattr(e, _LOCATION) and (location := _location(fn)):
        setattr(e, _LOCATION, location)
