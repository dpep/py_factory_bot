"""Errors raised by models and user code keep their type and gain a note naming the factory."""

import re
from dataclasses import dataclass
from typing import TypedDict

import pytest
from support.models import Post, User

from factory_bot import (
    FactoryError,
    after_build,
    association,
    attributes_for,
    build,
    create,
    f,
    factory,
    sequence,
    trait,
    transient,
)


@dataclass
class Strict:
    title: str = ""

    def __post_init__(self):
        if not self.title:
            raise ValueError("title is required")


def notes(excinfo):
    return getattr(excinfo.value, "__notes__", [])


def test_a_model_error_names_the_factory():
    @factory(Strict)
    def untitled():
        pass

    with pytest.raises(ValueError, match="title is required") as excinfo:
        build("untitled")
    assert notes(excinfo) == ["while building factory 'untitled'"]


def test_an_unknown_keyword_suggests_an_attribute_of_the_factory():
    def post(**kwargs):  # Django's wording
        names = ", ".join(repr(k) for k in kwargs if k != "title")
        raise TypeError(f"Post() got unexpected keyword arguments: {names}")

    @factory(post)
    def post():
        f.title = "Hi"

    with pytest.raises(TypeError) as excinfo:
        build("post", titel="x")
    assert notes(excinfo) == [
        "while building factory 'post'",
        "'titel' is not an attribute of factory 'post'. Did you mean 'title'?",
    ]


@pytest.mark.parametrize("strategy", [build, attributes_for])
def test_an_undeclared_key_on_a_dict_model_is_an_error_naming_the_fix(strategy):
    @factory(dict)
    def user():
        f.name = "Ann"

    message = (
        "Factory 'user': 'nmae' is not an attribute of this factory. Did you mean 'name'?"
        f' To add a key it doesn\'t declare: {{**{strategy.__name__}(user), "nmae": ...}}'
    )
    with pytest.raises(FactoryError) as excinfo:
        strategy(user, nmae="Bea")
    assert str(excinfo.value) == message


def test_a_dict_subclass_model_checks_its_keys_too():
    class Payload(TypedDict):
        name: str

    @factory(Payload)
    def payload():
        f.name = "Ann"

    with pytest.raises(FactoryError, match=r"'extra' is not an attribute.*\}$"):
        build(payload, extra=1)


def test_an_association_in_a_body_checks_its_keys_against_its_factory():
    @factory(dict)
    def author():
        f.name = "Ann"

    @factory(dict)
    def book():
        f.author = association(author, nmae="Bea")

    with pytest.raises(FactoryError, match=r"^Factory 'author': 'nmae' is not"):
        build(book)


def test_a_dict_model_takes_any_key_a_layer_declares():
    @factory(dict)
    def author():
        pass

    @factory(dict)
    def member():
        f.name = "Ann"

    @factory(parent=member)
    def poster():
        f.loud = transient(False)
        f.author = association(author)

        @trait
        def pinned():
            f.pinned = True

    assert build(poster, name="Bea", loud=True, pinned=False, author_id=7) == {
        "name": "Bea",
        "pinned": False,
        "author_id": 7,
    }


def test_a_double_underscore_override_of_an_association_names_the_override_to_write():
    @factory(User)
    def author():
        pass

    @factory(Post)
    def post():
        f.author = association("author")

    message = (
        "Factory 'post': 'author__first_name': deep overrides aren't supported."
        ' Override the association instead: author=association("author", first_name=...)'
    )
    with pytest.raises(FactoryError) as excinfo:
        build("post", author__first_name="Bea")
    assert str(excinfo.value) == message


def test_a_deep_override_hint_names_the_associations_factory_not_the_attribute():
    @factory(User)
    def author():
        pass

    @factory(dict)  # the deep override is found before the undeclared key
    def article():
        f.writer = association("author")

    with pytest.raises(
        FactoryError, match=r"'writer__first_name': deep overrides"
    ) as excinfo:
        build("article", writer__first_name="Bea")
    assert str(excinfo.value).endswith(' writer=association("author", first_name=...)')


