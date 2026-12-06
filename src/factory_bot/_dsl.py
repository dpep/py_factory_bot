"""The definition DSL: `f`, `@factory` and `@trait` act on the body executing right now."""

import dis
import inspect
import os
import reprlib
import types
from collections.abc import Callable
from typing import TYPE_CHECKING, Any, TypeVar, overload

from ._core import (
    Factory,
    FactoryError,
    _caller_site,
    _defining_factory,
    _Definition,
    _is_factory_boy,
    _lookup,
    _name_of,
    _refuse_factory_boy_declaration,
    _register,
    _signature,
    _stack,
    _takes_leading_argument,
    _where,
)

Body = TypeVar("Body", bound=Callable[[], object])
T = TypeVar("T")
Fn = TypeVar("Fn", bound=Callable[..., Any])


@overload
def factory(*, parent: Factory[T]) -> Callable[[Callable[[], object]], Factory[T]]: ...
@overload
def factory(*, parent: str) -> Callable[[Callable[[], object]], Factory[Any]]: ...
@overload
def factory(
    model: type[dict[Any, Any]], /, *, parent: str | Factory[Any] | None = None
) -> Callable[[Callable[[], object]], Factory[dict[str, Any]]]: ...
@overload
def factory(
    model: Callable[..., T], /, *, parent: str | Factory[Any] | None = None
) -> Callable[[Callable[[], object]], Factory[T]]: ...
def factory(model: Any = None, /, *, parent: Any = None) -> Any:
    """@factory(User) registers a factory; @factory(parent=user) a child of user."""
    if _is_body(model):
        return _define(model, None, None)
    return lambda body: _define(body, model, parent)


def _define(body, model, parent):
    _check_body(body, "factory")
    name = body.__name__
    if outer := _defining_factory():
        model_arg = (
            [getattr(model, "__name__", repr(model))] if model is not None else []
        )
        parent_name = outer if parent is None else _name_of(parent)
        args = ", ".join([*model_arg, f"parent={parent_name}"])
        raise FactoryError(
            f"@factory def {name} is inside factory {outer!r}; define a child"
            f" after its parent, at the top level: @factory({args}) def {name}"
        )
    if parent is not None:
        parent_name = _name_of(parent)
        try:
            parent = _lookup(parent_name)
        except FactoryError as e:
            raise FactoryError(
                f"{e} @factory(parent={parent_name!r}) def {name}:"
                " a parent must be defined or imported before its child."
            ) from None
    elif model is None:
        # @factory(make_thing) with a zero-argument make_thing lands here too: same call.
        raise FactoryError(
            f"@factory needs a model or a parent: write @factory(User), @factory(dict)"
            f" or @factory(parent=user) above def {name}."
            f" If {name} is the model, it must take the attributes as keyword arguments."
        )
    if model is not None and not callable(model):
        raise FactoryError(f"model {model!r} is not callable", factory=name)
    definition = _Definition(name, model, body, parent=parent)
    _run_body(definition, body)  # a body that raises registers nothing
    try:
        _register(definition)
    except FactoryError as e:
        if "<locals>" not in body.__qualname__:
            raise
        raise FactoryError(
            f"{e} Define factories at module level: one inside a test or fixture"
            " is defined again each time it runs."
        ) from None
    return Factory(name)


def trait(body: Body) -> Body:
    """Declare a named set of attributes inside a factory, applied with build("user", "admin")."""
    _check_body(body, "trait")
    owner = _current(f"@trait def {body.__name__}")
    if existing := owner.traits.get(body.__name__):
        raise FactoryError(
            f"trait {body.__name__!r} is already defined{_where(existing.body)}",
        )
    definition = _Definition(body.__name__, None, body, kind="trait")
    _run_body(definition, body)
    owner.traits[body.__name__] = definition
    return body


class _ReadError(FactoryError, AttributeError):
    """An AttributeError too, so hasattr(f, ...), inspect.unwrap and doctest see a missing attribute."""


class _F:
    """`f`: assigning `f.name = value` declares an attribute on the body executing right now."""

    __slots__ = ()

    def __setattr__(self, name: str, value: object) -> None:
        owner = _current(f"f.{name} = ...", kinds=("factory", "trait"))
        if isinstance(value, Factory):
            raise FactoryError(
                f"f.{name} = {value.name} stores the factory itself, not an object it makes."
                f" Did you mean f.{name} = association({value.name})?"
            )
        if _is_factory_boy(value):
            raise FactoryError(
                f"f.{name} = {value.__name__} stores the factory_boy class itself, not an object it makes."
                f" Did you mean f.{name} = association({value.__name__})?"
            )
        _refuse_factory_boy_declaration(name, value, _defining_factory(), in_body=True)
        owner.attributes[name] = value
        owner.sites[name] = _caller_site()

    if not TYPE_CHECKING:  # reads stay a type error rather than Any

        def __getattr__(self, name):
            # Imported here: the package imports this module, and has finished by now.
            from . import __all__ as exports

            if name in exports:
                raise _ReadError(
                    f"can't read f.{name}: {name} isn't on f;"
                    f" import it: from factory_bot import {name}"
                )
            raise _ReadError(
                f"can't read f.{name}: f only declares attributes."
                f" To use another attribute, take it as a parameter: lambda {name}: ...",
            )

    def __repr__(self) -> str:
        stack = _stack.get()
        return (
            f"<f: {stack[-1].kind} {stack[-1].name!r}>"
            if stack
            else "<f: outside any factory>"
        )


f = _F()


