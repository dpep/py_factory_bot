import enum
import functools
import itertools
import re
import sys
import uuid
from dataclasses import dataclass
from typing import TYPE_CHECKING

import pytest

from factory_bot import (
    FactoryError,
    _core,
    after_build,
    attributes_for,
    build,
    f,
    factory,
    fake,
    sequence,
    transient,
)

if TYPE_CHECKING:
    from decimal import Decimal  # noqa: TC004  # only 3.14+ tests use it, unevaluated


def test_callables_are_called_on_every_build():
    counter = itertools.count(1)

    @factory(dict)
    def ticket():
        f.number = lambda: next(counter)

    assert [build("ticket")["number"] for _ in range(3)] == [1, 2, 3]


def test_required_parameters_are_injected_by_name():
    @factory(dict)
    def user():
        f.email = lambda first_name, last_name: f"{first_name}.{last_name}@example.com"
        f.first_name = "Ann"
        f.last_name = "Lee"

    assert build("user")["email"] == "Ann.Lee@example.com"


def test_dependencies_see_overrides():
    @factory(dict)
    def user():
        f.first_name = "Ann"
        f.email = lambda first_name: f"{first_name}@example.com"

    assert build("user", first_name="Bea")["email"] == "Bea@example.com"


def test_parameters_with_defaults_are_left_alone():
    @factory(dict)
    def post():
        f.body = lambda nb_sentences=3: nb_sentences

    assert build("post")["body"] == 3


def test_a_callable_without_an_inspectable_signature_has_no_dependencies():
    @factory(dict)
    def user():
        f.top = functools.partial(max, [1, 2])

    assert build("user") == {"top": 2}


# Below 3.14 an unimported annotation fails at the def itself, before factory_bot sees it.
@pytest.mark.skipif(sys.version_info < (3, 14), reason="deferred annotations (PEP 649)")
def test_an_annotation_imported_only_for_type_checkers_is_never_evaluated():
    def price(n: Decimal, currency: Decimal) -> Decimal:
        return f"{n} {currency}"

    def make(**attributes: Decimal) -> Decimal:
        return attributes

    @factory(make)
    def item():
        f.currency = "EUR"
        f.price = sequence(price)
        f.label = lambda price: price

        @after_build
        def check(item: Decimal, currency: Decimal) -> None:
            item["checked"] = currency

    assert build(item) == {
        "currency": "EUR",
        "price": "1 EUR",
        "label": "1 EUR",
        "checked": "EUR",
    }


@pytest.mark.skipif(sys.version_info < (3, 14), reason="deferred annotations (PEP 649)")
def test_an_error_showing_a_signature_never_evaluates_its_annotations():
    with pytest.raises(FactoryError, match=r"def item\(price\) takes no parameters"):

        @factory(dict)
        def item(price: Decimal):
            pass

    with pytest.raises(
        FactoryError, match=r"def check\(\*, price: Decimal\) -> None must take"
    ):

        @factory(dict)
        def order():
            @after_build
            def check(*, price: Decimal) -> None:
                pass


class Status(enum.Enum):
    ACTIVE = "active"


@dataclass
class Address:
    city: str


class Meta(type):
    def __call__(cls, *args, **kwargs):
        raise AssertionError("a class is never called")


class Handler(metaclass=Meta):
    pass


def test_a_class_is_stored_not_called():
    @factory(dict)
    def account():
        f.status_type = Status
        f.address_type = Address
        f.handler = Handler
        f.meta = dict

    assert build("account") == {
        "status_type": Status,
        "address_type": Address,
        "handler": Handler,
        "meta": dict,
    }


def test_fake_written_in_a_body_is_called_on_every_build():
    @factory(dict)
    def user():
        f.first = fake.first_name
        f.unique = fake.unique.first_name
        f.optional = fake.optional.first_name

    assert all(isinstance(v, (str, type(None))) for v in build("user").values())


def test_overrides_are_never_called():
    @factory(dict)
    def job():
        f.run = lambda: "default"

    def callback():
        pass

    assert build("job", run=callback)["run"] is callback