def test_a_double_underscore_key_that_is_no_association_gets_no_deep_override_hint():
    @factory(Post)
    def post():
        f.title = "Hi"

    with pytest.raises(TypeError) as excinfo:
        build("post", title__lower="hi")
    assert notes(excinfo) == ["while building factory 'post'"]


def test_an_error_in_a_lazy_attribute_names_the_factory_attribute_and_line():
    @factory(dict)
    def user():
        f.first_name = "Ann"
        f.email = lambda first_name: first_name.nope

    with pytest.raises(AttributeError) as excinfo:
        build("user")
    assert len(notes(excinfo)) == 1
    assert re.fullmatch(
        r"while building factory 'user', attribute 'email' \(test_errors\.py:\d+\)",
        notes(excinfo)[0],
    )


def test_an_error_in_a_dependency_is_noted_once_per_build():
    @factory(dict)
    def user():
        f.first_name = lambda: 1 / 0
        f.email = lambda first_name: first_name

    with pytest.raises(ZeroDivisionError) as excinfo:
        build("user")
    assert [n.split(" (")[0] for n in notes(excinfo)] == [
        "while building factory 'user', attribute 'first_name'"
    ]


def test_an_error_in_an_association_leaves_a_trail():
    @factory(Strict)
    def untitled():
        pass

    @factory(dict)
    def post():
        f.thing = association("untitled")

    with pytest.raises(ValueError) as excinfo:
        build("post")
    assert notes(excinfo) == [
        "while building factory 'untitled'",
        "while building factory 'post', attribute 'thing'",
    ]


def test_a_failing_save_names_the_factory():
    class Unsaveable:
        def __init__(self, **kwargs):
            pass

        def save(self):
            raise RuntimeError("database is down")

    @factory(Unsaveable)
    def thing():
        pass

    with pytest.raises(RuntimeError) as excinfo:
        create("thing")
    assert notes(excinfo) == ["while saving factory 'thing'"]


def test_an_error_in_a_callback_names_the_factory_and_callback():
    @factory(dict)
    def user():
        @after_build
        def explode(user):
            raise KeyError("boom")

    with pytest.raises(KeyError) as excinfo:
        build("user")
    assert re.fullmatch(
        r"while building factory 'user', callback 'explode' \(test_errors\.py:\d+\)",
        notes(excinfo)[0],
    )


def test_a_callback_whose_dependency_fails_is_noted_once():
    @factory(dict)
    def user():
        f.n = transient(lambda: 1 / 0)

        @after_build
        def use(user, n):
            pass

    with pytest.raises(ZeroDivisionError) as excinfo:
        build("user")
    assert [n.split(" (")[0] for n in notes(excinfo)] == [
        "while building factory 'user', attribute 'n'"
    ]


def test_a_factory_error_raised_in_a_body_names_the_factory():
    with pytest.raises(
        FactoryError, match=r"^Factory 'user': sequence\(\) takes a function"
    ):

        @factory(dict)
        def user():
            f.name = sequence("user")


def test_a_factory_error_raised_in_a_build_names_the_factory():
    @factory(dict)
    def shelf():
        f.book = lambda: build("nope")

    with pytest.raises(
        FactoryError, match=r"^Factory 'shelf': No factory named 'nope'\.\n"
    ):
        build("shelf")


def test_a_nested_factory_error_names_the_innermost_factory():
    @factory(dict)
    def inner():
        f.y = lambda missing: 1

    @factory(dict)
    def outer():
        f.i = association("inner")

    with pytest.raises(FactoryError, match=r"^Factory 'inner': 'y' depends on"):
        build("outer")


def test_a_factory_error_keeps_the_steps_that_led_to_it():
    @factory(dict)
    def inner():
        f.y = lambda missing: 1

    @factory(dict)
    def outer():
        f.i = association("inner")
        f.j = lambda: build("nope")

    with pytest.raises(FactoryError) as excinfo:
        build("outer", j=None)
    # The inner error names its own step; the outer build adds how it got there.
    assert notes(excinfo) == ["while building factory 'outer', attribute 'i'"]

    with pytest.raises(FactoryError) as excinfo:
        build("outer", i=None)
    assert [n.split(" (")[0] for n in notes(excinfo)] == [
        "while building factory 'outer', attribute 'j'"
    ]
