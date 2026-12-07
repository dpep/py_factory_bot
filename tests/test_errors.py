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
    def post(*args, **kwargs):  # Django's signature and wording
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


def test_an_unknown_keyword_suggests_a_field_of_the_model_once():
    @dataclass
    class Account:
        name: str
        email: str = ""

    @factory(Account)
    def account():
        f.name = "Ann"

    # Python 3.13+ suggests in the message itself; earlier versions get the note.
    with pytest.raises(TypeError) as excinfo:
        build(account, emial="x")
    text = "\n".join([str(excinfo.value), *notes(excinfo)])
    assert text.count("Did you mean 'email'?") == 1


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


class Kwargs:
    """A model that takes any keyword, so it can't catch a typo."""

    def __init__(self, **kwargs):
        self.kwargs = kwargs


def test_a_near_miss_on_a_kwargs_only_model_is_an_error_naming_the_fix():
    @factory(Kwargs)
    def k():
        f.first_name = "Ann"

    with pytest.raises(FactoryError) as excinfo:
        build(k, frist_name="x")
    assert str(excinfo.value) == (
        "Factory 'k': 'frist_name' is not an attribute of this factory. Did you mean 'first_name'?"
        " To pass it anyway, declare it in the factory: f.frist_name = ..."
    )


def test_attributes_for_names_the_merge_form_for_a_near_miss():
    @factory(Kwargs)
    def signup():
        f.password = "pw"

    with pytest.raises(FactoryError) as excinfo:
        attributes_for(signup, password2="pw")
    assert str(excinfo.value) == (
        "Factory 'signup': 'password2' is not an attribute of this factory. Did you mean 'password'?"
        " To pass it anyway, declare it in the factory: f.password2 = ...,"
        ' or add it to the result: {**attributes_for(signup), "password2": ...}'
    )


@dataclass
class Address:
    address1: str
    address2: str = ""


def test_attributes_for_takes_a_model_field_near_a_declared_one():
    @factory(Address)
    def addr():
        f.address1 = "1 Main"

    assert attributes_for(addr, address2="Apt 4") == {
        "address1": "1 Main",
        "address2": "Apt 4",
    }


def test_a_near_miss_of_a_transient_is_an_error():
    @factory(Kwargs)
    def badge():
        f.loud = transient(False)

    with pytest.raises(FactoryError, match="Did you mean 'loud'?"):
        build(badge, lod=True)


def test_a_kwargs_only_model_takes_any_other_key():
    @factory(Kwargs)
    def k():
        f.first_name = "Ann"
        f.x = 1

    assert build(k, last_name="Lee", count=3, y=2).kwargs == {
        "first_name": "Ann",
        "x": 1,
        "last_name": "Lee",
        "count": 3,
        "y": 2,
    }


def test_attributes_for_refuses_a_near_miss_on_any_model():
    @factory(User)
    def user():
        f.username = "ann"

    with pytest.raises(FactoryError, match="Did you mean 'username'?"):
        attributes_for(user, usernames="x")
    assert attributes_for(user, email="a@b.c") == {"username": "ann", "email": "a@b.c"}


def test_a_model_that_checks_its_own_keywords_gets_every_override():
    @factory(User)
    def user():
        f.first_name = "Ann"

    assert build(user, last_name="Lee").last_name == "Lee"
    with pytest.raises(TypeError):
        build(user, frist_name="x")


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
        " Override the association instead:"
        " author=association(\"author\", first_name='Bea', last_name=<value>)"
    )
    with pytest.raises(FactoryError) as excinfo:
        build("post", author__first_name="Bea", author__last_name=object())
    assert str(excinfo.value) == message


def test_a_deep_override_of_an_association_in_an_unapplied_trait_names_the_fix():
    @factory(User)
    def author():
        pass

    @factory(Post)
    def post():
        @trait
        def with_author():
            f.author = association("author")

    with pytest.raises(FactoryError, match=r"author=association\(\"author\""):
        build("post", author__first_name="Bea")


def test_a_typed_dict_takes_its_own_optional_keys():
    class Payload(TypedDict, total=False):
        name: str
        nickname: str

    @factory(Payload)
    def payload():
        f.name = "Ann"

    assert build(payload, nickname="A") == {"name": "Ann", "nickname": "A"}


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
    assert str(excinfo.value).endswith(
        " writer=association(\"author\", first_name='Bea')"
    )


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
        FactoryError,
        match=r"^Factory 'shelf': No factory named 'nope': import the module .* Factories: shelf\n",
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


def test_a_factory_boy_style_lambda_says_parameters_are_attribute_names():
    @factory(dict)
    def user():
        f.name = "Ann"
        f.email = lambda o: o.name

    with pytest.raises(
        FactoryError,
        match=r"'email' depends on 'o', which is not defined\. Parameters are attribute names,"
        r" not the object: lambda o: o\.title becomes lambda title: title\.",
    ):
        build(user)


def test_a_post_generation_style_callback_says_what_a_callback_takes():
    @factory(dict)
    def user():
        @after_build
        def hello(user, create, extracted):
            pass

    with pytest.raises(
        FactoryError,
        match=r"'hello' depends on 'create', which is not defined\. A callback takes the instance"
        r" first, then attributes by name; factory_boy's create and extracted aren't passed\.",
    ):
        build(user)


def test_a_parameter_declared_only_in_another_trait_names_that_trait():
    @factory(dict)
    def user():
        @trait
        def one():
            f.t = transient(1)

        @trait
        def two():
            f.v = lambda t: t

    with pytest.raises(
        FactoryError,
        match=r"'v' depends on 't', which is not defined\. 't' is declared only in trait 'one':"
        r" apply it, or declare it on the factory\.",
    ):
        build(user, "two")


@dataclass
class Named:
    name: str = ""


@pytest.mark.parametrize("model", [Named, dict])
def test_a_trait_passed_as_a_keyword_is_an_error_naming_the_positional_form(model):
    @factory(model)
    def admin_user():
        f.name = "Ann"

        @trait
        def admin():
            f.name = "root"

    with pytest.raises(FactoryError) as excinfo:
        build(admin_user, admin=True, name="Bea")
    assert str(excinfo.value) == (
        "Factory 'admin_user': 'admin' is a trait, so pass it by name, not as a keyword:"
        ' build(admin_user, "admin")'
    )


def test_a_trait_named_like_a_model_field_stays_an_override():
    @factory(User)
    def admin_user():
        @trait
        def admin():
            f.email = "root@example.com"

    assert build(admin_user, admin=True).admin is True


def test_a_trait_passed_as_false_says_to_leave_it_out():
    @factory(dict)
    def off_user():
        @trait
        def admin():
            f.name = "root"

    with pytest.raises(FactoryError, match=r"not as a keyword: build\(off_user\)$"):
        build(off_user, admin=False)
