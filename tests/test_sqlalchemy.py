import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path

import pytest
from sqlalchemy import create_engine, event, func, insert, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, scoped_session, sessionmaker
from sqlalchemy.pool import StaticPool
from support.sa_models import Author, Base, Book, Label, Pairing, Shelf

from factory_bot import (
    FactoryError,
    LintError,
    after_create,
    as_factory_boy,
    association,
    build,
    create,
    create_list,
    f,
    factory,
    lint,
    persist_with,
    save,
    sequence,
    trait,
)


@pytest.fixture(scope="module")
def engine():
    # One shared in-memory DB, with FK enforcement sqlite leaves off by default.
    engine = create_engine("sqlite://", poolclass=StaticPool)
    event.listen(
        engine, "connect", lambda conn, _: conn.execute("PRAGMA foreign_keys=ON")
    )
    Base.metadata.create_all(engine)
    yield engine
    engine.dispose()


@contextmanager
def rolled_back(engine):
    """SQLAlchemy's documented test recipe: a session joined to an outer transaction."""
    with engine.connect() as connection:
        transaction = connection.begin()
        session = Session(bind=connection, join_transaction_mode="create_savepoint")
        yield session
        session.close()
        transaction.rollback()


@pytest.fixture
def session(engine):
    with rolled_back(engine) as session:
        persist_with(session)  # the fixture
        yield session


@pytest.fixture(autouse=True)
def book_factory():
    @factory(Author)
    def author():
        f.name = "Ann"

    @factory(Book)
    def book():
        f.title = "Dune"
        f.author = association("author")


def line_of(marker):
    lines = Path(__file__).read_text().splitlines()
    return next(i for i, s in enumerate(lines, 1) if s.endswith(marker))


def count(session, model):
    return session.scalar(select(func.count()).select_from(model))


def test_create_adds_and_flushes_to_the_session(session):
    book = create("book")
    assert book.id is not None
    assert session.get(Book, book.id) is book


def test_associations_are_flushed_before_the_rows_that_reference_them(session):
    book = create("book")
    assert book.author.id is not None
    assert book.author_id == book.author.id


def test_an_id_override_makes_no_spare_author(session):
    ann = create("author")
    book = create("book", author_id=ann.id)
    assert count(session, Author) == 1
    assert book.author_id == ann.id
    session.expire(book)
    assert book.author is ann


def test_save_adds_and_flushes_a_plain_object_from_after_create(session):
    @factory(parent="author")
    def novelist():
        @after_create
        def debut(obj):
            save(Book(title="Debut", author_id=obj.id))

    ann = create(novelist)
    assert session.scalars(
        select(Book.title).where(Book.author_id == ann.id)
    ).all() == ["Debut"]


def test_a_persist_with_wrapping_the_session_saves_through_it(session):
    persist_with(lambda obj: (setattr(obj, "name", obj.name.upper()), save(obj)))
    ann = create("author")
    assert ann.id is not None
    assert session.get(Author, ann.id).name == "ANN"


def test_the_fk_constraint_is_really_enforced(session):
    with pytest.raises(IntegrityError):
        session.execute(insert(Book).values(title="Orphan", author_id=999))


def test_it_flushes_without_committing(engine):
    with Session(engine) as session:
        persist_with(session)
        create_list("book", 2)
        session.rollback()
        assert count(session, Book) == 0


def test_rolling_back_the_test_transaction_leaves_the_db_empty(engine):
    with rolled_back(engine) as session:
        persist_with(session)
        create("book")
        assert count(session, Book) == 1

    with Session(engine) as fresh:
        assert count(fresh, Book) == count(fresh, Author) == 0


def test_a_scoped_session_works_as_is(engine):
    with engine.connect() as connection:
        transaction = connection.begin()
        registry = scoped_session(sessionmaker(bind=connection))
        persist_with(registry)

        book = create("book")
        assert registry().get(Book, book.id) is book

        registry.remove()
        transaction.rollback()


