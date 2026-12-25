from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, NonCallableMock

import pytest
from support.models import Post, User

from factory_bot import (
    FactoryError,
    association,
    build,
    create,
    f,
    factory,
    lint,
    persist_with,
    trait,
)


def test_create_builds_then_saves():
    @factory(User)
    def user():
        f.first_name = "Ann"

        @trait
        def admin():
            f.admin = True

    created = create("user", "admin", last_name="Lee")
    assert created == User(first_name="Ann", last_name="Lee", admin=True)
    assert created.saved


def test_persist_with_replaces_save_for_every_factory():
    saved = []
    persist_with(saved.append)

    @factory(dict)
    def point():
        f.x = 1

    assert create("point") == {"x": 1}
    assert saved == [{"x": 1}]


def test_a_falsy_hook_is_still_the_hook():
    class Saved(list):
        def __call__(self, obj):
            self.append(obj)

    saved = persist_with(Saved())

    @factory(dict)
    def point():
        f.x = 1

    create("point")
    assert saved == [{"x": 1}]


def test_an_object_without_save_names_the_fixes():
    @factory(dict)
    def point():
        f.x = 1

    with pytest.raises(
        FactoryError,
        match=r"^Factory 'point': can't create this dict: it has no save\(\)\. "
        r"To make one without saving, call build\(point\)\. To save it, give it a save\(\) method,"
        r" or call persist_with\(\) with a function or a SQLAlchemy session"
        r" \(in a test with a database, the fixture that calls it didn't run,"
        r" or ran after this fixture: make it autouse\)\.$",
    ):
        create("point")


def test_an_association_without_save_suggests_building_the_factory_called():
    @factory(dict)
    def part():
        f.text = "hi"

    @factory(dict)
    def message():
        f.part = association(part)

    with pytest.raises(FactoryError, match=r"call build\(message\)\.") as e:
        create("message")
    assert "while building factory 'message', attribute 'part'" in e.value.__notes__


def test_persist_with_none_restores_save():
    persist_with(lambda obj: None)
    persist_with(None)

    @factory(User)
    def user():
        pass

    assert create("user").saved


class Session:
    """Just the SQLAlchemy shape persist_with relies on, plus a commit it must never call."""

    def __init__(self):
        self.calls = []

    def add(self, obj):
        self.calls.append(("add", obj))

    def flush(self):
        self.calls.append(("flush",))

    def commit(self):
        self.calls.append(("commit",))


def test_persist_with_a_session_adds_and_flushes_each_object_without_committing():
    session = Session()
    assert persist_with(session) is session

    @factory(SimpleNamespace)
    def point():
        f.x = 1

    first, second = create("point"), create("point")
    assert session.calls == [("add", first), ("flush",), ("add", second), ("flush",)]


def test_persist_with_a_callable_session_treats_it_as_a_session():
    # scoped_session is callable, but it has add and flush, so it's a session.
    class Scoped(Session):
        def __call__(self, **kw):
            raise AssertionError("called like a hook")

    session = Scoped()
    persist_with(session)

    @factory(SimpleNamespace)
    def point():
        f.x = 1

    point_ = create("point")
    assert session.calls == [("add", point_), ("flush",)]


class AsyncSession(Session):
    async def flush(self):
        raise AssertionError("never awaited")


class AsyncSessionmaker:
    class_ = AsyncSession

    def __call__(self):
        return self.class_()


ASYNC_FIX = (
    r" pass the sync session behind the test's AsyncSession, persist_with\(session\.sync_session\),"
    r" and call create\(\) inside await session\.run_sync\(\.\.\.\)\.$"
)


def test_an_async_session_is_rejected_with_the_fix():
    message = r"^persist_with\(\) can't await an AsyncSession's flush\(\):" + ASYNC_FIX
    with pytest.raises(FactoryError, match=message):
        persist_with(AsyncSession())


def test_an_async_sessionmaker_is_rejected_with_the_fix():
    message = r"^persist_with\(\) takes a session, not a sessionmaker:" + ASYNC_FIX
    with pytest.raises(FactoryError, match=message):
        persist_with(AsyncSessionmaker())


# A set has add() but no flush(): it is neither a session nor a function.
@pytest.mark.parametrize("hook, shown", [("users", "'users'"), (set(), r"set\(\)")])
def test_persist_with_anything_else_lists_what_it_takes(hook, shown):
    message = (
        r"^persist_with\(\) takes a function, a SQLAlchemy session, or None to restore obj\.save\(\);"
        rf" got {shown}\.$"
    )
    with pytest.raises(FactoryError, match=message):
        persist_with(hook)


