import re
import unittest
from datetime import UTC, datetime

import pytest
from support.django_setup import setup

setup()

from django.db import IntegrityError, transaction
from django.test import TestCase
from factory.django import DjangoModelFactory
from support.django_app.models import (
    Author,
    Book,
    Label,
    Note,
    Pairing,
    Profile,
    StrictNote,
)

from factory_bot import (
    FactoryError,
    LintError,
    after_create,
    association,
    build,
    create,
    create_list,
    f,
    factory,
    lint,
    sequence,
    transient,
)


def define_factories():
    @factory(Author)
    def author():
        f.name = "Ann"

    @factory(Book)
    def book():
        f.title = "Dune"
        f.author = association("author")


class CreateTests(TestCase):
    def setUp(self):
        define_factories()

    def test_create_saves_with_nothing_configured(self):
        book = create("book")
        assert Book.objects.get(pk=book.pk).title == "Dune"

    def test_associations_are_saved_before_the_rows_that_reference_them(self):
        book = create("book")
        assert Book.objects.get(pk=book.pk).author == Author.objects.get()

    def test_django_refuses_a_row_whose_association_is_unsaved(self):
        with pytest.raises(ValueError, match="unsaved related object"):
            Book(title="Orphan", author=Author(name="Bea")).save()

    def test_lint_saves_so_the_database_checks_each_factory(self):
        @factory(Book)
        def authorless():
            f.title = "Orphan"

        @factory(dict)
        def payload():
            f.book = association("book")

        with pytest.raises(LintError) as e:
            lint()
        # one failure: its savepoint keeps the calls after it running
        assert [x.call for x in e.value.failures] == ["create('authorless')"]
        assert lint("authorless", strategy="build") == ["build('authorless')"]
        assert lint("payload") == ["build('payload')"]  # a dict: nothing saves it
        assert Book.objects.count() == 1  # payload's book is only built

    def test_lint_build_keeps_going_after_an_association_create_is_rejected(self):
        @factory(Book)
        def authorless():
            f.title = "Orphan"

        @factory(dict)
        def a_payload():
            f.book = association.create("authorless")

        @factory(dict)
        def b_payload():
            f.author = association.create("author")

        for strategy in ("build", "create"):
            with pytest.raises(LintError) as e:
                lint("a_payload", "b_payload", strategy=strategy)
            assert [x.call for x in e.value.failures] == ["build('a_payload')"]

    def test_lint_with_a_database_suggests_no_build(self):
        @factory(Book)
        def authorless():
            f.title = "Orphan"

        with pytest.raises(LintError) as e:
            lint("authorless")
        assert "Every call failed" not in str(e.value)

    def test_create_inserts_rather_than_overwrite_a_taken_pk(self):
        ann = create("author")
        with pytest.raises(IntegrityError), transaction.atomic():
            create("author", pk=ann.pk, name="Bea")
        assert Author.objects.get(pk=ann.pk).name == "Ann"

    def test_a_save_override_without_keywords_says_to_accept_them(self):
        @factory(StrictNote)
        def strict_note():
            f.body = "x"

        with pytest.raises(TypeError) as e:
            create(strict_note)
        assert e.value.__notes__[0] == (
            "create saves a new Django row with save(force_insert=True), as objects.create() does:"
            " make StrictNote.save() accept **kwargs and pass them to super().save(**kwargs)"
        )

    def test_an_id_override_makes_no_spare_author(self):
        ann = Author.objects.create(name="Ann")
        book = create("book", author_id=ann.pk)
        assert Author.objects.count() == 1
        assert Book.objects.get(pk=book.pk).author == ann

    def test_a_transient_and_after_create_backdate_an_auto_now_add_field(self):
        @factory(Note)
        def note():
            f.body = "Hi"
            f.created_at = transient(None)

            @after_create
            def backdate(note, created_at):
                if created_at is not None:
                    type(note).objects.filter(pk=note.pk).update(created_at=created_at)
                    note.created_at = created_at

        then = datetime(2020, 1, 1, tzinfo=UTC)
        backdated = create(note, created_at=then)
        assert (
            backdated.created_at == Note.objects.get(pk=backdated.pk).created_at == then
        )
        assert create(note).created_at > then

    def test_create_list_saves_each(self):
        create_list("book", 3)
        assert Book.objects.count() == Author.objects.count() == 3


