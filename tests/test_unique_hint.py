"""The note on a unique violation, over each database's own words, captured from its driver."""

from types import SimpleNamespace

import pytest
from support.sa_models import Label, Pairing, Shelf

from factory_bot import association, create, f, factory, persist_with
from factory_bot._core import _sequence_like

POSTGRES = (
    'duplicate key value violates unique constraint "labels_name_key"\n'
    "DETAIL:  Key (name)=(Ruby) already exists.\n"
)
MYSQL = "(1062, \"Duplicate entry 'Ruby' for key 'labels.name'\")"
MYSQL_57 = "(1062, \"Duplicate entry 'Ruby' for key 'name'\")"


class DriverError(Exception):
    """A psycopg error: the table rides apart from the message."""

    def __init__(self, message, table=None):
        super().__init__(message)
        self.diag = SimpleNamespace(table_name=table)


class SQLAlchemyError(Exception):
    """sqlalchemy.exc.IntegrityError: the driver's error is .orig."""

    def __init__(self, orig):
        super().__init__(f"({type(orig).__name__}) {orig}\n[SQL: INSERT ...]")
        self.orig = orig


class DjangoError(Exception):
    """django.db.IntegrityError, raised from the driver's."""


def refused_with(error):
    def save(obj):
        if isinstance(error, DjangoError):
            raise error from error.__cause__
        raise error

    persist_with(save)


def django_error(driver):
    error = DjangoError(*driver.args)
    error.__cause__ = driver
    return error


def hint(name="label", **overrides):
    with pytest.raises(Exception) as e:
        create(name, **overrides)
    return [n for n in getattr(e.value, "__notes__", []) if not n.startswith("while ")]


@pytest.fixture(autouse=True)
def label_factory():
    @factory(Label)
    def label():
        f.name = "Ruby"


EXPECTED = (
    "is the same for every label, and another row already has it, so the unique constraint on labels.name refuses it."
    " Make it unique per object, with `from factory_bot import sequence`:"
    ' f.name = sequence(lambda n: f"Ruby{n}")'
)


@pytest.mark.parametrize(
    "error",
    [
        SQLAlchemyError(DriverError(POSTGRES, table="labels")),
        django_error(DriverError(POSTGRES)),
        SQLAlchemyError(DriverError(MYSQL)),
        django_error(DriverError(MYSQL_57)),
    ],
    ids=["postgres", "postgres-no-table", "mysql", "mysql-5.7"],
)
def test_each_database_s_unique_violation_gets_the_hint(error):
    refused_with(error)
    [note] = hint()
    assert note.endswith(EXPECTED)


@pytest.mark.parametrize(
    "message",
    [
        POSTGRES.replace("(Ruby)", "(Python)"),  # another row's value
        "UNIQUE constraint failed: labels.slug",  # no such column
        "UNIQUE constraint failed: index 'ix_lower_name'",  # an expression
        "(1062, \"Duplicate entry 'Ruby' for key 'labels.ix_name_code'\")",  # an index's own name
        "CHECK constraint failed: name",
    ],
)
def test_the_hint_stays_quiet_for_what_it_cant_tie_to_the_constant(message):
    refused_with(SQLAlchemyError(DriverError(message)))
    assert hint() == []


def test_the_hint_stays_quiet_for_another_table():
    refused_with(SQLAlchemyError(DriverError(POSTGRES, table="tags")))
    assert hint() == []


def test_the_hint_stays_quiet_for_a_composite_constraint():
    @factory(Pairing)
    def pairing():
        f.left = "a"
        f.right = "b"

    message = 'duplicate key value violates unique constraint "pairings_left_right_key"\nDETAIL:  Key ("left", "right")=(a, b) already exists.'
    refused_with(SQLAlchemyError(DriverError(message, table="pairings")))
    assert hint("pairing") == []


def test_the_hint_stays_quiet_for_a_value_an_association_s_declaration_passes():
    @factory(Shelf)
    def shelf():
        f.label = association("label", name="Ruby")

    refused_with(SQLAlchemyError(DriverError(POSTGRES, table="labels")))
    assert hint("shelf") == []


@pytest.mark.parametrize(
    "value",
    ["Ruby", "ann@example.com", "", 'say "hi" {x}', "it's", "a\\b", "x@y@z", 7],
)
def test_the_suggested_sequence_keeps_the_text_and_counts(value):
    code = _sequence_like(value)
    assert code.startswith("sequence(lambda n: ")
    make = eval(code.removeprefix("sequence(").removesuffix(")"))
    first, second = make(1), make(2)
    assert first != second
    if isinstance(value, str):
        assert first.replace("1", "", 1) == value


def test_the_hint_stays_quiet_for_a_model_no_orm_describes():
    @factory(SimpleNamespace)
    def tag():
        f.name = "Ruby"

    refused_with(DriverError("UNIQUE constraint failed: tags.name"))
    assert hint("tag") == []
