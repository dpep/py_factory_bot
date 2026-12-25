from dataclasses import dataclass, field

import pytest

from factory_bot import (
    FactoryError,
    after_create,
    create,
    f,
    factory,
    persist_with,
    save,
)


@dataclass
class Row:
    name: str = "row"
    log: list[str] = field(default_factory=list)

    def save(self):
        self.log.append("obj.save")


@pytest.fixture
def row():
    @factory(Row)
    def row():
        pass

    return row


def test_save_uses_obj_save_by_default():
    obj = Row()
    save(obj)
    assert obj.log == ["obj.save"]


def test_save_uses_the_active_persist_with():
    persist_with(lambda obj: obj.log.append("hook"))
    obj = Row()
    save(obj)
    assert obj.log == ["hook"]


def test_save_from_after_create_saves_a_related_object_the_way_create_does():
    saved = []
    persist_with(saved.append)

    @factory(dict)
    def author():
        f.name = "Ann"

        @after_create
        def profile(obj):
            save({"author": obj["name"]})

    create(author)
    assert saved == [{"name": "Ann"}, {"author": "Ann"}]


def test_a_later_persist_with_in_the_same_test_replaces_the_earlier_one(row):
    persist_with(lambda obj: (obj.log.append("a"), save(obj)))
    persist_with(lambda obj: (obj.log.append("b"), save(obj)))
    assert create(row).log == ["b", "obj.save"]


def test_save_from_after_create_starts_at_the_top_again(row):
    persist_with(lambda obj: (obj.log.append("hook"), save(obj)))

    @factory(parent=row)
    def parent():
        @after_create
        def child(obj):
            save(kid := Row("kid"))
            obj.log.append(f"kid: {kid.log}")

    assert create(parent).log == [
        "hook",
        "obj.save",
        "kid: ['hook', 'obj.save']",
    ]


@pytest.fixture
def outer():
    persist_with(lambda obj: (obj.log.append("outer"), save(obj)))


@pytest.fixture
def inner(outer):
    persist_with(lambda obj: (obj.log.append("inner"), save(obj)))


def test_save_falls_through_each_enclosing_fixture(inner, row):
    persist_with(lambda obj: (obj.log.append("test"), save(obj)))
    assert create(row).log == ["test", "inner", "outer", "obj.save"]


@pytest.fixture
def plain_saves():
    persist_with(None)


def test_a_fixtures_persist_with_none_ends_the_chain(outer, plain_saves, row):
    persist_with(lambda obj: (obj.log.append("test"), save(obj)))
    assert create(row).log == ["test", "obj.save"]


def _broken_save(obj):
    raise RuntimeError("database is down")


@pytest.fixture
def broken():
    persist_with(_broken_save)


def test_a_failed_save_names_the_persist_with_that_raised(broken, row):
    persist_with(lambda obj: save(obj))
    with pytest.raises(RuntimeError) as excinfo:
        create(row)
    assert excinfo.value.__notes__[-1].startswith(
        "while saving factory 'row' with persist_with(_broken_save) (tests/test_save.py:"
    )


def test_save_without_a_save_method_says_how_to_fix_it():
    with pytest.raises(
        FactoryError,
        match=r"^can't save this dict: it has no save\(\)\. Give it a save\(\) method, or call persist_with\(\)",
    ):
        save({})


def test_save_inside_persist_with_reaches_the_bottom_without_a_save_method():
    persist_with(lambda obj: save(obj))
    with pytest.raises(
        FactoryError,
        match=r"^can't save this dict: it has no save\(\)\. Inside a persist_with function, .*"
        r" A later persist_with in the same test or fixture replaces the earlier one",
    ):
        save({})


def test_a_failing_persist_with_leaves_save_at_the_top():
    def flaky(obj):
        obj.log.append("flaky")
        if len(obj.log) == 1:
            raise ConnectionError
        save(obj)

    persist_with(flaky)
    obj = Row()
    with pytest.raises(ConnectionError):
        save(obj)
    save(obj)
    assert obj.log == ["flaky", "flaky", "obj.save"]
