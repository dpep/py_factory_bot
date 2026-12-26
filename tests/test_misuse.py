"""Mistakes developers make, and the message that gets them back on track."""

import re
import sys
from dataclasses import dataclass

import pytest
from support.models import User
from support.sa_models import Author as SaAuthor

import factory_bot
from factory_bot import (
    FactoryError,
    as_factory_boy,
    association,
    build,
    build_list,
    clear_factories,
    create_list,
    f,
    factory,
)


@pytest.mark.parametrize(
    ("model", "fix"),
    [
        ("events.EventInterest", "from events.models import EventInterest, then "),
        ("myapp.models.EventInterest", "from myapp.models import EventInterest, then "),
        ("EventInterest", "import the EventInterest class and pass it: "),
    ],
)
def test_a_string_model_says_to_import_the_class(model, fix, monkeypatch):
    monkeypatch.delitem(sys.modules, "django.apps", raising=False)
    message = (
        "Factory 'interest': factory_bot takes the model class, not a string:"
        f" {fix}@factory(EventInterest)"
    )
    with pytest.raises(FactoryError, match=f"^{re.escape(message)}$"):

        @factory(model)
        def interest():
            pass


def test_an_empty_registry_says_to_import_the_factories():
    with pytest.raises(FactoryError) as excinfo:
        build("invoice_line")
    assert str(excinfo.value) == (
        "No factory named 'invoice_line', and none are registered:"
        " import the module that defines it."
    )


def test_outside_pytest_a_miss_says_to_discover_the_factories(monkeypatch):
    monkeypatch.setattr(
        factory_bot._core, "_root", None
    )  # as when the plugin isn't running
    with pytest.raises(FactoryError) as excinfo:
        build("invoice_line")
    assert str(excinfo.value) == (
        "No factory named 'invoice_line', and none are registered: call"
        " `factory_bot.discover(root=...)` first, with your project's directory, or import"
        " the module that defines it."
    )


def test_an_unknown_name_with_no_near_match_says_to_import_it_and_lists_the_factories():
    @factory(dict)
    def user():
        pass

    @factory(dict)
    def post():
        pass

    with pytest.raises(FactoryError) as excinfo:
        build("ledger_row")
    assert str(excinfo.value) == (
        "No factory named 'ledger_row': import the module that defines it."
        " Factories: user, post"
    )


def test_as_factory_boy_names_the_factories_too():
    @factory(dict)
    def user():
        pass

    with pytest.raises(
        FactoryError,
        match=r"^No factory named 'nope': import the module .* Factories: user$",
    ):
        as_factory_boy("nope")


def test_a_factory_removed_by_clear_factories_says_where():
    @factory(dict)
    def thing():
        pass

    clear_factories()
    with pytest.raises(FactoryError) as excinfo:
        build("thing")
    assert re.fullmatch(
        r"No factory named 'thing': clear_factories\(\) \(tests/test_misuse\.py:\d+\) removed it\."
        r" Define factories at module level, so every test sees them\.",
        str(excinfo.value),
    )


def test_an_association_to_an_unregistered_factory_says_to_import_it():
    @factory(dict)
    def ping():
        f.pong = association("pong")

    with pytest.raises(FactoryError) as excinfo:
        build(ping)
    assert str(excinfo.value) == (
        "Factory 'ping': 'pong' is an association to 'pong', but no factory named 'pong'"
        " is registered: import the module that defines it. Factories: ping"
    )


@pytest.mark.parametrize("make", [build_list, create_list])
def test_traits_before_the_count_say_the_count_comes_first(make):
    @factory(dict)
    def user():
        pass

    with pytest.raises(FactoryError) as excinfo:
        make(user, "admin", 3)
    assert str(excinfo.value) == (
        f"{make.__name__}() takes the count before any traits:"
        f" {make.__name__}(user, 3, \"admin\"), not 'admin'"
    )


def test_a_count_given_as_a_string_says_to_pass_a_number():
    @factory(dict)
    def user():
        pass

    with pytest.raises(FactoryError) as excinfo:
        build_list(user, "3")
    assert (
        str(excinfo.value)
        == "build_list() takes the count as a number: build_list(user, 3), not '3'"
    )