def test_an_undefined_dependency_names_the_attribute_and_suggests_a_fix():
    @factory(dict)
    def broken():
        f.first_name = "x"
        f.email = lambda frist_name: frist_name

    message = (
        "Factory 'broken': 'email' depends on 'frist_name', which is not defined."
        " Did you mean 'first_name'?"
    )
    with pytest.raises(
        FactoryError, match=rf"^{re.escape(message)} \(tests/test_lazy\.py:\d+\)$"
    ):
        build("broken")


def test_an_attribute_that_takes_itself_points_at_a_callback():
    @factory(dict)
    def person():
        f.name = lambda name: name.title()

    message = (
        "Factory 'person': 'name' takes itself as a parameter."
        " To adjust a value once it's worked out, use @after_build."
    )
    with pytest.raises(FactoryError, match=f"^{re.escape(message)}$"):
        build("person")


def test_a_circular_dependency_shows_the_cycle():
    @factory(dict)
    def cyclic():
        f.a = lambda b: b
        f.b = lambda c: c
        f.c = lambda a: a

    with pytest.raises(
        FactoryError, match=r"^Factory 'cyclic': circular dependency: a -> b -> c -> a$"
    ):
        build("cyclic")


def test_reading_an_attribute_in_a_definition_points_to_injection():
    with pytest.raises(
        FactoryError,
        match=r"Factory 'user': can't read f\.first_name.*lambda first_name:",
    ):

        @factory(dict)
        def user():
            f.first_name = "Ann"
            f.email = f.first_name + "@example.com"


def test_positional_only_parameters_are_injected_by_name_too():
    @factory(dict)
    def user():
        f.first_name = "Ann"
        f.last_name = "Lee"
        f.email = lambda first_name, /, last_name: f"{first_name}.{last_name}"

    assert build("user")["email"] == "Ann.Lee"


def test_reading_f_at_build_time_names_the_factory_and_the_fix():
    @factory(dict)
    def user():
        f.first_name = "Ann"
        f.email = lambda: f.first_name

    with pytest.raises(FactoryError) as excinfo:
        build("user")
    assert str(excinfo.value) == (
        "Factory 'user': can't read f.first_name: f only declares attributes."
        " To use another attribute, take it as a parameter: lambda first_name: ..."
    )


@pytest.mark.parametrize(
    ("returns", "message"),
    [
        (lambda: sequence(lambda n: n), r"<sequence .+> was returned by a function"),
        (lambda: transient(1), r"<transient 1> was returned by a function"),
        (lambda: [sequence(lambda n: n)], r"<sequence .+> is inside a container"),
        (lambda: {"k": (transient(1),)}, r"<transient 1> is inside a container"),
    ],
    ids=["sequence", "transient", "in a list", "in a dict's tuple"],
)
@pytest.mark.parametrize("strategy", [build, attributes_for])
def test_a_marker_returned_by_a_function_is_an_error(returns, message, strategy):
    @factory(dict)
    def user():
        f.name = returns

    with pytest.raises(FactoryError) as excinfo:
        strategy("user")
    assert re.fullmatch(
        rf"Factory 'user': {message}, which never evaluates it: .+\.",
        str(excinfo.value),
    )
    assert re.fullmatch(
        r"while building factory 'user', attribute 'name' \(tests/test_lazy\.py:\d+\)",
        excinfo.value.__notes__[0],
    )


def test_a_marker_returned_by_a_function_names_the_fix():
    @factory(dict)
    def ticket():
        f.code = lambda: sequence(lambda n: n)

    with pytest.raises(
        FactoryError,
        match=r": assign it as the attribute's whole value instead, f\.code = sequence\(\.\.\.\)\.\n",
    ):
        build(ticket)


def test_a_callables_parameters_are_read_once_across_builds(monkeypatch):
    # A method-wrapper has no weak reference, so it can't be cached.
    email, stamp = lambda first_name: f"{first_name}@x.io", "abc".__len__
    read = []
    reader = _core._read_dependencies
    monkeypatch.setattr(
        _core,
        "_read_dependencies",
        lambda fn, skip: read.append(fn) or reader(fn, skip),
    )

    @factory(dict)
    def user():
        f.first_name = "Ann"
        f.email = email
        f.stamp = stamp

    for _ in range(3):
        assert build("user") == {"first_name": "Ann", "email": "Ann@x.io", "stamp": 3}
    assert (read.count(email), read.count(stamp)) == (1, 3)