def _check_body(body, kind):
    """A body is a plain def with no parameters: it runs once, now, and its name names it."""
    if not inspect.isfunction(body) or body.__name__ == "<lambda>":
        what = "a lambda" if inspect.isfunction(body) else repr(body)
        raise FactoryError(
            f"@{kind} takes a def, not {what}: the function's name names the {kind}"
        )
    name = body.__name__
    if (
        inspect.isgeneratorfunction(body)
        or inspect.iscoroutinefunction(body)
        or inspect.isasyncgenfunction(body)
    ):
        raise FactoryError(
            f"def {name} must be a plain function: its body runs once, now"
        )
    if params := _signature(body).parameters:
        raise FactoryError(
            f"def {name}({', '.join(params)}) takes no parameters: drop the parameter and import f"
            " (from factory_bot import f), and write @trait instead of @f.trait"
        )


def _run_body(definition, body):
    token = _stack.set((*_stack.get(), definition))
    try:
        if (returned := body()) is not None:
            raise FactoryError(
                f"def {body.__name__} returned {reprlib.repr(returned)}: a body returns nothing,"
                " and declares attributes with f.name = value"
            )
        _check_nothing_dead(definition, body)
    except FactoryError as e:
        e.factory = e.factory or _defining_factory()  # the innermost frame wins
        raise
    finally:
        _stack.reset(token)


# factory_boy class-body members that a factory_bot body runs and drops.
_IGNORED = {
    "Meta": "name the model in @factory(Model), and save with persist_with(...)",
    "Params": "declare a transient with f.name = transient(default), and a trait with @trait",
    "_create": "save with persist_with(...)",
}


def _check_nothing_dead(definition, body):
    """Refuse a def or class in the body that nothing uses: a body runs once and keeps only what
    it declared, so a factory_boy Meta, Params or post_generation hook there would be dropped."""
    code = body.__code__
    if "locals" in code.co_names:  # any def may be reached by name
        return
    registered = {t.body.__code__ for t in definition.traits.values()} | {
        getattr(wrapped, "__code__", None)
        for fns in definition.callbacks.values()
        for fn in fns
        for wrapped in _wrapped_chain(fn)
    }
    used = set(code.co_cellvars)  # captured by a nested lambda or def
    for instruction in dis.get_instructions(code):
        if (
            instruction.opname.startswith(_LOADS)
            or instruction.opname == "STORE_GLOBAL"
        ):
            value = instruction.argval  # a tuple for the combined LOAD_FAST_LOAD_FAST
            used.update(value if isinstance(value, tuple) else [value])
    for nested in code.co_consts:
        if (
            not isinstance(nested, types.CodeType)
            or nested.co_name.startswith("<")  # a lambda or comprehension
            or nested.co_name == "__annotate__"  # 3.14+: an annotated nested def
            or nested.co_name in used
            or nested in registered
        ):
            continue
        name = nested.co_name
        # A class body's code is the one that stores __qualname__.
        what = f"class {name}" if "__qualname__" in nested.co_names else f"def {name}"
        where = (
            f"{what} ({os.path.basename(nested.co_filename)}:{nested.co_firstlineno})"
        )
        if name in _IGNORED:
            raise FactoryError(
                f"{where} does nothing inside def {body.__name__}: {_IGNORED[name]}"
            )
        raise FactoryError(
            f"{where} is never used inside def {body.__name__}:"
            " decorate it with @after_build or @after_create (or @trait),"
            f" or use it, as in f.{name} = {name}"
        )


def _wrapped_chain(fn):
    """fn and every function it wraps: a functools.wraps decorator's, or a staticmethod's."""
    while fn is not None:
        yield fn
        fn = getattr(fn, "__wrapped__", None)


# Instructions that read a local variable, across 3.11's LOAD_CLOSURE and 3.14's LOAD_FAST_BORROW.
_LOADS = ("LOAD_FAST", "LOAD_DEREF", "LOAD_CLOSURE", "LOAD_NAME")


def _current(what, kinds=("factory",)):
    stack = _stack.get()
    if not stack:
        raise FactoryError(f"{what} only works inside a @factory body")
    if stack[-1].kind not in kinds:
        raise FactoryError(
            f"{what} must be directly inside the factory,"
            f" not inside {stack[-1].kind} {stack[-1].name!r}",
        )
    return stack[-1]


def _is_body(obj):
    # A model must accept kwargs, so a zero-argument function can only be a body. A lone
    # parameter named f is the pre-0.0.2 `def user(f)` body; `def make_point(x)` is a model.
    if not inspect.isfunction(obj):
        return False
    params = list(_signature(obj).parameters)
    return params in ([], ["f"])


def _callback(kind: str) -> Callable[[Fn], Fn]:
    def decorate(fn: Fn) -> Fn:
        name = getattr(fn, "__name__", None)  # a partial or callable object has none
        what = f"@{kind} def {name}" if name else f"@{kind} {fn!r}"
        owner = _current(what, kinds=("factory", "trait"))
        if not _takes_leading_argument(fn):
            factory_name = _defining_factory()
            shown = f"{what}{_signature(fn)}" if name and callable(fn) else what
            raise FactoryError(
                f"{shown} must take the instance first,"
                f" then other attributes by name: def {name or 'callback'}({factory_name}, ...)",
            )
        owner.callbacks[kind].append(fn)
        return fn

    decorate.__name__ = decorate.__qualname__ = kind
    decorate.__doc__ = f"Run fn(instance, **dependencies) {kind.replace('_', ' ')}; dependencies are injected by name."
    return decorate


after_build = _callback("after_build")
after_create = _callback("after_create")