class AuthorFactory(DjangoModelFactory):
    class Meta:
        model = Author
        django_get_or_create = ("name",)

    name = "Ann"


class FactoryBoyTests(TestCase):
    def test_a_factory_boy_association_keeps_django_get_or_create(self):
        @factory(Book)
        def book():
            f.title = "Dune"
            f.author = association(AuthorFactory)

        create_list(book, 2)
        assert Author.objects.count() == 1 and Book.objects.count() == 2


def test_a_django_test_case_rolls_its_rows_back():
    class Case(TestCase):
        def test_create(self):
            create("book")
            assert Book.objects.count() == 1

    define_factories()
    result = unittest.TestResult()
    unittest.defaultTestLoader.loadTestsFromTestCase(Case).run(result)

    assert result.wasSuccessful(), result.errors + result.failures
    assert Book.objects.count() == Author.objects.count() == 0


def test_django_checks_its_own_keywords():
    define_factories()
    with pytest.raises(TypeError, match="nmae"):
        build("author", nmae="Bea")


def test_a_declared_attribute_django_rejects_names_its_line_and_field():
    @factory(Author)
    def writer():
        f.nmae = "Bea"

    with pytest.raises(TypeError) as excinfo:
        build(writer)
    assert excinfo.value.__notes__[-1].startswith(
        "'nmae' is declared by f.nmae = ... (tests/test_django.py:"
    )
    assert excinfo.value.__notes__[-1].endswith(
        ", and Author doesn't take it. Did you mean 'name'?"
    )


@pytest.mark.parametrize(
    ("model", "fix"),
    [
        ("django_app.Author", "from support.django_app.models import Author"),
        ("events.Author", "from events.models import Author"),  # not installed
    ],
)
def test_a_string_model_names_the_module_django_registered(model, fix):
    message = (
        "Factory 'writer': factory_bot takes the model class, not a string:"
        f" {fix}, then @factory(Author)"
    )
    with pytest.raises(FactoryError, match=f"^{re.escape(message)}$"):

        @factory(model)
        def writer():
            pass


class UniqueHintTests(TestCase):
    def unique_hint(self, factory_name):
        create(factory_name)
        with pytest.raises(IntegrityError) as e, transaction.atomic():
            create(factory_name)
        return [n for n in e.value.__notes__ if not n.startswith("while ")]

    def test_a_constant_on_a_unique_column_says_to_make_it_a_sequence(self):
        @factory(Label)
        def label():
            f.name = "ann@example.com"

        [hint] = self.unique_hint("label")
        assert hint.startswith(
            "Factory 'label': attribute 'name' (tests/test_django.py:"
        )
        assert hint.endswith(
            "is the same for every label, and another row already has it, so the unique constraint on django_app_label.name refuses it."
            ' Make it unique per object: f.name = sequence(lambda n: f"ann{n}@example.com")'
        )

    def test_the_unique_hint_maps_a_db_column_to_its_attribute(self):
        @factory(Label)
        def label():
            f.name = sequence(lambda n: f"Ruby{n}")
            f.code = "rb"

        [hint] = self.unique_hint("label")
        assert "attribute 'code'" in hint
        assert "on django_app_label.label_code refuses" in hint

    def abbr_hints(self, abbr):
        @factory(Label)
        def label():
            f.name = sequence(lambda n: f"Ruby{n}")
            f.abbr = abbr

        return self.unique_hint("label")

    def test_the_unique_hint_suggests_a_counter_that_fits(self):
        assert len(self.abbr_hints("U")) == 1

    def test_the_unique_hint_stays_quiet_when_a_counter_wont_fit(self):
        assert self.abbr_hints("US") == []

    def test_the_unique_hint_stays_quiet_for_a_composite_constraint(self):
        @factory(Pairing)
        def pairing():
            f.left = "a"
            f.right = "b"

        assert self.unique_hint("pairing") == []

    def test_the_unique_hint_stays_quiet_for_a_foreign_key(self):
        ann = Author.objects.create(name="Ann")

        @factory(Profile)
        def profile():
            f.author_id = ann.pk

        assert self.unique_hint("profile") == []