def test_a_sessionmaker_is_rejected_with_the_fix():
    message = (
        r"^persist_with\(\) takes a session, not a sessionmaker: "
        r"pass the test's session, e.g\. persist_with\(session\)\.$"
    )
    with pytest.raises(FactoryError, match=message):
        persist_with(sessionmaker())


def test_importing_factory_bot_never_imports_an_orm():
    code = (
        "import sys, factory_bot;"
        "print(sorted({m.split('.')[0] for m in sys.modules} & {'django', 'sqlalchemy'}))"
    )
    out = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True
    )
    assert out.stdout.strip() == "[]"


def test_lint_keeps_going_after_a_rejected_row(session):
    @factory(Author)
    def nameless():
        f.name = None

    with pytest.raises(LintError) as e:
        lint()
    assert [x.call for x in e.value.failures] == ["create('nameless')"]
    assert isinstance(e.value.failures[0].error, IntegrityError)
    assert count(session, Book) == 1


def test_lint_isolates_its_first_call_in_a_session_that_hasnt_begun(engine):
    with rolled_back(engine) as session:
        persist_with(session)

        @factory(Author)
        def nameless():
            f.name = None

        with pytest.raises(LintError) as e:
            lint("nameless", "book")
        assert [x.call for x in e.value.failures] == ["create('nameless')"]
        assert "Every call failed" not in str(e.value)
    with Session(engine) as fresh:
        assert count(fresh, Book) == count(fresh, Author) == 0


def test_lint_leaves_a_sqlalchemy_model_with_no_persist_with_loud():
    with pytest.raises(LintError, match=r"call build\(author\)"):
        lint("author")


def test_lint_leaves_nothing_behind_once_the_session_rolls_back(engine):
    with Session(engine) as session:
        persist_with(session)
        lint("book")  # on SQLite, a savepoint opened here would commit on release
        session.rollback()
    with Session(engine) as fresh:
        assert count(fresh, Book) == count(fresh, Author) == 0


def test_lint_leaves_nothing_behind_in_a_session_joined_without_a_savepoint(engine):
    with engine.connect() as connection:
        transaction = connection.begin()
        with Session(bind=connection) as session:
            persist_with(session)
            lint("book")  # on SQLite, a savepoint opened here would commit on release
        transaction.rollback()
    with Session(engine) as fresh:
        assert count(fresh, Book) == count(fresh, Author) == 0


def test_lint_works_with_a_scoped_session(engine):
    with engine.connect() as connection:
        transaction = connection.begin()
        registry = scoped_session(sessionmaker(bind=connection))
        persist_with(registry)

        @factory(Author)
        def nameless():
            f.name = None

        assert lint("book", strategy="build") == ["build('book')"]
        assert lint("book") == ["create('book')"]
        with pytest.raises(LintError) as e:
            lint("nameless", "book")
        assert [x.call for x in e.value.failures] == ["create('nameless')"]

        registry.remove()
        transaction.rollback()


@pytest.fixture
def payload():
    @factory(dict)
    def payload():
        f.author = association.create("author")

    return payload


def test_create_refuses_an_object_the_session_cant_save(session, payload):
    with pytest.raises(FactoryError) as e:
        create(payload)
    assert str(e.value) == (
        "Factory 'payload': can't create this dict: persist_with(session)"
        f" (tests/test_sqlalchemy.py:{line_of('persist_with(session)  # the fixture')})"
        " saves only SQLAlchemy models. To make one without saving, call build(payload)."
    )


def test_an_association_create_the_session_cant_save_suggests_association(session):
    @factory(dict)
    def meta():
        f.k = 1

    @factory(dict)
    def form():
        f.meta = association.create(meta)

    with pytest.raises(FactoryError) as e:
        build(form)
    assert str(e.value).endswith(
        "saves only SQLAlchemy models. To build it with its parent,"
        " declare it with association(), not association.create()."
    )