def test_a_rejected_count_override_suggests_build_list():
    @factory(User)
    def user():
        pass

    with pytest.raises(TypeError) as excinfo:
        build(user, count=3)
    assert "To make 3, use build_list(user, 3)." in excinfo.value.__notes__


def test_a_factory_boy_method_on_a_factory_points_at_the_function():
    @factory(dict)
    def user():
        pass

    with pytest.raises(
        AttributeError, match=r"^Call create\(user\), not user\.create\(\)"
    ) as excinfo:
        user.create()  # type: ignore[attr-defined]
    assert type(excinfo.value) is AttributeError
    assert not hasattr(user, "create")
    with pytest.raises(
        AttributeError,
        match=r"^Call create_list\(user, n\), not user\.create_batch\(\)",
    ):
        user.create_batch(3)  # type: ignore[attr-defined]
    with pytest.raises(AttributeError):
        user.nonsense  # type: ignore[attr-defined]  # noqa: B018


@pytest.mark.parametrize(
    ("name", "fix"),
    [
        ("create_batch", "create_list(factory, n, ...)"),
        ("build_batch", "build_list(factory, n, ...)"),
        ("seed", "fake.seed(x)"),
        ("reset_sequence", "reset_sequences()"),
    ],
)
def test_a_factory_boy_name_on_the_module_names_factory_bot_s(name, fix):
    with pytest.raises(AttributeError, match=re.escape(f"Use {fix}")) as excinfo:
        getattr(factory_bot, name)
    assert type(excinfo.value) is AttributeError
    assert not hasattr(factory_bot, name)
    with pytest.raises(AttributeError, match="has no attribute 'nope'"):
        factory_bot.nope  # type: ignore[attr-defined]  # noqa: B018


def test_a_model_class_passed_as_a_factory_names_its_factory():
    @factory(User)
    def author():
        pass

    with pytest.raises(FactoryError) as excinfo:
        build(User)  # type: ignore[call-overload]
    assert str(excinfo.value) == (
        "User is a model, not a factory: pass its factory, e.g. build(author)."
    )


def test_a_django_many_to_many_in_a_body_points_at_the_recipe():
    def article(**kwargs):  # Django's wording
        if "tags" in kwargs:
            raise TypeError(
                "Direct assignment to the forward side of a many-to-many set is prohibited."
                " Use tags.set() instead."
            )

    @factory(article)
    def art():
        f.tags = []

    with pytest.raises(TypeError) as excinfo:
        build(art)
    assert excinfo.value.__notes__[-1] == (
        "'tags' is a many-to-many field: declare it transient(()) and set it in @after_create"
        " (guide: Django many-to-many)."
    )


def test_a_declared_attribute_the_model_rejects_names_its_line():
    @dataclass
    class Person:
        first_name: str = ""

    @factory(Person)
    def someone():
        f.first_name = "Ann"
        f.frist_name = "Bea"

    with pytest.raises(TypeError) as excinfo:
        build(someone)
    assert re.fullmatch(
        r"'frist_name' is declared by f\.frist_name = \.\.\. \(tests/test_misuse\.py:\d+\),"
        r" and Person doesn't take it\. Did you mean 'first_name'\?",
        excinfo.value.__notes__[-1],
    )


def test_a_declared_attribute_sqlalchemy_rejects_names_its_line_and_column():
    @factory(SaAuthor)
    def writer():
        f.nmae = "Bea"

    with pytest.raises(TypeError) as excinfo:
        build(writer)
    assert re.fullmatch(
        r"'nmae' is declared by f\.nmae = \.\.\. \(tests/test_misuse\.py:\d+\),"
        r" and Author doesn't take it\. Did you mean 'name'\?",
        excinfo.value.__notes__[-1],
    )


def test_sqlalchemy_checks_its_own_keywords():
    @factory(SaAuthor)
    def writer():
        pass

    assert (
        build(writer, name="Ann").name == "Ann"
    )  # a column one typo from nothing declared
    with pytest.raises(TypeError, match="nmae"):
        build(writer, nmae="Bea")

    @factory(SaAuthor)
    def namer():
        f.nam = "Ann"  # name is a real column, one typo from nam

    with pytest.raises(TypeError, match="'nam'"):  # SQLAlchemy's own error, not ours
        build(namer, name="Bea")
