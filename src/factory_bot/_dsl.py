"""The definition DSL: `f`, `@factory` and `@trait` act on the body executing right now."""

import ast
import datetime
import dis
import inspect
import linecache
import os
import random
import reprlib
import secrets
import sys
import time
import types
import uuid
import warnings
from collections.abc import Callable
from typing import TYPE_CHECKING, Any, TypeVar, overload

from ._core import (
    Factory,
    FactoryError,
    FactoryWarning,
    _Association,
    _caller_site,
    _defining_factory,
    _Definition,
    _is_factory_boy,
    _lookup,
    _name_of,
    _pasteable,
    _refuse_factory_boy_declaration,
    _register,
    _registry,
    _signature,
    _stack,
    _takes_leading_argument,
    _where,
    _wrapped_chain,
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
    if isinstance(model, str):
        raise FactoryError(_string_model_hint(model), factory=name)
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


def _string_model_hint(model):
    """Say how to import the class a string names: a module path, or Django's "app_label.Model"."""
    path, _, class_name = model.rpartition(".")
    module = path if "." in path else f"{path}.models" if path else None
    # Never import Django just to word an error.
    django_apps = sys.modules.get("django.apps")
    if django_apps and django_apps.apps.ready:
        try:
            cls = django_apps.apps.get_model(model)
        except (LookupError, ValueError):
            pass
        else:
            module, class_name = cls.__module__, cls.__name__
    where = (
        f"from {module} import {class_name}, then"
        if module
        else f"import the {class_name} class and pass it:"
    )
    return f"factory_bot takes the model class, not a string: {where} @factory({class_name})"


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

    # Tracebacks name the public class to catch.
    __module__ = "factory_bot"
    __qualname__ = "FactoryError"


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
        _refuse_object_as_id(name, value)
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


def _refuse_object_as_id(name, value):
    """f.author_id = association(user) stores the User, not its id. Only a factory known now to
    make instances of a class is refused: one whose model is a function might make the id."""
    head = name.removesuffix("_id")
    if head in ("", name) or not isinstance(value, _Association):
        return
    target = _registry.get(value.factory) if isinstance(value.factory, str) else None
    model = target.resolved_model() if target else None
    if not isinstance(model, type):
        return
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
        f" For the id: f.{head} = transient({call}) and f.{name} = lambda {head}: {head}.id."
        f" For the {model.__name__}: f.{head} = {call}."
    )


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
        instructions = list(dis.get_instructions(body.__code__))
        _check_nothing_dead(definition, body, instructions)
        _warn_frozen_calls(body, instructions)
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


def _check_nothing_dead(definition, body, instructions):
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
    for instruction in instructions:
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


def _is_frozen(fn):
    """Is fn a clock or random function, whose result goes stale when a body calls it once?"""
    known = [
        inspect.getattr_static(datetime.datetime, "now"),
        inspect.getattr_static(datetime.datetime, "utcnow"),
        inspect.getattr_static(datetime.date, "today"),
        time.time,
        time.time_ns,
        time.monotonic,
        uuid.uuid1,
        uuid.uuid4,
        *(
            getattr(m, name)
            for m in (random, secrets)
            for name in m.__all__
            if name not in _MAKES_NO_RANDOM_VALUE
        ),
    ]
    if timezone := sys.modules.get("django.utils.timezone"):
        known.append(timezone.now)
    return not issubclass(type(fn), type) and any(fn is k for k in known)


_MAKES_NO_RANDOM_VALUE = ("seed", "getstate", "setstate", "compare_digest")


def _resolve(chain, globals_):
    """The object a global name and its attribute reads name, read without running any code;
    None when an object along the way is neither a module nor a class."""
    obj = globals_.get(chain[0])
    for name in chain[1:]:
        # type(), not isinstance(): a lazy proxy evaluates itself when __class__ is read
        if not issubclass(type(obj), (types.ModuleType, type)):
            return None
        obj = inspect.getattr_static(obj, name, None)
    return obj


def _warn_frozen_calls(body, instructions):
    """Warn about a clock or random call in a body, as in f.x = datetime.now(): the body runs
    once, so every build shares its result, wherever it flows."""
    for listing in _with_comprehensions(body.__code__, instructions):
        for i, call in enumerate(listing):
            # Not CALL_FUNCTION_EX: f(*a, **k) has no argument count to walk back over.
            if call.opname in ("CALL", "CALL_KW") and (
                callee := _callee(listing, i, body.__globals__)
            ):
                _warn_frozen(body, listing, i, callee)


def _with_comprehensions(code, instructions):
    """The body's instructions, then those of each comprehension in it, which also run once.
    3.12+ inlines list, set and dict comprehensions; a generator expression stays nested."""
    yield instructions
    for nested in code.co_consts:
        if isinstance(nested, types.CodeType) and nested.co_name in _COMPREHENSIONS:
            yield from _with_comprehensions(nested, list(dis.get_instructions(nested)))