def test_a_factory_boy_class_returns_an_object_the_session_cant_save_unsaved(
    session, payload
):
    made = as_factory_boy(payload)()
    assert made["author"].id is not None


def unique_hint(session, factory_name, /, *traits, **overrides):
    """What a second create of the factory notes about a unique column, if anything."""
    create(factory_name, *traits, **overrides)
    with pytest.raises(IntegrityError) as e, session.begin_nested():
        create(factory_name, *traits, **overrides)
    return [n for n in e.value.__notes__ if not n.startswith("while ")]


def test_a_constant_on_a_unique_column_says_to_make_it_a_sequence(session):
    @factory(Label)
    def label():
        f.name = "Ruby"  # label name

    [hint] = unique_hint(session, "label")
    assert hint == (
        f"Factory 'label': attribute 'name' (tests/test_sqlalchemy.py:{line_of('# label name')})"
        " is the same for every label, and another row already has it, so the unique constraint on labels.name refuses it."
        ' Make it unique per object: f.name = sequence(lambda n: f"Ruby{n}")'
    )


def test_the_unique_hint_maps_a_column_to_its_attribute(session):
    @factory(Label)
    def label():
        f.name = sequence(lambda n: f"Ruby{n}")
        f.code = "rb"

    [hint] = unique_hint(session, "label")
    assert "attribute 'code'" in hint
    assert "on labels.label_code refuses" in hint
    assert hint.endswith('f.code = sequence(lambda n: f"rb{n}")')


def test_the_unique_hint_names_the_association_that_failed(session):
    @factory(Label)
    def label():
        f.name = "Ruby"

    @factory(Shelf)
    def shelf():
        f.label = association("label")

    [hint] = unique_hint(session, "shelf")
    assert hint.startswith("Factory 'label': attribute 'name'")


def test_the_unique_hint_shows_in_lint(session):
    @factory(Label)
    def label():
        f.name = "Ruby"

        @trait
        def coded():
            f.code = sequence(lambda n: f"c{n}")

    with pytest.raises(LintError) as e:
        lint("label")
    assert str(e.value).endswith(
        "is the same for every label, and another row already has it, so the unique constraint on labels.name refuses it."
        ' Make it unique per object: f.name = sequence(lambda n: f"Ruby{n}")'
    )


@pytest.mark.parametrize(
    "value",
    [sequence(lambda n: "Ruby"), lambda: "Ruby"],
    ids=["sequence", "lambda"],
)
def test_the_unique_hint_stays_quiet_for_a_value_that_isnt_constant(session, value):
    @factory(Label)
    def label():
        f.name = value

    assert unique_hint(session, "label") == []


def test_the_unique_hint_stays_quiet_for_a_value_the_call_passes(session):
    @factory(Label)
    def label():
        f.name = "Ruby"

    assert unique_hint(session, "label", name="Python") == []


@pytest.mark.parametrize(("abbr", "hints"), [("U", 1), ("US", 0)])
def test_the_unique_hint_stays_quiet_when_a_counter_wont_fit(session, abbr, hints):
    @factory(Label)
    def label():
        f.name = sequence(lambda n: f"Ruby{n}")
        f.abbr = abbr

    assert len(unique_hint(session, "label")) == hints


def test_the_unique_hint_stays_quiet_when_other_pending_rows_collide(session):
    @factory(Label)
    def label():
        f.name = "Ruby"

    session.add_all([Label(name="Go"), Label(name="Go")])
    with pytest.raises(IntegrityError) as e:
        create(label)
    assert [n for n in e.value.__notes__ if not n.startswith("while ")] == []


def test_the_unique_hint_stays_quiet_for_a_composite_constraint(session):
    @factory(Pairing)
    def pairing():
        f.left = "a"
        f.right = "b"

    assert unique_hint(session, "pairing") == []