def test_persist_with_inside_a_body_is_an_error():
    message = r"^Factory 'point': persist_with\(\) sets the save hook, so call it outside any factory body, e\.g\. in a fixture\.$"
    with pytest.raises(FactoryError, match=message):

        @factory(dict)
        def point():
            persist_with(print)

    with pytest.raises(FactoryError, match=message):

        @factory(dict)
        def point():
            @trait
            def stored():
                persist_with(print)


def test_create_while_a_factory_is_being_defined_is_an_error():
    @factory(User)
    def user():
        pass

    message = (
        r"^Factory 'post': create\('user'\) ran while a factory was being defined, so it would run once, at import\."
        r" Use association\('user'\), which builds or creates to match the parent,"
        r" association\.create\('user'\) to create it even when the parent is built,"
        r" or make it lazy: lambda: create\('user'\)$"
    )
    with pytest.raises(FactoryError, match=message):

        @factory(Post)
        def post():
            f.author = create("user")

    with pytest.raises(
        FactoryError, match=r"^Factory 'draft': build\('user'\) ran while"
    ):

        @factory(Post)
        def draft():
            f.author = build("user")


def test_create_in_a_lazy_attribute_runs_at_build_time():
    @factory(User)
    def user():
        pass

    @factory(Post)
    def post():
        f.author = lambda: create("user")

    assert create("post").author.saved


def test_persist_with_a_class_is_an_error():
    with pytest.raises(
        FactoryError,
        match=r"^persist_with\(\) takes a function that saves obj, not the class User:"
        r" calling it would make a User and save nothing\. Write persist_with\(lambda obj: \.\.\.\)",
    ):
        persist_with(User)


def test_persist_with_an_async_def_is_an_error():
    async def save_async(obj):
        pass

    with pytest.raises(
        FactoryError,
        match=r"^persist_with\(\) can't await save_async, an async def\. Save with a plain def, or for an AsyncSession, pass the sync",
    ):
        persist_with(save_async)


def test_a_failing_persist_with_names_where_it_was_set():
    def broken(obj):
        raise RuntimeError("database is down")

    @factory(dict)
    def thing():
        pass

    persist_with(broken)
    with pytest.raises(RuntimeError) as excinfo:
        create(thing)
    persist_with(None)
    assert excinfo.value.__notes__[-1].startswith(
        "while saving factory 'thing' with persist_with(broken) (tests/test_create.py:"
    )


@pytest.mark.parametrize("make", [Mock, MagicMock, lambda: Mock(spec=Session)])
def test_a_callable_mock_is_called_not_taken_for_a_session(make):
    saver = make()

    @factory(dict)
    def thing():
        pass

    persist_with(saver)
    obj = create(thing)
    persist_with(None)
    assert saver.call_args_list == [
        ((obj,),)
    ]  # spec=Session would bind it to Session(...)
    assert not saver.add.called


def test_a_non_callable_mock_session_is_a_session():
    session = NonCallableMock(spec=Session)

    @factory(SimpleNamespace)
    def thing():
        pass

    persist_with(session)
    obj = create(thing)
    persist_with(None)
    session.add.assert_called_once_with(obj)


def test_a_session_shaped_test_double_saves_any_object():
    # Only a real SQLAlchemy session is limited to mapped models: a double decides for itself.
    session, mock = Session(), NonCallableMock(spec=Session)

    @factory(dict)
    def payload():
        f.x = 1

    persist_with(session)
    assert session.calls == [("add", create(payload)), ("flush",)]
    assert lint(payload) == ["create('payload')"]
    persist_with(mock)
    mock.add.assert_called_once_with(create(payload))
    persist_with(None)


def test_a_failing_session_is_named_as_an_instance():
    class Session:
        def add(self, obj):
            raise RuntimeError("database is down")

        def flush(self):
            pass

    @factory(SimpleNamespace)
    def thing():
        pass

    persist_with(Session())
    with pytest.raises(RuntimeError) as excinfo:
        create(thing)
    persist_with(None)
    assert excinfo.value.__notes__[-1].startswith(
        "while saving factory 'thing' with persist_with(session) (tests/test_create.py:"
    )