_COMPREHENSIONS = ("<listcomp>", "<setcomp>", "<dictcomp>", "<genexpr>")


def _warn_frozen(body, instructions, i, callee):
    globals_ = body.__globals__
    chain, argc = callee
    call = _source(body.__code__, instructions[i]) or (
        f"{'.'.join(chain)}({'...' if argc else ''})"
    )
    lineno = instructions[i].positions.lineno or body.__code__.co_firstlineno
    stored = instructions[i + 1 : i + 3]
    if (
        len(stored) == 2
        and stored[1].opname == "STORE_ATTR"
        and globals_.get(stored[0].argval) is f
    ):
        name = stored[1].argval
        fix = (
            f"Pass the function instead: f.{name} = {call.removesuffix('()')}"
            if call.endswith("()")
            else f"Wrap it in a lambda: f.{name} = lambda: {call}"
        )
        message = (
            f"f.{name} = {call} runs once, when the factory is defined, so every build gets"
            f" the same value. {fix}. To use one fixed value on purpose, compute it outside"
            f" the body: {name.upper()} = {call}, then f.{name} = {name.upper()}"
        )
    else:
        line = linecache.getline(body.__code__.co_filename, lineno)
        fix = (
            f"Wrap the expression in a lambda: f.{assigned[0]} = lambda: {assigned[1]}."
            if (assigned := _assignment_to_f(line))
            else "Move what uses it into a lambda, f.name = lambda: <expression>,"
            " so it runs per build."
        )
        message = (
            f"{call} runs once, when the factory is defined, so every build shares its"
            f" result. {fix} To use one fixed value on purpose, compute it outside the body."
        )
    warnings.warn_explicit(
        f"Factory {_defining_factory()!r}: {message}",
        FactoryWarning,
        body.__code__.co_filename,
        lineno,
        # warnings.warn's fallback name; an explicit module=None drops the warning
        module=globals_.get("__name__", "<string>"),
        registry=globals_.setdefault("__warningregistry__", {}),
    )


def _assignment_to_f(line):
    """(name, expression source) when the line is one f.name = expression that moves into a
    lambda's body unchanged, else None."""
    line = line.strip()
    try:
        tree = ast.parse(line)
    except SyntaxError:
        return None
    match tree.body:
        case [
            ast.Assign(
                targets=[ast.Attribute(value=ast.Name(id="f"), attr=name)], value=value
            )
        ]:
            # Wrapped, a lambda would store a function, and a walrus would bind in the lambda.
            if isinstance(value, ast.Lambda) or any(
                isinstance(node, ast.NamedExpr) for node in ast.walk(value)
            ):
                return None
            return name, ast.get_source_segment(line, value)
    return None


def _callee(instructions, call_index, globals_):
    """(names read, argument count) of a known clock or random call, else None.

    Walks back over the arguments' stack effect to the expression the call is made on,
    a load followed by attribute reads: dt.datetime.now is ("dt", "datetime", "now").
    """
    call = instructions[call_index]
    values = call.arg + (
        call.opname == "CALL_KW"
    )  # CALL_KW also pops the keyword names
    depth = 0
    i = call_index
    while depth <= values:
        i -= 1
        if i < 0:
            return None
        op = instructions[i]
        if op.opname not in _CALL_NOISE:
            depth += dis.stack_effect(
                op.opcode, op.arg if op.opcode >= dis.HAVE_ARGUMENT else None
            )
    while (
        i > 0 and instructions[i].opname in _ATTRS
    ):  # a method load: back to its object
        i -= 1
    base = instructions[i]
    if base.opname != "LOAD_GLOBAL":  # a local or closure can't be resolved here
        return None
    # The walk back is linear, so a branch among the arguments could land on the wrong load:
    # the callee's expression starts where the call's does.
    here, there = call.positions, base.positions
    if not (here and there and here.col_offset is not None) or (
        here.lineno,
        here.col_offset,
    ) != (there.lineno, there.col_offset):
        return None
    chain = [base.argval]
    for op in instructions[i + 1 : call_index]:
        if op.opname in _ATTRS:
            chain.append(op.argval)
        elif op.opname not in _CALL_NOISE:
            break
    try:
        frozen = _is_frozen(_resolve(chain, globals_))
    except Exception:  # noqa: BLE001 - a check that can't tell stays quiet
        return None
    return (chain, call.arg) if frozen else None


_ATTRS = ("LOAD_ATTR", "LOAD_METHOD")
# Call plumbing that moves no argument: 3.11's PRECALL and KW_NAMES, 3.12+'s PUSH_NULL.
_CALL_NOISE = ("PRECALL", "KW_NAMES", "PUSH_NULL")


def _source(code, instruction):
    """The source text of a one-line instruction, if the file is at hand."""
    p = instruction.positions
    if p is None or p.lineno != p.end_lineno or p.col_offset is None:
        return None
    line = linecache.getline(code.co_filename, p.lineno).encode()
    return line[p.col_offset : p.end_col_offset].decode() or None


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