async def _on_build(thing):
    pass


async def _counted(n):
    return n


def test_an_async_def_is_never_called():
    @factory(dict)
    def thing():
        f.a = _counted  # rejected before its parameter is looked for

    with pytest.raises(FactoryError) as excinfo:
        build("thing")
    assert re.fullmatch(
        r"Factory 'thing': 'a' is an async def, so calling it gives a coroutine, not a value\."
        r" Use a plain def, or await it outside the build and pass the result\. \(tests/test_lazy\.py:\d+\)",
        str(excinfo.value),
    )


@pytest.mark.parametrize(
    "declare",
    [
        lambda: setattr(f, "a", sequence(_counted)),
        lambda: setattr(f, "a", transient(_counted)) or setattr(f, "b", lambda a: a),
        lambda: after_build(_on_build),
    ],
    ids=["sequence", "transient", "callback"],
)
def test_no_async_def_is_called_whatever_declares_it(declare):
    @factory(dict)
    def thing():
        declare()

    with pytest.raises(FactoryError, match="is an async def"):
        build("thing")


def _generate(n):
    yield n


def _on_build_lazily(thing):
    yield


def test_a_generator_function_is_never_called():
    @factory(dict)
    def thing():
        f.a = lambda: 1
        f.b = lambda a: _generate(a)  # a lambda stores the generator on purpose
        f.c = _generate

    with pytest.raises(FactoryError) as excinfo:
        build("thing")
    assert re.fullmatch(
        r"Factory 'thing': 'c' is a generator function, so calling it gives a generator, not a value\."
        r" Return a list instead, or wrap it in a lambda to store the generator\. \(tests/test_lazy\.py:\d+\)",
        str(excinfo.value),
    )
    assert next(build("thing", c=None)["b"]) == 1


@pytest.mark.parametrize(
    "declare",
    [
        lambda: setattr(f, "a", sequence(_generate)),
        lambda: after_build(_on_build_lazily),
    ],
    ids=["sequence", "callback"],
)
def test_no_generator_function_is_called_whatever_declares_it(declare):
    @factory(dict)
    def thing():
        declare()

    with pytest.raises(FactoryError, match="is a generator function"):
        build("thing")


def test_a_coroutine_returned_from_any_function_is_an_error():
    @factory(dict)
    def thing():
        f.a = sequence(lambda n: _counted(n))

    with pytest.raises(FactoryError) as excinfo:
        build("thing")
    assert re.fullmatch(
        r"Factory 'thing': 'a' returned a coroutine, not a value\."
        r" Await it outside the build and pass the result\. \(tests/test_lazy\.py:\d+\)",
        str(excinfo.value),
    )


def test_a_default_on_a_parameter_named_after_an_attribute_is_an_error():
    @factory(dict)
    def user():
        f.first_name = "Ann"
        f.email = lambda first_name="zz": f"{first_name}@example.com"

    with pytest.raises(FactoryError) as excinfo:
        build(user, first_name="Bea")
    assert re.fullmatch(
        r"Factory 'user': 'email' gives parameter 'first_name' a default, so it's never filled"
        r" from the attribute\. Drop the default: lambda first_name: \.\.\. \(tests/test_lazy\.py:\d+\)",
        str(excinfo.value),
    )


@pytest.mark.parametrize(
    ("name", "fn"),
    [
        ("start_date", lambda: fake.past_date),
        ("domain", lambda: fake.email),
        ("domain", lambda: fake.unique.email),
        ("node", lambda: uuid.uuid1),
    ],
    ids=["faker", "faker-wrapped", "faker-unique", "stdlib"],
)
def test_a_library_functions_defaults_are_its_own(name, fn):
    @factory(dict)
    def thing():
        setattr(f, name, None)
        f.value = fn()

    assert build(thing)["value"] is not None
